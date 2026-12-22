"""The service's DashboardOpener without a bus: the scope command, the child's environment, the PySide6 check and its
notice, and what each answer to Activate leads to. The connection is a fake that answers at once, and spawn and which
are stand-ins: nothing is started. itests/test_dashboard_opener.py runs the opener on a private bus."""
import tempfile
import unittest
from pathlib import Path

from gi.repository import Gio, GLib

from tokenoia.dashboard import BUS_NAME, INTERFACE, OBJECT_PATH
from tokenoia.dashboard.requirements import missing_notice
from tokenoia.launcher import ACTIVATE_TIMEOUT_MS, SPAWN_GUARD_S, DashboardOpener, child_env, scope_argv
from tokenoia.notifier import RecordingNotifier

LAUNCHER = "/opt/t/.local/bin/tokenoia"
SYSTEMD_RUN = "/usr/bin/systemd-run"
SCOPE = [SYSTEMD_RUN, "--user", "--scope", "--slice=app.slice", "--unit=app-tokenoia-io.github.tokenoia-0a1b2c3d.scope",
         "--description=Tokenoia dashboard", "--collect", "--quiet", "--", LAUNCHER, "dashboard"]


def dbus_error(name: str) -> GLib.Error:
    """The error a call gets when the bus or the callee answers with the D-Bus error name."""
    return Gio.DBusError.new_for_dbus_error(name, "a message that names nothing")


class FakeConnection:
    """Records each call, as (name, path, interface, method, arguments, reply type, flags, timeout), and answers it at
    once: with error when it is set, else with an empty reply."""

    def __init__(self, error: GLib.Error | None = None):
        self.error = error
        self.calls = []

    def call(self, name, path, interface, method, parameters, reply_type, flags, timeout_ms, cancellable, callback):
        self.calls.append((name, path, interface, method, parameters.unpack(), reply_type, flags, timeout_ms))
        callback(self, len(self.calls))

    def call_finish(self, result):
        if self.error is not None:
            raise self.error
        return GLib.Variant("()", ())


class ScopeArgvTest(unittest.TestCase):
    def test_in_a_scope(self):
        self.assertEqual(scope_argv(LAUNCHER, "0a1b2c3d", SYSTEMD_RUN), SCOPE)

    def test_without_systemd_run(self):
        self.assertEqual(scope_argv(LAUNCHER, "0a1b2c3d", None), [LAUNCHER, "dashboard"])


class ChildEnvTest(unittest.TestCase):
    ENV = {"HOME": "/home/u", "PATH": "/usr/bin", "XDG_ACTIVATION_TOKEN": "old", "DESKTOP_STARTUP_ID": "older"}

    def test_without_a_token_both_go(self):
        for token in (None, ""):
            with self.subTest(token=token):
                self.assertEqual(child_env(self.ENV, token), {"HOME": "/home/u", "PATH": "/usr/bin"})

    def test_with_a_token_both_are_it(self):
        self.assertEqual(child_env(self.ENV, "tok"), {"HOME": "/home/u", "PATH": "/usr/bin",
                                                       "XDG_ACTIVATION_TOKEN": "tok", "DESKTOP_STARTUP_ID": "tok"})
        self.assertEqual(child_env({"HOME": "/home/u"}, "tok"), {"HOME": "/home/u", "XDG_ACTIVATION_TOKEN": "tok",
                                                                 "DESKTOP_STARTUP_ID": "tok"})
        self.assertEqual(self.ENV["XDG_ACTIVATION_TOKEN"], "old")   # the service's own environment is left alone


class OpenerTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {"HOME": str(self.dir), "XDG_RUNTIME_DIR": str(self.dir / "run"),
                    "PATH": "/opt/t/.local/bin:/usr/bin", "XDG_ACTIVATION_TOKEN": "the-service's"}
        self.stamp = self.dir / "run" / "tokenoia" / "dashboard-notice"
        self.connection = FakeConnection()
        self.notifier = RecordingNotifier()
        self.spawned = []   # (argv, env, cwd)
        self.found = {"tokenoia": LAUNCHER, "systemd-run": SYSTEMD_RUN}
        self.paths = []     # the PATH each lookup searched
        self.now = 500.0    # monotonic
        self.wall = 1_800_000_000.0

    def which(self, name, path=None):
        self.paths.append(path)
        return self.found.get(name)

    def opener(self, available=True, spawn=None):
        return DashboardOpener(self.connection, self.env, self.notifier, available=lambda: available,
                               spawn=spawn or (lambda argv, env, cwd: self.spawned.append((argv, env, cwd))),
                               which=self.which, monotonic=lambda: self.now, wall=lambda: self.wall,
                               suffix=lambda: "0a1b2c3d")

    # --- without PySide6

    def test_without_pyside_the_tray_gets_one_notice_a_minute(self):
        opener = self.opener(available=False)
        opener.open("tok", explicit=True)
        self.assertEqual(self.notifier.sent, [missing_notice()])
        self.assertTrue(self.stamp.is_file())
        self.wall += 59
        opener.open("tok", explicit=True)
        self.assertEqual(self.notifier.sent, [missing_notice()])
        self.wall += 1   # 60 s after the first
        opener.open(None, explicit=True)
        self.assertEqual(self.notifier.sent, [missing_notice()] * 2)
        self.assertEqual((self.connection.calls, self.spawned), ([], []))

    def test_without_pyside_a_notification_click_does_nothing(self):
        opener = self.opener(available=False)
        with self.assertLogs("tokenoia.launcher", "INFO") as logs:
            opener.open("tok", explicit=False)
        self.assertEqual(logs.output, ["INFO:tokenoia.launcher:The dashboard can't open: PySide6 isn't installed"])
        self.assertEqual((self.notifier.sent, self.connection.calls, self.spawned), ([], [], []))
        self.assertFalse(self.stamp.exists())   # the turn wasn't taken: the tray's next request gets the notice
        opener.open("tok", explicit=True)
        self.assertEqual(self.notifier.sent, [missing_notice()])

    def test_pyside_is_asked_each_time(self):
        installed = [False]
        opener = DashboardOpener(self.connection, self.env, self.notifier, available=lambda: installed[0],
                                 spawn=lambda *args: self.spawned.append(args), which=self.which,
                                 wall=lambda: self.wall)
        opener.open("tok", explicit=False)
        self.assertEqual(self.connection.calls, [])
        installed[0] = True   # installed while the service runs
        opener.open("tok", explicit=False)
        self.assertEqual(len(self.connection.calls), 1)

    # --- Activate

    def test_activate_first(self):
        opener = self.opener()
        with self.assertLogs("tokenoia.launcher", "DEBUG") as logs:
            opener.open("tok", explicit=True)
            opener.open(None, explicit=False)
        flags = Gio.DBusCallFlags.NO_AUTO_START   # never starts anything on the bus
        self.assertEqual(self.connection.calls, [
            (BUS_NAME, OBJECT_PATH, INTERFACE, "Activate", ("tok",), None, flags, ACTIVATE_TIMEOUT_MS),
            (BUS_NAME, OBJECT_PATH, INTERFACE, "Activate", ("",), None, flags, ACTIVATE_TIMEOUT_MS)])
        self.assertEqual(ACTIVATE_TIMEOUT_MS, 25_000)
        self.assertEqual(logs.output, ["DEBUG:tokenoia.launcher:The running dashboard took the request"] * 2)
        self.assertEqual(self.spawned, [])

    def test_no_owner_starts_one(self):
        for name in ("ServiceUnknown", "NameHasNoOwner", "NoReply"):   # NoReply: the owner left without answering
            with self.subTest(name=name):
                self.spawned.clear()
                self.connection.error = dbus_error(f"org.freedesktop.DBus.Error.{name}")
                with self.assertLogs("tokenoia.launcher", "INFO") as logs:
                    self.opener().open("tok", explicit=True)
                self.assertEqual(self.spawned, [(SCOPE, child_env(self.env, "tok"), str(self.dir))])
                self.assertEqual(logs.output, ["INFO:tokenoia.launcher:Starting the dashboard"])
        self.assertEqual(set(self.paths), {self.env["PATH"]})   # the service's PATH, which starts with ~/.local/bin
        [(_, env, _)] = self.spawned
        self.assertEqual((env["XDG_ACTIVATION_TOKEN"], env["DESKTOP_STARTUP_ID"]), ("tok", "tok"))

    def test_without_a_token_the_child_gets_none(self):
        self.connection.error = dbus_error("org.freedesktop.DBus.Error.NameHasNoOwner")
        self.opener().open(None, explicit=False)
        [(_, env, _)] = self.spawned
        self.assertNotIn("XDG_ACTIVATION_TOKEN", env)   # not even the service's own
        self.assertNotIn("DESKTOP_STARTUP_ID", env)

    def test_a_timeout_is_logged(self):
        self.connection.error = GLib.Error.new_literal(Gio.io_error_quark(), "Timeout was reached",
                                                       int(Gio.IOErrorEnum.TIMED_OUT))
        with self.assertLogs("tokenoia.launcher", "WARNING") as logs:
            self.opener().open("tok", explicit=True)
        self.assertEqual(logs.output, ["WARNING:tokenoia.launcher:The dashboard didn't answer"])
        self.assertEqual(self.spawned, [])

    def test_other_errors_are_logged_by_name(self):
        closed = int(Gio.IOErrorEnum.CLOSED)
        for error, name in ((dbus_error("org.freedesktop.DBus.Error.UnknownMethod"),
                             "org.freedesktop.DBus.Error.UnknownMethod"),
                            (GLib.Error.new_literal(Gio.io_error_quark(), "The connection is closed", closed),
                             f"g-io-error-quark:{closed}")):
            with self.subTest(name=name):
                self.connection.error = error
                with self.assertLogs("tokenoia.launcher", "WARNING") as logs:
                    self.opener().open("tok", explicit=True)
                self.assertEqual(logs.output, [f"WARNING:tokenoia.launcher:The dashboard's Activate failed: {name}"])
        self.assertEqual(self.spawned, [])

    # --- the start

    def test_one_start_at_a_time(self):
        self.connection.error = dbus_error("org.freedesktop.DBus.Error.NameHasNoOwner")
        opener = self.opener()
        opener.open("tok-1", explicit=True)
        self.now += SPAWN_GUARD_S - 1   # the first one hasn't claimed the name yet
        with self.assertLogs("tokenoia.launcher", "INFO") as logs:
            opener.open("tok-2", explicit=True)
        self.assertEqual(logs.output, ["INFO:tokenoia.launcher:The dashboard is already starting"])
        self.assertEqual(len(self.spawned), 1)
        self.now += 1   # 30 s on, the name is still free: that start failed
        opener.open("tok-3", explicit=True)
        self.assertEqual([env["XDG_ACTIVATION_TOKEN"] for _, env, _ in self.spawned], ["tok-1", "tok-3"])
        self.assertEqual(SPAWN_GUARD_S, 30)

    def test_no_launcher_on_path(self):
        self.connection.error = dbus_error("org.freedesktop.DBus.Error.NameHasNoOwner")
        del self.found["tokenoia"]
        opener = self.opener()
        with self.assertLogs("tokenoia.launcher", "WARNING") as logs:
            opener.open("tok", explicit=True)
        self.assertEqual(logs.output, ["WARNING:tokenoia.launcher:The tokenoia command isn't on the service's PATH"])
        self.assertEqual(self.spawned, [])
        self.found["tokenoia"] = LAUNCHER   # nothing started, so nothing holds the next request off
        opener.open("tok", explicit=True)
        self.assertEqual(len(self.spawned), 1)

    def test_without_systemd_run_the_command_alone(self):
        self.connection.error = dbus_error("org.freedesktop.DBus.Error.NameHasNoOwner")
        del self.found["systemd-run"]
        with self.assertLogs("tokenoia.launcher", "WARNING") as logs:
            self.opener().open("tok", explicit=True)
        self.assertEqual(logs.output, ["WARNING:tokenoia.launcher:systemd-run isn't on the service's PATH, so the "
                                       "dashboard stays in the service's cgroup"])
        self.assertEqual([argv for argv, _, _ in self.spawned], [[LAUNCHER, "dashboard"]])

    def test_a_failed_start_is_logged_without_the_path(self):
        def fail(argv, env, cwd):
            raise GLib.Error.new_literal(GLib.spawn_error_quark(), f"Failed to execute child process “{argv[0]}”",
                                         int(GLib.SpawnError.NOENT))

        self.connection.error = dbus_error("org.freedesktop.DBus.Error.NameHasNoOwner")
        opener = self.opener(spawn=fail)
        with self.assertLogs("tokenoia.launcher", "INFO") as logs:
            opener.open("tok", explicit=True)
        noent = int(GLib.SpawnError.NOENT)
        self.assertEqual(logs.output, [
            "INFO:tokenoia.launcher:Starting the dashboard",
            f"WARNING:tokenoia.launcher:Starting the dashboard failed (g-exec-error-quark:{noent})"])
        with self.assertLogs("tokenoia.launcher", "INFO") as logs:   # no guard: the next request tries again
            opener.open("tok", explicit=True)
        self.assertEqual(logs.output[0], "INFO:tokenoia.launcher:Starting the dashboard")

    def test_logs_carry_no_token(self):
        self.connection.error = dbus_error("org.freedesktop.DBus.Error.NameHasNoOwner")
        opener = self.opener()
        with self.assertLogs("tokenoia.launcher", "DEBUG") as logs:
            opener.open("secret-token", explicit=True)
            opener.open("secret-token", explicit=True)
            self.connection.error = None
            opener.open("secret-token", explicit=True)
        self.assertEqual(len(logs.output), 3)
        self.assertFalse([line for line in logs.output if "secret" in line or str(self.dir) in line])


if __name__ == "__main__":
    unittest.main()
