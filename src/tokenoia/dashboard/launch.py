"""`tokenoia dashboard`: check for PySide6, hand the request to a running dashboard, or open the window.

run() reads the activation token, checks for PySide6 without importing it, connects to the session bus, and claims
the dashboard's name (instance.py); when another process owns it, it forwards the token there and exits 0. Only the
owner imports PySide6 (app.py) and opens the window, and without a session bus the window opens alone, with saved
data. Everything up to the window imports gi and this package only.

A missing PySide6, or a missing Qt Quick module, gets the apt line on stderr, and also a desktop notification, at most
one a minute, when stderr isn't a terminal: an app-grid start's stderr is the journal. Logs never carry a token.
"""
import logging
import os
import time
from collections.abc import Callable, Mapping
from typing import TextIO

from gi.repository import Gio, GLib

from tokenoia.dashboard import requirements
from tokenoia.dashboard.instance import Instance, forward
from tokenoia.dashboard.requirements import MissingQmlModule
from tokenoia.notification import Notification
from tokenoia.notifier import DBusNotifier

log = logging.getLogger(__name__)

NO_BUS = "Tokenoia's dashboard can't reach the session bus; it shows saved data only."
NO_NAME = "Tokenoia's dashboard couldn't take its name on the session bus."
CLAIM_ROUNDS = 2


def _session_bus() -> Gio.DBusConnection:
    return Gio.bus_get_sync(Gio.BusType.SESSION, None)


def _start_app(env: Mapping[str, str], bus: Gio.DBusConnection | None, instance: Instance | None, t0: float) -> int:
    from tokenoia.dashboard import app   # PySide6, loaded only once the checks have passed

    return app.run_app(env, bus, instance, t0)


def _notify(n: Notification) -> None:
    """Show n from a session bus connection of its own, without the desktop-entry hint; best effort.

    GNOME drops a notification of a known app as soon as its sender leaves the bus, and this process leaves at once.
    Without the hint, and with no window, no app matches, so the notice stays.
    """
    try:
        connection = Gio.DBusConnection.new_for_address_sync(
            Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None),
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
    except GLib.Error as e:
        log.info("No notice: the session bus can't be reached (%s:%d)", e.domain, e.code)
        return
    try:
        DBusNotifier(connection).send(n, desktop_entry=False)   # it logs a failure itself
    finally:
        try:
            connection.flush_sync(None)   # after a failure, its request to start a notification server
            connection.close_sync(None)
        except GLib.Error:
            pass


def _early_activate(token: str) -> None:
    """Activate's handler until the window shows: Qt takes XDG_ACTIVATION_TOKEN when it first shows the window."""
    if token:
        os.environ["XDG_ACTIVATION_TOKEN"] = token


def run(env: Mapping[str, str], err: TextIO, *,
        available: Callable[[], bool] = requirements.pyside_available,
        bus_get: Callable[[], Gio.DBusConnection] = _session_bus,
        make_instance: Callable[[Gio.DBusConnection, Callable[[str], None]], Instance] = Instance,
        forward_to: Callable[[Gio.DBusConnection, str], str] = forward,
        start_app: Callable[[Mapping[str, str], Gio.DBusConnection | None, Instance | None, float], int] | None = None,
        notify: Callable[[Notification], None] | None = None,
        wall: Callable[[], float] = time.time) -> int:
    """Open the dashboard, or bring the running one forward, and return the exit status.

    0 when the window closed, or a running dashboard took the request (or is still starting); 1 when PySide6 or a Qt
    Quick module is missing, or the name couldn't be taken. The token comes from env's XDG_ACTIVATION_TOKEN, else its
    DESKTOP_STARTUP_ID. start_app(env, bus, instance, t0) runs the window, by default app.run_app; bus and instance
    are None without a session bus. notify shows the missing-parts notice, by default from a connection of its own.
    """
    t0 = time.monotonic()
    token = env.get("XDG_ACTIVATION_TOKEN") or env.get("DESKTOP_STARTUP_ID") or ""

    def missing(module: str | None) -> int:
        print(requirements.missing_message(module), file=err)
        if not err.isatty() and requirements.notice_due(env, wall()):
            try:
                (notify or _notify)(requirements.missing_notice(module))
            except Exception as e:
                log.warning("The dashboard's notice failed (%s)", type(e).__name__)
        return 1

    if not available():
        return missing(None)
    try:
        bus = bus_get()
    except GLib.Error:
        print(NO_BUS, file=err)
        bus = None
    instance = None
    if bus is not None:
        instance = make_instance(bus, _early_activate)
        for _ in range(CLAIM_ROUNDS):
            if instance.claim():
                break
            if forward_to(bus, token) in ("done", "busy"):   # the running window took it, or is starting
                instance.close()
                return 0
        else:   # the owner left twice in between, yet the name stayed out of reach
            instance.close()
            print(NO_NAME, file=err)
            return 1
    if token and not env.get("XDG_ACTIVATION_TOKEN"):
        os.environ["XDG_ACTIVATION_TOKEN"] = token   # only DESKTOP_STARTUP_ID came: Qt's Wayland code reads this one
    try:
        return (start_app or _start_app)(env, bus, instance, t0)
    except ImportError as e:
        if not (e.name or "").startswith(("PySide6", "shiboken6")):
            raise
        module = None
    except MissingQmlModule as e:
        module = e.module
    if instance is not None:
        instance.close()
    return missing(module)
