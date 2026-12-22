import re
import tempfile
import unittest
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from tokenoia.config import Config, ConfigError, QuietHours, load_config
from tokenoia.model import Provider

BERLIN = ZoneInfo("Europe/Berlin")


def december(day, hour, minute=0):
    """Returns that time of December 2026 in Berlin."""
    return datetime(2026, 12, day, hour, minute, tzinfo=BERLIN)


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def write(self, text):
        """Saves text as config.toml in the test's folder and returns its path."""
        path = self.tmp / "config.toml"
        path.write_text(text)
        return path

    def test_defaults_when_missing(self):
        c = load_config(self.tmp / "none.toml")
        self.assertEqual(
            (c.role, c.thresholds, c.claude_interval_minutes, c.claude_helper_mode, c.codex_redeem_enabled),
            ("primary", (80, 95), 10, "long-lived", False))   # helper mode: the Phase 0 S3 decision

    def test_providers_switch_off(self):
        self.assertEqual((Config().claude_enabled, Config().codex_enabled), (True, True))
        c = load_config(self.write("[claude]\nenabled = false\n"))
        self.assertEqual((c.claude_enabled, c.codex_enabled), (False, True))
        self.assertEqual((c.enabled(Provider.CLAUDE), c.enabled(Provider.CODEX)), (False, True))
        c = load_config(self.write("[codex]\nenabled = false\n"))
        self.assertEqual((c.claude_enabled, c.codex_enabled), (True, False))

    def test_interval_kept_as_written(self):
        # The floors are the scheduler's, which logs them (scheduler.cadence_notes).
        self.assertEqual(load_config(self.write("[claude]\ninterval_minutes = 2\n")).claude_interval_minutes, 2)

    def test_bad_role(self):
        with self.assertRaisesRegex(ConfigError, 'role must be "primary" or "secondary"'):
            load_config(self.write('role = "boss"\n'))

    def test_quiet_hours(self):
        q = load_config(self.write('quiet_hours = "22:30-07:30"\n')).quiet_hours
        self.assertTrue(q.contains(datetime(2026, 12, 1, 23, 0, tzinfo=BERLIN)))
        self.assertFalse(q.contains(datetime(2026, 12, 1, 12, 0, tzinfo=BERLIN)))
        self.assertFalse(q.contains(datetime(2026, 12, 2, 7, 30, tzinfo=BERLIN)))
        self.assertEqual(q.end_after(datetime(2026, 12, 1, 23, 0, tzinfo=BERLIN)),
                         datetime(2026, 12, 2, 7, 30, tzinfo=BERLIN))

    def test_redeem_flag(self):
        self.assertTrue(load_config(self.write("[codex]\nredeem_enabled = true\n")).codex_redeem_enabled)

    def test_every_key(self):
        c = load_config(self.write("""
role = "secondary"
shared_folder = "~/Sync/tokenoia"
mute_notifications = true
quiet_hours = "01:00-06:15"
thresholds = [95, 50, 95]
[claude]
enabled = false
interval_minutes = 15
helper_mode = "on-demand"
binary = "/opt/claude/bin/claude"
config_dir = "~/.claude-work"
[codex]
enabled = false
binary = "/usr/local/bin/codex"
home = "/srv/codex"
redeem_enabled = true
"""))
        self.assertEqual(c, Config(
            role="secondary", shared_folder=Path.home() / "Sync" / "tokenoia", mute_notifications=True,
            quiet_hours=QuietHours(time(1, 0), time(6, 15)), thresholds=(50, 95), claude_enabled=False,
            claude_interval_minutes=15, claude_helper_mode="on-demand", claude_binary=Path("/opt/claude/bin/claude"),
            claude_config_dir=Path.home() / ".claude-work", codex_enabled=False,
            codex_binary=Path("/usr/local/bin/codex"), codex_home=Path("/srv/codex"), codex_redeem_enabled=True))

    def test_empty_path_means_unset(self):
        path = self.write('shared_folder = ""\n[claude]\nbinary = ""\nconfig_dir = ""\n'
                          '[codex]\nbinary = ""\nhome = ""\n')
        self.assertEqual(load_config(path), Config())

    def test_relative_path_rejected(self):
        for text, key in (('shared_folder = "Sync/tokenoia"\n', "shared_folder"),
                          ('[claude]\nbinary = "claude"\n', "claude.binary"),
                          ('[claude]\nconfig_dir = "~nosuchuser/.claude"\n', "claude.config_dir"),
                          ('[codex]\nhome = 7\n', "codex.home")):
            with self.subTest(key=key), self.assertRaisesRegex(ConfigError, f"{key} must be an absolute path"):
                load_config(self.write(text))

    def test_thresholds_sorted_without_duplicates(self):
        self.assertEqual(load_config(self.write("thresholds = [100, 1, 100]\n")).thresholds, (1, 100))
        self.assertEqual(load_config(self.write("thresholds = []\n")).thresholds, ())   # no threshold alerts

    def test_bad_thresholds(self):
        for value in ("[0]", "[101]", "[80.5]", "[true]", '"80"', "80"):
            with self.subTest(value=value), \
                    self.assertRaisesRegex(ConfigError, "thresholds must be a list of integers from 1 to 100"):
                load_config(self.write(f"thresholds = {value}\n"))

    def test_bool_is_not_an_integer(self):
        with self.assertRaisesRegex(ConfigError, "claude.interval_minutes must be an integer"):
            load_config(self.write("[claude]\ninterval_minutes = true\n"))

    def test_bad_quiet_hours(self):
        for value in ('"22:30"', '"22:30-7:30"', '"22:30 - 07:30"', '"24:00-07:00"', '"22:60-07:00"',
                      '"07:30-07:30"', "22:30:00"):
            with self.subTest(value=value), self.assertRaisesRegex(ConfigError, "quiet_hours must"):
                load_config(self.write(f"quiet_hours = {value}\n"))

    def test_tray_show_key(self):
        self.assertEqual(Config().tray_show, "auto")
        self.assertEqual(load_config(self.write('[tray]\nshow = "never"\n')).tray_show, "never")
        path = self.write('[tray]\nshow = "sometimes"\n')
        with self.assertRaisesRegex(ConfigError, f"^{re.escape(str(path))}: tray.show must"):
            load_config(path)

    def test_bad_values_name_the_file_and_key(self):
        for text, key in (('mute_notifications = "yes"\n', "mute_notifications"),
                          ('[claude]\nhelper_mode = "sometimes"\n', "claude.helper_mode"),
                          ("[codex]\nredeem_enabled = 1\n", "codex.redeem_enabled"),
                          ('[claude]\nenabled = "no"\n', "claude.enabled"),
                          ("[codex]\nenabled = 0\n", "codex.enabled"),
                          ('claude = "long-lived"\n', "claude"),
                          ("codex = 1\n", "codex")):
            path = self.write(text)
            with self.subTest(key=key), self.assertRaisesRegex(ConfigError, f"^{re.escape(str(path))}: {key} must"):
                load_config(path)

    def test_syntax_error_names_file(self):
        path = self.write("role = primary\n")
        with self.assertRaisesRegex(ConfigError, f"^{re.escape(str(path))} is not valid TOML"):
            load_config(path)

    def test_unknown_keys_ignored_with_warning(self):
        path = self.write('colour = "red"\n[claude]\nintervall_minutes = 2\n[gemini]\nbinary = "/x"\n')
        with self.assertLogs("tokenoia.config", "WARNING") as logs:
            self.assertEqual(load_config(path), Config())
        self.assertEqual(logs.output, [f"WARNING:tokenoia.config:{path}: ignoring unknown keys: "
                                       "colour, gemini, claude.intervall_minutes"])


class QuietHoursTest(unittest.TestCase):
    def test_window_within_a_day(self):
        q = QuietHours(time(1, 0), time(6, 15))
        self.assertEqual([q.contains(december(1, h, m)) for h, m in ((0, 59), (1, 0), (6, 14), (6, 15))],
                         [False, True, True, False])
        self.assertEqual(q.end_after(december(1, 3)), december(1, 6, 15))
        self.assertEqual(q.end_after(december(1, 6, 15)), december(2, 6, 15))   # the next end, not this one

    def test_window_past_midnight(self):
        q = QuietHours(time(22, 30), time(7, 30))
        self.assertEqual([q.contains(december(1, h, m)) for h, m in ((22, 29), (22, 30), (0, 0), (7, 29))],
                         [False, True, True, True])
        self.assertEqual(q.end_after(december(2, 2)), december(2, 7, 30))

    def test_start_and_end_must_differ(self):
        with self.assertRaises(ValueError):
            QuietHours(time(7, 30), time(7, 30))
