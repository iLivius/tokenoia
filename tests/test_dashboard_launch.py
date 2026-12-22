"""`tokenoia dashboard`'s start: the PySide6 check, the claim on the name, forwarding to a running dashboard, and the
start without a session bus. Everything is faked: no bus, no Qt."""
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gi.repository import GLib

from tokenoia.dashboard import launch
from tokenoia.dashboard.requirements import APT_LINE, MissingQmlModule, missing_notice

PYSIDE_MESSAGE = ("Tokenoia's dashboard needs PySide6, which isn't installed. Install it with:\n  " + APT_LINE + "\n")
CONTROLS_MESSAGE = ("Tokenoia's dashboard needs the Qt Quick module QtQuick.Controls, which isn't installed. "
                    "Install it with:\n  " + APT_LINE + "\n")


class Terminal(io.StringIO):
    def isatty(self):
        return True


class FakeInstance:
    def __init__(self, test, bus, on_activate):
        self.bus = bus
        self.on_activate = on_activate
        self.claims = list(test.claims)
        self.closed = False
        test.instances.append(self)

    def claim(self):
        return self.claims.pop(0)

    def close(self):
        self.closed = True


class LaunchTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {"HOME": str(self.dir), "XDG_RUNTIME_DIR": str(self.dir / "run")}
        self.stamp = self.dir / "run" / "tokenoia" / "dashboard-notice"
        self.enterContext(mock.patch.dict(os.environ))
        os.environ.pop("XDG_ACTIVATION_TOKEN", None)
        self.bus = object()
        self.claims = [True]
        self.instances = []
        self.forwards = []      # (bus, token)
        self.outcomes = []      # what each forward gives
        self.started = []       # start_app's arguments
        self.notices = []
        self.err = io.StringIO()
        self.wall = 1_800_000_000.0

    def forward(self, bus, token):
        self.forwards.append((bus, token))
        return self.outcomes.pop(0)

    def start_app(self, env, bus, instance, t0):
        self.started.append((env, bus, instance, t0))
        return 0

    def run_launch(self, *, available=True, bus_get=None, start_app=None, err=None, env=None):
        return launch.run(self.env if env is None else env, self.err if err is None else err,
                          available=lambda: available, bus_get=bus_get or (lambda: self.bus),
                          make_instance=lambda bus, on_activate: FakeInstance(self, bus, on_activate),
                          forward_to=self.forward, start_app=start_app or self.start_app,
                          notify=self.notices.append, wall=lambda: self.wall)

    # --- PySide6 missing

    def test_missing_pyside(self):
        self.assertEqual(self.run_launch(available=False), 1)
        self.assertEqual(self.err.getvalue(), PYSIDE_MESSAGE)
        self.assertEqual(self.notices, [missing_notice(None)])
        self.assertEqual((self.instances, self.forwards, self.started), ([], [], []))   # nothing claimed

    def test_missing_pyside_never_reaches_the_bus(self):
        def no_bus():
            raise AssertionError("the bus was reached")

        self.assertEqual(self.run_launch(available=False, bus_get=no_bus), 1)

    def test_the_notice_once_a_minute(self):
        self.run_launch(available=False)
        self.wall += 59
        self.err = io.StringIO()
        self.assertEqual(self.run_launch(available=False), 1)
        self.assertEqual(self.err.getvalue(), PYSIDE_MESSAGE)   # stderr has it every time
        self.assertEqual(len(self.notices), 1)
        self.wall += 1
        self.run_launch(available=False)
        self.assertEqual(len(self.notices), 2)

    def test_no_notice_on_a_terminal(self):
        terminal = Terminal()
        self.assertEqual(self.run_launch(available=False, err=terminal), 1)
        self.assertEqual(terminal.getvalue(), PYSIDE_MESSAGE)
        self.assertEqual(self.notices, [])
        self.assertFalse(self.stamp.exists())   # the turn isn't taken either

    def test_a_failed_notice_is_logged_by_type(self):
        def notify(n):
            raise RuntimeError("secret")

        with self.assertLogs("tokenoia.dashboard.launch", "WARNING") as logs:
            status = launch.run(self.env, self.err, available=lambda: False, notify=notify, wall=lambda: self.wall)
        self.assertEqual(status, 1)
        self.assertEqual(logs.output,
                         ["WARNING:tokenoia.dashboard.launch:The dashboard's notice failed (RuntimeError)"])

    # --- the owner

    def test_the_owner_starts_the_app(self):
        with mock.patch("tokenoia.dashboard.launch.time.monotonic", return_value=42.5):
            self.assertEqual(self.run_launch(), 0)
        [instance] = self.instances
        self.assertEqual(self.started, [(self.env, self.bus, instance, 42.5)])
        self.assertIs(instance.bus, self.bus)
        self.assertFalse(instance.closed)   # the window's, until it closes
        self.assertEqual((self.forwards, self.err.getvalue()), ([], ""))

    def test_the_apps_status_is_the_exit_status(self):
        self.assertEqual(self.run_launch(start_app=lambda *args: 3), 3)

    def test_until_the_window_shows_activate_sets_the_token(self):
        self.run_launch()
        on_activate = self.instances[0].on_activate
        on_activate("")
        self.assertNotIn("XDG_ACTIVATION_TOKEN", os.environ)
        on_activate("tok-2")
        self.assertEqual(os.environ["XDG_ACTIVATION_TOKEN"], "tok-2")

    # --- a running dashboard

    def test_forward_done_exits_0(self):
        self.claims = [False]
        self.outcomes = ["done"]
        self.assertEqual(self.run_launch(env={**self.env, "XDG_ACTIVATION_TOKEN": "tok",
                                              "DESKTOP_STARTUP_ID": "sid"}), 0)
        self.assertEqual(self.forwards, [(self.bus, "tok")])
        self.assertEqual(self.started, [])
        self.assertTrue(self.instances[0].closed)
        self.assertEqual(self.err.getvalue(), "")

    def test_the_token_sent(self):
        for env, token in (({"XDG_ACTIVATION_TOKEN": "tok", "DESKTOP_STARTUP_ID": "sid"}, "tok"),
                           ({"DESKTOP_STARTUP_ID": "sid"}, "sid"),
                           ({"XDG_ACTIVATION_TOKEN": "", "DESKTOP_STARTUP_ID": "sid"}, "sid"),
                           ({}, "")):
            with self.subTest(env=env):
                self.claims, self.outcomes, self.forwards = [False], ["done"], []
                self.run_launch(env={**self.env, **env})
                self.assertEqual(self.forwards, [(self.bus, token)])

    def test_forward_busy_exits_0(self):
        self.claims = [False]
        self.outcomes = ["busy"]
        self.assertEqual(self.run_launch(), 0)
        self.assertEqual(self.started, [])
        self.assertTrue(self.instances[0].closed)

    def test_gone_then_a_claim_starts(self):
        self.claims = [False, True]
        self.outcomes = ["gone"]
        self.assertEqual(self.run_launch(), 0)
        self.assertEqual(len(self.started), 1)
        self.assertEqual(len(self.forwards), 1)

    def test_gone_twice_exits_1(self):
        self.claims = [False, False]
        self.outcomes = ["gone", "gone"]
        self.assertEqual(self.run_launch(), 1)
        self.assertEqual(self.err.getvalue(), "Tokenoia's dashboard couldn't take its name on the session bus.\n")
        self.assertEqual(self.started, [])
        self.assertTrue(self.instances[0].closed)

    # --- no session bus

    def test_no_bus_starts_with_saved_data_only(self):
        def no_bus():
            raise GLib.Error("Cannot autolaunch D-Bus without X11 $DISPLAY")

        self.assertEqual(self.run_launch(bus_get=no_bus), 0)
        self.assertEqual(self.err.getvalue(),
                         "Tokenoia's dashboard can't reach the session bus; it shows saved data only.\n")
        [(env, bus, instance, t0)] = self.started
        self.assertEqual((env, bus, instance), (self.env, None, None))
        self.assertEqual((self.instances, self.forwards), ([], []))

    def test_desktop_startup_id_becomes_the_activation_token(self):
        # Qt's Wayland code reads XDG_ACTIVATION_TOKEN only.
        def check(env, bus, instance, t0):
            self.assertEqual(os.environ.get("XDG_ACTIVATION_TOKEN"), "sid")
            return 0

        self.assertEqual(self.run_launch(env={**self.env, "DESKTOP_STARTUP_ID": "sid"}, start_app=check), 0)

    # --- PySide6 or a module missing after all

    def test_pyside_import_error(self):
        def start_app(*args):
            raise ImportError("No module named 'PySide6.QtQuick'", name="PySide6.QtQuick")

        self.assertEqual(self.run_launch(start_app=start_app), 1)
        self.assertEqual(self.err.getvalue(), PYSIDE_MESSAGE)
        self.assertEqual(self.notices, [missing_notice(None)])
        self.assertTrue(self.instances[0].closed)

    def test_shiboken_import_error(self):
        def start_app(*args):
            raise ImportError("libshiboken6.abi3.so.6.10: cannot open shared object file", name="shiboken6")

        self.assertEqual(self.run_launch(start_app=start_app), 1)
        self.assertEqual(self.err.getvalue(), PYSIDE_MESSAGE)

    def test_missing_qml_module(self):
        def start_app(*args):
            raise MissingQmlModule("QtQuick.Controls")

        self.assertEqual(self.run_launch(start_app=start_app, err=Terminal()), 1)
        self.assertEqual(self.notices, [])
        err = io.StringIO()
        self.assertEqual(self.run_launch(start_app=start_app, err=err), 1)
        self.assertEqual(err.getvalue(), CONTROLS_MESSAGE)
        self.assertEqual(self.notices, [missing_notice("QtQuick.Controls")])
        self.assertEqual(self.notices[0].title, "The dashboard needs Qt Quick modules")

    def test_other_import_errors_propagate(self):
        def start_app(*args):
            raise ImportError("No module named 'tokenoia.dashboard.app'", name="tokenoia.dashboard.app")

        with self.assertRaises(ImportError):
            self.run_launch(start_app=start_app)


if __name__ == "__main__":
    unittest.main()
