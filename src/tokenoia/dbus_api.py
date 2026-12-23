"""io.github.tokenoia.Service1: the service's D-Bus API, for the panel widget, the tray, the dashboard and Tokenoia's
GNOME Shell extension.

DBusApi exports the interface on a connection and answers its methods through ApiHandlers (the service). Documents
travel as JSON text. Logs carry method and error names only, never the documents, offer titles, links or credit ids.

RequestRedeem and ConfirmRedeem answer once their handler finishes, which can take long: callers use a timeout of at
least 150 s (a restart before the fresh read, two consume timeouts, a restart before the re-read, and a full read).

The GNOME Shell extension shows the panel widget's dials and the tray item's menu: GetTray and TrayChanged carry them
in the tray document (tray_view.tray_doc). The menu's Refresh calls RefreshAll, and its "Settings…" opens the file URI
that PrepareSettings returns, so the editor starts from GNOME Shell. The extension owns SHELL_EXTENSION_NAME while it
runs, and the service watches that name to hide its own tray item meanwhile.
"""
import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Protocol

from gi.repository import Gio, GLib

from tokenoia.timeutil import from_epoch, to_iso

log = logging.getLogger(__name__)

BUS_NAME = "io.github.tokenoia"
OBJECT_PATH = "/io/github/tokenoia"
INTERFACE = "io.github.tokenoia.Service1"
SHELL_EXTENSION_NAME = "io.github.tokenoia.ShellExtension"   # owned by the GNOME Shell extension while it runs

INTROSPECTION_XML = f"""<node>
  <interface name="{INTERFACE}">
    <method name="GetSnapshot">
      <arg name="json" type="s" direction="out"/>
    </method>
    <method name="GetHistory">
      <arg name="provider" type="s" direction="in"/>
      <arg name="window_key" type="s" direction="in"/>
      <arg name="since_epoch" type="x" direction="in"/>
      <arg name="json" type="s" direction="out"/>
    </method>
    <method name="Refresh">
      <arg name="provider" type="s" direction="in"/>
      <arg name="accepted" type="b" direction="out"/>
      <arg name="retry_after_s" type="i" direction="out"/>
    </method>
    <method name="RequestRedeem">
      <arg name="credit_id" type="s" direction="in"/>
      <arg name="json" type="s" direction="out"/>
    </method>
    <method name="ConfirmRedeem">
      <arg name="attempt_id" type="s" direction="in"/>
      <arg name="json" type="s" direction="out"/>
    </method>
    <method name="MarkOfferUsed">
      <arg name="offer_id" type="s" direction="in"/>
      <arg name="used" type="b" direction="out"/>
    </method>
    <method name="SetWidgetActive">
      <arg name="instance" type="s" direction="in"/>
      <arg name="active" type="b" direction="in"/>
    </method>
    <method name="GetTray">
      <arg name="json" type="s" direction="out"/>
    </method>
    <method name="RefreshAll"/>
    <method name="PrepareSettings">
      <arg name="uri" type="s" direction="out"/>
    </method>
    <signal name="SnapshotChanged">
      <arg name="json" type="s"/>
    </signal>
    <signal name="EventRaised">
      <arg name="json" type="s"/>
    </signal>
    <signal name="TrayChanged">
      <arg name="json" type="s"/>
    </signal>
  </interface>
</node>
"""

PROVIDERS = ("claude", "codex")

ERROR_UNKNOWN_ATTEMPT = "io.github.tokenoia.Error.UnknownAttempt"
ERROR_NOT_SUPPORTED = "io.github.tokenoia.Error.NotSupported"
_INVALID_ARGS = "org.freedesktop.DBus.Error.InvalidArgs"
_FAILED = "org.freedesktop.DBus.Error.Failed"
# What a call gets while nobody serves this API: BUS_NAME has no owner, or its owner doesn't export the object (yet:
# the service owns the name before it exports DBusApi). Clients call with NO_AUTO_START and read these as "not running".
NO_SERVICE_ERRORS = frozenset(f"org.freedesktop.DBus.Error.{name}" for name in (
    "ServiceUnknown", "NameHasNoOwner", "UnknownMethod", "UnknownObject", "UnknownInterface"))

