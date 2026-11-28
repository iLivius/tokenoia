import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tokenoia.model import Offer, Provider
from tokenoia.store import MIGRATIONS, Store

T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
EXP = datetime(2026, 12, 10, 22, 0, tzinfo=UTC)
OFFER = Offer("a1b2c3d4", Provider.CLAUDE, "Free full reset", EXP, "https://clau.de/reset", False, T0, "m1")


class StoreOffersTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "t.db"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)

    def test_roundtrip(self):
        self.store.add_offer(OFFER)
        self.assertEqual(self.store.list_offers(), [OFFER])

    def test_used_hidden_by_default(self):
        self.store.add_offer(OFFER)
        self.assertTrue(self.store.mark_offer_used("a1b2c3d4", T0, "m1"))
        self.assertEqual(self.store.list_offers(), [])
        self.assertTrue(self.store.list_offers(include_used=True)[0].used)

    def test_remove_is_tombstone(self):
        self.store.add_offer(OFFER)
        self.assertTrue(self.store.remove_offer("a1b2c3d4", T0, "m1"))
        self.assertEqual(self.store.list_offers(include_used=True), [])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT deleted FROM offers").fetchone()[0], 1)

    def test_unknown_id(self):
        self.assertFalse(self.store.mark_offer_used("deadbeef", T0, "m1"))
        self.assertFalse(self.store.remove_offer("deadbeef", T0, "m1"))

    def test_get_offer(self):
        self.store.add_offer(OFFER)
        self.assertEqual(self.store.get_offer("a1b2c3d4"), OFFER)
        self.assertIsNone(self.store.get_offer("deadbeef"))
        self.store.remove_offer("a1b2c3d4", T0, "m1")
        self.assertIsNone(self.store.get_offer("a1b2c3d4"))

    def test_changes_stamp_time_and_machine(self):
        # The shared folder merges offers by updated_at and machine_id, so every change records both.
        t1, t2 = T0 + timedelta(hours=1), T0 + timedelta(hours=2)
        self.store.add_offer(OFFER)
        self.store.mark_offer_used("a1b2c3d4", t1, "m2")
        self.assertEqual(self.store.get_offer("a1b2c3d4"), replace(OFFER, used=True, updated_at=t1, machine_id="m2"))
        self.store.remove_offer("a1b2c3d4", t2, "m3")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT deleted, updated_at, machine_id FROM offers").fetchone(),
                             (1, "2026-11-28T12:00:00Z", "m3"))
        # A removed offer stays removed: neither call finds it again.
        self.assertFalse(self.store.mark_offer_used("a1b2c3d4", t2, "m1"))
        self.assertFalse(self.store.remove_offer("a1b2c3d4", t2, "m1"))

    def test_sorted_by_expiry(self):
        offers = [replace(OFFER, id=i, expires_at=EXP + timedelta(days=d)) for i, d in (("x", 2), ("y", -1), ("z", 1))]
        for o in offers:
            self.store.add_offer(o)
        self.assertEqual([o.id for o in self.store.list_offers()], ["y", "z", "x"])

    def test_new_database(self):
        path = self.dir / "new" / "state" / "t.db"
        Store(path).close()
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone(), ("wal",))
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (len(MIGRATIONS),))

    def test_concurrent_writers_do_not_lock(self):   # Review Focus 3
        errors, start = [], threading.Barrier(2)

        def writer(prefix):
            try:
                start.wait(timeout=10)
                with closing(Store(self.path)) as store:
                    for i in range(50):
                        store.add_offer(replace(OFFER, id=f"{prefix}{i:02d}"))
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=writer, args=(prefix,)) for prefix in ("a", "b")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(self.store.list_offers()), 100)

    def test_first_open_waits_for_another_migration(self):
        # The CLI and the service can open a new database at the same moment. Here the other one holds the write
        # lock and migrates while this Store waits for it; the Store must then find the work done, not redo it.
        path, errors = self.dir / "fresh.db", []

        def open_store():
            try:
                Store(path).close()
            except Exception as e:
                errors.append(e)

        with closing(sqlite3.connect(path, autocommit=True)) as other:
            other.execute("PRAGMA journal_mode = WAL")
            other.execute("BEGIN IMMEDIATE")
            thread = threading.Thread(target=open_store)
            thread.start()
            time.sleep(0.2)   # the Store reads user_version 0, then waits for the write lock
            for version, script in enumerate(MIGRATIONS, 1):
                other.executescript(script)
                other.execute(f"PRAGMA user_version = {version}")
            other.execute("COMMIT")
            thread.join()
        self.assertEqual(errors, [])
