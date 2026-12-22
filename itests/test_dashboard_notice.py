"""The notice of `tokenoia dashboard` without PySide6, from launch.run's own session bus connection to a fake
notification server on the private bus of dbus-run-session.

It goes without the desktop-entry hint: GNOME drops a known app's notifications as soon as their sender leaves the bus,
and the process leaves at once. The fake runs in a thread of its own, as in test_notifier_dbus.py.
"""
import io
import tempfile
import unittest
import warnings
from pathlib import Path

# Imported at module level, during test discovery: PyGObject 3.56 raises DeprecationWarnings of its own while it
# loads GLib and gi.events, and unittest prints the warnings raised while tests run.
import gi.events  # noqa: F401

from itests.test_notifier_dbus import FakeNotificationServer
from tokenoia.dashboard import launch
from tokenoia.dashboard.requirements import APT_LINE, missing_message

NOTICE = ("Tokenoia", 0, "io.github.tokenoia", "The dashboard needs PySide6", "Install it with: " + APT_LINE,
          ["default", "Open Tokenoia"], {"urgency": ("y", 1)}, -1)


def setUpModule():
    # GLib.MainLoop.run makes PyGObject 3.56 call asyncio.get_event_loop_policy, which Python 3.14 deprecates.
    unittest.enterModuleContext(warnings.catch_warnings())
    warnings.filterwarnings("ignore", r"'asyncio\.get_event_loop_policy' is deprecated", DeprecationWarning,
                            r"gi\.events")


class NoticeTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeNotificationServer()
        self.fake.start()
        self.addCleanup(self.fake.stop)
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {"HOME": str(folder), "XDG_RUNTIME_DIR": str(folder / "run")}   # the stamp goes there

    def run_launch(self) -> tuple[int, str]:
        err = io.StringIO()   # not a terminal, as for a start from the app grid, whose stderr is the journal
        return launch.run(self.env, err, available=lambda: False), err.getvalue()

    def test_the_notice_has_no_desktop_entry(self):
        self.assertEqual(self.run_launch(), (1, missing_message(None) + "\n"))
        self.assertEqual(self.fake.calls, [NOTICE])

    def test_one_notice_a_minute(self):
        self.assertEqual(self.run_launch()[0], 1)
        self.assertEqual(self.run_launch(), (1, missing_message(None) + "\n"))   # stderr has it every time
        self.assertEqual(self.fake.calls, [NOTICE])
        self.assertTrue((Path(self.env["XDG_RUNTIME_DIR"]) / "tokenoia" / "dashboard-notice").is_file())


if __name__ == "__main__":
    unittest.main()