_UNKNOWN_ATTEMPT_MESSAGE = "The redeem attempt is unknown or has expired."
_NOT_SUPPORTED_MESSAGE = "Redeeming reset credits is turned off."
_FAILED_MESSAGE = "Tokenoia could not complete the request."
_SHUTTING_DOWN_MESSAGE = "Tokenoia is shutting down."


class ApiHandlers(Protocol):
    """What the API asks of the service."""

    def get_snapshot(self) -> dict:
        """Return the state document (state_doc.build_state)."""
        ...

    def get_history(self, provider: str, window_key: str, since: datetime) -> list[tuple[datetime, float]]:
        """Return (taken_at, used percent) pairs of one window since an aware UTC datetime, oldest first."""
        ...

    def refresh(self, provider: str) -> tuple[bool, int]:
        """Ask for a read now. Return whether it was accepted, and otherwise the seconds until one would be."""
        ...

    async def request_redeem(self, credit_id: str) -> dict:
        """Return {"eligible": True, "attempt_id", "credit_title", "expires_text", "resets_text"} or
        {"eligible": False, "reason"}. Raise NotImplementedError while redeem is turned off."""
        ...

    async def confirm_redeem(self, attempt_id: str) -> dict:
        """Redeem and return {"outcome", "message"}. Raise KeyError for an unknown or expired attempt, and
        NotImplementedError while redeem is turned off."""
        ...

    def mark_offer_used(self, offer_id: str) -> bool:
        """Mark the offer used. Return whether there was such an offer."""
        ...

    def set_widget_active(self, sender: str, instance: str, active: bool) -> None:
        """Record that a panel widget (instance, from the caller's unique bus name) shows the numbers or stopped."""
        ...

    def get_tray(self) -> dict:
        """Return the tray document that TrayChanged sent last (tray_view.tray_doc), or the empty one before the
        first view (tray_view.empty_tray_doc)."""
        ...

    def refresh_all(self) -> None:
        """Ask for a read of every provider that is switched on, as the tray's Refresh does."""
        ...

    def prepare_settings(self) -> str:
        """Make the settings file from its template if it is missing, and return its file URI."""
        ...


class _InvalidArgs(Exception):
    pass


