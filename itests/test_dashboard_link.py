"""The dashboard's link (dashboard/link.py) with its model and timers, against the stand-in service; and the portal's
colour scheme, against a fake portal.

Each test that uses a bus runs one of its own, which can start nothing: the bus of make test-integration reads the
host's service files, so a call made without NO_AUTO_START by mistake could start a real service there. The link calls
back on the default main context, which the dashboard's Qt loop runs and spin_until iterates here; the stand-in and the
fake portal serve from threads of their own. Saved data comes from a state.json in a temporary state folder.
"""
import json
import tempfile
import threading
import time
import unittest
import warnings
from datetime import UTC, datetime, timedelta
from pathlib import Path

# Imported at module level, during test discovery: PyGObject 3.56 raises DeprecationWarnings of its own while it
# loads GLib and gi.events, and unittest prints the warnings raised while tests run.
import gi.events  # noqa: F401
from gi.repository import Gio, GLib

from itests.standin import T0, StandIn, document
from itests.test_dashboard_instance import private_bus
from itests.test_notifier_dbus import connect, spin_until
from tokenoia.dashboard.link import GLibTimers, ServiceLink, read_portal_dark
from tokenoia.dashboard.model import CallError, DashboardModel
from tokenoia.dbus_api import INTERFACE, OBJECT_PATH
from tokenoia.paths import state_json_path
from tokenoia.saved_state import load_saved_document
from tokenoia.state_doc import write_state_json

SAVED = {**document(T0 - timedelta(hours=1), offer_used=False), "role": "saved"}


def setUpModule():
    # GLib.MainLoop.run and MainContext.iteration make PyGObject 3.56 call asyncio.get_event_loop_policy, which
    # Python 3.14 deprecates, and the warning comes back on every call.
    unittest.enterModuleContext(warnings.catch_warnings())
    warnings.filterwarnings("ignore", r"'asyncio\.get_event_loop_policy' is deprecated", DeprecationWarning,
                            r"gi\.events")


