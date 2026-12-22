"""What the tray item shows, computed from the view (pure, no D-Bus).

The label, the tooltip, the menu rows, the status and the bar pixmaps all come from the one view the widgets use, so
the tray and the panel widget never disagree about a number or a colour. Spec: docs/superpowers/specs/
2026-11-29-tokenoia-phase2-glance-design.md 7.2. Tokenoia's GNOME Shell extension shows the same label, bars and menu
from the tray document (tray_doc), which the service serves with GetTray and TrayChanged.
"""

import html
import math
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import timedelta

from tokenoia.view import round_half_up

SIZES = (16, 22, 32, 44, 64)
REFRESH_ID = 101  # the dbusmenu id of "Refresh"
SETTINGS_ID = 102  # "Settings…", after Refresh
OPEN_DASHBOARD_ID = 103  # "Open dashboard", first in the menu
DASHBOARD_SEPARATOR_ID = 104  # the separator under it

# ARGB bytes: the fill by level, on a half-transparent grey track that reads on light and dark panels.
TRACK = (0x80, 0x80, 0x80, 0x80)
FILLS = {"normal": (0xff, 0x3d, 0xae, 0xe9), "warn": (0xff, 0xf0, 0xa0, 0x20), "critical": (0xff, 0xe5, 0x48, 0x4d)}
_CLEAR = (0, 0, 0, 0)
# The "_" that GNOME Shell's AppIndicator extension takes for the mnemonic marker: the first before another character.
_GNOME_MARKER = re.compile(r"_(?=[^_])")


@dataclass(frozen=True)
class RefreshRow:
    """The menu's "Refresh" row: its label, and whether a click can start a read now."""
    label: str = "Refresh"
    enabled: bool = True


@dataclass(frozen=True)
class TrayContent:
    label: str
    tooltip_title: str
    tooltip_html: str
    rows: tuple[str, ...]
    status: str
    pixmaps: tuple[tuple[int, int, bytes], ...]
    refresh: RefreshRow = RefreshRow()


def refresh_row(wait: timedelta) -> RefreshRow:
    """The Refresh row when a click can start no read before wait has passed: the soonest of the providers' waits.

    While there is a wait the row reads "Refresh in N min" and is greyed out, so a click never does nothing unseen. N
    is rounded up, so at least 1, and the row never promises a read sooner than the service takes one.
    """
    if wait <= timedelta(0):
        return RefreshRow()
    return RefreshRow(f"Refresh in {math.ceil(wait / timedelta(minutes=1))} min", enabled=False)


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


def status(view: dict, widget_active: bool, show: str, extension: bool = False) -> str:
    """The item's status. "Passive" hides it: from the top bar on GNOME, among the tray's extra items on KDE.

    With show "auto" it steps aside for Tokenoia's GNOME Shell extension, which shows the same label in the same top
    bar, attention or not; and for a KDE panel widget, unless something needs attention.
    """
    if extension and show == "auto":
        return "Passive"
    if view["attention"]:
        return "NeedsAttention"
    return "Passive" if widget_active and show == "auto" else "Active"


def menu_label(text: str, *, gnome: bool = False) -> str:
    """The dbusmenu label that shows text exactly: on GNOME Shell's AppIndicator extension when gnome is set, else on
    KDE's host and any other.

    dbusmenu reads a single "_" as a mnemonic marker and "__" as a "_", as KDE's host does, so every "_" is doubled.
    GNOME's extension instead runs label.replace(/_([^_])/, '$1') (dbusMenu.js): it removes only the first "_" that
    comes before a character other than "_", and shows the rest as it is. So for it only that "_" is doubled, and the
    extension removes the added one; a text with no such "_" goes as it is.
    """
    if gnome:
        return _GNOME_MARKER.sub("__", text, count=1)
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


def _bar_extent(size: int) -> tuple[int, int]:
    """(top, height) of the bars, the same for each."""
    return max(1, round(size / 22)), round(0.9 * size)


def _filled(height: int, used: float) -> int:
    """How many of a bar's height rows its fill takes, from the bottom."""
    return round_half_up(height * min(max(used, 0.0), 100.0) / 100)


def pixmap(size: int, bars: Sequence[tuple[float, str]]) -> bytes:
    """ARGB32 (bytes A, R, G, B), one bar per (used, level), filled from the bottom."""
    top, height = _bar_extent(size)
    cells = [_CLEAR] * (size * size)
    for (left, width), (used, lvl) in zip(_bar_geometry(size, len(bars)), bars):
        filled = _filled(height, used)
        for y in range(top, top + height):
            colour = FILLS.get(lvl, FILLS["normal"]) if y >= top + height - filled else TRACK
            for x in range(left, left + width):
                cells[y * size + x] = colour
    return bytes(b for cell in cells for b in cell)


