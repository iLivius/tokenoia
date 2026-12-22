"""The dashboard's single instance (dashboard/instance.py) on the private bus of dbus-run-session.

claim(), forward() and has_owner() block in call_sync, which doesn't iterate any main context, so the running
dashboard that forward() reaches lives in a thread of its own, with its own main context and connection, as the fakes
of test_notifier_dbus.py do. The tests on the main thread act as the second process, which finds the name taken.
"""
import os
import subprocess
import tempfile
import threading
import time
import unittest
import warnings

# Imported at module level, during test discovery: PyGObject 3.56 raises DeprecationWarnings of its own while it
# loads GLib and gi.events, and unittest prints the warnings raised while tests run.
import gi.events  # noqa: F401
from gi.repository import Gio, GLib

from itests.test_notifier_dbus import BUS_CONFIG, connect
from tokenoia.dashboard import BUS_NAME, INTERFACE, INTROSPECTION_XML, OBJECT_PATH
from tokenoia.dashboard.instance import Instance, forward, has_owner


def setUpModule():
    # GLib.MainLoop.run makes PyGObject 3.56 call asyncio.get_event_loop_policy, which Python 3.14 deprecates.
    unittest.enterModuleContext(warnings.catch_warnings())
    warnings.filterwarnings("ignore", r"'asyncio\.get_event_loop_policy' is deprecated", DeprecationWarning,
                            r"gi\.events")


def private_bus(test: unittest.TestCase, services: dict[str, str] | None = None) -> str:
    """Start a bus of test's own, which can start only the services given (bus name: Exec line), and return its
    address. The bus stops when the test ends."""
    folder = test.enterContext(tempfile.TemporaryDirectory())
    services_dir, config = os.path.join(folder, "services"), os.path.join(folder, "bus.conf")
    os.mkdir(services_dir)
    for name, command in (services or {}).items():
        with open(os.path.join(services_dir, f"{name}.service"), "w") as f:
            f.write(f"[D-BUS Service]\nName={name}\nExec={command}\n")
    with open(config, "w") as f:
        f.write(BUS_CONFIG.format(services=services_dir))
    # dbus-run-session stops the bus when cat ends: when cleanup closes cat's stdin, or when this process dies.
    session = test.enterContext(subprocess.Popen(
        ["dbus-run-session", f"--config-file={config}", "--", "sh", "-c", 'echo "$DBUS_SESSION_BUS_ADDRESS"; exec cat'],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True))
    address = session.stdout.readline().strip()
    test.assertTrue(address, "dbus-run-session did not start a bus")
    return address


def wait_for(predicate, timeout=2.0) -> bool:
    """Wait until predicate(), which another thread makes true, holds or timeout seconds pass; return whether it
    holds."""
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.01)
    return bool(predicate())


class Holding(Instance):
    """An Instance that keeps each Activate call unanswered, as a dashboard stuck or still starting would."""

    def __init__(self, bus, on_activate):
        self.held = []
        super().__init__(bus, on_activate)

    def _on_call(self, connection, sender, path, interface, method, parameters, invocation):
        self.held.append(invocation)


class Probing:
    """A connection that passes everything on, and runs probe() just after each unregister_object."""

    def __init__(self, connection: Gio.DBusConnection, probe):
        self._connection, self._probe = connection, probe

    def __getattr__(self, name):
        return getattr(self._connection, name)

    def unregister_object(self, registration: int) -> bool:
        unregistered = self._connection.unregister_object(registration)
        self._probe()
        return unregistered


class Owner:
    """A running dashboard: an Instance (or kind) on a connection, thread and main context of its own, which claims
    the name and records each token that Activate brings."""

    def __init__(self, kind=Instance, on_activate=None):
        self.tokens = []
        self.claimed = None
        self._kind = kind
        self._on_activate = on_activate or self.tokens.append
        self._context = GLib.MainContext()
        self._loop = GLib.MainLoop(self._context)
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self):
        """Start the thread, and return once its Instance has claimed the name (or failed to)."""
        self._thread.start()
        if not self._ready.wait(5):
            raise AssertionError("the owner did not start")

    def stop(self):
        """Quit the loop and join the thread, which closes the Instance: it gives the name back. A second call does
        nothing."""
        if self._thread.is_alive():
            source = GLib.idle_source_new()
            source.set_callback(lambda *_: self._loop.quit() or GLib.SOURCE_REMOVE)
            source.attach(self._context)
            self._thread.join(5)

    def _serve(self):
        self._context.push_thread_default()   # GDBus dispatches method calls on the thread-default main context
        try:
            connection = connect()
            instance = self._kind(connection, self._on_activate)
            self.claimed = instance.claim()
            self._ready.set()
            self._loop.run()
            instance.close()
            connection.close_sync(None)
        finally:
            self._context.pop_thread_default()


def describe(interface: Gio.DBusInterfaceInfo) -> tuple:
    """An interface's name, methods with their arguments, signals and properties, comparable with ==."""
    def args(arguments):
        return [(a.name, a.signature) for a in arguments or ()]

    return (interface.name, [(m.name, args(m.in_args), args(m.out_args)) for m in interface.methods],
            [(s.name, args(s.args)) for s in interface.signals], [(p.name, p.signature) for p in interface.properties])


