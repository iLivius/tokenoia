"""The dashboard's prefs: the defaults, what reading forgives, and the atomic private write."""
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tokenoia.dashboard.prefs import LOOKS, THEMES, Prefs, load, prefs_path, save


class PrefsTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {"HOME": str(self.dir), "XDG_CONFIG_HOME": str(self.dir / "config")}
        self.path = self.dir / "config" / "tokenoia" / "dashboard.json"

    def write(self, text: str):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(text, encoding="utf-8")

    def load_quietly(self) -> Prefs:
        with self.assertNoLogs("tokenoia.dashboard.prefs"):
            return load(self.env)

    def load_with_warning(self) -> tuple[Prefs, str]:
        with self.assertLogs("tokenoia.dashboard.prefs", "WARNING") as logs:
            prefs = load(self.env)
        self.assertEqual(len(logs.output), 1)
        return prefs, logs.output[0]

    def test_the_widgets_defaults(self):
        self.assertEqual(Prefs(), Prefs("cockpit", "system", 40))
        self.assertEqual(LOOKS, ("cockpit", "bars"))
        self.assertEqual(THEMES, ("system", "light", "dark", "transparent"))

    def test_the_path(self):
        self.assertEqual(prefs_path(self.env), self.path)
        self.assertEqual(prefs_path({"HOME": str(self.dir)}), self.dir / ".config" / "tokenoia" / "dashboard.json")

    def test_a_missing_file_gives_the_defaults(self):
        self.assertEqual(self.load_quietly(), Prefs())

    def test_a_round_trip(self):
        for prefs in (Prefs("bars", "transparent", 0), Prefs("cockpit", "dark", 90), Prefs("bars", "light", 55)):
            with self.subTest(prefs=prefs):
                self.assertTrue(save(self.env, prefs))
                self.assertEqual(self.load_quietly(), prefs)

    def test_the_file(self):
        self.assertTrue(save(self.env, Prefs("bars", "dark", 10)))
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")),
                         {"look": "bars", "theme": "dark", "transparency": 10})
        self.assertTrue(self.path.read_text(encoding="utf-8").endswith("}\n"))
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.assertEqual(os.listdir(self.path.parent), ["dashboard.json"])   # no temporary file left

    def test_saving_replaces_the_file_and_drops_unknown_keys(self):
        self.write('{"look": "bars", "extra": [1, 2]}')
        os.chmod(self.path, 0o644)
        self.assertTrue(save(self.env, Prefs(theme="light")))
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")),
                         {"look": "cockpit", "theme": "light", "transparency": 40})
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_a_stale_temporary_file_is_replaced(self):
        self.path.parent.mkdir(parents=True)
        stale = self.path.with_name(f".dashboard.json.{os.getpid()}.tmp")
        stale.write_text("left by a crash")
        os.chmod(stale, 0o644)
        self.assertTrue(save(self.env, Prefs()))
        self.assertFalse(stale.exists())
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_an_unknown_key_is_dropped_quietly(self):
        self.write('{"look": "bars", "colour": "red", "theme": "dark"}')
        self.assertEqual(self.load_quietly(), Prefs("bars", "dark", 40))

    def test_a_missing_key_takes_its_default(self):
        self.write('{"transparency": 70}')
        self.assertEqual(self.load_quietly(), Prefs("cockpit", "system", 70))

    def test_an_invalid_value_resets_its_key_only(self):
        self.write('{"look": "tiles", "theme": "dark", "transparency": 20}')
        prefs, line = self.load_with_warning()
        self.assertEqual(prefs, Prefs("cockpit", "dark", 20))
        self.assertIn("look", line)
        self.assertNotIn("tiles", line)   # the file's text stays out of the log

    def test_values_of_the_wrong_type(self):
        cases = {'{"look": 1}': Prefs(), '{"theme": null}': Prefs(), '{"transparency": "40"}': Prefs(),
                 '{"transparency": 12.5}': Prefs(), '{"transparency": true}': Prefs(),
                 '{"look": ["bars"], "theme": "light"}': Prefs(theme="light")}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.write(text)
                self.assertEqual(self.load_with_warning()[0], expected)

    def test_every_invalid_key_in_one_warning(self):
        self.write('{"look": "x", "theme": "y", "transparency": "z"}')
        prefs, line = self.load_with_warning()
        self.assertEqual(prefs, Prefs())
        self.assertEqual(line, "WARNING:tokenoia.dashboard.prefs:The dashboard's settings hold invalid values, so "
                               "these use their defaults: look, theme, transparency")

    def test_transparency_is_clamped(self):
        for value, expected in ((-5, 0), (0, 0), (90, 90), (91, 90), (1000, 90)):
            with self.subTest(value=value):
                self.write(json.dumps({"transparency": value}))
                self.assertEqual(self.load_quietly().transparency, expected)

    def test_text_that_isnt_json_gives_the_defaults(self):
        self.write('{"look": "bars",')
        prefs, line = self.load_with_warning()
        self.assertEqual(prefs, Prefs())
        self.assertIn("JSONDecodeError", line)
        self.assertNotIn(str(self.dir), line)

    def test_bytes_that_arent_utf8_give_the_defaults(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b'{"look": "\xff"}')
        self.assertEqual(self.load_with_warning()[0], Prefs())

    def test_json_that_isnt_an_object_gives_the_defaults(self):
        for text, kind in (('["bars"]', "list"), ('"bars"', "str"), ("40", "int"), ("null", "NoneType")):
            with self.subTest(text=text):
                self.write(text)
                prefs, line = self.load_with_warning()
                self.assertEqual(prefs, Prefs())
                self.assertIn(kind, line)

    def test_an_unreadable_file_gives_the_defaults(self):
        self.path.mkdir(parents=True)   # a folder where the file should be
        prefs, line = self.load_with_warning()
        self.assertEqual(prefs, Prefs())
        self.assertIn("IsADirectoryError", line)
        self.assertNotIn(str(self.dir), line)

    def test_a_failed_save_is_logged_and_returns_false(self):
        (self.dir / "config").write_text("a file where the folder should be")
        with self.assertLogs("tokenoia.dashboard.prefs", "WARNING") as logs:
            self.assertFalse(save(self.env, Prefs()))
        self.assertEqual(logs.output, ["WARNING:tokenoia.dashboard.prefs:"
                                       "The dashboard's settings can't be saved (NotADirectoryError)"])

    def test_a_failed_replace_leaves_the_old_file_and_no_temporary_one(self):
        self.assertTrue(save(self.env, Prefs("bars")))
        with mock.patch("tokenoia.dashboard.prefs.os.replace", side_effect=OSError("disk full")):
            with self.assertLogs("tokenoia.dashboard.prefs", "WARNING"):
                self.assertFalse(save(self.env, Prefs("cockpit", "dark")))
        self.assertEqual(self.load_quietly(), Prefs("bars"))
        self.assertEqual(os.listdir(self.path.parent), ["dashboard.json"])


if __name__ == "__main__":
    unittest.main()
