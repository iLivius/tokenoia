"""One dashboard at a time: the window's process owns io.github.tokenoia.Dashboard while it runs.

A process registers Activate at OBJECT_PATH (Instance), then asks for BUS_NAME (claim). When another process owns it,
the newcomer forwards its activation token to that one and exits, so the running window comes forward instead of a
second one opening. The object is registered before the name is asked for, and unregistered after the name is given
back (close), so whoever sees the name owned also finds the object. The name goes with the process. Logs never carry
a token.
"""
import logging
from collections.abc import Callable
from typing import Literal

from gi.repository import Gio, GLib

from tokenoia.dashboard import BUS_NAME, INTERFACE, INTROSPECTION_XML, OBJECT_PATH

log = logging.getLogger(__name__)

_BUS = "org.freedesktop.DBus"
_BUS_PATH = "/org/freedesktop/DBus"
_BUS_TIMEOUT_MS = 5000
_DO_NOT_QUEUE = 4                    # RequestName's flag: fail at once rather than wait in the queue
_PRIMARY_OWNER, _ALREADY_OWNER = 1, 4   # RequestName's answers that mean ours (3, EXISTS, means someone else's)
_NO_OWNER = frozenset(f"org.freedesktop.DBus.Error.{n}" for n in ("ServiceUnknown", "NameHasNoOwner"))


class Instance:
    """The dashboard's own object on bus, and its claim on BUS_NAME.

    Activate calls are dispatched on the main context that was the thread default when the Instance was made. Each is
    answered at once; then on_activate runs with the caller's activation token ("" for none). A failure in it is logged
    by type. Set on_activate to change the handler, as the window does once it shows.
    """

    def __init__(self, bus: Gio.DBusConnection, on_activate: Callable[[str], None]) -> None:
        self.on_activate = on_activate
        self._bus = bus
        self._owned = False
        [interface] = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION_XML).interfaces
        self._registration: int | None = bus.register_object_with_closures2(OBJECT_PATH, interface, self._on_call,
                                                                            None, None)

    def claim(self) -> bool:
        """Ask for BUS_NAME without queueing for it; return whether this process owns it now. A failed request is
        logged and counts as no."""
        try:
            reply = self._bus.call_sync(_BUS, _BUS_PATH, _BUS, "RequestName",
                                        GLib.Variant("(su)", (BUS_NAME, _DO_NOT_QUEUE)), GLib.VariantType("(u)"),
                                        Gio.DBusCallFlags.NONE, _BUS_TIMEOUT_MS, None)
        except GLib.Error as e:
            log.warning("The dashboard couldn't ask for its bus name: %s", _error_name(e))
            return False
        (answer,) = reply.unpack()
        self._owned = answer in (_PRIMARY_OWNER, _ALREADY_OWNER)
        return self._owned

    def close(self) -> None:
        """Give the name back if this process owns it, then unregister the object: whoever sees the name owned still
        finds the object."""
        if self._owned:
            self._owned = False
            try:
                self._bus.call_sync(_BUS, _BUS_PATH, _BUS, "ReleaseName", GLib.Variant("(s)", (BUS_NAME,)),
                                    GLib.VariantType("(u)"), Gio.DBusCallFlags.NONE, _BUS_TIMEOUT_MS, None)
            except GLib.Error as e:   # the name goes with the connection anyway
                log.debug("Releasing the dashboard's bus name failed: %s", _error_name(e))
        if self._registration is not None:
            self._bus.unregister_object(self._registration)
            self._registration = None

    def _on_call(self, connection, sender, path, interface, method, parameters: GLib.Variant,
                 invocation: Gio.DBusMethodInvocation) -> None:
        # GDBus has checked the method and its argument types against the introspection data: Activate(s).
        (token,) = parameters.unpack()
        invocation.return_value(None)
        try:
            self.on_activate(token)
        except Exception as e:
            log.warning("Activating the dashboard failed (%s)", type(e).__name__)


def forward(bus: Gio.DBusConnection, token: str, timeout_ms: int = 5000) -> Literal["done", "gone", "busy"]:
    """Pass token to the running dashboard's Activate, without starting anything.

    "done": it took the request. "gone": nobody owns the name, so the caller may claim it again. "busy": an owner
    exists but didn't answer within timeout_ms, or failed: it is starting or stuck, and a second window would be wrong.
    """
    try:
        bus.call_sync(BUS_NAME, OBJECT_PATH, INTERFACE, "Activate", GLib.Variant("(s)", (token,)), None,
                      Gio.DBusCallFlags.NO_AUTO_START, timeout_ms, None)
    except GLib.Error as e:
        if Gio.DBusError.get_remote_error(e) in _NO_OWNER:
            return "gone"
        log.info("The running dashboard didn't take the request: %s", _error_name(e))
        return "busy" if has_owner(bus) else "gone"
    return "done"


def has_owner(bus: Gio.DBusConnection, name: str = BUS_NAME) -> bool:
    """Whether name has an owner on bus. A failed question counts as no."""
    try:
        bus.call_sync(_BUS, _BUS_PATH, _BUS, "GetNameOwner", GLib.Variant("(s)", (name,)), GLib.VariantType("(s)"),
                      Gio.DBusCallFlags.NONE, _BUS_TIMEOUT_MS, None)
    except GLib.Error as e:
        if Gio.DBusError.get_remote_error(e) != "org.freedesktop.DBus.Error.NameHasNoOwner":
            log.warning("Asking the bus for the dashboard's owner failed: %s", _error_name(e))
        return False
    return True


def _error_name(e: GLib.Error) -> str:
    return Gio.DBusError.get_remote_error(e) or f"{e.domain}:{e.code}"
