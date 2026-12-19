import unittest
from datetime import UTC, datetime

from tests.test_view import NOW, T, _codex, _doc, _offer, _section, _win
from tokenoia.tray_view import REFRESH_ID, SETTINGS_ID, SIZES, label, menu_label, pixmap, status, tray_content
from tokenoia.view import build_view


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

    def test_menu_label_keeps_underscores(self):
        self.assertEqual(menu_label("max_tokens"), "max__tokens")
        self.assertIsInstance(REFRESH_ID, int)

    def test_settings_item_has_its_own_id_after_refresh(self):
        self.assertGreater(SETTINGS_ID, REFRESH_ID)
        self.assertEqual(menu_label("Settings…"), "Settings…")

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


if __name__ == "__main__":
    unittest.main()
