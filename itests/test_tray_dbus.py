"""TrayItem against a fake org.kde.StatusNotifierWatcher on the private bus of dbus-run-session.

The item runs on the main thread, with a session bus connection of its own, and answers calls only while the default
main context is iterated, so the test reads it with async calls that spin_until waits for, never call_sync. The fake
watcher runs in its own thread, with its own main context and connection, so that it can stop and start without
the item's context in the way.
"""
import os
import threading
import unittest
import warnings
from dataclasses import replace

# Imported at module level, during test discovery: PyGObject 3.56 raises DeprecationWarnings of its own while it
# loads GLib and gi.events, and unittest prints the warnings raised while tests run.
import gi.events  # noqa: F401
from gi.repository import Gio, GLib

from itests.test_notifier_dbus import connect, spin_until
from tokenoia.tray import ITEM_INTERFACE, ITEM_PATH, MENU_INTERFACE, MENU_PATH, TrayItem
from tokenoia.tray_view import REFRESH_ID, SETTINGS_ID, SIZES, TrayContent

WATCHER = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
WATCHER_XML = Gio.DBusNodeInfo.new_for_xml(f"""<node><interface name="{WATCHER}">
  <method name="RegisterStatusNotifierItem"><arg type="s" name="service" direction="in"/></method>
  <property name="IsStatusNotifierHostRegistered" type="b" access="read"/>
</interface></node>""").interfaces[0]
CONTENT = TrayContent("C 34% · X 47%", "Tokenoia", "Claude 5h 34 %<br>Codex weekly 47 %",
                      ("Claude 5h 34 % (resets in 2 h)", "Codex weekly 47 %"), "Active",
                      tuple((s, s, bytes(s * s * 4)) for s in SIZES))


def setUpModule():
    # GLib.MainContext.iteration makes PyGObject 3.56 call asyncio.get_event_loop_policy, which Python 3.14
    # deprecates, and the warning comes back on every call.
    unittest.enterModuleContext(warnings.catch_warnings())
    warnings.filterwarnings("ignore", r"'asyncio\.get_event_loop_policy' is deprecated", DeprecationWarning,
                            r"gi\.events")


def call(connection, destination, path, interface, method, parameters=None, reply_type=None):
    """Call a method with an async Gio call, spinning the default main context until it answers; return the reply."""
    box = []
    connection.call(destination, path, interface, method, parameters,
                    GLib.VariantType(reply_type) if reply_type else None, Gio.DBusCallFlags.NONE, 2000, None,
                    lambda c, result: box.append(result))
    if not spin_until(lambda: box):
        raise AssertionError(f"{method} was not answered")
    return connection.call_finish(box[0])


class FakeWatcher:
    """org.kde.StatusNotifierWatcher on a connection, thread and main context of its own. It records the names
    passed to RegisterStatusNotifierItem and reports a registered host."""

    def __init__(self):
        self.registered: list[str] = []
        self._context = GLib.MainContext()
        self._loop = GLib.MainLoop(self._context)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._owner = 0
        self._acquired = threading.Event()
        self._released = threading.Event()

    def start(self):
        self._thread.start()
        self._wait(self._acquired)

    def stop(self):
        self._call_soon(self._loop.quit)
        self._thread.join(5)

    def release(self):
        """Give up the name, as a restarting watcher does."""
        self._released.clear()
        self._call_soon(lambda: Gio.bus_unown_name(self._owner))
        self._call_soon(self._released.set)
        self._wait(self._released)

    def take(self):
        self._acquired.clear()
        self._call_soon(self._own)
        self._wait(self._acquired)

    def _wait(self, event):
        if not event.wait(5):
            raise AssertionError("the fake watcher did not change its name in time")

    def _call_soon(self, function):
        def dispatch(*_):
            function()
            return GLib.SOURCE_REMOVE

        source = GLib.idle_source_new()
        source.set_callback(dispatch)
        source.attach(self._context)

    def _own(self):
        self._owner = Gio.bus_own_name_on_connection(self._connection, WATCHER, Gio.BusNameOwnerFlags.NONE,
                                                     lambda *_: self._acquired.set(), None)

    def _serve(self):
        self._context.push_thread_default()   # GDBus calls back on the thread-default main context
        try:
            self._connection = connect()
            registration = self._connection.register_object_with_closures2(
                WATCHER_PATH, WATCHER_XML, self._on_call, lambda *_: GLib.Variant("b", True), None)
            self._own()
            self._loop.run()
            Gio.bus_unown_name(self._owner)
            self._connection.unregister_object(registration)
            self._connection.close_sync(None)
        finally:
            self._context.pop_thread_default()

    def _on_call(self, connection, sender, path, interface, method, parameters, invocation):
        self.registered.append(parameters.unpack()[0])
        invocation.return_value(None)


