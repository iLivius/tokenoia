"""What the tray item shows, computed from the view (pure, no D-Bus).

The label, the tooltip, the menu rows, the status and the bar pixmaps all come from the one view the widgets use, so
the tray and the panel widget never disagree about a number or a colour. Spec: docs/superpowers/specs/
2026-11-29-tokenoia-phase2-glance-design.md 7.2.
"""

import html
from collections.abc import Sequence
from dataclasses import dataclass

from tokenoia.view import round_half_up

SIZES = (16, 22, 32, 44, 64)
REFRESH_ID = 101  # the dbusmenu id of "Refresh"
SETTINGS_ID = 102  # "Settings…", after Refresh

# ARGB bytes: the fill by level, on a half-transparent grey track that reads on light and dark panels.
TRACK = (0x80, 0x80, 0x80, 0x80)
FILLS = {"normal": (0xff, 0x3d, 0xae, 0xe9), "warn": (0xff, 0xf0, 0xa0, 0x20), "critical": (0xff, 0xe5, 0x48, 0x4d)}
_CLEAR = (0, 0, 0, 0)


@dataclass(frozen=True)
class TrayContent:
    label: str
    tooltip_title: str
    tooltip_html: str
    rows: tuple[str, ...]
    status: str
    pixmaps: tuple[tuple[int, int, bytes], ...]


def _fullest(provider: dict) -> dict | None:
    """The provider's fullest glance meter that holds fresh data."""
    meters = [m for m in provider["meters"] if m["glance"] and not m["stale"]]
    return max(meters, key=lambda m: m["used"], default=None) if provider["state"] == "ok" else None


def label(view: dict) -> str:
    parts = []
    for p in view["providers"]:
        meter = _fullest(p)
        parts.append(f"{p['glyph']} {round_half_up(meter['used'])}%" if meter else f"{p['glyph']} –")
    return " · ".join(parts)


def status(view: dict, widget_active: bool, show: str) -> str:
    if view["attention"]:
        return "NeedsAttention"
    return "Passive" if widget_active and show == "auto" else "Active"


def menu_label(text: str) -> str:
    """dbusmenu reads a single "_" as a mnemonic marker, so double it to show it literally."""
    return text.replace("_", "__")


def _bar_geometry(size: int, count: int) -> list[tuple[int, int]]:
    """(left, width) of each bar, scaled from the 22 px layout: width 7, gap 4, top 1, height 20."""
    gap = max(1, round(0.18 * size))
    if count == 1:
        width = 2 * round(0.25 * size)  # even, so it centres exactly
        return [((size - width) // 2, width)]
    width = round(0.32 * size)
    left = (size - 2 * width - gap) // 2
    return [(left, width), (left + width + gap, width)]


def pixmap(size: int, bars: Sequence[tuple[float, str]]) -> bytes:
    """ARGB32 (bytes A, R, G, B), one bar per (used, level), filled from the bottom."""
    top = max(1, round(size / 22))
    height = round(0.9 * size)
    cells = [_CLEAR] * (size * size)
    for (left, width), (used, lvl) in zip(_bar_geometry(size, len(bars)), bars):
        filled = round_half_up(height * min(max(used, 0.0), 100.0) / 100)
        for y in range(top, top + height):
            colour = FILLS.get(lvl, FILLS["normal"]) if y >= top + height - filled else TRACK
            for x in range(left, left + width):
                cells[y * size + x] = colour
    return bytes(b for cell in cells for b in cell)


def _bars(view: dict) -> list[tuple[float, str]]:
    bars = []
    for p in view["providers"]:
        meter = _fullest(p)
        bars.append((meter["used"], meter["level"]) if meter else (0.0, "normal"))
    return bars


def tray_content(view: dict, widget_active: bool, show: str) -> TrayContent:
    bars = _bars(view)
    return TrayContent(
        label=label(view),
        tooltip_title="Tokenoia",
        tooltip_html="<br>".join(html.escape(line) for line in view["summary"]),
        rows=tuple(view["summary"]),
        status=status(view, widget_active, show),
        pixmaps=tuple((s, s, pixmap(s, bars)) for s in SIZES))
