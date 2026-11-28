"""The service: delivers reminders as they fall due, and runs as the systemd user unit (tokenoia service).

asyncio runs on GLib's default main context, so the minute ticks, the notifier's D-Bus signals and the shared folder's
file monitor share one loop.
"""
import asyncio
import logging
import os
import signal
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta, tzinfo
from enum import Enum, auto
from pathlib import Path

from gi.events import GLibEventLoop
from gi.repository import Gio, GLib

from tokenoia import APP_ID, __version__
from tokenoia.config import Config, ConfigError, load_config
from tokenoia.identity import machine_id
from tokenoia.model import Credit, Offer
from tokenoia.notification import Notification, Urgency
from tokenoia.notifier import DBusNotifier, Notifier
from tokenoia.paths import config_path, db_path, state_dir
from tokenoia.reminders import Reminder, due_reminders
from tokenoia.shared import HEARTBEAT_EVERY, STARTUP_HOLD, SharedSync, is_shared_name, should_notify
from tokenoia.store import SNOOZE, Store
from tokenoia.timeutil import Clock, SystemClock, to_iso

log = logging.getLogger(__name__)

TICK_SECONDS = 60
SHARED_DEBOUNCE_SECONDS = 2.0   # how long the shared folder must stay unchanged before a pull


class _Delivery(Enum):
    SENT = auto()     # shown, and recorded
    MUTED = auto()    # recorded without being shown
    HELD = auto()     # kept, unrecorded, until the quiet hours end
    FAILED = auto()   # the notifier couldn't show it: unrecorded, so the next tick tries again
    GATED = auto()    # another machine notifies, or the startup hold is on: not shown, not recorded


