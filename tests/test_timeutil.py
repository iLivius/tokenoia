import json
import os
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from tokenoia.timeutil import (
    FakeClock,
    SystemClock,
    format_countdown,
    format_local,
    format_short_local,
    format_utc,
    from_epoch,
    parse_iso,
    to_iso,
)

BERLIN = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 11, 29, 10, 24, tzinfo=UTC)  # a Sunday


class TimeutilTest(unittest.TestCase):
    def test_parse_iso_variants(self):
        self.assertEqual(parse_iso("2026-12-10T22:00Z"), datetime(2026, 12, 10, 22, 0, tzinfo=UTC))
        self.assertEqual(parse_iso("2026-12-10T23:00:00.250000+01:00"),
                         datetime(2026, 12, 10, 22, 0, 0, 250000, tzinfo=UTC))

    def test_epoch_and_iso(self):
        self.assertEqual(from_epoch(1796940000), datetime(2026, 12, 10, 22, 0, tzinfo=UTC))
        self.assertEqual(to_iso(datetime(2026, 12, 10, 22, 0, 0, 999, tzinfo=UTC)), "2026-12-10T22:00:00Z")

    def test_formatting(self):
        dt = datetime(2026, 12, 10, 22, 0, tzinfo=UTC)
        self.assertEqual(format_local(dt, ZoneInfo("Europe/Berlin")), "Thu 10 Dec 23:00")
        self.assertEqual(format_local(dt, ZoneInfo("Europe/Berlin"), year=True), "Thu 10 Dec 2026 23:00")
        # The year is the zone's: 23:30 UTC on 31 Dec is already New Year in Berlin.
        self.assertEqual(format_local(datetime(2026, 12, 31, 23, 30, tzinfo=UTC), BERLIN, year=True),
                         "Fri 01 Jan 2027 00:30")
        self.assertEqual(format_utc(dt), "22:00 UTC")
        for delta, text in [(timedelta(days=3), "3 d"), (timedelta(days=2, hours=4, minutes=5), "2 d 4 h"),
                            (timedelta(days=2, hours=15, minutes=30), "2 d 15 h"), (timedelta(hours=1), "1 h"),
                            (timedelta(hours=3, minutes=12), "3 h 12 min"),
                            (timedelta(hours=1, minutes=59, seconds=59), "1 h 59 min"),
                            (timedelta(minutes=45), "45 min"), (timedelta(seconds=30), "<1 min")]:
            with self.subTest(text=text):
                self.assertEqual(format_countdown(delta), text)

    def test_countdown_cases_fixture(self):
        # Task 11's QML test reads the same file, so the JavaScript countdown cannot drift from this one.
        cases = json.loads((Path(__file__).parent / "fixtures" / "countdown_cases.json").read_text())
        for seconds, text in cases:
            with self.subTest(seconds=seconds):
                self.assertEqual(format_countdown(timedelta(seconds=seconds)), text)

    def test_format_short_local(self):
        at = lambda s: datetime.fromisoformat(s + "+00:00")
        self.assertEqual(format_short_local(at("2026-11-29T13:05:00"), NOW, UTC), "13:05")
        self.assertEqual(format_short_local(at("2026-11-29T08:00:00"), NOW, UTC), "08:00")
        self.assertEqual(format_short_local(at("2026-12-03T18:00:00"), NOW, UTC), "Thu 18:00")
        self.assertEqual(format_short_local(at("2026-12-05T19:00:00"), NOW, UTC), "Sat 19:00")
        self.assertEqual(format_short_local(at("2026-12-06T18:00:00"), NOW, UTC), "Sun 06 Dec 18:00")
        self.assertEqual(format_short_local(at("2026-11-28T18:00:00"), NOW, UTC), "Sat 28 Nov 18:00")

    def test_format_short_local_compares_local_dates(self):
        # 23:30 UTC on Sunday is already Monday 00:30 in Berlin, so it reads as tomorrow, not as today's 23:30.
        self.assertEqual(format_short_local(datetime(2026, 11, 29, 23, 30, tzinfo=UTC), NOW, BERLIN), "Mon 00:30")

    def test_fake_clock(self):
        c = FakeClock(datetime(2026, 11, 28, 10, 0, tzinfo=UTC))
        c.advance(timedelta(minutes=5))
        self.assertEqual(c.now(), datetime(2026, 11, 28, 10, 5, tzinfo=UTC))

    def test_negative_countdown_reads_under_a_minute(self):
        # After the clock jumps back, now - data_as_of can be negative: "as of <1 min ago", never "-5 min".
        self.assertEqual(format_countdown(timedelta(minutes=-5)), "<1 min")

    def test_seconds_truncated_and_day_zero_padded(self):
        dt = datetime(2026, 12, 2, 20, 30, 53, tzinfo=UTC)
        self.assertEqual(format_local(dt, BERLIN), "Wed 02 Dec 21:30")
        self.assertEqual(format_utc(dt), "20:30 UTC")

    def test_aware_inputs_come_out_in_utc(self):
        berlin = datetime(2026, 12, 10, 23, 0, 59, tzinfo=BERLIN)
        self.assertEqual(to_iso(berlin), "2026-12-10T22:00:59Z")
        self.assertEqual(format_utc(berlin), "22:00 UTC")
        for dt in (parse_iso("2026-12-10T23:00+01:00"), from_epoch(0), FakeClock(berlin).now(), SystemClock().now()):
            with self.subTest(dt=dt):
                self.assertEqual(dt.utcoffset(), timedelta(0))

    def test_system_zone_change_seen_without_restart(self):
        # The service runs for days, but glibc reads the local zone once and re-reads TZ or /etc/localtime only
        # in tzset(). With tz=None, format_local must follow a new zone (the user flew to New York) by itself,
        # so this test never calls tzset() except to restore the zone afterwards.
        old_tz = os.environ.get("TZ")

        def restore_zone():
            if old_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old_tz
            time.tzset()

        self.addCleanup(restore_zone)
        dt = datetime(2026, 12, 10, 22, 0, tzinfo=UTC)
        for zone, text in [("Europe/Berlin", "Thu 10 Dec 23:00"), ("America/New_York", "Thu 10 Dec 17:00"),
                           ("Asia/Tokyo", "Fri 11 Dec 07:00")]:
            os.environ["TZ"] = zone
            with self.subTest(zone=zone):
                self.assertEqual(format_local(dt), text)

    def test_naive_datetimes_rejected(self):
        naive = datetime(2026, 12, 10, 22, 0)
        calls = {"parse_iso": lambda: parse_iso("2026-12-10T22:00"), "to_iso": lambda: to_iso(naive),
                 "format_local": lambda: format_local(naive, BERLIN), "format_utc": lambda: format_utc(naive),
                 "FakeClock": lambda: FakeClock(naive)}
        for name, call in calls.items():
            with self.subTest(name), self.assertRaises(ValueError):
                call()
