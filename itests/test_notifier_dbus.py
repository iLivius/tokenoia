"""DBusNotifier against a fake org.freedesktop.Notifications server on the private bus of dbus-run-session.

send() blocks in call_sync, which doesn't iterate the default main context, so a fake served from that context
would never answer: the fake runs in its own thread, with its own main context and connection. The notifier runs
on the main thread, with a session bus connection of its own that closes when its test ends, so its signal
subscription ends there too. Signals reach it through spin_until, which iterates the default main context.

NoServerTest, where nobody owns the name, runs a bus of its own instead (its docstring says why).
"""
import os
import subprocess
import tempfile
import threading
import time
import unittest
import warnings

# Imported at module level, during test discovery: PyGObject 3.56 raises two DeprecationWarnings of its own while
# it loads GLib and gi.events (which GLib.MainLoop.run and MainContext.iteration import), and unittest prints the
# warnings raised while tests run.
import gi.events  # noqa: F401
from gi.repository import Gio, GLib

from tokenoia.notification import Notification
from tokenoia.notifier import DBusNotifier

NAME = INTERFACE = "org.freedesktop.Notifications"
PATH = "/org/freedesktop/Notifications"
SIGNALS = {"ActionInvoked": "(us)", "ActivationToken": "(us)", "NotificationClosed": "(uu)"}
NOTIFY = Gio.DBusNodeInfo.new_for_xml(f"""<node><interface name="{INTERFACE}"><method name="Notify">
  <arg name="app_name" type="s"/><arg name="replaces_id" type="u"/><arg name="app_icon" type="s"/>
  <arg name="summary" type="s"/><arg name="body" type="s"/><arg name="actions" type="as"/>
  <arg name="hints" type="a{{sv}}"/><arg name="expire_timeout" type="i"/><arg name="id" type="u" direction="out"/>
</method></interface></node>""").interfaces[0]
N = Notification("k", "T", "B", actions=(("snooze-1h", "Snooze 1 h"),))
# A session bus that can start only the services in the folder it names. The policy is that of session.conf.
BUS_CONFIG = """<busconfig>
  <type>session</type>
  <listen>unix:tmpdir=/tmp</listen>
  <auth>EXTERNAL</auth>
  <servicedir>{services}</servicedir>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
"""


def setUpModule():
    # GLib.MainLoop.run and MainContext.iteration make PyGObject 3.56 call asyncio.get_event_loop_policy, which
    # Python 3.14 deprecates, and the warning comes back on every call.
    unittest.enterModuleContext(warnings.catch_warnings())
    warnings.filterwarnings("ignore", r"'asyncio\.get_event_loop_policy' is deprecated", DeprecationWarning,
                            r"gi\.events")


def connect(address=None):
    """Return a new connection to the bus at address, by default the session bus."""
    return Gio.DBusConnection.new_for_address_sync(
        address or os.environ["DBUS_SESSION_BUS_ADDRESS"],
        Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)


def spin_until(predicate, timeout=2.0):
    """Iterate the default main context until predicate() holds or timeout seconds pass; return whether it holds."""
    context, deadline = GLib.MainContext.default(), time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        if not context.iteration(False):
            time.sleep(0.01)
    return bool(predicate())


