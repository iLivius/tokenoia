"""The service: delivers reminders as they fall due, and runs as the systemd user unit (tokenoia service).

asyncio runs on GLib's default main context, so the minute ticks and the notifier's D-Bus signals share one loop.
"""
import asyncio
import logging
import os
import signal
import sys
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, tzinfo
from enum import Enum, auto

from gi.events import GLibEventLoop
from gi.repository import Gio, GLib

from tokenoia import APP_ID, __version__
from tokenoia.config import Config, ConfigError, load_config
from tokenoia.model import Credit, Offer
from tokenoia.notification import Notification, Urgency
from tokenoia.notifier import DBusNotifier, Notifier
from tokenoia.paths import config_path, db_path
from tokenoia.reminders import Reminder, due_reminders
from tokenoia.store import Store
from tokenoia.timeutil import Clock, SystemClock, to_iso

log = logging.getLogger(__name__)

SNOOZE = timedelta(hours=1)
TICK_SECONDS = 60


class _Delivery(Enum):
    SENT = auto()     # shown, and recorded
    MUTED = auto()    # recorded without being shown
    HELD = auto()     # kept, unrecorded, until the quiet hours end
    FAILED = auto()   # the notifier couldn't show it: unrecorded, so the next tick tries again


class Service:
    """Delivers the reminders that fall due, one tick at a time.

    Notifications held by quiet hours wait in a dict keyed by notification key, unrecorded, until the first tick at or
    after the end of those quiet hours. Quiet hours and the times in the copy follow tz, or the system's zone when tz
    is None.
    """

    def __init__(self, config: Config, store: Store, notifier: Notifier, clock: Clock,
                 tz: tzinfo | None = None) -> None:
        self._config = config
        self._store = store
        self._notifier = notifier
        self._clock = clock
        self._tz = tz
        self._held: dict[str, Notification] = {}
        self._held_until: datetime | None = None   # the end of the quiet hours that hold them

    def tick(self) -> list[Notification]:
        """Deliver the reminders due now, and return the notifications sent."""
        now = self._clock.now()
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
        for key in self._store.due_snoozes(now):
            reminder = self._rebuild_snoozed(key, credits, offers, now)
            if reminder is None:
                self._store.clear_snooze(key, now)
            else:
                due.append((reminder, key))
        due += [(r, None) for r in due_reminders(credits, offers, now, self._store.is_sent, self._tz)]
        sent = []
        for reminder, snooze in due:
            delivery = self._deliver(reminder.notification, reminder.keys_to_record, now, quiet_until)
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

    def _rebuild_snoozed(self, key: str, credits: list[Credit], offers: list[Offer], now: datetime) -> Reminder | None:
        """Rebuild the snoozed reminder with this key from current data, with the current countdown.

        Return None when it is no longer its item's reminder: the item is gone, used or expired, or a smaller offset
        of it has passed, which the reminders due now cover.
        """
        reminders = due_reminders(credits, offers, now, lambda k: k != key, self._tz)
        return next((r for r in reminders if r.notification.key == key), None)

    def _deliver(self, n: Notification, keys: Sequence[str], now: datetime,
                 quiet_until: datetime | None) -> _Delivery:
        """Show n, hold it until quiet_until (the end of the quiet hours under way), or record it as muted.

        keys are recorded once n has been shown or muted. A CRITICAL notification goes out during quiet hours too.
        """
        if self._config.mute_notifications:
            self._store.record_sent(keys, now, shared=False)
            log.info("Muted %s", n.key)
            return _Delivery.MUTED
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
    try:
        # Built on the loop's thread, so the notifier's actions arrive on the default main context, which the loop
        # runs. They can only come for a notification the service sent, so service is set by then.
        notifier = DBusNotifier(connection, lambda key, action_id, token: service.on_action(key, action_id, token))
        service = Service(config, store, notifier, SystemClock())
        log.info("Tokenoia %s started%s", __version__, ", notifications muted" if config.mute_notifications else "")
        ticking = loop.create_task(_tick_forever(service))
        await stopped.wait()
        ticking.cancel()
    finally:
        store.close()
    return 0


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
