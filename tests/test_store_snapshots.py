import os
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tokenoia.model import (Credit, Health, HEALTH_OK, Provider, ProviderSnapshot, Window, WindowKind,
                            snapshot_from_dict, snapshot_to_dict)
from tokenoia.store import Store

T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)


def _snap(provider, taken_at, percent, health=HEALTH_OK):
    window = Window(f"{provider.value}:10080", WindowKind.WEEKLY, "Weekly", percent, taken_at + timedelta(days=3),
                    10080, True)
    return ProviderSnapshot(provider, taken_at, taken_at, "acct", "plus", (window,), None, None, {}, health,
                            "app-server")


S1 = _snap(Provider.CODEX, T0, 47.0)
S2 = _snap(Provider.CODEX, T0 + timedelta(minutes=1), 48.0)
S3 = _snap(Provider.CODEX, T0 + timedelta(minutes=2), 50.0)
BAD = replace(S3, taken_at=T0 + timedelta(minutes=3),
              health=Health(False, "unavailable", "Codex usage is unavailable (HTTP 503).", T0 + timedelta(hours=1),
                            T0 + timedelta(minutes=3)))


class SnapshotDictTest(unittest.TestCase):
    def test_every_field_round_trips(self):
        credit = Credit("c1", "Reset", None, T0, T0 + timedelta(days=5), "available", "rate_limit")
        full = ProviderSnapshot(
            Provider.CODEX, T0, T0 - timedelta(seconds=30), "acct", "pro",
            (Window("codex:300", WindowKind.FIVE_HOUR, "5h", 12.5, T0 + timedelta(hours=1), 300, True),
             Window("codex:x", WindowKind.OTHER, "Other", 0.0, None, None)),
            (credit,), 1, {"a": [1, {"b": None}]},
            Health(False, "unavailable", "msg", T0 + timedelta(hours=1), T0), "app-server")
        d = snapshot_to_dict(full)
        self.assertEqual(snapshot_from_dict(d), full)
        self.assertEqual(snapshot_from_dict(snapshot_to_dict(replace(full, credits=None))).credits, None)

    def test_without_account(self):
        d = snapshot_to_dict(S1, include_account=False)
        self.assertNotIn("account", d)
        self.assertIsNone(snapshot_from_dict(d).account)
        self.assertEqual(snapshot_from_dict(d), replace(S1, account=None))

    def test_unknown_keys_are_ignored(self):
        d = snapshot_to_dict(S1)
        d["future"] = 1
        d["windows"][0]["future"] = 2
        d["health"]["future"] = 3
        self.assertEqual(snapshot_from_dict(d), S1)

    def test_subsecond_times_are_truncated(self):
        s = replace(S1, taken_at=T0 + timedelta(microseconds=700000))
        self.assertEqual(snapshot_from_dict(snapshot_to_dict(s)).taken_at, T0)


class StoreSnapshotsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "t.db"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)

    def test_roundtrip(self):
        self.store.add_snapshot(S1)
        self.store.add_snapshot(BAD)
        self.assertEqual(self.store.latest_snapshot(Provider.CODEX), BAD)
        self.assertEqual(self.store.latest_snapshot(Provider.CODEX, healthy_only=True), S1)
        self.assertIsNone(self.store.latest_snapshot(Provider.CLAUDE))

    def test_same_taken_at_later_insert_wins(self):
        later = replace(S1, plan="pro")
        self.store.add_snapshot(S1)
        self.store.add_snapshot(later)
        self.assertEqual(self.store.latest_snapshot(Provider.CODEX), later)

    def test_history(self):
        for s in (S1, S2, S3, BAD):   # BAD adds no sample
            self.store.add_snapshot(s)
        self.assertEqual(self.store.history(Provider.CODEX, "codex:10080", T0 - timedelta(days=1)),
                         [(S1.taken_at, 47.0), (S2.taken_at, 48.0), (S3.taken_at, 50.0)])

    def test_history_since_is_inclusive_and_filters_provider_and_key(self):
        for s in (S1, S2, S3, _snap(Provider.CLAUDE, T0 + timedelta(minutes=1), 9.0)):
            self.store.add_snapshot(s)
        self.assertEqual(self.store.history(Provider.CODEX, "codex:10080", S2.taken_at),
                         [(S2.taken_at, 48.0), (S3.taken_at, 50.0)])
        self.assertEqual(self.store.history(Provider.CODEX, "codex:other", T0 - timedelta(days=1)), [])

    def test_latest_is_the_last_added(self):
        # After the clock went back, the newest read has the earlier time: it is still the latest.
        self.store.add_snapshot(S2)
        self.store.add_snapshot(S1)
        self.assertEqual(self.store.latest_snapshot(Provider.CODEX), S1)
        self.store.add_snapshot(BAD)
        self.assertEqual(self.store.latest_snapshot(Provider.CODEX, healthy_only=True), S1)

    def test_meta(self):
        self.assertIsNone(self.store.get_meta("last_read_started:claude"))
        self.store.set_meta("last_read_started:claude", "2026-11-28T10:00:00Z")
        self.store.set_meta("last_read_started:claude", "2026-11-28T10:10:00Z")
        self.assertEqual(self.store.get_meta("last_read_started:claude"), "2026-11-28T10:10:00Z")

    def test_prune(self):
        now = T0
        stamps = [now - timedelta(days=100)]
        stamps += [now - timedelta(days=10) + timedelta(minutes=10 * i) for i in range(12)]
        stamps += [now - timedelta(days=1) + timedelta(minutes=10 * i) for i in range(6)]
        for i, t in enumerate(stamps):
            self.store.add_snapshot(_snap(Provider.CODEX, t, float(i)))
        self.store.add_snapshot(_snap(Provider.CLAUDE, now - timedelta(days=100), 5.0))

        self.store.prune(now)

        kept = [now - timedelta(days=10) + timedelta(minutes=50), now - timedelta(days=10) + timedelta(minutes=110)]
        kept += [now - timedelta(days=1) + timedelta(minutes=10 * i) for i in range(6)]
        self.assertEqual([t for t, _ in self.store.history(Provider.CODEX, "codex:10080", now - timedelta(days=365))],
                         kept)
        with closing(self.store._db.execute("SELECT taken_at FROM snapshots WHERE provider = 'codex' ORDER BY taken_at")) as c:
            self.assertEqual([r[0] for r in c.fetchall()], [t.strftime("%Y-%m-%dT%H:%M:%SZ") for t in kept])
        claude = self.store.latest_snapshot(Provider.CLAUDE)
        self.assertEqual(claude.taken_at, now - timedelta(days=100))
        self.assertEqual(self.store.history(Provider.CLAUDE, "claude:10080", now - timedelta(days=365)), [])

    def test_prune_work_grows_with_the_hour_not_the_history(self):
        # Each old row is compared with the rows of its own hour only. Compared with every older row, as before, the
        # work grew with the square of the history: with three months of it, the prune held the write lock for
        # seconds, and a command that ran meanwhile failed with "database is locked".
        def steps(days):
            store = Store(Path(self._tmp.name) / f"steps-{days}.db")
            start = T0 - timedelta(days=days + 7)
            for i in range(days * 24 * 4):   # one read every 15 minutes
                store.add_snapshot(_snap(Provider.CODEX, start + timedelta(minutes=15 * i), float(i % 100)))
            count = [0]

            def tick():
                count[0] += 1
                return 0
            store._db.set_progress_handler(tick, 100)
            store.prune(T0)
            store._db.set_progress_handler(None, 0)
            store.close()
            return count[0]
        small, large = steps(4), steps(16)
        self.assertLess(large, 6 * small, (small, large))   # four times the history: about four times the work

    def test_prune_keeps_latest_snapshot_of_each_provider_per_hour_bucket(self):
        # Two snapshots in one old hour: the later one stays, and a newer-than-7-days one is untouched.
        old = T0 - timedelta(days=20)
        for s in (_snap(Provider.CODEX, old, 1.0), _snap(Provider.CODEX, old + timedelta(minutes=5), 2.0),
                  _snap(Provider.CLAUDE, old + timedelta(minutes=5), 3.0)):
            self.store.add_snapshot(s)
        self.store.add_snapshot(_snap(Provider.CODEX, T0 - timedelta(days=2), 4.0))
        self.store.prune(T0)
        self.assertEqual([p for _, p in self.store.history(Provider.CODEX, "codex:10080", T0 - timedelta(days=30))],
                         [2.0, 4.0])
        self.assertEqual(self.store.latest_snapshot(Provider.CLAUDE).windows[0].used_percent, 3.0)


class StoreFolderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_new_state_folder_is_private(self):
        folder = self.tmp / "state" / "tokenoia"
        Store(folder / "tokenoia.db").close()
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)

    def umask(self, mask):
        old = os.umask(mask)
        self.addCleanup(os.umask, old)

    def test_the_files_are_private(self):
        # Only the owner may read them, whatever the umask and the folder: they hold the usage history and offers.
        self.umask(0o022)
        db = self.tmp / "tokenoia.db"
        store = Store(db)
        self.addCleanup(store.close)
        store.add_snapshot(S1)   # the -wal and -shm files exist while a connection is open
        for path in (db, Path(f"{db}-wal"), Path(f"{db}-shm")):
            with self.subTest(path=path.name):
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_an_earlier_install_s_files_are_made_private(self):
        self.umask(0o022)
        db = self.tmp / "tokenoia.db"
        Store(db).close()
        db.chmod(0o644)
        Store(db).close()
        self.assertEqual(db.stat().st_mode & 0o777, 0o600)

    def test_existing_folder_keeps_its_mode(self):
        folder = self.tmp / "tokenoia"
        folder.mkdir()
        folder.chmod(0o755)
        Store(folder / "tokenoia.db").close()
        self.assertEqual(folder.stat().st_mode & 0o777, 0o755)


if __name__ == "__main__":
    unittest.main()
