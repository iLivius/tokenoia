"""The tray item: an org.kde.StatusNotifierItem with a com.canonical.dbusmenu, written with Gio.

TrayItem exports what Task 7's TrayContent says (icon pixmaps, tooltip, label, menu rows, the Refresh row) and
registers with the StatusNotifierWatcher each time that appears, so a restarted plasmashell gets the item again. It
registers only once it has content, so no empty icon ever shows. Plasmashell reads every property once at
registration and again only after a New* signal, so update() emits a signal for each part that changed and for
nothing else. What plasmashell asks and does is from the Phase 0 check on the real tray (spec 5 and 7.2). GNOME's
AppIndicator extension reads only "type" and "children-display" again after LayoutUpdated, and the properties of the
items it doesn't have yet, so the rows it already shows, and the Refresh row, get their new text only from
ItemsPropertiesUpdated (dbusMenu.js in gnome-shell-extension-appindicator). Logs carry call names only, never the
tooltip or the rows: a row can carry an offer title the user typed.

GNOME's extension also reads the "_" in a label its own way, so the rows are labelled for the host (menu_label). The
extension runs inside GNOME Shell and owns the watcher's name on the shell's own connection, so each time a watcher
appears the item asks the bus who owns org.gnome.Shell, and the host is GNOME's when that is the watcher's owner. It
registers only once the answer is in, so the host reads the right labels from the start, and it resends the row
labels that an answer changes.
"""
import logging
import os
from collections.abc import Callable

from gi.repository import Gio, GLib

from tokenoia.tray_view import (DASHBOARD_SEPARATOR_ID, OPEN_DASHBOARD_ID, REFRESH_ID, SETTINGS_ID, TrayContent,
                                menu_label)

log = logging.getLogger(__name__)

WATCHER_NAME = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
ITEM_PATH = "/StatusNotifierItem"
ITEM_INTERFACE = "org.kde.StatusNotifierItem"
MENU_PATH = "/MenuBar"
MENU_INTERFACE = "com.canonical.dbusmenu"
SEPARATOR_ID = 100
GNOME_SHELL_NAME = "org.gnome.Shell"
_BUS = "org.freedesktop.DBus"
_BUS_PATH = "/org/freedesktop/DBus"


def _arg(type_: str, name: str, direction: str = "in") -> str:
    return f'<arg type="{type_}" name="{name}" direction="{direction}"/>'


_ITEM_PROPERTIES = (
    ("Category", "s"), ("Id", "s"), ("Title", "s"), ("Status", "s"), ("WindowId", "i"), ("IconName", "s"),
    ("IconPixmap", "a(iiay)"), ("OverlayIconName", "s"), ("OverlayIconPixmap", "a(iiay)"),
    ("AttentionIconName", "s"), ("AttentionIconPixmap", "a(iiay)"), ("AttentionMovieName", "s"),
    ("ToolTip", "(sa(iiay)ss)"), ("ItemIsMenu", "b"), ("Menu", "o"), ("IconThemePath", "s"),
    ("XAyatanaLabel", "s"), ("XAyatanaLabelGuide", "s"), ("XAyatanaOrderingIndex", "u"))

ITEM_XML = f"""<node><interface name="{ITEM_INTERFACE}">
  {"".join(f'<property name="{n}" type="{t}" access="read"/>' for n, t in _ITEM_PROPERTIES)}
  {"".join(f'<method name="{m}">{_arg("i", "x")}{_arg("i", "y")}</method>'
           for m in ("ContextMenu", "Activate", "SecondaryActivate"))}
  <method name="Scroll">{_arg("i", "delta")}{_arg("s", "orientation")}</method>
  <method name="ProvideXdgActivationToken">{_arg("s", "token")}</method>
  <signal name="NewTitle"/><signal name="NewIcon"/><signal name="NewAttentionIcon"/>
  <signal name="NewOverlayIcon"/><signal name="NewToolTip"/>
  <signal name="NewStatus"><arg type="s" name="status"/></signal>
  <signal name="XAyatanaNewLabel"><arg type="s" name="label"/><arg type="s" name="guide"/></signal>
</interface></node>"""

