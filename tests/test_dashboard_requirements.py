"""The dashboard's requirements: the apt line, the messages, finding PySide6 without importing it, and the notice's
limit of one a minute across processes."""
import importlib
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tokenoia.dashboard import requirements
from tokenoia.dashboard.requirements import (APT_LINE, NOTICE_EVERY_S, MissingQmlModule, missing_message,
                                             missing_notice, missing_qml_module, notice_due, pyside_available)
from tokenoia.notification import Notification, Urgency

LINE = ("sudo apt install python3-pyside6.qtquick qml6-module-qtquick-shapes qml6-module-qtquick-layouts "
        "qml6-module-qtquick-window qml6-module-qtquick-controls qt6-wayland")


class MessagesTest(unittest.TestCase):
    def test_apt_line(self):
        self.assertEqual(APT_LINE, LINE)

    def test_missing_pyside(self):
        self.assertEqual(missing_message(None),
                         "Tokenoia's dashboard needs PySide6, which isn't installed. Install it with:\n"
                         "  sudo apt install python3-pyside6.qtquick qml6-module-qtquick-shapes "
                         "qml6-module-qtquick-layouts qml6-module-qtquick-window qml6-module-qtquick-controls "
                         "qt6-wayland")
        self.assertEqual(missing_message(), missing_message(None))

    def test_missing_module(self):
        self.assertEqual(missing_message("QtQuick.Controls"),
                         "Tokenoia's dashboard needs the Qt Quick module QtQuick.Controls, which isn't installed. "
                         "Install it with:\n  " + LINE)

    def test_notices(self):
        self.assertEqual(missing_notice(None),
                         Notification("dashboard-missing", "The dashboard needs PySide6", "Install it with: " + LINE,
                                      Urgency.NORMAL, ()))
        self.assertEqual(missing_notice("QtQuick.Shapes"),
                         Notification("dashboard-missing", "The dashboard needs Qt Quick modules",
                                      "Install it with: " + LINE))

    def test_missing_qml_module(self):
        self.assertEqual(missing_qml_module(["QQmlApplicationEngine failed to load component",
                                             'qrc:/x.qml:3:1: module "QtQuick.Controls" is not installed',
                                             'qrc:/y.qml:4:1: module "QtQuick.Shapes" is not installed']),
                         "QtQuick.Controls")
        self.assertIsNone(missing_qml_module(["qrc:/x.qml:9:5: Cannot assign to non-existent property \"foo\""]))
        self.assertIsNone(missing_qml_module([]))
        self.assertIsNone(missing_qml_module(iter(())))   # any iterable

    def test_missing_qml_module_is_an_exception_with_the_module(self):
        e = MissingQmlModule("QtQuick.Controls")
        self.assertIsInstance(e, Exception)
        self.assertEqual(e.module, "QtQuick.Controls")


class PysideAvailableTest(unittest.TestCase):
    """A fake PySide6 package first on sys.path, whose __init__ fails if anything imports it."""

    def setUp(self):
        if "PySide6" in sys.modules:
            self.skipTest("PySide6 is loaded in this process already, so find_spec would not look at the path")
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.package = self.dir / "PySide6"
        self.package.mkdir()
        (self.package / "__init__.py").write_text('raise AssertionError("PySide6 was imported")\n')
        sys.path.insert(0, str(self.dir))
        self.addCleanup(sys.path.remove, str(self.dir))
        importlib.invalidate_caches()
        self.addCleanup(importlib.invalidate_caches)

    def test_false_without_qtquick(self):
        (self.package / "QtCore.abi3.so").touch()
        (self.package / "QtQuickWidgets.abi3.so").touch()   # not QtQuick itself
        self.assertFalse(pyside_available())
        self.assertNotIn("PySide6", sys.modules)

    def test_true_with_qtquick(self):
        (self.package / "QtQuick.abi3.so").touch()
        self.assertTrue(pyside_available())
        self.assertNotIn("PySide6", sys.modules)

    def test_a_versioned_extension_name_counts(self):
        (self.package / "QtQuick.cpython-314-x86_64-linux-gnu.so").touch()
        self.assertTrue(pyside_available())

    def test_a_plain_module_is_not_the_package(self):
        (self.package / "__init__.py").unlink()
        self.package.rmdir()
        (self.dir / "PySide6.py").write_text('raise AssertionError("PySide6 was imported")\n')
        importlib.invalidate_caches()
        self.assertFalse(pyside_available())
        self.assertNotIn("PySide6", sys.modules)


class NoticeDueTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {"HOME": str(self.dir), "XDG_RUNTIME_DIR": str(self.dir / "run")}
        self.stamp = self.dir / "run" / "tokenoia" / "dashboard-notice"
        self.now = time.time()

    def test_once_a_minute(self):
        self.assertTrue(notice_due(self.env, self.now))
        self.assertTrue(self.stamp.is_file())
        self.assertEqual(stat.S_IMODE(self.stamp.parent.stat().st_mode), 0o700)
        self.assertAlmostEqual(self.stamp.stat().st_mtime, self.now, delta=0.01)   # set to now, not to the clock
        self.assertFalse(notice_due(self.env, self.now))
        self.assertFalse(notice_due(self.env, self.now + NOTICE_EVERY_S - 1))
        self.assertEqual(NOTICE_EVERY_S, 60)

    def test_due_again_once_the_stamp_is_a_minute_old(self):
        self.assertTrue(notice_due(self.env, self.now))
        os.utime(self.stamp, (self.now - 61, self.now - 61))
        self.assertTrue(notice_due(self.env, self.now))
        self.assertFalse(notice_due(self.env, self.now + 1))   # the stamp moved to now

    def test_an_injected_clock_counts(self):
        self.assertTrue(notice_due(self.env, 1000.0))
        self.assertFalse(notice_due(self.env, 1059.0))
        self.assertTrue(notice_due(self.env, 1060.0))

    def test_a_stamp_from_the_future_is_due(self):
        # The clock went back: the notice doesn't wait for it to catch up.
        self.assertTrue(notice_due(self.env, self.now))
        self.assertTrue(notice_due(self.env, self.now - 3600))

    def test_an_oserror_is_due(self):
        (self.dir / "run").mkdir()
        (self.dir / "run" / "tokenoia").write_text("a file where the folder should be")
        self.assertTrue(notice_due(self.env, self.now))
        self.assertTrue(notice_due(self.env, self.now))

    def test_without_a_runtime_folder_the_state_folder_holds_it(self):
        env = {"HOME": str(self.dir)}
        self.assertTrue(notice_due(env, self.now))
        self.assertTrue((self.dir / ".local" / "state" / "tokenoia" / "run" / "dashboard-notice").is_file())
        self.assertFalse(notice_due(env, self.now))


class PureModulesTest(unittest.TestCase):
    def test_no_gi_and_no_qt(self):
        # The pure parts of the dashboard load neither gi nor Qt: the service checks the requirements at every
        # request, and the model, the prefs and the log's scrub are tested without either.
        src = Path(requirements.__file__).resolve().parents[2]
        code = ("import sys; sys.path.insert(0, sys.argv[1]); "
                "import tokenoia.dashboard, tokenoia.dashboard.requirements, tokenoia.dashboard.prefs, "
                "tokenoia.dashboard.model, tokenoia.dashboard.scrub; "
                "print(sorted({m.split('.')[0] for m in sys.modules} & {'gi', 'PySide6', 'shiboken6'}))")
        result = subprocess.run([sys.executable, "-I", "-c", code, str(src)], capture_output=True, text=True,
                                timeout=60)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "[]\n", ""))


if __name__ == "__main__":
    unittest.main()