class DBusApi:
    """Exports INTERFACE at OBJECT_PATH on connection and answers its calls through handlers.

    Calls are dispatched on the main context that was the thread default when the DBusApi was made, which must be the
    one the service's event loop runs: the redeem methods run their handlers as tasks on that loop and answer when they
    finish. The bus name is not owned here.
    """

    def __init__(self, connection: Gio.DBusConnection, handlers: ApiHandlers) -> None:
        self._connection = connection
        self._handlers = handlers
        self._pending: set[asyncio.Task] = set()   # redeem tasks in flight, held so none is collected mid-flight
        [interface] = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION_XML).interfaces
        self._registration: int | None = connection.register_object_with_closures2(
            OBJECT_PATH, interface, self._on_call, None, None)

    def emit_snapshot_changed(self, doc: dict) -> None:
        """Emit SnapshotChanged with doc as JSON."""
        self._emit("SnapshotChanged", doc)

    def emit_event(self, event: dict) -> None:
        """Emit EventRaised with event as JSON."""
        self._emit("EventRaised", event)

    def emit_tray_changed(self, doc: dict) -> None:
        """Emit TrayChanged with the tray document as JSON."""
        self._emit("TrayChanged", doc)

    async def cancel_pending(self) -> None:
        """Cancel the redeem calls in flight and wait for them. Each is answered with Failed, "Tokenoia is shutting
        down." The service calls it before it closes the providers."""
        tasks = list(self._pending)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def close(self) -> None:
        """Unexport the object. Calls in flight are still answered."""
        if self._registration is not None:
            self._connection.unregister_object(self._registration)
            self._registration = None

    def _emit(self, signal: str, payload: dict) -> None:
        try:
            self._connection.emit_signal(None, OBJECT_PATH, INTERFACE, signal,
                                         GLib.Variant("(s)", (json.dumps(payload, ensure_ascii=False),)))
        except GLib.Error as e:
            log.warning("Emitting %s failed: %s (%d)", signal, Gio.DBusError.get_remote_error(e) or e.domain, e.code)

    def _on_call(self, connection, sender, path, interface, method, parameters, invocation) -> None:
        # GDBus has checked the method and its argument types against the introspection data.
        args = parameters.unpack()
        try:
            match method:
                case "GetSnapshot":
                    reply = GLib.Variant("(s)", (_dumps(self._handlers.get_snapshot()),))
                case "GetHistory":
                    provider, window_key, since_epoch = args
                    _check_provider(provider)
                    try:
                        since = from_epoch(since_epoch)
                    except (OverflowError, OSError, ValueError):
                        raise _InvalidArgs("since_epoch is out of range") from None
                    rows = self._handlers.get_history(provider, window_key, since)
                    reply = GLib.Variant("(s)", (_dumps([[to_iso(at), used] for at, used in rows]),))
                case "Refresh":
                    (provider,) = args
                    _check_provider(provider)
                    accepted, retry_after = self._handlers.refresh(provider)
                    reply = GLib.Variant("(bi)", (bool(accepted), int(retry_after)))
                case "RequestRedeem":
                    self._start_redeem(method, self._handlers.request_redeem, args[0], invocation)
                    return
                case "ConfirmRedeem":
                    self._start_redeem(method, self._handlers.confirm_redeem, args[0], invocation)
                    return
                case "MarkOfferUsed":
                    reply = GLib.Variant("(b)", (bool(self._handlers.mark_offer_used(args[0])),))
                case "SetWidgetActive":
                    instance, active = args
                    self._handlers.set_widget_active(sender, instance, active)
                    reply = None
                case "GetTray":
                    reply = GLib.Variant("(s)", (_dumps(self._handlers.get_tray()),))
                case "RefreshAll":
                    self._handlers.refresh_all()
                    reply = None
                case "PrepareSettings":
                    reply = GLib.Variant("(s)", (self._handlers.prepare_settings(),))
                case _:   # declared in the XML but not handled here: a bug
                    raise NotImplementedError(method)
        except _InvalidArgs as e:
            invocation.return_dbus_error(_INVALID_ARGS, str(e))
        except Exception as e:
            log.warning("%s failed (%s)", method, type(e).__name__)
            invocation.return_dbus_error(_FAILED, _FAILED_MESSAGE)
        else:
            invocation.return_value(reply)

    def _start_redeem(self, method: str, handler: Callable[[str], Awaitable[dict]], arg: str,
                      invocation: Gio.DBusMethodInvocation) -> None:
        async def redeem() -> str:
            return _dumps(await handler(arg))

        task = asyncio.get_running_loop().create_task(redeem())
        self._pending.add(task)
        # A done callback rather than code in redeem(): it also answers a task cancelled before it ever ran.
        task.add_done_callback(lambda t: self._answer_redeem(method, invocation, t))

    def _answer_redeem(self, method: str, invocation: Gio.DBusMethodInvocation, task: asyncio.Task) -> None:
        self._pending.discard(task)
        if task.cancelled():
            invocation.return_dbus_error(_FAILED, _SHUTTING_DOWN_MESSAGE)
            return
        match task.exception():
            case None:
                invocation.return_value(GLib.Variant("(s)", (task.result(),)))
            case KeyError():
                invocation.return_dbus_error(ERROR_UNKNOWN_ATTEMPT, _UNKNOWN_ATTEMPT_MESSAGE)
            case NotImplementedError():
                invocation.return_dbus_error(ERROR_NOT_SUPPORTED, _NOT_SUPPORTED_MESSAGE)
            case e:
                log.warning("%s failed (%s)", method, type(e).__name__)
                invocation.return_dbus_error(_FAILED, _FAILED_MESSAGE)


def _check_provider(provider: str) -> None:
    if provider not in PROVIDERS:
        raise _InvalidArgs("The provider must be claude or codex.")


def _dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)