SVG_LAYOUT = 16   # the pixmap layout the extension's bars follow
SVG_SCALE = 4     # the SVG's size, in layouts


def bars_svg(bars: Sequence[tuple[float, str]]) -> str:
    """The bars of pixmap as an SVG, for Tokenoia's GNOME Shell extension: the 16 px layout, with the same colours and
    rounding, so its icon and the tray item's never differ.

    GNOME Shell draws an icon made of bytes at the size the file gives, then scales the picture to the icon's size. So
    the file gives SVG_SCALE times the layout's size: the bars stay sharp at a HiDPI screen's scale, and at 16 px each
    edge still falls on a whole pixel.
    """
    top, height = _bar_extent(SVG_LAYOUT)
    rects = []
    for (left, width), (used, lvl) in zip(_bar_geometry(SVG_LAYOUT, len(bars)), bars):
        filled = _filled(height, used)
        if filled < height:
            rects.append(_svg_rect(left, top, width, height - filled, TRACK))
        if filled:
            rects.append(_svg_rect(left, top + height - filled, width, filled, FILLS.get(lvl, FILLS["normal"])))
    side = SVG_SCALE * SVG_LAYOUT
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{side}" height="{side}" '
            f'viewBox="0 0 {SVG_LAYOUT} {SVG_LAYOUT}">{"".join(rects)}</svg>')


def _svg_rect(x: int, y: int, width: int, height: int, argb: tuple[int, int, int, int]) -> str:
    alpha, red, green, blue = argb
    opacity = "" if alpha == 0xff else f' fill-opacity="{alpha / 0xff:.3f}"'
    return (f'<rect x="{x}" y="{y}" width="{width}" height="{height}" '
            f'fill="#{red:02x}{green:02x}{blue:02x}"{opacity}/>')


def _bars(view: dict) -> list[tuple[float, str]]:
    bars = []
    for p in view["providers"]:
        meter = _fullest(p)
        bars.append((meter["used"], meter["level"]) if meter else (0.0, "normal"))
    return bars


def _menu_rows(view: dict) -> tuple[str, ...]:
    """The menu's rows: the view's summary, each provider's problem cut to its first sentence. A menu row doesn't
    wrap, so a long one widens the whole menu. The whole message is in the dashboard and `tokenoia status`, and in the
    tooltip on KDE only: GNOME's AppIndicators extension shows no tooltip. So a message that needs the reader to act
    says how in its first sentence, as Codex's "No Codex found" does; a mere hint can follow."""
    short = {f"{p['name']}: {p['message']}": f"{p['name']}: {_first_sentence(p['message'])}"
             for p in view["providers"] if p["state"] != "ok" and p["message"]}
    return tuple(short.get(line, line) for line in view["summary"])


def _first_sentence(text: str) -> str:
    """text up to its first full stop followed by a space, outside parentheses: an error quoted there can hold one."""
    depth = 0
    for i, char in enumerate(text):
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(depth - 1, 0)
        elif char == "." and depth == 0 and text[i + 1:i + 2] == " ":
            return text[:i + 1]
    return text


def tray_content(view: dict, widget_active: bool, show: str, refresh: RefreshRow = RefreshRow(), *,
                 extension: bool = False) -> TrayContent:
    """What the tray item shows for view. refresh is the Refresh row, which the service makes from the time a manual
    read must still wait (refresh_row): the view doesn't hold that time. extension is whether Tokenoia's GNOME Shell
    extension runs (status)."""
    bars = _bars(view)
    return TrayContent(
        label=label(view),
        tooltip_title="Tokenoia",
        tooltip_html="<br>".join(html.escape(line) for line in view["summary"]),
        rows=_menu_rows(view),
        status=status(view, widget_active, show, extension),
        pixmaps=tuple((s, s, pixmap(s, bars)) for s in SIZES),
        refresh=refresh)


def tray_doc(view: dict, refresh: RefreshRow = RefreshRow()) -> dict:
    """What Tokenoia's GNOME Shell extension shows, as JSON for GetTray and TrayChanged: the tray item's label, its
    bars as an SVG (bars_svg), its menu rows and its Refresh row. They come from the same view as the tray item's, so
    the two never disagree. The extension adds "Open dashboard" and "Settings…" itself."""
    return {"label": label(view), "icon": bars_svg(_bars(view)), "rows": list(_menu_rows(view)),
            "refresh": asdict(refresh)}


def empty_tray_doc() -> dict:
    """The tray document before the service has a view: no label and no bars, so the extension shows its plain icon."""
    return {"label": "", "icon": "", "rows": [], "refresh": asdict(RefreshRow())}
