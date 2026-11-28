"""Clocks, ISO 8601 timestamps and the time formats Tokenoia shows.

Every datetime here is aware. A naive one raises ValueError instead of being read in a guessed zone,
and every datetime returned is in UTC. Formatting drops units it doesn't show (truncates, never rounds).
"""
import time
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Protocol

# Fixed English names: strftime would follow the system locale.
_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


class Clock(Protocol):
    def now(self) -> datetime:
        """Return the current time, aware and in UTC."""


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class FakeClock:
    """A clock for tests: it stands still until advance() moves it."""

    def __init__(self, start: datetime) -> None:
        self._now = _as_utc(start)

    def now(self) -> datetime:
        return self._now

    def advance(self, delta: timedelta) -> None:
        self._now += delta


def parse_iso(s: str) -> datetime:
    """Parse an ISO 8601 timestamp that carries Z or a UTC offset, e.g. 2026-12-10T22:00Z."""
    return _as_utc(datetime.fromisoformat(s))


def from_epoch(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, UTC)


def to_iso(dt: datetime) -> str:
    """Format as UTC with a Z suffix and whole seconds, e.g. 2026-12-10T22:00:00Z."""
    return _as_utc(dt).replace(tzinfo=None).isoformat(timespec="seconds") + "Z"


def format_local(dt: datetime, tz: tzinfo | None = None) -> str:
    """Format like "Thu 10 Dec 23:00" in tz, or in the system's local zone when tz is None.

    The system zone is looked up again on every call, so a long-running process follows a zone change.
    """
    if tz is None:
        # astimezone() goes through glibc's localtime_r, which keeps the zone it loaded first until tzset()
        # re-reads TZ or /etc/localtime. When neither changed, tzset() costs a stat() of /etc/localtime.
        time.tzset()
    t = _as_utc(dt).astimezone(tz)
    return f"{_DAYS[t.weekday()]} {t.day:02d} {_MONTHS[t.month - 1]} {t.hour:02d}:{t.minute:02d}"


def format_utc(dt: datetime) -> str:
    """Format like "22:00 UTC"."""
    t = _as_utc(dt)
    return f"{t.hour:02d}:{t.minute:02d} UTC"


def format_countdown(delta: timedelta) -> str:
    """Format like "2 d 4 h", "3 h 12 min" or "45 min".

    Anything under a minute reads "<1 min", and so does a negative delta (after the clock jumps back).
    """
    minutes = delta // timedelta(minutes=1)
    if minutes < 1:
        return "<1 min"
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    if days:
        return f"{days} d {hours} h" if hours else f"{days} d"
    if hours:
        return f"{hours} h {minutes} min" if minutes else f"{hours} h"
    return f"{minutes} min"


def _as_utc(dt: datetime) -> datetime:
    if dt.utcoffset() is None:
        raise ValueError(f"{dt.isoformat()} has no UTC offset")
    return dt.astimezone(UTC)
