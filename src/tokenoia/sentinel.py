"""The reset sentinel: it turns each provider read into events, and events into the notifications the user sees.

observe() gets the new snapshot (cur) with the provider's latest stored snapshot (prev) and its latest healthy one
(prev_ok). The window rules compare prev_ok with cur and run only when cur is healthy; in them, a window's previous
reading is the window of prev_ok with the same identity: provider, account, plan and window key. The health rules
compare prev with cur, and a missing prev counts as healthy.

Between calls the sentinel keeps only each provider's pending early-reset candidate. Everything else comes from prev
and prev_ok, so a restarted service carries on where it stopped.
"""
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo

from tokenoia.model import Credit, Event, Provider, ProviderSnapshot, Window, WindowKind
from tokenoia.notification import Notification
from tokenoia.timeutil import format_local, format_utc, parse_iso, to_iso

_LIMIT = 100        # the level of limit-reached
_NEAR_ZERO = 1      # a window at 1 % or less is as good as reset
_GUARD_BAND = timedelta(minutes=2)   # a drop read this close before resets_at, or later, is the scheduled reset
_EARLY_DROP = 10    # a drop of this many points or more starts an early-reset candidate...
_DROP_FROM = {Provider.CODEX: 3, Provider.CLAUDE: 2}   # ...and so does one to 1 % or less from at least this
_CONFIRM_AFTER = timedelta(seconds=60)
_REBOUND_MIN = 2    # a dropped window may climb back half its drop, and at least this many points, before it rebounds
_PROBLEM_AFTER = timedelta(minutes=15)

_WHY = {"redeemed": "a reset credit was used", "partial": "a partial reset"}
_WHY_GLOBAL = {Provider.CODEX: "no credit was used, so this looks like a reset by Codex",
               Provider.CLAUDE: "this looks like a reset by Claude, or a free reset you redeemed"}


def cycle(w: Window) -> str:
    """Name the window's cycle: to_iso of resets_at rounded to the nearest hour (half past rounds up), or "none".

    The rounding absorbs the second or so by which an anchored resets_at jitters between reads.
    """
    if w.resets_at is None:
        return "none"
    t = w.resets_at.astimezone(UTC) + timedelta(minutes=30)
    return to_iso(t.replace(minute=0, second=0, microsecond=0))


@dataclass(frozen=True)
class _Drop:
    """A window of an early-reset candidate, with its value before the drop and at it."""
    key: str
    kind: WindowKind
    label: str
    before: float
    after: float
    resets_at: datetime   # the reset that was due before the drop


@dataclass(frozen=True)
class _Candidate:
    """A drop that a later read confirms as an early reset, or shows to be a glitch."""
    taken_at: datetime            # the read with the drop
    data_as_of: datetime          # that read's data_as_of, which drops always have
    account: str | None
    plan: str | None
    credits_before: int | None    # credits_available of the read before the drop
    drops: tuple[_Drop, ...]


