"""The dashboard's link to the service, over D-Bus with Gio, and its timers on GLib's main context.

ServiceLink is the model's Link: it watches io.github.tokenoia, listens to SnapshotChanged, and calls GetSnapshot and
Refresh, always with NO_AUTO_START, so the dashboard never starts the service. GLibTimers is the model's Timers.
Both call back on GLib's default main context, which Qt's event loop runs in the dashboard (app.py) and spin_until in
the tests. read_portal_dark reads the desktop's colour scheme once, before the first frame.

Logs carry D-Bus error names and exception types only, never a document.
"""
import logging
from collections.abc import Callable

from gi.repository import Gio, GLib

from tokenoia.dashboard.model import GONE, STARTING, CallError, DashboardModel
from tokenoia.dbus_api import BUS_NAME, INTERFACE, OBJECT_PATH

log = logging.getLogger(__name__)

CALL_TIMEOUT_MS = 10_000   # the CLI's (cli.BUS_TIMEOUT_MS)
PORTAL_NAME = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
PORTAL_SETTINGS = "org.freedesktop.portal.Settings"
_NO_OWNER = frozenset(f"org.freedesktop.DBus.Error.{n}" for n in ("ServiceUnknown", "NameHasNoOwner"))


def classify(e: GLib.Error) -> CallError:
    """The model's reading of a failed call: its remote error name in GONE or STARTING, a timeout, or other (named by
    the remote error name, else by "domain:code")."""
    name = Gio.DBusError.get_remote_error(e)
    if name in GONE:
        return CallError("gone", name)
    if name in STARTING:
        return CallError("starting", name)
    if e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT):
        return CallError("timeout", "timeout")
    return CallError("other", name or f"{e.domain}:{e.code}")


class ServiceLink:
    """The service on bus, as the model's Link.

    start() watches the service's name and subscribes to SnapshotChanged, and from then on tells the listener (the
    model) when the name appears or vanishes and when a document comes. The subscription names the service's
    well-known name, so only its current owner is heard (as in notifier.py). Answers, signals and the name's changes
    arrive on the main context that was the thread default when start() or the call ran. A failure in the listener is
    logged by type. After close() nothing more reaches the listener or an on_done.
    """

    def __init__(self, bus: Gio.DBusConnection) -> None:
        self._bus = bus
        self._listener: DashboardModel | None = None
        self._owner = False
        self._watch: int | None = None
        self._subscription: int | None = None
        self._cancellable = Gio.Cancellable()
        self._closed = False

    def start(self, listener: DashboardModel) -> None:
        self._listener = listener
        self._watch = Gio.bus_watch_name_on_connection(self._bus, BUS_NAME, Gio.BusNameWatcherFlags.NONE,
                                                       self._appeared, self._vanished)
        self._subscription = self._bus.signal_subscribe(BUS_NAME, INTERFACE, "SnapshotChanged", OBJECT_PATH, None,
                                                        Gio.DBusSignalFlags.NONE, self._on_signal)

    def has_owner(self) -> bool:
        """Whether the name had an owner when the watch last reported; False until its first report."""
        return self._owner

    def get_snapshot(self, on_done: Callable[[str | None, CallError | None], None]) -> None:
        """Call GetSnapshot, waiting 10 s as the CLI does."""
        self._call("GetSnapshot", None, "(s)", lambda reply: reply.unpack()[0], on_done)

    def get_snapshot_sync(self, timeout_ms: int) -> tuple[str | None, CallError | None]:
        """Call GetSnapshot and wait for it, without running any main context: (the document's text, None), or
        (None, the error)."""
        try:
            reply = self._bus.call_sync(BUS_NAME, OBJECT_PATH, INTERFACE, "GetSnapshot", None, GLib.VariantType("(s)"),
                                        Gio.DBusCallFlags.NO_AUTO_START, timeout_ms, None)
        except GLib.Error as e:
            return None, classify(e)
        return reply.unpack()[0], None

    def refresh(self, provider: str, on_done: Callable[[tuple[bool, int] | None, CallError | None], None]) -> None:
        """Call Refresh(provider): (accepted, retry_after_s)."""
        self._call("Refresh", GLib.Variant("(s)", (provider,)), "(bi)", lambda reply: tuple(reply.unpack()), on_done)

    def close(self) -> None:
        """Stop watching and listening, and cancel the calls in flight."""
        if self._closed:
            return
        self._closed = True
        self._cancellable.cancel()
        if self._subscription is not None:
            self._bus.signal_unsubscribe(self._subscription)
        if self._watch is not None:
            Gio.bus_unwatch_name(self._watch)

    def _call(self, method: str, parameters: GLib.Variant | None, reply_type: str,
              unpack: Callable[[GLib.Variant], object], on_done: Callable[[object, CallError | None], None]) -> None:
        def done(bus: Gio.DBusConnection, result: Gio.AsyncResult) -> None:
            if self._closed:
                return
            try:
                value = unpack(bus.call_finish(result))
            except GLib.Error as e:
                self._deliver(on_done, None, classify(e))
            else:
                self._deliver(on_done, value, None)

        self._bus.call(BUS_NAME, OBJECT_PATH, INTERFACE, method, parameters, GLib.VariantType(reply_type),
                       Gio.DBusCallFlags.NO_AUTO_START, CALL_TIMEOUT_MS, self._cancellable, done)

    def _appeared(self, connection: Gio.DBusConnection, name: str, owner: str) -> None:
        self._owner = True
        if not self._closed:
            self._deliver(self._listener.name_appeared)

    def _vanished(self, connection: Gio.DBusConnection, name: str) -> None:
        self._owner = False
        if not self._closed:
            self._deliver(self._listener.name_vanished)

    def _on_signal(self, connection, sender, path, interface, signal, parameters: GLib.Variant) -> None:
        if not self._closed and parameters.get_type_string() == "(s)":
            self._deliver(self._listener.snapshot_changed, parameters.unpack()[0])

    def _deliver(self, callback: Callable, *args) -> None:
        try:
            callback(*args)
        except Exception as e:   # logged here: GLib's dispatch would only print it, text and all, to stderr
            log.warning("The dashboard failed to take the service's news (%s)", type(e).__name__)


