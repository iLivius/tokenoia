"""The guarded Codex redeem (codex_redeem, CodexProvider.consume and the redeem_attempts store), against the scripted
fake app-server in tests/fakes: never a real codex, never a real account."""
import asyncio
import json
import os
import shutil
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from tokenoia.model import HEALTH_OK, Credit, Health, Provider, ProviderSnapshot, RedeemAttempt, Window, WindowKind
from tokenoia.providers.binaries import FoundBinary
from tokenoia.providers.codex_appserver import RpcError
from tokenoia.providers.codex_provider import CodexProvider
from tokenoia.providers.codex_redeem import ATTEMPT_TTL, Redeemer, is_workspace_managed, redeem_eligibility
from tokenoia.store import MIGRATIONS, Store
from tokenoia.timeutil import FakeClock, from_epoch, to_iso

FAKE = Path(__file__).parent / "fakes" / "fake_codex_appserver.py"
FIXTURE = Path(__file__).parent / "fixtures" / "codex" / "ratelimits_plus.json"
T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
KEY = "0b7c2a1e-5d4f-4a3b-9c8d-7e6f5a4b3c2d"
BERLIN = ZoneInfo("Europe/Berlin")
CONSUME = "account/rateLimitResetCredit/consume"
# The cr-1 credit of ratelimits_plus.json.
CR1 = Credit("cr-1", None, None, from_epoch(1794000000), from_epoch(1796243453), "available", "codexRateLimits")
UNKNOWN_MESSAGE = "Tokenoia couldn't confirm whether the reset worked. Check Codex before trying again."
CLOSED = Health(False, "unavailable", "Tokenoia is shutting down, so it no longer reads Codex.")
_MINUTES = {WindowKind.FIVE_HOUR: 300, WindowKind.WEEKLY: 10080, WindowKind.MONTHLY: 43200}


def snap(plan, windows):
    """A healthy Codex snapshot of plan whose main bucket has these (kind, used percent) windows."""
    main = tuple(Window(f"codex:{_MINUTES[WindowKind(kind)]}", WindowKind(kind), kind, float(used), None,
                        _MINUTES[WindowKind(kind)]) for kind, used in windows)
    return ProviderSnapshot(provider=Provider.CODEX, taken_at=T0, data_as_of=T0, account=None, plan=plan, windows=main,
                            credits=None, credits_available=None, extra={}, health=HEALTH_OK, source="app-server")


class RedeemTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.log = self.tmp / "fake.log"
        self.fixture = self.tmp / "ratelimits.json"
        self.clock = FakeClock(T0)
        self.store = Store(self.tmp / "tokenoia.db")
        self.addCleanup(self.store.close)
        shutil.copyfile(FIXTURE, self.fixture)
        self.providers = []
        self.binary = FAKE   # what the providers' binary resolver finds; None for no codex binary

    async def asyncTearDown(self):
        for provider in self.providers:   # every child exits before the test's event loop closes
            await provider.close()

    def make_provider(self, scenario):
        """A CodexProvider over the fake, which reads a copy of ratelimits_plus.json."""
        env = {**os.environ, "FAKE_SCENARIO": scenario, "FAKE_LOG": str(self.log), "FAKE_FIXTURE": str(self.fixture)}
        provider = CodexProvider(lambda: None if self.binary is None else FoundBinary(self.binary, None, "path"),
                                 self.clock, None, "0.1.0", env=env)
        self.providers.append(provider)
        return provider

    async def redeemer(self, scenario, checked=True, **kw):
        """A Redeemer over self.provider, a CodexProvider over the fake. With checked, the provider has run
        check_account(). kw goes to the Redeemer."""
        self.provider = self.make_provider(scenario)
        if checked:
            await self.provider.check_account()
        return Redeemer(self.store, self.provider, self.clock, BERLIN, **kw)

    def set_fixture(self, **changes):
        """Rewrite the fake's fixture from ratelimits_plus.json. available= sets availableCount, credits= the details
        list, and bucket= updates both copies of the main bucket."""
        data = json.loads(FIXTURE.read_text())
        details = data["rateLimitResetCredits"]
        if "available" in changes:
            details["availableCount"] = changes["available"]
        if "credits" in changes:
            details["credits"] = changes["credits"]
        for bucket in (data["rateLimits"], data["rateLimitsByLimitId"]["codex"]):
            bucket.update(changes.get("bucket", {}))
        self.fixture.write_text(json.dumps(data))

    def log_text(self):
        return self.log.read_text() if self.log.exists() else ""

    def received(self):
        """The lines the fake received, all JSON."""
        return [line for line in self.log_text().splitlines() if line.startswith("{")]

    def consumes(self):
        """The params of each consume the fake received."""
        return [json.loads(line)["params"] for line in self.received() if CONSUME in line]

    def reads(self):
        """How many account/rateLimits/read requests the fake received."""
        return sum("account/rateLimits/read" in line for line in self.received())

    def state(self, attempt_id):
        return self.store.get_redeem_attempt(attempt_id).state

    def log_after(self, text):
        """The lines the fake received after the first one that contains text."""
        lines = self.received()
        first = next((i for i, line in enumerate(lines) if text in line), len(lines))
        return lines[first + 1:]

    def starts(self):
        return self.log_text().splitlines().count("START")

    async def wait_until(self, predicate, timeout=5.0):
        """Poll predicate every 10 ms until it holds; fail after timeout seconds."""
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() > deadline:
                self.fail("the condition never held")
            await asyncio.sleep(0.01)

    def test_eligibility_by_plan(self):
        self.assertEqual(redeem_eligibility(snap("plus", [("5h", 25), ("weekly", 10)]), False), (True, ""))
        self.assertEqual(redeem_eligibility(snap("plus", [("5h", 10), ("weekly", 15)]), False),
                         (False, "Your usage doesn't need a reset yet: every covered limit is under 20 % used."))
        self.assertTrue(redeem_eligibility(snap("pro", [("weekly", 30)]), False)[0])
        self.assertTrue(redeem_eligibility(snap("go", [("monthly", 50)]), False)[0])
        self.assertTrue(redeem_eligibility(snap("free", [("weekly", 30)]), False)[0])
        self.assertEqual(redeem_eligibility(snap("plus", [("5h", 90)]), True),
                         (False, "Redeeming isn't available for workspace-managed accounts."))

    def test_workspace_plans_are_managed(self):
        for plan in ("team", "self_serve_business_prolite", "self_serve_business_usage_based", "business", "ent26",
                     "enterprise_cbp_automation", "enterprise_cbp_usage_based", "enterprise", "edu", "edu_plus",
                     "edu_pro", "sci", "sci_plus"):
            self.assertTrue(is_workspace_managed({"type": "chatgpt", "planType": plan}, {}), plan)
        for plan in ("free", "go", "plus", "pro", "prolite", "promax"):
            self.assertFalse(is_workspace_managed({"type": "chatgpt", "planType": plan}, {}), plan)

    def test_unknown_plan_is_not_managed(self):
        self.assertFalse(is_workspace_managed({"type": "chatgpt", "planType": "unknown"}, {}))
        self.assertFalse(is_workspace_managed({}, {}))

    def test_plan_falls_back_to_bucket(self):
        self.assertTrue(is_workspace_managed({"type": "chatgpt"}, {"planType": "business"}))

    async def test_request_needs_chatgpt_sign_in(self):
        r = await self.redeemer("not-signed-in")
        with self.assertRaisesRegex(ValueError, "^Sign in to Codex with your ChatGPT account.$"):
            await r.request("cr-1")

    async def test_request_needs_account_check(self):
        r = await self.redeemer("consume-reset", checked=False)
        with self.assertRaisesRegex(ValueError, "^Tokenoia hasn't checked your Codex account yet.$"):
            await r.request("cr-1")

    async def test_request_refuses_missing_credit(self):
        r = await self.redeemer("consume-reset")
        with self.assertRaisesRegex(ValueError, "^That reset credit isn't available any more.$"):
            await r.request("cr-9")

    async def test_request_refuses_workspace_account(self):
        r = await self.redeemer("consume-reset")
        self.provider.last_account = {"type": "chatgpt", "planType": "business"}
        with self.assertRaisesRegex(ValueError, "^Redeeming isn't available for workspace-managed accounts.$"):
            await r.request("cr-1")

    async def test_request_falls_back_to_store_unless_count_is_zero(self):
        r = await self.redeemer("consume-reset")
        self.store.sync_credits([CR1], T0)
        self.set_fixture(credits=None)
        await r.request("cr-1")   # details null: cr-1 comes from the store
        self.set_fixture(credits=None, available=0)
        with self.assertRaisesRegex(ValueError, "^That reset credit isn't available any more.$"):
            await r.request("cr-1")

    async def test_request_persists_uuid_key(self):
        r = await self.redeemer("consume-reset")
        s = await r.request("cr-1")
        a = self.store.get_redeem_attempt(s.attempt_id)
        self.assertRegex(a.idempotency_key, r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
        self.assertEqual((a.state, s.resets_text), ("requested", "your 5-hour and weekly limits"))

    async def test_confirm_reset_rereads(self):
        r = await self.redeemer("consume-reset")
        s = await r.request("cr-1")
        self.assertEqual(await r.confirm(s.attempt_id), ("reset", "Reset done. Your Codex limits are back."))
        a = self.store.get_redeem_attempt(s.attempt_id)
        self.assertEqual((a.state, a.outcome), ("done", "reset"))
        self.assertEqual(self.consumes(), [{"creditId": "cr-1", "idempotencyKey": a.idempotency_key}])
        self.assertTrue(any("rateLimits/read" in line and "params" not in line for line in self.log_after("consume")))

    async def test_second_confirm_sends_nothing(self):
        r = await self.redeemer("consume-reset")
        s = await r.request("cr-1")
        first = await r.confirm(s.attempt_id)
        self.assertEqual(await r.confirm(s.attempt_id), first)
        self.assertEqual(len(self.consumes()), 1)

    async def test_timeout_retry_same_key(self):
        r = await self.redeemer("slow-first-consume", consume_timeout=0.2)
        s = await r.request("cr-1")
        self.assertEqual((await r.confirm(s.attempt_id))[0], "reset")
        keys = [c["idempotencyKey"] for c in self.consumes()]
        self.assertEqual(len(keys), 2)
        self.assertEqual(keys[0], keys[1])

    async def test_two_timeouts_give_unknown(self):
        r = await self.redeemer("consume-silent", consume_timeout=0.2)
        s = await r.request("cr-1")
        self.assertEqual(await r.confirm(s.attempt_id), (
            "unknown", "Tokenoia couldn't confirm whether the reset worked. Check Codex before trying again."))
        self.assertEqual((len(self.consumes()), self.store.get_redeem_attempt(s.attempt_id).state), (2, "unknown"))

    async def test_unrecognised_outcome_is_unknown(self):
        r = await self.redeemer("consume-odd")
        s = await r.request("cr-1")
        self.assertEqual((await r.confirm(s.attempt_id))[0], "unknown")

    async def test_already_redeemed_first_try(self):
        r = await self.redeemer("consume-already")
        s = await r.request("cr-1")
        self.assertEqual(await r.confirm(s.attempt_id), ("alreadyRedeemed", "This reset credit was already used."))

    async def test_nothing_to_reset_keeps_credit(self):
        r = await self.redeemer("consume-nothing")
        s = await r.request("cr-1")
        self.assertEqual(await r.confirm(s.attempt_id),
                         ("nothingToReset", "Your usage doesn't need a reset right now. The credit is kept."))

    async def test_expired_attempt(self):
        r = await self.redeemer("consume-reset")
        s = await r.request("cr-1")
        self.clock.advance(timedelta(seconds=121))
        with self.assertRaises(KeyError):
            await r.confirm(s.attempt_id)
        self.assertEqual(self.consumes(), [])

    async def test_confirm_rechecks_credit(self):
        r = await self.redeemer("consume-reset")
        s = await r.request("cr-1")
        self.set_fixture(credits=[], available=0)
        self.assertEqual(await r.confirm(s.attempt_id), ("not-eligible", "That reset credit isn't available any more."))
        self.assertEqual(self.consumes(), [])

    async def test_resume_pending_resends_same_key(self):
        r = await self.redeemer("consume-already")
        self.store.save_redeem_attempt(RedeemAttempt("at-1", "cr-1", KEY, "confirming", None, T0, T0))
        await r.resume_pending()
        a = self.store.get_redeem_attempt("at-1")
        self.assertEqual(self.consumes(), [{"creditId": "cr-1", "idempotencyKey": KEY}])
        self.assertEqual((a.state, a.outcome), ("done", "reset"))

    async def test_unknown_attempt(self):
        r = await self.redeemer("consume-reset")
        with self.assertRaises(KeyError):
            await r.confirm("nope")

    async def test_check_account_after_read_does_not_deadlock(self):
        await self.redeemer("ok", checked=False)
        await self.provider.read(False)
        self.clock.advance(timedelta(minutes=61))
        # Its inner maybe_restart() restarts the child on the unlocked path.
        self.assertTrue((await asyncio.wait_for(self.provider.check_account(), 5)).ok)

    # Beyond the brief's list: the rulings and focus points its tests don't reach.

    def test_eligibility_edges(self):
        self.assertEqual(redeem_eligibility(snap("plus", [("5h", 20)]), False), (True, ""))   # at least 20 %
        self.assertFalse(redeem_eligibility(snap("plus", [("5h", 19.9), ("weekly", 19.9)]), False)[0])
        self.assertFalse(redeem_eligibility(snap("pro", [("5h", 90), ("weekly", 10)]), False)[0])   # 5h isn't covered
        self.assertFalse(redeem_eligibility(snap("go", [("weekly", 90)]), False)[0])
        self.assertTrue(redeem_eligibility(snap("business", [("weekly", 20)]), False)[0])
        other = Window("gpt-5.3-codex-spark:300", WindowKind.FIVE_HOUR, "Spark · 5-hour", 90.0, None, 300)
        s = snap("plus", [("5h", 10), ("weekly", 10)])
        self.assertFalse(redeem_eligibility(replace(s, windows=s.windows + (other,)), False)[0])   # main bucket only
        self.assertTrue(redeem_eligibility(snap(None, [("monthly", 20)]), False)[0])   # no plan: every kind present
        self.assertTrue(is_workspace_managed({"type": "chatgpt", "planType": None}, {"planType": "team"}))
        self.assertFalse(is_workspace_managed({"type": "chatgpt", "planType": "plus"}, {"planType": "business"}))
        self.assertFalse(is_workspace_managed({"type": "chatgpt", "planType": ["team"]}, {}))

    async def test_consume(self):
        await self.redeemer("consume-reset", checked=False)
        await self.provider.read(False)
        self.clock.advance(timedelta(minutes=61))
        self.assertEqual(await self.provider.consume("cr-1", KEY), "reset")
        self.assertEqual(self.starts(), 1)   # it never restarts a running child, even one past 60 minutes
        self.assertEqual(self.consumes(), [{"creditId": "cr-1", "idempotencyKey": KEY}])
        with self.assertRaises(TimeoutError):
            await self.make_provider("consume-silent").consume("cr-1", KEY, timeout=0.2)
        with self.assertRaises(RpcError) as caught:   # ok answers consume with -32601
            await self.make_provider("ok").consume("cr-1", KEY)
        self.assertEqual(caught.exception.code, -32601)

    async def test_states_saved_before_sends(self):
        r = await self.redeemer("consume-reset")
        s = await r.request("cr-1")
        seen = []   # (step, the attempt's stored state then)
        read, consume = self.provider.read, self.provider.consume

        async def recording_read(with_credit_details):
            seen.append(("read", self.state(s.attempt_id)))
            return await read(with_credit_details)

        async def recording_consume(*args, before_send=None):
            def hook():
                before_send()
                seen.append(("consume written", self.state(s.attempt_id)))   # the next step writes the request
            seen.append(("consume", self.state(s.attempt_id)))
            return await consume(*args, before_send=hook if before_send else None)

        self.provider.read, self.provider.consume = recording_read, recording_consume
        await r.confirm(s.attempt_id)
        # The fresh read before anything is sent; confirming saved under the provider lock just before the consume is
        # written, not before; done saved before the re-read.
        self.assertEqual(seen, [("read", "requested"), ("consume", "requested"), ("consume written", "confirming"),
                                ("read", "done")])
        self.assertEqual(self.store.credits_count(), 0)   # the Redeemer writes only redeem attempts

    async def test_attempt_expires_after_ttl(self):
        self.assertEqual(ATTEMPT_TTL, timedelta(seconds=120))
        r = await self.redeemer("consume-reset")
        s = await r.request("cr-1")
        self.clock.advance(timedelta(seconds=121))
        with self.assertRaises(KeyError):
            await r.confirm(s.attempt_id)
        self.assertEqual(self.store.get_redeem_attempt(s.attempt_id).state, "requested")   # kept as it was
        s = await r.request("cr-1")
        self.clock.advance(ATTEMPT_TTL)   # exactly 120 s old: not yet expired
        self.assertEqual((await r.confirm(s.attempt_id))[0], "reset")

    async def test_not_eligible_leaves_the_attempt_to_expire(self):
        r = await self.redeemer("consume-reset")
        s = await r.request("cr-1")
        self.set_fixture(bucket={"primary": {"usedPercent": 5, "windowDurationMins": 300, "resetsAt": 1796299200},
                                 "secondary": {"usedPercent": 19, "windowDurationMins": 10080, "resetsAt": 1796670000}})
        self.assertEqual(await r.confirm(s.attempt_id), (
            "not-eligible", "Your usage doesn't need a reset yet: every covered limit is under 20 % used."))
        self.assertEqual((self.consumes(), self.store.get_redeem_attempt(s.attempt_id).state), ([], "requested"))
        self.set_fixture()   # usage back over 20 % within the TTL: the same attempt can still be confirmed
        self.assertEqual((await r.confirm(s.attempt_id))[0], "reset")
        self.assertEqual(len(self.consumes()), 1)

    async def test_confirm_rechecks_account_and_health(self):
        r = await self.redeemer("consume-reset")
        s = await r.request("cr-1")
        self.provider.last_account = {"type": "chatgpt", "planType": "team"}
        self.assertEqual(await r.confirm(s.attempt_id),
                         ("not-eligible", "Redeeming isn't available for workspace-managed accounts."))
        self.provider.last_account = None
        self.assertEqual(await r.confirm(s.attempt_id),
                         ("not-eligible", "Tokenoia hasn't checked your Codex account yet."))
        self.fixture.unlink()   # the fake fails on the fresh read and exits: an unhealthy read
        self.assertEqual(await r.confirm(s.attempt_id), (
            "not-eligible", "Codex didn't answer. Tokenoia will keep retrying; run tokenoia status for details."))
        self.assertEqual(self.consumes(), [])

    async def test_error_answer_is_unknown_and_not_retried(self):
        r = await self.redeemer("ok")   # ok answers consume with -32601
        s = await r.request("cr-1")
        self.assertEqual((await r.confirm(s.attempt_id))[0], "unknown")
        self.assertEqual((len(self.consumes()), self.store.get_redeem_attempt(s.attempt_id).outcome), (1, "unknown"))

    async def test_failed_send_is_unknown_and_not_retried(self):
        r = await self.redeemer("consume-exit")   # exits at the consume without answering
        s = await r.request("cr-1")
        self.assertEqual((await r.confirm(s.attempt_id))[0], "unknown")
        self.assertEqual(len(self.consumes()), 1)
        self.assertEqual(self.starts(), 2)   # the exit made a restart due, so the re-read ran on a fresh child
        self.assertTrue(any("rateLimits/read" in line for line in self.log_after("consume")))

    async def test_odd_outcome_is_not_retried(self):
        r = await self.redeemer("consume-odd")
        s = await r.request("cr-1")
        await r.confirm(s.attempt_id)
        a = self.store.get_redeem_attempt(s.attempt_id)
        self.assertEqual((len(self.consumes()), a.state, a.outcome), (1, "unknown", "unknown"))

    async def test_retry_reaches_the_same_child(self):
        r = await self.redeemer("slow-first-consume", consume_timeout=0.5)
        s = await r.request("cr-1")
        confirm = asyncio.create_task(r.confirm(s.attempt_id))
        await self.wait_until(lambda: len(self.consumes()) == 1)
        # As the service does before each read; it waits for the provider lock, and gets it between the two sends.
        restart = asyncio.create_task(self.provider.maybe_restart())
        self.assertEqual((await confirm)[0], "reset")
        await restart
        self.assertEqual(self.starts(), 1)   # a consume timeout doesn't make a restart due

    async def test_late_first_answer_is_not_the_retrys(self):
        # The first consume's answer (nothingToReset) comes in while the retry waits for its own (alreadyRedeemed).
        r = await self.redeemer("late-first-consume", consume_timeout=0.8)
        s = await r.request("cr-1")
        self.assertEqual(await r.confirm(s.attempt_id), ("reset", "Reset done. Your Codex limits are back."))
        first, retry = (json.loads(line)["id"] for line in self.received() if CONSUME in line)
        await self.wait_until(lambda: f"\nSENT {retry} " in self.log_text())   # logged just after the answer is written
        events = [" ".join(line.split()[:2]) for line in self.log_text().splitlines()
                  if line.startswith(("RECV", "SENT"))]
        self.assertLess(events.index(f"RECV {retry}"), events.index(f"SENT {first}"))
        self.assertLess(events.index(f"SENT {first}"), events.index(f"SENT {retry}"))

    async def test_resume_pending_sends_once(self):
        r = await self.redeemer("consume-silent", consume_timeout=0.2, checked=False)   # before any read, as at startup
        self.store.save_redeem_attempt(RedeemAttempt("at-1", "cr-1", KEY, "confirming", None, T0, T0))
        self.store.save_redeem_attempt(RedeemAttempt("at-2", "cr-2", KEY[::-1], "done", "reset", T0, T0))
        await r.resume_pending()
        self.assertEqual(self.consumes(), [{"creditId": "cr-1", "idempotencyKey": KEY}])   # no retry, at-2 untouched
        self.assertEqual(self.store.get_redeem_attempt("at-1").state, "unknown")
        await r.resume_pending()   # nothing is left confirming
        self.assertEqual(len(self.consumes()), 1)

    async def test_summary_texts(self):
        r = await self.redeemer("consume-reset")
        s1, s2 = await r.request("cr-1"), await r.request("cr-2")
        self.assertEqual((s1.credit_title, s1.expires_text), ("A reset credit", "Wed 02 Dec 21:30 (20:30 UTC)"))
        self.assertEqual((s2.credit_title, s2.expires_text), ("Referral reset", "Thu 10 Dec 23:00 (22:00 UTC)"))
        self.assertNotEqual(s1.attempt_id, s2.attempt_id)
        self.set_fixture(credits=[{"id": "cr-3", "resetType": "codexRateLimits", "status": "available",
                                   "grantedAt": 1794000000, "expiresAt": None, "title": None, "description": None}])
        self.assertEqual((await r.request("cr-3")).expires_text, "no expiry")
        for plan, text in (("pro", "your weekly limit"), ("free", "your usage limits")):
            self.set_fixture(bucket={"planType": plan})
            self.assertEqual((await r.request("cr-1")).resets_text, text, plan)
        self.set_fixture(bucket={"planType": "go", "secondary": None,
                                 "primary": {"usedPercent": 30, "windowDurationMins": 43200, "resetsAt": 1796299200}})
        self.assertEqual((await r.request("cr-1")).resets_text, "your monthly limit")

    async def test_logs_carry_no_credit_key_or_account_data(self):
        r = await self.redeemer("slow-first-consume", consume_timeout=0.2)
        with self.assertLogs("tokenoia", "DEBUG") as logs:
            s = await r.request("cr-2")
            await r.confirm(s.attempt_id)
        text = "\n".join(logs.output)
        key = self.store.get_redeem_attempt(s.attempt_id).idempotency_key
        for secret in ("cr-2", key, "Referral", "@", "acct-123"):
            self.assertNotIn(secret, text)
        self.assertIn(s.attempt_id, text)

    async def test_concurrent_calls_restart_once(self):
        await self.redeemer("ok", checked=False)
        await self.provider.read(False)
        self.clock.advance(timedelta(minutes=61))
        a, b, account = await asyncio.gather(self.provider.read(False), self.provider.read(False),
                                             self.provider.check_account())
        # The calls ran one at a time: one restart, and no call ran into the old child while it was being stopped.
        self.assertEqual((a.health.ok, b.health.ok, account.ok, self.starts()), (True, True, True, 2))

    async def test_close_waits_for_a_call_in_progress(self):
        await self.redeemer("ok", checked=False)
        await self.provider.read(False)
        self.clock.advance(timedelta(minutes=61))
        read = asyncio.create_task(self.provider.read(False))
        await self.wait_until(lambda: "EOF" in self.log_text().splitlines())   # the restart is stopping the old child
        await self.provider.close()
        self.assertTrue((await read).health.ok)
        lines = self.log_text().splitlines()
        self.assertEqual((lines.count("START"), lines.count("EXIT")), (2, 2))   # close() stopped the new child too

    async def test_calls_after_close_start_no_child(self):
        await self.redeemer("ok", checked=False)
        await self.provider.read(False)
        await self.provider.close()
        s = await self.provider.read(True)
        self.assertEqual((s.health, s.windows), (CLOSED, ()))
        self.assertEqual(await self.provider.check_account(), CLOSED)
        await self.provider.maybe_restart()
        hook = []
        with self.assertRaisesRegex(ConnectionError, "^Tokenoia is shutting down"):
            await self.provider.consume("cr-1", KEY, before_send=lambda: hook.append("ran"))
        self.assertEqual((hook, self.consumes(), self.starts()), ([], [], 1))
        idle = self.make_provider("ok")   # closed before it ever started a child
        await idle.close()
        self.assertEqual((await idle.read(False)).health, CLOSED)
        self.assertEqual(self.starts(), 1)

    async def test_confirm_after_close_sends_nothing(self):
        r = await self.redeemer("slow")   # every answer 0.2 s late
        s = await r.request("cr-1")
        confirm = asyncio.create_task(r.confirm(s.attempt_id))
        await self.wait_until(lambda: self.reads() == 2)   # confirm's fresh read holds the provider lock
        await self.provider.close()   # next in line for the lock, ahead of the consume
        self.assertEqual(await confirm, ("not-eligible", CLOSED.message))
        self.assertEqual((self.state(s.attempt_id), self.consumes()), ("requested", []))
        lines = self.log_text().splitlines()
        self.assertEqual((lines.count("START"), lines.count("EXIT")), (1, 1))   # no child started after close()

    async def test_retry_after_close_sends_nothing_more(self):
        r = await self.redeemer("consume-silent", consume_timeout=0.5)
        s = await r.request("cr-1")
        confirm = asyncio.create_task(r.confirm(s.attempt_id))
        await self.wait_until(lambda: len(self.consumes()) == 1)   # the first send holds the provider lock
        await self.provider.close()   # next in line for the lock once the first send times out, ahead of the retry
        self.assertEqual(await confirm, ("unknown", UNKNOWN_MESSAGE))   # the first send may have gone through
        self.assertEqual((self.state(s.attempt_id), len(self.consumes())), ("unknown", 1))
        lines = self.log_text().splitlines()
        self.assertEqual((lines.count("START"), lines.count("EXIT")), (1, 1))

    async def test_cancel_while_waiting_for_the_provider_leaves_requested(self):
        r = await self.redeemer("slow")   # every answer 0.2 s late
        s = await r.request("cr-1")
        confirm = asyncio.create_task(r.confirm(s.attempt_id))
        await self.wait_until(lambda: self.reads() == 2)   # confirm's fresh read holds the provider lock
        other = asyncio.create_task(self.provider.read(False))   # next in line for the lock, ahead of the consume
        await self.wait_until(lambda: self.reads() == 3)   # it has the lock, and the consume waits behind it
        confirm.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await confirm
        await other
        self.assertEqual((self.state(s.attempt_id), self.consumes()), ("requested", []))   # it expires

    async def test_failed_start_before_the_send_leaves_requested(self):
        r = await self.redeemer("slow")   # every answer 0.2 s late
        s = await r.request("cr-1")
        confirm = asyncio.create_task(r.confirm(s.attempt_id))
        await self.wait_until(lambda: self.reads() == 2)   # confirm's fresh read holds the provider lock
        # Next in line for the lock, ahead of the consume: a restart (the child is past 60 minutes) that finds no codex
        # binary any more, so the consume finds no child and can't start one.
        self.clock.advance(timedelta(minutes=61))
        self.binary = None
        restart = asyncio.create_task(self.provider.maybe_restart())
        self.assertEqual(await confirm, ("not-eligible", "Codex isn't installed, or Tokenoia can't find it."))
        await restart
        self.assertEqual((self.state(s.attempt_id), self.consumes()), ("requested", []))   # it expires

    async def test_resent_nothing_to_reset_or_no_credit_is_unknown(self):
        # The earlier send may have spent the credit: on the retry after a timeout, and in resume_pending().
        for scenario in ("silent-first-nothing", "silent-first-no-credit"):
            r = await self.redeemer(scenario, consume_timeout=0.2)
            s = await r.request("cr-1")
            self.assertEqual(await r.confirm(s.attempt_id), ("unknown", UNKNOWN_MESSAGE), scenario)
            self.assertEqual(self.store.get_redeem_attempt(s.attempt_id).outcome, "unknown")
        for n, scenario in enumerate(("consume-nothing", "consume-no-credit")):
            r = await self.redeemer(scenario, checked=False)
            self.store.save_redeem_attempt(RedeemAttempt(f"at-{n}", "cr-1", KEY, "confirming", None, T0, T0))
            await r.resume_pending()
            a = self.store.get_redeem_attempt(f"at-{n}")
            self.assertEqual((a.state, a.outcome), ("unknown", "unknown"), scenario)
        self.assertEqual(len(self.consumes()), 6)   # two per confirm, one per resumed attempt

    async def test_no_credit_first_try(self):
        r = await self.redeemer("consume-no-credit")
        s = await r.request("cr-1")
        self.assertEqual(await r.confirm(s.attempt_id), ("noCredit", "No resets available."))
        self.assertEqual(self.state(s.attempt_id), "done")

    async def test_attempt_from_the_future_is_expired(self):
        r = await self.redeemer("consume-reset")
        s = await r.request("cr-1")
        self.clock.advance(timedelta(seconds=-1))   # the wall clock went back
        with self.assertRaises(KeyError):
            await r.confirm(s.attempt_id)
        self.assertEqual((self.consumes(), self.state(s.attempt_id)), ([], "requested"))


class RedeemStoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.dir / "t.db")
        self.addCleanup(self.store.close)

    def test_upgrades_a_version_2_database(self):
        path = self.dir / "v2.db"
        with closing(sqlite3.connect(path, autocommit=True)) as db:   # a database from before migration 3
            for version, script in enumerate(MIGRATIONS[:2], 1):
                db.executescript(script)
                db.execute(f"PRAGMA user_version = {version}")
            db.execute("INSERT INTO credits VALUES ('cr-1', NULL, NULL, ?, ?, 'available', 'codexRateLimits', ?)",
                       (to_iso(CR1.granted_at), to_iso(CR1.expires_at), to_iso(T0)))
        with closing(Store(path)) as store:
            store.save_redeem_attempt(RedeemAttempt("at-1", "cr-1", KEY, "requested", None, T0, T0))
            self.assertEqual((store.list_credits(), store.get_redeem_attempt("at-1").idempotency_key), ([CR1], KEY))
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (len(MIGRATIONS),))

    def test_round_trip_and_states(self):
        a = RedeemAttempt("at-1", "cr-1", KEY, "requested", None, T0, T0)
        b = RedeemAttempt("at-2", "cr-2", KEY[::-1], "confirming", None, T0 - timedelta(minutes=1), T0)
        self.store.save_redeem_attempt(a)
        self.store.save_redeem_attempt(b)
        self.assertEqual((self.store.get_redeem_attempt("at-1"), self.store.get_redeem_attempt("nope")), (a, None))
        done = RedeemAttempt("at-1", "cr-1", KEY, "done", "reset", T0, T0 + timedelta(seconds=5))
        self.store.save_redeem_attempt(done)
        self.assertEqual(self.store.get_redeem_attempt("at-1"), done)
        self.assertEqual((self.store.list_redeem_attempts("confirming"), self.store.list_redeem_attempts("done")),
                         ([b], [done]))
        self.assertEqual(self.store.list_redeem_attempts("requested"), [])

    def test_saved_attempt_keeps_its_credit_and_key(self):
        self.store.save_redeem_attempt(RedeemAttempt("at-1", "cr-1", KEY, "requested", None, T0, T0))
        self.store.save_redeem_attempt(RedeemAttempt("at-1", "cr-9", "other", "confirming", None, T0 + timedelta(1),
                                                     T0 + timedelta(seconds=1)))
        self.assertEqual(self.store.get_redeem_attempt("at-1"),
                         RedeemAttempt("at-1", "cr-1", KEY, "confirming", None, T0, T0 + timedelta(seconds=1)))