class Sentinel:
    """Detects events in the reads of every provider."""

    def __init__(self, thresholds: tuple[int, ...] = (80, 95)) -> None:
        # The levels a window can cross, lowest first. At a tie limit-reached comes last, so it counts as the higher.
        self._levels = [(t, "threshold") for t in sorted(thresholds)] + [(_LIMIT, "limit-reached")]
        self._pending: dict[Provider, _Candidate] = {}

    def observe(self, prev: ProviderSnapshot | None, cur: ProviderSnapshot, new_credits: Sequence[Credit] = (),
                prev_ok: ProviderSnapshot | None = None, first_inventory: bool = False) -> list[Event]:
        """Return the events that the read cur raises.

        new_credits are the credits this read stored for the first time. first_inventory says the credits table was
        empty before this read.
        """
        events = _health_events(prev, cur)
        if cur.health.ok:
            events += self._window_events(prev_ok, cur)
        events += _credit_events(cur, new_credits, first_inventory)
        return events

    def _window_events(self, prev_ok: ProviderSnapshot | None, cur: ProviderSnapshot) -> list[Event]:
        """Return the window events of the healthy read cur, and settle or start the provider's candidate."""
        same = (prev_ok is not None
                and (prev_ok.provider, prev_ok.account, prev_ok.plan) == (cur.provider, cur.account, cur.plan))
        previous = {w.key: w for w in prev_ok.windows} if same else {}
        # A provider has one candidate at most: neither a read while one is pending, nor the read that settles it,
        # starts another.
        was_pending = cur.provider in self._pending
        events = self._settle(cur)
        for w in cur.windows:
            events += self._level_events(previous.get(w.key), w, cur)
        # Drops count only between reads of the same account and plan, on dated data no older than prev_ok's, and
        # only in windows whose reset isn't due: there a drop is the scheduled reset.
        if same and cur.data_as_of is not None and (prev_ok.data_as_of is None or cur.data_as_of >= prev_ok.data_as_of):
            pairs = [(previous[w.key], w) for w in cur.windows
                     if w.key in previous and not _reset_due(previous[w.key], cur)]
            if _is_limit_change(pairs, prev_ok, cur):
                windows = [_row(pw.key, pw.label, pw.used_percent, cw.used_percent) for pw, cw in pairs]
                events.append(Event("limit-change", cur.provider, None, cur.taken_at, {"windows": windows},
                                    f"limit-change:{cur.provider.value}:{to_iso(cur.taken_at)}", False))
            elif not was_pending:
                self._start_candidate(pairs, prev_ok, cur)
        return events

    def _level_events(self, pw: Window | None, cw: Window, cur: ProviderSnapshot) -> list[Event]:
        """Return the scheduled-reset, threshold and limit-reached events of window cw, whose previous reading is pw."""
        p, events = cur.provider.value, []
        # Codex drift: at 1 % or less, a window's resets_at moves on every read. That is neither a reset nor a new
        # cycle.
        drift = pw is not None and pw.used_percent <= _NEAR_ZERO and cw.used_percent <= _NEAR_ZERO
        if pw is not None and not drift and _reset_due(pw, cur) and cw.used_percent < pw.used_percent:
            # Only a window at 100 % reached its limit. Codex's rate_limit_reached_type is one flag for the whole
            # bucket, so it can't say which window is full.
            reached = pw.used_percent >= _LIMIT
            # reset_at is when the reset was due, which a read after downtime finds long after.
            detail = {"label": cw.label, "used": cw.used_percent, "resets_at": _iso(cw.resets_at),
                      "limit_reached": reached, "reset_at": _iso(pw.resets_at)}
            events.append(Event("scheduled-reset", cur.provider, cw.key, cur.taken_at, detail,
                                f"scheduled-reset:{p}:{cw.key}:{cycle(pw)}", cw.kind is WindowKind.WEEKLY or reached))
        # Without a previous reading in this cycle, every level up to the window's value counts as crossed.
        same_cycle = pw is not None and (drift or cycle(pw) == cycle(cw))
        floor = pw.used_percent if same_cycle else float("-inf")
        crossed = [(t, kind) for t, kind in self._levels if floor < t <= cw.used_percent]
        this_cycle = cycle(cw)
        for i, (t, kind) in enumerate(crossed):
            if kind == "threshold":
                key = f"threshold:{p}:{cw.key}:{this_cycle}:{t}"
            else:
                key = f"limit-reached:{p}:{cw.key}:{this_cycle}"
            detail = {"label": cw.label, "used": cw.used_percent, "resets_at": _iso(cw.resets_at)}
            events.append(Event(kind, cur.provider, cw.key, cur.taken_at, detail, key, i == len(crossed) - 1))
        return events

    def _start_candidate(self, pairs: list[tuple[Window, Window]], prev_ok: ProviderSnapshot,
                         cur: ProviderSnapshot) -> None:
        """Make the windows that fell far enough the provider's pending candidate, if any did.

        Only windows with a resets_at qualify; the pairs hold none whose reset is due.
        """
        drops = tuple(_Drop(cw.key, cw.kind, cw.label, pw.used_percent, cw.used_percent, pw.resets_at)
                      for pw, cw in pairs
                      if pw.resets_at is not None
                      and (pw.used_percent - cw.used_percent >= _EARLY_DROP
                           or (cw.used_percent <= _NEAR_ZERO and pw.used_percent >= _DROP_FROM[cur.provider])))
        if drops:
            self._pending[cur.provider] = _Candidate(cur.taken_at, cur.data_as_of, cur.account, cur.plan,
                                                     prev_ok.credits_available, drops)

    def _settle(self, cur: ProviderSnapshot) -> list[Event]:
        """Settle the provider's pending candidate with the healthy read cur, when cur can.

        A change of account or plan discards it. A read whose data is undated, or no newer than the drop's (then it is
        the same server data), neither confirms nor rebounds it. Otherwise a dropped window that is missing, or back
        above its dropped value + max(2, half the drop), makes it a glitch, and a read at least 60 s after the drop
        confirms it as an early reset.
        """
        c = self._pending.get(cur.provider)
        if c is None:
            return []
        if (cur.account, cur.plan) != (c.account, c.plan):
            del self._pending[cur.provider]
            return []
        if cur.data_as_of is None or cur.data_as_of <= c.data_as_of:
            return []
        now = {w.key: w.used_percent for w in cur.windows}
        # Half the drop leaves room for work done since a real reset.
        rebound = any(d.key not in now or now[d.key] > d.after + max(_REBOUND_MIN, (d.before - d.after) / 2)
                      for d in c.drops)
        if not rebound and cur.taken_at - c.taken_at < _CONFIRM_AFTER:
            return []
        del self._pending[cur.provider]
        labelled = _labelled(c.drops)
        p, at = cur.provider.value, to_iso(c.taken_at)
        if rebound:   # the detail shows the drop that didn't hold
            detail = {"label": labelled.label, "windows": [_row(d.key, d.label, d.before, d.after) for d in c.drops]}
            return [Event("early-reset-glitch", cur.provider, labelled.key, cur.taken_at, detail,
                          f"early-reset-glitch:{p}:{at}", False)]
        detail = {"classification": _classify(c, cur), "label": labelled.label,
                  "windows": [_row(d.key, d.label, d.before, now[d.key]) for d in c.drops]}
        # Keyed by the reset that was due, which a second machine reads from the server too: its own read times
        # differ, and with them a key made of those, so both would notify.
        key = f"early-reset:{p}:{labelled.key}:{to_iso(labelled.resets_at)}"
        return [Event("early-reset", cur.provider, labelled.key, cur.taken_at, detail, key, True)]


