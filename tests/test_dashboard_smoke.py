"""The dashboard's window with PySide6, in a process of its own (tests/dashboard_probe.py): offscreen, with software
rendering, a temporary HOME and no session bus, the window shows the fixtures' document and the probe checks it from
inside: the user's Qt Quick Controls style given back, the first frame, the app id, GLib's event dispatcher, the cards,
the dark and Transparent themes, ⋮'s menu at the smallest size and too tall for the window, the transparency popover,
Activate on a maximized and on a minimized window, and Esc. Its log must name no path under the home folder and no text
of the document. Opened before the first readings, the window grows to them, unless the user has changed its height.

Without PySide6 the test skips, as it does when the probe finds a Qt Quick module or PySide6.QtTest missing (status
77), unless TOKENOIA_REQUIRE_QT=1, as in CI: there it fails instead, so a packaging break can't pass unseen.
itests/test_dashboard_app_bus.py shares require_qt, require_parts and qt_env.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tokenoia.dashboard import requirements

REPO = Path(__file__).resolve().parents[1]
PROBE = REPO / "tests" / "dashboard_probe.py"
FIXTURES = REPO / "tests" / "fixtures"
MISSING = 77   # the probe's status when a part it needs isn't installed


def require_qt(test: unittest.TestCase) -> None:
    """Skip test without PySide6, or fail it where TOKENOIA_REQUIRE_QT=1 (CI), where a skip would hide a gap."""
    if requirements.pyside_available():
        return
    if os.environ.get("TOKENOIA_REQUIRE_QT") == "1":
        test.fail("PySide6 is required here (TOKENOIA_REQUIRE_QT=1) but isn't installed")
    test.skipTest("PySide6 isn't installed")


def require_parts(test: unittest.TestCase, status: int, output: str) -> None:
    """As require_qt, for the probe's status: MISSING means a Qt Quick module or PySide6.QtTest isn't installed, and
    output, the probe's stdout, names it."""
    if status != MISSING:
        return
    if os.environ.get("TOKENOIA_REQUIRE_QT") == "1":
        test.fail(f"A part of Qt is required here (TOKENOIA_REQUIRE_QT=1) but isn't installed: {output.strip()}")
    test.skipTest(f"a part of Qt isn't installed: {output.strip()}")


def qt_env(tmp: Path, bus_address: str) -> dict[str, str]:
    """The environment of a dashboard process: offscreen, software rendering, the Fusion style, UTC, temporary HOME,
    XDG and runtime folders under tmp, the session bus at bus_address, and nothing of the desktop's: no display, no
    desktop name, no activation token, none of the user's Qt settings."""
    home, runtime = tmp / "home", tmp / "runtime"
    home.mkdir()
    runtime.mkdir(mode=0o700)
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("QT_", "XDG_", "DBUS_"))
           and key not in ("HOME", "DISPLAY", "WAYLAND_DISPLAY", "DESKTOP_STARTUP_ID")}
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"), XDG_DATA_HOME=str(home / ".local" / "share"),
               XDG_CACHE_HOME=str(home / ".cache"), XDG_STATE_HOME=str(home / ".local" / "state"),
               XDG_RUNTIME_DIR=str(runtime), XDG_DATA_DIRS="/usr/local/share:/usr/share", XDG_CONFIG_DIRS="/etc/xdg",
               DBUS_SESSION_BUS_ADDRESS=bus_address, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
               QT_QUICK_CONTROLS_STYLE="Fusion", TZ="UTC")
    return env


def document_titles() -> list[str]:
    """The fixtures' offer and item titles: text of the document, which no log may carry."""
    state = json.loads((FIXTURES / "state_doc.json").read_text(encoding="utf-8"))
    view = json.loads((FIXTURES / "view_sample.json").read_text(encoding="utf-8"))
    return [entry["title"] for entry in state["offers"] + view["items"]]


