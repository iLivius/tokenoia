import html
import itertools
import json
import re
import unittest
from datetime import UTC, datetime, timedelta

from tests.test_view import NOW, T, _codex, _doc, _offer, _section, _win
from tokenoia.providers.codex_provider import _NO_BINARY as NO_CODEX
from tokenoia.tray_view import (REFRESH_ID, SETTINGS_ID, SIZES, RefreshRow, empty_tray_doc, label, menu_label,
                                pixmap, refresh_row, status, tray_content, tray_doc)
from tokenoia.view import build_view

# Texts with "_" at the start, at the end, in runs of two and three, several apart, and none; then every text of up to
# 8 characters made of "_" and "a".
UNDERSCORED_TEXTS = ("_free reset", "free reset_", "free__reset", "free___reset", "free_reset_bonus", "a_b__c___d_",
                     "__init__", "_", "__", "___", "_ _", "Claude 5h 34 %",
                     *("".join(chars) for n in range(9) for chars in itertools.product("_a", repeat=n)))


def gnome_shows(dbus_label):
    """What GNOME Shell's AppIndicator extension shows for a dbusmenu label: _updateLabel in its dbusMenu.js runs
    label.replace(/_([^_])/, '$1'), with no g flag, which removes only the first "_" before a character other than
    "_"."""
    return re.sub(r"_([^_])", r"\1", dbus_label, count=1)


def kde_shows(dbus_label):
    """What KDE's host shows for a dbusmenu label (swapMnemonicChar in libdbusmenuqt): "__" shows as "_", and a single
    "_" marks the mnemonic and doesn't show."""
    return re.sub(r"_(_?)", r"\1", dbus_label)


def _view(doc):
    return build_view(doc, T, NOW, UTC)


def _claude(*windows, **kw):
    return _section(list(windows), **kw)


CLAUDE_5H = ("five_hour", "5h", 82, "2026-11-29T13:05:00Z", 300)
CODEX_5H = ("codex:300", "5h", 22, "2026-11-29T13:05:00Z", 300)


