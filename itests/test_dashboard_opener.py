"""The service's DashboardOpener (launcher.py) on the private bus of dbus-run-session.

A running dashboard gets the token through Activate and nothing starts. With nobody owning the dashboard's name, or
an owner that leaves without answering, one dashboard starts, and a second request within SPAWN_GUARD_S starts no
other. Without PySide6, the tray's requests get one notice a minute.

The opener runs on the main thread and gets its answers on the default main context, which spin_until iterates. The
running dashboard is test_dashboard_instance's Owner, in a thread of its own, and the notification server is
test_notifier_dbus's fake. spawn is a stand-in that records what would start, except in test_the_default_spawn,
which runs stand-in scripts for systemd-run and tokenoia from a temporary folder.
"""
import os
import tempfile
import time
import unittest
import warnings
from pathlib import Path
from unittest import mock

# Imported at module level, during test discovery: PyGObject 3.56 raises DeprecationWarnings of its own while it
# loads GLib and gi.events, and unittest prints the warnings raised while tests run.
import gi.events  # noqa: F401

from itests.test_dashboard_instance import Owner, private_bus, wait_for
from itests.test_notifier_dbus import FakeNotificationServer, connect, spin_until
from tokenoia import launcher
from tokenoia.dashboard import BUS_NAME
from tokenoia.dashboard.instance import Instance, forward
from tokenoia.dashboard.requirements import APT_LINE
from tokenoia.launcher import DashboardOpener, child_env, scope_argv
from tokenoia.notifier import DBusNotifier, RecordingNotifier

# The service's notice keeps the desktop-entry hint: the service stays on the bus, so GNOME keeps the notification.
NOTICE = ("Tokenoia", 0, "io.github.tokenoia", "The dashboard needs PySide6", "Install it with: " + APT_LINE,
          ["default", "Open Tokenoia"], {"desktop-entry": ("s", "io.github.tokenoia"), "urgency": ("y", 1)}, -1)
# Stand-ins, run only by test_the_default_spawn. systemd-run records its arguments, then runs the command after "--"
# in its place, as systemd-run --scope does. tokenoia records what it got, then fails as a dashboard would.
SYSTEMD_RUN = """printf '%s\\n' "$@" > "$HOME/scope-args"
while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do shift; done
shift
exec "$@"
"""
TOKENOIA = """printf '%s|%s|%s|%s\\n' "$*" "$(pwd -P)" "$XDG_ACTIVATION_TOKEN" "$DESKTOP_STARTUP_ID" >> "$HOME/runs"
exit 3
"""


def setUpModule():
    # GLib.MainLoop.run and MainContext.iteration make PyGObject 3.56 call asyncio.get_event_loop_policy, which
    # Python 3.14 deprecates.
    unittest.enterModuleContext(warnings.catch_warnings())
    warnings.filterwarnings("ignore", r"'asyncio\.get_event_loop_policy' is deprecated", DeprecationWarning,
                            r"gi\.events")


class Silent(Instance):
    """An Instance that records each Activate's token but never answers it, as a dashboard that hangs. It keeps the
    invocations, so that none goes before its connection does."""

    def __init__(self, bus, on_activate):
        self.held = []
        super().__init__(bus, on_activate)

    def _on_call(self, connection, sender, path, interface, method, parameters, invocation):
        self.held.append(invocation)
        self.on_activate(parameters.unpack()[0])


class OpenerTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.env = {"HOME": str(self.dir), "XDG_RUNTIME_DIR": str(self.dir / "run"), "PATH": str(self.bin)}
        self.spawned = []   # (argv, env, cwd)
        self.now = 1000.0   # monotonic
        self.bus = connect()
        self.addCleanup(self.bus.close_sync, None)

    def commands(self, scripts: dict[str, str]) -> None:
        """Put an executable shell script on the PATH for each name."""
        for name, body in scripts.items():
            path = self.bin / name
            path.write_text("#!/bin/sh\n" + body)
            path.chmod(0o755)

    def opener(self, bus=None, available=True, notifier=None, record=True):
        """An opener on bus, by default the session bus, whose starts go to self.spawned, or run when not record."""
        spawn = (lambda argv, env, cwd: self.spawned.append((argv, env, cwd))) if record else None
        return DashboardOpener(bus or self.bus, self.env, notifier or RecordingNotifier(), available=lambda: available,
                               spawn=spawn, monotonic=lambda: self.now, wall=lambda: 1_800_000_000.0,
                               suffix=lambda: "0a1b2c3d")

    def start_owner(self, kind=Instance) -> Owner:
        owner = Owner(kind=kind)
        owner.start()
        self.addCleanup(owner.stop)
        self.assertTrue(owner.claimed)
        return owner

    def test_a_running_dashboard_gets_the_token(self):
        owner = self.start_owner()
        opener = self.opener()
        with self.assertLogs("tokenoia.launcher", "DEBUG") as logs:
            opener.open("tok", explicit=True)
            opener.open(None, explicit=False)   # a notification's click, which came without a token
            self.assertTrue(spin_until(lambda: len(logs.output) == 2))
        self.assertEqual(logs.output, ["DEBUG:tokenoia.launcher:The running dashboard took the request"] * 2)
        self.assertTrue(wait_for(lambda: len(owner.tokens) == 2))   # it records each token once it has answered
        self.assertEqual(owner.tokens, ["tok", ""])
        self.assertEqual(self.spawned, [])

    def test_with_nobody_running_one_starts_in_a_scope(self):
        # On a bus of its own, whose service file would start a dashboard: the call must not (NO_AUTO_START).
        started = self.dir / "started"
        bus = connect(private_bus(self, {BUS_NAME: f"/usr/bin/touch {started}"}))
        self.addCleanup(bus.close_sync, None)
        self.commands({"tokenoia": "exit 1\n", "systemd-run": "exit 1\n"})   # found on PATH, never run here
        self.opener(bus).open("tok", explicit=True)
        self.assertTrue(spin_until(lambda: self.spawned))
        argv = scope_argv(str(self.bin / "tokenoia"), "0a1b2c3d", str(self.bin / "systemd-run"))
        self.assertEqual(self.spawned, [(argv, child_env(self.env, "tok"), str(self.dir))])
        [(_, env, _)] = self.spawned
        self.assertEqual((env["XDG_ACTIVATION_TOKEN"], env["DESKTOP_STARTUP_ID"]), ("tok", "tok"))
        time.sleep(0.3)   # a start by the bus would have run touch by now
        self.assertFalse(started.exists())

    def test_one_start_at_a_time(self):
        self.commands({"tokenoia": "exit 1\n"})
        opener = self.opener()
        waiting = "INFO:tokenoia.launcher:The dashboard is already starting"
        with self.assertLogs("tokenoia.launcher", "INFO") as logs:
            opener.open("tok-1", explicit=True)
            self.assertTrue(spin_until(lambda: self.spawned))
            self.now += launcher.SPAWN_GUARD_S - 1   # the first one hasn't taken the name yet
            opener.open("tok-2", explicit=True)
            self.assertTrue(spin_until(lambda: waiting in logs.output))
            self.now += 1
            opener.open("tok-3", explicit=True)
            self.assertTrue(spin_until(lambda: len(self.spawned) == 2))
        self.assertEqual([env["XDG_ACTIVATION_TOKEN"] for _, env, _ in self.spawned], ["tok-1", "tok-3"])

    def test_an_owner_that_leaves_without_answering(self):
        self.commands({"tokenoia": "exit 1\n", "systemd-run": "exit 1\n"})
        owner = self.start_owner(Silent)
        self.opener().open("tok", explicit=True)
        self.assertTrue(wait_for(lambda: owner.tokens))   # the call waits there
        self.assertFalse(spin_until(lambda: self.spawned, 0.3))
        owner.stop()   # its connection closes, so the bus answers NoReply for it
        self.assertTrue(spin_until(lambda: self.spawned))
        [(_, env, _)] = self.spawned
        self.assertEqual(env["XDG_ACTIVATION_TOKEN"], "tok")

    def test_an_owner_that_doesnt_answer_in_time(self):
        owner = self.start_owner(Silent)
        with mock.patch.object(launcher, "ACTIVATE_TIMEOUT_MS", 200), \
                self.assertLogs("tokenoia.launcher", "WARNING") as logs:
            self.opener().open("tok", explicit=True)
            self.assertTrue(spin_until(lambda: logs.output))
        self.assertEqual(logs.output, ["WARNING:tokenoia.launcher:The dashboard didn't answer"])
        self.assertTrue(wait_for(lambda: owner.tokens))   # the call got there
        self.assertEqual(owner.tokens, ["tok"])
        self.assertEqual(self.spawned, [])

    def test_without_pyside_the_tray_gets_one_notice(self):
        fake = FakeNotificationServer()
        fake.start()
        self.addCleanup(fake.stop)
        owner = self.start_owner()   # one running all the same, to show that no Activate goes out
        opener = self.opener(available=False, notifier=DBusNotifier(self.bus))
        opener.open("tok", explicit=True)
        opener.open("tok", explicit=True)    # within the minute
        opener.open("tok", explicit=False)   # a notification's click says nothing
        self.assertEqual(fake.calls, [NOTICE])
        self.assertTrue((self.dir / "run" / "tokenoia" / "dashboard-notice").is_file())
        # Calls from one connection arrive in order, so an Activate sent by the opener would come before this one.
        self.assertEqual(forward(self.bus, "probe"), "done")
        self.assertTrue(wait_for(lambda: owner.tokens))
        self.assertEqual(owner.tokens, ["probe"])
        self.assertEqual(self.spawned, [])

    def test_the_default_spawn(self):
        self.commands({"systemd-run": SYSTEMD_RUN, "tokenoia": TOKENOIA})
        opener = self.opener(record=False)
        here = os.path.realpath(self.dir)
        with self.assertLogs("tokenoia.launcher", "WARNING") as logs:
            opener.open("tok", explicit=True)
            self.assertTrue(spin_until(lambda: logs.output, 10))
        self.assertEqual(logs.output, ["WARNING:tokenoia.launcher:The dashboard exited with status 3"])
        argv = scope_argv(str(self.bin / "tokenoia"), "0a1b2c3d", str(self.bin / "systemd-run"))
        self.assertEqual((self.dir / "scope-args").read_text().splitlines(), argv[1:])
        self.assertEqual((self.dir / "runs").read_text(), f"dashboard|{here}|tok|tok\n")
        # Its exit ended the guard at once, so the next request starts another without waiting SPAWN_GUARD_S.
        with self.assertLogs("tokenoia.launcher", "WARNING") as logs:
            opener.open(None, explicit=False)
            self.assertTrue(spin_until(lambda: logs.output, 10))
        self.assertEqual((self.dir / "runs").read_text().splitlines(),
                         [f"dashboard|{here}|tok|tok", f"dashboard|{here}||"])


if __name__ == "__main__":
    unittest.main()
