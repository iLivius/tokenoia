import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from tokenoia.model import (HEALTH_OK, Credit, Event, Health, Provider, ProviderSnapshot, Window, WindowKind,
                            snapshot_to_dict)
from tokenoia.notification import Urgency
from tokenoia.sentinel import Sentinel, cycle, event_notification
from tokenoia.store import MIGRATIONS, Store
from tokenoia.timeutil import to_iso

CODEX, CLAUDE = Provider.CODEX, Provider.CLAUDE
FIVE_HOUR, WEEKLY, MODEL_WEEKLY = WindowKind.FIVE_HOUR, WindowKind.WEEKLY, WindowKind.MODEL_WEEKLY
T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
R = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)   # when the weekly windows reset
H5 = T0 + timedelta(hours=3)                    # when the 5-hour windows reset
WEEK = timedelta(days=7)
BERLIN = ZoneInfo("Europe/Berlin")
LABELS = {FIVE_HOUR: "5-hour", WEEKLY: "Weekly", MODEL_WEEKLY: "Weekly · Fable"}
# Task 3's credit, and one that expires later.
CR1 = Credit("cr-1", "Referral reset", None, datetime(2026, 11, 10, 22, 0, tzinfo=UTC),
             datetime(2026, 12, 2, 20, 30, 53, tzinfo=UTC), "available", "codexRateLimits")
CR2 = Credit("cr-2", None, None, T0, datetime(2026, 12, 20, 9, 0, tzinfo=UTC), "available", "codexRateLimits")


def snap(provider, windows, at, account="a", plan="plus", credits_available=None):
    """A healthy read taken at `at`, with data as of then. Each window is given as (key, kind, used, resets_at)."""
    return ProviderSnapshot(provider, at, at, account, plan,
                            tuple(Window(key, kind, LABELS[kind], used, resets_at, None)
                                  for key, kind, used, resets_at in windows),
                            None, credits_available, {}, HEALTH_OK, "app-server")


def bad(code, at, since=None):
    """An unhealthy Codex read, as the Service stores it."""
    return ProviderSnapshot(CODEX, at, None, None, None, (), None, None, {},
                            Health(False, code, "Codex usage is unavailable (HTTP 503).", since=since or at), "none")


def ok(at):
    return snap(CODEX, [], at)


def after(minutes):
    return T0 + timedelta(minutes=minutes)


def weekly(used, at, resets_at=R, **kwargs):
    """A Codex read holding only the weekly window."""
    return snap(CODEX, [("codex:10080", WEEKLY, used, resets_at)], at, **kwargs)


def five(used, at, resets_at=H5):
    """A Codex read holding only the 5-hour window."""
    return snap(CODEX, [("codex:300", FIVE_HOUR, used, resets_at)], at)


def both(five_used, weekly_used, at, **kwargs):
    """A Codex read holding the 5-hour and the weekly window."""
    return snap(CODEX, [("codex:300", FIVE_HOUR, five_used, H5), ("codex:10080", WEEKLY, weekly_used, R)], at,
                **kwargs)


