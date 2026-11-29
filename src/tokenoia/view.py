"""The view block of the state document: everything the tray and the widgets draw, decided once.

Levels, the meters shown at a glance, the forecast, the expiry badge, the items list and the ready-made text lines
all come from build_view, so no surface works out its own numbers and the surfaces never disagree. It is pure: the
caller passes the clock and the zone. Spec: docs/superpowers/specs/2026-11-29-tokenoia-phase2-glance-design.md 7.1.
"""
import math
from collections.abc import Sequence
from datetime import datetime, timedelta, tzinfo
from typing import Any

from tokenoia.model import Provider
from tokenoia.timeutil import format_countdown, format_local, format_short_local, parse_iso, to_iso

BADGE_WITHIN = timedelta(hours=72)
ATTENTION_EXPIRY_WITHIN = timedelta(hours=24)
FORECAST_MIN_ELAPSED = timedelta(minutes=15)
FORECAST_MIN_FRACTION = 0.05

_MAIN_KINDS = ("5h", "weekly", "monthly")
_GLYPHS = {Provider.CLAUDE: "C", Provider.CODEX: "X"}
_WAITING_MESSAGE = "Waiting for the first reading"


def round_half_up(value: float) -> int:
    """Round to the nearest whole number, halves up, as the widget's Math.round does: every surface shows the same
    digits for the same number (Python's round() sends halves to the even neighbour, so 82.5 would read 82)."""
    return math.floor(value + 0.5)


def level(used: float, thresholds: Sequence[int]) -> str:
    """Return "critical" at or above the highest threshold, "warn" at or above the lowest, else "normal"."""
    if not thresholds:
        return "normal"
    if used >= max(thresholds):
        return "critical"
    return "warn" if used >= min(thresholds) else "normal"


def pace(starts_at: datetime, resets_at: datetime, now: datetime) -> float:
    """Return how far through the window an even spread of use would be, 0 to 100."""
    span = (resets_at - starts_at).total_seconds()
    if span <= 0:
        return 100.0 if now >= resets_at else 0.0
    return min(100.0, max(0.0, (now - starts_at).total_seconds() / span * 100))


def build_view(doc: dict, thresholds: Sequence[int], now: datetime, tz: tzinfo | None = None) -> dict:
    """Build the view block from the rest of the state document."""
    providers = []
    for provider in Provider:
        if provider.value in doc["providers"]:
            providers.append(_provider_view(provider, doc["providers"][provider.value], thresholds, now, tz))
    items = _items(doc, now, tz)
    hot = [i for i in items if i["hot"]]
    attention = (any(m["glance"] and not m["stale"] and (m["level"] == "critical" or m["forecast_at"])
                     for p in providers for m in p["meters"])
                 or any(parse_iso(i["expires_at"]) - now <= ATTENTION_EXPIRY_WITHIN for i in hot))
    codex = doc["providers"].get(Provider.CODEX.value) or {}
    return {"thresholds": list(thresholds), "attention": attention, "badge": _badge(hot, now),
            "providers": providers, "items": items,
            "summary": _summary(providers, items, codex.get("credits_available"), now)}


def _provider_view(provider: Provider, section: dict | None, thresholds: Sequence[int], now: datetime,
                   tz: tzinfo | None) -> dict:
    name = provider.display
    view: dict[str, Any] = {"id": provider.value, "name": name, "glyph": _GLYPHS[provider], "plan": None,
                            "state": "waiting", "message": _WAITING_MESSAGE, "data_as_of": None,
                            "stale_as_of": None, "meters": [], "extra_text": None}
    if section is None:
        return view
    plan = section.get("plan")
    view["plan"] = plan[:1].upper() + plan[1:] if plan else None
    view["data_as_of"] = section.get("data_as_of")
    extra_usage = (section.get("extra") or {}).get("extra_usage")
    if isinstance(extra_usage, dict) and "enabled" in extra_usage:
        view["extra_text"] = "Extra usage: on" if extra_usage["enabled"] else "Extra usage: off"
    if section["health"]["ok"]:
        view["state"], view["message"] = "ok", ""
        windows, stale = section["windows"], False
    else:
        view["state"], view["message"] = "error", section["health"]["message"]
        # An old window is shown greyed out but never carried into a fresh snapshot (spec 7.3).
        last_good = section.get("last_good")
        windows, stale = (last_good["windows"], True) if last_good else ([], False)
        if last_good:
            view["stale_as_of"] = last_good["data_as_of"]
    view["meters"] = _meters(provider, windows, stale, thresholds, now, tz)
    return view


def _meters(provider: Provider, windows: list[dict], stale: bool, thresholds: Sequence[int], now: datetime,
            tz: tzinfo | None) -> list[dict]:
    def is_main(w: dict) -> bool:
        return w["kind"] in _MAIN_KINDS and (provider is not Provider.CODEX or w["key"].startswith("codex:"))

    main = sorted((w for w in windows if is_main(w)), key=lambda w: _MAIN_KINDS.index(w["kind"]))
    ordered = main + [w for w in windows if not is_main(w)]
    fullest = max(windows, key=lambda w: w["used_percent"], default=None) if not main else None
    join_at = min(thresholds) if thresholds else None
    meters = []
    for w in ordered:
        used = float(w["used_percent"])
        joins = (w in main or w is fullest
                 or (not stale and join_at is not None and used >= join_at))
        meters.append(_meter(provider, w, w in main, joins, stale, used, thresholds, now, tz))
    return meters