class Service:
    """Delivers the reminders that fall due, one tick at a time.

    Notifications held by quiet hours wait in a dict keyed by notification key, unrecorded, until the first tick at or
    after the end of those quiet hours. Quiet hours and the times in the copy follow tz, or the system's zone when tz
    is None.

    With shared, the shared folder's SharedSync, the service pulls at construction, pushes at the end of every tick
    and, as a primary, beats every HEARTBEAT_EVERY. A notification is gated (neither shown, recorded nor pushed) while
    should_notify says another machine notifies, and on a primary for STARTUP_HOLD after a pull at startup, so that
    what the other machine sent meanwhile arrives first. A tick runs the snooze step only while should_notify, mute
    included, is True and the hold is off: clearing a snooze leaves a tombstone that syncs, so only the machine that
    notifies may clear one. Without a shared folder, a muted machine clears its snoozes, which stay on this machine.
    """

    def __init__(self, config: Config, store: Store, notifier: Notifier, clock: Clock,
                 tz: tzinfo | None = None, *, shared: SharedSync | None = None) -> None:
        self._config = config
        self._store = store
        self._notifier = notifier
        self._clock = clock
        self._tz = tz
        self._shared = shared
        self._held: dict[str, Notification] = {}
        self._held_until: datetime | None = None   # the end of the quiet hours that hold them
        self._hold_until: datetime | None = None   # the end of the startup hold
        self._last_beat: datetime | None = None
        if shared is not None:
            self._pull_and_hold()

    def tick(self) -> list[Notification]:
        """Deliver the reminders due now, push to the shared folder, and return the notifications sent."""
        now = self._clock.now()
        sent = self._deliver_due(now)
        if self._shared is not None:
            if self._config.role == "primary" and not (
                    self._last_beat is not None and timedelta(0) <= now - self._last_beat < HEARTBEAT_EVERY):
                self._last_beat = now
                self._shared.beat()   # beat() pushes
            else:
                self._shared.push()
        return sent

    def _deliver_due(self, now: datetime) -> list[Notification]:
        gated, snoozing = self._gates(now)
        quiet_until = self._quiet_until(now)
        if self._held_until is not None and now >= self._held_until:
            # The first tick at or after the end of the quiet hours. The reminders due below include each held one,
            # rebuilt from current data with the current countdown, unless its item is gone, used or expired, or a
            # smaller offset of it went out meanwhile. So nothing goes out from the dict itself.
            if self._held:
                log.info("Quiet hours are over: %d held notification(s) released", len(self._held))
            self._held.clear()
            self._held_until = None
        credits, offers = self._store.list_credits(), self._store.list_offers()
        due: list[tuple[Reminder, str | None]] = []   # each with the key of the snooze it ends, if any
        for key in self._store.due_snoozes(now) if snoozing else ():
            reminder = self._rebuild_snoozed(key, credits, offers, now)
            if reminder is None:
                self._store.clear_snooze(key, now)
            else:
                due.append((reminder, key))
        due += [(r, None) for r in due_reminders(credits, offers, now, self._store.is_sent, self._tz)]
        sent = []
        for reminder, snooze in due:
            delivery = self._deliver(reminder.notification, reminder.keys_to_record, now, quiet_until, gated)
            if delivery is _Delivery.SENT:
                sent.append(reminder.notification)
            if snooze is not None and delivery in (_Delivery.SENT, _Delivery.MUTED):
                self._store.clear_snooze(snooze, now)
        return sent

    def on_action(self, key: str, action_id: str, token: str | None) -> None:
        """Handle the action the user picked on the notification with this key.

        "snooze-1h" brings the reminder back in an hour. "default", a click on the notification itself, does nothing
        yet. token is the activation token the notification server sent along, or None.
        """
        if action_id == "snooze-1h":
            until = self._clock.now() + SNOOZE
            self._store.snooze(key, until)
            log.info("Snoozed %s until %s", key, to_iso(until))

    async def close(self) -> None:
        """Stop what the service runs, before the process exits. Nothing yet: it runs no child processes."""

    def _pull_and_hold(self) -> None:
        """Pull from the shared folder, and on a primary hold notifications for STARTUP_HOLD."""
        self._shared.pull()
        if self._config.role == "primary":
            self._hold_until = self._clock.now() + STARTUP_HOLD

    def _gates(self, now: datetime) -> tuple[bool, bool]:
        """Return (gated, snoozing) for a tick at now.

        gated: this machine must leave notifications to another one, or is in its startup hold. Muting doesn't gate:
        a muted machine records its keys locally, as if it had notified. snoozing: the tick may run the snooze step,
        which with a shared folder needs should_notify, mute included, and no hold.
        """
        if self._shared is None:
            return False, True
        if self._hold_until is not None:
            if now < self._hold_until:
                return True, False
            self._hold_until = None
        doc, machine = self._shared.doc, self._shared.machine_id
        gated = not should_notify(replace(self._config, mute_notifications=False), doc, now, machine_id=machine)
        return gated, should_notify(self._config, doc, now, machine_id=machine)

    def _rebuild_snoozed(self, key: str, credits: list[Credit], offers: list[Offer], now: datetime) -> Reminder | None:
        """Rebuild the snoozed reminder with this key from current data, with the current countdown.

        Return None when it is no longer its item's reminder: the item is gone, used or expired, or a smaller offset
        of it has passed, which the reminders due now cover.
        """
        reminders = due_reminders(credits, offers, now, lambda k: k != key, self._tz)
        return next((r for r in reminders if r.notification.key == key), None)

    def _deliver(self, n: Notification, keys: Sequence[str], now: datetime,
                 quiet_until: datetime | None, gated: bool) -> _Delivery:
        """Show n, hold it until quiet_until (the end of the quiet hours under way), or record it as muted.

        keys are recorded once n has been shown or muted; muted keys stay on this machine. A gated n is left alone,
        so a later tick evaluates it again. A CRITICAL notification goes out during quiet hours too.
        """
        if self._config.mute_notifications:
            self._store.record_sent(keys, now, shared=False)
            log.info("Muted %s", n.key)
            return _Delivery.MUTED
        if gated:
            return _Delivery.GATED
        if quiet_until is not None and n.urgency < Urgency.CRITICAL:
            if n.key not in self._held:
                log.info("Holding %s until %s", n.key, to_iso(quiet_until))
            self._held[n.key] = n
            self._held_until = quiet_until
            return _Delivery.HELD
        if self._notifier.send(n) is None:   # the notifier logs why
            return _Delivery.FAILED
        self._store.record_sent(keys, now)
        self._held.pop(n.key, None)
        log.info("Sent %s", n.key)
        return _Delivery.SENT

    def _quiet_until(self, now: datetime) -> datetime | None:
        """Return the end of the quiet hours under way at now, or None outside quiet hours."""
        quiet_hours = self._config.quiet_hours
        if quiet_hours is None:
            return None
        if self._tz is None:
            time.tzset()   # follow a change of the system zone, as format_local does
        local = now.astimezone(self._tz)
        return quiet_hours.end_after(local) if quiet_hours.contains(local) else None


def run_service(env: Mapping[str, str] = os.environ) -> int:
    """Run the service until SIGTERM or SIGINT, and return the exit status.

    The status is 0 after a signal, 1 when another instance owns the bus name, and 2 when the config file is invalid.
    The log goes to stderr, which the systemd journal keeps. It names notifications by key, never by their text.
    """
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    return asyncio.run(_main(env), loop_factory=lambda: GLibEventLoop(GLib.MainContext.default()))