class FakeNotificationServer:
    """org.freedesktop.Notifications on a connection, thread and main context of its own.

    Notify records its arguments, with each hint as a (type, value) pair, and returns next_id; when fail_next is
    set, it returns a D-Bus error instead, once. Signals go to the client of the last Notify, as GNOME Shell sends
    them.
    """

    def __init__(self):
        self.calls = []
        self.next_id = 42
        self.fail_next = False
        self._client = None
        self._context = GLib.MainContext()
        self._loop = GLib.MainLoop(self._context)
        self._owned = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self):
        """Start the fake's thread, and return once it owns the name."""
        self._thread.start()
        if not self._owned.wait(5):
            self.stop()
            raise AssertionError(f"the fake server could not own {NAME}")

    def stop(self):
        """Quit the fake's loop and join its thread, which releases the name."""
        self._call_soon(self._loop.quit)
        self._thread.join(5)

    def emit(self, signal, *args):
        """Emit signal with args from the fake's thread."""
        self._call_soon(lambda: self._connection.emit_signal(self._client, PATH, INTERFACE, signal,
                                                             GLib.Variant(SIGNALS[signal], args)))

    def _call_soon(self, function):
        def dispatch(*_):
            function()
            return GLib.SOURCE_REMOVE

        source = GLib.idle_source_new()
        source.set_callback(dispatch)
        source.attach(self._context)

    def _serve(self):
        self._context.push_thread_default()   # GDBus calls back on the thread-default main context
        try:
            self._connection = connect()
            registration = self._connection.register_object_with_closures2(PATH, NOTIFY, self._on_call, None, None)
            owner = Gio.bus_own_name_on_connection(self._connection, NAME, Gio.BusNameOwnerFlags.NONE,
                                                   lambda *_: self._owned.set(), None)
            self._loop.run()
            Gio.bus_unown_name(owner)
            self._connection.unregister_object(registration)
            self._connection.close_sync(None)
        finally:
            self._context.pop_thread_default()

    def _on_call(self, connection, sender, path, interface, method, parameters, invocation):
        # Notify is the only method declared, so GDBus answers any other call itself.
        args = list(parameters.unpack())
        hints = parameters.get_child_value(6)
        args[6] = {key: (hints.lookup_value(key, None).get_type_string(), value) for key, value in args[6].items()}
        self.calls.append(tuple(args))
        self._client = sender
        if self.fail_next:
            self.fail_next = False
            invocation.return_dbus_error("org.freedesktop.DBus.Error.Failed", "The notification server is restarting")
        else:
            invocation.return_value(GLib.Variant("(u)", (self.next_id,)))


class DBusNotifierTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeNotificationServer()
        self.fake.start()
        self.addCleanup(self.fake.stop)
        self.bus = connect()
        self.addCleanup(self.bus.close_sync, None)
        self.actions = []
        self.notifier = DBusNotifier(self.bus, lambda *action: self.actions.append(action))

    def test_send_and_route_action(self):
        self.assertEqual(self.notifier.send(N), 42)
        self.assertEqual(self.fake.calls, [("Tokenoia", 0, "io.github.tokenoia", "T", "B",
                                            ["default", "Open Tokenoia", "snooze-1h", "Snooze 1 h"],
                                            {"desktop-entry": ("s", "io.github.tokenoia"), "urgency": ("y", 1)}, -1)])
        self.fake.emit("ActivationToken", 42, "tok")
        self.fake.emit("ActionInvoked", 42, "snooze-1h")
        self.assertTrue(spin_until(lambda: self.actions))
        self.assertEqual(self.actions, [("k", "snooze-1h", "tok")])

    def test_send_survives_server_error(self):   # Review Focus 4
        self.fake.fail_next = True
        with self.assertLogs("tokenoia.notifier", "WARNING") as logs:
            self.assertIsNone(self.notifier.send(N))
        self.assertEqual(self.notifier.send(N), 42)
        # One warning, with the error alone: a title or body can carry user data.
        self.assertEqual(logs.output, ["WARNING:tokenoia.notifier:Notify failed: g-dbus-error-quark: GDBus.Error:"
                                       "org.freedesktop.DBus.Error.Failed: The notification server is restarting (0)"])

    def test_forged_signals_ignored(self):
        self.assertEqual(self.notifier.send(N), 42)
        forger = connect()
        self.addCleanup(forger.close_sync, None)
        for signal, args in (("ActivationToken", (42, "forged")), ("ActionInvoked", (42, "default"))):
            forger.emit_signal(self.bus.get_unique_name(), PATH, INTERFACE, signal, GLib.Variant(SIGNALS[signal], args))
        # Once the bus answers the forger, it has passed the forged signals on, so they arrive before the fake's.
        forger.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetId", None, None,
                         Gio.DBusCallFlags.NONE, 2000, None)
        self.fake.emit("ActionInvoked", 42, "snooze-1h")
        self.assertTrue(spin_until(lambda: self.actions))
        self.assertEqual(self.actions, [("k", "snooze-1h", None)])

    def test_closed_notification_forgotten(self):
        self.assertEqual(self.notifier.send(N), 42)
        self.fake.next_id = 43
        self.assertEqual(self.notifier.send(Notification("k2", "T", "B")), 43)
        self.fake.emit("NotificationClosed", 42, 2)
        self.fake.emit("ActionInvoked", 42, "snooze-1h")   # 42 is closed: ignored
        self.fake.emit("ActionInvoked", 43, "default")
        self.assertTrue(spin_until(lambda: self.actions))
        self.assertEqual(self.actions, [("k2", "default", None)])

    def test_owner_change_forgets_open_notifications(self):
        # A restarted server numbers its notifications from 1 again, so an id of the old one must not fire its key.
        self.fake.next_id = 1
        self.assertEqual(self.notifier.send(N), 1)
        self.fake.stop()   # releases the name
        other = FakeNotificationServer()
        other.next_id = 1
        other.start()
        self.addCleanup(other.stop)
        # The bus sends NameOwnerChanged before anything the new owner emits, so it is handled before this signal.
        other.emit("ActionInvoked", 1, "default")
        spin_until(lambda: self.actions, 0.3)
        self.assertEqual(self.actions, [])
        self.assertEqual(self.notifier.send(Notification("k2", "T", "B")), 1)
        other.emit("ActionInvoked", 1, "default")
        self.assertTrue(spin_until(lambda: self.actions))
        self.assertEqual(self.actions, [("k2", "default", None)])

    def test_action_handler_error_logged(self):
        def fail(*action):
            self.actions.append(action)
            raise RuntimeError("the handler failed")

        notifier = DBusNotifier(self.bus, fail)   # self.notifier sent nothing, so it ignores the action
        self.assertEqual(notifier.send(N), 42)
        self.fake.emit("ActionInvoked", 42, "snooze-1h")
        with self.assertLogs("tokenoia.notifier", "ERROR") as logs:
            self.assertTrue(spin_until(lambda: self.actions))
        self.assertEqual(self.actions, [("k", "snooze-1h", None)])
        [record] = logs.records
        self.assertIs(record.exc_info[0], RuntimeError)


