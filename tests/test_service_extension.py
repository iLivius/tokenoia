"""The service and Tokenoia's GNOME Shell extension: the tray document it keeps and sends (GetTray, TrayChanged), the
tray item stepping aside while the extension runs and waiting for the first word about it, "No tray found" never sent
once the extension has run, and the settings file that "Settings…" opens (PrepareSettings). The tray and the API are
fakes; nothing here touches a bus.
"""
import stat
import tempfile
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from tests.test_service_flow import (BERLIN, CLAUDE, CODEX, T0, FailingNotifier, FakeClaude, FakeCodex, FakeMonotonic,
                                     StubApi, snap_weekly)
from tests.test_service_tray import LONG_LIVED, FakeTray
from tokenoia.service import NO_TRAY_GRACE, Service
from tokenoia.settings_file import TEMPLATE
from tokenoia.store import Store
from tokenoia.timeutil import FakeClock
from tokenoia.tray_view import empty_tray_doc


class ServiceExtensionTest(unittest.IsolatedAsyncioTestCase):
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
        self.services = []

    async def asyncTearDown(self):
        for svc in self.services:
            await svc.close()

    def make(self, config=LONG_LIVED, tray=True, **kwargs):
        svc = Service(config, self.store, self.notifier, self.clock, BERLIN,
                      claude=self.claude, codex=self.codex, api=self.api, monotonic=self.monotonic,
                      state_json=self.dir / "run" / "state.json", machine_id="m1", **kwargs)
        svc.tray = self.tray if tray else None
        self.services.append(svc)
        return svc

    def advance(self, delta):
        self.clock.advance(delta)
        self.monotonic.advance(delta.total_seconds())

    def statuses(self):
        return [content.status for content in self.tray.contents]

    # The tray document

    async def test_the_doc_follows_the_reads(self):
        svc = self.make()
        self.assertEqual(svc.get_tray(), empty_tray_doc())   # before the first view
        await svc.read_now(CLAUDE)
        await svc.read_now(CODEX)
        doc = svc.get_tray()
        self.assertEqual(doc, self.api.tray_changed[-1])
        self.assertEqual(doc["label"], self.tray.contents[-1].label)
        self.assertEqual(doc["label"].count("%"), 2)
        self.assertEqual(doc["rows"], list(self.tray.contents[-1].rows))
        self.assertEqual([p["letter"] for p in doc["providers"]], ["C", "X"])
        self.assertTrue(all(p["dials"] for p in doc["providers"]))

    async def test_tray_changed_only_when_the_doc_changes(self):
        svc = self.make()
        await svc.start()
        sent, updates = len(self.api.tray_changed), len(self.tray.contents)
        self.assertGreaterEqual(sent, 1)   # the start published
        for _ in range(3):   # nothing changes: no read, no wait
            svc.tick()
        self.assertEqual(len(self.api.tray_changed), sent)
        self.assertEqual(len(self.tray.contents), updates + 3)   # the tray item is refreshed all the same
        self.codex.queue(snap_weekly(70))
        await svc.read_now(CODEX)
        self.assertGreater(len(self.api.tray_changed), sent)
        self.assertIn("70%", self.api.tray_changed[-1]["label"])

    async def test_the_doc_is_kept_without_a_tray_item(self):
        # show = "never": no tray item, but the extension shows its dials all the same.
        svc = self.make(replace(LONG_LIVED, tray_show="never"), tray=False)
        self.codex.queue(snap_weekly(64))
        await svc.read_now(CODEX)
        self.assertIn("64%", svc.get_tray()["label"])
        self.assertEqual(svc.get_tray(), self.api.tray_changed[-1])

    async def test_the_refresh_row_counts_down_in_the_doc(self):
        svc = self.make()
        await svc.read_now(CLAUDE)
        await svc.read_now(CODEX)
        self.assertEqual(svc.get_tray()["refresh"], {"label": "Refresh in 2 min", "enabled": False})
        self.advance(timedelta(seconds=61))
        svc.tick()
        self.assertEqual(self.api.tray_changed[-1]["refresh"], {"label": "Refresh in 1 min", "enabled": False})
        self.advance(timedelta(seconds=59))
        svc.tick()
        self.assertEqual(self.api.tray_changed[-1]["refresh"], {"label": "Refresh", "enabled": True})

    async def test_refresh_all_shows_the_wait_at_once(self):
        svc = self.make()
        await svc.start()
        svc.refresh_all()
        self.assertEqual(svc.get_tray()["refresh"], {"label": "Refresh in 2 min", "enabled": False})
        self.assertEqual(self.api.tray_changed[-1], svc.get_tray())

    # The tray item and the extension

    async def test_the_tray_item_steps_aside_while_the_extension_runs(self):
        svc = self.make()
        await svc.read_now(CLAUDE)
        self.assertEqual(self.statuses()[-1], "Active")
        svc.set_extension_present(True)
        self.assertEqual(self.statuses()[-1], "Passive")
        svc.set_extension_present(False)
        self.assertEqual(self.statuses()[-1], "Active")

    async def test_the_tray_item_stays_aside_for_attention(self):
        # A limit reached makes the tray item ask for attention, which a KDE widget lets through; the extension's
        # label shows it in the same place, so the item stays hidden.
        svc = self.make()
        svc.set_extension_present(True)
        self.codex.queue(snap_weekly(100))
        await svc.read_now(CODEX)
        self.assertEqual(self.statuses()[-1], "Passive")
        svc.set_extension_present(False)
        self.assertEqual(self.statuses()[-1], "NeedsAttention")

    async def test_always_shows_both(self):
        svc = self.make(replace(LONG_LIVED, tray_show="always"))
        svc.set_extension_present(True)
        await svc.read_now(CLAUDE)
        self.assertEqual(self.statuses()[-1], "Active")

    async def test_the_same_word_twice_changes_nothing(self):
        svc = self.make()
        await svc.read_now(CLAUDE)
        svc.set_extension_present(True)
        before = len(self.tray.contents)
        svc.set_extension_present(True)
        self.assertEqual(len(self.tray.contents), before)

    async def test_the_tray_item_waits_for_the_first_word(self):
        # With extension_watched, as run_service makes it, the tray item shows nothing until the watch first answers,
        # so it never shows for a moment at login beside the extension's dials. The extension's doc goes out at once.
        for present, status in ((False, "Active"), (True, "Passive")):
            with self.subTest(present=present):
                self.tray = FakeTray()
                svc = self.make(extension_watched=True)
                await svc.start()
                svc.tick()
                self.assertEqual(self.tray.contents, [])
                self.assertEqual(self.api.tray_changed[-1], svc.get_tray())
                self.assertNotEqual(svc.get_tray(), empty_tray_doc())
                svc.set_extension_present(present)
                self.assertEqual(self.statuses(), [status])
                svc.tick()
                self.assertEqual(self.statuses(), [status, status])

    # "No tray found"

    async def test_no_tray_notice_not_while_the_extension_runs(self):
        svc = self.make(desktop="ubuntu:GNOME")
        svc.set_extension_present(True)
        await svc.start()
        self.advance(NO_TRAY_GRACE * 2)
        svc.tick()
        self.assertNotIn("No tray found", [n.title for n in self.notifier.sent])

    async def test_no_tray_notice_not_once_the_extension_has_run(self):
        # GNOME Shell switches extensions off while the screen is locked: the extension's name goes, and comes back.
        svc = self.make(desktop="ubuntu:GNOME")
        await svc.start()
        svc.set_extension_present(True)
        self.advance(timedelta(seconds=30))
        svc.tick()
        svc.set_extension_present(False)
        for _ in range(5):
            self.advance(timedelta(minutes=1))
            svc.tick()
        self.assertNotIn("No tray found", [n.title for n in self.notifier.sent])

    async def test_no_tray_notice_without_the_extension(self):
        svc = self.make(desktop="ubuntu:GNOME")
        await svc.start()
        svc.set_extension_present(False)
        self.advance(NO_TRAY_GRACE * 2)
        svc.tick()
        self.assertEqual([n.title for n in self.notifier.sent].count("No tray found"), 1)

    # "Settings…"

    async def test_prepare_settings_makes_the_file(self):
        path = self.dir / "config" / "tokenoia" / "config.toml"
        svc = self.make(settings_path=path)
        self.assertEqual(svc.prepare_settings(), path.as_uri())
        self.assertEqual(path.read_text(), TEMPLATE)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        path.write_text("role = 'secondary'\n")
        self.assertEqual(svc.prepare_settings(), path.as_uri())
        self.assertEqual(path.read_text(), "role = 'secondary'\n")

    async def test_prepare_settings_without_a_path_raises(self):
        with self.assertRaises(NotImplementedError):
            self.make().prepare_settings()


if __name__ == "__main__":
    unittest.main()
