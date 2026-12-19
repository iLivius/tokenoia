import unittest
from datetime import UTC, datetime, timedelta

from tokenoia.timeutil import to_iso
from tokenoia.view import (
    ATTENTION_EXPIRY_WITHIN,
    BADGE_WITHIN,
    FORECAST_MIN_ELAPSED,
    FORECAST_MIN_FRACTION,
    build_view,
    level,
    pace,
    round_half_up,
)

NOW = datetime(2026, 11, 29, 10, 24, tzinfo=UTC)
T = (80, 95)

_LABELS = {"5h": "5-hour", "weekly": "Weekly", "monthly": "Monthly"}


def _win(key, kind, used, resets_at, minutes, label=None):
    return {"key": key, "kind": kind, "label": label or _LABELS.get(kind, key), "used_percent": float(used),
            "resets_at": resets_at, "duration_minutes": minutes, "is_headline": False}


def _credit(cid, description, expires_at, status="available"):
    return {"id": cid, "title": None, "description": description, "granted_at": "2026-11-27T10:00:00Z",
            "expires_at": expires_at, "status": status, "reset_type": "rate_limit"}


def _section(windows, *, ok=True, message="", plan="plus", credits=None, credits_available=None,
             last_good=None, extra=None):
    return {"health": {"ok": ok, "code": "ok" if ok else "signed_out", "message": message, "retry_at": None,
                       "since": None},
            "plan": plan, "source": "test", "taken_at": "2026-11-29T10:21:00Z",
            "data_as_of": "2026-11-29T10:21:00Z", "windows": windows, "credits_available": credits_available,
            "credits": credits, "extra": extra if extra is not None else {}, "last_good": last_good}


def _doc(claude=None, codex=None, offers=(), **kw):
    providers = {}
    if "claude" in kw or claude is not None:
        providers["claude"] = claude
    if "codex" in kw or codex is not None:
        providers["codex"] = codex
    return {"providers": providers, "offers": list(offers)}


def _offer(oid="o1", title="Free full reset", expires_at="2026-12-10T22:00:00Z", used=False, provider="claude"):
    return {"id": oid, "provider": provider, "title": title, "expires_at": expires_at, "link": None, "used": used}


def _view(doc):
    return build_view(doc, T, NOW, UTC)


def _codex(*windows, **kw):
    return _doc(codex=_section(list(windows), **kw))


def _meters(view, i=0):
    return view["providers"][i]["meters"]


class ViewTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(BADGE_WITHIN, timedelta(hours=72))
        self.assertEqual(ATTENTION_EXPIRY_WITHIN, timedelta(hours=24))
        self.assertEqual(FORECAST_MIN_ELAPSED, timedelta(minutes=15))
        self.assertEqual(FORECAST_MIN_FRACTION, 0.05)

    def test_levels(self):
        self.assertEqual([level(u, (80, 95)) for u in (79.9, 80, 94.9, 95, 104)],
                         ["normal", "warn", "warn", "critical", "critical"])
        self.assertEqual(level(90, (90,)), "critical")
        self.assertEqual(level(60, (50, 80, 95)), "warn")
        self.assertEqual(level(99, ()), "normal")

    def test_main_meters_first_in_kind_order(self):
        view = _view(_codex(
            _win("codex:10080", "weekly", 9, "2026-12-05T19:00:00Z", 10080),
            _win("codex:300", "5h", 0, "2026-11-29T13:05:00Z", 300),
            _win("gpt-x:300", "5h", 50, "2026-11-29T13:05:00Z", 300, label="GPT-X · 5-hour")))
        m = _meters(view)
        self.assertEqual([x["key"] for x in m], ["codex:300", "codex:10080", "gpt-x:300"])
        self.assertEqual([x["main"] for x in m], [True, True, False])
        self.assertEqual([x["glance"] for x in m], [True, True, False])

    def test_other_window_joins_glance_at_lower_threshold(self):
        view = _view(_doc(claude=_section([
            _win("weekly_all", "weekly", 12, "2026-12-03T18:00:00Z", 10080),
            _win("weekly_scoped:fable", "model-weekly", 80, "2026-12-03T18:00:00Z", 10080,
                 label="Weekly · Fable")], plan="max")))
        fable = _meters(view)[1]
        self.assertTrue(fable["glance"])
        self.assertEqual(fable["level"], "warn")
        self.assertEqual(fable["short"], "weekly · Fable")

    def test_monthly_only_provider(self):
        m = _meters(_view(_codex(_win("codex:43200", "monthly", 30, "2026-12-20T00:00:00Z", 43200))))[0]
        self.assertTrue(m["main"] and m["glance"])
        self.assertEqual(m["short"], "monthly")

    def test_no_main_window_falls_back_to_fullest(self):
        view = _view(_doc(claude=_section([
            _win("a", "model-weekly", 10, "2026-12-03T18:00:00Z", 10080),
            _win("b", "model-weekly", 20, "2026-12-03T18:00:00Z", 10080)])))
        self.assertEqual([x["glance"] for x in _meters(view)], [False, True])

    def test_pace(self):
        s, r = datetime(2026, 11, 29, 8, 5, tzinfo=UTC), datetime(2026, 11, 29, 13, 5, tzinfo=UTC)
        self.assertAlmostEqual(pace(s, r, NOW), 46.333, places=2)
        self.assertEqual(pace(s, r, r + timedelta(minutes=5)), 100.0)
        self.assertEqual(pace(s, r, s - timedelta(minutes=5)), 0.0)

    def test_forecast_before_reset(self):
        view = _view(_codex(_win("codex:300", "5h", 82, "2026-11-29T13:05:00Z", 300)))
        m = _meters(view)[0]
        self.assertEqual(m["forecast_at"], "2026-11-29T10:54:30Z")
        self.assertEqual(m["forecast_text"], "Limit around 10:54 at this pace")
        self.assertTrue(view["attention"])

    def test_no_forecast_early_in_window(self):
        m = _meters(_view(_codex(_win("codex:300", "5h", 20, "2026-11-29T15:14:00Z", 300))))[0]
        self.assertIsNone(m["forecast_at"])
        self.assertIsNone(m["forecast_text"])

    def test_no_forecast_when_pace_holds(self):
        m = _meters(_view(_codex(_win("codex:300", "5h", 30, "2026-11-29T13:05:00Z", 300))))[0]
        self.assertIsNone(m["forecast_at"])

    def test_limit_reached(self):
        m = _meters(_view(_codex(_win("codex:300", "5h", 100, "2026-11-29T13:05:00Z", 300))))[0]
        self.assertEqual(m["forecast_text"], "Limit reached")
        self.assertIsNone(m["forecast_at"])

    def test_reset_time_passed(self):
        m = _meters(_view(_codex(_win("codex:300", "5h", 40, "2026-11-29T10:00:00Z", 300))))[0]
        self.assertIsNone(m["forecast_at"])
        self.assertIsNone(m["forecast_text"])
        self.assertEqual(m["starts_at"], "2026-11-29T05:00:00Z")
        self.assertEqual(m["resets_at"], "2026-11-29T10:00:00Z")

    def test_used_over_100(self):
        m = _meters(_view(_codex(_win("codex:300", "5h", 104, "2026-11-29T13:05:00Z", 300))))[0]
        self.assertEqual(m["used"], 104.0)
        self.assertEqual(m["level"], "critical")
        self.assertEqual(m["row_text"], "Codex 5h 104% · resets 13:05")

    def test_attention_expiry_within_24h(self):
        view = _view(_codex(_win("codex:300", "5h", 5, "2026-11-29T13:05:00Z", 300),
                            credits=[_credit("c", None, to_iso(NOW + timedelta(hours=23)))], credits_available=1))
        self.assertTrue(view["attention"])

    def test_no_attention_for_quiet_data(self):
        view = _view(_codex(_win("codex:300", "5h", 5, "2026-11-29T13:05:00Z", 300),
                            credits=[_credit("c", None, to_iso(NOW + timedelta(hours=30)))], credits_available=1))
        self.assertFalse(view["attention"])

    def test_badge_72h_edge(self):
        doc = _doc(claude=_section([_win("weekly_all", "weekly", 5, "2026-12-03T18:00:00Z", 10080)]),
                   offers=[_offer(expires_at=to_iso(NOW + BADGE_WITHIN))])
        view = _view(doc)
        self.assertTrue(view["items"][0]["hot"])
        self.assertEqual(view["badge"]["count"], 1)
        self.assertEqual(view["badge"]["text"], "Claude: Free full reset expires in 3 d")
        doc["offers"] = [_offer(expires_at=to_iso(NOW + BADGE_WITHIN + timedelta(minutes=1)))]
        view = _view(doc)
        self.assertFalse(view["items"][0]["hot"])
        self.assertIsNone(view["badge"])

    def test_badge_text_for_several(self):
        view = _view(_codex(_win("codex:300", "5h", 5, "2026-11-29T13:05:00Z", 300),
                            credits=[_credit("a", None, "2026-12-01T10:24:00Z"),
                                     _credit("b", None, "2026-12-02T10:24:00Z")], credits_available=2))
        self.assertEqual(view["badge"]["text"], "2 credits and offers expire within 3 days; the next in 2 d")
        self.assertEqual(view["badge"]["next_expires_at"], "2026-12-01T10:24:00Z")

    def _credits_doc(self, offers):
        return _doc(codex=_section(
            [_win("codex:300", "5h", 22, "2026-11-29T13:05:00Z", 300),
             _win("codex:10080", "weekly", 9, "2026-12-05T19:00:00Z", 10080)],
            credits=[_credit("cr-1", None, "2026-12-02T20:30:00Z"),
                     _credit("cr-2", "Granted for an outage", "2026-12-20T20:30:00Z")], credits_available=2),
            offers=offers)

    def test_items_sorted_and_titled(self):
        view = _view(self._credits_doc([
            _offer("o1"), _offer("o2", "Used one", used=True),
            _offer("o3", "Gone", expires_at="2026-11-29T10:00:00Z")]))
        self.assertEqual([i["title"] for i in view["items"]],
                         ["Codex reset credit", "Claude: Free full reset", "Granted for an outage"])
        self.assertEqual(view["items"][0]["expires_text"], "Wed 02 Dec 20:30")
        self.assertEqual(view["items"][0]["kind"], "credit")
        self.assertEqual(view["items"][1]["kind"], "offer")

    def test_row_texts(self):
        m = _meters(self._view_of_codex_rows())
        self.assertEqual(m[0]["resets_text"], "13:05")
        self.assertEqual(m[0]["row_text"], "Codex 5h 22% · resets 13:05")
        self.assertEqual(m[1]["resets_text"], "Sat 19:00")
        m = _meters(_view(_codex(_win("codex:10080", "weekly", 9, None, 10080))))[0]
        self.assertEqual(m["row_text"], "Codex weekly 9% · no reset time reported")
        self.assertIsNone(m["resets_text"])

    def test_row_text_rounds_halves_up(self):
        # As the tray label and the widget's Math.round do, so every surface shows the same digits.
        self.assertEqual([round_half_up(x) for x in (82.5, 0.5, 81.5, 82.4, 0.0, 104.5)], [83, 1, 82, 82, 0, 105])
        m = _meters(_view(_doc(claude=_section([_win("five_hour", "5h", 82.5, "2026-11-29T13:05:00Z", 300)]))))[0]
        self.assertEqual(m["row_text"], "Claude 5h 83% · resets 13:05")
        self.assertEqual(m["used"], 82.5)   # the number itself stays as read

    def _view_of_codex_rows(self):
        return _view(self._credits_doc([]))

    def test_summary_lines(self):
        doc = self._credits_doc([_offer()])
        doc["providers"] = {"claude": _section(
            [_win("weekly_all", "weekly", 48, "2026-12-03T18:00:00Z", 10080)], plan="max"),
            "codex": doc["providers"]["codex"]}
        self.assertEqual(_view(doc)["summary"], [
            "Claude weekly 48% · resets Thu 18:00", "Codex 5h 22% · resets 13:05",
            "Codex weekly 9% · resets Sat 19:00",
            "Codex: 2 resets, next expires in 3 d 10 h", "Claude: Free full reset, expires in 11 d 11 h"])

    def test_short_keeps_acronyms(self):
        view = _view(_codex(
            _win("gpt-x:300", "5h", 5, "2026-11-29T13:05:00Z", 300, label="GPT-X · 5-hour"),
            _win("gpt-5:10080", "other", 5, "2026-12-05T19:00:00Z", 10080, label="GPT-5-Codex-Mini · Weekly"),
            _win("f", "model-weekly", 5, "2026-12-05T19:00:00Z", 10080, label="Weekly · Fable")))
        self.assertEqual([m["short"] for m in _meters(view)],
                         ["GPT-X · 5-hour", "GPT-5-Codex-Mini · Weekly", "weekly · Fable"])

    def test_credits_line_uses_available_count(self):
        doc = self._credits_doc([])
        doc["providers"]["codex"]["credits_available"] = 3
        self.assertIn("Codex: 3 resets, next expires in 3 d 10 h", _view(doc)["summary"])

    def test_waiting_and_error_states(self):
        lg = {"taken_at": "2026-11-29T09:00:00Z", "data_as_of": "2026-11-29T09:00:00Z",
              "windows": [_win("weekly_all", "weekly", 99, "2026-12-03T18:00:00Z", 10080)]}
        msg = "Signed out of Claude Code. Run: tokenoia login claude"
        view = _view({
            "providers": {"claude": _section([], ok=False, message=msg, plan="max", last_good=lg), "codex": None},
            "offers": []})
        claude, codex = view["providers"]
        self.assertEqual(codex["state"], "waiting")
        self.assertEqual(codex["meters"], [])
        self.assertEqual(codex["message"], "Waiting for the first reading")
        self.assertEqual(claude["state"], "error")
        self.assertEqual(claude["message"], msg)
        self.assertTrue(claude["meters"][0]["stale"])
        self.assertEqual(claude["meters"][0]["level"], "normal")
        self.assertEqual(claude["stale_as_of"], "2026-11-29T09:00:00Z")
        self.assertFalse(view["attention"])
        self.assertEqual(view["summary"][0], f"Claude: {msg}")
        self.assertEqual(view["summary"][1], "Codex: Waiting for the first reading")

    def test_switched_off_provider_absent(self):
        view = _view(_codex(_win("codex:300", "5h", 5, "2026-11-29T13:05:00Z", 300)))
        self.assertEqual([p["id"] for p in view["providers"]], ["codex"])

    def test_provider_identity_fields(self):
        p = _view(_doc(claude=_section([], plan="max")))["providers"][0]
        self.assertEqual((p["name"], p["glyph"], p["plan"]), ("Claude", "C", "Max"))
        self.assertEqual(_view(_doc(claude=_section([], plan=None)))["providers"][0]["plan"], None)

    def test_extra_text(self):
        def text(extra):
            return _view(_doc(claude=_section([], extra=extra)))["providers"][0]["extra_text"]
        self.assertEqual(text({"extra_usage": {"enabled": False, "used_minor": 0}}), "Extra usage: off")
        self.assertEqual(text({"extra_usage": {"enabled": True}}), "Extra usage: on")
        self.assertIsNone(text({}))

    def test_view_keys_and_thresholds(self):
        view = _view(_doc(claude=_section([])))
        self.assertEqual(set(view), {"thresholds", "attention", "badge", "providers", "items", "summary"})
        self.assertEqual(view["thresholds"], [80, 95])


if __name__ == "__main__":
    unittest.main()
