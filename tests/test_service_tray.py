"""The service drives the tray item: an update at every publish and tick, the widget's presence, the Refresh click and
the wait its row shows, and the "no tray" notice. The tray is a fake that records its updates; nothing here touches a
bus.
"""
import asyncio
import json
import math
import tempfile
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from tests.test_service_flow import (BERLIN, CLAUDE, CODEX, T0, FailingNotifier, FakeClaude, FakeCodex, FakeMonotonic,
                                     StubApi, snap_claude, snap_weekly, unhealthy, wait_until)
from tokenoia.config import Config
from tokenoia.service import CODEX_REFRESH_GAP, NO_TRAY_GRACE, Service
from tokenoia.store import Store
from tokenoia.timeutil import FakeClock
from tokenoia.tray_view import RefreshRow
from tokenoia.widgets import LEASE_SECONDS

LONG_LIVED = Config(claude_helper_mode="long-lived")   # Claude's manual-refresh gap is 2 min, as Codex's
ON_DEMAND = Config(claude_helper_mode="on-demand", claude_interval_minutes=15)   # 15 min, and no cadence note
CLAUDE_ONLY = replace(LONG_LIVED, codex_enabled=False)
CODEX_ONLY = replace(LONG_LIVED, claude_enabled=False)


def waiting(minutes):
    """The Refresh row while no provider can be read for this many minutes, rounded up."""
    return RefreshRow(f"Refresh in {minutes} min", False)


class FakeTray:
    """Records its updates. host is whether a host shows the item now; host_seen() stays true once it has, as
    TrayItem's does."""

    def __init__(self):
        self.contents = []
        self._host = self._seen = False

    @property
    def host(self):
        return self._host

    @host.setter
    def host(self, value):
        self._host = value
        self._seen = self._seen or value

    def update(self, content):
        self.contents.append(content)

    def host_available(self):
        return self.host

    def host_seen(self):
        return self._seen

    def close(self):
        pass


class RaisingTray(FakeTray):
    def update(self, content):
        raise RuntimeError("the tray failed")


class ServiceTrayTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.dir / "t.db")
        self.addCleanup(self.store.close)
        self.clock = FakeClock(T0)
        self.monotonic = FakeMonotonic()
        self.notifier = FailingNotifier()
        self.calls = []
        self.claude = FakeClaude(self.clock, self.calls)
        self.codex = FakeCodex(self.clock, self.calls)
        self.tray = FakeTray()
        self.api = StubApi(self.calls)
        self.svc = self.make()

    async def asyncTearDown(self):
        for svc in self.services:
            await svc.close()

    services = ()

    def make(self, config=LONG_LIVED, **kwargs):
        svc = Service(config, self.store, self.notifier, self.clock, BERLIN,
                      claude=self.claude, codex=self.codex, api=self.api, monotonic=self.monotonic,
                      state_json=self.dir / "run" / "state.json", machine_id="m1", **kwargs)
        svc.tray = self.tray
        self.services = [*self.services, svc]
        return svc

    def advance(self, delta):
        self.clock.advance(delta)
        self.monotonic.advance(delta.total_seconds())

    def titles(self):
        return [n.title for n in self.notifier.sent]

    def refresh_row(self):
        """The Refresh row of the tray item's latest content."""
        return self.tray.contents[-1].refresh

    async def test_publish_updates_tray(self):
        await self.svc.read_now(CLAUDE)
        await self.svc.read_now(CODEX)
        label = self.tray.contents[-1].label
        self.assertIn("10%", label)
        self.assertEqual(label.count("%"), 2)

    async def test_tick_updates_tray(self):
        before = len(self.tray.contents)
        self.svc.tick()
        self.svc.tick()
        self.assertEqual(len(self.tray.contents), before + 2)

    async def test_widget_active_turns_passive(self):
        await self.svc.read_now(CLAUDE)
        self.assertEqual(self.tray.contents[-1].status, "Active")
        self.svc.set_widget_active(":1.9", "7", True)
        self.assertEqual(self.tray.contents[-1].status, "Passive")
        self.svc.set_widget_active(":1.9", "7", False)
        self.assertEqual(self.tray.contents[-1].status, "Active")

    async def test_widget_claim_lapses_at_a_tick(self):
        # The widget's false was lost, and it renews no more: the tray comes back at the first tick past the lease.
        await self.svc.read_now(CLAUDE)
        self.svc.set_widget_active(":1.9", "7", True)
        self.advance(timedelta(seconds=LEASE_SECONDS))
        self.svc.tick()
        self.assertEqual(self.tray.contents[-1].status, "Passive")
        self.advance(timedelta(minutes=1))
        self.svc.tick()
        self.assertEqual(self.tray.contents[-1].status, "Active")

    async def test_renewed_widget_claim_holds(self):
        await self.svc.read_now(CLAUDE)
        self.svc.set_widget_active(":1.9", "7", True)
        for _ in range(10):   # the widget renews its claim with every poll, once a minute
            self.advance(timedelta(minutes=1))
            self.svc.set_widget_active(":1.9", "7", True)
            self.svc.tick()
        self.assertEqual(self.tray.contents[-1].status, "Passive")

    async def test_tray_refresh_reads(self):
        self.svc._refresh_all()
        await wait_until(lambda: self.claude.reads == 1 and self.codex.reads == 1)

    async def test_refresh_row_waits_after_a_read(self):
        await self.svc.read_now(CLAUDE)
        self.assertEqual(self.refresh_row(), RefreshRow())   # Codex can still be read
        await self.svc.read_now(CODEX)
        self.assertEqual(self.refresh_row(), waiting(2))
        for seconds, row in ((61, waiting(1)), (58, waiting(1)), (1, RefreshRow())):   # 59 s left, 1 s, none
            self.advance(timedelta(seconds=seconds))
            self.svc.tick()
            self.assertEqual(self.refresh_row(), row)

    async def test_refresh_row_shows_the_soonest_wait(self):
        svc = self.make(ON_DEMAND)   # Claude waits 15 min after a read, Codex 2
        await svc.read_now(CLAUDE)
        self.advance(timedelta(minutes=1))
        await svc.read_now(CODEX)
        self.assertEqual(self.refresh_row(), waiting(2))
        self.advance(CODEX_REFRESH_GAP)
        svc.tick()
        self.assertEqual(self.refresh_row(), RefreshRow())

    async def test_codex_alone_waiting_leaves_refresh_on(self):
        # A click reads Claude, so the row stays on while Codex waits; it waits once Claude has read too.
        await self.svc.read_now(CLAUDE)
        self.advance(timedelta(minutes=2))
        await self.svc.read_now(CODEX)
        self.assertEqual(self.refresh_row(), RefreshRow())
        self.advance(timedelta(seconds=30))
        await self.svc.read_now(CLAUDE)
        self.assertEqual(self.refresh_row(), waiting(2))   # Codex's 90 s, the sooner
        self.advance(timedelta(seconds=90))
        self.svc.tick()
        self.assertEqual(self.refresh_row(), RefreshRow())

    async def test_a_switched_off_provider_doesnt_count(self):
        for config, provider in ((replace(ON_DEMAND, codex_enabled=False), CLAUDE), (CODEX_ONLY, CODEX)):
            with self.subTest(provider=provider):
                svc = self.make(config)
                await svc.read_now(provider)
                self.assertEqual(self.refresh_row(), waiting(15 if provider is CLAUDE else 2))
                self.advance(timedelta(minutes=15 if provider is CLAUDE else 2))
                svc.tick()
                self.assertEqual(self.refresh_row(), RefreshRow())

    async def test_refresh_row_waits_for_a_rate_limit_lockout(self):
        svc = self.make(CLAUDE_ONLY)
        self.claude.queue(unhealthy("rate-limited", retry_at=T0 + timedelta(minutes=30)))
        await svc.read_now(CLAUDE)
        self.assertEqual(self.refresh_row(), waiting(30))
        self.advance(timedelta(minutes=2))   # the gap is over, the lockout isn't
        svc.tick()
        self.assertEqual(self.refresh_row(), waiting(28))

    async def test_problems_a_read_cant_solve_hold_the_row_for_the_gap_alone(self):
        # Only the gap holds the row back, as it holds refresh() back: once the user has installed or updated the
        # binary, a click reads it again. A failed Claude read is stored with the error backoff's retry_at, which
        # doesn't count.
        for config, provider, code in ((CLAUDE_ONLY, CLAUDE, "no-binary"), (CLAUDE_ONLY, CLAUDE, "update-claude"),
                                       (CODEX_ONLY, CODEX, "update-codex")):
            with self.subTest(code=code):
                svc = self.make(config)
                fake = self.claude if provider is CLAUDE else self.codex
                fake.queue(unhealthy(code))
                snapshot = await svc.read_now(provider)
                self.assertEqual(snapshot.health.code, code)
                if provider is CLAUDE:
                    self.assertGreaterEqual(snapshot.health.retry_at - snapshot.taken_at, timedelta(minutes=20))
                self.assertEqual(self.refresh_row(), waiting(2))
                self.advance(timedelta(minutes=2))
                svc.tick()
                self.assertEqual(self.refresh_row(), RefreshRow())
                reads = fake.reads
                self.assertEqual(svc.refresh(provider), (True, 0))
                await wait_until(lambda: fake.reads == reads + 1 and not svc._reading)   # read and stored

    async def test_the_row_comes_back_when_the_wait_ends(self):
        # Not at the next tick, up to a minute late: the service refreshes the tray once more when the wait ends.
        await self.svc.read_now(CLAUDE)
        await self.svc.read_now(CODEX)
        timer = self.svc._tray_timer
        self.assertAlmostEqual(timer.when() - asyncio.get_running_loop().time(), 120, delta=1)
        self.advance(timedelta(seconds=119.9))
        self.svc.tick()
        self.assertTrue(timer.cancelled())   # the new one replaced it
        self.assertEqual(self.refresh_row(), waiting(1))
        updates = len(self.tray.contents)
        self.advance(timedelta(seconds=0.1))   # with no tick after it
        await wait_until(lambda: len(self.tray.contents) > updates)
        self.assertEqual(self.refresh_row(), RefreshRow())
        self.assertIsNone(self.svc._tray_timer)   # nothing to wait for

    async def test_close_cancels_the_tray_refresh_still_to_come(self):
        await self.svc.read_now(CLAUDE)
        await self.svc.read_now(CODEX)
        timer = self.svc._tray_timer
        await self.svc.close()
        self.assertTrue(timer.cancelled())
        self.svc._refresh_tray(self.clock.now())   # as a publish while closing would
        self.assertIsNone(self.svc._tray_timer)

    async def test_an_accepted_tray_refresh_shows_the_wait_at_once(self):
        # The reads haven't started yet, and a second click would be refused already.
        self.svc._refresh_all()
        self.assertEqual(self.refresh_row(), waiting(2))
        self.assertEqual((self.claude.reads, self.codex.reads), (0, 0))
        self.assertEqual(self.svc.refresh("claude"), (False, 120))
        await wait_until(lambda: self.claude.reads == 1 and self.codex.reads == 1)
        self.assertEqual(self.refresh_row(), waiting(2))

    async def test_a_read_shows_the_wait_from_its_start(self):
        # refresh() counts the wait from a read's start, so the row waits from then, not from the read's end, when
        # it publishes. A click meanwhile is refused and starts nothing.
        svc = self.make(CLAUDE_ONLY)
        svc.tick()
        self.assertEqual(self.refresh_row(), RefreshRow())
        self.claude.queue(snap_claude(20), delay=0.2)
        reading = asyncio.ensure_future(svc.read_now(CLAUDE))
        await wait_until(lambda: self.claude.reads == 1)
        self.assertEqual(self.refresh_row(), waiting(2))
        self.assertEqual(svc.refresh("claude"), (False, 120))
        svc._refresh_all()
        self.assertEqual(self.refresh_row(), waiting(2))
        await reading
        self.assertEqual(self.claude.reads, 1)

    async def test_a_failure_held_back_keeps_the_wait(self):
        # A failed read held back for a second one publishes nothing, as after a resume before the network is back:
        # the row waits all the same, as refresh() does, and comes back when the gap ends.
        svc = self.make(CODEX_ONLY)
        svc.tick()
        self.assertEqual(self.refresh_row(), RefreshRow())
        self.codex.queue(unhealthy("unavailable"))
        snapshot = await svc.read_now(CODEX)
        self.assertEqual(snapshot.health.code, "unavailable")
        self.assertIsNone(self.store.latest_snapshot(CODEX))   # held back
        self.assertEqual(svc.refresh("codex"), (False, 120))
        self.assertEqual(self.refresh_row(), waiting(2))
        self.advance(CODEX_REFRESH_GAP)
        svc.tick()
        self.assertEqual(self.refresh_row(), RefreshRow())

    async def test_tray_failure_never_breaks_reads_or_ticks(self):
        svc = self.make(desktop="ubuntu:GNOME")
        svc.tray = RaisingTray()
        self.codex.queue(snap_weekly(70), snap_weekly(81))
        with self.assertLogs("tokenoia.service", "WARNING") as logs:
            await svc.start()   # the start publishes
            await svc.read_now(CODEX)
            snapshot = await svc.read_now(CODEX)
            self.advance(NO_TRAY_GRACE * 2)
            svc.tick()
        self.assertEqual(snapshot.windows[0].used_percent, 81.0)
        self.assertEqual(self.titles(), ["Codex weekly limit at 81 %", "No tray found"])   # the tick delivered
        self.assertTrue(self.api.events)   # the read's events were emitted
        self.assertEqual(json.loads((self.dir / "run" / "state.json").read_text())["providers"]["codex"]["windows"][0]
                         ["used_percent"], 81.0)
        self.assertIn("The tray item can't be updated (RuntimeError)", logs.output[0])
        svc.tray = None   # the close at teardown publishes again

    async def test_view_failure_still_publishes(self):
        # A reading the view can't take (Infinity): state.json and SnapshotChanged still go out, without a view, and
        # the tray keeps what it showed rather than failing. Without readers, the start publishes and reads nothing.
        svc = Service(Config(), self.store, self.notifier, self.clock, BERLIN, api=self.api, monotonic=self.monotonic,
                      state_json=self.dir / "run" / "state.json", machine_id="m1")
        svc.tray = self.tray
        self.services = [*self.services, svc]
        self.store.add_snapshot(snap_weekly(math.inf))
        with self.assertLogs("tokenoia", "WARNING") as logs:
            await svc.start()
        saved = json.loads((self.dir / "run" / "state.json").read_text())
        self.assertIsNone(saved["view"])
        self.assertEqual(saved["providers"]["codex"]["windows"][0]["used_percent"], math.inf)
        self.assertIsNone(self.api.snapshot_changed[-1]["view"])
        self.assertEqual(self.tray.contents, [])
        self.assertEqual(logs.output, ["WARNING:tokenoia.state_doc:The view can't be built (OverflowError)"])

    async def test_no_tray_notice_waits_for_grace(self):
        svc = self.make(desktop="ubuntu:GNOME")
        await svc.start()
        self.advance(timedelta(seconds=30))
        svc.tick()
        self.assertNotIn("No tray found", self.titles())
        self.advance(timedelta(seconds=31))
        svc.tick()
        self.assertEqual(self.titles().count("No tray found"), 1)
        self.assertIn("no-tray", [n.key for n in self.notifier.sent])
        self.advance(timedelta(minutes=1))
        svc.tick()
        self.assertEqual(self.titles().count("No tray found"), 1)

    async def test_no_tray_notice_not_when_host_is_there(self):
        svc = self.make(desktop="ubuntu:GNOME")
        self.tray.host = True
        await svc.start()
        self.advance(NO_TRAY_GRACE * 2)
        svc.tick()
        self.assertNotIn("No tray found", self.titles())

    async def test_no_tray_notice_not_when_the_tray_goes_for_a_while(self):
        # GNOME Shell switches its AppIndicator extension off while the screen is locked, and the watcher leaves with
        # it. The tray was there before the lock, so the ticks during it send nothing, and none comes later either.
        svc = self.make(desktop="ubuntu:GNOME")
        await svc.start()
        for minutes, host in ((30, True), (5, False), (10, True)):   # half an hour, a lock of 5 min, the unlock
            self.tray.host = host
            for _ in range(minutes):
                self.advance(timedelta(minutes=1))
                svc.tick()
        self.assertNotIn("No tray found", self.titles())

    async def test_no_tray_notice_not_on_kde(self):
        svc = self.make(desktop="KDE")
        await svc.start()
        self.advance(timedelta(minutes=10))
        svc.tick()
        self.assertNotIn("No tray found", self.titles())


if __name__ == "__main__":
    unittest.main()
