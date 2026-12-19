"""The dataclasses every module shares. Every datetime in them is aware and in UTC."""
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from tokenoia.timeutil import parse_iso, to_iso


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


@dataclass(frozen=True)
class SharedItem:
    """One shared item. data holds its fields as they appear in the file, with times as to_iso text."""
    kind: str   # offer, sent or snooze
    id: str     # the offer id, or the notification key
    data: dict[str, Any]
    updated_at: datetime
    machine_id: str
    deleted: bool = False


def snapshot_to_dict(s: ProviderSnapshot, include_account: bool = True) -> dict:
    """Return the snapshot as JSON-ready data. Times are to_iso text, so they lose their sub-second part.

    include_account=False leaves out the account hash, for the shared folder.
    """
    d = {
        "provider": s.provider.value,
        "taken_at": to_iso(s.taken_at),
        "data_as_of": _iso_or_none(s.data_as_of),
        "plan": s.plan,
        "windows": [{"key": w.key, "kind": w.kind.value, "label": w.label, "used_percent": w.used_percent,
                     "resets_at": _iso_or_none(w.resets_at), "duration_minutes": w.duration_minutes,
                     "is_headline": w.is_headline} for w in s.windows],
        "credits": None if s.credits is None else [
            {"id": c.id, "title": c.title, "description": c.description, "granted_at": to_iso(c.granted_at),
             "expires_at": _iso_or_none(c.expires_at), "status": c.status, "reset_type": c.reset_type}
            for c in s.credits],
        "credits_available": s.credits_available,
        "extra": s.extra,
        "health": {"ok": s.health.ok, "code": s.health.code, "message": s.health.message,
                   "retry_at": _iso_or_none(s.health.retry_at), "since": _iso_or_none(s.health.since)},
        "source": s.source,
    }
    if include_account:
        d["account"] = s.account
    return d


def snapshot_from_dict(d: dict) -> ProviderSnapshot:
    """Rebuild a snapshot from snapshot_to_dict data. Unknown keys are ignored; a missing account reads as None."""
    h = d["health"]
    return ProviderSnapshot(
        provider=Provider(d["provider"]),
        taken_at=parse_iso(d["taken_at"]),
        data_as_of=_parse_or_none(d["data_as_of"]),
        account=d.get("account"),
        plan=d["plan"],
        windows=tuple(Window(w["key"], WindowKind(w["kind"]), w["label"], w["used_percent"],
                             _parse_or_none(w["resets_at"]), w["duration_minutes"], w["is_headline"])
                      for w in d["windows"]),
        credits=None if d["credits"] is None else tuple(
            Credit(c["id"], c["title"], c["description"], parse_iso(c["granted_at"]), _parse_or_none(c["expires_at"]),
                   c["status"], c["reset_type"]) for c in d["credits"]),
        credits_available=d["credits_available"],
        extra=d["extra"],
        health=Health(h["ok"], h["code"], h["message"], _parse_or_none(h["retry_at"]), _parse_or_none(h["since"])),
        source=d["source"])


def _iso_or_none(dt: datetime | None) -> str | None:
    return None if dt is None else to_iso(dt)


def _parse_or_none(s: str | None) -> datetime | None:
    return None if s is None else parse_iso(s)
