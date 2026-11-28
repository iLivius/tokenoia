"""Turns the Codex app-server's account/rateLimits/read result into a ProviderSnapshot."""
from dataclasses import replace
from datetime import datetime

from tokenoia.identity import hash_account
from tokenoia.model import HEALTH_OK, Credit, Provider, ProviderSnapshot, Window, WindowKind
from tokenoia.timeutil import from_epoch

_KNOWN_WINDOWS = ((300, WindowKind.FIVE_HOUR, "5-hour"), (10080, WindowKind.WEEKLY, "Weekly"),
                  (43200, WindowKind.MONTHLY, "Monthly"))
_TOLERANCE = 0.05


def label_window(duration_minutes: int | None) -> tuple[WindowKind, str]:
    """Name a window by its length, matching 5 hours, a week and a month within 5 %."""
    if duration_minutes is None:
        return WindowKind.OTHER, "Window"
    for minutes, kind, label in _KNOWN_WINDOWS:
        if abs(duration_minutes - minutes) <= minutes * _TOLERANCE:
            return kind, label
    return WindowKind.OTHER, f"{round(duration_minutes / 60)} h window"


def main_bucket(resp: dict) -> dict:
    """Return the "codex" bucket of rateLimitsByLimitId when present, otherwise rateLimits."""
    return (resp.get("rateLimitsByLimitId") or {}).get("codex") or resp["rateLimits"]


def parse_rate_limits(resp: dict, taken_at: datetime) -> ProviderSnapshot:
    bucket = main_bucket(resp)
    windows = _bucket_windows(bucket, "codex", None)
    if windows:
        top = max(range(len(windows)), key=lambda i: (windows[i].used_percent, -i))
        windows[top] = replace(windows[top], is_headline=True)
    for limit_id, other in (resp.get("rateLimitsByLimitId") or {}).items():
        if limit_id not in ("codex", bucket.get("limitId")):
            prefix = other.get("limitName") or other.get("normalModelSlug") or limit_id
            windows += _bucket_windows(other, limit_id, prefix)
    details = resp.get("rateLimitResetCredits")
    available = details["availableCount"] if details else None
    listed = details.get("credits") if details else None
    credits = None if listed is None else tuple(sorted(map(_credit, listed), key=_expiry_nulls_last))
    account = resp.get("accountId")
    return ProviderSnapshot(
        provider=Provider.CODEX, taken_at=taken_at, data_as_of=taken_at,
        account=hash_account(account) if account else None, plan=bucket.get("planType"),
        windows=tuple(windows), credits=credits, credits_available=available,
        extra=_extra(resp, bucket), health=HEALTH_OK, source="app-server")


def _bucket_windows(bucket: dict, limit_id: str, label_prefix: str | None) -> list[Window]:
    windows = []
    for slot in ("primary", "secondary"):
        raw = bucket.get(slot)
        if not raw:
            continue
        minutes = raw.get("windowDurationMins")
        kind, label = label_window(minutes)
        resets = raw.get("resetsAt")
        windows.append(Window(
            key=f"{limit_id}:{minutes}", kind=kind, label=f"{label_prefix} · {label}" if label_prefix else label,
            used_percent=float(raw["usedPercent"]), resets_at=None if resets is None else from_epoch(resets),
            duration_minutes=minutes))
    return windows


def _credit(raw: dict) -> Credit:
    expires = raw.get("expiresAt")
    return Credit(id=raw["id"], title=raw.get("title"), description=raw.get("description"),
                  granted_at=from_epoch(raw["grantedAt"]), expires_at=None if expires is None else from_epoch(expires),
                  status=raw["status"], reset_type=raw["resetType"])


def _expiry_nulls_last(credit: Credit) -> tuple[bool, datetime]:
    return credit.expires_at is None, credit.expires_at or datetime.min.replace(tzinfo=credit.granted_at.tzinfo)


def _extra(resp: dict, bucket: dict) -> dict:
    credits = bucket.get("credits") or {}
    candidates = {
        "credits_balance": credits.get("balance"), "credits_unlimited": credits.get("unlimited"),
        "has_credits": credits.get("hasCredits"),
        "rate_limit_reached_type": bucket.get("rateLimitReachedType"),
        "spend_control_reached": bucket.get("spendControlReached"), "individual_limit": bucket.get("individualLimit"),
        "ordinary_usage_allowed": resp.get("ordinaryUsageAllowed"),
    }
    return {k: v for k, v in candidates.items() if v is not None}