def _reset_due(pw: Window, cur: ProviderSnapshot) -> bool:
    """Return whether pw's reset is due at the read cur: at resets_at, or up to 2 min before it by our clock, which
    may run behind the server's."""
    return pw.resets_at is not None and cur.taken_at >= pw.resets_at - _GUARD_BAND


def _is_limit_change(pairs: list[tuple[Window, Window]], prev_ok: ProviderSnapshot, cur: ProviderSnapshot) -> bool:
    """Return whether the paired windows all fell by about the same share, as when the limits grow.

    The pairs are the windows in both reads whose reset isn't due. That takes at least 2 of them, each dropped and
    still above 1 %, with cur/prev ratios from 0.1 to 0.9 that lie within 0.10 of each other, and credits that didn't
    fall.
    """
    if len(pairs) < 2 or not all(_NEAR_ZERO < cw.used_percent < pw.used_percent for pw, cw in pairs):
        return False
    ratios = [cw.used_percent / pw.used_percent for pw, cw in pairs]
    # The tolerance keeps a spread of exactly 0.10 within, which float subtraction can push a hair above.
    return (all(0.1 <= r <= 0.9 for r in ratios) and max(ratios) - min(ratios) <= 0.10 + 1e-9
            and not _fell(prev_ok.credits_available, cur.credits_available))


def _labelled(drops: tuple[_Drop, ...]) -> _Drop:
    """Return the window an early reset is labelled with: the dropped weekly window, or else the largest drop."""
    weekly = [d for d in drops if d.kind is WindowKind.WEEKLY]
    return max(weekly or drops, key=lambda d: d.before - d.after)


def _classify(c: _Candidate, cur: ProviderSnapshot) -> str:
    """Return "redeemed" when credits fell between the read before the drop and cur, the confirming read; "partial"
    when the dropped windows are all 5-hour, or all model-weekly; otherwise "global"."""
    if _fell(c.credits_before, cur.credits_available):
        return "redeemed"
    kinds = {d.kind for d in c.drops}
    return "partial" if kinds in ({WindowKind.FIVE_HOUR}, {WindowKind.MODEL_WEEKLY}) else "global"


def _fell(before: int | None, after: int | None) -> bool:
    """Return whether the credits fell: both counts are known and the later one is lower."""
    return before is not None and after is not None and after < before


def _health_events(prev: ProviderSnapshot | None, cur: ProviderSnapshot) -> list[Event]:
    """Return the source-recovered or source-problem event that cur raises, if any."""
    p = cur.provider
    if cur.health.ok:
        if prev is None or prev.health.ok:
            return []
        code = prev.health.code
        return [Event("source-recovered", p, None, cur.taken_at, {"code": code},
                      f"source-recovered:{p.value}:{code}:{to_iso(_since(prev))}", False)]
    if not _problem_due(prev, cur):
        return []
    code = cur.health.code
    return [Event("source-problem", p, None, cur.taken_at, {"code": code, "message": cur.health.message},
                  f"source-problem:{p.value}:{code}:{to_iso(_since(cur))}", True)]


def _problem_due(prev: ProviderSnapshot | None, cur: ProviderSnapshot) -> bool:
    """Return whether the unhealthy read cur is the one that reports its episode, (code, since), as a problem.

    no-binary, sign-in-* and update-* are reported at the episode's first read; other codes at the first read where
    the code has held for 2 reads in a row or for 15 min. The Service dates an episode from its first read, so a read
    taken later than its since is not the first.
    """
    code, since = cur.health.code, _since(cur)
    in_episode = prev is not None and not prev.health.ok and (prev.health.code, _since(prev)) == (code, since)
    if code == "no-binary" or code.startswith(("sign-in-", "update-")):
        return not in_episode
    if in_episode:
        return prev.taken_at <= since   # prev was the first read, so cur is the second in a row
    return cur.taken_at - since >= _PROBLEM_AFTER


