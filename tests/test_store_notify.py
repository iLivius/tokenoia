import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tokenoia.model import Credit
from tokenoia.reminders import due_reminders
from tokenoia.store import Store

T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)

c1, c2, c3 = (Credit(i, None, None, T0, exp, "available", "codexRateLimits")
              for i, exp in (("c1", T0 + timedelta(days=3)), ("c2", T0 + timedelta(days=5)), ("c3", None)))


class StoreNotifyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "t.db"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)

    def test_sync_credits_new_and_gone(self):
        self.assertEqual(self.store.sync_credits([c1, c2], T0), ([c1, c2], []))
        self.assertEqual(self.store.sync_credits([c1, c3], T0), ([c3], [replace(c2, status="gone")]))
        self.assertEqual([c.id for c in self.store.list_credits()], ["c1", "c3"])   # c3 has expires_at=None, last
        self.assertEqual(self.store.credits_count(), 3)

    def test_sync_none_changes_nothing(self):
        self.store.sync_credits([c1], T0)
        self.assertEqual(self.store.sync_credits(None, T0), ([], []))
        self.assertEqual(self.store.list_credits(), [c1])

    def test_gone_credit_gets_no_reminder(self):
        self.store.sync_credits([c1], T0)
        self.store.sync_credits([], T0 + timedelta(minutes=30))
        self.assertEqual(self.store.list_credits(), [])
        self.assertEqual([c.status for c in self.store.list_credits(None)], ["gone"])
        self.assertEqual(due_reminders(self.store.list_credits(None), [], c1.expires_at - timedelta(minutes=30),
                                       lambda k: False), [])

    def test_capped_list_marks_nothing_gone(self):
        self.store.sync_credits([c1, c2], T0)
        self.assertEqual(self.store.sync_credits([c1], T0, complete=False), ([], []))
        self.assertEqual(self.store.list_credits(), [c1, c2])

    def test_notify_log_and_snooze(self):
        with closing(sqlite3.connect(self.path)) as db:
            self.store.record_sent(["k1", "k2"], T0)
            self.store.record_sent(["k3"], T0, shared=False)
            self.assertEqual([self.store.is_sent(k) for k in ("k1", "k3", "k4")], [True, True, False])
            self.assertEqual(db.execute("SELECT shared FROM notify_log WHERE key = 'k3'").fetchone(), (0,))
            self.store.snooze("k1", T0 + timedelta(hours=1))
            self.assertEqual(self.store.due_snoozes(T0 + timedelta(minutes=59)), [])
            self.assertEqual(self.store.due_snoozes(T0 + timedelta(minutes=61)), ["k1"])
            self.store.clear_snooze("k1", T0 + timedelta(minutes=61))
            self.assertEqual(self.store.due_snoozes(T0 + timedelta(hours=2)), [])
            # a tombstone, not a deleted row
            self.assertEqual(db.execute("SELECT deleted FROM snoozes WHERE key = 'k1'").fetchone(), (1,))
            self.store.snooze("k1", T0 + timedelta(hours=3))
            self.assertEqual(self.store.due_snoozes(T0 + timedelta(hours=3, minutes=1)), ["k1"])

    def test_gone_credit_reported_once(self):
        self.store.sync_credits([c1], T0)
        self.assertEqual(self.store.sync_credits([], T0), ([], [replace(c1, status="gone")]))
        self.assertEqual(self.store.sync_credits([], T0), ([], []))

    def test_credit_in_another_status_is_updated_but_never_gone(self):
        # A server status such as redeeming is neither available nor spent.
        redeeming = replace(c1, status="redeeming")
        self.store.sync_credits([c1], T0)
        self.assertEqual(self.store.sync_credits([redeeming], T0), ([], []))
        self.assertEqual(self.store.list_credits(), [])
        self.assertEqual(self.store.sync_credits([], T0), ([], []))
        self.assertEqual(self.store.list_credits(None), [redeeming])

    def test_reappearing_credit_takes_the_listed_fields(self):
        back = replace(c1, title="Referral reset")
        self.store.sync_credits([c1], T0)
        self.store.sync_credits([], T0)
        self.assertEqual(self.store.sync_credits([back], T0), ([], []))   # stored before, so not new
        self.assertEqual(self.store.list_credits(), [back])

    def test_sync_stamps_last_seen(self):
        # last_seen_at is the last sync whose list held the credit: c2 drops out of the second one.
        self.store.sync_credits([c1, c2], T0)
        self.store.sync_credits([c1], T0 + timedelta(minutes=30))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT id, last_seen_at FROM credits ORDER BY id").fetchall(),
                             [("c1", "2026-11-28T10:30:00Z"), ("c2", "2026-11-28T10:00:00Z")])

    def test_record_sent_again_keeps_the_first_record(self):
        # Each reminder records the keys of the larger offsets too, which were recorded when they went out.
        self.store.record_sent(["offer:a1b2c3d4:72h"], T0)
        self.store.record_sent(["offer:a1b2c3d4:24h", "offer:a1b2c3d4:72h"], T0 + timedelta(days=2), shared=False)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT key, at, shared FROM notify_log ORDER BY key").fetchall(),
                             [("offer:a1b2c3d4:24h", "2026-11-30T10:00:00Z", 0),
                              ("offer:a1b2c3d4:72h", "2026-11-28T10:00:00Z", 1)])

    def test_clear_snooze_leaves_dated_tombstone(self):
        # The shared folder dates a tombstone by the clear, and a live snooze by its until.
        row = "SELECT until, updated_at, deleted FROM snoozes WHERE key = 'k1'"
        self.store.snooze("k1", T0 + timedelta(hours=1))
        self.store.clear_snooze("k1", T0 + timedelta(minutes=61))
        self.store.clear_snooze("k1", T0 + timedelta(hours=2))   # already cleared: changes nothing
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute(row).fetchone(), ("2026-11-28T11:00:00Z", "2026-11-28T11:01:00Z", 1))
            self.store.snooze("k1", T0 + timedelta(hours=3))
            self.assertEqual(db.execute(row).fetchone(), ("2026-11-28T13:00:00Z", None, 0))

    def test_concurrent_syncs_do_not_lock(self):   # Review Focus 3: sync_credits reads, then writes
        errors, start = [], threading.Barrier(2)

        def syncer(credit):
            try:
                start.wait(timeout=10)
                with closing(Store(self.path)) as store:
                    for _ in range(50):
                        store.sync_credits([credit], T0)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=syncer, args=(c,)) for c in (c1, c2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(self.store.credits_count(), 2)
