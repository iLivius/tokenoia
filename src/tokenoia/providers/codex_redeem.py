"""Guarded redemption of a Codex reset credit, in two steps, so that nothing is spent by accident.

request() checks the credit and the account against a fresh full read and stores an attempt with a new idempotency
key. confirm() checks it all again against another fresh read, and only then sends account/rateLimitResetCredit/consume
with that key. The attempt is saved as confirming under the provider's lock just before the first send is written, and
again with its outcome, so an interruption in between leaves it confirming, and resume_pending() settles it at the next
start with the same key. An attempt whose consume never went out stays requested, and expires.

Logs carry attempt ids, states, outcomes and error codes only: never a credit's id or title, an idempotency key or
account data.
"""
import asyncio
import logging
from dataclasses import dataclass, replace
from datetime import timedelta, tzinfo
from uuid import uuid4

from tokenoia.model import Credit, ProviderSnapshot, RedeemAttempt, WindowKind
from tokenoia.providers.codex_appserver import RpcError
from tokenoia.providers.codex_provider import CodexProvider
from tokenoia.store import Store
from tokenoia.timeutil import Clock, format_local, format_utc

log = logging.getLogger(__name__)

ATTEMPT_TTL = timedelta(seconds=120)   # a requested attempt can be confirmed until it is this old

_FIVE_HOUR_AND_WEEKLY = frozenset({WindowKind.FIVE_HOUR, WindowKind.WEEKLY})
_WEEKLY = frozenset({WindowKind.WEEKLY})
_MONTHLY = frozenset({WindowKind.MONTHLY})

# The kinds of limit a redemption resets, by plan type. For any other plan, every kind its main bucket has.
COVERED_KINDS: dict[str, frozenset[WindowKind]] = {
    **dict.fromkeys(("plus", "team", "business", "self_serve_business_prolite", "self_serve_business_usage_based"),
                    _FIVE_HOUR_AND_WEEKLY),
    **dict.fromkeys(("pro", "prolite", "promax"), _WEEKLY),
    "go": _MONTHLY,
}
_RESETS_TEXT = {_FIVE_HOUR_AND_WEEKLY: "your 5-hour and weekly limits", _WEEKLY: "your weekly limit",
                _MONTHLY: "your monthly limit"}
_MIN_USED_PERCENT = 20   # some covered limit must be at least this used

# Who may redeem: the rule as prose, read on 2026-11-28 from openai/codex PR #28154 ("feat(tui): add rate-limit reset
# redemption to /usage", merged 2026-06-16) and the plan-type helper it calls, as on openai/codex main that day. The
# code below is written from this prose, not from theirs (design 6).
# - The Codex TUI offered a redeem only to a ChatGPT sign-in whose plan type is not a workspace plan. No rate-limit
#   field took part.
# - The workspace plans are the team plans (team and the two self-serve business plans), the business plans (business,
#   ent26 and the two enterprise CBP plans), enterprise, the education plans (edu, edu plus and edu pro) and the
#   science plans (sci and sci plus). Any other plan type isn't, including one the client doesn't know, which it
#   reads as "unknown".
# Tokenoia reads the plan type from account/read's account object, or from the main rate-limit bucket when the account
# has none; a missing plan type isn't a workspace plan either. A missing ChatGPT sign-in shows up as the read's
# sign-in-codex health. openai/codex PR #28793 (merged 2026-06-22) has since dropped the plan-type condition: the TUI
# now offers a redeem to every ChatGPT sign-in. Tokenoia keeps the stricter rule above, as its plan pins it.
_WORKSPACE_PLANS = frozenset({
    "team", "self_serve_business_prolite", "self_serve_business_usage_based",
    "business", "ent26", "enterprise_cbp_automation", "enterprise_cbp_usage_based",
    "enterprise",
    "edu", "edu_plus", "edu_pro",
    "sci", "sci_plus",
})

_UNKNOWN = "unknown"   # the outcome stored when it isn't known whether the credit was spent
OUTCOME_MESSAGES = {
    "reset": "Reset done. Your Codex limits are back.",
    "alreadyRedeemed": "This reset credit was already used.",
    "nothingToReset": "Your usage doesn't need a reset right now. The credit is kept.",
    "noCredit": "No resets available.",
    _UNKNOWN: "Tokenoia couldn't confirm whether the reset worked. Check Codex before trying again.",
}
# The outcomes of the app-server schema's ConsumeAccountRateLimitResetCreditResponse.
_OUTCOMES = ("reset", "nothingToReset", "noCredit", "alreadyRedeemed")

_NOT_CHECKED = "Tokenoia hasn't checked your Codex account yet."
_CREDIT_GONE = "That reset credit isn't available any more."
_UNDER_20 = "Your usage doesn't need a reset yet: every covered limit is under 20 % used."
_WORKSPACE_MANAGED = "Redeeming isn't available for workspace-managed accounts."


