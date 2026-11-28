"""The dataclasses every module shares. Every datetime in them is aware and in UTC."""
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class Provider(StrEnum):
    CLAUDE = "claude"
    CODEX = "codex"

    @property
    def display(self) -> str:
        """The name used in copy: "Claude" or "Codex"."""
        return _DISPLAY_NAMES[self]


_DISPLAY_NAMES = {Provider.CLAUDE: "Claude", Provider.CODEX: "Codex"}


class WindowKind(StrEnum):
    FIVE_HOUR = "5h"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    MODEL_WEEKLY = "model-weekly"
    OTHER = "other"


@dataclass(frozen=True)
class Window:
    """One usage limit, such as the 5-hour or the weekly window."""
    key: str
    kind: WindowKind
    label: str
    used_percent: float
    resets_at: datetime | None
    duration_minutes: int | None
    is_headline: bool = False


@dataclass(frozen=True)
class Credit:
    """A Codex reset credit."""
    id: str
    title: str | None
    description: str | None
    granted_at: datetime
    expires_at: datetime | None
    status: str
    reset_type: str


@dataclass(frozen=True)
class Offer:
    """An offer that expires, such as a free Claude reset.

    updated_at and machine_id record the last change and the machine that made it.
    """
    id: str
    provider: Provider
    title: str
    expires_at: datetime
    link: str | None
    used: bool
    updated_at: datetime
    machine_id: str
    source: str = "user"


@dataclass(frozen=True)
class Health:
    """Whether a provider can be read. since is when the current problem began."""
    ok: bool
    code: str
    message: str
    retry_at: datetime | None = None
    since: datetime | None = None


HEALTH_OK = Health(True, "ok", "")


@dataclass(frozen=True)
class ProviderSnapshot:
    """One read of a provider.

    account is a hash_account value, never a raw id or an email. source names the route the data came from:
    "usage_report", "get_usage", "app-server", "add-on" or "none".
    """
    provider: Provider
    taken_at: datetime
    data_as_of: datetime | None
    account: str | None
    plan: str | None
    windows: tuple[Window, ...]
    credits: tuple[Credit, ...] | None
    credits_available: int | None
    extra: dict
    health: Health
    source: str


@dataclass(frozen=True)
class Event:
    """Something the sentinel detected, such as a reset or a crossed threshold."""
    kind: str
    provider: Provider
    window_key: str | None
    at: datetime
    detail: dict
    key: str
    notify: bool


@dataclass(frozen=True)
class RedeemAttempt:
    """An attempt to redeem a Codex reset credit."""
    attempt_id: str
    credit_id: str
    idempotency_key: str
    state: str
    outcome: str | None
    created_at: datetime
    updated_at: datetime
