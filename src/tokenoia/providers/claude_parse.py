"""Turns what the claude CLI reports (the /usage report or get_usage) into a ProviderSnapshot.

The field paths follow the Phase 0 recordings of claude 2.1.332 (tests/fixtures/claude/).
"""
from dataclasses import replace
from datetime import datetime

from tokenoia.identity import hash_account
from tokenoia.model import HEALTH_OK, Health, Provider, ProviderSnapshot, Window, WindowKind
from tokenoia.timeutil import parse_iso

_UNAVAILABLE = Health(False, "unavailable", "Claude Code couldn't fetch your usage right now.")
# Parsed answers that stay unhealthy as long as the account does: a helper restart wouldn't change them (Task 11).
NO_SIGN_IN_LIMITS = Health(False, "unavailable", "Plan limits aren't available for this sign-in (API key or cloud provider).")
NO_LIMITS = Health(False, "no-limits", "Claude reports no usage limits for this plan.")
_FIVE_HOURS, _WEEK = 300, 10080
# Keys of the account block that could hold a stable account id. The recording (Claude Ultra, 2.1.332) has none of them.
_ACCOUNT_ID_FIELDS = ("accountUuid", "account_uuid", "accountId", "account_id", "uuid", "id")


def parse_usage_report(report: dict | None, account: str | None, plan: str | None, taken_at: datetime) -> ProviderSnapshot:
    """Parse the usage_report of /usage's assistant line (None when the line carried a null report).

    Phase 0 Findings, "Freshness of usage_report / get_usage": usage_report is fetched on every read and carries no
    fetched-at field, so data_as_of is taken_at.
    """
    rate_limits = (report or {}).get("rate_limits")
    if not rate_limits or rate_limits.get("limits") is None:
        return _snapshot(taken_at, taken_at, account, plan, [], {}, "usage_report", _UNAVAILABLE)
    windows = []
    for raw in rate_limits["limits"]:
        percent = raw.get("percent")
        if percent is None:
            continue
        key, kind, label, minutes = _classify(raw["kind"], _scope_name(raw))
        windows.append(Window(key, kind, label, float(percent), _resets(raw.get("resets_at")), minutes,
                              is_headline=bool(raw.get("is_active"))))
    return _snapshot(taken_at, taken_at, account, plan, windows, _extra(rate_limits), "usage_report", None)


def parse_get_usage(resp: dict, account: str | None, taken_at: datetime) -> ProviderSnapshot:
    """Parse the get_usage reply, the object at response.response of the control_response.

    Phase 0 Findings, "Freshness of usage_report / get_usage": get_usage is fetched on every read and carries
    rate_limits.seven_day_breakdown.as_of, equal to the request time, so data_as_of is that value, or taken_at without it.
    """
    plan = resp.get("subscription_type")
    rate_limits = resp.get("rate_limits")
    if resp.get("rate_limits_available") is False:
        return _snapshot(taken_at, taken_at, account, plan, [], {}, "get_usage", NO_SIGN_IN_LIMITS)
    if not rate_limits:
        return _snapshot(taken_at, taken_at, account, plan, [], {}, "get_usage", _UNAVAILABLE)
    windows: dict[str, Window] = {}
    slots = [("five_hour", "session", None), ("seven_day", "weekly_all", None),
             ("seven_day_opus", "weekly_scoped", "Opus"), ("seven_day_sonnet", "weekly_scoped", "Sonnet")]
    entries = [(rate_limits.get(field), kind, name) for field, kind, name in slots]
    entries += [(m, "weekly_scoped", m.get("display_name")) for m in rate_limits.get("model_scoped") or []]
    for raw, kind, name in entries:
        if not raw or raw.get("utilization") is None:
            continue
        key, wkind, label, minutes = _classify(kind, name)
        windows.setdefault(key, Window(key, wkind, label, float(raw["utilization"]), _resets(raw.get("resets_at")), minutes))
    ordered = _ordered(list(windows.values()))
    if ordered:
        top = max(range(len(ordered)), key=lambda i: (ordered[i].used_percent, -i))
        ordered[top] = replace(ordered[top], is_headline=True)
    return _snapshot(taken_at, _as_of(rate_limits, taken_at), account, plan, ordered, _extra(rate_limits), "get_usage", None, ordered_already=True)


def account_from_initialize(resp: dict) -> tuple[str | None, str | None]:
    """Return (hashed account key, plan) from the initialize reply's account block.

    The key comes only from a stable id in that block, never from the email or organization; without one it is None.
    The recorded block (email, organization, subscriptionType, apiProvider) has no id, so the key is None there.
    """
    block = resp.get("account") or {}
    raw = next((block[f] for f in _ACCOUNT_ID_FIELDS if block.get(f)), None)
    return (hash_account(str(raw)) if raw else None), block.get("subscriptionType")


def _classify(kind: str, name: str | None) -> tuple[str, WindowKind, str, int | None]:
    if kind == "session":
        return "session", WindowKind.FIVE_HOUR, "5-hour", _FIVE_HOURS
    if kind == "weekly_all":
        return "weekly_all", WindowKind.WEEKLY, "Weekly", _WEEK
    if kind == "weekly_scoped" and name:
        return f"weekly_scoped:{name.lower()}", WindowKind.MODEL_WEEKLY, f"Weekly · {name}", _WEEK
    return kind, WindowKind.OTHER, kind, None


def _scope_name(raw: dict) -> str | None:
    return (((raw.get("scope") or {}).get("model")) or {}).get("display_name")


def _resets(value: str | None) -> datetime | None:
    return None if value is None else parse_iso(value)


def _as_of(rate_limits: dict, taken_at: datetime) -> datetime:
    as_of = (rate_limits.get("seven_day_breakdown") or {}).get("as_of")
    try:
        return parse_iso(as_of) if as_of else taken_at
    except ValueError:
        return taken_at


def _ordered(windows: list[Window]) -> list[Window]:
    """session, weekly_all, the weekly_scoped:* windows by name, then the rest as received."""
    def rank(w: Window) -> tuple[int, str]:
        if w.key == "session":
            return 0, ""
        if w.key == "weekly_all":
            return 1, ""
        if w.key.startswith("weekly_scoped:"):
            return 2, w.key
        return 3, ""
    return sorted(windows, key=rank)   # sorted is stable, so the rest keep the order received


def _extra(rate_limits: dict) -> dict:
    raw = rate_limits.get("extra_usage")
    if not raw:
        return {}
    return {"extra_usage": {"enabled": bool(raw.get("is_enabled")), "used_minor": int(raw.get("used_credits") or 0),
                            "limit_minor": raw.get("monthly_limit"), "currency": raw.get("currency")}}


def _snapshot(taken_at, data_as_of, account, plan, windows, extra, source, health, ordered_already=False) -> ProviderSnapshot:
    if not ordered_already:
        windows = _ordered(windows)
    if health is None:
        health = HEALTH_OK if windows else NO_LIMITS
    return ProviderSnapshot(provider=Provider.CLAUDE, taken_at=taken_at, data_as_of=data_as_of, account=account,
                            plan=plan, windows=tuple(windows), credits=None, credits_available=None, extra=extra,
                            health=health, source=source)
