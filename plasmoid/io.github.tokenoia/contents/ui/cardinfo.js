.pragma library
.import "format.js" as Format

// A provider card's texts and its muted palette, shared by the widget's ProviderCard and the GNOME dashboard's card.
// p is a provider of the view block and m one of its meters; times are epoch ms. Each function takes all it reads as
// arguments and touches no component, so a binding that calls one follows what it passes, and nothing else.

// The provider's reading failed and the card shows its last good one.
function isStale(p) {
    return !!p && p.stale_as_of !== null && p.stale_as_of !== undefined
}

// Drawn muted, every fill in the grey: in error, waiting or stale.
function isMuted(p) {
    return !!p && (p.state !== "ok" || isStale(p))
}

// A copy of pal with every level colour swapped for the grey, so Dial and Bar need no extra mode.
function mutedPalette(pal) {
    var p = {}
    for (var k in pal)
        p[k] = pal[k]
    p.ok = p.wa = p.waf = p.cr = p.crf = pal.mu
    return p
}

function _pad2(n) {
    return n < 10 ? "0" + n : String(n)
}

// "09:05", the local time of an instant: the text Qt's formatTime gives for "HH:mm", as both read the local zone.
function hhmm(ms) {
    var d = new Date(ms)
    return _pad2(d.getHours()) + ":" + _pad2(d.getMinutes())
}

// "as of 09:30" for stale data, the time of the last good reading; else the age, "read 2 min ago"; "" without a time.
function headNote(p, nowMs) {
    if (!p)
        return ""
    if (isStale(p)) {
        var t = Format.parseIso(p.stale_as_of)
        return t === null ? "" : "as of " + hhmm(t)
    }
    var d = Format.parseIso(p.data_as_of)
    return d === null ? "" : "read " + Format.ago(nowMs - d)
}

// Why there is no fresh reading ("Waiting for the first reading", or the error), or "" while the state is "ok".
function message(p) {
    return (p && p.state !== "ok" && p.message) ? p.message : ""
}

// How far through its window the meter is, 0 to 100, or null when the window is unknown.
function paceOf(m, nowMs) {
    return Format.pace(Format.parseIso(m.starts_at), Format.parseIso(m.resets_at), nowMs)
}

// "resets 13:05", or "window ended 13:05" once that time has passed, which a card shows until the next read; or that
// the provider reported no reset time. The words are the row texts' (view.py) and, for a window that ended, the CLI's.
function resetsOf(m, nowMs) {
    if (!m.resets_text)
        return "no reset time reported"
    var r = Format.parseIso(m.resets_at)
    return (r !== null && r <= nowMs ? "window ended " : "resets ") + m.resets_text
}

// The time left until the reset, or "" when it has passed or there is no reset time.
function countdownOf(m, nowMs) {
    var r = Format.parseIso(m.resets_at)
    return r === null || r <= nowMs ? "" : Format.countdown(r - nowMs)
}

// A dial's or bar's accessible name: "Claude 5h, 34 percent used, even pace 40 percent, resets 13:05".
function nameOf(p, m, nowMs) {
    var pace = paceOf(m, nowMs)
    return p.name + " " + m.short + ", " + Math.round(m.used) + " percent used"
        + (pace === null ? "" : ", even pace " + Math.round(pace) + " percent")
        + (m.resets_text ? ", " + resetsOf(m, nowMs) : "")
}

// The meter's level: "normal", "warn" or "critical"; "normal" when it has none.
function levelOf(m) {
    return m.level || "normal"
}

// The tint behind the provider's letter: Codex's green for "X", Claude's clay otherwise.
function glyphTint(p) {
    return p && p.glyph === "X" ? "#2f8a73" : "#c4673f"
}