def _meter(provider: Provider, w: dict, main: bool, glance: bool, stale: bool, used: float,
           thresholds: Sequence[int], now: datetime, tz: tzinfo | None) -> dict:
    resets = parse_iso(w["resets_at"]) if w.get("resets_at") else None
    minutes = w.get("duration_minutes")
    starts = resets - timedelta(minutes=minutes) if resets and minutes else None
    resets_text = format_short_local(resets, now, tz) if resets else None
    short = w["kind"] if main else _decapitalised(w["label"])
    resets_part = f"resets {resets_text}" if resets_text else "no reset time reported"
    forecast_at = forecast_text = None
    if glance and not stale:
        forecast_at, forecast_text = _forecast(used, starts, resets, now, tz)
    return {"key": w["key"], "label": w["label"], "short": short, "main": main, "glance": glance, "stale": stale,
            "used": used, "level": "normal" if stale else level(used, thresholds),
            "starts_at": to_iso(starts) if starts else None, "resets_at": to_iso(resets) if resets else None,
            "resets_text": resets_text, "forecast_at": forecast_at, "forecast_text": forecast_text,
            "row_text": f"{provider.display} {short} {round_half_up(used)}% · {resets_part}"}


def _decapitalised(label: str) -> str:
    """Lowercase the first letter of "Weekly · Fable", but leave acronyms such as "GPT-X · 5-hour" alone."""
    if len(label) > 1 and label[1].islower():
        return label[0].lower() + label[1:]
    return label


def _forecast(used: float, starts: datetime | None, resets: datetime | None, now: datetime,
              tz: tzinfo | None) -> tuple[str | None, str | None]:
    """Return (forecast_at, forecast_text): when the average rate so far would reach 100 % before the reset."""
    if used >= 100:
        return None, "Limit reached"
    if starts is None or resets is None or now >= resets or used <= 0:
        return None, None
    elapsed = now - starts
    if elapsed < max(FORECAST_MIN_ELAPSED, FORECAST_MIN_FRACTION * (resets - starts)):
        return None, None
    t100 = now + (100 - used) * elapsed / used
    if t100 >= resets:
        return None, None
    return to_iso(t100), f"Limit around {format_short_local(t100, now, tz)} at this pace"


def _items(doc: dict, now: datetime, tz: tzinfo | None) -> list[dict]:
    found = []
    codex = doc["providers"].get(Provider.CODEX.value) or {}
    for c in codex.get("credits") or []:
        if c["status"] == "available":
            title = c.get("description") or "Codex reset credit"
            found.append(("credit", Provider.CODEX.value, c["id"], title, c.get("expires_at")))
    for o in doc.get("offers", []):
        if not o["used"]:
            title = f"{Provider(o['provider']).display}: {o['title']}"
            found.append(("offer", o["provider"], o["id"], title, o.get("expires_at")))
    items = []
    for kind, provider, item_id, title, expires in found:
        at = parse_iso(expires) if expires else None
        if at is not None and at <= now:
            continue
        items.append((at, {"kind": kind, "provider": provider, "id": item_id, "title": title,
                           "expires_at": to_iso(at) if at else None,
                           "expires_text": format_local(at, tz) if at else None,
                           "hot": at is not None and at - now <= BADGE_WITHIN}))
    items.sort(key=lambda pair: (pair[0] is None, pair[0] or now))
    return [item for _, item in items]


def _badge(hot: list[dict], now: datetime) -> dict | None:
    if not hot:
        return None
    soonest = hot[0]  # items are sorted by expiry
    countdown = format_countdown(parse_iso(soonest["expires_at"]) - now)
    if len(hot) == 1:
        text = f"{soonest['title']} expires in {countdown}"
    else:
        text = f"{len(hot)} credits and offers expire within 3 days; the next in {countdown}"
    return {"count": len(hot), "next_expires_at": soonest["expires_at"], "text": text}


def _summary(providers: list[dict], items: list[dict], credits_available: int | None, now: datetime) -> list[str]:
    lines: list[str] = []
    for p in providers:
        if p["state"] == "ok":
            lines += [m["row_text"] for m in p["meters"] if m["glance"]]
        else:
            lines.append(f"{p['name']}: {p['message']}")
    # The count is the service's own (what `tokenoia status` prints); the expiry comes from the soonest listed credit.
    credits = [i for i in items if i["kind"] == "credit" and i["expires_at"]]
    n = credits_available if credits_available is not None else len([i for i in items if i["kind"] == "credit"])
    if n and credits:
        lines.append(f"Codex: {n} {'reset' if n == 1 else 'resets'}, next expires in "
                     f"{format_countdown(parse_iso(credits[0]['expires_at']) - now)}")
    for i in items:
        if i["kind"] == "offer":
            when = f", expires in {format_countdown(parse_iso(i['expires_at']) - now)}" if i["expires_at"] else ""
            lines.append(f"{i['title']}{when}")
    return lines