class SentinelTest(unittest.TestCase):
    def setUp(self):
        self.s = Sentinel()

    def walk(self, *readings):
        """Observe each reading after the one before it, as Task 17 does, and return each step's events.

        Each step passes the latest healthy reading so far as prev_ok.
        """
        steps, prev_ok = [], None
        for prev, cur in zip(readings, readings[1:]):
            if prev.health.ok:
                prev_ok = prev
            steps.append(self.s.observe(prev, cur, prev_ok=prev_ok))
        return steps

    def test_thresholds_once_per_cycle(self):
        steps = self.walk(weekly(70, T0), weekly(81, after(10)), weekly(83, after(20)), weekly(96, after(30)),
                          weekly(85, R + timedelta(minutes=5), R + WEEK))
        self.assertEqual([sorted((e.kind, e.key, e.notify) for e in step) for step in steps], [
            [("threshold", "threshold:codex:codex:10080:2026-12-03T12:00:00Z:80", True)],
            [],
            [("threshold", "threshold:codex:codex:10080:2026-12-03T12:00:00Z:95", True)],
            [("scheduled-reset", "scheduled-reset:codex:codex:10080:2026-12-03T12:00:00Z", True),
             ("threshold", "threshold:codex:codex:10080:2026-12-10T12:00:00Z:80", True)]])

    def test_jump_notifies_highest_only(self):
        a = snap(CODEX, [("codex:10080", WEEKLY, 70, R)], T0)
        b = snap(CODEX, [("codex:10080", WEEKLY, 96, R)], T0 + timedelta(minutes=10))
        events = self.s.observe(a, b, prev_ok=a)
        self.assertEqual(sorted((e.key, e.notify) for e in events),
                         [("threshold:codex:codex:10080:2026-12-03T12:00:00Z:80", False),
                          ("threshold:codex:codex:10080:2026-12-03T12:00:00Z:95", True)])
        self.assertEqual([event_notification(e, BERLIN).title for e in events if e.notify],
                         ["Codex weekly limit at 96 %"])

    def test_limit_reached_once(self):
        steps = self.walk(weekly(96, T0), weekly(100, after(10)), weekly(104, after(20)))
        self.assertEqual([[(e.kind, e.key, e.notify) for e in step] for step in steps],
                         [[("limit-reached", "limit-reached:codex:codex:10080:2026-12-03T12:00:00Z", True)], []])
        first = Sentinel().observe(None, weekly(101, T0))   # no stored reading at all
        self.assertEqual(sorted((e.kind, e.key, e.notify) for e in first), [
            ("limit-reached", "limit-reached:codex:codex:10080:2026-12-03T12:00:00Z", True),
            ("threshold", "threshold:codex:codex:10080:2026-12-03T12:00:00Z:80", False),
            ("threshold", "threshold:codex:codex:10080:2026-12-03T12:00:00Z:95", False)])

    def test_resets_at_jitter_keeps_cycle(self):
        a = snap(CODEX, [("codex:10080", WEEKLY, 85, R + timedelta(seconds=59))], T0)
        b = snap(CODEX, [("codex:10080", WEEKLY, 86, R + timedelta(minutes=1))], T0 + timedelta(minutes=10))
        self.assertEqual(self.s.observe(a, b, prev_ok=a), [])
        self.assertEqual(cycle(b.windows[0]), "2026-12-03T12:00:00Z")

    def test_cycle_rounds_to_the_nearest_hour(self):
        def window(resets_at):
            return Window("codex:10080", WEEKLY, "Weekly", 0, resets_at, None)

        self.assertEqual([cycle(window(r)) for r in (R - timedelta(minutes=30), R + timedelta(minutes=29, seconds=59),
                                                     R + timedelta(minutes=30), None)],
                         ["2026-12-03T12:00:00Z", "2026-12-03T12:00:00Z", "2026-12-03T13:00:00Z", "none"])

    def test_scheduled_weekly_reset_notifies(self):
        prev = snap(CODEX, [("codex:10080", WEEKLY, 90, R)], R - timedelta(hours=1))
        cur = snap(CODEX, [("codex:10080", WEEKLY, 0, R + WEEK)], R + timedelta(minutes=5))
        [e] = self.s.observe(prev, cur, prev_ok=prev)
        self.assertEqual((e.kind, e.key, e.notify),
                         ("scheduled-reset", "scheduled-reset:codex:codex:10080:2026-12-03T12:00:00Z", True))
        self.assertEqual(e.detail["reset_at"], "2026-12-03T12:00:00Z")   # when it reset, not when it was read

    def test_two_weekly_resets_both_notify(self):
        steps = self.walk(weekly(90, R - timedelta(hours=1)), weekly(0, R + timedelta(minutes=5), R + WEEK),
                          weekly(90, R + WEEK - timedelta(hours=1), R + WEEK),
                          weekly(0, R + WEEK + timedelta(minutes=5), R + 2 * WEEK))
        self.assertEqual([(e.key, e.notify) for step in steps for e in step if e.kind == "scheduled-reset"],
                         [("scheduled-reset:codex:codex:10080:2026-12-03T12:00:00Z", True),
                          ("scheduled-reset:codex:codex:10080:2026-12-10T12:00:00Z", True)])

    def test_limit_is_back(self):
        back = T0 + timedelta(hours=3, minutes=5)
        [[e]] = self.walk(five(100, T0), five(0, back))
        n = event_notification(e, BERLIN)
        self.assertEqual((e.kind, e.notify, n.title, n.body),
                         ("scheduled-reset", True, "Codex 5-hour limit is back", "You're at 0 % again."))
        [[e]] = self.walk(five(60, T0), five(0, back))
        self.assertEqual((e.kind, e.notify, event_notification(e)), ("scheduled-reset", False, None))
        # Codex's rate_limit_reached_type is one flag for the whole bucket, so it can't say which window is full: only
        # a window at 100 % reached its limit.
        [[e]] = self.walk(replace(five(60, T0), extra={"rate_limit_reached_type": "rate_limit"}), five(0, back))
        self.assertEqual((e.kind, e.notify, event_notification(e)), ("scheduled-reset", False, None))

    def test_five_hour_reset_beside_a_full_weekly_is_not_back(self):
        # The weekly window is full and the flag is set: the 5-hour reset is no "limit is back", since the weekly
        # limit still blocks.
        flagged = {"rate_limit_reached_type": "rate_limit"}
        steps = self.walk(replace(both(40, 100, T0), extra=flagged),
                          replace(both(0, 100, T0 + timedelta(hours=3, minutes=5)), extra=flagged))
        self.assertEqual([[(e.kind, e.window_key, e.notify) for e in step] for step in steps],
                         [[("scheduled-reset", "codex:300", False)]])
        self.assertIsNone(event_notification(steps[0][0]))

    def test_early_reset_confirmed(self):
        a = snap(CODEX, [("codex:10080", WEEKLY, 68, R)], T0)
        b = snap(CODEX, [("codex:10080", WEEKLY, 0, R)], T0 + timedelta(minutes=10))
        c = snap(CODEX, [("codex:10080", WEEKLY, 1, R)], T0 + timedelta(minutes=20))
        self.assertEqual(self.s.observe(a, b, prev_ok=a), [])
        [e] = self.s.observe(b, c, prev_ok=b)
        self.assertEqual((e.kind, e.key, e.detail["classification"]),
                         ("early-reset", "early-reset:codex:codex:10080:2026-12-03T12:00:00Z", "global"))
        n = event_notification(e, BERLIN)
        self.assertEqual((n.title, n.body), ("Codex weekly limit was reset early",
                                             "Usage went from 68 % to 1 % (no credit was used, so this looks like a "
                                             "reset by Codex)."))

    def test_two_machines_agree_on_the_key(self):
        # Two machines read the same early reset minutes apart. Its key is the reset that was due, which both read from
        # the server, not either one's read time: the secondary taking over finds the primary's sent key and stays
        # quiet.
        keys = []
        for offset in (timedelta(0), timedelta(minutes=3)):
            s = Sentinel()
            a = snap(CODEX, [("codex:10080", WEEKLY, 68, R)], T0 + offset)
            b = snap(CODEX, [("codex:10080", WEEKLY, 0, R + WEEK)], T0 + offset + timedelta(minutes=10))
            c = snap(CODEX, [("codex:10080", WEEKLY, 1, R + WEEK)], T0 + offset + timedelta(minutes=20))
            s.observe(a, b, prev_ok=a)
            keys += [e.key for e in s.observe(b, c, prev_ok=b)]
        self.assertEqual(keys, ["early-reset:codex:codex:10080:2026-12-03T12:00:00Z"] * 2)

    def test_confirmation_waits_60_s(self):
        steps = self.walk(weekly(68, T0), weekly(0, after(10)), weekly(0, T0 + timedelta(minutes=10, seconds=59)),
                          weekly(0, after(11)))
        self.assertEqual([[e.key for e in step] for step in steps],
                         [[], [], ["early-reset:codex:codex:10080:2026-12-03T12:00:00Z"]])

    def test_confirmation_needs_fresh_data(self):
        # A read whose data is older than the drop's shows the old values: it is skipped, not a rebound, and a later
        # fresh read confirms the early reset.
        stale = replace(weekly(68, after(20)), data_as_of=T0)
        steps = self.walk(weekly(68, T0), weekly(0, after(10)), stale, weekly(0, after(30)))
        self.assertEqual([[(e.kind, e.key) for e in step] for step in steps],
                         [[], [], [("early-reset", "early-reset:codex:codex:10080:2026-12-03T12:00:00Z")]])
        self.assertEqual(steps[2][0].detail["windows"],
                         [{"key": "codex:10080", "label": "Weekly", "from": 68, "to": 0}])
        # Undated data is skipped too, even when it shows the dropped values, and so is data as old as the drop's: the
        # same server data again. The candidate stays pending until the fresh read.
        for data_as_of, expected in ((None, [[], [], ["early-reset"]]), (after(10), [[], [], ["early-reset"]])):
            with self.subTest(data_as_of=data_as_of):
                self.s = Sentinel()
                steps = self.walk(weekly(68, T0), weekly(0, after(10)),
                                  replace(weekly(0, after(20)), data_as_of=data_as_of), weekly(0, after(30)))
                self.assertEqual([[e.kind for e in step] for step in steps], expected)

    def test_rebound_is_glitch(self):
        steps = self.walk(weekly(68, T0), weekly(0, after(10)), weekly(66, after(20)))
        events = [e for step in steps for e in step]
        self.assertEqual([(e.kind, e.key, e.notify) for e in events],
                         [("early-reset-glitch", "early-reset-glitch:codex:2026-11-28T10:10:00Z", False)])
        self.assertIsNone(event_notification(events[0]))
        # A dropped window that goes missing is a rebound too, even before 60 s are up.
        self.s = Sentinel()
        steps = self.walk(weekly(68, T0), weekly(0, after(10)), ok(T0 + timedelta(minutes=10, seconds=30)))
        self.assertEqual([[e.kind for e in step] for step in steps], [[], ["early-reset-glitch"]])
        # A rebound takes more than half the drop above the dropped value, and more than 2 points: 68 → 0 allows 34,
        # and 3 → 1, whose half is 1, allows 2.
        for before, dropped, back, kind in ((68, 0, 34, "early-reset"), (68, 0, 34.5, "early-reset-glitch"),
                                            (3, 1, 3, "early-reset"), (3, 1, 3.5, "early-reset-glitch")):
            with self.subTest(before=before, dropped=dropped, back=back):
                self.s = Sentinel()
                steps = self.walk(weekly(before, T0), weekly(dropped, after(10)), weekly(back, after(20)))
                self.assertEqual([[e.kind for e in step] for step in steps], [[], [kind]])

    def test_usage_after_a_reset_still_confirms(self):
        # Work goes on during the wait: a Claude session back at 4 % ten minutes after falling from 90 % to 0 % is no
        # rebound.
        def session(used, at):
            return snap(CLAUDE, [("session", FIVE_HOUR, used, H5)], at, plan="max")

        steps = self.walk(session(90, T0), session(0, after(10)), session(4, after(20)))
        self.assertEqual(steps[0], [])
        [e] = steps[1]
        n = event_notification(e, BERLIN)
        self.assertEqual((e.kind, n.title, n.body), ("early-reset", "Claude 5-hour limit was reset early",
                                                     "Usage went from 90 % to 4 % (a partial reset)."))

    def test_drop_sizes(self):
        # A drop of 10 points or more starts a candidate; so does one to 1 % or less, from at least 3 % for Codex
        # and 2 % for Claude.
        def claude(used, at):
            return snap(CLAUDE, [("weekly_all", WEEKLY, used, R)], at, plan="max")

        for read, before, dropped, kinds in ((weekly, 47, 37, ["early-reset"]), (weekly, 47, 38, []),
                                             (weekly, 3, 1, ["early-reset"]), (weekly, 2, 0, []),
                                             (claude, 2, 0, ["early-reset"])):
            with self.subTest(read=read.__name__, before=before, dropped=dropped):
                self.s = Sentinel()
                steps = self.walk(read(before, T0), read(dropped, after(10)), read(dropped, after(20)))
                self.assertEqual([[e.kind for e in step] for step in steps], [[], kinds])

    def test_redeemed(self):
        steps = self.walk(both(70, 47, T0, credits_available=2), both(0, 0, after(10), credits_available=1),
                          both(0, 0, after(20), credits_available=1))
        self.assertEqual(steps[0], [])
        [e] = steps[1]
        self.assertEqual((e.kind, e.window_key, e.detail), ("early-reset", "codex:10080", {
            "classification": "redeemed", "label": "Weekly",
            "windows": [{"key": "codex:300", "label": "5-hour", "from": 70, "to": 0},
                        {"key": "codex:10080", "label": "Weekly", "from": 47, "to": 0}]}))
        self.assertEqual(event_notification(e, BERLIN).body, "Usage went from 47 % to 0 % (a reset credit was used).")

    def test_full_reset_is_global(self):
        steps = self.walk(both(70, 47, T0, credits_available=2), both(0, 0, after(10), credits_available=2),
                          both(0, 0, after(20), credits_available=2))
        [e] = steps[1]
        self.assertEqual((steps[0], e.kind, e.detail["classification"]), ([], "early-reset", "global"))
        self.assertEqual(event_notification(e, BERLIN).body,
                         "Usage went from 47 % to 0 % (no credit was used, so this looks like a reset by Codex).")
        steps = self.walk(*(snap(CLAUDE, [("session", FIVE_HOUR, session, H5), ("weekly_all", WEEKLY, week, R)],
                                 after(minutes), plan="max")
                            for session, week, minutes in ((70, 47, 0), (0, 0, 10), (0, 0, 20))))
        [e] = steps[1]
        n = event_notification(e, BERLIN)
        self.assertEqual((steps[0], e.detail["classification"], n.title, n.body),
                         ([], "global", "Claude weekly limit was reset early",
                          "Usage went from 47 % to 0 % (this looks like a reset by Claude, or a free reset you "
                          "redeemed)."))

    def test_pro_single_weekly_is_global(self):
        steps = self.walk(weekly(60, T0, plan="pro"), weekly(0, after(10), plan="pro"),
                          weekly(0, after(20), plan="pro"))
        self.assertEqual([[(e.kind, e.detail["classification"]) for e in step] for step in steps],
                         [[], [("early-reset", "global")]])

    def test_partial_5h_only(self):
        steps = self.walk(both(70, 47, T0), both(0, 47, after(10)), both(0, 47, after(20)))
        [e] = steps[1]
        n = event_notification(e, BERLIN)
        self.assertEqual((steps[0], e.window_key, e.detail["classification"], n.title, n.body),
                         ([], "codex:300", "partial", "Codex 5-hour limit was reset early",
                          "Usage went from 70 % to 0 % (a partial reset)."))

    def test_partial_model_weekly_only(self):
        def team(fable, at):
            return snap(CLAUDE, [("session", FIVE_HOUR, 30, H5), ("weekly_all", WEEKLY, 50, R),
                                 ("weekly_scoped:fable", MODEL_WEEKLY, fable, R)], at, plan="team")

        steps = self.walk(team(70, T0), team(0, after(10)), team(0, after(20)))
        self.assertEqual([[(e.kind, e.window_key, e.detail["classification"]) for e in step] for step in steps],
                         [[], [("early-reset", "weekly_scoped:fable", "partial")]])

    def test_label_goes_to_the_largest_drop_without_a_weekly_one(self):
        def team(session, fable, at):
            return snap(CLAUDE, [("session", FIVE_HOUR, session, H5), ("weekly_all", WEEKLY, 50, R),
                                 ("weekly_scoped:fable", MODEL_WEEKLY, fable, R)], at, plan="team")

        for session, fable, labelled in ((70, 40, "session"), (30, 70, "weekly_scoped:fable")):
            with self.subTest(session=session, fable=fable):
                self.s = Sentinel()
                steps = self.walk(team(session, fable, T0), team(0, 0, after(10)), team(0, 0, after(20)))
                self.assertEqual([[(e.kind, e.window_key, e.detail["classification"]) for e in step] for step in steps],
                                 [[], [("early-reset", labelled, "global")]])

    def test_limit_change(self):
        steps = self.walk(both(60, 40, T0), both(30, 20, after(10)), both(30, 20, after(20)))
        self.assertEqual([[(e.kind, e.key, e.notify) for e in step] for step in steps],
                         [[("limit-change", "limit-change:codex:2026-11-28T10:10:00Z", False)], []])
        self.assertIsNone(event_notification(steps[0][0]))
        # Shares exactly 0.10 apart (0.3 and 0.4) are still within 0.10 of each other.
        self.s = Sentinel()
        steps = self.walk(both(60, 40, T0), both(18, 16, after(10)), both(18, 16, after(20)))
        self.assertEqual([[e.kind for e in step] for step in steps], [["limit-change"], []])

    def test_not_a_limit_change(self):
        # Each drop is an early reset: the windows fell to 1 % or less, credits fell, or the shares (0.5 and 0.25) lie
        # more than 0.10 apart.
        for before, dropped, classification in (((10, 8, None), (1, 0.8, None), "global"),
                                                ((60, 40, 2), (30, 20, 1), "redeemed"),
                                                ((60, 40, None), (30, 10, None), "global")):
            with self.subTest(before=before, dropped=dropped):
                self.s = Sentinel()
                (f0, w0, c0), (f1, w1, c1) = before, dropped
                steps = self.walk(both(f0, w0, T0, credits_available=c0),
                                  both(f1, w1, after(10), credits_available=c1),
                                  both(f1, w1, after(20), credits_available=c1))
                self.assertEqual([[(e.kind, e.detail["classification"]) for e in step] for step in steps],
                                 [[], [("early-reset", classification)]])

    def test_shares_outside_the_band_are_no_limit_change(self):
        # Two windows falling to under a tenth of their value make an early reset, not a limit change.
        steps = self.walk(both(60, 40, T0), both(5, 3.3, after(10)), both(5, 3.3, after(20)))
        self.assertEqual([[e.kind for e in step] for step in steps], [[], ["early-reset"]])
        # Falling to over nine tenths is no limit change either, and too small a drop for a candidate.
        self.s = Sentinel()
        self.assertEqual(self.walk(both(60, 40, T0), both(57, 38, after(10)), both(57, 38, after(20))), [[], []])

    def test_scheduled_reset_takes_no_part_in_limit_change(self):
        # The 5-hour window resets on schedule (60 → 30) as the weekly one drops early by the same share (40 → 20):
        # that is no limit change, and the weekly drop is a candidate the next read confirms.
        def read(five_used, five_resets_at, weekly_used, at):
            return snap(CODEX, [("codex:300", FIVE_HOUR, five_used, five_resets_at),
                                ("codex:10080", WEEKLY, weekly_used, R)], at)

        reset = T0 + timedelta(hours=3, minutes=5)
        renewed = reset + timedelta(hours=5)
        steps = self.walk(read(60, H5, 40, T0), read(30, renewed, 20, reset),
                          read(30, renewed, 20, reset + timedelta(minutes=10)))
        self.assertEqual([[(e.kind, e.window_key) for e in step] for step in steps],
                         [[("scheduled-reset", "codex:300")], [("early-reset", "codex:10080")]])
        self.assertEqual(steps[1][0].detail["windows"],
                         [{"key": "codex:10080", "label": "Weekly", "from": 40, "to": 20}])

    def test_error_between_reads_still_confirms(self):
        steps = self.walk(weekly(68, T0), bad("unavailable", after(10)), weekly(0, after(20)), weekly(1, after(30)))
        self.assertEqual([(e.kind, e.key) for e in steps[-1]],
                         [("early-reset", "early-reset:codex:codex:10080:2026-12-03T12:00:00Z")])

    def test_account_change_ignored(self):
        for change in ({"account": "b"}, {"plan": "pro"}):
            with self.subTest(**change):
                self.assertEqual(self.walk(weekly(68, T0), weekly(0, after(10), **change),
                                           weekly(0, after(20), **change)), [[], []])
        # A change after the drop discards the candidate, without an event.
        steps = self.walk(weekly(68, T0), weekly(0, after(10)), weekly(0, after(20), account="b"),
                          weekly(0, after(30), account="b"))
        self.assertEqual(steps, [[], [], []])
        # Back on the first account, the discarded candidate stays discarded.
        self.s = Sentinel()
        steps = self.walk(weekly(68, T0), weekly(0, after(10)), weekly(30, after(20), account="b"),
                          weekly(0, after(30)))
        self.assertEqual(steps, [[], [], []])

    def test_stale_or_undated_drop_ignored(self):
        for data_as_of in (T0 - timedelta(minutes=1), None):
            with self.subTest(data_as_of=data_as_of):
                self.s = Sentinel()
                dropped = replace(weekly(0, after(10)), data_as_of=data_as_of)
                self.assertEqual(self.walk(weekly(68, T0), dropped, weekly(0, after(20))), [[], []])

    def test_codex_drift_ignored(self):
        idle = [five(0, after(minutes), after(minutes) + timedelta(minutes=300)) for minutes in (0, 10)]
        self.assertEqual(self.walk(*idle), [[]])
        # At 1 % or less, even a weekly resets_at that moved past is no reset.
        self.assertEqual(self.walk(weekly(1, R - timedelta(hours=1)),
                                   weekly(0, R + timedelta(minutes=5), R + WEEK)), [[]])

    def test_drop_without_reset_time_is_no_candidate(self):
        steps = self.walk(weekly(68, T0, None), weekly(0, after(10), None), weekly(0, after(20), None))
        self.assertEqual(steps, [[], []])

    def test_missing_window_no_carry(self):
        steps = self.walk(both(90, 47, T0), weekly(47, after(10)), weekly(47, after(20)))
        self.assertEqual(steps, [[], []])

    def test_gap_past_resets_at_is_scheduled_not_early(self):   # Review Focus 1
        prev = snap(CODEX, [("codex:300", FIVE_HOUR, 80, T0 + timedelta(hours=2))], T0)
        cur = snap(CODEX, [("codex:300", FIVE_HOUR, 2, T0 + timedelta(hours=12))], T0 + timedelta(hours=10))
        self.assertEqual([e.kind for e in self.s.observe(prev, cur, prev_ok=prev)], ["scheduled-reset"])
        # Nor is the drop a candidate that the next read would confirm.
        later = snap(CODEX, [("codex:300", FIVE_HOUR, 2, T0 + timedelta(hours=12))],
                     T0 + timedelta(hours=10, minutes=10))
        self.assertEqual(self.s.observe(cur, later, prev_ok=cur), [])

    def test_drop_in_guard_band_is_scheduled(self):
        # Our clock may run behind the server's: a drop read up to 2 min before resets_at is the scheduled reset, and
        # no early-reset candidate that the next read would confirm. Read earlier than that, it is a candidate.
        scheduled = [("scheduled-reset", "scheduled-reset:codex:codex:10080:2026-12-03T12:00:00Z", True)]
        band = timedelta(minutes=2)
        for drop_at, expected in ((R - timedelta(minutes=1), [scheduled, []]), (R - band, [scheduled, []]),
                                  (R - band - timedelta(seconds=1),
                                   [[], [("early-reset", "early-reset:codex:codex:10080:2026-12-03T12:00:00Z",
                                          True)]])):
            with self.subTest(drop_at=drop_at):
                self.s = Sentinel()
                steps = self.walk(weekly(90, R - timedelta(hours=1)), weekly(0, drop_at, R + WEEK),
                                  weekly(0, drop_at + timedelta(minutes=10), R + WEEK))
                self.assertEqual([[(e.kind, e.key, e.notify) for e in step] for step in steps], expected)

    def test_one_candidate_at_a_time(self):
        # The weekly window drops 30 s after the 5-hour one, while that candidate is pending: it starts no new one.
        steps = self.walk(both(70, 47, T0), both(0, 47, after(10)), both(0, 0, after(10.5)), both(0, 0, after(20)),
                          both(0, 0, after(30)))
        self.assertEqual([[(e.key, e.detail["classification"]) for e in step] for step in steps],
                         [[], [], [("early-reset:codex:codex:300:2026-11-28T13:00:00Z", "partial")], []])
        # The weekly window drops in the read that confirms the 5-hour candidate: that read starts no new one either.
        self.s = Sentinel()
        steps = self.walk(both(70, 47, T0), both(0, 47, after(10)), both(0, 0, after(20)), both(0, 0, after(30)))
        self.assertEqual([[e.key for e in step] for step in steps],
                         [[], ["early-reset:codex:codex:300:2026-11-28T13:00:00Z"], []])

    def test_new_credit(self):
        prev, cur = ok(T0), ok(after(10))
        [e] = self.s.observe(prev, cur, [CR1], prev_ok=prev)
        self.assertEqual((e.kind, e.key, e.notify), ("new-credit", "new-credit:cr-1", True))
        self.assertIn("(20:30 UTC)", event_notification(e).body)
        self.assertEqual(event_notification(e, BERLIN).body, "Referral reset expires Wed 02 Dec 21:30 (20:30 UTC).")
        events = self.s.observe(prev, cur, [CR1, CR2], prev_ok=prev, first_inventory=True)
        self.assertEqual(sorted((e.kind, e.key, e.notify) for e in events),
                         [("credit-inventory", "credit-inventory:codex", True),
                          ("new-credit", "new-credit:cr-1", False), ("new-credit", "new-credit:cr-2", False)])
        [inventory] = [e for e in events if e.kind == "credit-inventory"]
        n = event_notification(inventory, BERLIN)
        self.assertEqual((n.title, n.body),
                         ("2 unused Codex reset credits", "The next expires Wed 02 Dec 21:30 (20:30 UTC)."))
        # The earliest expiry counts, whatever the order; a credit that isn't available raises nothing.
        events = self.s.observe(prev, cur, [CR2, CR1, replace(CR1, id="cr-3", status="redeemed")], prev_ok=prev,
                                first_inventory=True)
        self.assertEqual([e.detail for e in events if e.kind == "credit-inventory"],
                         [{"count": 2, "next_expires_at": "2026-12-02T20:30:53Z"}])
        self.assertEqual(self.s.observe(prev, cur, [replace(CR1, status="redeemed")], prev_ok=prev,
                                        first_inventory=True), [])

    def test_health_events(self):
        steps = self.walk(ok(T0), bad("sign-in-codex", after(1)), bad("sign-in-codex", after(2), since=after(1)),
                          ok(after(3)))
        self.assertEqual([[(e.kind, e.key, e.notify) for e in step] for step in steps], [
            [("source-problem", "source-problem:codex:sign-in-codex:2026-11-28T10:01:00Z", True)],
            [],
            [("source-recovered", "source-recovered:codex:sign-in-codex:2026-11-28T10:01:00Z", False)]])
        n = event_notification(steps[0][0], BERLIN)
        self.assertEqual((n.title, n.body),
                         ("Tokenoia can't read Codex usage", "Codex usage is unavailable (HTTP 503)."))
        self.assertIsNone(event_notification(steps[2][0]))

    def test_missing_binary_and_update_reported_at_once(self):
        for code in ("no-binary", "update-codex"):
            with self.subTest(code=code):
                [e] = Sentinel().observe(ok(T0), bad(code, after(1)))
                self.assertEqual((e.kind, e.key, e.notify),
                                 ("source-problem", f"source-problem:codex:{code}:2026-11-28T10:01:00Z", True))

    def test_flapping_problem_is_silent(self):
        steps = self.walk(ok(T0), bad("unavailable", after(2)), ok(after(4)), bad("unavailable", after(6)))
        self.assertEqual([[(e.kind, e.notify) for e in step] for step in steps],
                         [[], [("source-recovered", False)], []])

    def test_problem_episodes(self):
        second = bad("unavailable", after(10), since=T0)
        [e] = self.s.observe(bad("unavailable", T0), second)
        self.assertEqual((e.kind, e.key, e.notify),
                         ("source-problem", "source-problem:codex:unavailable:2026-11-28T10:00:00Z", True))
        self.assertEqual(Sentinel().observe(second, bad("unavailable", after(20), since=T0)), [])
        day = timedelta(days=1)
        [e] = self.s.observe(bad("unavailable", T0 + day), bad("unavailable", after(10) + day, since=T0 + day))
        self.assertEqual(e.key, "source-problem:codex:unavailable:2026-11-29T10:00:00Z")
        # The first read seen of an episode that began 15 min before counts as persisted.
        self.assertEqual(Sentinel().observe(None, bad("unavailable", after(14), since=T0)), [])
        [e] = Sentinel().observe(None, bad("unavailable", after(15), since=T0))
        self.assertEqual(e.key, "source-problem:codex:unavailable:2026-11-28T10:00:00Z")


