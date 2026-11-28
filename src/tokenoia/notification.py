"""The notification model: what Tokenoia shows on the desktop, apart from how it gets there."""
from dataclasses import dataclass
from enum import IntEnum


class Urgency(IntEnum):
    """The urgency levels of the freedesktop notification spec."""
    LOW = 0
    NORMAL = 1
    CRITICAL = 2


@dataclass(frozen=True)
class Notification:
    """A desktop notification.

    key names what it is about, such as "offer:a1b2c3d4:72h"; the store's notification log records the keys sent.
    actions are (id, label) pairs, one per button.
    """
    key: str
    title: str
    body: str
    urgency: Urgency = Urgency.NORMAL
    actions: tuple[tuple[str, str], ...] = ()
