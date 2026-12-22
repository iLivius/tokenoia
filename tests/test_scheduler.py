import unittest
from datetime import UTC, datetime, timedelta

from tokenoia.config import Config
from tokenoia.scheduler import Backoff, Cadence, cadence_for, cadence_notes, codex_is_active, manual_refresh_gap

T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)


class SchedulerTest(unittest.TestCase):
    def test_primary(self):
        self.assertEqual(cadence_for(Config(claude_helper_mode="long-lived")),
                         Cadence(timedelta(minutes=10), timedelta(seconds=60), timedelta(minutes=5),
                                 timedelta(minutes=30)))

    def test_clamp(self):
        self.assertEqual(cadence_for(Config(claude_interval_minutes=2, claude_helper_mode="long-lived")).claude,
                         timedelta(minutes=5))

    def test_huge_interval_is_capped_at_a_day(self):
        self.assertEqual(cadence_for(Config(claude_interval_minutes=10**12)).claude, timedelta(hours=24))

    def test_on_demand(self):
        self.assertEqual(cadence_for(Config(claude_helper_mode="on-demand")).claude, timedelta(minutes=15))
        self.assertEqual(cadence_for(Config(claude_helper_mode="on-demand", claude_interval_minutes=20)).claude,
                         timedelta(minutes=20))

    def test_secondary(self):
        for mode in ("long-lived", "on-demand"):
            self.assertEqual(cadence_for(Config(role="secondary", claude_helper_mode=mode)),
                             Cadence(timedelta(minutes=30), timedelta(minutes=5), timedelta(minutes=5),
                                     timedelta(minutes=30)))

    def test_notes_say_what_the_config_doesnt_get(self):
        self.assertEqual(cadence_notes(Config()), [])
        self.assertEqual(cadence_notes(Config(claude_interval_minutes=20, claude_helper_mode="on-demand")), [])
        self.assertEqual(cadence_notes(Config(claude_interval_minutes=2)),
                         ["[claude] interval_minutes = 2 is below the least, 5: Claude is read every 5 minutes"])
        self.assertEqual(cadence_notes(Config(claude_interval_minutes=10, claude_helper_mode="on-demand")),
                         ['[claude] interval_minutes = 10 is below the least for helper_mode = "on-demand", 15: '
                          "Claude is read every 15 minutes"])
        self.assertEqual(cadence_notes(Config(claude_interval_minutes=10**12)),
                         [f"[claude] interval_minutes = {10**12} is above the most, a day: Claude is read every "
                          "1440 minutes"])
        self.assertEqual(cadence_notes(Config(role="secondary", claude_interval_minutes=5)),
                         ["[claude] interval_minutes = 5 doesn't apply to a secondary machine: Claude is read every "
                          "30 minutes"])
        self.assertEqual(cadence_notes(Config(role="secondary")), [])   # the default isn't something asked for

    def test_manual_refresh_gap(self):
        self.assertEqual(manual_refresh_gap(Config(claude_helper_mode="long-lived")), timedelta(minutes=2))
        self.assertEqual(manual_refresh_gap(Config(claude_helper_mode="on-demand")), timedelta(minutes=15))

    def test_backoff(self):
        b = Backoff(timedelta(minutes=10))
        self.assertEqual([b.failure() for _ in range(4)], [timedelta(minutes=m) for m in (20, 40, 60, 60)])
        b.reset()
        self.assertEqual(b.failure(), timedelta(minutes=20))

    def test_backoff_seeded_after_restart(self):
        b = Backoff(timedelta(minutes=10), initial=timedelta(minutes=20))   # the delay of the last failure before the restart
        self.assertEqual([b.failure(), b.failure()], [timedelta(minutes=40), timedelta(minutes=60)])
        b.reset()
        self.assertEqual(b.failure(), timedelta(minutes=20))

    def test_codex_active(self):
        now = T0
        self.assertTrue(codex_is_active([(now - timedelta(minutes=11), 40.0), (now - timedelta(minutes=1), 41.0)], now))
        self.assertFalse(codex_is_active([(now - timedelta(minutes=20), 40.0), (now - timedelta(minutes=15), 41.0),
                                          (now - timedelta(minutes=1), 41.0)], now))

    def test_codex_active_edges(self):
        now = T0
        self.assertFalse(codex_is_active([], now))
        self.assertFalse(codex_is_active([(now, 40.0)], now))
        # The change happened exactly 10 minutes ago: still active. A second earlier: not.
        self.assertTrue(codex_is_active([(now - timedelta(minutes=15), 40.0), (now - timedelta(minutes=10), 41.0)], now))
        self.assertFalse(codex_is_active([(now - timedelta(minutes=15), 40.0), (now - timedelta(minutes=10, seconds=1), 41.0)], now))
        # The latest change counts, not an older one.
        self.assertFalse(codex_is_active([(now - timedelta(minutes=12), 40.0), (now - timedelta(minutes=11), 41.0),
                                          (now - timedelta(minutes=2), 41.0)], now))


if __name__ == "__main__":
    unittest.main()