class EventNotificationTest(unittest.TestCase):
    """The copy lines the tests above leave out."""

    def test_threshold_and_limit_copy(self):
        def notification(prev, cur):
            [e] = [e for e in Sentinel().observe(prev, cur, prev_ok=prev) if e.notify]
            return event_notification(e, BERLIN)

        n = notification(weekly(70, T0), weekly(85, after(10)))
        self.assertEqual((n.key, n.title, n.body, n.urgency, n.actions),
                         ("threshold:codex:codex:10080:2026-12-03T12:00:00Z:80", "Codex weekly limit at 85 %",
                          "It resets Thu 03 Dec 13:00 (12:00 UTC).", Urgency.NORMAL, ()))
        self.assertEqual(notification(weekly(70, T0, None), weekly(85, after(10), None)).body,
                         "No reset time reported.")
        n = notification(weekly(96, T0), weekly(100, after(10)))
        self.assertEqual((n.title, n.body), ("Codex weekly limit reached", "It resets Thu 03 Dec 13:00 (12:00 UTC)."))

    def test_weekly_reset_copy(self):
        cur = weekly(0, R + timedelta(minutes=5), R + WEEK)
        for used, title in ((90, "Codex weekly limit has reset"), (100, "Codex weekly limit is back")):
            prev = weekly(used, R - timedelta(hours=1))
            [e] = Sentinel().observe(prev, cur, prev_ok=prev)
            n = event_notification(e, BERLIN)
            self.assertEqual((n.title, n.body), (title, "You're at 0 % again."))

    def test_credit_copy(self):
        def copy(credits, first_inventory=False):
            events = Sentinel().observe(ok(T0), ok(after(10)), credits, prev_ok=ok(T0),
                                        first_inventory=first_inventory)
            return [(n.title, n.body) for n in (event_notification(e, BERLIN) for e in events) if n]

        untitled, lasting = replace(CR1, title=None), replace(CR2, expires_at=None)
        self.assertEqual(copy([untitled, lasting]),
                         [("New Codex reset credit", "A reset credit expires Wed 02 Dec 21:30 (20:30 UTC)."),
                          ("New Codex reset credit", "It doesn't expire.")])
        self.assertEqual(copy([CR1], first_inventory=True),
                         [("1 unused Codex reset credit", "It expires Wed 02 Dec 21:30 (20:30 UTC).")])
        self.assertEqual(copy([lasting], first_inventory=True), [("1 unused Codex reset credit", "It doesn't expire.")])
        self.assertEqual(copy([lasting, replace(lasting, id="cr-3")], first_inventory=True),
                         [("2 unused Codex reset credits", "None of them expire.")])


