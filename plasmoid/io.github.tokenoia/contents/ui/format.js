.pragma library

// Text and time helpers shared by every component. countdown() must match tokenoia.timeutil.format_countdown.

// "2 d 4 h", "3 h 12 min", "45 min"; "<1 min" below a minute or when negative. Truncates, never rounds.
function countdown(ms) {
    var minutes = Math.floor(ms / 60000)
    if (minutes < 1)
        return "<1 min"
    var days = Math.floor(minutes / 1440)
    minutes -= days * 1440
    var hours = Math.floor(minutes / 60)
    minutes -= hours * 60
    if (days)
        return hours ? days + " d " + hours + " h" : days + " d"
    if (hours)
        return minutes ? hours + " h " + minutes + " min" : hours + " h"
    return minutes + " min"
}

// How far through the window now is, 0 to 100; null when the window is unknown.
function pace(startsAtMs, resetsAtMs, nowMs) {
    if (startsAtMs === null || startsAtMs === undefined || resetsAtMs === null || resetsAtMs === undefined)
        return null
    var span = resetsAtMs - startsAtMs
    if (span <= 0)
        return nowMs >= resetsAtMs ? 100 : 0
    return Math.max(0, Math.min(100, (nowMs - startsAtMs) / span * 100))
}

// Age of a reading, e.g. "40 s ago", "3 min ago", "2 h ago".
function ago(ms) {
    var s = Math.floor(ms / 1000)
    if (s < 60)
        return Math.max(0, s) + " s ago"
    if (s < 3600)
        return Math.floor(s / 60) + " min ago"
    return Math.floor(s / 3600) + " h ago"
}

// ISO 8601 text to epoch milliseconds, or null when absent or unreadable.
function parseIso(s) {
    if (!s)
        return null
    var t = Date.parse(s)
    return isNaN(t) ? null : t
}
