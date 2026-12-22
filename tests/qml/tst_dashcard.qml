import QtQuick
import QtTest
import "../../src/tokenoia/dashboard/qml/view"
import "../../plasmoid/io.github.tokenoia/contents/ui/palette.js" as Palette
import "../../plasmoid/io.github.tokenoia/contents/ui/format.js" as Format

// The dashboard's provider card, from the Python suite's sample view: Claude's 5h lasts until its reset and its weekly
// has a forecast; Codex has an extra line. Cockpit follows the widget's popup: dials without a needle, and a warning
// line for each forecast at the end of the card.
TestCase {
    id: tc
    name: "DashCard"
    // Shown (TestCase hides itself by default), so items count as visible.
    visible: true
    width: 700
    height: 900
    when: windowShown

    property var pal: Palette.resolve("light", false, 0)
    // The sample view's own instant: the state document's generated_at.
    readonly property real nowMs: Date.UTC(2026, 10, 28, 10, 4, 0)

    function sampleView() {
        var xhr = new XMLHttpRequest()
        xhr.open("GET", Qt.resolvedUrl("../fixtures/view_sample.json"), false)
        xhr.send()
        return JSON.parse(xhr.responseText)
    }

    Component { id: cardC; DashCard { width: 330 } }

    function card(provider, look, extra) {
        var props = {provider: provider, look: look, pal: tc.pal, nowMs: tc.nowMs}
        for (var k in extra)
            props[k] = extra[k]
        var c = createTemporaryObject(cardC, tc, props)
        verify(c !== null)
        return c
    }

    // The texts of the shown Texts under item.
    function shownTexts(item) {
        var found = item.text !== undefined && item.visible ? [item.text] : []
        for (var i = 0; i < item.children.length; i++)
            found = found.concat(shownTexts(item.children[i]))
        return found
    }

    // Every Text under item, hidden ones included.
    function textsUnder(item) {
        var found = item.styleColor !== undefined ? [item] : []
        for (var i = 0; i < item.children.length; i++)
            found = found.concat(textsUnder(item.children[i]))
        return found
    }

    // The shown Text under item whose text is want, or undefined.
    function shownText(item, want) {
        return textsUnder(item).filter(function (t) { return t.visible && t.text === want })[0]
    }

    function glanceCount(p) {
        return p.meters.filter(function (m) { return m.glance }).length
    }

    // Claude with a meter not shown at a glance, as a model's weekly window comes.
    function claudeWithModelRow() {
        var p = sampleView().providers[0]
        p.meters.push({key: "weekly_fable", label: "Weekly · Fable", short: "Fable", main: false, glance: false,
                       stale: false, used: 12, level: "normal", starts_at: "2026-11-26T18:00:00Z",
                       resets_at: "2026-12-03T18:00:00Z", resets_text: "Thu 18:00", forecast_at: null,
                       forecast_text: null, lasts: false, row_text: "Claude Fable 12% · resets Thu 18:00"})
        return p
    }

    function test_cockpit_dials() {
        var p = sampleView().providers[0]
        var c = card(p, "cockpit")
        compare(c.dialCount, glanceCount(p))
        compare(c.dialCount, 2)
        compare(c.barCount, 0)
        compare(c.rowCount, 0)
        for (var i = 0; i < c.dialCount; i++) {
            var d = c.dialAt(i)
            compare(d.size, 132)
            verify(d.face)
            verify(d.ticks)
            // No needle, as on the widget's dials: nothing crosses the digits.
            verify(!d.needle)
            compare(d.label, p.meters[i].short)
            compare(d.thresholds, [80, 95])
        }
        compare(c.dialAt(0).accessibleName, "Claude 5h, 34 percent used, even pace 40 percent, resets 13:05")
        compare(c.dialAt(2), null)
        compare(c.barAt(0), null)
        // Two to a row: the dial's cell is half the card's inside, less half the 4 px gap.
        var cell = c.dialAt(0).parent.parent
        compare(cell.parent.columns, 2)
        compare(cell.width, (330 - 24 - 4) / 2)
        // A single dial has the row to itself.
        p.meters = [p.meters[0]]
        compare(card(p, "cockpit").dialAt(0).parent.parent.parent.columns, 1)
    }

    function test_cockpit_texts() {
        var p = sampleView().providers[0]
        var texts = shownTexts(card(p, "cockpit"))
        var five = p.meters[0], weekly = p.meters[1]
        for (var want of ["Claude", "Max", "read 2 min ago", "resets 13:05", "resets Thu 18:00",
                          "in " + Format.countdown(Format.parseIso(five.resets_at) - tc.nowMs),
                          "in " + Format.countdown(Format.parseIso(weekly.resets_at) - tc.nowMs),
                          "⚠", "Weekly: Limit around Sun 11:40 at this pace"])
            verify(texts.indexOf(want) >= 0, want + " in " + JSON.stringify(texts))
        verify(texts.indexOf("in 3 h 1 min") >= 0, JSON.stringify(texts))
        // The forecast shows once, in the warning line, and a meter that lasts says nothing, as in the widget's popup.
        verify(texts.indexOf("Limit around Sun 11:40 at this pace") < 0, JSON.stringify(texts))
        verify(texts.indexOf("Lasts until the reset") < 0, JSON.stringify(texts))
        // Codex's meters have no forecast: no warning line.
        var codex = shownTexts(card(sampleView().providers[1], "cockpit"))
        verify(codex.indexOf("⚠") < 0, JSON.stringify(codex))
        verify(!codex.some(function (t) { return /null|undefined/.test(t) }), JSON.stringify(codex))
    }

    // Cockpit: a warning line for each meter with a forecast, glance or not, in that meter's level colour, after
    // everything else in the card; grey when the card is muted. Bars: the large bars' forecasts are under them, so
    // only the thin bars' meters get a warning line.
    function test_cockpit_warnings() {
        var p = claudeWithModelRow()
        p.meters[0].forecast_text = "Limit around Fri 09:10 at this pace"
        p.meters[0].level = "critical"
        p.meters[1].level = "warn"
        p.meters[2].forecast_text = "Limit around Sat 20:00 at this pace"
        var c = card(p, "cockpit")
        compare(c.forecastMeters.length, 3)
        var lines = ["5-hour: Limit around Fri 09:10 at this pace", "Weekly: Limit around Sun 11:40 at this pace",
                     "Weekly · Fable: Limit around Sat 20:00 at this pace"]
        var colours = [tc.pal.cr, tc.pal.wa, tc.pal.tx]
        var previous = -1
        for (var i = 0; i < lines.length; i++) {
            var line = shownText(c, lines[i])
            verify(line !== undefined, lines[i])
            verify(Qt.colorEqual(line.color, colours[i]), lines[i] + ": " + line.color)
            // Its sign beside it, in the same colour.
            var sign = line.parent.children[0]
            compare(sign.text, "⚠")
            verify(sign.visible)
            verify(Qt.colorEqual(sign.color, colours[i]), lines[i])
            // In the meters' order, under the model row and its bar.
            var y = line.mapToItem(c, 0, 0).y
            verify(y > previous, lines[i])
            previous = y
        }
        verify(previous > c.rowAt(0).mapToItem(c, 0, 0).y)
        // Muted: grey.
        var muted = card(p, "cockpit", {forceMuted: true})
        for (var want of lines)
            verify(Qt.colorEqual(shownText(muted, want).color, tc.pal.mu), want)
        // Bars: the large bars' forecasts under them, and a warning line for the model row's alone.
        var bars = card(p, "bars")
        compare(bars.forecastMeters.length, 1)
        var texts = shownTexts(bars)
        compare(texts.filter(function (t) { return t === "⚠" }).length, 1)
        verify(texts.indexOf(lines[2]) >= 0, JSON.stringify(texts))
        verify(texts.indexOf(lines[0]) < 0, JSON.stringify(texts))
        verify(texts.indexOf("Limit around Fri 09:10 at this pace") >= 0, JSON.stringify(texts))
        // Muted: grey too, also at the normal level, whose text colour isn't one the muted palette greys.
        var mutedBars = card(sampleView().providers[0], "bars", {forceMuted: true})
        verify(Qt.colorEqual(shownText(mutedBars, "Limit around Sun 11:40 at this pace").color, tc.pal.mu))
        // None without a forecast.
        compare(card(sampleView().providers[1], "bars").forecastMeters.length, 0)
    }

    // The forecast takes its meter's level colour; "Lasts until the reset", under Bars' bars only, is grey.
    function test_forecast_colours() {
        var p = sampleView().providers[0]
        p.meters[1].level = "warn"
        var forecasts = {cockpit: "Weekly: Limit around Sun 11:40 at this pace",
                         bars: "Limit around Sun 11:40 at this pace"}
        for (var look of ["cockpit", "bars"]) {
            var c = card(p, look)
            var forecast = shownText(c, forecasts[look])
            verify(forecast !== undefined, look)
            verify(Qt.colorEqual(forecast.color, tc.pal.wa), look)
        }
        var lasts = shownText(card(p, "bars"), "Lasts until the reset")
        verify(lasts !== undefined)
        verify(Qt.colorEqual(lasts.color, tc.pal.mu))
    }

    function test_bars() {
        var p = sampleView().providers[0]
        var c = card(p, "bars")
        compare(c.dialCount, 0)
        compare(c.barCount, glanceCount(p))
        compare(c.dialAt(0), null)
        for (var i = 0; i < c.barCount; i++) {
            compare(c.barAt(i).barHeight, 10)
            compare(c.barAt(i).height, 10)
        }
        compare(c.barAt(0).accessibleName, "Claude 5h, 34 percent used, even pace 40 percent, resets 13:05")
        var texts = shownTexts(c)
        var five = p.meters[0]
        for (var want of ["5-hour", "34%", "Weekly", "61%",
                          "resets 13:05 · in " + Format.countdown(Format.parseIso(five.resets_at) - tc.nowMs),
                          "Lasts until the reset", "Limit around Sun 11:40 at this pace"])
            verify(texts.indexOf(want) >= 0, want + " in " + JSON.stringify(texts))
        // The percentage takes the level's colour.
        p.meters[0].level = "critical"
        p.meters[0].used = 97
        verify(Qt.colorEqual(shownText(card(p, "bars"), "97%").color, tc.pal.cr))
    }

    // The meters not shown at a glance are thin bars in both looks.
    function test_model_rows() {
        var p = claudeWithModelRow()
        for (var look of ["cockpit", "bars"]) {
            var c = card(p, look)
            compare(c.rowCount, 1, look)
            compare(look === "cockpit" ? c.dialCount : c.barCount, 2, look)
            compare(c.rowAt(0).barHeight, 5, look)
            compare(c.rowAt(0).used, 12, look)
            compare(c.rowAt(0).accessibleName, "Claude Fable, 12 percent used, even pace 24 percent, resets Thu 18:00")
            compare(c.rowAt(1), null)
            var texts = shownTexts(c)
            verify(texts.indexOf("Weekly · Fable") >= 0, look + ": " + JSON.stringify(texts))
            verify(texts.indexOf("12%") >= 0, look + ": " + JSON.stringify(texts))
        }
        compare(card(sampleView().providers[0], "cockpit").rowAt(0), null)
    }

    // Codex's per-model windows share a long name and differ only at its end, so a label too long for its column loses
    // its middle.
    function test_long_row_labels_keep_their_end() {
        var p = claudeWithModelRow()
        p.meters[2].label = "GPT-5.3-Codex-Spark · 5-hour"
        for (var look of ["cockpit", "bars"]) {
            var label = shownText(card(p, look), p.meters[2].label)
            verify(label.truncated, look)
            compare(label.elide, Text.ElideMiddle, look)
        }
    }

    // While the dashboard shows saved data, every fill is grey, whatever the provider's state.
    function test_force_muted() {
        var p = claudeWithModelRow()
        var live = card(p, "cockpit")
        verify(!live.muted)
        verify(Qt.colorEqual(live.dialAt(0).fillColor, tc.pal.ok))
        var c = card(p, "cockpit", {forceMuted: true})
        verify(c.muted)
        for (var i = 0; i < c.dialCount; i++)
            verify(Qt.colorEqual(c.dialAt(i).fillColor, tc.pal.mu), "dial " + i)
        verify(Qt.colorEqual(c.rowAt(0).pal.ok, tc.pal.mu))
        var b = card(p, "bars", {forceMuted: true})
        for (var j = 0; j < b.barCount; j++)
            verify(Qt.colorEqual(b.barAt(j).pal.ok, tc.pal.mu), "bar " + j)
        verify(Qt.colorEqual(b.rowAt(0).pal.ok, tc.pal.mu))
        // Muting doesn't change the palette the card was given.
        verify(Qt.colorEqual(tc.pal.ok, "#1f6feb"))
    }

    // A provider in error is muted on its own, and says why.
    function test_error_message() {
        var p = sampleView().providers[0]
        p.state = "error"
        p.message = "Sign in again to keep reading Claude usage."
        var c = card(p, "cockpit")
        verify(c.muted)
        verify(shownTexts(c).indexOf(p.message) >= 0)
        verify(Qt.colorEqual(c.dialAt(0).fillColor, tc.pal.mu))
        verify(shownTexts(card(sampleView().providers[0], "cockpit")).indexOf(p.message) < 0)
    }

    function test_extra_text() {
        var codex = card(sampleView().providers[1], "cockpit")
        compare(codex.extraText, "2 reset credits · the next expires in 4 d 10 h")
        verify(shownTexts(codex).indexOf("2 reset credits · the next expires in 4 d 10 h") >= 0)
        verify(shownTexts(card(sampleView().providers[1], "bars"))
               .indexOf("2 reset credits · the next expires in 4 d 10 h") >= 0)
        var claude = card(sampleView().providers[0], "cockpit")
        compare(claude.extraText, "")
        verify(!shownTexts(claude).some(function (t) { return /null|undefined/.test(t) }))
    }

    function test_box_and_name() {
        var dark = Palette.resolve("dark", false, 0)
        var c = card(sampleView().providers[1], "cockpit", {pal: dark})
        compare(c.objectName, "card-codex")
        var box = findChild(c, "box")
        verify(box !== null)
        compare(box.radius, 10)
        compare(box.border.width, 1)
        verify(Qt.colorEqual(box.border.color, dark.cardBd))
        verify(Qt.colorEqual(box.color, dark.cockpitCard))
        verify(Qt.colorEqual(findChild(card(sampleView().providers[1], "bars", {pal: dark}), "box").color, dark.card))
        // The card is as tall as what it holds.
        compare(c.height, box.height)
        tryVerify(function () { return c.height > 132 + 24 }, 2000, "the box holds the dials and the padding")
    }

    // A meter without a reset time says so, with no countdown.
    function test_no_reset_time() {
        var p = sampleView().providers[0]
        p.meters = [p.meters[0]]
        p.meters[0].starts_at = p.meters[0].resets_at = p.meters[0].resets_text = null
        p.meters[0].lasts = false
        for (var look of ["cockpit", "bars"]) {
            var texts = shownTexts(card(p, look))
            verify(texts.indexOf("no reset time reported") >= 0, look + ": " + JSON.stringify(texts))
            verify(!texts.some(function (t) { return /null|undefined|^in |· in/.test(t) }),
                   look + ": " + JSON.stringify(texts))
        }
        compare(card(p, "cockpit").dialAt(0).accessibleName, "Claude 5h, 34 percent used")
    }

    // Once a window's reset has passed, the card says that it ended, with no countdown, until the next read.
    function test_a_reset_that_has_passed() {
        var p = sampleView().providers[0]
        p.meters = [p.meters[0]]
        var reset = Format.parseIso(p.meters[0].resets_at)
        for (var look of ["cockpit", "bars"]) {
            var texts = shownTexts(card(p, look, {nowMs: reset}))
            verify(texts.indexOf("window ended 13:05") >= 0, look + ": " + JSON.stringify(texts))
            verify(!texts.some(function (t) { return /resets|^in |· in/.test(t) }), look + ": " + JSON.stringify(texts))
        }
    }

    // Every Text is plain, but the dial's own digits: names, plans, labels and messages come from the service.
    function test_texts_are_plain() {
        var p = claudeWithModelRow()
        p.name = "<i>Claude</i>"
        p.plan = "<img src='https://example.invalid/x.png'>"
        p.state = "error"
        p.message = "<u>Sign in</u> again"
        p.extra_text = "<b>2</b> credits"
        p.meters[0].label = "<b>5-hour</b>"
        p.meters[2].label = "<s>Fable</s>"
        p.meters[1].forecast_text = "<a href='x'>Limit</a>"
        for (var look of ["cockpit", "bars"]) {
            var texts = textsUnder(card(p, look))
            verify(texts.length > 0)
            for (var t of texts) {
                if (t.text.indexOf("<span") > 0 && /^\d+</.test(t.text))
                    continue   // Dial's digits: a number from Math.round, with its "%" styled
                compare(t.textFormat, Text.PlainText, look + ": " + t.text)
            }
        }
    }

    // A text-shadow colour in pal.shadow raises every Text but the glyph's letter.
    function test_text_shadow_follows_the_palette() {
        var raised = Palette.resolve("transparent", false, 80)
        raised.shadow = "#99000000"
        var p = claudeWithModelRow()
        for (var look of ["cockpit", "bars"]) {
            for (var t of textsUnder(card(p, look, {pal: raised}))) {
                if (t.text === p.glyph)
                    continue
                compare(t.style, Text.Raised, look + ": " + t.text)
                verify(Qt.colorEqual(t.styleColor, "#99000000"), look + ": " + t.text)
            }
            for (var n of textsUnder(card(p, look)))
                compare(n.style, Text.Normal, look + ": " + n.text)
        }
    }
}