class TrayItemTest(unittest.TestCase):
    def setUp(self):
        self.refreshed = []
        self.settings = []
        self.bus = connect()
        self.addCleanup(self.bus.close_sync, None)
        self.client = connect()
        self.addCleanup(self.client.close_sync, None)
        self.signals = []
        for path, interface in ((ITEM_PATH, ITEM_INTERFACE), (MENU_PATH, MENU_INTERFACE)):
            self.client.signal_subscribe(None, interface, None, path, None, Gio.DBusSignalFlags.NONE,
                                         lambda c, s, p, i, member, params: self.signals.append(
                                             (member, params.unpack())))
        self.tray = TrayItem(self.bus, lambda: self.refreshed.append(True), on_settings=self.settings.append)
        self.addCleanup(self.tray.close)

    def start_watcher(self):
        watcher = FakeWatcher()
        watcher.start()
        self.addCleanup(watcher.stop)
        return watcher

    def item(self, method, parameters=None, reply_type=None):
        return call(self.client, self.tray.name, ITEM_PATH, ITEM_INTERFACE, method, parameters, reply_type)

    def menu(self, method, parameters=None, reply_type=None):
        return call(self.client, self.tray.name, MENU_PATH, MENU_INTERFACE, method, parameters, reply_type)

    def properties(self, interface=ITEM_INTERFACE, path=ITEM_PATH):
        reply = call(self.client, self.tray.name, path, "org.freedesktop.DBus.Properties", "GetAll",
                     GLib.Variant("(s)", (interface,)), "(a{sv})")
        return reply.unpack()[0]

    def test_registers_and_exports(self):
        watcher = self.start_watcher()
        self.tray.update(CONTENT)
        self.assertTrue(spin_until(lambda: watcher.registered))
        self.assertEqual(watcher.registered, [self.tray.name])
        self.assertTrue(spin_until(self.tray.host_available))
        props = self.properties()
        self.assertIs(props["ItemIsMenu"], True)
        self.assertEqual(props["Menu"], MENU_PATH)
        self.assertEqual((props["Category"], props["Id"], props["Title"], props["Status"], props["WindowId"]),
                         ("ApplicationStatus", "tokenoia", "Tokenoia", "Active", 0))
        self.assertEqual(props["ToolTip"], ("", [], "Tokenoia", CONTENT.tooltip_html))
        self.assertEqual([w for w, _, _ in props["IconPixmap"]], list(SIZES))
        self.assertEqual(props["AttentionIconPixmap"], props["IconPixmap"])
        self.assertEqual((props["IconName"], props["XAyatanaLabel"], props["XAyatanaLabelGuide"]),
                         ("", CONTENT.label, CONTENT.label))

    def test_nothing_registered_before_content(self):
        watcher = self.start_watcher()
        self.properties()   # a round trip, by which the item has had the watcher's appearance
        self.assertFalse(spin_until(lambda: watcher.registered, 0.3))
        self.tray.update(CONTENT)
        self.assertTrue(spin_until(lambda: watcher.registered))

    def test_get_layout_rows_and_refresh(self):
        self.tray.update(replace(CONTENT, rows=("Claude_5h 34 %", "Codex weekly 47 %")))
        revision, (root, props, children) = self.menu("GetLayout", GLib.Variant("(iias)", (0, -1, [])),
                                                      "(u(ia{sv}av))").unpack()
        self.assertEqual((root, props["children-display"]), (0, "submenu"))
        kids = [(i, p) for i, p, _ in children]
        self.assertEqual([i for i, _ in kids], [1, 2, 100, REFRESH_ID, SETTINGS_ID])
        self.assertEqual([p["label"] for _, p in kids if "label" in p],
                         ["Claude__5h 34 %", "Codex weekly 47 %", "Refresh", "Settings…"])
        self.assertEqual([p["enabled"] for _, p in kids if "label" in p], [False, False, True, True])
        self.assertEqual(kids[2][1]["type"], "separator")
        self.menu("Event", GLib.Variant("(isvu)", (2, "clicked", GLib.Variant("s", ""), 0)))
        self.menu("Event", GLib.Variant("(isvu)", (REFRESH_ID, "hovered", GLib.Variant("s", ""), 0)))
        self.assertEqual(self.refreshed, [])
        self.menu("Event", GLib.Variant("(isvu)", (REFRESH_ID, "clicked", GLib.Variant("s", ""), 0)))
        self.assertEqual(self.refreshed, [True])

    def test_settings_click_passes_the_latest_token(self):
        self.tray.update(CONTENT)
        self.item("ProvideXdgActivationToken", GLib.Variant("(s)", ("kwin-6",)))
        self.item("ProvideXdgActivationToken", GLib.Variant("(s)", ("kwin-7",)))
        self.menu("Event", GLib.Variant("(isvu)", (SETTINGS_ID, "hovered", GLib.Variant("s", ""), 0)))
        self.assertEqual(self.settings, [])
        self.menu("Event", GLib.Variant("(isvu)", (SETTINGS_ID, "clicked", GLib.Variant("s", ""), 0)))
        self.assertEqual(self.settings, ["kwin-7"])
        self.assertEqual(self.refreshed, [])

    def test_menu_calls(self):
        self.tray.update(CONTENT)
        [(items,)] = [self.menu("GetGroupProperties", GLib.Variant("(aias)", ([], []))).unpack()]
        self.assertEqual([i for i, _ in items], [0, 1, 2, 100, REFRESH_ID, SETTINGS_ID])
        [(items,)] = [self.menu("GetGroupProperties", GLib.Variant("(aias)", ([REFRESH_ID, 7], ["label"]))).unpack()]
        self.assertEqual(items, [(REFRESH_ID, {"label": "Refresh"})])
        self.assertEqual(self.menu("AboutToShow", GLib.Variant("(i)", (0,))).unpack(), (False,))
        self.assertEqual(self.menu("AboutToShowGroup", GLib.Variant("(ai)", ([0],))).unpack(), ([], []))
        self.assertEqual(self.menu("EventGroup", GLib.Variant("(a(isvu))", ([],))).unpack(), ([],))
        self.assertEqual(self.menu("GetProperty", GLib.Variant("(is)", (REFRESH_ID, "label"))).unpack(),
                         ("Refresh",))
        self.assertEqual(self.properties(MENU_INTERFACE, MENU_PATH)["Version"], 3)
        for method in ("Activate", "SecondaryActivate", "ContextMenu"):
            self.item(method, GLib.Variant("(ii)", (1, 2)))
        self.item("Scroll", GLib.Variant("(is)", (1, "vertical")))

    def test_update_emits_only_changes(self):
        self.tray.update(CONTENT)
        self.tray.update(replace(CONTENT, label="C 35% · X 47%"))
        self.properties()   # the reply follows every signal sent before it
        self.assertEqual(self.signals, [("XAyatanaNewLabel", ("C 35% · X 47%", "C 35% · X 47%"))])
        self.signals.clear()
        self.tray.update(replace(CONTENT, label="C 35% · X 47%", status="NeedsAttention", tooltip_html="x",
                                 rows=("only",), pixmaps=CONTENT.pixmaps[:1]))
        self.properties()
        self.assertEqual([name for name, _ in self.signals],
                         ["NewIcon", "NewAttentionIcon", "NewToolTip", "NewStatus", "LayoutUpdated"])
        self.assertEqual(self.signals[3][1], ("NeedsAttention",))
        self.assertEqual(self.signals[4][1], (2, 0))
        self.signals.clear()
        self.tray.update(self.tray._content)
        self.properties()
        self.assertEqual(self.signals, [])

    def test_reregisters_after_watcher_restart(self):
        watcher = self.start_watcher()
        self.tray.update(CONTENT)
        self.assertTrue(spin_until(lambda: len(watcher.registered) == 1))
        watcher.release()
        self.assertTrue(spin_until(lambda: not self.tray.host_available()))
        watcher.take()
        self.assertTrue(spin_until(lambda: len(watcher.registered) == 2))
        self.assertEqual(watcher.registered, [self.tray.name] * 2)

    def test_registers_when_watcher_appears_late(self):
        self.tray.update(CONTENT)
        self.assertFalse(self.tray.host_available())
        watcher = self.start_watcher()
        self.assertTrue(spin_until(lambda: watcher.registered))
        self.assertFalse(spin_until(lambda: len(watcher.registered) > 1, 0.3))
        self.assertEqual(watcher.registered, [self.tray.name])

    def test_token_kept(self):
        self.assertIsNone(self.tray.activation_token)
        self.item("ProvideXdgActivationToken", GLib.Variant("(s)", ("kwin-5",)))
        self.assertEqual(self.tray.activation_token, "kwin-5")

    def test_close_releases_the_name(self):
        self.tray.update(CONTENT)
        self.properties()
        self.tray.close()
        self.assertTrue(spin_until(lambda: not call(
            self.client, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner",
            GLib.Variant("(s)", (self.tray.name,)), "(b)").unpack()[0]))

    def test_a_closed_connection_is_no_lost_name(self):
        # When the session bus stops under the service, the connection closes and the name goes with it. No other
        # process holds the name then, so it isn't reported as one.
        bus = connect()
        tray = TrayItem(bus, lambda: None, pid=4242)
        self.addCleanup(tray.close)
        self.assertTrue(spin_until(lambda: call(
            self.client, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner",
            GLib.Variant("(s)", (tray.name,)), "(b)").unpack()[0]))
        with self.assertLogs("tokenoia.tray", "INFO") as logs:
            bus.close_sync(None)
            self.assertTrue(spin_until(lambda: logs.output))
        self.assertEqual(logs.output, ["INFO:tokenoia.tray:The tray item lost its bus connection"])

    def test_a_name_held_elsewhere_is_reported(self):
        # Another process holding the item's name keeps the item from being shown: that is worth the warning.
        holder, bus = connect(), connect()
        self.addCleanup(holder.close_sync, None)
        self.addCleanup(bus.close_sync, None)
        holder.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "RequestName",
                         GLib.Variant("(su)", ("org.kde.StatusNotifierItem-4243-1", 4)), GLib.VariantType("(u)"),
                         Gio.DBusCallFlags.NONE, 2000, None)   # 4: don't queue
        with self.assertLogs("tokenoia.tray", "WARNING") as logs:
            tray = TrayItem(bus, lambda: None, pid=4243)
            self.addCleanup(tray.close)
            self.assertTrue(spin_until(lambda: logs.output))
        self.assertEqual(logs.output, ["WARNING:tokenoia.tray:The tray item could not own its bus name"])


if __name__ == "__main__":
    unittest.main()