def is_workspace_managed(account: dict, bucket: dict) -> bool:
    """Whether the plan type is a workspace plan: account["planType"], or bucket["planType"] when the account has none.

    account is the account object of account/read, and bucket the main rate-limit bucket. A missing or unknown plan type
    isn't a workspace plan.
    """
    plan = account.get("planType")
    if plan is None:
        plan = bucket.get("planType")
    return isinstance(plan, str) and plan in _WORKSPACE_PLANS


def redeem_eligibility(snapshot: ProviderSnapshot, workspace_managed: bool) -> tuple[bool, str]:
    """Return (True, "") when a credit may be redeemed now, otherwise (False, the reason to show).

    One may when the account isn't workspace-managed and some main-bucket window of a kind the plan's redemption covers
    is at least 20 % used.
    """
    if workspace_managed:
        return False, _WORKSPACE_MANAGED
    main = [w for w in snapshot.windows if w.key.startswith("codex:")]   # the parser's keys for the main bucket
    covered = COVERED_KINDS.get(snapshot.plan)
    if covered is None:
        covered = frozenset(w.kind for w in main)
    if any(w.kind in covered and w.used_percent >= _MIN_USED_PERCENT for w in main):
        return True, ""
    return False, _UNDER_20


class _NotSent(Exception):
    """The first consume of an attempt wasn't written, so the attempt is still requested. reason tells the user why."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class RedeemSummary:
    """What the confirmation of a requested attempt shows: the credit, its expiry and the limits a redemption resets."""
    attempt_id: str
    credit_title: str
    expires_text: str
    resets_text: str


class Redeemer:
    """Redeems Codex reset credits in two steps, request() then confirm(), and never spends one without both.

    It writes only redeem attempts: the service's next read stores the new limits and credits.
    """

    def __init__(self, store: Store, provider: CodexProvider, clock: Clock, tz: tzinfo | None = None,
                 consume_timeout: float = 15.0) -> None:
        self._store = store
        self._provider = provider
        self._clock = clock
        self._tz = tz
        self._consume_timeout = consume_timeout
        self._lock = asyncio.Lock()   # confirm() and resume_pending() run one at a time

    async def request(self, credit_id: str) -> RedeemSummary:
        """Check, against a fresh full read, that credit_id may be redeemed, and store an attempt for confirm().

        A failed check raises ValueError with the reason to show. Nothing is sent that could spend the credit.
        """
        snapshot = await self._provider.read(with_credit_details=True)
        credit, reason = self._check(snapshot, credit_id)
        if credit is None:
            raise ValueError(reason)
        now = self._clock.now()
        attempt = RedeemAttempt(uuid4().hex, credit_id, str(uuid4()), "requested", None, now, now)
        self._store.save_redeem_attempt(attempt)
        log.info("Redeem attempt %s: requested", attempt.attempt_id)
        return RedeemSummary(attempt.attempt_id, credit.title or "A reset credit", _expires_text(credit, self._tz),
                             _RESETS_TEXT.get(COVERED_KINDS.get(snapshot.plan), "your usage limits"))

    async def confirm(self, attempt_id: str) -> tuple[str, str]:
        """Redeem the credit of a requested attempt, and return (outcome, message).

        Every check of request() runs again first, against a fresh full read. When one fails, or the consume can't go
        out (no codex app-server can start, or the provider is closed), it returns ("not-eligible", reason), sends
        nothing and leaves the attempt to expire. An attempt that has ended returns its stored outcome and sends
        nothing. An unknown attempt id raises KeyError, and so does an attempt requested more than ATTEMPT_TTL ago, or
        after now (the wall clock went back).
        """
        async with self._lock:
            attempt = self._store.get_redeem_attempt(attempt_id)
            if attempt is None:
                raise KeyError(attempt_id)
            if attempt.state != "requested":
                # done or unknown. One still confirming was cut short mid-send: resume_pending() settles it at the
                # next start, and until then it isn't known whether the reset worked.
                outcome = attempt.outcome or _UNKNOWN
                return outcome, OUTCOME_MESSAGES[outcome]
            age = self._clock.now() - attempt.created_at
            if age > ATTEMPT_TTL or age < timedelta(0):
                raise KeyError(attempt_id)
            credit, reason = self._check(await self._provider.read(with_credit_details=True), attempt.credit_id)
            if credit is None:
                log.info("Redeem attempt %s: not eligible any more", attempt_id)
                return "not-eligible", reason
            try:
                outcome = await self._consume(attempt, resumed=False)
            except _NotSent as e:
                log.info("Redeem attempt %s: not sent", attempt_id)
                return "not-eligible", e.reason
            await self._settle(attempt, outcome)
            return outcome, OUTCOME_MESSAGES[outcome]

    async def resume_pending(self) -> None:
        """Settle the attempts an interruption (a crash, a shutdown) left confirming: send consume once more, with each
        one's key. reset or alreadyRedeemed makes the attempt done, as reset. Anything else makes it unknown,
        nothingToReset and noCredit included, since the earlier send may have spent the credit.
        """
        async with self._lock:
            for attempt in self._store.list_redeem_attempts("confirming"):
                log.info("Redeem attempt %s: resuming", attempt.attempt_id)
                await self._settle(attempt, await self._consume(attempt, resumed=True))

    def _check(self, snapshot: ProviderSnapshot, credit_id: str) -> tuple[Credit | None, str]:
        """Run the request checks, in order, against snapshot (a fresh full read).

        Return (the credit, "") when they all pass, otherwise (None, the first failure's reason).
        """
        if not snapshot.health.ok:
            return None, snapshot.health.message
        account = self._provider.last_account
        if account is None:
            return None, _NOT_CHECKED
        credits = snapshot.credits if snapshot.credits is not None else self._store.list_credits()
        credit = next((c for c in credits if c.id == credit_id), None)
        if credit is None or credit.status != "available" or snapshot.credits_available == 0:
            return None, _CREDIT_GONE
        eligible, reason = redeem_eligibility(snapshot, is_workspace_managed(account, self._provider.last_bucket or {}))
        return (credit, "") if eligible else (None, reason)

    async def _consume(self, attempt: RedeemAttempt, resumed: bool) -> str:
        """Send consume for attempt, with its stored key, and return the outcome to store: one of the schema's four, or
        unknown.

        For confirm() (resumed False), the attempt is saved as confirming under the provider's lock, just before the
        first send is written. When that send can't go out (no child can start, or the provider is closed), it raises
        _NotSent and the attempt stays requested. A timeout gets one retry. For resume_pending() (resumed True), the
        attempt is already confirming, and it sends once.

        On a resend (the retry, or any send from resume_pending(), since the key may have gone out before),
        alreadyRedeemed counts as reset, and nothingToReset or noCredit as unknown: the earlier send may have spent the
        credit. Anything else gives unknown, with no retry: a second timeout, an error answer, a failed send, or an
        outcome outside the four.
        """
        confirming = resumed   # whether the attempt is saved as confirming

        def save_confirming() -> None:
            nonlocal confirming
            self._saved(attempt, "confirming")
            confirming = True
            log.info("Redeem attempt %s: confirming", attempt.attempt_id)

        for resend in ((True,) if resumed else (False, True)):
            try:
                outcome = await self._provider.consume(attempt.credit_id, attempt.idempotency_key,
                                                       self._consume_timeout,
                                                       before_send=None if confirming else save_confirming)
            except TimeoutError:
                log.info("Redeem attempt %s: no answer to consume", attempt.attempt_id)
                continue
            except RpcError as e:
                log.info("Redeem attempt %s: consume answered error %d", attempt.attempt_id, e.code)
                return _UNKNOWN
            except ConnectionError as e:
                if not confirming:   # before_send didn't run: nothing was written
                    raise _NotSent(str(e)) from None
                log.info("Redeem attempt %s: consume failed (%s)", attempt.attempt_id, type(e).__name__)
                return _UNKNOWN
            if resend and outcome == "alreadyRedeemed":
                return "reset"
            if resend and outcome in ("nothingToReset", "noCredit"):
                log.info("Redeem attempt %s: %s on a resend, after a send that may have spent the credit",
                         attempt.attempt_id, outcome)
                return _UNKNOWN
            if outcome not in _OUTCOMES:
                log.info("Redeem attempt %s: consume answered an outcome outside the schema", attempt.attempt_id)
                return _UNKNOWN
            return outcome
        return _UNKNOWN

    async def _settle(self, attempt: RedeemAttempt, outcome: str) -> None:
        """Save the attempt as done, or as unknown, with its outcome; then re-read the limits and credits."""
        state = _UNKNOWN if outcome == _UNKNOWN else "done"
        self._saved(attempt, state, outcome)
        log.info("Redeem attempt %s: %s (%s)", attempt.attempt_id, state, outcome)
        await self._provider.read(with_credit_details=True)

    def _saved(self, attempt: RedeemAttempt, state: str, outcome: str | None = None) -> RedeemAttempt:
        """Store attempt in state, with outcome, and return it as stored."""
        attempt = replace(attempt, state=state, outcome=outcome, updated_at=self._clock.now())
        self._store.save_redeem_attempt(attempt)
        return attempt


def _expires_text(credit: Credit, tz: tzinfo | None) -> str:
    if credit.expires_at is None:
        return "no expiry"
    return f"{format_local(credit.expires_at, tz)} ({format_utc(credit.expires_at)})"
