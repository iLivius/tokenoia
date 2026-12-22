"""The delivery gate: whether a notification is shown now, recorded unshown, held for later or left to another machine,
and what becomes of the ones it held.

The service finds what is due, as reads end and at every tick, and hands it here; the gate alone asks the notifier to
show anything, so the reads and the ticks follow the same rules.
"""
import hashlib
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, tzinfo
from enum import Enum, auto

from tokenoia.config import Config
from tokenoia.model import Credit, Offer
from tokenoia.notification import Notification, Urgency
from tokenoia.notifier import Notifier
from tokenoia.reminders import Reminder, due_reminders
from tokenoia.shared import STARTUP_HOLD, SharedSync, should_notify
from tokenoia.store import Store
from tokenoia.timeutil import to_iso

log = logging.getLogger(__name__)


class Delivery(Enum):
    """What deliver() did with a notification."""
    SENT = auto()     # shown, and recorded
    MUTED = auto()    # recorded without being shown
    HELD = auto()     # kept, unrecorded, until the quiet hours end
    FAILED = auto()   # the notifier couldn't show it: unrecorded, so the next tick tries again
    GATED = auto()    # another machine notifies, or the startup hold is on: not shown, not recorded


@dataclass(frozen=True)
class Held:
    """A notification that wasn't shown. A reminder (expires_at None) waits only for the end of the quiet hours, and is
    then rebuilt from current data. An event notification goes out from here at the first tick that lets it, unless
    its key was sent meanwhile (here or on the other machine) or expires_at has passed."""
    notification: Notification
    expires_at: datetime | None