MENU_XML = f"""<node><interface name="{MENU_INTERFACE}">
  <property name="Version" type="u" access="read"/>
  <property name="TextDirection" type="s" access="read"/>
  <property name="Status" type="s" access="read"/>
  <property name="IconThemePath" type="as" access="read"/>
  <method name="GetLayout">{_arg("i", "parentId")}{_arg("i", "recursionDepth")}{_arg("as", "propertyNames")}
    {_arg("u", "revision", "out")}{_arg("(ia{sv}av)", "layout", "out")}</method>
  <method name="GetGroupProperties">{_arg("ai", "ids")}{_arg("as", "propertyNames")}
    {_arg("a(ia{sv})", "properties", "out")}</method>
  <method name="GetProperty">{_arg("i", "id")}{_arg("s", "name")}{_arg("v", "value", "out")}</method>
  <method name="Event">{_arg("i", "id")}{_arg("s", "eventId")}{_arg("v", "data")}{_arg("u", "timestamp")}</method>
  <method name="EventGroup">{_arg("a(isvu)", "events")}{_arg("ai", "idErrors", "out")}</method>
  <method name="AboutToShow">{_arg("i", "id")}{_arg("b", "needUpdate", "out")}</method>
  <method name="AboutToShowGroup">{_arg("ai", "ids")}{_arg("ai", "updatesNeeded", "out")}
    {_arg("ai", "idErrors", "out")}</method>
  <signal name="ItemsPropertiesUpdated"><arg type="a(ia{{sv}})" name="updatedProps"/>
    <arg type="a(ias)" name="removedProps"/></signal>
  <signal name="LayoutUpdated"><arg type="u" name="revision"/><arg type="i" name="parent"/></signal>
  <signal name="ItemActivationRequested"><arg type="i" name="id"/><arg type="u" name="timestamp"/></signal>
</interface></node>"""

_NO_CONTENT = TrayContent("", "Tokenoia", "", (), "Passive", ())
_V = GLib.Variant


def _remote_error(e: GLib.Error) -> str:
    return f"{Gio.DBusError.get_remote_error(e) or e.domain} ({e.code})"


def _item_properties(item_id: int, content: TrayContent, gnome: bool) -> dict[str, GLib.Variant] | None:
    """The dbusmenu properties of one item, with the rows labelled for GNOME's extension when gnome is set, or None
    for an id the menu doesn't have."""
    if item_id == 0:
        return {"children-display": _V("s", "submenu")}
    if item_id == OPEN_DASHBOARD_ID:
        return {"label": _V("s", "Open dashboard"), "enabled": _V("b", True), "visible": _V("b", True)}
    if item_id == DASHBOARD_SEPARATOR_ID:
        return {"type": _V("s", "separator"), "visible": _V("b", True)}
    if item_id == SEPARATOR_ID:
        return {"type": _V("s", "separator"), "visible": _V("b", True)}
    if item_id == REFRESH_ID:
        return {"label": _V("s", content.refresh.label), "enabled": _V("b", content.refresh.enabled),
                "visible": _V("b", True)}
    if item_id == SETTINGS_ID:
        return {"label": _V("s", "Settings…"), "enabled": _V("b", True), "visible": _V("b", True)}
    if 1 <= item_id <= len(content.rows):
        return {"label": _V("s", menu_label(content.rows[item_id - 1], gnome=gnome)), "enabled": _V("b", False),
                "visible": _V("b", True)}
    return None


def _pick(props: dict[str, GLib.Variant], names: list[str]) -> dict[str, GLib.Variant]:
    return {k: v for k, v in props.items() if k in names} if names else props


