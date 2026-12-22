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
from tests.test_tray_view import gnome_shows, kde_shows
from tokenoia.tray import ITEM_INTERFACE, ITEM_PATH, MENU_INTERFACE, MENU_PATH, TrayItem
from tokenoia.tray_view import (DASHBOARD_SEPARATOR_ID, OPEN_DASHBOARD_ID, REFRESH_ID, SETTINGS_ID, SIZES, RefreshRow,
                                TrayContent)

WATCHER = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
SHELL = "org.gnome.Shell"
WATCHER_XML = Gio.DBusNodeInfo.new_for_xml(f"""<node><interface name="{WATCHER}">
  <method name="RegisterStatusNotifierItem"><arg type="s" name="service" direction="in"/></method>
  <property name="IsStatusNotifierHostRegistered" type="b" access="read"/>
</interface></node>""").interfaces[0]
CONTENT = TrayContent("C 34% · X 47%", "Tokenoia", "Claude 5h 34 %<br>Codex weekly 47 %",
                      ("Claude 5h 34 % (resets in 2 h)", "Codex weekly 47 %"), "Active",
                      tuple((s, s, bytes(s * s * 4)) for s in SIZES))
ROWS = ("Claude 5h 34 % (resets in 2 h)", "Free_reset_bonus: 3 h left", "Codex credit: 5 h left")
# Changes to ROWS over a few minutes, grouped by what comes before the menu catches up: the countdowns move, an offer
# is added above another, one is marked used, then the last is used and a new one takes its place while no other row
# changes, and the last is used again.
UPDATES = ((("Claude 5h 35 % (resets in 1 h)", "Free_reset_bonus: 2 h left", "Codex credit: 4 h left"),),
           (("Claude 5h 35 % (resets in 1 h)", "New_offer: 9 h", "Free_reset_bonus: 2 h left",
             "Codex credit: 4 h left"),),
           (("Claude 5h 35 % (resets in 1 h)", "New_offer: 9 h", "Codex credit: 4 h left"),),
           (("Claude 5h 35 % (resets in 1 h)", "New_offer: 9 h"),
            ("Claude 5h 35 % (resets in 1 h)", "New_offer: 9 h", "Bonus reset: 6 h")),
           (("Claude 5h 35 % (resets in 1 h)", "New_offer: 9 h"),))
# Rows with "_" that the hosts read differently: at the start, several apart, in runs of two and three, at the end (an
# offer with no expiry); then a row with none. The labels that make each host show them exactly come after.
UNDERSCORED_ROWS = ("_free reset, expires in 3 h", "free_reset_bonus, expires in 5 h",
                    "max__tokens___x, expires in 1 d", "bonus_", "Claude 5h 34 %")
GNOME_LABELS = ("__free reset, expires in 3 h", "free__reset_bonus, expires in 5 h",
                "max___tokens___x, expires in 1 d", "bonus_", "Claude 5h 34 %")
KDE_LABELS = ("__free reset, expires in 3 h", "free__reset__bonus, expires in 5 h",
              "max____tokens______x, expires in 1 d", "bonus__", "Claude 5h 34 %")
# The Refresh row as a wait starts, counts down and ends.
REFRESH_ROWS = (RefreshRow("Refresh in 2 min", False), RefreshRow("Refresh in 1 min", False), RefreshRow())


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


def request_name(connection, name):
    """Own name on connection now, with a call that needs no main context."""
    reply = connection.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                                 "RequestName", GLib.Variant("(su)", (name, 4)), GLib.VariantType("(u)"),
                                 Gio.DBusCallFlags.NONE, 2000, None)   # 4: don't queue
    if reply.unpack() != (1,):   # 1: the primary owner
        raise AssertionError(f"{name} has another owner")


def menu_texts(rows):
    """The text of each top-level item when every row shows exactly (None for the separators)."""
    return ["Open dashboard", None, *rows, None, "Refresh", "Settings…"]


