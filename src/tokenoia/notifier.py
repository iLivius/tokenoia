"""The org.freedesktop.Notifications client: shows a Notification on the desktop and routes its buttons back."""
import html
import itertools
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from gi.repository import Gio, GLib

from tokenoia import APP_ID
from tokenoia.notification import Notification

log = logging.getLogger(__name__)

_NAME = _INTERFACE = "org.freedesktop.Notifications"
_PATH = "/org/freedesktop/Notifications"
_BUS = "org.freedesktop.DBus"
_BUS_PATH = "/org/freedesktop/DBus"
_NOTIFY_TIMEOUT_MS = 5000
_MAX_BUTTONS = 2

# The server's signals that DBusNotifier handles, with their argument types.
_SIGNALS = {"ActionInvoked": "(us)", "ActivationToken": "(us)", "NotificationClosed": "(uu)"}


@dataclass(frozen=True)
class NotifyArgs:
    """The arguments of a Notify call, in the order of its signature. Each hint is a (GVariant type, value) pair."""
    app_name: str
    replaces_id: int
    app_icon: str
    summary: str
    body: str
    actions: list[str]
    hints: dict[str, tuple[str, object]]
    expire_timeout: int


def notify_args(n: Notification, desktop_entry: bool = True) -> NotifyArgs:
    """Return the Notify arguments that show n.

    Servers read the body as markup, so it becomes one line of plain text: line breaks turn into spaces, runs of
    spaces collapse, and &, < and > are escaped. The actions are the default one, followed by n's buttons. More than
    two buttons raise ValueError. The hints are the urgency and, unless desktop_entry is False, the app's desktop
    entry.
    """
    if len(n.actions) > _MAX_BUTTONS:
        raise ValueError(f"a notification has at most {_MAX_BUTTONS} buttons, not {len(n.actions)}")
    body = re.sub(" {2,}", " ", n.body.replace("\r", " ").replace("\n", " "))
    hints = {"desktop-entry": ("s", APP_ID)} if desktop_entry else {}
    return NotifyArgs(
        app_name="Tokenoia",
        replaces_id=0,
        app_icon=APP_ID,
        summary=n.title,
        body=html.escape(body, quote=False),
        actions=["default", "Open Tokenoia", *itertools.chain.from_iterable(n.actions)],
        hints={**hints, "urgency": ("y", int(n.urgency))},
        expire_timeout=-1,
    )


class Notifier(Protocol):
    """Where the service sends its notifications."""

    def send(self, n: Notification) -> int | None:
        """Show n. Return the server's id for it, or None when it could not be shown."""
        ...


class RecordingNotifier:
    """A Notifier for tests: it shows nothing, keeps each notification in sent, and returns increasing ids."""

    def __init__(self) -> None:
        self.sent: list[Notification] = []
        self._ids = itertools.count(1)

    def send(self, n: Notification) -> int | None:
        self.sent.append(n)
        return next(self._ids)


class DBusNotifier:
    """Shows notifications through the org.freedesktop.Notifications server on connection.

    When the user picks an action of a notification it sent, on_action(key, action_id, token) runs with the
    notification's key, "default" or the button's id, and the activation token the server sent along, or None. It
    runs on the main context that was the thread default when the DBusNotifier was made. An exception it raises is
    logged.
    """

    def __init__(self, connection: Gio.DBusConnection,
                 on_action: Callable[[str, str, str | None], None] | None = None) -> None:
        self._connection = connection
        self._on_action = on_action
        self._keys: dict[int, str] = {}     # server id -> key, until the server closes the notification
        self._tokens: dict[int, str] = {}   # server id -> activation token, until the action it came with
        # Subscribed by the server's name, so only its current owner is heard: no other client can forge an action.
        connection.signal_subscribe(_NAME, _INTERFACE, None, _PATH, None, Gio.DBusSignalFlags.NONE, self._on_signal)
        # A new server numbers its notifications from 1 again, so ids of the old one could fire another's key.
        connection.signal_subscribe(_BUS, _BUS, "NameOwnerChanged", _BUS_PATH, _NAME, Gio.DBusSignalFlags.NONE,
                                    self._on_owner_changed)

    def send(self, n: Notification, *, desktop_entry: bool = True) -> int | None:
        """Show n and return the server's id for it, or None when the call failed. Blocks for at most 5 s.

        When nobody owns the server's name, as while a crashed plasmashell restarts, it fails at once and asks the bus
        to start a server, without waiting for it, so that one is up by the next send.

        desktop_entry=False leaves out the desktop-entry hint, for a process about to leave the bus: GNOME drops an
        app's notifications as soon as their sender leaves (gnome-shell's notificationDaemon.js).
        """
        a = notify_args(n, desktop_entry)
        hints = {name: GLib.Variant(type_, value) for name, (type_, value) in a.hints.items()}
        parameters = GLib.Variant("(susssasa{sv}i)", (a.app_name, a.replaces_id, a.app_icon, a.summary, a.body,
                                                      a.actions, hints, a.expire_timeout))
        try:
            # Never auto-start: with nobody owning the name, the bus would hold the call until the server it started
            # took the name, past the timeout, and deliver it then: the notification would show under an id that this
            # notifier never learned.
            reply = self._connection.call_sync(_NAME, _PATH, _INTERFACE, "Notify", parameters, GLib.VariantType("(u)"),
                                               Gio.DBusCallFlags.NO_AUTO_START, _NOTIFY_TIMEOUT_MS, None)
        except GLib.Error as e:
            # The error alone: the title and body can carry user data, such as an offer's title.
            log.warning("Notify failed: %s: %s (%d)", e.domain, e.message, e.code)
            if e.matches(Gio.DBusError.quark(), Gio.DBusError.NAME_HAS_NO_OWNER):
                # Without a callback, GDBus sends the call flagged as needing no reply, and doesn't wait.
                self._connection.call(_BUS, _BUS_PATH, _BUS, "StartServiceByName", GLib.Variant("(su)", (_NAME, 0)),
                                      None, Gio.DBusCallFlags.NONE, -1, None, None)
            return None
        (id_,) = reply.unpack()
        self._keys[id_] = n.key
        return id_

    def _on_owner_changed(self, connection, sender, path, interface, signal, parameters) -> None:
        """Forget every open notification: the server that showed them is gone, or a new one took its name."""
        log.info("The notification server changed owner: forgot %d open notifications", len(self._keys))
        self._keys.clear()
        self._tokens.clear()

    def _on_signal(self, connection, sender, path, interface, signal, parameters) -> None:
        if parameters.get_type_string() != _SIGNALS.get(signal):
            return
        id_, value = parameters.unpack()
        if signal == "NotificationClosed":
            self._keys.pop(id_, None)
            self._tokens.pop(id_, None)
        elif id_ in self._keys:   # one of ours, still open: not another client's, nor a closed one
            if signal == "ActivationToken":
                self._tokens[id_] = value
            else:
                self._invoke(self._keys[id_], value, self._tokens.pop(id_, None))

    def _invoke(self, key: str, action_id: str, token: str | None) -> None:
        if self._on_action is None:
            return
        try:
            self._on_action(key, action_id, token)
        except Exception:
            # Logged here: GLib's signal dispatch would only print it to stderr.
            log.exception("The %r action of a notification failed", action_id)
