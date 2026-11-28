"""Reminder rules: which credits and offers get a reminder before they expire, and what it says."""
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from functools import partial

from tokenoia.model import Credit, Offer
from tokenoia.notification import Notification, Urgency
from tokenoia.timeutil import format_countdown, format_local, format_utc

# How long before an expiry each reminder falls due, with the label that goes into its key.
REMINDER_OFFSETS = ((timedelta(hours=72), "72h"), (timedelta(hours=24), "24h"), (timedelta(hours=1), "1h"))

# The buttons of the 72 h and 24 h reminders. The 1 h reminder has none: a 1 h snooze of it would end at or after the
# expiry, so the button would silently cancel the last warning.
_SNOOZE = (("snooze-1h", "Snooze 1 h"),)


@dataclass(frozen=True)
class Reminder:
    """A reminder that is due.

    keys_to_record are the keys to record once it has gone out or been muted: its own, and those of the larger
    offsets, which it supersedes.
    """
    notification: Notification
    keys_to_record: tuple[str, ...]


def due_reminders(credits: Iterable[Credit], offers: Iterable[Offer], now: datetime,
                  is_sent: Callable[[str], bool], tz: tzinfo | None = None) -> list[Reminder]:
    """Return the reminders due at now, at most one per item.

    The items are the available credits that expire and the unused offers. An offset has passed when now lies
    between expires_at - offset and expires_at. An item gets a reminder for its smallest passed offset only, keyed
    f"{subject}:{id}:{label}", unless is_sent says that key went out already. So after a long sleep, the most urgent
    reminder stands in for the ones missed. Times show in tz, or in the system's local zone when tz is None.
    """
    items = [(f"credit:{c.id}", c.expires_at, partial(_credit_text, c))
             for c in credits if c.status == "available" and c.expires_at is not None]
    items += [(f"offer:{o.id}", o.expires_at, partial(_offer_text, o)) for o in offers if not o.used]
    reminders = []
    for item, expires_at, compose in items:
        # Smallest offset first. Every larger offset passed before the smallest one did.
        passed = [label for offset, label in sorted(REMINDER_OFFSETS) if expires_at - offset <= now < expires_at]
        keys = tuple(f"{item}:{label}" for label in passed)
        if not keys or is_sent(keys[0]):
            continue
        when = f"{format_local(expires_at, tz)} ({format_utc(expires_at)})"
        title, body = compose(format_countdown(expires_at - now), when)
        urgency, actions = (Urgency.CRITICAL, ()) if passed[0] == "1h" else (Urgency.NORMAL, _SNOOZE)
        reminders.append(Reminder(Notification(keys[0], title, body, urgency, actions), keys))
    return reminders


def _credit_text(credit: Credit, countdown: str, when: str) -> tuple[str, str]:
    return (f"Codex reset credit expires in {countdown}",
            f"{credit.title or 'A reset credit'} expires {when}. Redeem it in Codex before then.")


def _offer_text(offer: Offer, countdown: str, when: str) -> tuple[str, str]:
    redeem = f"Redeem it at {offer.link}." if offer.link else "Redeem it before then."
    return f"{offer.provider.display} offer expires in {countdown}", f"{offer.title} expires {when}. {redeem}"