class LinkTest(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {"HOME": str(folder), "XDG_CONFIG_HOME": str(folder / "config"),
                    "XDG_STATE_HOME": str(folder / "state"), "XDG_RUNTIME_DIR": str(folder / "run")}
        write_state_json(state_json_path(self.env), SAVED)
        self.address = private_bus(self)
        self.events = []   # "doc" and "status", as the model reports changes
        self.docs = []     # each document the model has shown

    def start_standin(self, **options):
        self.standin = StandIn(self.address, **options)
        self.standin.start()
        self.addCleanup(self.standin.stop)

    def start_dashboard(self):
        """As app.run_app does: the first document read synchronously, then the watch and the subscription."""
        bus = connect(self.address)
        self.addCleanup(bus.close_sync, None)
        self.timers = GLibTimers()
        self.addCleanup(self.timers.close)
        self.link = ServiceLink(bus)
        self.addCleanup(self.link.close)
        self.model = DashboardModel(self.link, self.timers,
                                    lambda: load_saved_document(self.env, datetime.now(UTC)),
                                    lambda: int(time.time() * 1000),
                                    self.on_doc, lambda: self.events.append("status"))
        self.first = self.link.get_snapshot_sync(1000)
        self.model.prime(*self.first)
        self.link.start(self.model)

    def on_doc(self):
        self.events.append("doc")
        self.docs.append(self.model.doc_json)

    def doc(self) -> dict:
        return json.loads(self.model.doc_json)

    def wait_up(self):
        self.assertTrue(spin_until(lambda: self.model.service_state == "up"), self.model.service_state)

    def test_the_service_up_at_the_start(self):
        self.start_standin()
        self.start_dashboard()
        self.assertIsNone(self.first[1])
        self.assertEqual(self.model.service_state, "up")
        self.assertTrue(self.model.from_service)
        self.assertEqual(self.doc()["stand_in"]["calls"], [["GetSnapshot"]])
        self.assertTrue(spin_until(lambda: self.link.has_owner()))

    def test_an_appearance_asks_for_the_document(self):
        self.start_dashboard()
        self.assertEqual(self.first, (None, CallError("gone", "org.freedesktop.DBus.Error.NameHasNoOwner")))
        self.assertEqual(self.model.service_state, "down")
        self.assertFalse(self.model.from_service)
        self.assertEqual((self.doc()["role"], self.doc()["stale"]), ("saved", True))
        self.assertFalse(self.link.has_owner())
        self.start_standin()
        self.wait_up()
        self.assertTrue(self.model.from_service)
        self.assertIn(["GetSnapshot"], self.doc()["stand_in"]["calls"])
        self.assertEqual(self.model.error_text, "")

    def test_snapshot_changed_is_applied(self):
        self.start_standin()
        self.start_dashboard()
        # The startup round ends first: the name's appearance asks again, and that answer would bring the stand-in's
        # current document, which emit_snapshot also sets. The answer also shows the link's subscription in place:
        # the link subscribed before it asked.
        self.assertTrue(spin_until(lambda: self.doc()["stand_in"]["calls"] == [["GetSnapshot"]] * 2))
        later = document(T0 + timedelta(minutes=5), offer_used=True)
        self.standin.emit_snapshot(later)
        self.assertTrue(spin_until(lambda: self.doc()["generated_at"] == later["generated_at"]))
        self.assertEqual(self.doc()["offers"][0]["used"], True)
        self.assertTrue(self.model.from_service)
        self.assertEqual(self.standin.calls, [("GetSnapshot",)] * 2)   # the signal brought it, not a GetSnapshot

    def test_only_the_owner_is_heard(self):
        self.start_standin()
        self.start_dashboard()
        forger = connect(self.address)
        self.addCleanup(forger.close_sync, None)
        forged = json.dumps({**SAVED, "role": "forged"})
        forger.emit_signal(None, OBJECT_PATH, INTERFACE, "SnapshotChanged", GLib.Variant("(s)", (forged,)))
        # Once the bus answers the forger, it has passed the forged signal on, so it arrives before the stand-in's.
        forger.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetId", None, None,
                         Gio.DBusCallFlags.NONE, 2000, None)
        later = document(T0 + timedelta(minutes=5), offer_used=False)
        self.standin.emit_snapshot(later)
        self.assertTrue(spin_until(lambda: self.doc()["generated_at"] == later["generated_at"]))
        self.assertEqual([json.loads(doc)["role"] for doc in self.docs if doc], ["primary"] * len(self.docs))

    def test_refresh_replies_reach_the_model(self):
        self.start_standin()
        self.start_dashboard()
        self.model.refresh()   # the stand-in refuses: try again in 40 s
        self.assertTrue(spin_until(lambda: self.model.holds))
        [hold] = self.model.holds
        self.assertEqual((hold["provider"], hold["name"]), ("claude", "Claude"))
        self.assertAlmostEqual(hold["untilMs"], time.time() * 1000 + 40_000, delta=5_000)
        self.assertIn(("Refresh", "claude"), self.standin.calls)
        self.standin.refresh_answer = (True, 0)
        self.model.refresh()
        self.assertTrue(spin_until(lambda: self.model.refreshing))
        self.assertEqual(self.model.holds, [])
        self.standin.emit_snapshot()   # the document after the refresh
        self.assertTrue(spin_until(lambda: not self.model.refreshing))

    def test_a_vanish_gives_saved_data_and_down(self):
        self.start_standin()
        self.start_dashboard()
        self.standin.stop()
        self.assertTrue(spin_until(lambda: self.model.service_state == "down"))
        self.assertFalse(self.model.from_service)
        self.assertEqual((self.doc()["role"], self.doc()["stale"]), ("saved", True))
        self.assertFalse(self.link.has_owner())
        self.assertFalse(self.model.refreshing)

    def test_the_race_the_name_before_the_api(self):
        # The service owns its name, then exports its object (service.py's _main): a client between the two gets
        # UnknownMethod, and the dashboard waits for the API instead of declaring the service down.
        self.start_standin(export_after_s=0.3)
        started = time.monotonic()
        self.start_dashboard()
        self.assertEqual(self.first, (None, CallError("starting", "org.freedesktop.DBus.Error.UnknownMethod")))
        self.assertEqual(self.model.service_state, "starting")
        self.assertEqual(self.model.error_text, "")
        self.assertTrue(spin_until(lambda: self.model.service_state == "up", 2.0 - (time.monotonic() - started)))
        self.assertTrue(self.model.from_service)

    def test_nothing_reaches_the_model_after_close(self):
        self.start_standin()
        self.start_dashboard()
        self.link.close()
        self.link.close()   # a second close does nothing
        self.events.clear()
        self.standin.emit_snapshot(document(T0 + timedelta(minutes=5), offer_used=True))
        self.standin.stop()
        spin_until(lambda: self.events, 0.3)
        self.assertEqual(self.events, [])
        self.assertEqual(self.model.service_state, "up")


class TimersTest(unittest.TestCase):
    def setUp(self):
        self.timers = GLibTimers()
        self.addCleanup(self.timers.close)
        self.fired = []

    def test_start_restart_and_stop(self):
        self.timers.start("a", 0.05, lambda: self.fired.append("a"))
        self.timers.start("b", 0.05, lambda: self.fired.append("b1"))
        self.timers.start("b", 0.1, lambda: self.fired.append("b2"))   # restarts b
        self.timers.start("c", 0.05, lambda: self.fired.append("c"))
        self.timers.stop("c")
        self.timers.stop("never started")
        self.assertTrue(spin_until(lambda: len(self.fired) == 2))
        spin_until(lambda: False, 0.2)
        self.assertEqual(self.fired, ["a", "b2"])   # once each

    def test_a_timer_may_restart_itself(self):
        def again():
            self.fired.append("x")
            if len(self.fired) < 3:
                self.timers.start("x", 0.01, again)

        self.timers.start("x", 0.01, again)
        self.assertTrue(spin_until(lambda: len(self.fired) == 3))
        spin_until(lambda: False, 0.1)
        self.assertEqual(self.fired, ["x", "x", "x"])

    def test_close_stops_every_timer(self):
        for name in ("a", "b"):
            self.timers.start(name, 0.05, lambda name=name: self.fired.append(name))
        self.timers.close()
        spin_until(lambda: False, 0.2)
        self.assertEqual(self.fired, [])

    def test_a_failing_callback_is_logged_by_type(self):
        def fail():
            self.fired.append("fail")
            raise ValueError("a document")

        self.timers.start("retry", 0.01, fail)
        with self.assertLogs("tokenoia.dashboard.link", "WARNING") as logs:
            self.assertTrue(spin_until(lambda: self.fired))
        self.assertEqual(logs.output, ["WARNING:tokenoia.dashboard.link:The dashboard's retry timer failed "
                                       "(ValueError)"])


