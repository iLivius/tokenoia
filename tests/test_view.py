import unittest
from datetime import UTC, datetime, timedelta

from tokenoia.providers import claude_parse, codex_provider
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

    def test_a_window_past_its_reset_has_ended(self):
        # Until the next read, which for Claude can be 10 minutes away: in the words of `tokenoia status` and the cards.
        for resets_at, text in (("2026-11-29T10:24:01Z", "resets 10:24"),
                                ("2026-11-29T10:24:00Z", "window ended 10:24"),
                                ("2026-11-28T13:05:00Z", "window ended Sat 28 Nov 13:05")):
            with self.subTest(resets_at=resets_at):
                view = _view(_codex(_win("codex:300", "5h", 22, resets_at, 300)))
                self.assertEqual(_meters(view)[0]["row_text"], f"Codex 5h 22% · {text}")
                self.assertEqual(view["summary"], [f"Codex 5h 22% · {text}"])   # the tray's row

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
        self.assertEqual(set(view), {"thresholds", "attention", "badge", "providers", "items", "summary", "headline"})
        self.assertEqual(view["thresholds"], [80, 95])


def _codex_5h(used, resets_at="2026-11-29T13:05:00Z", minutes=300):
    # Resetting at 13:05 by default: started at 08:05, so 139 min of its 300 have passed at NOW (10:24).
    return _win("codex:300", "5h", used, resets_at, minutes)


class LastsTest(unittest.TestCase):
    """lasts: at the average rate so far, a glance meter reaches its reset before its limit."""

    def lasts(self, *windows, i=0):
        return _meters(_view(_codex(*windows)))[i]["lasts"]

    def test_pace_holds(self):
        self.assertTrue(self.lasts(_codex_5h(30)))       # 100 % around 15:48, after the reset
        self.assertTrue(self.lasts(_codex_5h(0)))        # nothing used once enough of the window has passed
        m = _meters(_view(_codex(_codex_5h(30))))[0]
        self.assertEqual((m["forecast_at"], m["forecast_text"]), (None, None))

    def test_even_pace_exactly_lasts(self):
        # 180 of 300 min have passed and 60 % is used, so 100 % comes at the reset itself, not before it.
        self.assertTrue(self.lasts(_codex_5h(60, "2026-11-29T12:24:00Z")))
        self.assertFalse(self.lasts(_codex_5h(61, "2026-11-29T12:24:00Z")))

    def test_false_with_a_forecast_or_too_early_to_tell(self):
        self.assertFalse(self.lasts(_codex_5h(82)))                            # test_forecast_before_reset's
        self.assertFalse(self.lasts(_codex_5h(20, "2026-11-29T15:14:00Z")))    # 10 min in: under the minimum
        self.assertFalse(self.lasts(_codex_5h(0, "2026-11-29T15:14:00Z")))

    def test_false_at_the_limit_or_without_both_times(self):
        self.assertFalse(self.lasts(_codex_5h(100)))
        self.assertFalse(self.lasts(_codex_5h(104)))
        self.assertFalse(self.lasts(_codex_5h(40, "2026-11-29T10:00:00Z")))   # the reset time has passed
        self.assertFalse(self.lasts(_codex_5h(30, None)))                     # no reset time
        self.assertFalse(self.lasts(_codex_5h(30, minutes=None)))             # no start, so no rate

    def test_false_off_the_glance(self):
        other = _win("gpt-x:300", "5h", 30, "2026-11-29T13:05:00Z", 300, label="GPT-X · 5-hour")
        m = _meters(_view(_codex(_codex_5h(30), other)))
        self.assertEqual([(x["glance"], x["lasts"]) for x in m], [(True, True), (False, False)])

    def test_false_when_stale(self):
        lg = {"taken_at": "2026-11-29T09:00:00Z", "data_as_of": "2026-11-29T09:00:00Z", "windows": [_codex_5h(30)]}
        m = _meters(_view(_codex(ok=False, message="Codex is unreachable", last_good=lg)))[0]
        self.assertEqual((m["stale"], m["lasts"]), (True, False))


def _headline(doc):
    return _view(doc)["headline"]


def _said(text, detail="", level="normal"):
    return {"text": text, "detail": detail, "level": level}


_SIGNED_OUT = "Signed out of Claude Code. Run: tokenoia login claude"


def _signed_out(last_good=None):
    return _section([], ok=False, message=_SIGNED_OUT, plan="max", last_good=last_good)