class DeliveryGate:
    """Every notification passes this gate. A key already sent is dropped, except a due snooze's reminder; mute records
    it unshown; with shared, should_notify and the startup hold gate it (neither shown, recorded nor pushed); quiet
    hours hold it, unless CRITICAL. Held reminders wait for the first tick outside quiet hours, which rebuilds them
    from current data and the current countdown. Event notifications that weren't shown, for whatever reason, are
    retried at every tick until the expires_at they came with. The notifications that concern this machine alone
    (deliver_local) are gated by no other machine, and their keys stay here. Logs name notifications by key, with any
    credit id in it hashed (log_key).

    With shared, the shared folder's SharedSync, a primary holds notifications for STARTUP_HOLD after each pull
    (hold_after_pull), so that what the other machine sent meanwhile arrives first. The snooze step of
    deliver_reminders runs only while should_notify, mute included, is True and the hold is off: clearing a snooze
    leaves a tombstone that syncs, so only the machine that notifies may clear one. Without a shared folder, a muted
    machine clears its snoozes, which stay on this machine. Quiet hours and the times in the reminders follow tz, or
    the system's zone when tz is None.
    """

    def __init__(self, config: Config, store: Store, notifier: Notifier, tz: tzinfo | None,
                 shared: SharedSync | None) -> None:
        self._config = config
        self._store = store
        self._notifier = notifier
        self._tz = tz
        self._shared = shared
        self._held: dict[str, Held] = {}
        self._hold_until: datetime | None = None   # the end of the startup hold

    def hold_after_pull(self, now: datetime) -> None:
        """A pull from the shared folder ended at now: on a primary, hold notifications for STARTUP_HOLD."""
        if self._config.role == "primary":
            self._hold_until = now + STARTUP_HOLD

    def gates(self, now: datetime) -> tuple[bool, bool]:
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

    def quiet_until(self, now: datetime) -> datetime | None:
        """Return the end of the quiet hours under way at now, or None outside quiet hours."""
        quiet_hours = self._config.quiet_hours
        if quiet_hours is None:
            return None
        if self._tz is None:
            time.tzset()   # follow a change of the system zone, as format_local does
        local = now.astimezone(self._tz)
        return quiet_hours.end_after(local) if quiet_hours.contains(local) else None

    def retry_held(self, now: datetime, quiet_until: datetime | None, gated: bool) -> list[Notification]:
        """Release the held reminders once quiet hours are over, and retry the held event notifications. Return those
        sent."""
        if quiet_until is None:
            # The first tick outside quiet hours. The reminders due at this tick (deliver_reminders, deliver_local)
            # include each held one, rebuilt from current data with the current countdown, unless its item is gone,
            # used or expired, or a smaller offset of it went out meanwhile. So no reminder goes out from the dict
            # itself.
            released = [key for key, held in self._held.items() if held.expires_at is None]
            if released:
                log.info("Quiet hours are over: %d held reminder(s) released", len(released))
            for key in released:
                del self._held[key]
        sent = []
        for key, held in list(self._held.items()):
            if held.expires_at is None:
                continue
            if self._store.is_sent(key):   # here, or on the other machine through the shared folder
                del self._held[key]
                continue
            if now >= held.expires_at:
                del self._held[key]
                log.info("Dropped %s: it expired before it could be shown", log_key(key))
                continue
            delivery = self.deliver(held.notification, (key,), now, quiet_until, gated)
            if delivery in (Delivery.SENT, Delivery.MUTED):
                del self._held[key]
            if delivery is Delivery.SENT:
                sent.append(held.notification)
        return sent

    def credit_reminder_goes_out(self, credits: list[Credit], now: datetime, snoozing: bool, gated: bool,
                                 quiet_until: datetime | None) -> bool:
        """Whether a credit reminder (a snoozed one included) is due and would be shown now."""
        if gated or self._config.mute_notifications:
            return False
        reminders = due_reminders(credits, [], now, self._store.is_sent, self._tz)
        if snoozing:
            reminders += [r for key in self._store.due_snoozes(now) if key.startswith("credit:")
                          if (r := self._rebuild_snoozed(key, credits, [], now)) is not None]
        return any(quiet_until is None or r.notification.urgency is Urgency.CRITICAL for r in reminders)

    def deliver_reminders(self, credits: list[Credit], offers: list[Offer], credits_wait: bool, now: datetime,
                          snoozing: bool, gated: bool, quiet_until: datetime | None) -> list[Notification]:
        """Deliver the reminders due at now: with snoozing, those of the due snoozes, rebuilt from current data, then
        those of credits and offers. With credits_wait, the credits' snoozes stay, since their reminders wait. Return
        those sent."""
        due: list[tuple[Reminder, str | None]] = []   # each with the key of the snooze it ends, if any
        for key in self._store.due_snoozes(now) if snoozing else ():
            if credits_wait and key.startswith("credit:"):
                continue   # its reminder waits for a fresh inventory, or Codex is switched off: the snooze stays
            reminder = self._rebuild_snoozed(key, credits, offers, now)
            if reminder is None:
                self._store.clear_snooze(key, now)
            else:
                due.append((reminder, key))
        due += [(r, None) for r in due_reminders(credits, offers, now, self._store.is_sent, self._tz)]
        sent = []
        for reminder, snooze in due:
            n = reminder.notification
            delivery = self.deliver(n, reminder.keys_to_record, now, quiet_until, gated)
            if delivery is Delivery.SENT:
                sent.append(n)
            elif delivery is Delivery.HELD:
                self._hold(n, None, quiet_until)
            if snooze is not None and delivery in (Delivery.SENT, Delivery.MUTED):
                self._store.clear_snooze(snooze, now)
        return sent

    def deliver_local(self, notifications: list[Notification], now: datetime,
                      quiet_until: datetime | None) -> list[Notification]:
        """Deliver notifications about this machine alone: no other machine gates them, and their keys stay here. Quiet
        hours hold them as they do reminders. Return those sent."""
        sent = []
        for n in notifications:
            if self._store.is_sent(n.key):
                continue
            delivery = self.deliver(n, (n.key,), now, quiet_until, False, shared=False)
            if delivery is Delivery.SENT:
                sent.append(n)
            elif delivery is Delivery.HELD:
                self._hold(n, None, quiet_until)
        return sent

    def deliver_event(self, n: Notification, now: datetime, expires_at: datetime) -> None:
        """Pass an event's notification through the gate as its read ends; hold it when it doesn't go out."""
        if self._store.is_sent(n.key) or n.key in self._held:
            return
        if now >= expires_at:   # found too late, as a reset after downtime
            log.info("Dropped %s: it expired before it could be shown", log_key(n.key))
            return
        gated, _ = self.gates(now)
        quiet_until = self.quiet_until(now)
        delivery = self.deliver(n, (n.key,), now, quiet_until, gated)
        if delivery in (Delivery.HELD, Delivery.FAILED, Delivery.GATED):
            self._hold(n, expires_at, quiet_until if delivery is Delivery.HELD else None)

    def drop_held(self, prefix: str, why: str) -> None:
        """Drop the held notifications whose keys start with prefix, saying why in the log."""
        for key in [key for key in self._held if key.startswith(prefix)]:
            del self._held[key]
            log.info("Dropped %s: %s", log_key(key), why)

    def deliver(self, n: Notification, keys: Sequence[str], now: datetime,
                quiet_until: datetime | None, gated: bool, shared: bool = True) -> Delivery:
        """Show n, or say why not: muted (its keys recorded, on this machine only), gated, held for quiet hours
        (until quiet_until; a CRITICAL notification goes out during quiet hours too) or failed.

        keys are recorded once n has been shown or muted; with shared False, they stay on this machine either way.
        """
        if self._config.mute_notifications:
            self._store.record_sent(keys, now, shared=False)
            log.info("Muted %s", log_key(n.key))
            return Delivery.MUTED
        if gated:
            return Delivery.GATED
        if quiet_until is not None and n.urgency < Urgency.CRITICAL:
            return Delivery.HELD
        if self._notifier.send(n) is None:   # the notifier logs why
            return Delivery.FAILED
        self._store.record_sent(keys, now, shared=shared)
        log.info("Sent %s", log_key(n.key))
        return Delivery.SENT

    def _hold(self, n: Notification, expires_at: datetime | None, quiet_until: datetime | None) -> None:
        if n.key not in self._held:
            log.info("Holding %s%s", log_key(n.key), "" if quiet_until is None else f" until {to_iso(quiet_until)}")
        self._held[n.key] = Held(n, expires_at)

    def _rebuild_snoozed(self, key: str, credits: list[Credit], offers: list[Offer], now: datetime) -> Reminder | None:
        """Rebuild the snoozed reminder with this key from current data, with the current countdown.

        Return None when it is no longer its item's reminder: the item is gone, used or expired, or a smaller offset
        of it has passed, which the reminders due now cover.
        """
        reminders = due_reminders(credits, offers, now, lambda k: k != key, self._tz)
        return next((r for r in reminders if r.notification.key == key), None)


def log_key(key: str) -> str:
    """A notification key as logs show it: a credit id in it is replaced by ~ and the first 8 hex digits of its
    SHA-256, as in credit:~1a2b3c4d:24h and new-credit:~1a2b3c4d. Other keys carry no credit id and pass unchanged."""
    if key.startswith("new-credit:"):
        return "new-credit:" + _short_hash(key.removeprefix("new-credit:"))
    if key.startswith("credit:"):
        credit_id, colon, label = key.removeprefix("credit:").rpartition(":")
        return f"credit:{_short_hash(credit_id)}:{label}" if colon else "credit:" + _short_hash(label)
    return key


def _short_hash(text: str) -> str:
    return "~" + hashlib.sha256(text.encode()).hexdigest()[:8]
