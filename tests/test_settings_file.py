import stat
import tempfile
import unittest
from pathlib import Path

from tokenoia.config import _KEYS, Config, load_config
from tokenoia.settings_file import HEADER, TEMPLATE, ensure_settings, open_settings


class OpenSettingsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp))
        self.path = self.tmp / "tokenoia" / "config.toml"
        self.launched = []

    def launch(self, uri, token):
        self.launched.append((uri, token))

    def test_missing_file_is_made_from_the_template_and_opened(self):
        open_settings(self.path, "kwin-7", self.launch)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        text = self.path.read_text()
        self.assertEqual(text.splitlines()[0], HEADER)
        self.assertTrue(HEADER.startswith("# Tokenoia settings. Uncomment a line to change it, then restart "
                                          "Tokenoia: systemctl --user restart tokenoia"))
        for table, key, _, _ in _KEYS:
            if key == "redeem_enabled":   # off until Phase 3, so the template does not invite switching it on
                continue
            self.assertRegex(text, rf"(?m)^# {key} = ", f"{table}.{key}")
        self.assertNotIn("redeem_enabled", text)
        for table in ("claude", "codex", "tray"):   # live, so a key uncommented under one lands in its table
            self.assertRegex(text, rf"(?m)^\[{table}\]$")
        self.assertEqual(self.launched, [(self.path.as_uri(), "kwin-7")])

    def test_the_template_as_made_gives_the_defaults(self):
        open_settings(self.path, None, self.launch)
        self.assertEqual(load_config(self.path), Config())

    def test_the_docs_show_the_template(self):
        page = (Path(__file__).resolve().parents[1] / "docs" / "configuration.md").read_text()
        block = page.split("## The whole file", 1)[1].split("```toml\n", 1)[1].split("```", 1)[0]
        self.assertEqual(block.strip("\n"), TEMPLATE[len(HEADER):].strip("\n"))

    def test_one_uncommented_line_changes_only_its_own_table(self):
        open_settings(self.path, None, self.launch)
        lines = self.path.read_text().splitlines()
        codex = lines.index("[codex]")
        at = next(i for i in range(codex, len(lines)) if lines[i].startswith("# enabled = "))
        lines[at] = "enabled = false"
        self.path.write_text("\n".join(lines))
        config = load_config(self.path)
        self.assertEqual(config, Config(codex_enabled=False))

    def test_the_template_is_valid_with_every_line_uncommented(self):
        open_settings(self.path, None, self.launch)
        self.path.write_text("\n".join(line[2:] if line.startswith("# ") and not line.startswith("# Tokenoia")
                                       and " = " in line else line
                                       for line in self.path.read_text().splitlines()))
        config = load_config(self.path)
        self.assertEqual(config.thresholds, (80, 95))
        self.assertEqual(self.launched[0][1], None)

    def test_existing_file_is_left_alone(self):
        self.path.parent.mkdir()
        self.path.write_text("role = 'secondary'\n")
        open_settings(self.path, None, self.launch)
        self.assertEqual(self.path.read_text(), "role = 'secondary'\n")
        self.assertEqual(self.launched, [(self.path.as_uri(), None)])

    def test_a_failing_launcher_is_logged_not_raised(self):
        def boom(uri, token):
            raise OSError("no editor")
        with self.assertLogs("tokenoia.settings_file", "WARNING") as logs:
            open_settings(self.path, None, boom)
        self.assertEqual(logs.output, ["WARNING:tokenoia.settings_file:can't open the settings file (OSError)"])

    def test_a_folder_that_cannot_be_made_is_logged_not_raised(self):
        (self.tmp / "tokenoia").write_text("a file where the folder should be")
        with self.assertLogs("tokenoia.settings_file", "WARNING"):
            open_settings(self.path, None, self.launch)
        self.assertEqual(self.launched, [])



class EnsureSettingsTest(unittest.TestCase):
    """What the GNOME Shell extension's "Settings…" asks of the service (PrepareSettings): the file, made from the
    template when it is missing, and its URI. The extension opens it."""

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.tmp / "a folder" / "config.toml"   # a space, which the URI escapes

    def test_a_missing_file_is_made_and_its_uri_returned(self):
        self.assertEqual(ensure_settings(self.path), self.path.as_uri())
        self.assertIn("%20", self.path.as_uri())
        self.assertEqual(self.path.read_text(), TEMPLATE)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)

    def test_an_existing_file_is_left_alone(self):
        self.path.parent.mkdir()
        self.path.write_text("role = 'secondary'\n")
        self.assertEqual(ensure_settings(self.path), self.path.as_uri())
        self.assertEqual(self.path.read_text(), "role = 'secondary'\n")

    def test_a_failure_raises(self):
        # The D-Bus API answers PrepareSettings with an error, and logs its type only.
        (self.tmp / "a folder").write_text("a file where the folder should be")
        with self.assertRaises(OSError):
            ensure_settings(self.path)


if __name__ == "__main__":
    unittest.main()
