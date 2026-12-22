"""The home folder in the dashboard's log (tokenoia.dashboard.scrub), written "~": as it is, and inside a file:// URL,
percent-encoded. settings_file hands Qt GLib's URL of config.toml, and Qt logs a failed launch with the URL encoded
(qtbase's qdesktopunixservices.cpp): a space or a non-ASCII character in the home folder's path comes to the log
escaped."""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from gi.repository import GLib

from tokenoia.dashboard.scrub import scrub_home

CONFIG = "/.config/tokenoia/config.toml"
REPO = Path(__file__).resolve().parents[1]


class ScrubHomeTest(unittest.TestCase):
    def test_the_home_folder_as_it_is(self):
        self.assertEqual(scrub_home(f"can't read /home/jo{CONFIG}", "/home/jo"), f"can't read ~{CONFIG}")

    def test_the_url_glib_writes(self):
        for home in ("/home/jo", "/home/Jo Smith", "/home/Jos\u00e9", "/home/\u5c71\u7530", "/home/100%"):
            with self.subTest(home=home):
                uri = GLib.filename_to_uri(home + CONFIG)
                self.assertEqual(scrub_home(f"qt.qpa.services: Launch failed (xdg-open {uri})", home),
                                 f"qt.qpa.services: Launch failed (xdg-open file://~{CONFIG})")

    def test_either_hex_case(self):
        for encoded in ("/home/Jos%C3%A9", "/home/Jos%c3%a9", "/home/Jos%C3%a9"):
            with self.subTest(encoded=encoded):
                self.assertEqual(scrub_home(f"xdg-open file://{encoded}{CONFIG}", "/home/Jos\u00e9"),
                                 f"xdg-open file://~{CONFIG}")

    def test_a_space(self):
        for written in ("/home/Jo Smith", "/home/Jo%20Smith"):
            with self.subTest(written=written):
                self.assertEqual(scrub_home(f"xdg-open file://{written}{CONFIG}", "/home/Jo Smith"),
                                 f"xdg-open file://~{CONFIG}")

    def test_any_character_may_come_encoded(self):
        # Encoders differ on which characters they escape: any of them, or none, may come encoded.
        self.assertEqual(scrub_home("file://%2Fhome%2Fjo/a and /home/j%6F/b", "/home/jo"), "file://~/a and ~/b")

    def test_text_without_the_home_folder_is_left(self):
        text = "file:///usr/share/icons/a.png /home/j%20o/b /home/j/o"
        self.assertEqual(scrub_home(text, "/home/jo"), text)
        for home in ("", "/", "~"):
            with self.subTest(home=home):
                self.assertEqual(scrub_home(text, home), text)

    def test_by_default_the_home_folder_comes_from_the_environment(self):
        with mock.patch.dict(os.environ, {"HOME": "/home/Jos\u00e9"}):
            self.assertEqual(scrub_home(f"xdg-open file:///home/Jos%C3%A9{CONFIG}"), f"xdg-open file://~{CONFIG}")



class AppScrubTest(unittest.TestCase):
    """The dashboard's Qt messages go through scrub_home: a launch that failed, logged by Qt, carries no home folder.
    In a child process, so PySide6 never loads into this one (test_dashboard_requirements checks that it doesn't)."""

    def test_a_qt_message_is_scrubbed(self):
        from tests.test_dashboard_smoke import require_qt
        require_qt(self)
        home = "/home/Jo Sm\u00eeth"
        script = (
            "import logging, sys\n"
            "from unittest import mock\n"
            "from PySide6.QtCore import QtMsgType\n"
            "from tokenoia.dashboard import app\n"
            "logging.basicConfig(format='%(message)s', stream=sys.stdout)\n"
            "app._qt_message(QtMsgType.QtWarningMsg, mock.Mock(category='qt.qpa.services'), sys.argv[1])\n")
        uri = GLib.filename_to_uri(home + CONFIG)
        result = subprocess.run([sys.executable, "-c", script, f"Launch failed (xdg-open {uri})"],
                                env={**os.environ, "HOME": home, "PYTHONPATH": str(REPO / "src")},
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.stdout, f"qt.qpa.services: Launch failed (xdg-open file://~{CONFIG})\n",
                         result.stderr)

if __name__ == "__main__":
    unittest.main()
