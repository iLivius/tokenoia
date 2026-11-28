import copy
import json
import unittest
from datetime import UTC, datetime
from pathlib import Path

from tokenoia.identity import hash_account
from tokenoia.model import Health, WindowKind
from tokenoia.providers.claude_parse import account_from_initialize, parse_get_usage, parse_usage_report

FIXTURES = Path(__file__).parent / "fixtures" / "claude"
T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
# rate_limits.seven_day_breakdown.as_of of get_usage_max.json
RECORDED_AS_OF = datetime(2026, 11, 28, 21, 20, 41, 465761, tzinfo=UTC)


def load(name):
    """A fixture's JSON; for a get_usage or initialize file, the object at response.response."""
    return json.loads((FIXTURES / name).read_text())["response"]["response"]


def load_report(name):
    """The usage_report key of the (single) synthetic assistant line, None when it is null."""
    return json.loads((FIXTURES / name).read_text().splitlines()[0])["usage_report"]


def keys(s):
    return [w.key for w in s.windows]


def window(s, key):
    return next(w for w in s.windows if w.key == key)


def get_usage_with(field, used):
    resp = load("get_usage_max.json")
    resp["rate_limits"][field] = {"utilization": used, "resets_at": "2026-11-29T02:00:00+00:00"}
    return resp


def report_with_scoped(display_name, used):
    report = copy.deepcopy(load_report("usage_report_max.jsonl"))
    report["rate_limits"]["limits"] = [{"kind": "weekly_scoped", "percent": used, "resets_at": None, "is_active": False,
                                        "scope": {"model": {"display_name": display_name}}}]
    return report


def without_ids(d):
    """Drop every key that names an id or a uuid."""
    if isinstance(d, dict):
        return {k: without_ids(v) for k, v in d.items() if not k.lower().endswith(("id", "uuid"))}
    if isinstance(d, list):
        return [without_ids(v) for v in d]
    return d