async def _main(env: Mapping[str, str]) -> int:
    loop = asyncio.get_running_loop()
    service: Service | None = None
    stopping: asyncio.Task | None = None
    stopped = asyncio.Event()

    async def stop() -> None:
        try:
            if service is not None:
                await service.close()
        finally:
            stopped.set()

    def on_signal() -> None:   # a plain function: add_signal_handler refuses coroutines
        nonlocal stopping
        if stopping is None:
            log.info("Stopping")
            stopping = loop.create_task(stop())

    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, on_signal)
    # The name tells systemd (Type=dbus) that the service is up, so it is owned only once a signal can stop it. The
    # connection is the shared one, never closed: closing it would end the process.
    connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    if not await _own_name(connection):
        print("Tokenoia is already running.", file=sys.stderr)
        return 1
    if stopping is not None:   # a signal came while the bus answered
        return 0
    try:
        config = load_config(config_path(env))
    except ConfigError as e:
        print(e, file=sys.stderr)
        return 2
    store = Store(db_path(env))
    watch: _SharedWatch | None = None
    try:
        clock = SystemClock()
        shared = None
        if config.shared_folder is not None:
            shared = SharedSync(config.shared_folder, store, machine_id(fallback=state_dir(env) / "machine-id"),
                                config.role, clock, muted=config.mute_notifications)
        # Built on the loop's thread, so the notifier's actions arrive on the default main context, which the loop
        # runs. They can only come for a notification the service sent, so service is set by then.
        notifier = DBusNotifier(connection, lambda key, action_id, token: service.on_action(key, action_id, token))
        service = Service(config, store, notifier, clock, shared=shared)
        if shared is not None:
            try:
                watch = _SharedWatch(config.shared_folder, shared.pull)
            except GLib.Error as e:
                log.warning("The shared folder can't be watched, so it is read only at startup: %s", e.message)
        log.info("Tokenoia %s started as %s%s%s", __version__, config.role,
                 " with a shared folder" if shared is not None else "",
                 ", notifications muted" if config.mute_notifications else "")
        ticking = loop.create_task(_tick_forever(service))
        await stopped.wait()
        ticking.cancel()
    finally:
        if watch is not None:
            watch.close()
        store.close()
    return 0


class _SharedWatch:
    """Calls on_change once changes in folder to the shared file or a conflict copy stop for SHARED_DEBOUNCE_SECONDS.

    Built inside the running loop, which must run on GLib's default main context, where the monitor's signals arrive.
    """

    def __init__(self, folder: Path, on_change: Callable[[], object]) -> None:
        self._on_change = on_change
        self._loop = asyncio.get_running_loop()
        self._timer: asyncio.TimerHandle | None = None
        # The local VFS, not Gio.File.new_for_path: that loads GVfs, which starts the gvfs daemon over D-Bus.
        folder_file = Gio.Vfs.get_local().get_file_for_path(str(folder))
        self._monitor = folder_file.monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
        self._monitor.connect("changed", self._changed)

    def close(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._monitor.cancel()

    def _changed(self, monitor: Gio.FileMonitor, file: Gio.File, other: Gio.File | None,
                 event: Gio.FileMonitorEvent) -> None:
        # A rename (the atomic replace of the file) names the new name in other.
        if any(f is not None and is_shared_name(f.get_basename()) for f in (file, other)):
            if self._timer is not None:
                self._timer.cancel()
            self._timer = self._loop.call_later(SHARED_DEBOUNCE_SECONDS, self._fire)

    def _fire(self) -> None:
        self._timer = None
        try:
            self._on_change()
        except Exception:
            log.exception("A pull from the shared folder failed")


async def _own_name(connection: Gio.DBusConnection) -> bool:
    """Ask the bus for the service's name without queueing for it, and return whether this process got it."""
    answer = asyncio.get_running_loop().create_future()

    def settle(owned: bool) -> None:
        if not answer.done():   # the name is lost again when the connection closes
            answer.set_result(owned)

    # The bus name is the app id.
    Gio.bus_own_name_on_connection(connection, APP_ID, Gio.BusNameOwnerFlags.DO_NOT_QUEUE,
                                   lambda *_: settle(True), lambda *_: settle(False))
    return await answer


async def _tick_forever(service: Service) -> None:
    """Tick at once, then every TICK_SECONDS. A tick that fails is logged, and the next one runs on time."""
    while True:
        try:
            service.tick()
        except Exception:
            log.exception("A tick failed")
        await asyncio.sleep(TICK_SECONDS)