class GLibTimers:
    """The model's Timers, as GLib timeout sources on the default main context."""

    def __init__(self) -> None:
        self._sources: dict[str, int] = {}

    def start(self, name: str, seconds: float, callback: Callable[[], None]) -> None:
        """(Re)start the one-shot timer name: callback runs once, seconds from now, unless stopped or restarted.
        A failure in it is logged by type."""
        self.stop(name)

        def fire() -> bool:
            self._sources.pop(name, None)
            try:
                callback()
            except Exception as e:
                log.warning("The dashboard's %s timer failed (%s)", name, type(e).__name__)
            return GLib.SOURCE_REMOVE

        self._sources[name] = GLib.timeout_add(max(0, round(seconds * 1000)), fire)

    def stop(self, name: str) -> None:
        if (source := self._sources.pop(name, None)) is not None:
            GLib.source_remove(source)

    def close(self) -> None:
        """Stop every timer."""
        for name in list(self._sources):
            self.stop(name)


def read_portal_dark(bus: Gio.DBusConnection | None, timeout_ms: int = 300) -> bool:
    """Whether the desktop portal's color-scheme says dark (1), read once and synchronously, so that the System theme
    starts right; Qt follows later changes itself. No bus, no portal, no answer within timeout_ms, or any other
    failure, means False.

    It asks ReadOne, and only when that fails otherwise than for a missing portal or a timeout, the older Read, whose
    value comes in a second variant: waiting twice would delay the first frame for nothing.
    """
    if bus is None:
        return False
    for method in ("ReadOne", "Read"):
        try:
            reply = bus.call_sync(PORTAL_NAME, PORTAL_PATH, PORTAL_SETTINGS, method,
                                  GLib.Variant("(ss)", ("org.freedesktop.appearance", "color-scheme")),
                                  GLib.VariantType("(v)"), Gio.DBusCallFlags.NO_AUTO_START, timeout_ms, None)
        except GLib.Error as e:
            log.debug("The portal's %s failed: %s", method, classify(e).name)
            if (Gio.DBusError.get_remote_error(e) in _NO_OWNER
                    or e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT)):
                return False
            continue
        value = reply.unpack()[0]   # unpack() opens every variant, so Read's value comes out as ReadOne's does
        return type(value) is int and value == 1
    return False