THRESHOLD = Event("threshold", CODEX, "codex:10080", T0 + timedelta(minutes=1),
                  {"label": "Weekly", "used": 81.0, "resets_at": "2026-12-03T12:00:00Z"},
                  "threshold:codex:codex:10080:2026-12-03T12:00:00Z:80", True)


class StoreEventsTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.dir / "t.db")

    def tearDown(self):
        self.store.close()

    def test_add_and_list_events(self):
        before = Event("new-credit", CODEX, None, T0 - timedelta(minutes=1), {"title": None, "expires_at": None},
                       "new-credit:cr-0", False)
        e1 = Event("threshold", CODEX, "codex:10080", T0 + timedelta(minutes=1),
                   {"label": "Weekly", "used": 81.0, "resets_at": "2026-12-03T12:00:00Z"},
                   "threshold:codex:codex:10080:2026-12-03T12:00:00Z:80", True)
        e2 = Event("new-credit", CODEX, None, T0 + timedelta(minutes=2),
                   {"title": "Referral reset", "expires_at": "2026-12-02T20:30:53Z"}, "new-credit:cr-1", False)
        for e in (e2, before, e1):
            self.store.add_event(e)
        # Oldest first, every field equal (detail and notify included); the event before T0 is left out.
        self.assertEqual(self.store.list_events(T0), [e1, e2])

    def test_same_key_is_stored_once(self):
        self.store.add_event(THRESHOLD)
        self.store.add_event(replace(THRESHOLD, at=THRESHOLD.at + timedelta(minutes=10), detail={}, notify=False))
        self.assertEqual(self.store.list_events(T0), [THRESHOLD])

    def test_same_time_lists_in_insertion_order(self):
        later_key, earlier_key = replace(THRESHOLD, key="k-b"), replace(THRESHOLD, key="k-a")
        for e in (later_key, earlier_key):
            self.store.add_event(e)
        self.assertEqual(self.store.list_events(THRESHOLD.at), [later_key, earlier_key])   # since is inclusive

    def test_upgrades_a_version_4_database(self):
        path = self.dir / "v4.db"
        stored = weekly(47, T0)
        with closing(sqlite3.connect(path, autocommit=True)) as db:   # a database from before migration 5
            for version, script in enumerate(MIGRATIONS[:4], 1):
                db.executescript(script)
                db.execute(f"PRAGMA user_version = {version}")
            db.execute("INSERT INTO snapshots (provider, taken_at, healthy, data) VALUES ('codex', ?, 1, ?)",
                       (to_iso(T0), json.dumps(snapshot_to_dict(stored))))
            db.execute("INSERT INTO meta (key, value) VALUES ('last_read_started:codex', ?)", (to_iso(T0),))
        with closing(Store(path)) as store:
            store.add_event(THRESHOLD)
            self.assertEqual((store.latest_snapshot(CODEX), store.get_meta("last_read_started:codex"),
                              store.list_events(T0)), (stored, to_iso(T0), [THRESHOLD]))
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (len(MIGRATIONS),))


if __name__ == "__main__":
    unittest.main()
