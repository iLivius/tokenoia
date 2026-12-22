"""The service wired to its providers: the flow per read, publishing between reads, the delivery gate, credit reminders,
scheduling, binaries, the D-Bus handlers and shutdown. The providers, the API and the clocks are fakes; nothing here
starts a real claude or codex, or touches a bus.
"""
import asyncio
import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from collections import deque
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from time import tzset
from unittest import mock
from zoneinfo import ZoneInfo

from tokenoia.config import Config, QuietHours
from tokenoia.model import HEALTH_OK, Credit, Health, Offer, Provider, ProviderSnapshot, SharedItem, Window, WindowKind
from tokenoia.notifier import RecordingNotifier
from tokenoia.providers.binaries import FoundBinary, find_claude_binaries, older_claude_copies, pick_claude
from tokenoia.providers.codex_redeem import RedeemSummary
from tokenoia.service import Service, with_service_path
from tokenoia.shared import SHARED_FILE, SharedDoc, SharedSync, merge, read_shared, write_shared
from tokenoia.store import Store
from tokenoia.timeutil import FakeClock, to_iso

CLAUDE, CODEX = Provider.CLAUDE, Provider.CODEX
T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
R = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)   # when the weekly windows reset
WEEK = timedelta(days=7)
BERLIN = ZoneInfo("Europe/Berlin")
SHUTTING_DOWN = Health(False, "unavailable", "Tokenoia is shutting down, so it no longer reads Codex.")


def weekly(used, resets_at=R, key="codex:10080"):
    return Window(key, WindowKind.WEEKLY, "Weekly", float(used), resets_at, 10080, True)


def snap_weekly(used, resets_at=R, credits_available=None):
    """A healthy Codex read holding only the weekly window."""
    return ProviderSnapshot(CODEX, T0, T0, "acct", "plus", (weekly(used, resets_at),), None, credits_available, {},
                            HEALTH_OK, "app-server")


def snap_codex(five_used, weekly_used, five_resets, weekly_resets):
    """A healthy Codex read holding the 5-hour and the weekly window."""
    five = Window("codex:300", WindowKind.FIVE_HOUR, "5-hour", float(five_used), five_resets, 300)
    return replace(snap_weekly(weekly_used, weekly_resets), windows=(five, weekly(weekly_used, weekly_resets)))


def credit(expires, credit_id="cr-1"):
    return Credit(credit_id, "Referral reset", None, T0 - timedelta(days=1), expires, "available", "codexRateLimits")


def snap_with_credit(expires, available):
    """A healthy full Codex read listing one available credit."""
    return replace(snap_weekly(10, credits_available=available), credits=(credit(expires),))


def snap_claude(used, resets_at=R):
    """A healthy Claude read holding only the weekly window."""
    return ProviderSnapshot(CLAUDE, T0, T0, None, "max", (weekly(used, resets_at, "weekly_all"),), None, None, {},
                            HEALTH_OK, "get_usage")


def unhealthy(code, retry_at=None, message=None):
    """An unhealthy read as the providers return it: no windows, no data. The fakes file it under their provider."""
    return ProviderSnapshot(CLAUDE, T0, None, None, None, (), None, None, {},
                            Health(False, code, message or f"The source reports {code}.", retry_at), "none")