class FakeWatcher:
    """org.kde.StatusNotifierWatcher on a connection, thread and main context of its own. It records the names
    passed to RegisterStatusNotifierItem and reports a registered host. In heard it notes "register" for each of
    those calls and "properties" for each ItemsPropertiesUpdated of the menu, in the order they come: a sender's
    messages reach it in the order they were sent. With shell set, its connection owns org.gnome.Shell before it
    takes the watcher's name, as GNOME Shell's does: the AppIndicator extension owns the watcher's name on the shell's
    own connection."""

    def __init__(self, shell=False):
        self.registered: list[str] = []
        self.heard: list[str] = []
        self._shell = shell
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
        self._call_soon(self._unown)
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

    def _unown(self):
        if self._owner:   # once: a watcher released and never taken again owns nothing at its stop
            Gio.bus_unown_name(self._owner)
            self._owner = 0

    def _serve(self):
        self._context.push_thread_default()   # GDBus calls back on the thread-default main context
        try:
            self._connection = connect()
            registration = self._connection.register_object_with_closures2(
                WATCHER_PATH, WATCHER_XML, self._on_call, lambda *_: GLib.Variant("b", True), None)
            # Subscribed before the name is taken: the bus applies the match first, so no signal sent since is missed.
            subscription = self._connection.signal_subscribe(
                None, MENU_INTERFACE, "ItemsPropertiesUpdated", MENU_PATH, None, Gio.DBusSignalFlags.NONE,
                lambda *_: self.heard.append("properties"))
            if self._shell:
                request_name(self._connection, SHELL)
            self._own()
            self._loop.run()
            self._unown()
            self._connection.signal_unsubscribe(subscription)
            self._connection.unregister_object(registration)
            self._connection.close_sync(None)
        finally:
            self._context.pop_thread_default()

    def _on_call(self, connection, sender, path, interface, method, parameters, invocation):
        self.heard.append("register")   # first: a test that sees the name registered then finds it heard too
        self.registered.append(parameters.unpack()[0])
        invocation.return_value(None)