class HeadlineTest(unittest.TestCase):
    """view["headline"]: the first rule that matches, in order."""

    def test_shape(self):
        self.assertEqual(set(_headline(_codex(_codex_5h(30)))), {"text", "detail", "level"})

    def test_1_limit_reached_resets_first(self):
        doc = _doc(claude=_section([_win("five_hour", "5h", 100, None, 300),
                                    _win("weekly_all", "weekly", 100, "2026-12-03T18:00:00Z", 10080)]),
                   codex=_section([_codex_5h(104)]))
        self.assertEqual(_headline(doc), _said("Codex 5h limit reached", "It resets 13:05.", "critical"))
        del doc["providers"]["codex"]
        self.assertEqual(_headline(doc), _said("Claude weekly limit reached", "It resets Thu 18:00.", "critical"))
        doc["providers"]["claude"]["windows"].pop()   # no reset time comes last, but it is the only one left
        self.assertEqual(_headline(doc), _said("Claude 5h limit reached", "No reset time reported.", "critical"))

    def test_2_earliest_forecast(self):
        claude = _section([_win("five_hour", "5h", 60, "2026-11-29T13:05:00Z", 300)])   # 100 % around 11:56
        doc = _doc(claude=claude, codex=_section([_codex_5h(82)]))                      # 100 % around 10:54
        self.assertEqual(_headline(doc), _said("Codex 5h reaches its limit around 10:54 at this pace",
                                               "Before its 13:05 reset.", "warn"))
        # A normal meter's forecast reads as warn; a critical meter's keeps its level.
        self.assertEqual(_headline(_doc(claude=claude)), _said("Claude 5h reaches its limit around 11:56 at this pace",
                                                               "Before its 13:05 reset.", "warn"))
        self.assertEqual(_headline(_codex(_codex_5h(96))), _said("Codex 5h reaches its limit around 10:29 at this pace",
                                                                 "Before its 13:05 reset.", "critical"))

    def test_3_critical_the_fullest(self):
        # Neither has a forecast: one has no start, the other no reset time.
        doc = _doc(claude=_section([_win("five_hour", "5h", 96, "2026-11-29T13:05:00Z", None)]),
                   codex=_section([_codex_5h(97.5, None)]))
        self.assertEqual(_headline(doc), _said("Codex 5h at 98%", "No reset time reported.", "critical"))
        del doc["providers"]["codex"]
        self.assertEqual(_headline(doc), _said("Claude 5h at 96%", "It resets 13:05.", "critical"))

    def test_4_provider_in_error(self):
        lg = {"taken_at": "2026-11-29T09:00:00Z", "data_as_of": "2026-11-29T09:00:00Z",
              "windows": [_win("weekly_all", "weekly", 48, "2026-12-03T18:00:00Z", 10080)]}
        self.assertEqual(_headline(_doc(claude=_signed_out(lg))),
                         _said("Signed out of Claude Code", "Showing the reading from 09:00.", "warn"))
        lg["data_as_of"] = "2026-11-28T09:00:00Z"
        self.assertEqual(_headline(_doc(claude=_signed_out(lg)))["detail"],
                         "Showing the reading from Sat 28 Nov 09:00.")
        self.assertEqual(_headline(_doc(claude=_signed_out(), codex=_section([_codex_5h(30)]))),
                         _said("Signed out of Claude Code", "", "warn"))

    def test_4_what_is_wrong_and_no_more(self):
        # The provider's card shows its whole message just below, so the headline leaves out the remedy and the cause in
        # brackets. It names the provider once, in front only when the text doesn't.
        cases = [
            ("codex", codex_provider._NO_BINARY.message, "No Codex found"),
            ("codex", codex_provider._usage_unavailable("error sending request. 2 tries").message,
             "Codex usage is unavailable"),
            ("codex", codex_provider._NO_ANSWER.message, "Codex didn't answer"),
            ("codex", codex_provider._SIGN_IN_AGAIN.message, "Sign in to Codex again"),
            ("codex", codex_provider._UPDATE.message, "Update Codex: this version doesn't report usage limits"),
            ("claude", "Update Claude Code to 2.1.329 or newer.", "Update Claude Code to 2.1.329 or newer"),
            ("claude", claude_parse.NO_SIGN_IN_LIMITS.message, "Claude: Plan limits aren't available for this sign-in"),
        ]
        for provider, message, text in cases:
            with self.subTest(message=message):
                view = _view(_doc(**{provider: _section([], ok=False, message=message)}))
                self.assertEqual(view["headline"]["text"], text)
                self.assertEqual(view["providers"][0]["message"], message)

    def test_5_item_expiring_within_24h(self):
        credit = _credit("c", None, to_iso(NOW + timedelta(hours=23)))
        doc = _codex(_codex_5h(30), credits=[credit], credits_available=1)
        self.assertEqual(_headline(doc), _said("Codex reset credit expires in 23 h", "", "warn"))
        doc["offers"] = [_offer(expires_at=to_iso(NOW + timedelta(hours=48)))]   # the badge's own text for two
        self.assertEqual(_headline(doc)["text"], "2 credits and offers expire within 3 days; the next in 23 h")
        later = _codex(_codex_5h(30), credits=[_credit("c", None, to_iso(NOW + timedelta(hours=30)))],
                       credits_available=1)
        self.assertIsNotNone(_view(later)["badge"])   # within 72 h, but not within 24 h
        self.assertEqual(_headline(later)["text"], "Everything lasts until its reset")

    def test_6_waiting(self):
        doc = {"providers": {"claude": None, "codex": None}, "offers": []}
        self.assertEqual(_headline(doc), _said("Waiting for the first reading"))
        # Only while every provider waits. With one of them read, the other's windows aren't known to last.
        doc["providers"]["codex"] = _section([_codex_5h(30)])
        self.assertEqual(_headline(doc), _said("Nothing needs attention"))

    def test_7_everything_lasts(self):
        doc = _doc(claude=_section([_win("five_hour", "5h", 30, "2026-11-29T13:05:00Z", 300)]),
                   codex=_section([_codex_5h(0), _win("codex:10080", "weekly", 9, "2026-12-05T19:00:00Z", 10080),
                                   _win("gpt-x:300", "5h", 20, "2026-11-29T13:05:00Z", 300, label="GPT-X · 5-hour")]))
        self.assertEqual(_headline(doc), _said("Everything lasts until its reset",
                                               "At this pace no window reaches its limit."))

    def test_7_everything_is_every_window(self):
        # A per-model window off the glance carries no forecast. Still, unless it is unused or known to last until its
        # reset at this pace, not everything lasts.
        def doc(used, resets_at):
            return _doc(codex=_section([_win("codex:10080", "weekly", 9, "2026-12-05T19:00:00Z", 10080),
                                        _win("gpt-x:300", "5h", used, resets_at, 300, label="GPT-X · 5-hour")]))
        lasts, other = "Everything lasts until its reset", "Nothing needs attention"
        for used, resets_at, text in ((40, "2026-11-29T13:05:00Z", lasts),     # after 139 of its 300 minutes
                                      (50, "2026-11-29T13:05:00Z", other),     # full around 12:43
                                      (5, "2026-11-29T15:14:00Z", other),      # after 10 minutes: too early to tell
                                      (0, "2026-11-29T15:24:00Z", lasts),      # an idle Codex window, at every read
                                      (5, None, other),
                                      (79, "2026-11-29T10:24:00Z", lasts)):    # ended
            with self.subTest(used=used, resets_at=resets_at):
                view = _view(doc(used, resets_at))
                gpt_x = _meters(view)[1]
                self.assertEqual((gpt_x["glance"], gpt_x["forecast_text"], gpt_x["lasts"]), (False, None, False))
                self.assertEqual(view["headline"]["text"], text)
        # Without thresholds even a full one stays off the glance.
        self.assertEqual(build_view(doc(100, "2026-11-29T13:05:00Z"), (), NOW, UTC)["headline"]["text"], other)

    def test_8_otherwise(self):
        self.assertEqual(_headline(_codex(_codex_5h(20, "2026-11-29T15:14:00Z"))),   # too early to tell
                         _said("Nothing needs attention"))
        self.assertEqual(_headline(_codex(_codex_5h(30, None))), _said("Nothing needs attention"))   # no reset time
        self.assertEqual(_headline(_codex()), _said("Nothing needs attention"))                       # no meters
        self.assertEqual(_headline({"providers": {}, "offers": []}), _said("Nothing needs attention"))

    def test_precedence(self):
        forecast, critical = _section([_codex_5h(82)]), _section([_codex_5h(96, minutes=None)])
        soon = [_offer(expires_at=to_iso(NOW + timedelta(hours=5)))]
        cases = [
            ("1 before 2", _doc(claude=_section([_win("five_hour", "5h", 100, "2026-11-29T13:05:00Z", 300)]),
                                codex=forecast), "Claude 5h limit reached"),
            ("2 before 3", _doc(claude=_section([_win("five_hour", "5h", 99, None, 300)]), codex=forecast),
             "Codex 5h reaches its limit around 10:54 at this pace"),
            ("3 before 4", _doc(claude=_signed_out(), codex=critical), "Codex 5h at 96%"),
            ("4 before 5", _doc(claude=_signed_out(), offers=soon), "Signed out of Claude Code"),
            ("5 before 6", {"providers": {"claude": None, "codex": None}, "offers": soon},
             "Claude: Free full reset expires in 5 h"),
        ]
        for name, doc, text in cases:
            with self.subTest(name):
                self.assertEqual(_headline(doc)["text"], text)

    def test_stale_or_ended_meters_never_read_as_a_limit(self):
        # A stale 100 % reading (rules 1 and 3 would take it if it counted) leaves the error to speak.
        lg = {"taken_at": "2026-11-29T09:00:00Z", "data_as_of": "2026-11-29T09:00:00Z",
              "windows": [_win("five_hour", "5h", 100, "2026-11-29T13:05:00Z", 300)]}
        self.assertEqual(_headline(_doc(claude=_signed_out(lg)))["text"], "Signed out of Claude Code")
        # So does a window whose reset has passed, full or critical: the next one has begun unread.
        weekly = _win("codex:10080", "weekly", 9, "2026-12-05T19:00:00Z", 10080)
        for used in (100, 97):
            with self.subTest(used=used):
                ended = _codex_5h(used, "2026-11-29T10:00:00Z")
                self.assertEqual(_headline(_codex(ended, weekly))["text"], "Everything lasts until its reset")
                self.assertEqual(_headline(_codex(ended))["text"], "Nothing needs attention")