async def wait_until(predicate, timeout=2.0):
    """Poll predicate every 10 ms until it holds; fail after timeout seconds."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("the condition never held")
        await asyncio.sleep(0.01)


class FakeProvider:
    """Answers read() with the queued snapshots, stamped with the clock's time at the end of the read and filed under
    its provider. An empty queue repeats the last snapshot, or the healthy default. calls, shared between the fakes
    and the stub API of one test, logs the shutdown steps."""

    def __init__(self, provider, clock, default, calls):
        self.provider = provider
        self.clock = clock
        self.calls = calls
        self.reads = 0
        self.closed = False
        self.close_delay = 0
        self.close_error = None
        self._queue = deque()
        self._last = default

    def queue(self, *snaps, delay=0):
        self._queue.extend((snap, delay) for snap in snaps)

    async def _next(self):
        self.reads += 1
        snap, delay = self._queue.popleft() if self._queue else (self._last, 0)
        self._last = snap
        if delay:
            try:
                await asyncio.sleep(delay)
            except asyncio.CancelledError:
                self.calls.append(f"{self.provider} read cancelled")
                raise
        now = self.clock.now()
        return replace(snap, provider=self.provider, taken_at=now,
                       data_as_of=None if snap.data_as_of is None else now)

    async def close(self):
        self.calls.append(f"{self.provider} close")
        if self.close_delay:
            await asyncio.sleep(self.close_delay)
        if self.close_error is not None:
            raise self.close_error
        self.closed = True


class FakeClaude(FakeProvider):
    def __init__(self, clock, calls):
        super().__init__(CLAUDE, clock, snap_claude(10), calls)

    async def read(self):
        return await self._next()


class FakeCodex(FakeProvider):
    def __init__(self, clock, calls):
        super().__init__(CODEX, clock, snap_weekly(10), calls)
        self.detail_reads = 0
        self.account = HEALTH_OK
        self.account_checks = 0
        self.restarts = 0
        self.on_notification = None

    async def read(self, with_credit_details):
        if with_credit_details:
            self.detail_reads += 1
        return await self._next()

    async def check_account(self):
        self.account_checks += 1
        return self.account

    async def maybe_restart(self):
        self.restarts += 1


class FailingNotifier(RecordingNotifier):
    """A RecordingNotifier whose next fail_next sends return None and record nothing."""

    def __init__(self):
        super().__init__()
        self.fail_next = 0

    def send(self, n):
        if self.fail_next > 0:
            self.fail_next -= 1
            return None
        return super().send(n)


class FakeMonotonic:
    def __init__(self):
        self.value = 1000.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class StubApi:
    """Keeps what the service emits (checked to be JSON-ready), and logs close() and cancel_pending() in calls."""

    def __init__(self, calls):
        self.calls = calls
        self.snapshot_changed = []
        self.events = []
        self.tray_changed = []
        self.cancel_error = None

    def emit_snapshot_changed(self, doc):
        self.snapshot_changed.append(json.loads(json.dumps(doc)))

    def emit_event(self, event):
        self.events.append(json.loads(json.dumps(event)))

    def emit_tray_changed(self, doc):
        self.tray_changed.append(json.loads(json.dumps(doc)))

    def close(self):
        self.calls.append("api.close")

    async def cancel_pending(self):
        self.calls.append("api.cancel_pending")
        if self.cancel_error is not None:
            raise self.cancel_error


class FakeRedeemer:
    def __init__(self, codex):
        self.codex = codex
        self.request_error = None
        self.confirm_error = None
        self.confirmed = []
        self.resumed_after_reads = None

    async def request(self, credit_id):
        if self.request_error is not None:
            raise self.request_error
        return RedeemSummary("att-1", "Referral reset", "Thu 03 Dec 13:00 (12:00 UTC)", "your weekly limit")

    async def confirm(self, attempt_id):
        if self.confirm_error is not None:
            raise self.confirm_error
        self.confirmed.append(attempt_id)
        return "reset", "Reset done. Your Codex limits are back."

    async def resume_pending(self):
        self.resumed_after_reads = self.codex.reads


class ServiceFlowTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.dir / "t.db")
        self.addCleanup(self.store.close)
        self.clock = FakeClock(T0)
        self.monotonic = FakeMonotonic()
        self.notifier = FailingNotifier()
        self.calls = []
        self.api = StubApi(self.calls)
        self.claude = FakeClaude(self.clock, self.calls)
        self.codex = FakeCodex(self.clock, self.calls)
        self.state_json = self.dir / "run" / "state.json"
        self.services = []
        self.svc = self.make()

    async def asyncTearDown(self):
        for svc in self.services:
            await svc.close()

    def make(self, shared_primary_age=None, shared=False, tz=BERLIN, **kwargs):
        """Build a Service from Config fields and Service keywords. shared_primary_age writes a primary heartbeat of
        another machine, that old, into a shared folder; shared gives a shared folder without one."""
        fields = {name: kwargs.pop(name) for name in list(kwargs) if name in Config.__dataclass_fields__}
        fields.setdefault("claude_helper_mode", "long-lived")
        sync = None
        if shared or shared_primary_age is not None:
            folder = self.dir / "shared"
            folder.mkdir(exist_ok=True)
            if shared_primary_age is not None:
                beat = SharedDoc(heartbeats={"m2": ("primary", self.clock.now() - shared_primary_age)})
                write_shared(folder / SHARED_FILE, beat, "m2")
            fields["shared_folder"] = folder
            sync = self.sync = SharedSync(folder, self.store, "m1", fields.get("role", "primary"), self.clock)
        keywords = {"claude": self.claude, "codex": self.codex, "api": self.api, "monotonic": self.monotonic,
                    "state_json": self.state_json, "machine_id": "m1", "shared": sync, **kwargs}
        svc = Service(Config(**fields), self.store, self.notifier, self.clock, tz, **keywords)
        self.services.append(svc)
        return svc

    def advance(self, delta):
        """Move the wall clock and the monotonic clock together, as time passes without a suspend."""
        self.clock.advance(delta)
        self.monotonic.advance(delta.total_seconds())

    def advance_to(self, t):
        self.advance(t - self.clock.now())

    def titles(self):
        return [n.title for n in self.notifier.sent]

    def use_zone(self, zone):
        """Set TZ, the system zone, until the test ends."""
        old = os.environ.get("TZ")

        def restore():
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            tzset()

        self.addCleanup(restore)
        os.environ["TZ"] = zone

    def executable(self, name, body=""):
        path = self.dir / "bin" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)
        return path

    # --- the brief's tests ---

    def test_an_interval_floor_is_logged(self):
        with self.assertLogs("tokenoia.service", "WARNING") as logs:
            self.make(claude_interval_minutes=2)
        self.assertEqual([r.getMessage() for r in logs.records],
                         ["[claude] interval_minutes = 2 is below the least, 5: Claude is read every 5 minutes"])
        with self.assertNoLogs("tokenoia.service", "WARNING"):
            self.make()

    async def test_codex_threshold_flow(self):
        self.codex.queue(snap_weekly(70), snap_weekly(81))
        await self.svc.read_now(CODEX)
        await self.svc.read_now(CODEX)
        self.assertEqual([n.title for n in self.notifier.sent], ["Codex weekly limit at 81 %"])
        self.assertEqual(json.loads(self.state_json.read_text())["providers"]["codex"]["windows"][0]["used_percent"],
                         81.0)
        self.assertEqual(len(self.api.snapshot_changed), 2)

    async def test_claude_problem_notifies_once(self):
        self.claude.queue(unhealthy("update-claude"), unhealthy("update-claude"))
        await self.svc.read_now(CLAUDE)
        await self.svc.read_now(CLAUDE)
        self.assertEqual([n.title for n in self.notifier.sent], ["Tokenoia can't read Claude usage"])

    async def test_provider_credits_drive_reminders(self):
        self.codex.queue(snap_with_credit(expires=self.clock.now() + timedelta(hours=23), available=1))
        await self.svc.read_now(CODEX, with_credit_details=True)
        self.svc.tick()
        titles = [n.title for n in self.notifier.sent]
        self.assertIn("Codex reset credit expires in 23 h", titles)
        self.assertNotIn("New Codex reset credit", titles)   # first inventory
        self.assertIn("1 unused Codex reset credit", titles)   # the first-inventory summary

    async def test_no_credit_reminder_while_count_is_zero(self):
        self.store.sync_credits([credit(self.clock.now() + timedelta(hours=23))], self.clock.now())
        self.store.add_snapshot(snap_weekly(10, credits_available=0))
        self.assertEqual(self.svc.tick(), [])
        self.assertEqual(self.notifier.sent, [])
        await asyncio.sleep(0.05)
        self.assertEqual(self.codex.reads, 0)   # no full read either: there is nothing to remind about
        self.assertEqual(self.make(codex=None).tick(), [])   # the stored credits don't count against the count

    async def test_spent_credit_dropped_before_reminder(self):
        self.codex.queue(snap_with_credit(expires=self.clock.now() + timedelta(hours=24, minutes=5), available=1),
                         replace(snap_weekly(10, credits_available=0), credits=()))
        await self.svc.read_now(CODEX, with_credit_details=True)
        self.advance(timedelta(minutes=10))
        self.assertEqual(self.svc.tick(), [])   # the inventory is 10 min old: a full read goes first
        await wait_until(lambda: self.codex.detail_reads == 2)
        self.assertEqual(self.svc.tick(), [])
        self.assertEqual(self.store.list_credits(), [])
        self.assertEqual(self.titles(), ["1 unused Codex reset credit"])   # from the first read; no reminder

    async def test_secondary_with_fresh_primary_is_quiet(self):
        svc = self.make(role="secondary", shared_primary_age=timedelta(minutes=5))
        self.codex.queue(snap_weekly(70), snap_weekly(81))
        await svc.read_now(CODEX)
        await svc.read_now(CODEX)
        self.assertEqual(self.notifier.sent, [])
        self.assertEqual([e.kind for e in self.store.list_events(T0 - timedelta(days=1))], ["threshold"])

    async def test_reset_across_unhealthy_read(self):
        self.codex.queue(snap_weekly(90, resets_at=R), unhealthy("unavailable"), unhealthy("unavailable"),
                         snap_weekly(0, resets_at=R + WEEK))
        self.advance_to(R - timedelta(hours=1))
        await self.svc.read_now(CODEX)
        self.advance_to(R - timedelta(minutes=30))
        await self.svc.read_now(CODEX)   # held back for a second read
        self.advance_to(R - timedelta(minutes=28))
        await self.svc.read_now(CODEX)
        latest = self.store.latest_snapshot(CODEX)
        self.assertEqual((latest.windows, latest.data_as_of, latest.health.since),
                         ((), R - timedelta(hours=1), R - timedelta(minutes=28)))
        self.advance_to(R + timedelta(minutes=5))
        await self.svc.read_now(CODEX)
        # One scheduled reset and no early reset, plus the source-recovered that ends the unhealthy read.
        self.assertEqual(sorted(e.kind for e in self.store.list_events(R)), ["scheduled-reset", "source-recovered"])

    async def test_reset_found_after_downtime_is_not_announced(self):
        # The service was off when the weekly limit reset: news of it more than 6 h after the reset is stale.
        self.codex.queue(snap_weekly(90, resets_at=R), snap_weekly(0, resets_at=R + WEEK),
                         snap_weekly(95, resets_at=R + WEEK), snap_weekly(0, resets_at=R + 2 * WEEK))
        self.advance_to(R - timedelta(hours=1))
        await self.svc.read_now(CODEX)
        self.advance_to(R + timedelta(days=3))
        await self.svc.read_now(CODEX)
        self.assertEqual([e.kind for e in self.store.list_events(R)], ["scheduled-reset"])   # recorded
        self.assertNotIn("Codex weekly limit has reset", self.titles())
        # Within 6 h of the reset, the news still goes out, also after a read held back by quiet hours or a failure.
        self.advance_to(R + WEEK - timedelta(hours=1))
        await self.svc.read_now(CODEX)
        self.advance_to(R + WEEK + timedelta(hours=5, minutes=50))
        await self.svc.read_now(CODEX)
        self.assertEqual(self.titles().count("Codex weekly limit has reset"), 1)

    async def test_held_reset_news_expires_six_hours_after_the_reset(self):
        self.codex.queue(snap_weekly(90, resets_at=R), snap_weekly(0, resets_at=R + WEEK))
        self.advance_to(R - timedelta(hours=1))
        await self.svc.read_now(CODEX)
        self.advance_to(R + timedelta(hours=5))
        self.notifier.fail_next = 1   # held for a retry
        await self.svc.read_now(CODEX)
        self.assertNotIn("Codex weekly limit has reset", self.titles())
        self.advance_to(R + timedelta(hours=6, minutes=1))   # 6 h after the reset, not after the read
        self.svc.tick()
        self.assertNotIn("Codex weekly limit has reset", self.titles())

    async def test_concurrent_reads_share_one(self):
        self.claude.queue(snap_claude(30), delay=0.1)
        a, b = await asyncio.gather(self.svc.read_now(CLAUDE), self.svc.read_now(CLAUDE))
        self.assertEqual((self.claude.reads, a), (1, b))

    async def test_full_read_needs_a_full_read_in_flight(self):
        self.codex.queue(snap_weekly(30), snap_weekly(31), delay=0.1)
        routine, full = await asyncio.gather(self.svc.read_now(CODEX), self.svc.read_now(CODEX, True))
        # The full read ran after the routine one.
        self.assertEqual((self.codex.reads, self.codex.detail_reads), (2, 1))
        self.assertEqual(([w.used_percent for w in routine.windows], [w.used_percent for w in full.windows]),
                         ([30.0], [31.0]))
        self.codex.queue(snap_weekly(32), delay=0.1)
        full, routine = await asyncio.gather(self.svc.read_now(CODEX, True), self.svc.read_now(CODEX))
        self.assertEqual((self.codex.reads, self.codex.detail_reads, routine), (3, 2, full))   # one full read for both

    async def test_restart_respects_claude_cadence(self):
        self.store.set_meta("last_read_started:claude", to_iso(self.clock.now() - timedelta(minutes=3)))
        await self.svc.start()
        self.svc.tick()
        await asyncio.sleep(0.1)
        self.assertEqual(self.claude.reads, 0)
        self.clock.advance(timedelta(minutes=7))
        self.svc.tick()
        await wait_until(lambda: self.claude.reads == 1)

    async def test_failed_event_send_retried_next_tick(self):
        self.notifier.fail_next = 1
        self.codex.queue(snap_weekly(70), snap_weekly(81))
        with mock.patch.object(self.store, "record_sent", wraps=self.store.record_sent) as record:
            await self.svc.read_now(CODEX)
            await self.svc.read_now(CODEX)
            self.assertEqual(self.notifier.sent, [])
            self.clock.advance(timedelta(minutes=1))
            self.assertEqual([n.title for n in self.svc.tick()], ["Codex weekly limit at 81 %"])
            self.clock.advance(timedelta(minutes=1))
            self.assertEqual(self.svc.tick(), [])
        [e] = self.store.list_events(T0 - timedelta(days=1))
        # The key is recorded once, after the send that worked.
        self.assertEqual([list(c.args[0]) for c in record.call_args_list], [[e.key]])

    async def test_held_event_expires_with_its_window(self):
        svc = self.make(quiet_hours=QuietHours(time(22, 30), time(7, 30)))
        self.advance(timedelta(hours=15))   # 02:00 in Berlin
        five_resets = self.clock.now() + timedelta(hours=1)   # 03:00 in Berlin
        weekly_resets = self.clock.now() + timedelta(days=5)
        self.codex.queue(snap_codex(70, 70, five_resets, weekly_resets), snap_codex(81, 85, five_resets, weekly_resets))
        await svc.read_now(CODEX)
        await svc.read_now(CODEX)
        sent = []
        while self.clock.now() <= datetime(2026, 11, 29, 6, 31, tzinfo=UTC):   # every minute until 07:31 in Berlin
            sent += [n.title for n in svc.tick()]
            self.advance(timedelta(minutes=1))
            await asyncio.sleep(0)
        self.assertEqual(sent, ["Codex weekly limit at 85 %"])
        self.assertEqual(self.titles(), sent)

    async def night(self, svc, until):
        """Tick every minute until `until`, letting scheduled reads run; return the titles sent."""
        sent = []
        while self.clock.now() <= until:
            sent += [n.title for n in svc.tick()]
            self.advance(timedelta(minutes=1))
            await asyncio.sleep(0)
        return sent

    async def test_held_problem_waits_while_it_lasts(self):
        svc = self.make(quiet_hours=QuietHours(time(22, 30), time(7, 30)))
        self.advance(timedelta(hours=12))   # 23:00 in Berlin: the sign-in expires
        self.claude.queue(unhealthy("sign-in-expired"))
        await svc.read_now(CLAUDE)
        # Still signed out in the morning: the notification comes then, not dropped 6 h after the night's read.
        sent = await self.night(svc, datetime(2026, 11, 29, 6, 31, tzinfo=UTC))   # until 07:31 in Berlin
        self.assertEqual(sent, ["Tokenoia can't read Claude usage"])

    async def test_held_problem_dropped_when_it_recovers(self):
        svc = self.make(quiet_hours=QuietHours(time(22, 30), time(7, 30)))
        self.advance(timedelta(hours=15))   # 02:00 in Berlin
        self.claude.queue(unhealthy("sign-in-expired"))
        await svc.read_now(CLAUDE)
        self.advance(timedelta(hours=1))   # 03:00: signed in again
        self.claude.queue(snap_claude(30))
        with self.assertLogs("tokenoia.gate", "INFO") as logs:
            await svc.read_now(CLAUDE)
        self.assertTrue(any("Dropped source-problem:claude:sign-in-expired:" in line and "the problem is over" in line
                            for line in logs.output))
        sent = await self.night(svc, datetime(2026, 11, 29, 6, 31, tzinfo=UTC))
        self.assertNotIn("Tokenoia can't read Claude usage", sent)
        self.assertNotIn("Tokenoia can't read Claude usage", self.titles())

    async def test_refresh_refused_with_seconds_left(self):
        await self.svc.read_now(CLAUDE)
        self.clock.advance(timedelta(minutes=1))
        self.assertEqual(self.svc.refresh("claude"), (False, 60))
        self.clock.advance(timedelta(minutes=1))
        self.assertEqual(self.svc.refresh("claude"), (True, 0))
        await wait_until(lambda: self.claude.reads == 2)
        on_demand = self.make(claude_helper_mode="on-demand")
        self.clock.advance(timedelta(minutes=5))
        self.assertEqual(on_demand.refresh("claude"), (False, 600))   # 15 min after the read refresh started
        self.claude.queue(unhealthy("rate-limited", retry_at=self.clock.now() + timedelta(minutes=30)))
        await self.svc.read_now(CLAUDE)
        self.assertEqual(self.svc.refresh("claude"), (False, 1800))

    async def test_an_accepted_refresh_holds_the_next_back_at_once(self):
        # Its read starts a moment later, in a task of its own: a call before then is refused all the same.
        self.assertEqual(self.svc.refresh("claude"), (True, 0))
        self.assertEqual(self.svc.refresh("claude"), (False, 120))
        self.assertEqual(self.claude.reads, 0)
        await wait_until(lambda: self.claude.reads == 1)
        self.assertEqual(self.svc.refresh("claude"), (False, 120))

    async def test_a_backward_clock_step_keeps_the_reads_going(self):
        # Booting another system that keeps the hardware clock in local time, then this one again, can set the clock
        # back an hour. The reads due then were due an hour later by the new clock: they stopped for that hour.
        await self.svc.start()
        await wait_until(lambda: self.codex.reads == 1 and self.claude.reads == 1)
        self.svc.tick()
        self.clock.advance(timedelta(hours=-1))   # the wall clock only: no time passed
        with self.assertLogs("tokenoia.service", "INFO") as logs:
            self.svc.tick()
        self.assertIn("The clock went back 60 min: the reads keep their pace", [r.getMessage() for r in logs.records])
        self.advance(timedelta(minutes=10))
        self.svc.tick()
        await wait_until(lambda: self.claude.reads == 2)   # ten minutes after the first, as without the step
        self.assertGreaterEqual(self.codex.reads, 2)

    async def test_a_backward_clock_step_doesnt_refuse_refreshes(self):
        # The last read started "in the future": it held every refresh back until the clock had caught up with it.
        await self.svc.read_now(CLAUDE)
        self.clock.advance(timedelta(hours=-1))
        self.advance(timedelta(minutes=2))
        self.assertEqual(self.svc.refresh("claude"), (True, 0))
        await wait_until(lambda: self.claude.reads == 2)
        self.assertEqual(self.store.latest_snapshot(CLAUDE).taken_at, T0 + timedelta(hours=-1, minutes=2))

    async def test_a_backward_clock_step_keeps_a_held_back_failures_second_read(self):
        # A read that failed before the network was up waits 2 min for its second read. With the clock set back an
        # hour meanwhile, that second read, failing too, was held back as well, as one that came too early: no read
        # followed for the hour, and the failure never showed.
        await self.svc.start()
        await wait_until(lambda: self.claude.reads == 1)
        self.svc.tick()
        self.claude.queue(unhealthy("unavailable"), unhealthy("unavailable"))
        await self.svc.read_now(CLAUDE)   # held back: Claude showed no problem
        self.clock.advance(timedelta(hours=-1))   # the wall clock only: no time passed
        self.svc.tick()
        for _ in range(2):
            self.advance(timedelta(minutes=1))
            self.svc.tick()
        await wait_until(lambda: self.claude.reads == 3 and not self.svc._reading)
        latest = self.store.latest_snapshot(CLAUDE)
        self.assertEqual((latest.health.code, latest.taken_at), ("unavailable", T0 + timedelta(hours=-1, minutes=2)))
        self.assertEqual(self.svc._next_due[CLAUDE] - latest.taken_at, timedelta(minutes=20))   # the error backoff

    async def test_a_backward_clock_step_lets_an_update_bring_a_codex_read_forward(self):
        # A rate-limits update without usable limits brings the next Codex read forward to 60 s after the last read.
        # By the clock before the step, that read ended an hour ahead, so the update brought nothing forward.
        await self.svc.start()
        await wait_until(lambda: self.codex.reads == 1)
        self.svc.tick()
        self.clock.advance(timedelta(hours=-1))
        self.svc.tick()
        self.advance(timedelta(minutes=2))
        self.svc.tick()
        self.codex.on_notification("account/rateLimits/updated", {"rateLimits": {"limitId": "other"}})
        await wait_until(lambda: self.codex.reads == 2)   # now, not 3 min later, when the read is due

    async def test_prune_at_startup_and_daily(self):
        with mock.patch.object(self.store, "prune") as prune:
            await self.svc.start()
            self.clock.advance(timedelta(hours=24))
            self.svc.tick()
        self.assertEqual(prune.call_count, 2)

    async def test_close_closes_providers(self):
        await self.svc.start()
        await self.svc.close()
        self.assertEqual((self.claude.closed, self.codex.closed), (True, True))

    async def test_wall_clock_jump_triggers_refresh(self):    # Review Focus 1
        self.svc.tick()
        self.clock.advance(timedelta(hours=3))
        self.monotonic.advance(60)
        self.svc.tick()
        await wait_until(lambda: (self.codex.reads, self.claude.reads) == (1, 1))

    async def test_old_copy_warning_once(self):
        scans = []
        svc = self.make(binaries=lambda: scans.append(1) or [FoundBinary(Path("/x/claude"), (2, 1, 226), "native")])
        svc.tick()
        await wait_until(lambda: svc.warnings() != [])
        svc.tick()
        svc.tick()
        self.assertEqual(len(scans), 1)   # the scan runs in asyncio.to_thread; later ticks neither rescan nor resend
        self.assertEqual([w["code"] for w in svc.warnings()], ["old-claude-copy"])
        self.assertEqual([n.title for n in self.notifier.sent].count("Older Claude Code copies found"), 1)

    async def test_scans_hourly(self):
        scans = []
        svc = self.make(binaries=lambda: scans.append(1) or [])
        svc.tick()
        await wait_until(lambda: len(scans) == 1)
        for _ in range(59):
            self.advance(timedelta(minutes=1))
            svc.tick()
            await asyncio.sleep(0.005)
        await asyncio.sleep(0.05)
        self.assertEqual(len(scans), 1)
        self.advance(timedelta(minutes=1))
        svc.tick()
        await wait_until(lambda: len(scans) == 2)

    # --- the flow per read ---

    async def test_state_and_signals(self):
        self.codex.queue(snap_weekly(70), snap_weekly(81))
        await self.svc.read_now(CODEX)
        await self.svc.read_now(CODEX)
        doc = self.api.snapshot_changed[-1]
        self.assertEqual(json.loads(self.state_json.read_text()), doc)
        self.assertEqual(doc["providers"]["claude"], None)
        self.assertEqual([e["kind"] for e in self.api.events], ["threshold"])
        [event] = self.store.list_events(T0)
        self.assertEqual(self.api.events[0], {"kind": "threshold", "provider": "codex", "window_key": "codex:10080",
                                              "at": to_iso(event.at), "key": event.key, "notify": True,
                                              "detail": event.detail})
        self.assertEqual(self.svc.get_snapshot()["providers"]["codex"], doc["providers"]["codex"])

    async def test_snapshots_keep_whole_seconds(self):
        self.clock.advance(timedelta(milliseconds=500))
        snap = await self.svc.read_now(CODEX)
        self.assertEqual(snap, self.store.latest_snapshot(CODEX))   # what the sentinel saw is what was stored
        self.assertEqual(snap.taken_at, T0)
        self.codex.queue(*[unhealthy("unavailable")] * 3)
        reads = []
        for _ in range(3):
            self.clock.advance(timedelta(minutes=2))
            reads.append(await self.svc.read_now(CODEX))
        held, first, second = reads
        self.assertEqual(held.taken_at, T0 + timedelta(minutes=2))   # held back for a second read, in whole seconds too
        self.assertEqual((first.health.since, second.health.since), (first.taken_at, first.taken_at))
        # "unavailable" waits for its second stored read in a row, which the third failure is.
        self.assertEqual(self.titles(), ["Tokenoia can't read Codex usage"])

    async def test_failed_claude_reads_store_their_backoff(self):
        for code in ("sign-in-claude", "unavailable"):   # sign-in-claude restarts the helper: it backs off too
            with self.subTest(code=code):
                if code == "unavailable":   # its first failure is held back for a second read, 2 min later
                    self.claude.queue(unhealthy(code))
                    await self.svc.read_now(CLAUDE)
                    self.clock.advance(timedelta(minutes=2))
                delays = []
                for _ in range(4):
                    self.claude.queue(unhealthy(code))
                    snap = await self.svc.read_now(CLAUDE)
                    delays.append(snap.health.retry_at - snap.taken_at)
                    self.assertEqual(self.store.latest_snapshot(CLAUDE).health.retry_at, snap.health.retry_at)
                self.assertEqual(delays, [timedelta(minutes=m) for m in (20, 40, 60, 60)])
                self.claude.queue(snap_claude(10))
                await self.svc.read_now(CLAUDE)   # a healthy read starts the backoff over

    async def test_restart_waits_for_retry_at_and_seeds_the_backoff(self):
        self.store.add_snapshot(replace(unhealthy("unavailable", retry_at=T0 + timedelta(minutes=40)),
                                        health=Health(False, "unavailable", "x", T0 + timedelta(minutes=40), T0)))
        self.store.set_meta("last_read_started:claude", to_iso(T0))
        svc = self.make()   # a restart
        await svc.start()
        self.claude.queue(unhealthy("unavailable"))
        self.advance(timedelta(minutes=39))
        svc.tick()
        await asyncio.sleep(0.05)
        self.assertEqual(self.claude.reads, 0)
        self.advance(timedelta(minutes=1))
        svc.tick()
        await wait_until(lambda: self.claude.reads == 1)
        latest = self.store.latest_snapshot(CLAUDE)
        self.assertEqual(latest.health.retry_at - latest.taken_at, timedelta(minutes=60))   # 2 x 40, capped

    async def test_closing_read_is_neither_stored_nor_notified(self):
        await self.svc.close()
        self.codex.queue(replace(unhealthy("unavailable"), health=SHUTTING_DOWN))
        snap = await self.svc.read_now(CODEX)
        self.assertEqual(snap.health, SHUTTING_DOWN)
        self.assertIsNone(self.store.latest_snapshot(CODEX))
        self.assertEqual((self.notifier.sent, self.api.snapshot_changed), ([], []))

    # --- publishing between reads ---

    async def started(self, **kwargs):
        """A service without providers, started: it published once, and from then on only ticks and handlers do."""
        svc = self.make(claude=None, codex=None, **kwargs)
        await svc.start()
        return svc

    def offer(self, offer_id, hours=48):
        """An offer as tokenoia offers add stores it, expiring hours after T0."""
        return Offer(offer_id, CLAUDE, "Free reset", T0 + timedelta(hours=hours), None, False, T0, "m1")

    def tick_published(self, svc):
        """Tick a minute on, and return how many documents that tick published. state.json holds the last one."""
        before = len(self.api.snapshot_changed)
        self.advance(timedelta(minutes=1))
        svc.tick()
        self.assertEqual(json.loads(self.state_json.read_text()), self.api.snapshot_changed[-1])
        return len(self.api.snapshot_changed) - before

    def offer_ids(self):
        return [o["id"] for o in self.api.snapshot_changed[-1]["offers"]]

    async def test_an_offer_added_meanwhile_is_published_at_the_next_tick(self):
        # tokenoia offers add, in a process of its own, writes the store and publishes nothing.
        svc = await self.started()
        self.assertEqual(self.tick_published(svc), 0)
        self.store.add_offer(self.offer("a1"))
        self.assertEqual(self.tick_published(svc), 1)
        self.assertEqual(self.offer_ids(), ["a1"])
        self.assertEqual(self.api.snapshot_changed[-1]["generated_at"], to_iso(self.clock.now()))   # this tick's
        self.assertEqual(self.tick_published(svc), 0)   # once

    async def test_ticks_without_a_change_publish_nothing(self):
        # The countdowns of an offer due in 5 h move at every tick, and its reminder goes out: neither publishes, and
        # the first change after them does.
        self.store.add_offer(self.offer("a1", hours=5))
        svc = await self.started()
        saved, view = self.state_json.read_text(), svc.get_snapshot()["view"]
        for _ in range(3):
            self.assertEqual(self.tick_published(svc), 0)
        self.assertNotEqual(svc.get_snapshot()["view"], view)
        self.assertEqual(self.titles(), ["Claude offer expires in 4 h 59 min"])
        self.assertEqual(self.state_json.read_text(), saved)
        self.store.add_offer(self.offer("b2"))
        self.assertEqual(self.tick_published(svc), 1)

    async def test_offers_removed_or_used_meanwhile_are_published_once(self):
        for offer_id in ("a1", "b2", "c3"):
            self.store.add_offer(self.offer(offer_id))
        svc = await self.started()
        self.store.remove_offer("a1", self.clock.now(), "m1")   # tokenoia offers remove
        self.assertEqual(self.tick_published(svc), 1)
        self.assertEqual(self.offer_ids(), ["b2", "c3"])
        self.store.mark_offer_used("b2", self.clock.now(), "m1")   # tokenoia offers used
        self.assertEqual(self.tick_published(svc), 1)
        self.assertEqual(self.offer_ids(), ["c3"])   # the document lists unused offers
        # The widget's MarkOfferUsed publishes at once, and the next tick finds nothing new.
        published = len(self.api.snapshot_changed)
        self.assertTrue(svc.mark_offer_used("c3"))
        self.assertEqual((len(self.api.snapshot_changed), self.offer_ids()), (published + 1, []))
        self.assertEqual(self.tick_published(svc), 0)

    async def test_offers_pulled_from_the_shared_folder_are_published_once(self):
        svc = await self.started(shared=True)
        path = self.dir / "shared" / SHARED_FILE

        def m2_adds(offer_id):
            data = {"provider": "claude", "title": "Free reset", "expires_at": to_iso(T0 + timedelta(hours=48)),
                    "link": None, "used": False, "source": "user"}
            item = SharedItem("offer", offer_id, data, self.clock.now(), "m2")
            write_shared(path, merge(read_shared(path) or SharedDoc(), SharedDoc({("offer", offer_id): item})), "m2")

        m2_adds("x1")
        self.sync.pull()   # as the folder's watch does, which publishes nothing
        self.assertEqual(self.tick_published(svc), 1)
        self.assertEqual(self.offer_ids(), ["x1"])
        self.sync.pull()   # the watch sees the file that tick pushed: nothing new
        self.assertEqual(self.tick_published(svc), 0)
        # The pull at a resume brings what m2 added meanwhile, and that tick publishes it.
        m2_adds("y2")
        self.clock.advance(timedelta(hours=3))   # asleep: monotonic time stood still
        published = len(self.api.snapshot_changed)
        svc.tick()
        self.assertEqual((len(self.api.snapshot_changed), self.offer_ids()), (published + 1, ["x1", "y2"]))

    async def test_warnings_of_the_resolvers_scan_are_published_at_the_next_tick(self):
        # Claude's helper resolves its copy at every start, and that scan publishes nothing; the tick doesn't scan
        # again within the hour, but publishes what it found.
        svc = await self.started(binaries=lambda: [FoundBinary(Path("/x/claude"), (2, 1, 226), "native")])
        await asyncio.to_thread(svc.resolve_claude_binary)   # in a worker thread, as ClaudeProvider calls it
        self.assertEqual(self.api.snapshot_changed[-1]["warnings"], [])
        self.assertEqual(self.tick_published(svc), 1)
        self.assertEqual([w["code"] for w in self.api.snapshot_changed[-1]["warnings"]], ["old-claude-copy"])
        self.assertEqual(self.tick_published(svc), 0)

    async def test_warnings_a_tick_published_arent_published_again_as_the_scan_ends(self):
        # The scan's thread can cache its list while a tick runs: the tick publishes the warning, and the scan's task,
        # which resumes after the tick, finds nothing new.
        scanning, release, pause = threading.Event(), threading.Event(), threading.Event()

        def scan():
            scanning.set()
            release.wait(5)
            return [FoundBinary(Path("/x/claude"), (2, 1, 226), "native")]

        svc = await self.started(binaries=scan)
        svc.tick()   # the scan starts in a worker thread
        await wait_until(scanning.is_set)
        release.set()
        for _ in range(500):   # the thread caches its list at once; this blocks the loop, so the task can't resume yet
            if svc.warnings():
                break
            pause.wait(0.01)
        published = len(self.api.snapshot_changed)
        svc.tick()
        self.assertEqual(len(self.api.snapshot_changed), published + 1)
        await wait_until(lambda: svc._copies._scan_task.done())
        self.assertEqual(len(self.api.snapshot_changed), published + 1)

    async def test_the_hourly_scan_publishes_the_warnings_it_finds_as_it_ends(self):
        # Not at the next tick, up to a minute later: the end of the scan a tick started publishes what it found.
        release = threading.Event()

        def scan():
            release.wait(5)
            return [FoundBinary(Path("/x/claude"), (2, 1, 226), "native")]

        svc = await self.started(binaries=scan)
        published = len(self.api.snapshot_changed)
        svc.tick()   # the scan starts in a worker thread, and the tick finds nothing new yet
        self.assertEqual(len(self.api.snapshot_changed), published)
        release.set()
        await wait_until(lambda: svc._copies._scan_task.done())
        self.assertEqual(len(self.api.snapshot_changed), published + 1)
        self.assertEqual([w["code"] for w in self.api.snapshot_changed[-1]["warnings"]], ["old-claude-copy"])
        self.assertEqual(json.loads(self.state_json.read_text()), self.api.snapshot_changed[-1])

    async def test_a_last_good_reading_the_prune_drops_is_published(self):
        # Claude has failed for a week. Past 7 days, the daily prune keeps one reading an hour: here the failed one
        # after the last healthy reading, so the greyed readings go. The tick that prunes publishes that.
        healthy = T0 - timedelta(days=7) + timedelta(minutes=10)
        self.store.add_snapshot(replace(snap_claude(10), taken_at=healthy, data_as_of=healthy))
        self.store.add_snapshot(replace(unhealthy("sign-in-claude"), taken_at=healthy + timedelta(minutes=10)))
        self.store.add_snapshot(unhealthy("sign-in-claude"))   # the latest, at T0
        svc = await self.started()   # its prune keeps the healthy reading, a little under 7 days old
        last_good = self.api.snapshot_changed[-1]["providers"]["claude"]["last_good"]
        self.assertEqual(last_good["taken_at"], to_iso(healthy))
        self.advance(timedelta(hours=24) - timedelta(minutes=1))
        self.assertEqual(self.tick_published(svc), 1)
        self.assertIsNone(self.api.snapshot_changed[-1]["providers"]["claude"]["last_good"])
        self.assertEqual(self.tick_published(svc), 0)

    async def test_a_tick_that_cant_build_the_document_goes_on(self):
        svc = await self.started()
        self.store.add_offer(self.offer("a1"))
        with (mock.patch("tokenoia.service.build_state", side_effect=RuntimeError("a private detail")),
              self.assertLogs("tokenoia.service", "WARNING") as logs):
            self.assertEqual([n.key for n in svc.tick()], ["offer:a1:72h"])   # it delivers all the same
        self.assertEqual(logs.output, ["WARNING:tokenoia.service:The state document can't be built (RuntimeError)"])
        self.assertEqual(self.tick_published(svc), 1)   # the next tick publishes the offer

    # --- the delivery gate ---

    async def test_event_already_sent_is_dropped(self):
        self.store.record_sent(["threshold:codex:codex:10080:2026-12-03T12:00:00Z:80"], T0)   # the other machine
        self.codex.queue(snap_weekly(70), snap_weekly(81))
        await self.svc.read_now(CODEX)
        await self.svc.read_now(CODEX)
        self.svc.tick()
        self.assertEqual(self.notifier.sent, [])

    async def test_muted_event_recorded_here_only(self):
        svc = self.make(mute_notifications=True)
        self.codex.queue(snap_weekly(70), snap_weekly(81))
        await svc.read_now(CODEX)
        await svc.read_now(CODEX)
        [event] = self.store.list_events(T0)
        self.assertTrue(self.store.is_sent(event.key))
        self.assertNotIn(("sent", event.key), {(i.kind, i.id) for i in self.store.export_sync_items()})
        self.clock.advance(timedelta(minutes=1))
        self.assertEqual((svc.tick(), self.notifier.sent), ([], []))

    async def test_startup_hold_keeps_events_for_two_minutes(self):
        svc = self.make(shared=True)   # a primary: it holds notifications for 2 min after its startup pull
        self.codex.queue(snap_weekly(70), snap_weekly(81), snap_weekly(82), snap_weekly(96))
        await svc.read_now(CODEX)
        await svc.read_now(CODEX)
        self.assertEqual(self.notifier.sent, [])
        self.advance(timedelta(minutes=1, seconds=59))
        self.assertEqual(svc.tick(), [])
        self.advance(timedelta(seconds=1))
        self.assertEqual([n.title for n in svc.tick()], ["Codex weekly limit at 81 %"])
        # A held event that the other machine sent meanwhile is dropped.
        svc = self.make(shared=True)
        await svc.read_now(CODEX)
        await svc.read_now(CODEX)
        [key] = [e.key for e in self.store.list_events(T0) if e.detail["used"] == 96.0]
        remote = SharedItem("sent", key, {"at": to_iso(self.clock.now())}, self.clock.now(), "m2")
        path = self.dir / "shared" / SHARED_FILE
        write_shared(path, merge(read_shared(path), SharedDoc({("sent", key): remote})), "m2")
        self.sync.pull()
        self.advance(timedelta(minutes=2))
        self.assertEqual(svc.tick(), [])
        self.assertEqual(self.titles(), ["Codex weekly limit at 81 %"])

    async def test_held_events_go_out_whenever_quiet_hours_are_over(self):
        # With the system zone, the end of quiet hours worked out at 01:30 CET is an hour late once the clocks go
        # forward at 02:00; the tick at 04:00 CEST is outside quiet hours all the same.
        self.use_zone("Europe/Berlin")
        svc = self.make(tz=None, quiet_hours=QuietHours(time(1, 0), time(4, 0)))
        self.advance_to(datetime(2027, 3, 28, 0, 30, tzinfo=UTC))   # 01:30 CET, the night the clocks go forward
        self.codex.queue(snap_weekly(70, resets_at=R + 20 * WEEK), snap_weekly(81, resets_at=R + 20 * WEEK))
        await svc.read_now(CODEX)
        await svc.read_now(CODEX)
        self.advance(timedelta(minutes=30))
        self.assertEqual(svc.tick(), [])   # 03:00 CEST
        self.advance(timedelta(minutes=59))
        self.assertEqual(svc.tick(), [])   # 03:59 CEST
        self.advance(timedelta(minutes=1))
        self.assertEqual([n.title for n in svc.tick()], ["Codex weekly limit at 81 %"])   # 04:00 CEST = 02:00 UTC

    async def test_held_event_expires_after_six_hours(self):
        svc = self.make(quiet_hours=QuietHours(time(22, 0), time(7, 0)))
        self.advance(timedelta(hours=11, minutes=30))   # 22:30 in Berlin
        self.codex.queue(snap_weekly(70), snap_weekly(81))
        await svc.read_now(CODEX)
        await svc.read_now(CODEX)
        for _ in range(9 * 60):   # until 07:30
            self.assertEqual(svc.tick(), [])
            self.advance(timedelta(minutes=1))
            await asyncio.sleep(0)
        self.assertEqual(self.notifier.sent, [])

    # --- credit reminders ---

    async def test_stale_reminder_beats_a_missed_expiry(self):
        self.codex.queue(snap_with_credit(expires=self.clock.now() + timedelta(hours=24, minutes=5), available=1),
                         replace(unhealthy("unavailable"), provider=CODEX))
        await self.svc.read_now(CODEX, with_credit_details=True)
        self.advance(timedelta(minutes=10))
        self.assertEqual(self.svc.tick(), [])
        await wait_until(lambda: self.codex.detail_reads == 2)   # it failed: the inventory isn't fresh
        self.advance(timedelta(minutes=1))
        self.assertEqual([n.title for n in self.svc.tick()], ["Codex reset credit expires in 23 h 54 min"])
        self.assertEqual(self.codex.detail_reads, 2)

    async def test_switched_off_codex_gets_no_credit_reminder(self):
        self.store.sync_credits([credit(self.clock.now() + timedelta(hours=23))], self.clock.now())
        svc = self.make(codex_enabled=False)
        self.assertEqual(svc.tick(), [])
        self.assertEqual((self.notifier.sent, self.codex.reads), ([], 0))

    # --- scheduling ---

    async def test_codex_startup_checks_the_account_and_reads_in_full(self):
        await self.svc.start()
        await wait_until(lambda: self.codex.reads == 1)
        self.assertEqual((self.codex.account_checks, self.codex.detail_reads), (1, 1))
        self.assertGreaterEqual(self.codex.restarts, 1)   # maybe_restart() before each read
        self.advance(timedelta(minutes=59))
        self.svc.tick()
        await asyncio.sleep(0.05)
        self.assertEqual(self.codex.account_checks, 1)
        self.advance(timedelta(minutes=1))
        self.svc.tick()
        await wait_until(lambda: self.codex.account_checks == 2)

    async def test_codex_refresh_checks_a_signed_out_account_again(self):
        self.codex.account = Health(False, "sign-in-codex", "Sign in to Codex with your ChatGPT account.")
        await self.svc.start()
        await wait_until(lambda: self.codex.reads == 1)
        self.assertEqual(self.svc.refresh("codex"), (False, 120))
        self.advance(timedelta(minutes=2))
        self.assertEqual(self.svc.refresh("codex"), (True, 0))
        await wait_until(lambda: self.codex.reads == 2)
        self.assertEqual((self.codex.account_checks, self.codex.detail_reads), (2, 2))

    async def test_codex_full_reads(self):
        self.codex.queue(snap_weekly(10, credits_available=1), snap_weekly(10, credits_available=2))
        await self.svc.start()
        await wait_until(lambda: self.codex.reads == 1)   # at startup, in full
        self.advance(timedelta(minutes=5))
        self.svc.tick()
        # The routine read's count differs from the one before: a full read follows at once.
        await wait_until(lambda: (self.codex.reads, self.codex.detail_reads) == (3, 2))
        for _ in range(5):
            self.advance(timedelta(minutes=5))
            self.svc.tick()
            await wait_until(lambda: self.codex.reads == 3 + _ + 1)
        self.assertEqual(self.codex.detail_reads, 2)   # 25 min after the last full read
        self.advance(timedelta(minutes=5))
        self.svc.tick()
        await wait_until(lambda: self.codex.detail_reads == 3)   # 30 min after it

    async def test_codex_interval_follows_activity(self):
        self.codex.queue(snap_weekly(10), snap_weekly(20))
        await self.svc.start()
        await wait_until(lambda: self.codex.reads == 1)
        self.advance(timedelta(seconds=61))
        self.svc.tick()
        await asyncio.sleep(0.05)
        self.assertEqual(self.codex.reads, 1)   # idle: every 5 min
        self.advance(timedelta(minutes=4))
        self.svc.tick()
        await wait_until(lambda: self.codex.reads == 2)   # 10 → 20 %: active, every 60 s
        self.advance(timedelta(seconds=60))
        self.svc.tick()
        await wait_until(lambda: self.codex.reads == 3)

    async def test_codex_errors_are_read_again_then_back_off(self):
        self.codex.queue(*[replace(unhealthy("unavailable"), provider=CODEX)] * 4)
        await self.svc.start()
        await wait_until(lambda: self.codex.reads == 1)
        self.assertIsNone(self.store.latest_snapshot(CODEX))   # held back for a second read
        # The second read 2 min after the first failure; then 10 min after the failure it stored, then 20. The problem
        # notifies once, at the second stored failure: 12 min after the first failure.
        for minutes, reads, notified in ((1, 1, 0), (1, 2, 0), (9, 2, 0), (1, 3, 1), (19, 3, 1), (1, 4, 1)):
            self.advance(timedelta(minutes=minutes))
            self.svc.tick()
            await wait_until(lambda: self.codex.reads >= reads)
            await asyncio.sleep(0.05)
            self.assertEqual((self.codex.reads, self.titles()), (reads, ["Tokenoia can't read Codex usage"] * notified))

    async def test_a_failed_read_is_read_again_before_it_shows(self):
        # Most failures seen in daily use were one-offs: errors of Codex's own requests, or reads made before the
        # network was back after a suspend. A second read 2 min later shows whether the failure holds.
        self.codex.queue(snap_weekly(10), replace(unhealthy("unavailable"), provider=CODEX), snap_weekly(11))
        await self.svc.start()
        await wait_until(lambda: self.codex.reads == 1)
        self.advance(timedelta(minutes=5))
        with self.assertLogs("tokenoia.service", "INFO") as logs:
            self.svc.tick()
            await wait_until(lambda: self.codex.reads == 2)
        self.assertIn("INFO:tokenoia.service:A Codex read failed: reading again in 2 min before showing it",
                      logs.output)
        self.assertEqual(self.store.latest_snapshot(CODEX).taken_at, T0)   # nothing stored
        self.assertTrue(self.svc.get_snapshot()["providers"]["codex"]["health"]["ok"])   # nor shown
        self.advance(timedelta(seconds=119))
        self.svc.tick()
        await asyncio.sleep(0.05)
        self.assertEqual(self.codex.reads, 2)
        self.advance(timedelta(seconds=1))
        self.svc.tick()
        await wait_until(lambda: self.codex.reads == 3)
        latest = self.store.latest_snapshot(CODEX)
        self.assertEqual((latest.health.ok, latest.windows[0].used_percent), (True, 11.0))
        self.assertEqual((self.notifier.sent, self.store.list_events(T0)), ([], []))   # no problem, so no recovery

    async def test_other_failures_show_at_once(self):
        # A sign-in, a rate limit, a missing or outdated binary: a second read wouldn't change them.
        for code in ("sign-in-codex", "rate-limited", "no-binary", "update-codex"):
            with self.subTest(code=code):
                self.codex.queue(snap_weekly(10), unhealthy(code))
                await self.svc.read_now(CODEX)
                snap = await self.svc.read_now(CODEX)
                self.assertEqual((snap.health.code, self.store.latest_snapshot(CODEX)), (code, snap))

    async def test_a_failed_claude_read_is_read_again_after_the_refresh_gap(self):
        # The second read starts Claude Code no sooner than a manual refresh may: 2 min, 15 with the on-demand helper.
        for mode, gap in (("long-lived", 2), ("on-demand", 15)):
            with self.subTest(mode=mode):
                svc = self.make(claude_helper_mode=mode)
                self.claude.queue(snap_claude(10), unhealthy("unavailable"))
                await svc.read_now(CLAUDE)
                await svc.read_now(CLAUDE)
                reads = self.claude.reads
                await svc.start()
                self.advance(timedelta(minutes=gap, seconds=-1))
                svc.tick()
                await asyncio.sleep(0.05)
                self.assertEqual(self.claude.reads, reads)
                self.advance(timedelta(seconds=1))
                svc.tick()
                await wait_until(lambda: self.claude.reads == reads + 1)
                await svc.close()

    async def test_a_read_at_a_resume_gets_a_second_read_of_its_own(self):
        # The lid closed right after a failed read, and the read at the resume, made before the network is back,
        # fails too: it is a first failure, not the earlier one's second read.
        unavailable = replace(unhealthy("unavailable"), provider=CODEX)
        self.codex.queue(snap_weekly(10), unavailable, unavailable, snap_weekly(11))
        await self.svc.start()
        await wait_until(lambda: self.codex.reads == 1)
        self.advance(timedelta(minutes=5))
        self.svc.tick()
        await wait_until(lambda: self.codex.reads == 2)
        self.clock.advance(timedelta(hours=8))   # a suspend: the wall clock moves on, the monotonic one doesn't
        self.svc.tick()
        await wait_until(lambda: self.codex.reads == 3)
        self.assertEqual(self.store.latest_snapshot(CODEX).taken_at, T0)   # held back as well
        self.advance(timedelta(minutes=2))
        self.svc.tick()
        await wait_until(lambda: self.codex.reads == 4)
        self.assertTrue(self.store.latest_snapshot(CODEX).health.ok)
        self.assertEqual(self.store.list_events(T0), [])

    async def test_a_failed_full_read_is_read_again_in_full(self):
        self.codex.queue(snap_weekly(10), replace(unhealthy("unavailable"), provider=CODEX), snap_weekly(10))
        await self.svc.start()
        await wait_until(lambda: self.codex.reads == 1)   # at startup, in full
        self.advance(timedelta(minutes=2))
        self.assertEqual(self.svc.refresh("codex"), (True, 0))   # a manual refresh reads in full
        await wait_until(lambda: self.codex.reads == 2)
        self.advance(timedelta(minutes=2))
        self.svc.tick()
        await wait_until(lambda: self.codex.reads == 3)
        self.assertEqual(self.codex.detail_reads, 3)   # though the last full read is only 4 min old

    async def test_a_read_before_the_second_one_is_due_is_held_back_too(self):
        # A rate-limits update without usable limits brings the next read to 60 s after the last. That read failing
        # isn't the second read, which still comes 2 min after the first failure.
        unavailable = replace(unhealthy("unavailable"), provider=CODEX)
        self.codex.queue(snap_weekly(10), unavailable, unavailable, unavailable)
        await self.svc.start()
        await wait_until(lambda: self.codex.reads == 1)
        self.advance(timedelta(minutes=5))
        self.svc.tick()
        await wait_until(lambda: self.codex.reads == 2)
        self.codex.on_notification("account/rateLimits/updated", {"rateLimits": {"limitId": "other"}})
        self.advance(timedelta(seconds=60))
        self.svc.tick()
        await wait_until(lambda: self.codex.reads == 3)
        self.assertEqual(self.store.latest_snapshot(CODEX).taken_at, T0)   # held back as well
        self.advance(timedelta(seconds=60))
        self.svc.tick()
        await wait_until(lambda: self.codex.reads == 4)
        latest = self.store.latest_snapshot(CODEX)
        self.assertEqual((latest.health.code, latest.taken_at), ("unavailable", T0 + timedelta(minutes=7)))

    async def test_fresh_limits_meanwhile_make_the_next_failure_a_first_one(self):
        # A usable rate-limits update while a second read is pending shows Codex healthy again, so the read that
        # fails after it is a first failure, with a second read of its own.
        unavailable = replace(unhealthy("unavailable"), provider=CODEX)
        self.codex.queue(snap_weekly(10), unavailable, unavailable)
        await self.svc.start()
        await wait_until(lambda: self.codex.reads == 1)
        self.advance(timedelta(minutes=5))
        self.svc.tick()
        await wait_until(lambda: self.codex.reads == 2)
        bucket = {"limitId": "codex", "planType": "plus", "primary": None,
                  "secondary": {"usedPercent": 11, "windowDurationMins": 10080, "resetsAt": int(R.timestamp())}}
        self.advance(timedelta(seconds=30))
        self.codex.on_notification("account/rateLimits/updated", {"rateLimits": bucket})
        update_at = T0 + timedelta(minutes=5, seconds=30)
        await wait_until(lambda: self.store.latest_snapshot(CODEX).taken_at == update_at)
        self.advance(timedelta(seconds=90))
        self.svc.tick()
        await wait_until(lambda: self.codex.reads == 3)
        self.assertEqual(self.store.latest_snapshot(CODEX).taken_at, update_at)   # held back

    async def test_rate_limits_update_runs_through_the_flow(self):
        self.codex.queue(snap_weekly(70))
        await self.svc.read_now(CODEX)
        bucket = {"limitId": "codex", "planType": "plus", "primary": None,
                  "secondary": {"usedPercent": 81, "windowDurationMins": 10080, "resetsAt": int(R.timestamp())}}
        self.clock.advance(timedelta(seconds=30))
        self.codex.on_notification("account/rateLimits/updated", {"rateLimits": bucket})
        await wait_until(lambda: self.notifier.sent != [])
        self.assertEqual(self.titles(), ["Codex weekly limit at 81 %"])
        latest = self.store.latest_snapshot(CODEX)
        self.assertEqual(([w.used_percent for w in latest.windows], latest.taken_at, latest.account, self.codex.reads),
                         ([81.0], T0 + timedelta(seconds=30), "acct", 1))

    async def test_unparsable_rate_limits_update_brings_the_next_read_forward(self):
        await self.svc.start()
        await wait_until(lambda: self.codex.reads == 1)
        self.codex.on_notification("account/rateLimits/updated", {"rateLimits": {"limitId": "other"}})
        self.advance(timedelta(seconds=30))
        self.svc.tick()
        await asyncio.sleep(0.05)
        self.assertEqual(self.codex.reads, 1)   # no sooner than 60 s after the read before
        self.advance(timedelta(seconds=30))
        self.svc.tick()
        await wait_until(lambda: self.codex.reads == 2)

    async def test_resume_reads_claude_only_when_due(self):
        self.claude.queue(unhealthy("rate-limited", retry_at=self.clock.now() + timedelta(hours=4)))
        await self.svc.read_now(CLAUDE)
        self.svc.tick()
        self.clock.advance(timedelta(hours=3))
        self.svc.tick()
        await wait_until(lambda: self.codex.reads == 1)
        await asyncio.sleep(0.05)
        self.assertEqual(self.claude.reads, 1)

    async def test_resume_pulls_and_holds(self):
        self.store.add_offer(Offer("a1", CLAUDE, "Free reset", T0 + timedelta(hours=72), None, False, T0, "m1"))
        svc = self.make(shared=True, codex=None, claude=None)
        self.advance(timedelta(minutes=2))
        self.assertEqual([n.key for n in svc.tick()], ["offer:a1:72h"])   # the startup hold is over
        self.store.add_offer(Offer("b2", CLAUDE, "Other reset", T0 + timedelta(hours=75), None, False, T0, "m1"))
        self.clock.advance(timedelta(hours=3))   # asleep for 3 h
        with mock.patch.object(self.sync, "pull", wraps=self.sync.pull) as pull:
            self.assertEqual(svc.tick(), [])   # pulled again, and held for 2 min
        pull.assert_called_once_with()
        self.advance(timedelta(minutes=2))
        self.assertEqual([n.key for n in svc.tick()], ["offer:b2:72h"])

    async def test_start_resumes_redeems_before_the_loops(self):
        redeemer = FakeRedeemer(self.codex)
        svc = self.make(redeemer=redeemer)
        await svc.start()
        self.assertEqual(redeemer.resumed_after_reads, 0)
        await wait_until(lambda: self.codex.reads == 1)

    # --- binaries ---

    async def test_resolver_picks_the_floor_then_the_newest_copy(self):
        new, old, unknown = self.executable("new"), self.executable("old"), self.executable("unknown")
        copies = [[FoundBinary(old, (2, 1, 226), "path"), FoundBinary(new, (2, 1, 332), "vscode")],
                  [FoundBinary(unknown, None, "path"), FoundBinary(old, (2, 1, 226), "native")], []]
        for found, expected in zip(copies, (new, old, None)):
            with self.subTest(found=found):
                svc = self.make(binaries=lambda found=found: found)
                chosen = await asyncio.to_thread(svc.resolve_claude_binary)
                self.assertEqual(chosen.path if chosen else None, expected)

    async def test_resolver_scans_first_and_after_its_file_went(self):
        old, new = self.executable("old"), self.executable("new")
        scans = []
        svc = self.make(binaries=lambda: scans.append(1) or [FoundBinary(p, (2, 1, 330 + i), "path")
                                                              for i, p in enumerate((old, new)) if p.exists()])
        self.assertEqual((await asyncio.to_thread(svc.resolve_claude_binary)).path, new)
        self.assertEqual((await asyncio.to_thread(svc.resolve_claude_binary)).path, new)
        self.assertEqual(len(scans), 1)   # the cached list
        new.unlink()   # an editor update removed it: the next start's resolve scans again
        self.assertEqual((await asyncio.to_thread(svc.resolve_claude_binary)).path, old)
        self.assertEqual(len(scans), 2)

    async def test_resolver_waits_for_the_scan_in_flight(self):
        copy = self.executable("claude")
        scans, release = [], threading.Event()

        def scan():
            scans.append(1)
            release.wait(5)
            return [FoundBinary(copy, (2, 1, 332), "path")]

        svc = self.make(binaries=scan)
        svc.tick()   # the scan starts in a worker thread
        await wait_until(lambda: scans)
        resolving = asyncio.ensure_future(asyncio.to_thread(svc.resolve_claude_binary))
        await asyncio.sleep(0.05)
        self.assertFalse(resolving.done())
        release.set()
        self.assertEqual((await resolving).path, copy)
        self.assertEqual(len(scans), 1)

    async def test_configured_claude_binary(self):
        configured = self.executable("my-claude", 'echo "2.1.332 (Claude Code)"')
        scans = []
        svc = self.make(claude_binary=configured, binaries=lambda: scans.append(1) or [])
        self.assertEqual(await asyncio.to_thread(svc.resolve_claude_binary),
                         FoundBinary(configured, (2, 1, 332), "config"))
        self.assertEqual(scans, [])
        svc = self.make(claude_binary=self.dir / "bin" / "missing")
        self.assertIsNone(await asyncio.to_thread(svc.resolve_claude_binary))

    async def test_old_copy_warning_lists_each_copy(self):
        svc = self.make(binaries=lambda: [FoundBinary(Path("/a/claude"), (2, 1, 226), "path"),
                                          FoundBinary(Path("/b/claude"), (2, 1, 332), "vscode"),
                                          FoundBinary(Path("/c/claude"), (2, 1, 300), "npm")])
        svc.tick()
        await wait_until(lambda: svc.warnings() != [])
        [warning] = svc.warnings()
        self.assertEqual(warning["copies"], [{"path": "/a/claude", "version": "2.1.226"},
                                             {"path": "/c/claude", "version": "2.1.300"}])
        self.assertIn("/a/claude (2.1.226)", warning["message"])
        self.assertIn("/c/claude (2.1.300)", warning["message"])
        svc.tick()
        [n] = self.notifier.sent
        self.assertEqual((n.key, n.title, n.body), (
            "old-claude-copy:2.1.226,2.1.300", "Older Claude Code copies found",
            "Update 2 older Claude Code install(s) to 2.1.329 or newer: they can sign you out when several run at "
            "once."))
        self.assertEqual(self.api.snapshot_changed[-1]["warnings"], [warning])

    # --- the off switch ---

    async def test_switched_off_codex_is_never_read(self):
        svc = self.make(codex_enabled=False)
        await svc.start()
        await wait_until(lambda: self.claude.reads == 1)
        svc.tick()
        self.assertEqual((self.codex.reads, self.codex.account_checks), (0, 0))
        self.assertEqual(list(svc.get_snapshot()["providers"]), ["claude"])
        self.assertEqual(list(json.loads(self.state_json.read_text())["providers"]), ["claude"])
        self.assertEqual(svc.refresh("codex"), (False, 0))

    async def test_switched_off_claude_is_never_scanned_or_read(self):
        scans = []
        svc = self.make(claude_enabled=False, binaries=lambda: scans.append(1) or [
            FoundBinary(Path("/x/claude"), (2, 1, 226), "native")])
        await svc.start()
        await wait_until(lambda: self.codex.reads == 1)
        svc.tick()
        await asyncio.sleep(0.05)
        self.assertEqual((self.claude.reads, scans, svc.warnings()), (0, [], []))
        self.assertEqual(list(svc.get_snapshot()["providers"]), ["codex"])

    # --- the D-Bus handlers ---

    async def test_history_and_offers(self):
        self.codex.queue(snap_weekly(47), snap_weekly(48))
        await self.svc.read_now(CODEX)
        self.clock.advance(timedelta(minutes=1))
        await self.svc.read_now(CODEX)
        self.assertEqual(self.svc.get_history("codex", "codex:10080", T0),
                         [(T0, 47.0), (T0 + timedelta(minutes=1), 48.0)])
        self.store.add_offer(Offer("a1", CLAUDE, "Free reset", R, None, False, T0, "m2"))
        changed = len(self.api.snapshot_changed)
        self.assertTrue(self.svc.mark_offer_used("a1"))
        self.assertFalse(self.svc.mark_offer_used("zz"))
        offer = self.store.list_offers(include_used=True)[0]
        self.assertEqual((offer.used, offer.machine_id), (True, "m1"))
        self.assertEqual(self.api.snapshot_changed[changed]["offers"], [])   # the document lists unused offers

    async def test_redeem_is_off_unless_enabled(self):
        svc = self.make(redeemer=FakeRedeemer(self.codex))
        with self.assertRaises(NotImplementedError):
            await svc.request_redeem("cr-1")
        with self.assertRaises(NotImplementedError):
            await svc.confirm_redeem("att-1")

    async def test_redeem_handlers(self):
        redeemer = FakeRedeemer(self.codex)
        svc = self.make(codex_redeem_enabled=True, redeemer=redeemer)
        self.assertEqual(await svc.request_redeem("cr-1"), {
            "eligible": True, "attempt_id": "att-1", "credit_title": "Referral reset",
            "expires_text": "Thu 03 Dec 13:00 (12:00 UTC)", "resets_text": "your weekly limit"})
        redeemer.request_error = ValueError("That reset credit isn't available any more.")
        self.assertEqual(await svc.request_redeem("cr-1"),
                         {"eligible": False, "reason": "That reset credit isn't available any more."})
        self.codex.queue(replace(snap_weekly(0), credits=(), credits_available=0))
        self.assertEqual(await svc.confirm_redeem("att-1"),
                         {"outcome": "reset", "message": "Reset done. Your Codex limits are back."})
        # The store, the sentinel and state.json see the result.
        self.assertEqual((self.codex.detail_reads, self.store.latest_snapshot(CODEX).credits_available), (1, 0))
        redeemer.confirm_error = KeyError("att-2")
        with self.assertRaises(KeyError):
            await svc.confirm_redeem("att-2")

    # --- shutdown ---

    async def test_close_order(self):
        await self.svc.start()
        await wait_until(lambda: (self.claude.reads, self.codex.reads) == (1, 1))
        self.claude.queue(snap_claude(20), delay=30)
        self.assertEqual(self.svc.refresh("claude"), (False, 120))
        self.advance(timedelta(minutes=10))
        self.svc.tick()   # the Claude loop's next read starts, and hangs
        await wait_until(lambda: self.claude.reads == 2)
        await self.svc.close()
        self.assertEqual([c for c in self.calls if c != "codex close"],
                         ["api.close", "api.cancel_pending", "claude read cancelled", "claude close"])
        self.assertGreater(self.calls.index("codex close"), self.calls.index("api.cancel_pending"))
        self.assertEqual(self.store.latest_snapshot(CLAUDE).windows[0].used_percent, 10.0)   # nothing stored after

    async def test_close_finishes_even_when_cancelled(self):
        self.codex.close_delay = 0.2
        closing = asyncio.ensure_future(self.svc.close())
        await wait_until(lambda: "codex close" in self.calls)
        closing.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await closing
        self.assertTrue(self.codex.closed)   # the provider's close() ran to its end all the same

    async def test_close_closes_the_providers_when_the_api_fails(self):
        self.api.cancel_error = RuntimeError("the bus went away")
        with self.assertLogs("tokenoia.service", "WARNING") as logs:
            await self.svc.close()
        self.assertEqual((self.claude.closed, self.codex.closed), (True, True))
        self.assertEqual(logs.output, ["WARNING:tokenoia.service:Closing the D-Bus API failed (RuntimeError)"])

    # --- the review's follow-ups ---

    async def test_read_loops_survive_errors(self):
        real_get_meta = self.store.get_meta
        # The publish at the start reads Claude's first, for the Refresh row of the GNOME Shell extension's tray
        # document, and logs its failure; the Claude loop's first step gets the second.
        failures = {"last_read_started:claude": 2, "last_full_read:codex": 1}

        def get_meta(key):
            if failures.get(key, 0) > 0:
                failures[key] -= 1
                raise sqlite3.OperationalError("database is locked")
            return real_get_meta(key)

        with mock.patch.object(self.store, "get_meta", side_effect=get_meta), \
                self.assertLogs("tokenoia.service", "WARNING") as logs:
            await self.svc.start()   # the Claude loop's first step fails
            await wait_until(lambda: self.codex.reads == 1)   # the startup full read reads no meta
            self.advance(timedelta(minutes=5))
            self.svc.tick()   # Claude tries again and reads; Codex's next step fails
            await wait_until(lambda: self.claude.reads == 1 and failures["last_full_read:codex"] == 0)
            self.advance(timedelta(minutes=1))
            self.svc.tick()
            await wait_until(lambda: self.codex.reads == 2)
        self.assertEqual(sorted(logs.output), [
            "WARNING:tokenoia.service:The Claude read loop failed (OperationalError); it goes on",
            "WARNING:tokenoia.service:The Codex read loop failed (OperationalError); it goes on",
            "WARNING:tokenoia.service:The tray item can't be updated (OperationalError)"])

    async def test_refresh_ignores_the_error_backoff(self):
        self.claude.queue(unhealthy("sign-in-claude"))   # as before tokenoia login claude
        snap = await self.svc.read_now(CLAUDE)
        self.assertEqual(snap.health.retry_at - snap.taken_at, timedelta(minutes=20))   # the backoff
        self.assertEqual(self.svc.refresh("claude"), (False, 120))   # the manual-refresh gap still holds
        self.clock.advance(timedelta(minutes=2))
        self.assertEqual(self.svc.refresh("claude"), (True, 0))
        await wait_until(lambda: self.claude.reads == 2)

    async def test_quiet_night_forces_no_full_reads(self):
        svc = self.make(quiet_hours=QuietHours(time(22, 30), time(7, 30)))
        self.advance(timedelta(hours=12))   # 23:00 in Berlin
        expires = self.clock.now() + timedelta(hours=23)   # its 24 h reminder is due, and held
        self.codex.queue(snap_with_credit(expires=expires, available=1))
        await svc.read_now(CODEX, with_credit_details=True)
        while self.clock.now() < datetime(2026, 11, 29, 6, 30, tzinfo=UTC):   # until 07:29 in Berlin
            self.assertEqual(svc.tick(), [])
            self.advance(timedelta(minutes=1))
            await asyncio.sleep(0)
        self.assertEqual((self.codex.reads, self.codex.detail_reads), (1, 1))
        self.assertEqual(svc.tick(), [])   # 07:30: the reminder may go out, so the inventory is read first
        await wait_until(lambda: self.codex.detail_reads == 2)
        self.advance(timedelta(minutes=1))
        self.assertEqual([n.title for n in svc.tick()], ["Codex reset credit expires in 14 h 29 min"])

    async def test_gated_or_muted_machine_forces_no_full_reads(self):
        self.codex.queue(snap_with_credit(expires=self.clock.now() + timedelta(hours=23), available=1))
        await self.svc.read_now(CODEX, with_credit_details=True)
        self.advance(timedelta(minutes=10))   # the inventory is stale, and the 24 h reminder is due
        for svc in (self.make(role="secondary", shared_primary_age=timedelta(minutes=5)),   # the primary notifies
                    self.make(mute_notifications=True)):
            svc.tick()
            await asyncio.sleep(0.05)
            self.assertEqual(self.codex.detail_reads, 1)

    async def test_critical_credit_reminder_reads_the_inventory_at_night(self):
        svc = self.make(quiet_hours=QuietHours(time(22, 30), time(7, 30)))
        self.advance(timedelta(hours=12))   # 23:00 in Berlin
        self.codex.queue(snap_with_credit(expires=self.clock.now() + timedelta(minutes=70), available=1))
        await svc.read_now(CODEX, with_credit_details=True)
        self.advance(timedelta(minutes=11))   # 23:11: the 1 h reminder is due, and goes out at night too
        self.assertEqual(svc.tick(), [])
        await wait_until(lambda: self.codex.detail_reads == 2)
        self.advance(timedelta(minutes=1))
        self.assertEqual([n.title for n in svc.tick()], ["Codex reset credit expires in 58 min"])

    async def test_old_copy_notification_is_local(self):
        copies = [FoundBinary(Path("/x/claude"), (2, 1, 226), "native")]
        svc = self.make(role="secondary", shared_primary_age=timedelta(minutes=5), binaries=lambda: copies)
        svc.tick()
        await wait_until(lambda: svc.warnings() != [])
        [n] = svc.tick()   # the other machine's primary notifies for both, but not about this machine's copies
        self.assertEqual(n.title, "Older Claude Code copies found")
        self.assertTrue(self.store.is_sent(n.key))
        self.assertNotIn(n.key, {item.id for item in self.store.export_sync_items()})
        self.assertNotIn(("sent", n.key), read_shared(self.dir / "shared" / SHARED_FILE).items)

    async def test_old_copy_notification_muted_and_held(self):
        muted = self.make(mute_notifications=True, binaries=lambda: [FoundBinary(Path("/a"), (2, 1, 200), "path")])
        muted.tick()
        await wait_until(lambda: muted.warnings() != [])
        self.assertEqual(muted.tick(), [])
        self.assertTrue(self.store.is_sent("old-claude-copy:2.1.200"))
        quiet = self.make(quiet_hours=QuietHours(time(11, 0), time(12, 0)),   # T0 is 11:00 in Berlin
                          binaries=lambda: [FoundBinary(Path("/b"), (2, 1, 201), "path")])
        quiet.tick()
        await wait_until(lambda: quiet.warnings() != [])
        self.assertEqual(quiet.tick(), [])
        self.advance(timedelta(hours=1))
        self.assertEqual([n.key for n in quiet.tick()], ["old-claude-copy:2.1.201"])
        self.assertEqual(len(self.notifier.sent), 1)

    async def test_logs_never_carry_credit_ids(self):
        first, second = "cr-0f9e8d7c-first", "cr-1a2b3c4d-second"
        soon = self.clock.now() + timedelta(hours=23)
        self.codex.queue(replace(snap_weekly(10, credits_available=1), credits=(credit(soon, first),)),
                         replace(snap_weekly(10, credits_available=2), credits=(credit(soon, first),
                                                                                credit(soon, second))))
        third = "cr-5e6f7a8b-third"
        self.codex.queue(replace(snap_weekly(10, credits_available=3), credits=(
            credit(soon, first), credit(soon, second), credit(soon + timedelta(days=9), third))))
        with self.assertLogs("tokenoia", "DEBUG") as logs:
            await self.svc.read_now(CODEX, with_credit_details=True)   # the first inventory sums them up
            [reminder] = self.svc.tick()
            self.svc.on_action(reminder.key, "snooze-1h", None)
            self.notifier.fail_next = 1
            await self.svc.read_now(CODEX, with_credit_details=True)   # a new credit: its notification fails
            self.clock.advance(timedelta(minutes=1))
            self.svc.tick()
            muted = self.make(mute_notifications=True)
            self.store.sync_credits([credit(soon + timedelta(days=2), "cr-muted-4")], self.clock.now(),
                                    complete=False)
            muted.tick()   # its 72 h reminder is recorded unshown
            self.notifier.fail_next = 1000
            self.advance(timedelta(minutes=2))
            await self.svc.read_now(CODEX, with_credit_details=True)   # a third credit: no send works for 6 h
            self.advance(timedelta(hours=6))
            self.svc.tick()
        text = "\n".join(logs.output)
        for credit_id in (first, second, third, "cr-muted-4"):
            self.assertNotIn(credit_id, text)

        def short(credit_id):
            return "~" + hashlib.sha256(credit_id.encode()).hexdigest()[:8]

        for line in (f"Sent credit:{short(first)}:24h", f"Snoozed credit:{short(first)}:24h until",
                     f"Holding new-credit:{short(second)}", f"Sent new-credit:{short(second)}",
                     f"Sent credit:{short(second)}:24h", f"Muted credit:{short('cr-muted-4')}:72h",
                     f"Dropped new-credit:{short(third)}: it expired"):
            self.assertIn(line, text)

    async def test_provider_failure_is_an_unavailable_read(self):
        async def broken():
            raise RuntimeError("a private detail")

        self.claude.read = broken
        with self.assertLogs("tokenoia.service", "WARNING") as logs:
            await self.svc.read_now(CLAUDE)   # held back for a second read, 2 min later
            self.clock.advance(timedelta(minutes=2))
            snap = await self.svc.read_now(CLAUDE)
        self.assertEqual(logs.output, ["WARNING:tokenoia.service:Reading Claude failed (RuntimeError)"] * 2)
        self.assertEqual((snap.health.ok, snap.health.code, snap.health.message), (
            False, "unavailable", "Tokenoia couldn't read Claude usage (an internal error). It will keep retrying."))
        self.assertEqual(self.store.latest_snapshot(CLAUDE), snap)

    async def test_failed_state_json_write_keeps_the_snapshot(self):
        blocker = self.dir / "blocker"
        blocker.write_text("")
        svc = self.make(state_json=blocker / "state.json")   # its folder can't be made
        with self.assertLogs("tokenoia.service", "WARNING") as logs:
            snap = await svc.read_now(CODEX)
        self.assertEqual(self.store.latest_snapshot(CODEX), snap)
        self.assertEqual(len(self.api.snapshot_changed), 1)   # the signal goes out all the same
        [line] = logs.output
        self.assertIn("state.json can't be written", line)
        self.assertNotIn(str(self.dir), line)

    async def test_close_failure_logged_by_type(self):
        self.claude.close_error = RuntimeError("a private detail")
        with self.assertLogs("tokenoia.service", "WARNING") as logs:
            await self.svc.close()
        self.assertTrue(self.codex.closed)
        self.assertEqual(len(logs.records), 1)
        self.assertIn("RuntimeError", logs.output[0])
        self.assertNotIn("private", logs.output[0])


class ServicePathTest(unittest.TestCase):
    def test_the_session_path_is_kept(self):
        # ~/.local/bin goes first when it is missing, as ~/.profile puts it, and the system folders last.
        env = {"HOME": "/home/jo", "PATH": "/home/jo/.nvm/versions/node/v24.1.0/bin:/usr/bin:/bin"}
        self.assertEqual(with_service_path(env)["PATH"],
                         "/home/jo/.local/bin:/home/jo/.nvm/versions/node/v24.1.0/bin:/usr/bin:/bin:/usr/local/bin")
        self.assertEqual(env["PATH"], "/home/jo/.nvm/versions/node/v24.1.0/bin:/usr/bin:/bin")   # a copy
        self.assertEqual(with_service_path({"HOME": "/home/jo"})["PATH"],
                         "/home/jo/.local/bin:/usr/local/bin:/usr/bin:/bin")
        for path in ("/home/jo/.local/bin:/usr/local/bin:/usr/bin:/bin",
                     "/usr/local/bin:/usr/bin:/bin:/home/jo/.local/bin"):
            full = {"HOME": "/home/jo", "PATH": path}
            self.assertEqual(with_service_path(full), full)   # the user's own order stays

    def test_the_native_claude_code_comes_before_an_older_copy_on_the_session_path(self):
        # A zsh login, or a ~/.local/bin made since the login, leaves the folder off the session's PATH. Only the
        # first claude on PATH is listed (find_claude_binaries), so an old npm copy in a system folder hid the native
        # Claude Code behind ~/.local/bin/claude, and the service ran that old copy, or none.
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        home, system = root / "home", root / "usr"
        native = home / ".local" / "share" / "claude" / "versions" / "2.1.400"
        package = system / "lib" / "node_modules" / "@anthropic-ai" / "claude-code"
        for path in (native, package / "cli.js"):
            path.parent.mkdir(parents=True)
            path.write_text("#!/bin/sh\nexit 1\n")
            path.chmod(0o755)
        (package / "package.json").write_text('{"version": "2.0.10"}')
        for link, target in ((home / ".local" / "bin" / "claude", native),
                             (system / "bin" / "claude", package / "cli.js")):
            link.parent.mkdir(parents=True)
            link.symlink_to(target)
        path = with_service_path({"HOME": str(home), "PATH": str(system / "bin")})["PATH"]
        found = find_claude_binaries(home, path, run_version=lambda binary: "2.0.10 (Claude Code)", prefixes=[system])
        self.assertEqual(pick_claude(found), FoundBinary(home / ".local" / "bin" / "claude", (2, 1, 400), "path"))
        self.assertEqual(older_claude_copies(found), [FoundBinary(system / "bin" / "claude", (2, 0, 10), "npm")])


if __name__ == "__main__":
    unittest.main()