class TrayItem:
    """Exports the item and its menu on connection, owns org.kde.StatusNotifierItem-<pid>-1 and registers it.

    Calls are dispatched on the main context that was the thread default when the item was made. on_refresh runs
    when "Refresh" is clicked, and on_settings, with the latest activation token, when "Settings…" is. on_dashboard,
    with that token, runs when "Open dashboard" is clicked and on Activate and SecondaryActivate: a double and a
    middle click on GNOME. The host sends a fresh token right before each of these, so each takes the token once.
    A failure in any of them is logged.
    """

    def __init__(self, connection: Gio.DBusConnection, on_refresh: Callable[[], None],
                 on_settings: Callable[[str | None], None] = lambda token: None, pid: int | None = None, *,
                 on_dashboard: Callable[[str | None], None] = lambda token: None) -> None:
        self._connection = connection
        self._on_refresh = on_refresh
        self._on_settings = on_settings
        self._on_dashboard = on_dashboard
        self.name = f"org.kde.StatusNotifierItem-{pid if pid is not None else os.getpid()}-1"
        self.activation_token: str | None = None
        self._content: TrayContent | None = None
        # A host read the item, or its menu, before the first content: GNOME's extension does when its search of the
        # bus finds the item first. It keeps what it read, so the first content goes to it as a change.
        self._read_before_content = False
        self._menu_read_before_content = False
        # Built once per update: packing the pixmaps takes long, and GetAll asks for each property in turn.
        self._properties = self._sni_properties(_NO_CONTENT)
        self._revision = 1
        self._owned = False
        self._watcher_present = False
        self._host_registered = False
        self._host_seen = False    # a watcher has reported a registered host since the item was made
        self._registered = False   # registered with the current watcher
        self._gnome_host = False   # the rows are labelled for GNOME Shell's AppIndicator extension (menu_label)
        self._host_known = False   # the host check for the current watcher has answered
        self._host_checks = 0      # host checks started: the answer to an older one is about a watcher gone since
        self._closed = False
        item_info = Gio.DBusNodeInfo.new_for_xml(ITEM_XML).interfaces[0]
        menu_info = Gio.DBusNodeInfo.new_for_xml(MENU_XML).interfaces[0]
        self._registrations = [
            connection.register_object_with_closures2(ITEM_PATH, item_info, self._on_item_call,
                                                      self._get_item_property, None),
            connection.register_object_with_closures2(MENU_PATH, menu_info, self._on_menu_call,
                                                      self._get_menu_property, None)]
        self._own_id = Gio.bus_own_name_on_connection(connection, self.name, Gio.BusNameOwnerFlags.NONE,
                                                      self._on_name_acquired, self._on_name_lost)
        self._watch_id = Gio.bus_watch_name_on_connection(connection, WATCHER_NAME, Gio.BusNameWatcherFlags.NONE,
                                                          self._on_watcher_appeared, self._on_watcher_vanished)
        # The host can register after the watcher is there (GNOME's extension, a restarted panel): read it again.
        self._subscription = connection.signal_subscribe(WATCHER_NAME, WATCHER_NAME, None, WATCHER_PATH, None,
                                                         Gio.DBusSignalFlags.NONE, self._on_watcher_signal)

    # --- the public surface

    def host_available(self) -> bool:
        """Whether a watcher is present and reports a registered host."""
        return self._watcher_present and self._host_registered

    def host_seen(self) -> bool:
        """Whether a host has been available at any time since the item was made. It stays true when the host goes:
        GNOME Shell switches its AppIndicator extension off while the screen is locked, and the watcher leaves."""
        return self._host_seen

    def update(self, content: TrayContent) -> None:
        """Show content and signal each part that changed since the last update."""
        old, self._content = self._content, content
        self._properties = self._sni_properties(content)
        if old is None:
            self._signal_first_content(content)
            self._register()   # the first content: plasmashell will read it all at registration
            return
        if content.pixmaps != old.pixmaps:
            self._emit_item("NewIcon")
            self._emit_item("NewAttentionIcon")
        if (content.tooltip_title, content.tooltip_html) != (old.tooltip_title, old.tooltip_html):
            self._emit_item("NewToolTip")
        if content.label != old.label:
            self._emit_item("XAyatanaNewLabel", _V("(ss)", (content.label, content.label)))
        if content.status != old.status:
            self._emit_item("NewStatus", _V("(s)", (content.status,)))
        if content.rows != old.rows or content.refresh != old.refresh:
            self._revision += 1
            self._emit(MENU_PATH, MENU_INTERFACE, "LayoutUpdated", _V("(ui)", (self._revision, 0)))
            # Row ids are positions, so a row added or removed above changes the text of the ids below it. Rows added
            # at the end are sent too: a host can still hold their ids from earlier rows, as GNOME's extension does
            # when it didn't read the layout in between (its menu was closed, or a newer LayoutUpdated came first).
            changed = [(i, {"label": _V("s", menu_label(row, gnome=self._gnome_host))})
                       for i, row in enumerate(content.rows, start=1) if i > len(old.rows) or row != old.rows[i - 1]]
            # The Refresh row keeps its id while its label and enabled state change in place: a wait starts, counts
            # down and ends. GNOME's extension takes new properties of an item it already shows only from
            # ItemsPropertiesUpdated, so both go there. KDE's host reads the menu again after LayoutUpdated, so a
            # change to this row alone bumps the revision and sends LayoutUpdated too.
            if content.refresh != old.refresh:
                changed.append((REFRESH_ID, _pick(_item_properties(REFRESH_ID, content, self._gnome_host),
                                                  ["label", "enabled"])))
            if changed:
                self._emit(MENU_PATH, MENU_INTERFACE, "ItemsPropertiesUpdated", _V("(a(ia{sv})a(ias))", (changed, [])))

    def _signal_first_content(self, content: TrayContent) -> None:
        """Signal the first content to a host that read the item, or its menu, before it. GNOME's extension also
        searches the bus for items, two seconds after its watcher starts, and keeps what it read: Status "Passive", if
        the search came first, hides the item. A registration after that doesn't make it read the item again."""
        if self._read_before_content:
            self._emit_item("NewIcon")
            self._emit_item("NewAttentionIcon")
            self._emit_item("NewToolTip")
            self._emit_item("XAyatanaNewLabel", _V("(ss)", (content.label, content.label)))
            self._emit_item("NewStatus", _V("(s)", (content.status,)))
        if self._menu_read_before_content:
            self._revision += 1
            self._emit(MENU_PATH, MENU_INTERFACE, "LayoutUpdated", _V("(ui)", (self._revision, 0)))

    def close(self) -> None:
        """Unexport the item, release the name and stop watching the watcher."""
        if self._closed:
            return
        self._closed = True
        self._connection.signal_unsubscribe(self._subscription)
        Gio.bus_unwatch_name(self._watch_id)
        Gio.bus_unown_name(self._own_id)
        for registration in self._registrations:
            self._connection.unregister_object(registration)
        self._registrations = []

    # --- the name, the watcher and the registration

    def _on_name_acquired(self, connection, name) -> None:
        self._owned = True
        self._register()

    def _on_name_lost(self, connection, name) -> None:
        self._owned = False
        if self._closed:
            return
        if connection is None or connection.is_closed():   # the bus went away, and the name with it
            log.info("The tray item lost its bus connection")
        else:
            log.warning("The tray item could not own its bus name")

    def _on_watcher_appeared(self, connection, name, owner) -> None:
        self._watcher_present = True
        self._registered = False
        self._read_host_registered()
        self._check_host(owner)   # registers once the answer is in

    def _on_watcher_vanished(self, connection, name) -> None:
        self._watcher_present = False
        self._host_registered = False
        self._registered = False
        self._host_known = False
        self._host_checks += 1   # an answer still to come is about this watcher: drop it

    def _on_watcher_signal(self, *_) -> None:
        self._read_host_registered()

    def _read_host_registered(self) -> None:
        def done(connection, result) -> None:
            try:
                (value,) = connection.call_finish(result).unpack()
                self._host_registered = bool(value) and self._watcher_present
                self._host_seen = self._host_seen or self._host_registered
            except GLib.Error as e:
                log.debug("Reading IsStatusNotifierHostRegistered failed: %s", _remote_error(e))

        self._connection.call(WATCHER_NAME, WATCHER_PATH, "org.freedesktop.DBus.Properties", "Get",
                              _V("(ss)", (WATCHER_NAME, "IsStatusNotifierHostRegistered")), GLib.VariantType("(v)"),
                              Gio.DBusCallFlags.NONE, 5000, None, done)

    def _check_host(self, watcher_owner: str) -> None:
        """Ask the bus whether the watcher is GNOME Shell's AppIndicator extension, then label the rows for the answer
        and register.

        The extension owns the watcher's name on GNOME Shell's own connection, so the watcher then has the owner of
        org.gnome.Shell. No owner, or a failed call, means another host.
        """
        self._host_checks += 1
        self._host_known = False
        check = self._host_checks

        def done(connection, result) -> None:
            try:
                (shell_owner,) = connection.call_finish(result).unpack()
            except GLib.Error as e:
                shell_owner = None
                if not e.matches(Gio.DBusError.quark(), Gio.DBusError.NAME_HAS_NO_OWNER):
                    log.debug("Asking for the owner of %s failed: %s", GNOME_SHELL_NAME, _remote_error(e))
            if self._closed or check != self._host_checks:   # the watcher has gone since, or is asked about again
                return
            self._host_known = True
            self._set_gnome_host(shell_owner == watcher_owner)
            self._register()

        self._connection.call(_BUS, _BUS_PATH, _BUS, "GetNameOwner", _V("(s)", (GNOME_SHELL_NAME,)),
                              GLib.VariantType("(s)"), Gio.DBusCallFlags.NONE, 5000, None, done)

    def _set_gnome_host(self, gnome: bool) -> None:
        """Label the rows for GNOME's extension or for any other host, and resend each row label this changes: a host
        can hold the labels from before, as the extension can when it finds the item on the bus by itself."""
        old, self._gnome_host = self._gnome_host, gnome
        rows = self._content.rows if self._content else ()
        changed = [(i, {"label": _V("s", menu_label(row, gnome=gnome))}) for i, row in enumerate(rows, start=1)
                   if menu_label(row, gnome=gnome) != menu_label(row, gnome=old)]
        if changed:
            self._emit(MENU_PATH, MENU_INTERFACE, "ItemsPropertiesUpdated", _V("(a(ia{sv})a(ias))", (changed, [])))

    def _register(self) -> None:
        """Register with the watcher once there is a watcher whose host is known, the name and content, and not yet for
        this watcher."""
        ready = self._watcher_present and self._host_known and self._owned and self._content
        if self._closed or self._registered or not ready:
            return
        self._registered = True

        def done(connection, result) -> None:
            try:
                connection.call_finish(result)
            except GLib.Error as e:
                self._registered = False   # the next appearance of the watcher tries again
                log.warning("Registering with the StatusNotifierWatcher failed: %s", _remote_error(e))

        self._connection.call(WATCHER_NAME, WATCHER_PATH, WATCHER_NAME, "RegisterStatusNotifierItem",
                              _V("(s)", (self.name,)), None, Gio.DBusCallFlags.NONE, 5000, None, done)

    # --- signals

    def _emit_item(self, signal: str, params: GLib.Variant | None = None) -> None:
        self._emit(ITEM_PATH, ITEM_INTERFACE, signal, params)

    def _emit(self, path: str, interface: str, signal: str, params: GLib.Variant | None) -> None:
        try:
            self._connection.emit_signal(None, path, interface, signal, params)
        except GLib.Error as e:
            log.warning("Emitting %s failed: %s", signal, _remote_error(e))

    # --- the StatusNotifierItem

    def _sni_properties(self, c: TrayContent) -> dict[str, GLib.Variant]:
        pixmaps = list(c.pixmaps)
        return {
            "Category": _V("s", "ApplicationStatus"), "Id": _V("s", "tokenoia"), "Title": _V("s", "Tokenoia"),
            "Status": _V("s", c.status), "WindowId": _V("i", 0), "IconName": _V("s", ""),
            "IconPixmap": _V("a(iiay)", pixmaps), "OverlayIconName": _V("s", ""),
            "OverlayIconPixmap": _V("a(iiay)", []), "AttentionIconName": _V("s", ""),
            "AttentionIconPixmap": _V("a(iiay)", pixmaps), "AttentionMovieName": _V("s", ""),
            "ToolTip": _V("(sa(iiay)ss)", ("", [], c.tooltip_title, c.tooltip_html)),
            "ItemIsMenu": _V("b", True), "Menu": _V("o", MENU_PATH), "IconThemePath": _V("s", ""),
            "XAyatanaLabel": _V("s", c.label), "XAyatanaLabelGuide": _V("s", c.label),
            "XAyatanaOrderingIndex": _V("u", 0)}

    def _get_item_property(self, connection, sender, path, interface, name) -> GLib.Variant:
        if self._content is None:
            self._read_before_content = True
        return self._properties[name]

    def _on_item_call(self, connection, sender, path, interface, method, parameters, invocation) -> None:
        # GDBus has checked the method and its argument types against the introspection data.
        if method == "ProvideXdgActivationToken":
            (self.activation_token,) = parameters.unpack()
            log.debug("ProvideXdgActivationToken")
        else:   # ContextMenu and Scroll do nothing
            log.debug("%s", method)
        invocation.return_value(None)
        if method in ("Activate", "SecondaryActivate"):   # after the answer: the host needn't wait for the opening
            self._open_dashboard()

    def _take_token(self) -> str | None:
        """The latest activation token, once: a kept one could only belong to an older click."""
        token, self.activation_token = self.activation_token, None
        return token

    def _open_dashboard(self) -> None:
        try:
            self._on_dashboard(self._take_token())
        except Exception as e:
            log.warning("Opening the dashboard from the tray failed (%s)", type(e).__name__)

    # --- the dbusmenu

    def _get_menu_property(self, connection, sender, path, interface, name) -> GLib.Variant:
        return {"Version": _V("u", 3), "TextDirection": _V("s", "ltr"), "Status": _V("s", "normal"),
                "IconThemePath": _V("as", [])}[name]

    def _layout(self, item_id: int, depth: int, names: list[str], content: TrayContent) -> GLib.Variant:
        children = []
        if depth != 0 and item_id == 0:
            ids = [OPEN_DASHBOARD_ID, DASHBOARD_SEPARATOR_ID, *range(1, len(content.rows) + 1), SEPARATOR_ID,
                   REFRESH_ID, SETTINGS_ID]
            children = [self._layout(i, depth - 1 if depth > 0 else depth, names, content) for i in ids]
        props = _item_properties(item_id, content, self._gnome_host)
        return _V("(ia{sv}av)", (item_id, _pick(props, names), children))

    def _on_menu_call(self, connection, sender, path, interface, method, parameters, invocation) -> None:
        args = parameters.unpack()
        content, gnome = self._content or _NO_CONTENT, self._gnome_host
        if self._content is None and method in ("GetLayout", "GetGroupProperties", "GetProperty"):
            self._menu_read_before_content = True
        match method:
            case "GetLayout":
                parent, depth, names = args
                if _item_properties(parent, content, gnome) is None:
                    invocation.return_dbus_error("org.freedesktop.DBus.Error.InvalidArgs", "No such menu item.")
                    return
                invocation.return_value(_V.new_tuple(_V("u", self._revision),
                                                     self._layout(parent, depth, names, content)))
            case "GetGroupProperties":
                ids, names = args
                ids = ids or [0, OPEN_DASHBOARD_ID, DASHBOARD_SEPARATOR_ID, *range(1, len(content.rows) + 1),
                              SEPARATOR_ID, REFRESH_ID, SETTINGS_ID]
                found = [(i, _item_properties(i, content, gnome)) for i in ids]
                invocation.return_value(_V("(a(ia{sv}))",
                                           ([(i, _pick(props, names)) for i, props in found if props is not None],)))
            case "GetProperty":
                item_id, name = args
                props = _item_properties(item_id, content, gnome) or {}
                if name in props:
                    invocation.return_value(_V("(v)", (props[name],)))
                else:
                    invocation.return_dbus_error("org.freedesktop.DBus.Error.InvalidArgs", "No such property.")
            case "Event":
                self._on_event(args[0], args[1])
                invocation.return_value(None)
            case "EventGroup":
                for item_id, event_id, _data, _timestamp in args[0]:
                    self._on_event(item_id, event_id)
                invocation.return_value(_V("(ai)", ([],)))
            case "AboutToShow":
                invocation.return_value(_V("(b)", (False,)))
            case "AboutToShowGroup":
                invocation.return_value(_V("(aiai)", ([], [])))
            case _:   # declared in the XML but not handled here: a bug
                raise NotImplementedError(method)

    def _on_event(self, item_id: int, event_id: str) -> None:
        if item_id == REFRESH_ID and event_id == "clicked":
            log.debug("Refresh clicked")
            try:
                self._on_refresh()
            except Exception as e:
                log.warning("Refresh from the tray failed (%s)", type(e).__name__)
        elif item_id == SETTINGS_ID and event_id == "clicked":
            log.debug("Settings clicked")
            try:
                self._on_settings(self._take_token())
            except Exception as e:
                log.warning("Settings from the tray failed (%s)", type(e).__name__)
        elif item_id == OPEN_DASHBOARD_ID and event_id == "clicked":
            log.debug("Open dashboard clicked")
            self._open_dashboard()