class AppIndicatorMenu:
    """Reads the item's menu as the AppIndicator extension for GNOME Shell does (dbusMenu.js, as Ubuntu 26.04 ships
    it in gnome-shell-ubuntu-extensions 50). After LayoutUpdated it reads only "type" and "children-display" again,
    and all the properties of the items it doesn't have yet. The items it has change only through
    ItemsPropertiesUpdated, or by a full read when that signal came while the menu was closed. While the menu is
    closed it only notes the signals, and acts on them when the menu opens."""

    def __init__(self, test):
        self._test = test
        self._signals = []
        subscription = test.client.signal_subscribe(
            test.tray.name, MENU_INTERFACE, None, MENU_PATH, None, Gio.DBusSignalFlags.NONE,
            lambda c, s, p, i, member, params: self._signals.append((member, params.unpack())))
        test.addCleanup(test.client.signal_unsubscribe, subscription)
        self.items: dict[int, dict] = {}
        self.children: dict[int, list[int]] = {}
        self.is_open = True
        self._layout_due = self._items_due = False
        self._read_layout()

    def labels(self):
        """The labels of the top-level items, in order, as the item sent them (None for the separator). texts() is
        what GNOME shows."""
        return [self.items[i].get("label") for i in self.children[0]]

    def texts(self):
        """What GNOME shows for the top-level items: each label as _updateLabel turns it (None for the separator)."""
        return [None if label is None else gnome_shows(label) for label in self.labels()]

    def handle_signals(self):
        """Act on the menu signals that came since the last call, in order (_onSignal). While the menu is open, a
        LayoutUpdated starts a layout read that a later one cancels, and its answer comes after the signals already
        sent, so the read is done last."""
        while self._signals:
            member, params = self._signals.pop(0)
            if member == "LayoutUpdated":
                self._layout_due = True
            elif member == "ItemsPropertiesUpdated":
                if self.is_open:
                    self._apply(*params)
                else:
                    self._items_due = True
        if self.is_open and self._layout_due:
            self._read_layout()

    def close(self):
        self.is_open = False

    def open(self):
        """What the extension does when the closed menu opens (the active setter)."""
        if self.is_open:
            return
        self.is_open = True
        if self._layout_due:
            self._read_layout()
        elif self._items_due:
            self._read_properties(list(self.items))
            self._items_due = False

    def _read_layout(self):
        """_layoutUpdateUpdateAsync and _doLayoutUpdate: the items it has get only the two properties asked for."""
        _revision, root = self._test.menu("GetLayout", GLib.Variant("(iias)", (0, -1, ["type", "children-display"])),
                                          "(u(ia{sv}av))").unpack()
        to_read = []

        def walk(item):
            item_id, props, children = item
            for child in children:
                walk(child)
            had = item_id in self.items
            self.items.setdefault(item_id, {}).update(props)
            self.children[item_id] = [child[0] for child in children]
            if not had or self._items_due:
                to_read.append(item_id)

        walk(root)
        kept, todo = set(), [0]   # _gcItems
        while todo:
            kept.add(item_id := todo.pop())
            todo.extend(self.children.get(item_id, []))
        self.items = {i: p for i, p in self.items.items() if i in kept}
        self.children = {i: c for i, c in self.children.items() if i in kept}
        self._layout_due = self._items_due = False
        if to_read:
            self._read_properties(to_read)

    def _read_properties(self, ids):
        """_requestProperties: every property of these items, read again from scratch."""
        (found,) = self._test.menu("GetGroupProperties", GLib.Variant("(aias)", (ids, []))).unpack()
        for item_id, props in found:
            if item_id in self.items:
                self.items[item_id] = dict(props)

    def _apply(self, updated, removed):
        """_onPropertiesUpdated: the new values come in the signal; items it doesn't have are skipped."""
        for item_id, props in updated:
            if item_id in self.items:
                self.items[item_id].update(props)
        for item_id, names in removed:
            for name in names:
                self.items.get(item_id, {}).pop(name, None)


