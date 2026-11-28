import json
import unittest
from datetime import UTC, datetime
from pathlib import Path

from tokenoia.identity import hash_account
from tokenoia.model import WindowKind
from tokenoia.providers.codex_parse import label_window, parse_rate_limits

FIXTURES = Path(__file__).parent / "fixtures" / "codex"
T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
RECORDED = "ratelimits_plus_recorded.json"
REC_PLAN, REC_KEYS, REC_AVAILABLE = "plus", ["codex:300", "codex:10080"], 4


def parse(name):
    return parse_rate_limits(json.loads((FIXTURES / name).read_text()), T0)


class CodexParseTest(unittest.TestCase):
    def test_label_window(self):
        for mins, want in {300: (WindowKind.FIVE_HOUR, "5-hour"), 290: (WindowKind.FIVE_HOUR, "5-hour"),
                           10080: (WindowKind.WEEKLY, "Weekly"), 43200: (WindowKind.MONTHLY, "Monthly"),
                           60: (WindowKind.OTHER, "1 h window"), None: (WindowKind.OTHER, "Window")}.items():
            self.assertEqual(label_window(mins), want)

    def test_plus(self):
        s = parse("ratelimits_plus.json")
        self.assertEqual([(w.key, w.used_percent) for w in s.windows], [("codex:300", 22.0), ("codex:10080", 47.0)])
        self.assertEqual(s.windows[1].resets_at, datetime(2026, 12, 7, 19, 0, tzinfo=UTC))
        self.assertTrue(s.windows[1].is_headline)
        self.assertFalse(s.windows[0].is_headline)
        self.assertEqual((s.plan, s.credits_available, [c.id for c in s.credits], s.source),
                         ("plus", 2, ["cr-1", "cr-2"], "app-server"))
        self.assertEqual(s.account, hash_account("acct-123"))
        self.assertEqual((s.taken_at, s.data_as_of, s.health.ok), (T0, T0, True))

    def test_headline_tie_goes_to_first(self):
        resp = json.loads((FIXTURES / "ratelimits_plus.json").read_text())
        resp["rateLimitsByLimitId"]["codex"]["secondary"]["usedPercent"] = 22
        s = parse_rate_limits(resp, T0)
        self.assertEqual([w.is_headline for w in s.windows], [True, False])

    def test_free_weekly_in_primary(self):
        s = parse("ratelimits_free.json")
        self.assertEqual(([(w.key, w.kind) for w in s.windows], s.plan, s.credits_available, s.credits),
                         ([("codex:10080", WindowKind.WEEKLY)], "free", None, None))

    def test_pro_without_5h(self):
        s = parse("ratelimits_pro_no_5h.json")
        self.assertEqual([w.key for w in s.windows], ["codex:10080"])
        self.assertEqual((s.credits, s.credits_available), ((), 0))

    def test_go_monthly(self):
        self.assertEqual(parse("ratelimits_go_monthly.json").windows[0].kind, WindowKind.MONTHLY)

    def test_over_100_kept(self):
        self.assertIn(104.0, [w.used_percent for w in parse("ratelimits_business.json").windows])

    def test_details_null(self):
        s = parse("ratelimits_details_null.json")
        self.assertIsNone(s.credits)
        self.assertEqual(s.credits_available, 3)

    def test_by_limit_id(self):
        s = parse("ratelimits_by_limit_id.json")
        self.assertEqual([w.key for w in s.windows],
                         ["codex:300", "codex:10080", "gpt-5.3-codex-spark:300", "gpt-5.3-codex-spark:10080"])
        self.assertEqual(s.windows[2].label, "GPT-5.3-Codex-Spark · 5-hour")
        self.assertEqual([w.is_headline for w in s.windows], [False, True, False, False])

    def test_other_limit_label_falls_back(self):
        resp = json.loads((FIXTURES / "ratelimits_by_limit_id.json").read_text())
        other = resp["rateLimitsByLimitId"]["gpt-5.3-codex-spark"]
        other["limitName"], other["normalModelSlug"] = None, "slug-x"
        self.assertEqual(parse_rate_limits(resp, T0).windows[2].label, "slug-x · 5-hour")
        other["normalModelSlug"] = None
        self.assertEqual(parse_rate_limits(resp, T0).windows[2].label, "gpt-5.3-codex-spark · 5-hour")

    def test_business_extra(self):
        extra = parse("ratelimits_business.json").extra
        self.assertIs(extra["spend_control_reached"], True)
        self.assertIn("individual_limit", extra)
        self.assertIn("rate_limit_reached_type", extra)
        self.assertNotIn("ordinary_usage_allowed", parse("ratelimits_plus.json").extra)

    def test_extra_keeps_types_and_false(self):
        extra = parse(RECORDED).extra
        self.assertEqual(extra, {"credits_balance": "100.0000000000", "credits_unlimited": False, "has_credits": True,
                                 "spend_control_reached": False, "ordinary_usage_allowed": True})

    @unittest.skipUnless(Path("tests/fixtures/codex", RECORDED).exists(), "waiting for the Phase 0 S4 recording")
    def test_recorded_fixture(self):
        s = parse(RECORDED)
        self.assertEqual((s.plan, [w.key for w in s.windows], s.credits_available), (REC_PLAN, REC_KEYS, REC_AVAILABLE))
