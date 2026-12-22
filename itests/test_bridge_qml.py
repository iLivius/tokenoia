"""The widget's Bridge.qml on a private bus: qmltestrunner runs the QML tests in itests/qml, which make the real
Bridge.qml, against a stand-in Tokenoia service that answers with tokenoia's own introspection XML. FullView, which
imports Kirigami and Plasma's components, is checked in the same runner.

Bridge.qml talks through plasma-workspace's QML D-Bus module, whose calling conventions carry no stability promise
(on 6.6.7 a bare "s" signature sends an empty body, and replies come wrapped), so only a run against the installed
module shows that the calls arrive. The tests run a bus of their own inside make test-integration's: that one reads
the host's service files, so Qt and the Plasma modules could start host services on it, while this one can start
nothing. The runner gets a temporary HOME, XDG folders and runtime folder, the system's XDG search paths alone, and an
empty PATH, so the bridge's fallback (tokenoia status --json) never finds a tokenoia, the user's own included.

They skip when qmltestrunner or the Plasma and Kirigami modules are missing, as in CI.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
import warnings
from pathlib import Path

# Imported at module level, during test discovery: PyGObject 3.56 raises DeprecationWarnings of its own while it
# loads GLib and gi.events, and unittest prints the warnings raised while tests run.
import gi.events  # noqa: F401

from itests.standin import StandIn
from itests.test_notifier_dbus import BUS_CONFIG

QML = Path(__file__).resolve().parent / "qml"
MODULES = ("org.kde.plasma.workspace.dbus", "org.kde.plasma.plasma5support", "org.kde.kirigami",
           "org.kde.plasma.components", "org.kde.plasma.core")


def setUpModule():
    # GLib.MainLoop.run makes PyGObject 3.56 call asyncio.get_event_loop_policy, which Python 3.14 deprecates.
    unittest.enterModuleContext(warnings.catch_warnings())
    warnings.filterwarnings("ignore", r"'asyncio\.get_event_loop_policy' is deprecated", DeprecationWarning,
                            r"gi\.events")


def find_runner() -> str | None:
    """The qmltestrunner make test-qml uses, or None."""
    for name in ("qmltestrunner6", "qmltestrunner"):
        if found := shutil.which(name):
            return found
    fallback = Path("/usr/lib/qt6/bin/qmltestrunner")
    return str(fallback) if fallback.is_file() else None


class BridgeBusTest(unittest.TestCase):
    def setUp(self):
        self.runner = find_runner()
        if self.runner is None:
            self.skipTest("qmltestrunner not found: sudo apt install qt6-declarative-dev-tools qml6-module-qttest")
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        services, home, empty, runtime = (self.dir / name for name in ("services", "home", "bin", "runtime"))
        for folder in (services, home, empty):
            folder.mkdir()
        runtime.mkdir(mode=0o700)
        config = self.dir / "bus.conf"
        config.write_text(BUS_CONFIG.format(services=services))
        # dbus-run-session stops the bus when cat ends: when cleanup closes cat's stdin, or when this process dies.
        session = self.enterContext(subprocess.Popen(
            ["dbus-run-session", f"--config-file={config}", "--",
             "sh", "-c", 'echo "$DBUS_SESSION_BUS_ADDRESS"; exec cat'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True))
        self.address = session.stdout.readline().strip()
        self.assertTrue(self.address, "dbus-run-session did not start a bus")
        self.env = {key: value for key, value in os.environ.items() if key not in ("DISPLAY", "WAYLAND_DISPLAY")}
        self.env.update(HOME=str(home), PATH=str(empty), XDG_CONFIG_HOME=str(home / ".config"),
                        XDG_DATA_HOME=str(home / ".local" / "share"), XDG_CACHE_HOME=str(home / ".cache"),
                        XDG_STATE_HOME=str(home / ".local" / "state"), XDG_RUNTIME_DIR=str(runtime),
                        XDG_DATA_DIRS="/usr/local/share:/usr/share", XDG_CONFIG_DIRS="/etc/xdg",
                        DBUS_SESSION_BUS_ADDRESS=self.address, QT_QPA_PLATFORM="offscreen",
                        # As in make test-qml: XHR may read file://, so tst_fullview.qml can read the Python suite's
                        # sample view.
                        QML_XHR_ALLOW_FILE_READ="1")

    def run_qml(self, name: str) -> None:
        """Run one QML test file and fail with the runner's output unless every test in it passes."""
        result = subprocess.run([self.runner, "-input", str(QML / name)], env=self.env, cwd=self.dir,
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
        output = result.stdout + result.stderr
        for module in MODULES:
            if f'module "{module}" is not installed' in output:
                self.skipTest(f"the QML module {module} is not installed")
        self.assertEqual(result.returncode, 0, output)

    def test_bridge_with_the_service(self):
        stand_in = StandIn(self.address)
        stand_in.start()
        self.addCleanup(stand_in.stop)
        self.run_qml("tst_bridge.qml")
        stand_in.stop()
        calls = stand_in.calls
        self.assertIn(("SetWidgetActive", "42", True), calls)
        self.assertIn(("Refresh", "claude"), calls)
        # Once the service is long up, only an answered GetSnapshot sends SetWidgetActive(true) again.
        polled = calls[calls.index(("MarkOfferUsed", "o1")) + 1:]
        self.assertIn(("GetSnapshot",), polled)
        self.assertIn(("SetWidgetActive", "42", True), polled)
        self.assertEqual(calls[-2:], [("SetWidgetActive", "42", False), ("GetSnapshot",)])

    def test_bridge_when_the_watcher_misses_the_service(self):
        stand_in = StandIn(self.address)
        stand_in.start()
        self.addCleanup(stand_in.stop)
        self.run_qml("tst_bridge_unwatched.qml")
        stand_in.stop()
        self.assertIn(("SetWidgetActive", "42", True), stand_in.calls)

    def test_bridge_when_the_first_call_is_lost(self):
        stand_in = StandIn(self.address, held_snapshots=1, release_held=False)
        stand_in.start()
        self.addCleanup(stand_in.stop)
        self.run_qml("tst_bridge_lost_call.qml")
        stand_in.stop()
        self.assertGreaterEqual(stand_in.calls.count(("GetSnapshot",)), 2)
        self.assertIn(("SetWidgetActive", "42", True), stand_in.calls)

    def test_bridge_when_the_answer_comes_after_the_guard(self):
        stand_in = StandIn(self.address, held_snapshots=1)
        stand_in.start()
        self.addCleanup(stand_in.stop)
        self.run_qml("tst_bridge_late_answer.qml")
        stand_in.stop()
        # The bridge's one call and the test's own: the bridge made no second call for its document.
        self.assertEqual(stand_in.calls.count(("GetSnapshot",)), 2)
        self.assertIn(("SetWidgetActive", "42", True), stand_in.calls)

    def test_bridge_drops_the_answer_of_an_older_round(self):
        stand_in = StandIn(self.address, held_snapshots=2)
        stand_in.start()
        self.addCleanup(stand_in.stop)
        self.run_qml("tst_bridge_older_answer.qml")

    def test_bridge_without_the_service(self):
        self.run_qml("tst_bridge_down.qml")

    def test_full_view(self):
        self.run_qml("tst_fullview.qml")


if __name__ == "__main__":
    unittest.main()