def _since(s: ProviderSnapshot) -> datetime:
    return s.health.since if s.health.since is not None else s.taken_at


def _credit_events(cur: ProviderSnapshot, new_credits: Sequence[Credit], first_inventory: bool) -> list[Event]:
    """Return a new-credit event per new available credit, and on the first inventory one credit-inventory event.

    On the first inventory the new-credit events stay quiet: the credit-inventory event sums them up.
    """
    available = [c for c in new_credits if c.status == "available"]
    events = [Event("new-credit", cur.provider, None, cur.taken_at,
                    {"title": c.title, "expires_at": _iso(c.expires_at)}, f"new-credit:{c.id}", not first_inventory)
              for c in available]
    if first_inventory and available:
        expiries = [c.expires_at for c in available if c.expires_at is not None]
        detail = {"count": len(available), "next_expires_at": _iso(min(expiries)) if expiries else None}
        events.append(Event("credit-inventory", cur.provider, None, cur.taken_at, detail,
                            f"credit-inventory:{cur.provider.value}", True))
    return events


def event_notification(event: Event, tz: tzinfo | None = None) -> Notification | None:
    """Return the notification for the event, or None when the event doesn't notify.

    Times show in tz, or in the system's local zone when tz is None, each followed by UTC.
    """
    if not event.notify:
        return None
    title, body = _COPY[event.kind](event, event.provider.display, tz)
    return Notification(event.key, title, body)


def _threshold_copy(e: Event, name: str, tz: tzinfo | None) -> tuple[str, str]:
    return f"{name} {e.detail['label'].lower()} limit at {round(e.detail['used'])} %", _resets(e, tz)


def _limit_reached_copy(e: Event, name: str, tz: tzinfo | None) -> tuple[str, str]:
    return f"{name} {e.detail['label'].lower()} limit reached", _resets(e, tz)


def _resets(e: Event, tz: tzinfo | None) -> str:
    resets_at = e.detail["resets_at"]
    return f"It resets {_when(resets_at, tz)}." if resets_at is not None else "No reset time reported."


def _scheduled_reset_copy(e: Event, name: str, tz: tzinfo | None) -> tuple[str, str]:
    d = e.detail
    title = f"{name} {d['label'].lower()} limit is back" if d["limit_reached"] else f"{name} weekly limit has reset"
    return title, f"You're at {round(d['used'])} % again."


def _early_reset_copy(e: Event, name: str, tz: tzinfo | None) -> tuple[str, str]:
    d = e.detail
    [row] = [r for r in d["windows"] if r["key"] == e.window_key]   # the labelled window
    why = _WHY_GLOBAL[e.provider] if d["classification"] == "global" else _WHY[d["classification"]]
    return (f"{name} {d['label'].lower()} limit was reset early",
            f"Usage went from {round(row['from'])} % to {round(row['to'])} % ({why}).")


def _new_credit_copy(e: Event, name: str, tz: tzinfo | None) -> tuple[str, str]:
    d = e.detail
    if d["expires_at"] is None:
        return "New Codex reset credit", "It doesn't expire."
    return "New Codex reset credit", f"{d['title'] or 'A reset credit'} expires {_when(d['expires_at'], tz)}."


def _credit_inventory_copy(e: Event, name: str, tz: tzinfo | None) -> tuple[str, str]:
    count, next_expires_at = e.detail["count"], e.detail["next_expires_at"]
    if count == 1:
        body = "It doesn't expire." if next_expires_at is None else f"It expires {_when(next_expires_at, tz)}."
        return "1 unused Codex reset credit", body
    body = "None of them expire." if next_expires_at is None else f"The next expires {_when(next_expires_at, tz)}."
    return f"{count} unused Codex reset credits", body


def _source_problem_copy(e: Event, name: str, tz: tzinfo | None) -> tuple[str, str]:
    return f"Tokenoia can't read {name} usage", e.detail["message"]


def _when(iso: str, tz: tzinfo | None) -> str:
    t = parse_iso(iso)
    return f"{format_local(t, tz)} ({format_utc(t)})"


_COPY: dict[str, Callable[[Event, str, tzinfo | None], tuple[str, str]]] = {
    "threshold": _threshold_copy, "limit-reached": _limit_reached_copy, "scheduled-reset": _scheduled_reset_copy,
    "early-reset": _early_reset_copy, "new-credit": _new_credit_copy, "credit-inventory": _credit_inventory_copy,
    "source-problem": _source_problem_copy,
}


def _row(key: str, label: str, before: float, after: float) -> dict:
    return {"key": key, "label": label, "from": before, "to": after}


def _iso(dt: datetime | None) -> str | None:
    return None if dt is None else to_iso(dt)
