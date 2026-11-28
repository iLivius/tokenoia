"""Polling cadences and the failure backoff."""
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from tokenoia.config import Config

_MAX_CLAUDE_INTERVAL_MINUTES = 24 * 60   # keeps a huge configured value from overflowing timedelta later
_ACTIVE_WINDOW = timedelta(minutes=10)


@dataclass(frozen=True)
class Cadence:
    """How often each read happens."""
    claude: timedelta
    codex_active: timedelta
    codex_idle: timedelta
    codex_details: timedelta


def cadence_for(config: Config) -> Cadence:
    if config.role == "secondary":
        return Cadence(timedelta(minutes=30), timedelta(minutes=5), timedelta(minutes=5), timedelta(minutes=30))
    floor = 15 if config.claude_helper_mode == "on-demand" else 5
    minutes = min(max(floor, config.claude_interval_minutes), _MAX_CLAUDE_INTERVAL_MINUTES)
    return Cadence(timedelta(minutes=minutes), timedelta(seconds=60), timedelta(minutes=5), timedelta(minutes=30))


def manual_refresh_gap(config: Config) -> timedelta:
    """The least time between two manual Claude refreshes."""
    return timedelta(minutes=15 if config.claude_helper_mode == "on-demand" else 2)


class Backoff:
    """The delay after consecutive failures: it doubles from base up to cap, and reset() starts over."""

    def __init__(self, base: timedelta, cap: timedelta = timedelta(minutes=60),
                 initial: timedelta | None = None) -> None:
        self._base = base
        self._cap = cap
        self._delay = base if initial is None else initial

    def failure(self) -> timedelta:
        self._delay = min(2 * self._delay, self._cap)
        return self._delay

    def reset(self) -> None:
        self._delay = self._base


def codex_is_active(samples: Sequence[tuple[datetime, float]], now: datetime) -> bool:
    """Return whether the latest change between two consecutive samples happened within the last 10 minutes."""
    for (_, before), (at, after) in zip(reversed(samples[:-1]), reversed(samples[1:])):
        if after != before:
            return at >= now - _ACTIVE_WINDOW
    return False