class TrayItemTest(unittest.TestCase):
    def setUp(self):
        self.refreshed = []
        self.settings = []
        self.dashboard = []
        self.bus = connect()
        self.addCleanup(self.bus.close_sync, None)
        self.client = connect()
        self.addCleanup(self.client.close_sync, None)
        self.signals = []
        for path, interface in ((ITEM_PATH, ITEM_INTERFACE), (MENU_PATH, MENU_INTERFACE)):
            self.client.signal_subscribe(None, interface, None, path, None, Gio.DBusSignalFlags.NONE,
                                         lambda c, s, p, i, member, params: self.signals.append(
                                             (member, params.unpack())))
        self.tray = TrayItem(self.bus, lambda: self.refreshed.append(True), on_settings=self.settings.append,
                             on_dashboard=self.dashboard.append)
        self.addCleanup(self.tray.close)
        # The item asks for its name asynchronously: a call to the name before the bus has given it fails with
        # ServiceUnknown. Asking on the client's connection also puts its signal subscriptions in place first.
        self.assertTrue(spin_until(lambda: self.has_owner(self.tray.name)))

    def has_owner(self, name):
        return call(self.client, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                    "NameHasOwner", GLib.Variant("(s)", (name,)), "(b)").unpack()[0]

    def start_watcher(self, shell=False):
        watcher = FakeWatcher(shell)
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

    def shown(self):
        """The labels of the top-level items as the item gives them now (None for the separator)."""
        _revision, (_root, _props, children) = self.menu("GetLayout", GLib.Variant("(iias)", (0, -1, [])),
                                                         "(u(ia{sv}av))").unpack()
        return [props.get("label") for _id, props, _children in children]

    def round_trip(self):
        """A call the item answers after every signal it sent before it."""
        call(self.client, self.tray.name, MENU_PATH, "org.freedesktop.DBus.Peer", "Ping")

    def label_updates(self):
        """The updated properties of each ItemsPropertiesUpdated received, in order."""
        return [args[0] for member, args in self.signals if member == "ItemsPropertiesUpdated"]

    def follow_rows(self, menu_open):
        watcher = self.start_watcher(shell=True)
        self.tray.update(replace(CONTENT, rows=ROWS))
        self.assertTrue(spin_until(lambda: watcher.registered))   # the rows are labelled for GNOME from now on
        self.round_trip()   # the labels resent for GNOME arrive now, before the menu below listens
        menu = AppIndicatorMenu(self)
        self.assertEqual(menu.labels(), self.shown())
        self.assertEqual(menu.texts(), menu_texts(ROWS))
        for updates in UPDATES:
            if not menu_open:
                menu.close()
            for rows in updates:
                self.tray.update(replace(CONTENT, rows=rows))
            self.round_trip()
            menu.handle_signals()
            menu.open()
            self.assertEqual(menu.labels(), self.shown(), updates)
            self.assertEqual(menu.texts(), menu_texts(updates[-1]), updates)

    def assert_row_labels(self, labels, shows):
        """Assert that the rows of UNDERSCORED_ROWS have these labels in GetLayout, GetGroupProperties and, once they
        move up, ItemsPropertiesUpdated, and that a host that reads a label as shows() does shows each row exactly."""
        self.assertEqual([shows(label) for label in labels], list(UNDERSCORED_ROWS))
        ids = list(range(1, len(labels) + 1))
        self.assertEqual(self.shown()[2:-3], list(labels))
        (items,) = self.menu("GetGroupProperties", GLib.Variant("(aias)", (ids, ["label"]))).unpack()
        self.assertEqual(items, [(i, {"label": label}) for i, label in zip(ids, labels)])
        self.signals.clear()
        self.tray.update(replace(CONTENT, rows=UNDERSCORED_ROWS[1:]))   # the first offer is used: the rest move up
        self.round_trip()
        self.assertEqual(self.signals, [("LayoutUpdated", (2, 0)), ("ItemsPropertiesUpdated", (
            [(i, {"label": label}) for i, label in enumerate(labels[1:], start=1)], []))])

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
        self.assertEqual([i for i, _ in kids],
                         [OPEN_DASHBOARD_ID, DASHBOARD_SEPARATOR_ID, 1, 2, 100, REFRESH_ID, SETTINGS_ID])
        self.assertEqual([p["label"] for _, p in kids if "label" in p],
                         ["Open dashboard", "Claude__5h 34 %", "Codex weekly 47 %", "Refresh", "Settings…"])
        self.assertEqual([p["enabled"] for _, p in kids if "label" in p], [True, False, False, True, True])
        self.assertEqual((kids[1][1]["type"], kids[4][1]["type"]), ("separator", "separator"))
        self.menu("Event", GLib.Variant("(isvu)", (2, "clicked", GLib.Variant("s", ""), 0)))
        self.menu("Event", GLib.Variant("(isvu)", (REFRESH_ID, "hovered", GLib.Variant("s", ""), 0)))
        self.assertEqual(self.refreshed, [])
        self.menu("Event", GLib.Variant("(isvu)", (REFRESH_ID, "clicked", GLib.Variant("s", ""), 0)))
        self.assertEqual(self.refreshed, [True])
        self.assertEqual(self.dashboard, [])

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
        self.assertEqual([i for i, _ in items],
                         [0, OPEN_DASHBOARD_ID, DASHBOARD_SEPARATOR_ID, 1, 2, 100, REFRESH_ID, SETTINGS_ID])
        [(items,)] = [self.menu("GetGroupProperties", GLib.Variant("(aias)", ([REFRESH_ID, 7], ["label"]))).unpack()]
        self.assertEqual(items, [(REFRESH_ID, {"label": "Refresh"})])
        self.assertEqual(self.menu("AboutToShow", GLib.Variant("(i)", (0,))).unpack(), (False,))
        self.assertEqual(self.menu("AboutToShowGroup", GLib.Variant("(ai)", ([0],))).unpack(), ([], []))
        self.assertEqual(self.menu("EventGroup", GLib.Variant("(a(isvu))", ([],))).unpack(), ([],))
        self.assertEqual(self.menu("GetProperty", GLib.Variant("(is)", (REFRESH_ID, "label"))).unpack(),
                         ("Refresh",))
        self.assertEqual(self.menu("GetProperty", GLib.Variant("(is)", (OPEN_DASHBOARD_ID, "label"))).unpack(),
                         ("Open dashboard",))
        self.assertEqual(self.properties(MENU_INTERFACE, MENU_PATH)["Version"], 3)
        self.item("ContextMenu", GLib.Variant("(ii)", (1, 2)))
        self.item("Scroll", GLib.Variant("(is)", (1, "vertical")))
        self.assertEqual(self.dashboard, [])   # neither opens anything

    def test_activate_and_the_row_open_the_dashboard_with_the_latest_token(self):
        # GNOME's extension provides a fresh token right before each of these calls; none is ever used twice.
        self.tray.update(CONTENT)
        self.item("ProvideXdgActivationToken", GLib.Variant("(s)", ("gnome-1",)))
        self.item("ProvideXdgActivationToken", GLib.Variant("(s)", ("gnome-2",)))
        self.item("Activate", GLib.Variant("(ii)", (10, 20)))   # a double click
        self.assertEqual(self.dashboard, ["gnome-2"])
        self.assertIsNone(self.tray.activation_token)
        self.item("Activate", GLib.Variant("(ii)", (10, 20)))   # no fresh token came
        self.item("ProvideXdgActivationToken", GLib.Variant("(s)", ("gnome-3",)))
        self.item("SecondaryActivate", GLib.Variant("(ii)", (10, 20)))   # a middle click
        self.item("ProvideXdgActivationToken", GLib.Variant("(s)", ("gnome-4",)))
        self.menu("Event", GLib.Variant("(isvu)", (OPEN_DASHBOARD_ID, "hovered", GLib.Variant("s", ""), 0)))
        self.assertEqual(self.dashboard, ["gnome-2", None, "gnome-3"])
        self.menu("Event", GLib.Variant("(isvu)", (OPEN_DASHBOARD_ID, "clicked", GLib.Variant("s", ""), 0)))
        self.assertEqual(self.dashboard, ["gnome-2", None, "gnome-3", "gnome-4"])
        self.menu("Event", GLib.Variant("(isvu)", (SETTINGS_ID, "clicked", GLib.Variant("s", ""), 0)))
        self.assertEqual(self.settings, [None])   # the row took the token
        self.assertEqual(self.refreshed, [])

    def test_a_failing_dashboard_is_logged_and_answered(self):
        def fail(token):
            raise RuntimeError(f"failed with {token}")

        bus = connect()
        self.addCleanup(bus.close_sync, None)
        tray = TrayItem(bus, lambda: None, pid=4244, on_dashboard=fail)
        self.addCleanup(tray.close)
        unique = bus.get_unique_name()   # the item answers there before it owns its name
        with self.assertLogs("tokenoia.tray", "WARNING") as logs:
            call(self.client, unique, ITEM_PATH, ITEM_INTERFACE, "ProvideXdgActivationToken",
                 GLib.Variant("(s)", ("secret-token",)))
            call(self.client, unique, ITEM_PATH, ITEM_INTERFACE, "Activate", GLib.Variant("(ii)", (0, 0)))
        self.assertEqual(logs.output,
                         ["WARNING:tokenoia.tray:Opening the dashboard from the tray failed (RuntimeError)"])

    def test_the_first_content_goes_as_a_change_to_a_host_that_read_the_item(self):
        # GNOME's extension also searches the bus for items, and keeps what it read. If it read the item before its
        # first content, Status "Passive" hid it: the first content goes to it as a change too.
        self.assertEqual(self.properties()["Status"], "Passive")
        self.assertEqual(self.shown(), menu_texts(()))
        self.tray.update(CONTENT)
        self.properties()   # the reply follows every signal sent before it
        self.assertEqual(self.signals, [("NewIcon", ()), ("NewAttentionIcon", ()), ("NewToolTip", ()),
                                        ("XAyatanaNewLabel", (CONTENT.label, CONTENT.label)),
                                        ("NewStatus", ("Active",)), ("LayoutUpdated", (2, 0))])
        self.assertEqual(self.shown(), menu_texts(CONTENT.rows))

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
                         ["NewIcon", "NewAttentionIcon", "NewToolTip", "NewStatus", "LayoutUpdated",
                          "ItemsPropertiesUpdated"])
        self.assertEqual(self.signals[3][1], ("NeedsAttention",))
        self.assertEqual(self.signals[4][1], (2, 0))
        self.assertEqual(self.signals[5][1], ([(1, {"label": "only"})], []))
        self.signals.clear()
        self.tray.update(self.tray._content)
        self.properties()
        self.assertEqual(self.signals, [])

    def test_changed_rows_are_sent_with_their_new_labels(self):
        self.tray.update(replace(CONTENT, rows=("Claude 5h 34 %", "Codex weekly 47 %")))
        self.tray.update(replace(CONTENT, rows=("Claude 5h 34 %", "Codex weekly_all 48 %")))
        self.round_trip()
        self.assertEqual(self.signals, [("LayoutUpdated", (2, 0)),
                                        ("ItemsPropertiesUpdated", ([(2, {"label": "Codex weekly__all 48 %"})], []))])
        self.signals.clear()
        self.tray.update(replace(CONTENT, rows=("Claude 5h 34 %", "Codex weekly_all 48 %", "Offer: 3 h left")))
        self.round_trip()   # a row added at the end is sent too: the host may still hold its id from earlier rows
        self.assertEqual(self.signals, [("LayoutUpdated", (3, 0)),
                                        ("ItemsPropertiesUpdated", ([(3, {"label": "Offer: 3 h left"})], []))])
        self.signals.clear()
        self.tray.update(replace(CONTENT, rows=("Claude 5h 34 %", "Codex weekly_all 48 %")))
        self.round_trip()   # a row removed at the end changes no other row: the host drops it with the layout
        self.assertEqual(self.signals, [("LayoutUpdated", (4, 0))])

    def test_a_changed_refresh_row_is_sent_in_place(self):
        # It keeps its id: GNOME's extension takes its label and state from ItemsPropertiesUpdated, and KDE's host
        # reads the menu again after LayoutUpdated.
        self.tray.update(CONTENT)
        waiting = replace(CONTENT, refresh=REFRESH_ROWS[0])
        self.tray.update(waiting)
        self.round_trip()
        self.assertEqual(self.signals, [("LayoutUpdated", (2, 0)), ("ItemsPropertiesUpdated", (
            [(REFRESH_ID, {"label": "Refresh in 2 min", "enabled": False})], []))])
        _revision, (_root, _props, children) = self.menu(
            "GetLayout", GLib.Variant("(iias)", (0, -1, ["label", "enabled"])), "(u(ia{sv}av))").unpack()
        self.assertEqual([props for i, props, _ in children if i == REFRESH_ID],
                         [{"label": "Refresh in 2 min", "enabled": False}])
        self.signals.clear()
        moved = replace(waiting, rows=("Claude 5h 35 % (resets in 2 h)", "Codex weekly 47 %"))
        self.tray.update(moved)
        self.tray.update(replace(moved, label="C 35% · X 47%"))
        self.round_trip()   # the Refresh row didn't change: no signal lists it
        self.assertEqual(self.signals, [("LayoutUpdated", (3, 0)), ("ItemsPropertiesUpdated", (
            [(1, {"label": "Claude 5h 35 % (resets in 2 h)"})], [])), ("XAyatanaNewLabel", ("C 35% · X 47%",) * 2)])
        self.signals.clear()
        self.tray.update(replace(moved, label="C 35% · X 47%", refresh=RefreshRow()))   # the wait is over
        self.round_trip()
        self.assertEqual(self.signals, [("LayoutUpdated", (4, 0)), ("ItemsPropertiesUpdated", (
            [(REFRESH_ID, {"label": "Refresh", "enabled": True})], []))])

    def test_a_gnome_menu_follows_the_refresh_row(self):
        self.tray.update(CONTENT)
        menu = AppIndicatorMenu(self)
        for menu_open in (True, False):
            for row in REFRESH_ROWS:
                if not menu_open:
                    menu.close()
                self.tray.update(replace(CONTENT, refresh=row))
                self.round_trip()
                menu.handle_signals()
                menu.open()
                self.assertEqual({name: menu.items[REFRESH_ID][name] for name in ("label", "enabled")},
                                 {"label": row.label, "enabled": row.enabled}, (menu_open, row))

    def test_an_open_gnome_menu_follows_the_rows(self):
        self.follow_rows(menu_open=True)

    def test_a_closed_gnome_menu_catches_up_when_opened(self):
        self.follow_rows(menu_open=False)

    def test_gnome_shell_shows_each_row_exactly(self):
        # GNOME's extension owns the watcher's name on GNOME Shell's own connection, the owner of org.gnome.Shell.
        watcher = self.start_watcher(shell=True)
        self.tray.update(replace(CONTENT, rows=UNDERSCORED_ROWS))
        self.assertTrue(spin_until(lambda: watcher.registered))   # once the item knows the host
        self.assert_row_labels(GNOME_LABELS, gnome_shows)

    def test_registers_only_once_it_knows_the_host(self):
        # A host reads the labels when the item registers, so the labels for GNOME go out before the registration,
        # also when the first content comes while the question about the host is still unanswered.
        asked = []
        self.tray._check_host = asked.append   # holds the question back: the test asks it below
        watcher = self.start_watcher(shell=True)
        self.assertTrue(spin_until(lambda: asked))
        self.tray.update(replace(CONTENT, rows=UNDERSCORED_ROWS))   # labelled as for KDE until the item knows the host
        self.assertFalse(spin_until(lambda: watcher.registered, timeout=0.3))
        TrayItem._check_host(self.tray, asked[0])
        self.assertTrue(spin_until(lambda: watcher.registered))
        self.assertEqual(watcher.heard, ["properties", "register"])

    def test_kde_shows_each_row_exactly(self):
        # A GNOME Shell on the bus that doesn't own the watcher's name changes nothing: every "_" is doubled.
        shell = connect()
        self.addCleanup(shell.close_sync, None)
        request_name(shell, SHELL)
        watcher = self.start_watcher()
        self.tray.update(replace(CONTENT, rows=UNDERSCORED_ROWS))
        self.assertTrue(spin_until(lambda: watcher.registered))
        self.assert_row_labels(KDE_LABELS, kde_shows)

    def test_a_watcher_that_comes_back_is_asked_about_again(self):
        self.tray.update(replace(CONTENT, rows=UNDERSCORED_ROWS))
        # GNOME's extension can read the menu before the item knows its host: it also searches the bus for items.
        menu = AppIndicatorMenu(self)
        self.assertEqual(menu.labels()[2:-3], list(KDE_LABELS))   # no watcher yet: labelled as for KDE
        kde = self.start_watcher()
        self.assertTrue(spin_until(lambda: kde.registered))
        self.round_trip()
        self.assertEqual(self.label_updates(), [])   # the labels were right already
        kde.stop()
        gnome = self.start_watcher(shell=True)   # GNOME's extension, enabled after the other watcher left
        self.assertTrue(spin_until(lambda: gnome.registered))
        self.round_trip()
        # Rows 1 and 5 read alike on both hosts, so only the others are sent again.
        self.assertEqual(self.label_updates(), [[(i, {"label": GNOME_LABELS[i - 1]}) for i in (2, 3, 4)]])
        menu.handle_signals()
        self.assertEqual(menu.labels(), self.shown())
        self.assertEqual(menu.texts(), menu_texts(UNDERSCORED_ROWS))
        gnome.stop()
        self.signals.clear()
        kde = self.start_watcher()
        self.assertTrue(spin_until(lambda: kde.registered))
        self.round_trip()
        self.assertEqual(self.label_updates(), [[(i, {"label": KDE_LABELS[i - 1]}) for i in (2, 3, 4)]])
        self.assertEqual(self.shown()[2:-3], list(KDE_LABELS))

    def test_an_answer_about_a_watcher_gone_is_dropped(self):
        # GNOME's watcher leaves and another comes before the item has its answer about the first. That answer, a
        # GNOME host, is about a watcher gone: the item registers with the new one, labelled for it alone.
        self.tray.update(replace(CONTENT, rows=UNDERSCORED_ROWS))
        gnome = self.start_watcher(shell=True)
        gnome.release()   # the watcher's name only: its connection keeps org.gnome.Shell
        kde = self.start_watcher()   # before the item's main context runs, so the two questions overlap
        self.assertTrue(spin_until(lambda: kde.registered))
        self.round_trip()
        self.assertEqual(kde.heard, ["register"])
        self.assertEqual(self.label_updates(), [])

    def test_the_dashboard_row_stays_first_and_unchanged(self):
        # 103 and 104 are the same in every menu, so no update lists them: only the glance rows change.
        self.tray.update(CONTENT)
        self.tray.update(replace(CONTENT, rows=("Claude 5h 35 % (resets in 2 h)", "Codex weekly 47 %")))
        self.tray.update(replace(CONTENT, rows=("only",)))
        _, (_, _, children) = self.menu("GetLayout", GLib.Variant("(iias)", (0, -1, [])), "(u(ia{sv}av))").unpack()
        self.assertEqual([i for i, _, _ in children],
                         [OPEN_DASHBOARD_ID, DASHBOARD_SEPARATOR_ID, 1, 100, REFRESH_ID, SETTINGS_ID])
        listed = {i for member, args in self.signals if member == "ItemsPropertiesUpdated"
                  for i, _ in [*args[0], *args[1]]}   # (updated properties, removed properties)
        self.assertFalse(listed & {OPEN_DASHBOARD_ID, DASHBOARD_SEPARATOR_ID})

    def test_reregisters_after_watcher_restart(self):
        watcher = self.start_watcher()
        self.tray.update(CONTENT)
        self.assertTrue(spin_until(lambda: len(watcher.registered) == 1))
        watcher.release()
        self.assertTrue(spin_until(lambda: not self.tray.host_available()))
        watcher.take()
        self.assertTrue(spin_until(lambda: len(watcher.registered) == 2))
        self.assertEqual(watcher.registered, [self.tray.name] * 2)

    def test_a_host_once_there_stays_seen(self):
        # GNOME Shell switches its AppIndicator extension off while the screen is locked, and the watcher leaves with
        # it. The host was there all the same, so the service sends no "No tray found" for its absence.
        self.tray.update(CONTENT)
        self.assertFalse(self.tray.host_seen())
        watcher = self.start_watcher()
        self.assertTrue(spin_until(self.tray.host_available))
        self.assertTrue(self.tray.host_seen())
        watcher.release()
        self.assertTrue(spin_until(lambda: not self.tray.host_available()))
        self.assertTrue(self.tray.host_seen())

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
