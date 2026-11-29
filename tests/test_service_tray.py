"""The service drives the tray item: an update at every publish and tick, the widget's presence, the Refresh click and
the "no tray" notice. The tray is a fake that records its updates; nothing here touches a bus.
"""
import json
import math
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from tests.test_service_flow import (BERLIN, CLAUDE, CODEX, T0, FailingNotifier, FakeClaude, FakeCodex, FakeMonotonic,
                                     StubApi, snap_weekly, wait_until)
from tokenoia.config import Config
from tokenoia.service import NO_TRAY_GRACE, Service
from tokenoia.store import Store
from tokenoia.timeutil import FakeClock
from tokenoia.widgets import LEASE_SECONDS


class FakeTray:
    def __init__(self):
        self.contents = []
        self.host = False

    def update(self, content):
        self.contents.append(content)

    def host_available(self):
        return self.host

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

    def make(self, **kwargs):
        svc = Service(Config(claude_helper_mode="long-lived"), self.store, self.notifier, self.clock, BERLIN,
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

    async def test_no_tray_notice_not_on_kde(self):
        svc = self.make(desktop="KDE")
        await svc.start()
        self.advance(timedelta(minutes=10))
        svc.tick()
        self.assertNotIn("No tray found", self.titles())


if __name__ == "__main__":
    unittest.main()