class CodexCreditsTextTest(unittest.TestCase):
    """The Codex card's extra_text, when it has no extra-usage line: its reset credits."""

    DEC_1 = "2026-12-01T19:30:00Z"   # 2 d 9 h 6 min after NOW

    def extra(self, doc):
        return {p["id"]: p["extra_text"] for p in _view(doc)["providers"]}

    def codex_text(self, credits, credits_available, **kw):
        return self.extra(_codex(_codex_5h(30), credits=credits, credits_available=credits_available, **kw))["codex"]

    def test_count_and_the_next_expiry(self):
        credits = [_credit("b", None, "2026-12-20T20:30:00Z"), _credit("a", None, self.DEC_1)]
        self.assertEqual(self.codex_text(credits, 2), "2 reset credits · the next expires in 2 d 9 h")
        self.assertEqual(self.codex_text([_credit("a", None, None)], 1), "1 reset credit")

    def test_the_count_is_the_summarys(self):
        # The service's own count when known; else the credits listed, without the used or expired ones.
        self.assertEqual(self.codex_text([_credit("a", None, self.DEC_1)], 3),
                         "3 reset credits · the next expires in 2 d 9 h")
        listed = [_credit("a", None, self.DEC_1), _credit("b", None, None),
                  _credit("u", None, self.DEC_1, status="used"), _credit("x", None, "2026-11-29T10:00:00Z")]
        self.assertEqual(self.codex_text(listed, None), "2 reset credits · the next expires in 2 d 9 h")

    def test_none_without_credits(self):
        self.assertIsNone(self.codex_text(None, None))
        self.assertIsNone(self.codex_text([_credit("a", None, self.DEC_1)], 0))
        self.assertIsNone(self.codex_text([_credit("x", None, "2026-11-29T10:00:00Z")], None))
        self.assertIsNone(self.extra({"providers": {"codex": None}, "offers": []})["codex"])   # waiting

    def test_only_codex_and_only_without_an_extra_usage_line(self):
        credits = [_credit("a", None, self.DEC_1)]
        self.assertEqual(self.codex_text(credits, 1, extra={"extra_usage": {"enabled": True}}), "Extra usage: on")
        doc = _doc(claude=_section([]), codex=_section([], credits=credits, credits_available=1))
        self.assertEqual(self.extra(doc), {"claude": None, "codex": "1 reset credit · the next expires in 2 d 9 h"})


if __name__ == "__main__":
    unittest.main()
