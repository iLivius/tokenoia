.pragma library

// The widget's colours, as "#RRGGBB" or "#AARRGGBB" strings (QML puts alpha first, unlike CSS). The last line of each
// palette is the dashboard window's (mockups/dashboard.html): win, its background; card and cardBd, a card's fill and
// border; cockpitCard, a card's fill in the Cockpit look.

var PALETTES = {
    light: {
        bg: "#ffffff", bg2: "#f2f3f5", tx: "#1c1f24", mu: "#5d6570", tr: "#e1e4e8", bd: "#d6dae0",
        ok: "#1f6feb", wa: "#b45f00", waf: "#f0a020", cr: "#cf2e2e", crf: "#e5484d",
        pace: "#1c1f24", face: "#fafaf7", bez: "#c9ced6", tick: "#4a5059", hot: "#fff1dc", inset: "#f1f2f4",
        win: "#eff0f1", card: "#ffffff", cardBd: "#d3d7dc", cockpitCard: "#ffffff"
    },
    dark: {
        bg: "#16181d", bg2: "#262a31", tx: "#eef0f3", mu: "#9ba4b0", tr: "#2d323a", bd: "#30353e",
        ok: "#4cc2ff", wa: "#ffb224", waf: "#ffb224", cr: "#ff5d52", crf: "#ff5d52",
        pace: "#ffffff", face: "#0b0d11", bez: "#2f343c", tick: "#bfc6cf", hot: "#3a2c12", inset: "#101216",
        win: "#16181d", card: "#1e2127", cardBd: "#2c3139", cockpitCard: "#101216"
    },
    // bg and win are placeholders: resolve() sets them from the transparency.
    glass: {
        bg: "#ff0e1016", bg2: "#1affffff", tx: "#ffffff", mu: "#c7ffffff", tr: "#3dffffff", bd: "#33ffffff",
        ok: "#7fd6ff", wa: "#ffc75a", waf: "#ffc75a", cr: "#ff8178", crf: "#ff8178",
        pace: "#ffffff", face: "#40000000", bez: "#4dffffff", tick: "#d9ffffff", hot: "#33ffc75a", inset: "#38000000",
        win: "#ff0e1016", card: "#12ffffff", cardBd: "#24ffffff", cockpitCard: "#12ffffff"
    }
}

function _hex2(n) {
    var s = Math.round(n).toString(16)
    return s.length < 2 ? "0" + s : s
}

// rgbHex at an opacity in percent. The alpha is worked out from whole numbers, so an exact half rounds up: in floating
// point 1 - 90 / 100 comes out just under 0.1, which would round 25.5 down.
function _withOpacity(rgbHex, percent) {
    return "#" + _hex2(percent * 255 / 100) + rgbHex
}

// The opacity in percent for a transparency in percent.
function _opacity(transparency) {
    return Math.max(0, Math.min(100, 100 - transparency))
}

// theme: "system" | "light" | "dark" | "transparent". A fresh object, so callers may not alter PALETTES.
function resolve(theme, systemIsDark, transparency) {
    var name = theme === "system" ? (systemIsDark ? "dark" : "light") : theme
    var src = PALETTES[name === "transparent" ? "glass" : name] || PALETTES.light
    var pal = {}
    for (var k in src)
        pal[k] = src[k]
    if (name === "transparent")
        pal.bg = pal.win = _withOpacity("0e1016", _opacity(transparency))
    return pal
}

// Levels are the view block's names: "normal", "warn" or "critical". Anything else reads as normal.

// Bar and dial fill for a level. A palette without a separate fill key falls back to the text colour.
function fill(level, pal) {
    return level === "warn" ? (pal.waf || pal.wa) : level === "critical" ? (pal.crf || pal.cr) : pal.ok
}

// Text colour for a level: normal text, or the warning/critical colour.
function text(level, pal) {
    return level === "warn" ? pal.wa : level === "critical" ? pal.cr : pal.tx
}

// A palette colour without its alpha ("#400e1016" becomes "#0e1016"), for what must stay legible over anything,
// such as a tooltip in the Transparent theme.
function opaque(colour) {
    return colour.length === 9 ? "#" + colour.slice(3) : colour
}
