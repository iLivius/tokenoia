import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

import tokenoia
from tokenoia.model import Offer, Provider
from tokenoia.store import MIGRATIONS, Store

T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
EXP = datetime(2026, 12, 10, 22, 0, tzinfo=UTC)
OFFER = Offer("a1b2c3d4", Provider.CLAUDE, "Free full reset", EXP, "https://clau.de/reset", False, T0, "m1")

# A writer process for test_concurrent_first_open_does_not_lock. It prints "ready" once imported and waits for its
# stdin to close, so two of them open the store at the same moment. Then it adds 50 offers whose ids start with
# argv[2] to the store at argv[1].
WRITER = """
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from tokenoia.model import Offer, Provider
from tokenoia.store import Store

path, prefix, t0 = Path(sys.argv[1]), sys.argv[2], datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
print("ready", flush=True)
sys.stdin.read()
with closing(Store(path)) as store:
    for i in range(50):
        store.add_offer(Offer(f"{prefix}{i:02d}", Provider.CLAUDE, "Free full reset", t0, None, False, t0, "m1"))
"""


def open_store_in_thread(path):
    """Open and close a Store on path in a new thread. Return the thread and the list that gets its error."""
    errors = []

    def open_store():
        try:
            Store(path).close()
        except Exception as e:
            errors.append(e)

    thread = threading.Thread(target=open_store)
    thread.start()
    return thread, errors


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

    def test_refuses_database_without_wal(self):
        # Without WAL, a reader and a writer block each other, so a Store does not run on such a database. ":memory:"
        # names no file: none is made in the current folder.
        cwd = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(cwd)
        with self.assertRaises(sqlite3.OperationalError):
            Store(Path(":memory:"))   # an in-memory database can't use WAL
        self.assertEqual(list(cwd.iterdir()), [])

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

    def test_concurrent_first_open_does_not_lock(self):   # Review Focus 3, on a database that doesn't exist yet
        # Two processes, like the CLI and the service, create the database, switch it to WAL and migrate it at the
        # same moment, then each adds 50 offers.
        path = self.dir / "new" / "t.db"
        env = {**os.environ, "PYTHONPATH": str(Path(tokenoia.__file__).resolve().parents[1])}

        def writer(prefix):
            return subprocess.Popen([sys.executable, "-c", WRITER, str(path), prefix], env=env, text=True,
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        with writer("a") as a, writer("b") as b:
            for w in (a, b):
                if w.stdout.readline() != "ready\n":
                    self.fail(w.stderr.read())
            for w in (a, b):
                w.stdin.close()   # go
            for w in (a, b):
                self.assertEqual(w.wait(timeout=60), 0, w.stderr.read())
        with closing(Store(path)) as store:
            self.assertEqual(len(store.list_offers()), 100)

    def test_first_open_waits_for_another_wal_switch(self):
        # When the CLI and the service open a new database at the same moment, each first switches it to WAL. The
        # switch needs the write lock, and SQLite fails it at once, busy timeout or not, while another connection
        # holds that lock on the file still in rollback-journal mode, as the other process does during its own
        # switch. The Store must wait instead.
        self._open_while_another_migrates(other_uses_wal=False)

    def test_first_open_waits_for_another_migration(self):
        # The next step of the same race: the other process has switched the new database to WAL and migrates it.
        # The Store reads user_version 0 and waits for the write lock; reading it again under the lock must show it
        # the work done.
        self._open_while_another_migrates(other_uses_wal=True)

    def test_first_open_gives_up_after_the_busy_timeout(self):
        # The switch to WAL is retried only for as long as the busy timeout would wait, then fails as a timeout does.
        path = self.dir / "fresh.db"
        with (closing(sqlite3.connect(path, autocommit=True)) as other,
              mock.patch("tokenoia.store._BUSY_TIMEOUT_MS", 100)):
            other.execute("BEGIN IMMEDIATE")   # holds the write lock throughout
            thread, errors = open_store_in_thread(path)
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive(), "the Store kept retrying")
        self.assertEqual([e.sqlite_errorcode & 0xFF for e in errors], [sqlite3.SQLITE_BUSY])

    def _open_while_another_migrates(self, other_uses_wal):
        # Another connection holds the write lock on a new file and migrates it while a Store opens the file. The
        # Store must wait for it, then find the work done rather than redo it.
        path = self.dir / "fresh.db"
        with closing(sqlite3.connect(path, autocommit=True)) as other:
            if other_uses_wal:
                other.execute("PRAGMA journal_mode = WAL")
            other.execute("BEGIN IMMEDIATE")
            thread, errors = open_store_in_thread(path)
            time.sleep(0.2)   # the Store gets as far as the write lock, and waits for it
            for version, script in enumerate(MIGRATIONS, 1):
                other.executescript(script)
                other.execute(f"PRAGMA user_version = {version}")
            other.execute("COMMIT")
            thread.join()
        self.assertEqual(errors, [])
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone(), ("wal",))
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (len(MIGRATIONS),))