SETTINGS_XML = """<node><interface name="org.freedesktop.portal.Settings">
  <method name="ReadOne">
    <arg name="namespace" type="s" direction="in"/><arg name="key" type="s" direction="in"/>
    <arg name="value" type="v" direction="out"/>
  </method>
  <method name="Read">
    <arg name="namespace" type="s" direction="in"/><arg name="key" type="s" direction="in"/>
    <arg name="value" type="v" direction="out"/>
  </method>
</interface></node>"""


class FakePortal:
    """org.freedesktop.portal.Desktop's Settings on a connection, thread and main context of its own.

    It records each call as (method, namespace, key). ReadOne answers value, or, with old, the UnknownMethod of a
    portal older than ReadOne; Read answers value inside a second variant. With silent, it answers nothing.
    """

    def __init__(self, address, value=1, old=False, silent=False):
        self.calls = []
        self.held = []
        self._address = address
        self._value = value
        self._old = old
        self._silent = silent
        self._context = GLib.MainContext()
        self._loop = GLib.MainLoop(self._context)
        self._owned = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self):
        self._thread.start()
        if not self._owned.wait(5):
            raise AssertionError("the fake portal could not own its name")

    def stop(self):
        if self._thread.is_alive():
            source = GLib.idle_source_new()
            source.set_callback(lambda *_: self._loop.quit() or GLib.SOURCE_REMOVE)
            source.attach(self._context)
            self._thread.join(5)

    def _serve(self):
        self._context.push_thread_default()
        try:
            connection = connect(self._address)
            [interface] = Gio.DBusNodeInfo.new_for_xml(SETTINGS_XML).interfaces
            registration = connection.register_object_with_closures2("/org/freedesktop/portal/desktop", interface,
                                                                     self._on_call, None, None)
            owner = Gio.bus_own_name_on_connection(connection, "org.freedesktop.portal.Desktop",
                                                   Gio.BusNameOwnerFlags.NONE, lambda *_: self._owned.set(), None)
            self._loop.run()
            Gio.bus_unown_name(owner)
            connection.unregister_object(registration)
            connection.close_sync(None)
        finally:
            self._context.pop_thread_default()

    def _on_call(self, connection, sender, path, interface, method, parameters, invocation):
        self.calls.append((method, *parameters.unpack()))
        if self._silent:
            self.held.append(invocation)
        elif method == "ReadOne" and self._old:
            invocation.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", "No such method 'ReadOne'")
        elif method == "ReadOne":
            invocation.return_value(GLib.Variant("(v)", (GLib.Variant("u", self._value),)))
        else:
            invocation.return_value(GLib.Variant("(v)", (GLib.Variant("v", GLib.Variant("u", self._value)),)))


class PortalTest(unittest.TestCase):
    """The host has a service file for the portal: on the bus of make test-integration, a call made without
    NO_AUTO_START would start the real one."""

    def setUp(self):
        self.address = private_bus(self)
        self.bus = connect(self.address)
        self.addCleanup(self.bus.close_sync, None)

    def portal(self, **options) -> FakePortal:
        portal = FakePortal(self.address, **options)
        portal.start()
        self.addCleanup(portal.stop)
        return portal

    def test_no_bus(self):
        self.assertFalse(read_portal_dark(None))

    def test_no_portal(self):
        started = time.monotonic()
        self.assertFalse(read_portal_dark(self.bus))
        self.assertLess(time.monotonic() - started, 1)

    def test_dark(self):
        portal = self.portal(value=1)
        self.assertTrue(read_portal_dark(self.bus))
        self.assertEqual(portal.calls, [("ReadOne", "org.freedesktop.appearance", "color-scheme")])

    def test_light_or_no_preference(self):
        for value in (0, 2):
            with self.subTest(value=value):
                portal = self.portal(value=value)
                self.assertFalse(read_portal_dark(self.bus))
                portal.stop()

    def test_an_older_portal_answers_read(self):
        portal = self.portal(value=1, old=True)
        self.assertTrue(read_portal_dark(self.bus))
        self.assertEqual([call[0] for call in portal.calls], ["ReadOne", "Read"])

    def test_a_silent_portal_costs_one_timeout(self):
        portal = self.portal(silent=True)
        started = time.monotonic()
        self.assertFalse(read_portal_dark(self.bus, timeout_ms=200))
        self.assertLess(time.monotonic() - started, 1)
        self.assertEqual([call[0] for call in portal.calls], ["ReadOne"])   # no second wait for Read


if __name__ == "__main__":
    unittest.main()