class ClaudeParseTest(unittest.TestCase):
    def test_rows_by_kind(self):
        # The recording is an Ultra account with no session row, so it has weekly_all and a scoped Fable row only
        # (the brief assumed session first; that is proven on usage_report_pro.jsonl below).
        s = parse_usage_report(load_report("usage_report_max.jsonl"), "acc", "max", T0)
        self.assertEqual([(w.key, w.label) for w in s.windows], [("weekly_all", "Weekly"), ("weekly_scoped:fable", "Weekly · Fable")])
        self.assertEqual((sum(w.is_headline for w in s.windows), s.source, s.windows[0].is_headline), (1, "usage_report", True))
        self.assertEqual((s.windows[0].used_percent, s.windows[0].resets_at, s.account, s.plan),
                         (80.0, datetime(2026, 11, 29, 1, 59, 59, 748681, tzinfo=UTC), "acc", "max"))

    def test_session_row_comes_first(self):
        s = parse_usage_report(load_report("usage_report_pro.jsonl"), None, "pro", T0)
        self.assertEqual([(w.key, w.kind, w.label, w.duration_minutes) for w in s.windows[:2]],
                         [("session", WindowKind.FIVE_HOUR, "5-hour", 300), ("weekly_all", WindowKind.WEEKLY, "Weekly", 10080)])
        self.assertEqual(sum(w.is_headline for w in s.windows), 1)

    def test_window_order(self):
        # Recorded shape: weekly_all first, since the plan has no session row; the unknown kind comes last.
        k = keys(parse_usage_report(load_report("usage_report_unknown_kind.jsonl"), None, None, T0))
        self.assertEqual((k[0], k[-1]), ("weekly_all", "monthly_beta"))

    def test_window_order_full(self):
        report = copy.deepcopy(load_report("usage_report_team.jsonl"))
        rows = report["rate_limits"]["limits"]
        extra = [{"kind": "zeta", "percent": 1, "resets_at": None, "is_active": False},
                 {"kind": "weekly_scoped", "percent": 2, "resets_at": None, "is_active": False,
                  "scope": {"model": {"display_name": "Aardvark"}}},
                 {"kind": "alpha", "percent": 3, "resets_at": None, "is_active": False}]
        report["rate_limits"]["limits"] = extra + rows[::-1]
        self.assertEqual(keys(parse_usage_report(report, None, None, T0)),
                         ["session", "weekly_all", "weekly_scoped:aardvark", "weekly_scoped:fable", "zeta", "alpha"])

    def test_unknown_kind_kept(self):
        w = window(parse_usage_report(load_report("usage_report_unknown_kind.jsonl"), None, None, T0), "monthly_beta")
        self.assertEqual((w.kind, w.label), (WindowKind.OTHER, "monthly_beta"))

    def test_ultra_no_5h(self):
        # usage_report_ultra_no_5h.jsonl is the recorded shape itself: this account is Ultra and has no session row.
        self.assertNotIn("session", keys(parse_usage_report(load_report("usage_report_ultra_no_5h.jsonl"), None, None, T0)))

    def test_over_100_raw(self):
        s = parse_usage_report(load_report("usage_report_over_100.jsonl"), None, None, T0)
        self.assertIn(104.0, [w.used_percent for w in s.windows])

    def test_plan_shapes(self):
        self.assertEqual(keys(parse_usage_report(load_report("usage_report_pro.jsonl"), None, "pro", T0)), ["session", "weekly_all"])
        self.assertEqual(keys(parse_usage_report(load_report("usage_report_team.jsonl"), None, "team", T0)),
                         ["session", "weekly_all", "weekly_scoped:fable"])

    def test_scoped_keys_match_across_sources(self):
        g = window(parse_get_usage(get_usage_with("seven_day_opus", 12.0), None, T0), "weekly_scoped:opus")
        u = window(parse_usage_report(report_with_scoped("Opus", 12.0), None, None, T0), "weekly_scoped:opus")
        self.assertEqual((g.kind, g.label), (WindowKind.MODEL_WEEKLY, "Weekly · Opus"))
        self.assertEqual((u.kind, u.label), (g.kind, g.label))
        s = parse_get_usage(get_usage_with("seven_day_sonnet", 3.0), None, T0)
        self.assertEqual(window(s, "weekly_scoped:sonnet").label, "Weekly · Sonnet")

    def test_extra_usage_minor_units(self):
        e = parse_usage_report(load_report("usage_report_extra.jsonl"), None, None, T0).extra["extra_usage"]
        self.assertEqual((set(e), e["used_minor"], e["limit_minor"]), ({"enabled", "used_minor", "limit_minor", "currency"}, 1234, 5000))
        self.assertEqual((e["enabled"], e["currency"]), (True, "USD"))
        self.assertEqual(parse_get_usage(load("get_usage_max.json"), None, T0).extra["extra_usage"], e)

    def test_get_usage_windows(self):
        # Recorded shape: five_hour is null on this plan, so weekly_all is first.
        s = parse_get_usage(load("get_usage_max.json"), "acc", T0)
        self.assertEqual([(w.key, w.used_percent) for w in s.windows], [("weekly_all", 80.0), ("weekly_scoped:fable", 0.0)])
        self.assertEqual((s.source, s.plan, s.account, [w.is_headline for w in s.windows]), ("get_usage", "max", "acc", [True, False]))

    def test_get_usage_session_first_and_headline(self):
        s = parse_get_usage(get_usage_with("five_hour", 91.0), None, T0)
        self.assertEqual(keys(s)[:2], ["session", "weekly_all"])
        self.assertEqual([w.key for w in s.windows if w.is_headline], ["session"])
        self.assertEqual(window(s, "session").kind, WindowKind.FIVE_HOUR)

    def test_null_window_left_out(self):
        s = parse_get_usage(load("get_usage_max.json"), None, T0)
        self.assertNotIn("session", keys(s))
        self.assertNotIn("weekly_scoped:opus", keys(s))

    def test_unavailable(self):
        s = parse_get_usage(load("get_usage_unavailable.json"), None, T0)
        self.assertEqual((s.health.code, s.windows), ("unavailable", ()))
        self.assertEqual(s.health, Health(False, "unavailable", "Plan limits aren't available for this sign-in (API key or cloud provider)."))

    def test_null_report_is_unavailable(self):
        s = parse_usage_report(load_report("usage_report_null.jsonl"), None, None, T0)
        self.assertEqual((s.windows, s.health), ((), Health(False, "unavailable", "Claude Code couldn't fetch your usage right now.")))

    def test_null_rate_limits_or_limits_is_unavailable(self):
        for report in ({"rate_limits": None}, {"rate_limits": {"limits": None}}):
            self.assertEqual(parse_usage_report(report, None, None, T0).health.code, "unavailable")
        resp = {"rate_limits_available": True, "rate_limits": None, "subscription_type": "pro"}
        self.assertEqual(parse_get_usage(resp, None, T0).health.code, "unavailable")

    def test_free_nulls_are_no_limits(self):
        s = parse_get_usage(load("get_usage_free_nulls.json"), None, T0)
        self.assertEqual((s.windows, s.health), ((), Health(False, "no-limits", "Claude reports no usage limits for this plan.")))
        self.assertEqual(s.extra, {})

    def test_empty_limits_are_no_limits(self):
        self.assertEqual(parse_usage_report({"rate_limits": {"limits": []}}, None, None, T0).health.code, "no-limits")

    def test_health_ok_with_windows(self):
        self.assertTrue(parse_usage_report(load_report("usage_report_max.jsonl"), None, None, T0).health.ok)

    def test_data_as_of_follows_phase0(self):
        # Phase 0 Findings: both routes are fresh; get_usage records its request time as seven_day_breakdown.as_of,
        # usage_report records none. So usage_report is taken_at and get_usage is the recorded as_of.
        self.assertEqual(parse_usage_report(load_report("usage_report_max.jsonl"), None, None, T0).data_as_of, T0)
        resp = load("get_usage_max.json")
        self.assertEqual(parse_get_usage(resp, None, T0).data_as_of, RECORDED_AS_OF)
        del resp["rate_limits"]["seven_day_breakdown"]
        self.assertEqual(parse_get_usage(resp, None, T0).data_as_of, T0)
        resp["rate_limits"]["seven_day_breakdown"] = {"as_of": "not a time"}
        self.assertEqual(parse_get_usage(resp, None, T0).data_as_of, T0)

    def test_account_has_no_stable_id_in_recording(self):
        # The recorded account block holds email, organization and subscriptionType only: no id, so no key.
        self.assertEqual(account_from_initialize(load("initialize_response.json")), (None, "Claude Ultra"))

    def test_account_hashed_from_stable_id(self):
        resp = {"account": {"email": "user@example.com", "accountUuid": "00000000-0000-0000-0000-000000000001",
                            "subscriptionType": "Pro"}}
        self.assertEqual(account_from_initialize(resp), (hash_account("00000000-0000-0000-0000-000000000001"), "Pro"))

    def test_account_never_from_email(self):
        self.assertIsNone(account_from_initialize(without_ids(load("initialize_response.json")))[0])
        self.assertIsNone(account_from_initialize({})[0])


if __name__ == "__main__":
    unittest.main()
