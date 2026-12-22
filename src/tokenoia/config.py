"""config.toml: the role, notifications, quiet hours and provider settings.

A missing file means the defaults. An invalid value raises ConfigError, whose message names the file and the key.
Unknown keys are only logged, so a typo doesn't stop the service.
"""
import logging
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from functools import partial
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

ROLES = ("primary", "secondary")
HELPER_MODES = ("long-lived", "on-demand")
TRAY_SHOWS = ("auto", "always", "never")   # auto: hide the tray item while a panel widget shows the numbers


class ConfigError(Exception):
    """The config file can't be read, or holds an invalid value."""


@dataclass(frozen=True)
class QuietHours:
    """A daily window of local time, from start up to, not including, end. It wraps past midnight when end < start."""
    start: time
    end: time

    def __post_init__(self) -> None:
        if self.start == self.end:
            raise ValueError("the quiet hours must start and end at different times")

    def contains(self, local: datetime) -> bool:
        """Return whether local, a time in the user's zone, lies in the window."""
        t = local.time()
        if self.start < self.end:
            return self.start <= t < self.end
        return t >= self.start or t < self.end

    def end_after(self, local: datetime) -> datetime:
        """Return the first time after local at which the window ends, in local's zone."""
        end = datetime.combine(local.date(), self.end, local.tzinfo)
        if end <= local:
            end = datetime.combine(local.date() + timedelta(days=1), self.end, local.tzinfo)
        return end


@dataclass(frozen=True)
class Config:
    role: str = "primary"
    shared_folder: Path | None = None
    mute_notifications: bool = False
    quiet_hours: QuietHours | None = None
    thresholds: tuple[int, ...] = (80, 95)
    claude_enabled: bool = True   # false switches Claude off: never started, read, checked or notified about
    claude_interval_minutes: int = 10
    claude_helper_mode: str = "long-lived"
    claude_binary: Path | None = None
    claude_config_dir: Path | None = None
    codex_enabled: bool = True    # the same for Codex
    codex_binary: Path | None = None
    codex_home: Path | None = None
    tray_show: str = "auto"
    codex_redeem_enabled: bool = False

    def enabled(self, provider: str) -> bool:
        """Return whether the provider, "claude" or "codex" (a model.Provider), is switched on."""
        return {"claude": self.claude_enabled, "codex": self.codex_enabled}[provider]


def load_config(path: Path) -> Config:
    """Read the config file at path. A missing file means the defaults."""
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        return Config()
    except OSError as e:
        raise ConfigError(f"{path} can't be read: {e.strerror}") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise ConfigError(f"{path} is not valid TOML: {e}") from None
    try:
        return _parse(data, path)
    except ConfigError as e:
        raise ConfigError(f"{path}: {e}") from None


def _choice(value: Any, name: str, choices: tuple[str, ...]) -> str:
    if value not in choices:
        raise ConfigError(f"{name} must be " + " or ".join(f'"{c}"' for c in choices))
    return value


def _bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{name} must be true or false")
    return value


def _interval(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):   # TOML's true and false are ints to Python
        raise ConfigError(f"{name} must be an integer")
    return value   # as written: the scheduler applies the floors, and logs them (cadence_notes)


def _path(value: Any, name: str) -> Path | None:
    """Return the path with ~ expanded, or None for "" (unset)."""
    if value == "":
        return None
    try:
        path = Path(value).expanduser() if isinstance(value, str) else None
    except RuntimeError:   # ~user names an unknown user
        path = None
    if path is None or not path.is_absolute():
        raise ConfigError(f"{name} must be an absolute path or start with ~")
    return path


def _quiet_hours(value: Any, name: str) -> QuietHours:
    match = re.fullmatch(r"([0-9]{2}):([0-9]{2})-([0-9]{2}):([0-9]{2})", value) if isinstance(value, str) else None
    if match:
        h1, m1, h2, m2 = map(int, match.groups())
        try:
            return QuietHours(time(h1, m1), time(h2, m2))
        except ValueError:   # an hour or minute out of range, or the same start and end
            pass
    raise ConfigError(f'{name} must be "HH:MM-HH:MM" with different start and end times, such as "22:30-07:30"')


def _thresholds(value: Any, name: str) -> tuple[int, ...]:
    if not isinstance(value, list) or not all(
            isinstance(t, int) and not isinstance(t, bool) and 1 <= t <= 100 for t in value):
        raise ConfigError(f"{name} must be a list of integers from 1 to 100")
    return tuple(sorted(set(value)))


# Each key, as (its table, or None for the top level; the key; the Config field; the reader). A reader takes the
# value and the key's full name, for its error message.
_KEYS: tuple[tuple[str | None, str, str, Callable[[Any, str], Any]], ...] = (
    (None, "role", "role", partial(_choice, choices=ROLES)),
    (None, "shared_folder", "shared_folder", _path),
    (None, "mute_notifications", "mute_notifications", _bool),
    (None, "quiet_hours", "quiet_hours", _quiet_hours),
    (None, "thresholds", "thresholds", _thresholds),
    ("claude", "enabled", "claude_enabled", _bool),
    ("claude", "interval_minutes", "claude_interval_minutes", _interval),
    ("claude", "helper_mode", "claude_helper_mode", partial(_choice, choices=HELPER_MODES)),
    ("claude", "binary", "claude_binary", _path),
    ("claude", "config_dir", "claude_config_dir", _path),
    ("codex", "enabled", "codex_enabled", _bool),
    ("codex", "binary", "codex_binary", _path),
    ("codex", "home", "codex_home", _path),
    ("codex", "redeem_enabled", "codex_redeem_enabled", _bool),
    ("tray", "show", "tray_show", partial(_choice, choices=TRAY_SHOWS)),
)
_TABLES = ("claude", "codex", "tray")


def _parse(data: dict[str, Any], path: Path) -> Config:
    tables: dict[str | None, dict[str, Any]] = {None: data}
    for name in _TABLES:
        tables[name] = data.get(name, {})
        if not isinstance(tables[name], dict):
            raise ConfigError(f"{name} must be a table")
    known = {(table, key) for table, key, _, _ in _KEYS}
    unknown = [key for key in data if (None, key) not in known and key not in _TABLES]
    unknown += [f"{name}.{key}" for name in _TABLES for key in tables[name] if (name, key) not in known]
    if unknown:
        log.warning("%s: ignoring unknown keys: %s", path, ", ".join(unknown))
    fields = {field: read(tables[table][key], f"{table}.{key}" if table else key)
              for table, key, field, read in _KEYS if key in tables[table]}
    return Config(**fields)
