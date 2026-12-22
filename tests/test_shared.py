import json
import os
import sqlite3
import stat
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from tokenoia import shared as shared_module
from tokenoia.config import Config
from tokenoia.model import Offer, Provider, SharedItem
from tokenoia.notifier import RecordingNotifier
from tokenoia.service import Service
from tokenoia.shared import (HEARTBEAT_EVERY, SHARED_FILE, SharedDoc, SharedSync, merge, read_shared,
                             should_notify, write_shared)
from tokenoia.store import Store
from tokenoia.timeutil import FakeClock, to_iso

T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
EXP = datetime(2026, 12, 10, 22, 0, tzinfo=UTC)
BERLIN = ZoneInfo("Europe/Berlin")
OFFER = Offer("a1b2c3d4", Provider.CLAUDE, "Free full reset", EXP, "https://clau.de/reset", False, T0, "m1")


def offer_item(id="a1b2c3d4", used=False, at=T0, machine_id="m1", deleted=False):
    """The shared item of Task 2's test offer, with that id, used flag, time, machine and deleted flag."""
    data = {"provider": "claude", "title": "Free full reset", "expires_at": to_iso(EXP),
            "link": "https://clau.de/reset", "used": used, "source": "user"}
    return SharedItem("offer", id, data, at, machine_id, deleted)


def sent_item(key, at, machine_id="m2"):
    return SharedItem("sent", key, {"at": to_iso(at)}, at, machine_id)


def doc(*items, heartbeats=None):
    return SharedDoc({(i.kind, i.id): i for i in items}, heartbeats or {})


def doc_with_primary(at):
    """A document holding only m2's primary heartbeat, at that time."""
    return doc(heartbeats={"m2": ("primary", at)})


DOC = doc(offer_item(), sent_item("offer:a1b2c3d4:72h", T0), heartbeats={"m1": ("primary", T0)})


class SharedTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        db_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.dir / SHARED_FILE
        self.clock = FakeClock(T0)
        self.store = Store(db_dir / "a.db")
        self.addCleanup(self.store.close)
        self.sync = SharedSync(self.dir, self.store, "m1", "primary", self.clock)
        self.db_dir = db_dir

    def other_machine(self, machine_id="m2", role="secondary"):
        """Return (store, sync) of a second machine that shares the folder."""
        store = Store(self.db_dir / f"{machine_id}.db")
        self.addCleanup(store.close)
        return store, SharedSync(self.dir, store, machine_id, role, self.clock)

    def test_a_missing_folder_is_made(self):
        # Its parent, the folder the sync tool shares, exists: the folder is made, the owner's alone.
        folder = self.dir / "tokenoia"
        store, sync = self.other_machine()
        sync = SharedSync(folder, store, "m2", "secondary", self.clock)
        sync.beat()
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        self.assertTrue((folder / SHARED_FILE).exists())

    def test_a_missing_parent_is_said_once(self):
        # No sync tool's folder: making one would share nothing, so the problem is logged, once until it's over.
        parent = self.dir / "Sync"
        store, _ = self.other_machine()
        sync = SharedSync(parent / "tokenoia", store, "m2", "secondary", self.clock)
        with self.assertLogs("tokenoia.shared", "WARNING") as logs:
            sync.beat()
            sync.beat()
            sync.pull()
        self.assertEqual([r.getMessage() for r in logs.records],
                         ["The shared folder's parent folder doesn't exist, so nothing is shared: is your sync tool "
                          "set up? Tokenoia makes the shared folder itself once its parent is there"])
        self.assertFalse(parent.exists())
        parent.mkdir()
        with self.assertLogs("tokenoia.shared", "INFO") as logs:
            sync.beat()
        self.assertEqual([r.getMessage() for r in logs.records], ["The shared file can be written again"])
        self.assertTrue((parent / "tokenoia" / SHARED_FILE).exists())

    def test_lww_per_item(self):
        local = doc(offer_item(used=False, at=T0, machine_id="m1"))
        remote = doc(offer_item(used=True, at=T0 + timedelta(minutes=5), machine_id="m2"))
        for merged in (merge(local, remote), merge(remote, local)):
            item = merged.items[("offer", "a1b2c3d4")]
            self.assertTrue(item.data["used"])
            self.assertEqual((item.updated_at, item.machine_id), (T0 + timedelta(minutes=5), "m2"))

    def test_tie_breaks_on_machine_id(self):
        a = doc(offer_item(used=False, machine_id="m1"))
        b = doc(offer_item(used=True, machine_id="m2"))
        for merged in (merge(a, b), merge(b, a)):
            self.assertEqual(merged.items[("offer", "a1b2c3d4")].machine_id, "m2")
            self.assertTrue(merged.items[("offer", "a1b2c3d4")].data["used"])

    def test_tombstone_newer_wins(self):
        local = doc(offer_item(used=True, at=T0 + timedelta(minutes=5), machine_id="m1"))
        remote = doc(offer_item(at=T0 + timedelta(minutes=6), machine_id="m2", deleted=True))
        for merged in (merge(local, remote), merge(remote, local)):
            self.assertTrue(merged.items[("offer", "a1b2c3d4")].deleted)
        # and a remote tombstone removes the offer from the store
        self.store.add_offer(OFFER)
        write_shared(self.path, remote, "m2")
        self.assertEqual(self.sync.pull(), 1)
        self.assertIsNone(self.store.get_offer("a1b2c3d4"))

    def test_heartbeats_keep_newest_per_machine(self):
        a = doc(heartbeats={"m1": ("primary", T0), "m2": ("secondary", T0 + timedelta(minutes=1))})
        b = doc(heartbeats={"m1": ("primary", T0 + timedelta(minutes=5)), "m2": ("secondary", T0)})
        for merged in (merge(a, b), merge(b, a)):
            self.assertEqual(merged.heartbeats, {"m1": ("primary", T0 + timedelta(minutes=5)),
                                                 "m2": ("secondary", T0 + timedelta(minutes=1))})

    def test_atomic_write(self):
        write_shared(self.path, DOC, "m1"); write_shared(self.path, DOC, "m1")
        self.assertIsNotNone(read_shared(self.path)); self.assertEqual(list(self.path.parent.glob("*.tmp")), [])
        self.assertEqual(read_shared(self.path), DOC)

    def test_write_goes_through_a_private_temporary_file(self):
        modes = []
        real_replace = os.replace

        def spy(src, dst):
            modes.append((Path(src).name, stat.S_IMODE(os.stat(src).st_mode)))
            real_replace(src, dst)

        with mock.patch.object(shared_module.os, "replace", spy):
            write_shared(self.path, DOC, "m1")
        self.assertEqual(modes, [(f".{SHARED_FILE}.m1.tmp", 0o600)])

    def test_file_format(self):
        write_shared(self.path, DOC, "m1")
        data = json.loads(self.path.read_text())
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["heartbeats"], {"m1": {"role": "primary", "at": "2026-11-28T10:00:00Z"}})
        self.assertIn({"kind": "sent", "id": "offer:a1b2c3d4:72h", "data": {"at": "2026-11-28T10:00:00Z"},
                       "updated_at": "2026-11-28T10:00:00Z", "machine_id": "m2", "deleted": False}, data["items"])

    def test_corrupt_shared_file_keeps_local(self):   # Review Focus 5
        self.store.add_offer(OFFER)
        self.path.write_text("{not json"); before = self.store.export_sync_items()
        with self.assertLogs("tokenoia.shared", "WARNING"):
            self.assertIsNone(read_shared(self.path)); self.assertEqual(self.sync.pull(), 0)
        self.assertEqual(self.store.export_sync_items(), before)

    def test_invalid_entries_skipped_and_the_rest_kept(self):
        good = {"kind": "offer", "id": "a1b2c3d4", "updated_at": "2026-11-28T10:00:00Z", "machine_id": "m2",
                "deleted": False, "data": offer_item().data}
        bad = [{**good, "kind": "credit"}, {**good, "id": "b2", "updated_at": "yesterday"},
               {**good, "id": "b3", "data": {**good["data"], "used": "no"}}, {**good, "id": "b4", "deleted": 1},
               {"kind": "sent", "id": "k", "data": {"at": "2026-11-28T10:00:00"}, "updated_at": "2026-11-28T10:00Z",
                "machine_id": "m2", "deleted": False}, "not an item"]
        self.path.write_text(json.dumps({"version": 1, "items": [*bad, good], "heartbeats": {
            "m2": {"role": "primary", "at": "2026-11-28T10:00Z"}, "m3": {"role": "boss", "at": "2026-11-28T10:00Z"}}}))
        with self.assertLogs("tokenoia.shared", "WARNING") as logs:
            loaded = read_shared(self.path)
        self.assertEqual(list(loaded.items), [("offer", "a1b2c3d4")])
        self.assertEqual(loaded.heartbeats, {"m2": ("primary", T0)})
        self.assertFalse(any("Free full reset" in line or "b2" in line for line in logs.output))

    def test_other_versions_do_not_parse(self):
        for version in (0, "1", True, None):
            self.path.write_text(json.dumps({"version": version, "items": [], "heartbeats": {}}))
            with self.assertLogs("tokenoia.shared", "WARNING"):
                self.assertIsNone(read_shared(self.path))
        self.path.write_text(json.dumps({"version": 2, "items": [], "heartbeats": {}}))
        self.assertIsNone(read_shared(self.path))   # push() is the one to warn about a newer file

    def test_newer_version_file_never_overwritten(self):
        self.store.add_offer(OFFER)
        text = json.dumps({"version": 2, "items": [], "heartbeats": {}})
        self.path.write_text(text)
        with self.assertLogs("tokenoia.shared", "WARNING"):
            self.sync.push()
        self.assertEqual(self.path.read_text(), text)

    def test_missing_file_reads_none(self):
        self.assertIsNone(read_shared(self.path))
        self.assertIsNone(self.sync.doc)

    def test_should_notify(self):
        self.assertTrue(should_notify(Config(), None, T0))
        self.assertTrue(should_notify(Config(role="secondary"), None, T0))
        self.assertFalse(should_notify(Config(role="secondary", shared_folder=self.dir), doc_with_primary(T0 - timedelta(minutes=10)), T0))
        self.assertTrue(should_notify(Config(role="secondary", shared_folder=self.dir), doc_with_primary(T0 - timedelta(minutes=16)), T0))
        self.assertFalse(should_notify(Config(mute_notifications=True), None, T0))

    def test_should_notify_ignores_own_heartbeats(self):
        secondary = Config(role="secondary", shared_folder=self.dir)
        own = doc(heartbeats={"m1": ("primary", T0 - timedelta(minutes=1))})
        self.assertFalse(should_notify(secondary, own, T0))
        self.assertTrue(should_notify(secondary, own, T0, machine_id="m1"))
        both = doc(heartbeats={"m1": ("primary", T0), "m2": ("primary", T0 - timedelta(minutes=1))})
        self.assertFalse(should_notify(secondary, both, T0, machine_id="m1"))

    def test_muted_machine_sends_no_heartbeat(self):
        sync = SharedSync(self.dir, self.store, "m1", "primary", self.clock, muted=True)
        sync.beat()
        self.assertEqual(read_shared(self.path).heartbeats, {})
        self.assertEqual(sync.doc.heartbeats, {})

    def test_should_notify_edges(self):
        secondary = Config(role="secondary", shared_folder=self.dir)
        self.assertTrue(should_notify(secondary, None, T0))
        self.assertTrue(should_notify(secondary, doc(heartbeats={"m2": ("secondary", T0)}), T0))
        self.assertFalse(should_notify(secondary, doc_with_primary(T0 - timedelta(minutes=15)), T0))
        newest = doc(heartbeats={"m2": ("primary", T0 - timedelta(hours=1)), "m3": ("primary", T0)})
        self.assertFalse(should_notify(secondary, newest, T0))
        self.assertTrue(should_notify(Config(shared_folder=self.dir), doc_with_primary(T0), T0))

    def test_pull_imports_and_push_exports(self):
        write_shared(self.path, doc(offer_item(id="x1", machine_id="m2")), "m2")
        self.assertEqual(self.sync.pull(), 1)
        self.assertEqual(self.store.get_offer("x1").machine_id, "m2")
        self.assertEqual(self.sync.pull(), 0)
        self.store.add_offer(replace(OFFER, id="y1"))
        self.sync.push()
        self.assertEqual(set(read_shared(self.path).items), {("offer", "x1"), ("offer", "y1")})

    def test_push_writes_only_on_change(self):
        self.store.add_offer(OFFER)
        self.sync.push()
        with mock.patch.object(shared_module, "write_shared") as write:
            self.sync.push()
            self.sync.pull()
        write.assert_not_called()

    def test_sent_keys_shared(self):
        write_shared(self.path, doc(sent_item("offer:a1b2c3d4:72h", T0)), "m2")
        self.sync.pull()
        self.assertTrue(self.store.is_sent("offer:a1b2c3d4:72h"))

    def test_muted_keys_stay_local(self):
        self.store.record_sent(["offer:a1b2c3d4:72h"], T0, shared=False); self.store.record_sent(["offer:a1b2c3d4:24h"], T0); self.sync.push()
        items = read_shared(self.path).items
        self.assertIn(("sent", "offer:a1b2c3d4:24h"), items); self.assertNotIn(("sent", "offer:a1b2c3d4:72h"), items)

    def test_synced_snooze_marks_its_key_sent(self):
        store_b, sync_b = self.other_machine()
        store_b.snooze("credit:cr-1:24h", T0 + timedelta(hours=1))
        sync_b.push()
        self.assertEqual(self.sync.pull(), 1)
        self.assertTrue(self.store.is_sent("credit:cr-1:24h"))
        self.assertEqual(self.store.due_snoozes(T0 + timedelta(hours=1)), ["credit:cr-1:24h"])
        with closing(sqlite3.connect(self.db_dir / "a.db")) as db:
            self.assertEqual(db.execute("SELECT shared FROM notify_log").fetchall(), [(1,)])

    def test_snooze_tombstone_wins(self):
        key = "credit:cr-1:24h"
        store_b, sync_b = self.other_machine()
        store_b.snooze(key, T0 + timedelta(hours=1))
        sync_b.push()
        self.sync.pull()
        self.store.clear_snooze(key, T0 + timedelta(minutes=61))
        sync_b.push()
        self.sync.pull()
        self.assertEqual(self.store.due_snoozes(T0 + timedelta(hours=2)), [])
        # and the clear reaches B
        sync_b.pull()
        self.assertEqual(store_b.due_snoozes(T0 + timedelta(hours=2)), [])

    def test_lost_write_restored(self):
        self.store.add_offer(replace(OFFER, id="x1"))
        self.sync.push()
        write_shared(self.path, doc(offer_item(id="y1", machine_id="m2")), "m2")
        self.sync.pull()
        self.assertEqual(set(read_shared(self.path).items), {("offer", "x1"), ("offer", "y1")})

    def test_conflict_copies_merged(self):
        copy_x = self.dir / "tokenoia-shared.sync-conflict-20261128-120000-ABCDEFG.json"
        copy_y = self.dir / "tokenoia-shared (m2's conflicted copy 2026-11-28).json"
        write_shared(copy_x, doc(offer_item(id="x1", machine_id="m2")), "m2")
        write_shared(copy_y, doc(offer_item(id="y1", machine_id="m3")), "m3")
        self.assertEqual(self.sync.pull(), 2)
        self.assertTrue(copy_x.exists() and copy_y.exists())
        self.assertEqual(set(read_shared(self.path).items), {("offer", "x1"), ("offer", "y1")})

    def test_corrupt_conflict_copy_skipped(self):
        bad = self.dir / "tokenoia-shared.sync-conflict-20261128-120000-ABCDEFG.json"
        bad.write_text("{half")
        write_shared(self.path, doc(offer_item(id="y1", machine_id="m2")), "m2")
        with self.assertLogs("tokenoia.shared", "WARNING"):
            self.assertEqual(self.sync.pull(), 1)
        self.assertEqual(bad.read_text(), "{half")

    def test_old_sent_items_pruned(self):
        self.store.record_sent(["offer:old:72h"], T0 - timedelta(days=31))
        self.store.record_sent(["offer:new:72h"], T0 - timedelta(days=29))
        self.sync.push()
        self.assertEqual([k for k in read_shared(self.path).items if k[0] == "sent"], [("sent", "offer:new:72h")])

    def test_beat_and_doc(self):
        self.sync.beat()
        self.assertEqual(read_shared(self.path).heartbeats, {"m1": ("primary", T0)})
        self.assertEqual(self.sync.doc.heartbeats, {"m1": ("primary", T0)})
        self.clock.advance(timedelta(minutes=5))
        self.sync.push()   # a push keeps the last heartbeat
        self.assertEqual(read_shared(self.path).heartbeats, {"m1": ("primary", T0)})

    def test_doc_includes_conflict_copy_heartbeats(self):
        copy = self.dir / "tokenoia-shared.sync-conflict-20261128-120000-ABCDEFG.json"
        write_shared(copy, doc_with_primary(T0), "m2")
        self.sync.pull()
        self.assertEqual(self.sync.doc.heartbeats, {"m2": ("primary", T0)})
        self.sync.push()
        self.assertEqual(self.sync.doc.heartbeats, {"m2": ("primary", T0)})

    def test_store_export_items(self):
        self.store.add_offer(OFFER)
        self.store.remove_offer("a1b2c3d4", T0 + timedelta(minutes=1), "m1")
        self.store.record_sent(["offer:a1b2c3d4:72h"], T0)
        self.store.snooze("credit:cr-1:24h", T0 + timedelta(hours=1))
        self.store.snooze("credit:cr-2:24h", T0 + timedelta(hours=1))
        self.store.clear_snooze("credit:cr-2:24h", T0 + timedelta(minutes=70))
        items = {(i.kind, i.id): i for i in self.store.export_sync_items()}
        self.assertEqual(items[("offer", "a1b2c3d4")], offer_item(at=T0 + timedelta(minutes=1), deleted=True))
        self.assertEqual(items[("sent", "offer:a1b2c3d4:72h")], sent_item("offer:a1b2c3d4:72h", T0, machine_id=""))
        self.assertEqual(items[("snooze", "credit:cr-1:24h")],
                         SharedItem("snooze", "credit:cr-1:24h", {"until": to_iso(T0 + timedelta(hours=1))}, T0, ""))
        self.assertEqual(items[("snooze", "credit:cr-2:24h")],
                         SharedItem("snooze", "credit:cr-2:24h", {"until": to_iso(T0 + timedelta(hours=1))},
                                    T0 + timedelta(minutes=70), "", True))

    def test_apply_only_when_newer(self):
        self.store.add_offer(OFFER)
        earlier = offer_item(used=True, at=T0 - timedelta(minutes=1), machine_id="m2")
        self.assertFalse(self.store.apply_sync_item(earlier))
        self.assertFalse(self.store.apply_sync_item(offer_item(used=True, at=T0, machine_id="m0")))
        self.assertFalse(self.store.get_offer("a1b2c3d4").used)
        self.assertTrue(self.store.apply_sync_item(offer_item(used=True, at=T0, machine_id="m2")))
        self.assertTrue(self.store.get_offer("a1b2c3d4").used)
        self.assertFalse(self.store.apply_sync_item(offer_item(used=True, at=T0, machine_id="m2")))
        # a remote tombstone for an unknown offer is kept, so an older copy can't bring the offer back
        self.assertTrue(self.store.apply_sync_item(offer_item(id="z1", at=T0, machine_id="m2", deleted=True)))
        self.assertFalse(self.store.apply_sync_item(offer_item(id="z1", at=T0 - timedelta(hours=1), machine_id="m2")))
        self.assertIsNone(self.store.get_offer("z1"))

    def test_shared_item_lives_in_model(self):
        import ast
        from pathlib import Path
        from tokenoia import model, shared
        self.assertIs(shared.SharedItem, model.SharedItem)
        tree = ast.parse((Path(model.__file__).parent / "store.py").read_text())
        imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertNotIn("tokenoia.shared", imported)


class ServiceSharedTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db_dir = db_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.dir / SHARED_FILE
        self.store = Store(db_dir / "t.db")
        self.addCleanup(self.store.close)
        self.store.add_offer(replace(OFFER, expires_at=EXP))
        self.notifier = RecordingNotifier()
        self.clock = FakeClock(EXP - timedelta(hours=72))

    def make(self, role, **config):
        self.shared = SharedSync(self.dir, self.store, "m1", role, self.clock,
                                 muted=config.get("mute_notifications", False))
        self.svc = Service(Config(role=role, shared_folder=self.dir, **config), self.store, self.notifier, self.clock,
                           BERLIN, shared=self.shared)

    def add_remote(self, *items, heartbeats=None):
        """Merge m2's items and heartbeats into the file, as m2 would write them."""
        current = read_shared(self.path) or doc()
        write_shared(self.path, merge(current, doc(*items, heartbeats=heartbeats)), "m2")

    def due_snooze(self, key):
        """m2's live snooze of key, set an hour ago, so due now."""
        now = self.clock.now()
        return SharedItem("snooze", key, {"until": to_iso(now)}, now - timedelta(hours=1), "m2")

    def test_gated_secondary_records_nothing(self):
        self.add_remote(heartbeats={"m2": ("primary", self.clock.now() - timedelta(minutes=5))})
        self.make("secondary")
        self.assertEqual(self.svc.tick(), [])
        self.assertFalse(self.store.is_sent("offer:a1b2c3d4:72h"))
        current = read_shared(self.path)
        self.assertEqual([k for k in current.items if k[0] == "sent"], [])
        self.assertNotIn("m1", current.heartbeats)
        self.clock.advance(timedelta(minutes=11))
        self.assertEqual([n.key for n in self.svc.tick()], ["offer:a1b2c3d4:72h"])
        self.assertIn(("sent", "offer:a1b2c3d4:72h"), read_shared(self.path).items)

    def test_primary_holds_after_startup(self):
        self.make("primary")
        self.assertEqual(self.svc.tick(), [])
        self.add_remote(sent_item("offer:a1b2c3d4:72h", self.clock.now()))
        self.shared.pull()
        self.clock.advance(timedelta(minutes=2))
        self.assertEqual(self.svc.tick(), [])

    def test_primary_notifies_once_the_hold_ends(self):
        self.make("primary")
        self.assertEqual(self.svc.tick(), [])
        self.clock.advance(timedelta(minutes=1, seconds=59))
        self.assertEqual(self.svc.tick(), [])
        self.clock.advance(timedelta(seconds=1))
        self.assertEqual([n.key for n in self.svc.tick()], ["offer:a1b2c3d4:72h"])

    def test_muted_primary_leaves_notifying_to_the_secondary(self):
        self.make("primary", mute_notifications=True)
        self.svc.tick()
        self.clock.advance(HEARTBEAT_EVERY)
        self.svc.tick()   # a beat is due: a muted primary sends none
        self.assertEqual(read_shared(self.path).heartbeats, {})
        store_b = Store(self.db_dir / "m2.db")
        self.addCleanup(store_b.close)
        shared_b = SharedSync(self.dir, store_b, "m2", "secondary", self.clock)
        svc_b = Service(Config(role="secondary", shared_folder=self.dir), store_b, self.notifier, self.clock, BERLIN,
                        shared=shared_b)   # its construction pulls the offer from the file
        self.assertEqual([n.key for n in svc_b.tick()], ["offer:a1b2c3d4:72h"])

    def test_switched_to_secondary_ignores_own_old_heartbeat(self):
        self.make("primary")
        self.clock.advance(timedelta(minutes=2))
        self.svc.tick()   # the hold is over: the 72 h reminder goes out, and the heartbeat is in the file
        self.store.add_offer(replace(OFFER, id="b2", expires_at=self.clock.now() + timedelta(hours=24)))
        self.clock.advance(timedelta(minutes=1))
        self.make("secondary")   # the same machine, restarted as secondary: its primary heartbeat is a minute old
        own_beat = ("primary", self.clock.now() - timedelta(minutes=1))
        self.assertEqual(read_shared(self.path).heartbeats, {"m1": own_beat})
        self.assertEqual([n.key for n in self.svc.tick()], ["offer:b2:24h"])

    def test_muted_primary_leaves_synced_snoozes_alone(self):
        key = "offer:a1b2c3d4:72h"   # B sent it, and the user snoozed it there
        self.add_remote(sent_item(key, self.clock.now() - timedelta(hours=1)), self.due_snooze(key))
        self.make("primary", mute_notifications=True)
        self.clock.advance(timedelta(minutes=2))   # past the startup hold
        self.assertEqual(self.svc.tick(), [])
        self.assertEqual(self.store.due_snoozes(self.clock.now()), [key])
        self.assertFalse(read_shared(self.path).items[("snooze", key)].deleted)
        self.assertEqual(self.notifier.sent, [])

    def test_bad_file_keeps_the_primary_heartbeat(self):
        beat = ("primary", self.clock.now())
        self.add_remote(heartbeats={"m2": beat})
        self.make("secondary")
        self.assertEqual(self.svc.tick(), [])
        self.path.write_text('{"version": 1, "items": [')
        with self.assertLogs("tokenoia.shared", "WARNING"):
            self.shared.pull()
        self.assertEqual(self.shared.doc.heartbeats, {"m2": beat})
        self.clock.advance(timedelta(minutes=1))
        self.assertEqual(self.svc.tick(), [])   # still gated: the primary beat a minute ago
        self.assertFalse(self.store.is_sent("offer:a1b2c3d4:72h"))
        self.assertEqual(read_shared(self.path).heartbeats, {"m2": beat})   # the rewritten file keeps it

    def test_construction_pulls(self):
        self.add_remote(offer_item(id="x1", machine_id="m2"))
        self.make("secondary")
        self.assertIsNotNone(self.store.get_offer("x1"))

    def test_primary_beats_every_five_minutes(self):
        self.make("primary")
        self.svc.tick()
        self.assertEqual(read_shared(self.path).heartbeats, {"m1": ("primary", self.clock.now())})
        first = self.clock.now()
        self.clock.advance(HEARTBEAT_EVERY - timedelta(minutes=1))
        self.svc.tick()
        self.assertEqual(read_shared(self.path).heartbeats, {"m1": ("primary", first)})
        self.clock.advance(timedelta(minutes=1))
        self.svc.tick()
        self.assertEqual(read_shared(self.path).heartbeats, {"m1": ("primary", self.clock.now())})

    def test_tick_pushes(self):
        self.make("secondary")
        self.svc.tick()   # no primary heartbeat: the secondary notifies
        self.store.add_offer(replace(OFFER, id="y1"))
        self.svc.tick()
        items = read_shared(self.path).items
        self.assertIn(("offer", "y1"), items)
        self.assertIn(("sent", "offer:a1b2c3d4:72h"), items)

    def test_mute_keeps_keys_off_the_file(self):
        self.make("primary", mute_notifications=True)
        self.clock.advance(timedelta(minutes=2))
        self.assertEqual(self.svc.tick(), [])
        self.assertTrue(self.store.is_sent("offer:a1b2c3d4:72h"))
        self.assertNotIn(("sent", "offer:a1b2c3d4:72h"), read_shared(self.path).items)
        self.assertEqual(self.notifier.sent, [])

    def test_gated_secondary_leaves_snoozes_alone(self):
        key = "credit:cr-1:24h"   # an item this machine doesn't know: a notifying machine would clear the snooze
        self.add_remote(self.due_snooze(key), heartbeats={"m2": ("primary", self.clock.now())})
        self.make("secondary")
        self.svc.tick()
        self.assertEqual(self.store.due_snoozes(self.clock.now()), [key])
        self.assertFalse(read_shared(self.path).items[("snooze", key)].deleted)

    def test_holding_primary_leaves_snoozes_alone(self):
        key = "credit:cr-1:24h"
        self.add_remote(self.due_snooze(key))
        self.make("primary")
        self.svc.tick()
        self.assertEqual(self.store.due_snoozes(self.clock.now()), [key])
        self.clock.advance(timedelta(minutes=2))
        self.svc.tick()   # the hold is over: the obsolete snooze is cleared, and the clear is shared
        self.assertEqual(self.store.due_snoozes(self.clock.now()), [])
        self.assertTrue(read_shared(self.path).items[("snooze", key)].deleted)


if __name__ == "__main__":
    unittest.main()