class NoServerTest(unittest.TestCase):
    """Nobody owns org.freedesktop.Notifications, as while a crashed plasmashell restarts (Review Focus 4).

    The test runs a bus of its own. The bus of make test-integration reads the host's service files, so there send()
    would start the host's notification daemon, which could then take the name from the fakes of later tests. On
    this bus, starting the name runs a stand-in, as on Kubuntu it runs plasma_waitforname: the stand-in marks that it
    ran and exits without taking the name, so the bus holds a call that started it until the call times out.
    """

    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        services, config, self.started = (os.path.join(folder, name) for name in ("services", "bus.conf", "started"))
        os.mkdir(services)
        with open(os.path.join(services, f"{NAME}.service"), "w") as f:
            f.write(f"[D-BUS Service]\nName={NAME}\nExec=/usr/bin/touch {self.started}\n")
        with open(config, "w") as f:
            f.write(BUS_CONFIG.format(services=services))
        # dbus-run-session stops the bus when cat ends: when cleanup closes cat's stdin, or when this process dies.
        # The bus logs each start to stderr.
        session = self.enterContext(subprocess.Popen(
            ["dbus-run-session", f"--config-file={config}", "--",
             "sh", "-c", 'echo "$DBUS_SESSION_BUS_ADDRESS"; exec cat'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True))
        address = session.stdout.readline().strip()
        self.assertTrue(address, "dbus-run-session did not start a bus")
        bus = connect(address)
        self.addCleanup(bus.close_sync, None)
        self.notifier = DBusNotifier(bus)

    def test_send_fails_at_once_and_starts_the_server(self):
        start = time.monotonic()
        with self.assertLogs("tokenoia.notifier", "WARNING") as logs:
            self.assertIsNone(self.notifier.send(N))
        self.assertLess(time.monotonic() - start, 1)   # not after the 5 s timeout
        [warning] = logs.output
        self.assertIn("org.freedesktop.DBus.Error.NameHasNoOwner", warning)
        # The bus started the server, so that it is up by the next send.
        self.assertTrue(spin_until(lambda: os.path.exists(self.started)))