class DashboardSmokeTest(unittest.TestCase):
    def test_the_window(self):
        require_qt(self)
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        env = qt_env(tmp, "unix:path=/nonexistent")
        # A laptop's 1920 × 1080 screen: the window opens as tall as its content there, under the cap of 90 % of the
        # screen, so the probe's check of the opening size sees the height the view was measured at.
        screen = tmp / "screen.json"
        screen.write_text(json.dumps({"screens": [{"name": "Laptop", "x": 0, "y": 0, "width": 1920, "height": 1080,
                                                   "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}]}))
        env["QT_QPA_PLATFORM"] = f"offscreen:configfile={screen}"
        # A style of the user's own: the window's QML still gets Fusion, as the probe's menu colours show (R17), and
        # the probe checks that this one is back once the window has loaded, for the programs the window starts.
        env["QT_QUICK_CONTROLS_STYLE"] = "Material"
        out = Path(env["HOME"], "probe")   # under HOME, so the check below covers the paths of the window's files
        out.mkdir()
        result = subprocess.run([sys.executable, "-I", str(PROBE), str(REPO / "src"), str(out)], env=env,
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=100)
        require_parts(self, result.returncode, result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((out / "dashboard.png").is_file())
        # The probe ended in the Transparent theme, at 65 % once the popover's slider had moved, in its config folder:
        # saved when the slider rested, or at the latest as the window closed.
        saved = json.loads((out / "config" / "tokenoia" / "dashboard.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["theme"], saved["transparency"]), ("transparent", 65))
        self.assertIn("First frame after", result.stderr)
        self.assertIn("Live data after", result.stderr)
        # The log carries no path under the home folder and no text of the document (critique 13).
        self.assertNotIn(env["HOME"], result.stderr)
        titles = document_titles()
        self.assertTrue(titles)
        for title in titles:
            self.assertNotIn(title, result.stderr)

    def open_before_the_readings(self, laptop: tuple[int, int], *resized: str) -> list[dict]:
        """The probe's two lines (--opening), on a laptop's screen with a 2560 × 1440 monitor beside it."""
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        env = qt_env(tmp, "unix:path=/nonexistent")
        screens = [{"name": name, "x": x, "y": 0, "width": width, "height": height, "logicalDpi": 96,
                    "logicalBaseDpi": 96, "dpr": 1}
                   for name, x, width, height in (("Laptop", 0, *laptop), ("Monitor", laptop[0], 2560, 1440))]
        (tmp / "screens.json").write_text(json.dumps({"screens": screens}))
        env["QT_QPA_PLATFORM"] = f"offscreen:configfile={tmp / 'screens.json'}"
        result = subprocess.run([sys.executable, "-I", str(PROBE), "--opening", str(REPO / "src"), str(tmp), *resized],
                                env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        require_parts(self, result.returncode, result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lines = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([(line["when"], line["screen"]) for line in lines],
                         [("waiting", laptop[1]), ("read", laptop[1])])
        return lines

    def test_the_window_grows_to_the_first_readings(self):
        # Opened before them it is at its least height, 400 px. Once they are in it is as tall as they need, up to 90 %
        # of the screen it is on, not of a taller one beside it.
        require_qt(self)
        for laptop, tall in (((1920, 1080), None), ((1366, 768), 691)):
            with self.subTest(laptop=laptop):
                waiting, read = self.open_before_the_readings(laptop)
                self.assertLess(waiting["content"], 400)
                self.assertEqual(waiting["size"], [480, 400])
                self.assertGreater(read["content"], 691)
                self.assertEqual(read["size"], [480, tall or read["content"]])

    def test_a_height_the_user_has_set_stays(self):
        require_qt(self)
        _, read = self.open_before_the_readings((1920, 1080), "700", "500")
        self.assertGreater(read["content"], 500)
        self.assertEqual(read["size"], [700, 500])
        # One made wider only still grows, as the readings need the height.
        _, read = self.open_before_the_readings((1920, 1080), "600", "400")
        self.assertGreater(read["content"], 400)
        self.assertEqual(read["size"], [600, read["content"]])


if __name__ == "__main__":
    unittest.main()