class InstanceTest(unittest.TestCase):
    def setUp(self):
        self.owner = Owner()
        self.owner.start()
        self.addCleanup(self.owner.stop)
        self.bus = connect()
        self.addCleanup(self.bus.close_sync, None)

    def test_claim(self):
        self.assertTrue(self.owner.claimed)
        self.assertTrue(has_owner(self.bus))

    def test_a_second_instance_doesnt_get_the_name(self):
        second = Instance(self.bus, self.fail)
        self.addCleanup(second.close)
        self.assertFalse(second.claim())
        self.assertTrue(has_owner(self.bus))

    def test_forward_reaches_the_owner(self):
        self.assertEqual(forward(self.bus, "tok"), "done")
        self.assertTrue(wait_for(lambda: self.owner.tokens))   # on_activate runs once the call is answered
        self.assertEqual(forward(self.bus, ""), "done")
        self.assertTrue(wait_for(lambda: len(self.owner.tokens) == 2))
        self.assertEqual(self.owner.tokens, ["tok", ""])

    def test_a_failing_handler_still_answers(self):
        def fail(token):
            raise RuntimeError(f"failed with {token}")

        owner = Owner(on_activate=fail)
        self.owner.stop()
        owner.start()
        self.addCleanup(owner.stop)
        with self.assertLogs("tokenoia.dashboard.instance", "WARNING") as logs:
            self.assertEqual(forward(self.bus, "secret-token"), "done")
            self.assertTrue(wait_for(lambda: logs.output))
        self.assertEqual(logs.output, ["WARNING:tokenoia.dashboard.instance:Activating the dashboard failed "
                                       "(RuntimeError)"])

    def test_the_name_goes_with_the_instance(self):
        self.owner.stop()
        self.assertFalse(has_owner(self.bus))
        self.assertEqual(forward(self.bus, "tok"), "gone")
        newcomer = Instance(self.bus, self.fail)
        self.addCleanup(newcomer.close)
        self.assertTrue(newcomer.claim())
        self.assertTrue(newcomer.claim())   # already the owner
        newcomer.close()
        self.assertFalse(has_owner(self.bus))

    def test_the_name_goes_before_the_object(self):
        # Were the object to go first, GDBus would answer a call in between with UnknownMethod at once: the service's
        # opener would start nothing, and a second `tokenoia dashboard` would find the name owned ("busy") and exit.
        self.owner.stop()
        seen = {}

        def probe():   # close() has just unregistered the object
            seen["forward"] = forward(self.bus, "", timeout_ms=1000)
            try:
                self.bus.call_sync(BUS_NAME, OBJECT_PATH, INTERFACE, "Activate", GLib.Variant("(s)", ("",)), None,
                                   Gio.DBusCallFlags.NO_AUTO_START, 1000, None)
            except GLib.Error as e:
                seen["activate"] = Gio.DBusError.get_remote_error(e)
            else:
                seen["activate"] = "answered"

        connection = connect()
        self.addCleanup(connection.close_sync, None)
        closing = Instance(Probing(connection, probe), self.fail)
        self.assertTrue(closing.claim())
        closing.close()
        self.assertEqual(seen, {"forward": "gone", "activate": "org.freedesktop.DBus.Error.NameHasNoOwner"})

    def test_an_owner_that_doesnt_answer_is_busy(self):
        self.owner.stop()
        holding = Owner(kind=Holding)
        holding.start()
        self.addCleanup(holding.stop)
        self.assertTrue(holding.claimed)
        started = time.monotonic()
        self.assertEqual(forward(self.bus, "tok", timeout_ms=200), "busy")
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(holding.tokens, [])

    def test_introspection(self):
        reply = self.bus.call_sync(BUS_NAME, OBJECT_PATH, "org.freedesktop.DBus.Introspectable", "Introspect", None,
                                   GLib.VariantType("(s)"), Gio.DBusCallFlags.NONE, 2000, None)
        exported = Gio.DBusNodeInfo.new_for_xml(reply.unpack()[0]).lookup_interface(INTERFACE)
        self.assertIsNotNone(exported)
        [declared] = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION_XML).interfaces
        self.assertEqual(describe(exported), describe(declared))
        self.assertEqual(describe(declared),
                         (INTERFACE, [("Activate", [("activation_token", "s")], [])], [], []))


class NoOwnerTest(unittest.TestCase):
    """Nobody owns the name, on a bus of the test's own whose service file would start a dashboard: forward() must
    not start it (NO_AUTO_START), as the service's file would on a desktop that offered one."""

    def setUp(self):
        self.started = os.path.join(self.enterContext(tempfile.TemporaryDirectory()), "started")
        self.bus = connect(private_bus(self, {BUS_NAME: f"/usr/bin/touch {self.started}"}))
        self.addCleanup(self.bus.close_sync, None)

    def test_forward_is_gone_and_starts_nothing(self):
        self.assertEqual(forward(self.bus, "tok"), "gone")
        self.assertFalse(has_owner(self.bus))
        time.sleep(0.3)   # a start would have run touch by now
        self.assertFalse(os.path.exists(self.started))


if __name__ == "__main__":
    unittest.main()