class TrayViewTest(unittest.TestCase):
    def test_label_two_providers(self):
        view = _view(_doc(claude=_claude(_win(*CLAUDE_5H)), codex=_section([_win(*CODEX_5H)])))
        self.assertEqual(label(view), "C 82% · X 22%")

    def test_label_error_and_one_provider(self):
        err = _section([], ok=False, message="Signed out")
        view = _view(_doc(claude=err, codex=_section([_win(*CODEX_5H)])))
        self.assertEqual(label(view), "C – · X 22%")
        self.assertEqual(label(_view(_codex(_win(*CODEX_5H)))), "X 22%")

    def test_label_uses_fullest_glance(self):
        view = _view(_doc(claude=_claude(
            _win("weekly_all", "weekly", 12, "2026-12-03T18:00:00Z", 10080),
            _win("weekly_scoped:fable", "model-weekly", 85, "2026-12-03T18:00:00Z", 10080, label="Weekly · Fable"))))
        self.assertEqual(label(view), "C 85%")

    def test_label_and_rows_round_alike(self):
        view = _view(_doc(claude=_claude(_win("five_hour", "5h", 82.5, "2026-11-29T13:05:00Z", 300))))
        self.assertEqual(label(view), "C 83%")
        self.assertEqual(tray_content(view, False, "auto").rows, ("Claude 5h 83% · resets 13:05",))

    def test_label_over_100(self):
        view = _view(_codex(_win("codex:300", "5h", 104, "2026-11-29T13:05:00Z", 300)))
        self.assertEqual(label(view), "X 104%")

    def test_stale_meters_are_ignored(self):
        last_good = {"taken_at": "2026-11-29T09:00:00Z", "data_as_of": "2026-11-29T09:00:00Z",
                     "windows": [_win(*CLAUDE_5H)]}
        view = _view(_doc(claude=_section([], ok=False, message="Signed out", last_good=last_good)))
        self.assertEqual(label(view), "C –")
        self.assertEqual(tray_content(view, False, "auto").pixmaps[0][2],
                         pixmap(16, [(0.0, "normal")]))

    def test_status_selection(self):
        attention = _view(_codex(_win("codex:300", "5h", 100, "2026-11-29T13:05:00Z", 300)))
        quiet = _view(_codex(_win(*CODEX_5H)))
        self.assertTrue(attention["attention"])
        self.assertFalse(quiet["attention"])
        self.assertEqual(status(attention, False, "auto"), "NeedsAttention")
        self.assertEqual(status(quiet, True, "auto"), "Passive")
        self.assertEqual(status(quiet, True, "always"), "Active")
        self.assertEqual(status(quiet, False, "auto"), "Active")

    def test_tooltip_escapes_markup(self):
        view = _view(_doc(codex=_section([_win(*CODEX_5H)]), offers=[_offer(title="<b>R&D</b>", provider="codex")]))
        content = tray_content(view, False, "auto")
        self.assertEqual(content.tooltip_title, "Tokenoia")
        self.assertIn("&lt;b&gt;R&amp;D&lt;/b&gt;", content.tooltip_html)
        self.assertNotIn("<b>", content.tooltip_html)
        self.assertEqual(content.tooltip_html, "<br>".join(
            line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") for line in view["summary"]))
        self.assertEqual(content.rows, tuple(view["summary"]))

    def test_a_problem_row_is_its_first_sentence(self):
        # A menu row doesn't wrap, so the menu shows a provider's problem up to its first sentence; the tooltip keeps
        # the whole message. A full stop inside parentheses, in a quoted error, isn't the end of the sentence.
        no_binary = ("No Codex found; if you don't use it, set enabled = false (no #) under [codex]. If you do, point "
                     "binary (no #) under [codex] in config.toml at your copy.")
        cases = ((no_binary, "Codex: No Codex found; if you don't use it, set enabled = false (no #) under [codex]."),
                 ("Codex usage is unavailable (bad gateway. try later). Tokenoia will keep retrying; run tokenoia "
                  "status for details.", "Codex: Codex usage is unavailable (bad gateway. try later)."),
                 ("Update Codex to 0.71.0 or newer.", "Codex: Update Codex to 0.71.0 or newer."),
                 ("Sign in to Codex again (HTTP 401).", "Codex: Sign in to Codex again (HTTP 401)."),
                 # A "(" that never closes: no full stop is outside it, so the row is the whole message.
                 ("Codex usage is unavailable (bad (gateway. Retry.",
                  "Codex: Codex usage is unavailable (bad (gateway. Retry."))
        for message, row in cases:
            with self.subTest(message=message):
                view = _view(_doc(claude=_claude(_win(*CLAUDE_5H)), codex=_section([], ok=False, message=message),
                                  offers=[_offer(title="Free reset. Use it soon", expires_at=None, provider="codex")]))
                content = tray_content(view, False, "auto")
                self.assertIn(f"Codex: {message}", view["summary"])
                self.assertEqual(content.rows, tuple(row if line == f"Codex: {message}" else line
                                                     for line in view["summary"]))
                self.assertIn("Codex: Free reset. Use it soon", content.rows)   # an offer is no problem
                self.assertIn(html.escape(f"Codex: {message}"), content.tooltip_html)

    def test_the_codex_row_says_how_to_switch_codex_off(self):
        # Codex not found is what a Claude-only user sees for as long as Codex stays on, and GNOME shows no tooltip: the
        # row itself, short enough for a menu, says how to switch Codex off, and that the line's "#" must go.
        view = _view(_doc(claude=_claude(_win(*CLAUDE_5H)), codex=_section([], ok=False, message=NO_CODEX.message)))
        row = next(r for r in tray_content(view, False, "auto").rows if r.startswith("Codex: "))
        self.assertIn("set enabled = false (no #) under [codex]", row)
        self.assertLessEqual(len(row), 85)
        self.assertEqual(NO_CODEX.code, "no-binary")

    def test_menu_label_keeps_underscores(self):
        self.assertEqual(menu_label("max_tokens"), "max__tokens")
        self.assertIsInstance(REFRESH_ID, int)
        for text in UNDERSCORED_TEXTS:   # KDE's host, as any other but GNOME's extension, shows every text exactly
            with self.subTest(text=text):
                self.assertEqual(kde_shows(menu_label(text)), text)

    def test_menu_label_for_gnome_shows_the_text_exactly(self):
        # Only the "_" that GNOME's extension removes is doubled; a text with no such "_" goes as it is.
        self.assertEqual(menu_label("free_reset_bonus", gnome=True), "free__reset_bonus")
        self.assertEqual(menu_label("free__reset", gnome=True), "free___reset")
        self.assertEqual(menu_label("free reset_", gnome=True), "free reset_")
        self.assertEqual(menu_label("Claude 5h 34 %", gnome=True), "Claude 5h 34 %")
        for text in UNDERSCORED_TEXTS:
            with self.subTest(text=text):
                self.assertEqual(gnome_shows(menu_label(text, gnome=True)), text)

    def test_settings_item_has_its_own_id_after_refresh(self):
        self.assertGreater(SETTINGS_ID, REFRESH_ID)
        self.assertEqual(menu_label("Settings…"), "Settings…")

    def test_refresh_row_says_the_wait_in_whole_minutes_rounded_up(self):
        self.assertEqual(refresh_row(timedelta(0)), RefreshRow("Refresh", True))
        for wait, minutes in ((timedelta(microseconds=1), 1), (timedelta(seconds=59), 1), (timedelta(minutes=1), 1),
                              (timedelta(seconds=61), 2), (timedelta(minutes=2), 2), (timedelta(minutes=15), 15),
                              (timedelta(minutes=29, seconds=1), 30)):
            with self.subTest(wait=wait):
                self.assertEqual(refresh_row(wait), RefreshRow(f"Refresh in {minutes} min", False))
        # The label goes out as it is, with no "_" that a host would take for a mnemonic marker (menu_label).
        self.assertNotIn("_", refresh_row(timedelta(minutes=2)).label)

    def test_tray_content_carries_the_refresh_row(self):
        view = _view(_codex(_win(*CODEX_5H)))
        self.assertEqual(tray_content(view, False, "auto").refresh, RefreshRow())
        waiting = refresh_row(timedelta(minutes=2))
        self.assertEqual(tray_content(view, False, "auto", waiting).refresh, waiting)

    def test_pixmap_bytes(self):
        data = pixmap(22, [(34.0, "normal"), (22.0, "normal")])
        self.assertEqual(len(data), 22 * 22 * 4)
        self.assertEqual(data[0:4], bytes(4))

        def px(x, y):
            return data[(y * 22 + x) * 4:(y * 22 + x) * 4 + 4]
        # two bars, width 7, gap 4: x 2..8 and 13..19; top 1, height 20 -> rows 1..20
        self.assertEqual(px(2, 20), bytes([0xff, 0x3d, 0xae, 0xe9]))
        self.assertEqual(px(2, 1), bytes([0x80, 0x80, 0x80, 0x80]))
        self.assertEqual(px(13, 20), bytes([0xff, 0x3d, 0xae, 0xe9]))
        self.assertEqual(px(13, 1), bytes([0x80, 0x80, 0x80, 0x80]))
        self.assertEqual(px(10, 10), bytes(4))
        track, fill, clear = bytes([0x80, 0x80, 0x80, 0x80]), bytes([0xff, 0x3d, 0xae, 0xe9]), bytes(4)
        # exact edges: left bar x 2..8, gap x 9..12, right bar x 13..19 (the Phase 0 icon)
        self.assertEqual([px(x, 20) for x in (1, 2, 8, 9)], [clear, fill, fill, clear])
        self.assertEqual([px(x, 20) for x in (12, 13, 19, 20)], [clear, fill, fill, clear])
        self.assertEqual([px(x, 20) for x in range(9, 13)], [clear] * 4)
        self.assertEqual([px(2, y) for y in (0, 1, 20, 21)], [clear, track, fill, clear])
        # 34 % of 20 rows = 7 filled rows: 14..20
        self.assertEqual(px(2, 14), bytes([0xff, 0x3d, 0xae, 0xe9]))
        self.assertEqual(px(2, 13), bytes([0x80, 0x80, 0x80, 0x80]))

    def test_pixmap_levels_clamp_and_single_bar(self):
        warn = pixmap(22, [(150.0, "warn"), (-5.0, "critical")])
        self.assertEqual(warn[(20 * 22 + 2) * 4:(20 * 22 + 2) * 4 + 4], bytes([0xff, 0xf0, 0xa0, 0x20]))
        self.assertEqual(warn[(1 * 22 + 2) * 4:(1 * 22 + 2) * 4 + 4], bytes([0xff, 0xf0, 0xa0, 0x20]))
        self.assertEqual(warn[(20 * 22 + 13) * 4:(20 * 22 + 13) * 4 + 4], bytes([0x80, 0x80, 0x80, 0x80]))
        single = pixmap(22, [(100.0, "critical")])
        row = [single[(10 * 22 + x) * 4] for x in range(22)]
        filled = [x for x, a in enumerate(row) if a]
        self.assertEqual(filled, list(range(filled[0], filled[-1] + 1)))
        self.assertGreater(len(filled), 7)
        self.assertEqual(filled[0] + filled[-1], 21)

    def test_pixmaps_at_every_size(self):
        view = _view(_doc(claude=_claude(_win(*CLAUDE_5H)), codex=_section([_win(*CODEX_5H)])))
        content = tray_content(view, False, "auto")
        self.assertEqual([p[:2] for p in content.pixmaps], [(s, s) for s in SIZES])
        for w, h, data in content.pixmaps:
            self.assertEqual(len(data), w * h * 4)
        self.assertEqual(content.label, "C 82% · X 22%")
        self.assertEqual(content.status, "NeedsAttention")  # 82 % early in the window forecasts a limit


class ExtensionDocTest(unittest.TestCase):
    """The tray document that Tokenoia's GNOME Shell extension shows (GetTray, TrayChanged)."""

    def test_the_dials_are_the_panel_widgets(self):
        # Per provider its letter and a dial per window shown at a glance, in the widget's order and rounding. The
        # Fable window, below the first threshold, isn't one of them.
        weekly = "2026-12-03T18:00:00Z"
        claude = _claude(_win("weekly_all", "weekly", 12.5, weekly, 10080), _win(*CLAUDE_5H),
                         _win("weekly_scoped:fable", "model-weekly", 40, weekly, 10080, label="Weekly · Fable"))
        view = _view(_doc(claude=claude, codex=_section([_win("codex:300", "5h", 96, None, 300)]),
                          offers=[_offer(expires_at="2026-12-01T10:00:00Z", provider="codex"),
                                  _offer(oid="o2", expires_at="2026-12-10T10:00:00Z", provider="claude")]))
        self.assertEqual(tray_doc(view, NOW)["providers"], [
            {"letter": "C", "badge": False, "dials": [   # its offer lasts longer than 3 days
                {"used": 82, "pace": 46, "level": "warn", "stale": False},       # 139 of the window's 300 minutes
                {"used": 13, "pace": 38, "level": "normal", "stale": False}]},   # 64.4 of its 168 hours
            {"letter": "X", "badge": True, "dials": [                            # an offer ends within 3 days
                {"used": 96, "pace": None, "level": "critical", "stale": False}]}])   # no reset time reported

    def test_a_dial_moves_with_the_time_by_whole_percents(self):
        # The document is compared at every tick, and TrayChanged goes out when it changed.
        view = _view(_codex(_win(*CODEX_5H)))
        self.assertEqual(tray_doc(view, NOW + timedelta(seconds=20)), tray_doc(view, NOW))
        [provider] = tray_doc(view, NOW + timedelta(minutes=3))["providers"]
        self.assertEqual(provider["dials"], [{"used": 22, "pace": 47, "level": "normal", "stale": False}])

    def test_the_doc_matches_the_tray_item(self):
        view = _view(_doc(claude=_claude(_win(*CLAUDE_5H)), codex=_section([_win(*CODEX_5H)]),
                          offers=[_offer(title="Free_reset", provider="codex")]))
        waiting = refresh_row(timedelta(minutes=2))
        doc = tray_doc(view, NOW, waiting)
        content = tray_content(view, False, "auto", waiting)
        self.assertEqual(json.loads(json.dumps(doc)), doc)   # JSON as it is
        self.assertEqual(set(doc), {"label", "providers", "rows", "refresh"})
        self.assertEqual(doc["label"], content.label)
        self.assertEqual(doc["label"], "C 82% · X 22%")
        self.assertEqual(doc["rows"], list(content.rows))   # as written: the extension's menu shows text as it is
        self.assertTrue(any("Free_reset" in row for row in doc["rows"]))
        self.assertEqual(doc["refresh"], {"label": "Refresh in 2 min", "enabled": False})
        self.assertEqual(tray_doc(view, NOW)["refresh"], {"label": "Refresh", "enabled": True})

    def test_a_problem_shows_in_the_doc_as_in_the_tray(self):
        # The last good reading stays, as stale dials without a level; without one there is no dial.
        last_good = {"taken_at": "2026-11-29T09:00:00Z", "data_as_of": "2026-11-29T09:00:00Z",
                     "windows": [_win(*CLAUDE_5H)]}
        for saved, dials in ((last_good, [{"used": 82, "pace": 46, "level": "normal", "stale": True}]), (None, [])):
            with self.subTest(saved=saved is not None):
                err = _section([], ok=False, message="Signed out. Run tokenoia login claude.", last_good=saved)
                view = _view(_doc(claude=err, codex=_section([_win(*CODEX_5H)])))
                doc = tray_doc(view, NOW)
                self.assertEqual(doc["label"], "C – · X 22%")
                self.assertEqual(doc["rows"], list(tray_content(view, False, "auto").rows))
                self.assertEqual([p["dials"] for p in doc["providers"]],
                                 [dials, [{"used": 22, "pace": 46, "level": "normal", "stale": False}]])

    def test_the_empty_doc(self):
        self.assertEqual(empty_tray_doc(), {"label": "", "providers": [], "rows": [],
                                            "refresh": {"label": "Refresh", "enabled": True}})
        self.assertIsNot(empty_tray_doc(), empty_tray_doc())

    def test_the_tray_item_steps_aside_for_the_extension(self):
        attention = _view(_codex(_win("codex:300", "5h", 100, "2026-11-29T13:05:00Z", 300)))
        quiet = _view(_codex(_win(*CODEX_5H)))
        # With "auto", the extension's dials take the tray item's place, attention or not; "always" keeps both.
        for view in (attention, quiet):
            self.assertEqual(status(view, False, "auto", True), "Passive")
            self.assertEqual(status(view, True, "auto", True), "Passive")
        self.assertEqual(status(attention, False, "always", True), "NeedsAttention")
        self.assertEqual(status(quiet, False, "always", True), "Active")
        self.assertEqual(status(quiet, False, "auto", False), "Active")
        self.assertEqual(tray_content(attention, False, "auto", extension=True).status, "Passive")
        self.assertEqual(tray_content(attention, False, "auto").status, "NeedsAttention")


if __name__ == "__main__":
    unittest.main()
