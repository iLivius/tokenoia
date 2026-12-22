import QtQuick
import QtTest
import "../../plasmoid/io.github.tokenoia/contents/ui"
import "../../plasmoid/io.github.tokenoia/contents/ui/palette.js" as Palette
import "../../plasmoid/io.github.tokenoia/contents/ui/format.js" as Format

TestCase {
    id: tc
    name: "Card"
    // Shown (TestCase hides itself by default), so items count as visible and the pointer reaches them.
    visible: true
    width: 400
    height: 600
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

    Component { id: cardC; ProviderCard { width: 320 } }
    Component { id: itemsC; ItemsList { width: 320 } }
    Component { id: legendC; Legend { width: 320 } }

    function card(provider, look) {
        var c = createTemporaryObject(cardC, tc, {provider: provider, look: look, pal: tc.pal, nowMs: tc.nowMs})
        verify(c !== null)
        return c
    }

    // Every Text under item whose text equals `want`.
    function hasText(item, want) {
        if (item.text !== undefined && item.text === want)
            return true
        for (var i = 0; i < item.children.length; i++)
            if (hasText(item.children[i], want))
                return true
        return false
    }

    function test_cockpit_counts() {
        var p = sampleView().providers[0]
        var glance = p.meters.filter(function (m) { return m.glance }).length
        var c = card(p, "cockpit")
        compare(c.dialCount, glance)
        compare(c.barCount, p.meters.length - glance)
        verify(c.dialAt(0).face)
        compare(c.dialAt(0).size, 104)
        compare(c.dialAt(0).accessibleName, "Claude 5h, 34 percent used, even pace 40 percent, resets 13:05")
    }

    function test_bars_counts() {
        var p = sampleView().providers[0]
        var c = card(p, "bars")
        compare(c.dialCount, 0)
        compare(c.barCount, p.meters.length)
        compare(c.barAt(0).barHeight, 8)
    }

    function test_countdown_text() {
        var p = sampleView().providers[0]
        var m = p.meters[0]
        var want = "in " + Format.countdown(Format.parseIso(m.resets_at) - tc.nowMs)
        verify(hasText(card(p, "cockpit"), want), want)
        verify(hasText(card(p, "bars"), "resets 13:05 · " + want))
        verify(hasText(card(p, "cockpit"), "resets 13:05"))
        verify(hasText(card(p, "cockpit"), "read 2 min ago"))
        verify(hasText(card(p, "cockpit"), "Weekly: Limit around Sun 11:40 at this pace"))
    }

    function test_error_message() {
        var p = sampleView().providers[0]
        p.state = "error"
        p.message = "Sign in again to keep reading Claude usage."
        var c = card(p, "cockpit")
        verify(hasText(c, p.message))
        compare(c.dialAt(0).fillColor, tc.pal.mu)
        compare(card(p, "bars").barAt(0).pal.ok, tc.pal.mu)
    }

    function test_items_hot_chip() {
        var items = sampleView().items
        items[0].hot = true
        var l = createTemporaryObject(itemsC, tc, {items: items, pal: tc.pal, nowMs: tc.nowMs})
        verify(l !== null)
        compare(l.rowAt(0).chipColor, tc.pal.hot)
        compare(l.rowAt(1).chipColor, tc.pal.bg2)
        verify(hasText(l, "Wed 02 Dec 20:30 · in " + Format.countdown(Date.UTC(2026, 11, 2, 20, 30) - tc.nowMs)))
        verify(hasText(l, "Reset credits and offers"))
    }

    // The chips end at the list's right edge, and the titles start on one line, whichever glyph is before them.
    function test_items_line_up() {
        var items = sampleView().items
        verify(items.some(function (i) { return i.kind === "offer" }), "an offer's glyph")
        verify(items.some(function (i) { return i.kind !== "offer" }), "a credit's glyph")
        var l = createTemporaryObject(itemsC, tc, {items: items, pal: tc.pal, nowMs: tc.nowMs})
        var titles = []
        for (var i = 0; i < items.length; i++) {
            var row = l.rowAt(i)
            fuzzyCompare(row.chip.x + row.chip.width, l.width, 0.5, "chip " + i)
            titles.push(row.children[1].x)
        }
        for (var x of titles)
            compare(x, titles[0])
    }

    // Where the sentence doesn't fit on one line, each of its two parts takes its own: no last word alone.
    function test_legend_breaks_between_its_sentences() {
        var l = createTemporaryObject(legendC, tc, {pal: tc.pal, look: "cockpit", width: 2000})
        var words = null
        function find(item) {
            if (/^Even pace/.test(item.text || ""))
                words = item
            for (var i = 0; i < item.children.length; i++)
                find(item.children[i])
        }
        find(l)
        compare(words.lineCount, 1)
        l.width = words.implicitWidth + 17 - 10   // 10 px short, as in the dashboard's opening width
        compare(words.lineCount, 2)
        compare(words.text, "Even pace: how much of the window has passed.\n"
                            + "Past this mark, you'll run out before the reset.")
    }

    function test_legend_text() {
        var sentence = "Even pace: how much of the window has passed. Past this mark, you'll run out before the reset."
        for (var look of ["cockpit", "bars"])
            verify(hasText(createTemporaryObject(legendC, tc, {pal: tc.pal, look: look, width: 2000}), sentence))
    }

    // The texts of the shown Texts under item.
    function shownTexts(item) {
        var found = item.text !== undefined && item.visible ? [item.text] : []
        for (var i = 0; i < item.children.length; i++)
            found = found.concat(shownTexts(item.children[i]))
        return found
    }

    // A provider whose only meter has no reset time, as the view builds it ("resets_at": null).
    function providerWithoutReset() {
        return {id: "claude", name: "Claude", glyph: "C", plan: "Pro", state: "ok", message: "",
                data_as_of: "2026-11-28T10:02:00Z", stale_as_of: null, extra_text: null,
                meters: [{key: "five_hour", label: "5-hour", short: "5h", main: true, glance: true, stale: false,
                          used: 12, level: "normal", starts_at: null, resets_at: null, resets_text: null,
                          forecast_at: null, forecast_text: null,
                          row_text: "Claude 5h 12% · no reset time reported"}]}
    }

    function test_no_reset_time() {
        var p = providerWithoutReset()
        for (var look of ["cockpit", "bars"]) {
            var c = card(p, look)
            var texts = shownTexts(c)
            verify(texts.indexOf("no reset time reported") >= 0, look + ": " + JSON.stringify(texts))
            verify(!texts.some(function (t) { return /null|undefined|^in |· in/.test(t) }),
                   look + ": " + JSON.stringify(texts))
        }
        compare(card(p, "cockpit").dialAt(0).accessibleName, "Claude 5h, 12 percent used")
        compare(card(p, "bars").barAt(0).accessibleName, "Claude 5h, 12 percent used")
    }

    function test_item_without_expiry() {
        var items = [{kind: "offer", provider: "claude", id: "o9", title: "Claude: Free full reset",
                      expires_at: null, expires_text: null, hot: false}]
        var texts = shownTexts(createTemporaryObject(itemsC, tc, {items: items, pal: tc.pal, nowMs: tc.nowMs}))
        verify(texts.indexOf("no expiry") >= 0, JSON.stringify(texts))
        verify(!texts.some(function (t) { return /null|undefined|· in/.test(t) }), JSON.stringify(texts))
    }

    Component { id: plainC; Text { textFormat: Text.PlainText; font.pixelSize: 12 } }

    // Data from the service is never read as markup: a title like this must not turn bold or load an image.
    function test_markup_shows_as_typed() {
        var items = [{kind: "offer", provider: "claude", id: "o9", title: "<b>R&D</b>", expires_at: null,
                      expires_text: null, hot: false}]
        var l = createTemporaryObject(itemsC, tc, {items: items, pal: tc.pal, nowMs: tc.nowMs})
        var title = textsUnder(l).filter(function (t) { return t.text === "<b>R&D</b>" })[0]
        verify(title !== undefined)
        compare(title.textFormat, Text.PlainText)
        // As wide as the ten characters typed, not as a bold "R&D".
        compare(title.implicitWidth, createTemporaryObject(plainC, tc, {text: "<b>R&D</b>"}).implicitWidth)
    }

    // Every Text of a card, the list and the legend is plain, but the dial's own digits.
    function test_texts_are_plain() {
        var p = sampleView().providers[0]
        p.name = "<i>Claude</i>"
        p.plan = "<img src='https://example.invalid/x.png'>"
        p.state = "error"
        p.message = "<u>Sign in</u> again"
        p.meters[0].short = "<b>5h</b>"
        var views = [card(p, "cockpit"), card(p, "bars"),
                     createTemporaryObject(itemsC, tc, {items: sampleView().items, pal: tc.pal, nowMs: tc.nowMs}),
                     createTemporaryObject(legendC, tc, {pal: tc.pal, look: "cockpit"})]
        for (var v of views) {
            for (var t of textsUnder(v)) {
                if (t.text.indexOf("<span") > 0 && /^\d+</.test(t.text))
                    continue   // Dial's digits: a number from Math.round, with its "%" styled
                compare(t.textFormat, Text.PlainText, t.text)
            }
        }
    }

    // Every Text under item, hidden ones included.
    function textsUnder(item) {
        var found = item.styleColor !== undefined ? [item] : []
        for (var i = 0; i < item.children.length; i++)
            found = found.concat(textsUnder(item.children[i]))
        return found
    }

    // The desktop widget puts a text-shadow colour in pal.shadow; every Text but the glyph's letter is then raised.
    function test_text_shadow() {
        var p = sampleView().providers[0]
        var failed = sampleView().providers[0]
        failed.state = "error"
        failed.message = "Sign in again to keep reading Claude usage."
        var raised = Palette.resolve("transparent", false, 80)
        raised.shadow = "#99000000"
        var views = [
            createTemporaryObject(cardC, tc, {provider: p, look: "cockpit", pal: raised, nowMs: tc.nowMs}),
            createTemporaryObject(cardC, tc, {provider: p, look: "bars", pal: raised, nowMs: tc.nowMs}),
            createTemporaryObject(cardC, tc, {provider: failed, look: "cockpit", pal: raised, nowMs: tc.nowMs}),
            createTemporaryObject(itemsC, tc, {items: sampleView().items, pal: raised, nowMs: tc.nowMs}),
            createTemporaryObject(legendC, tc, {pal: raised, look: "cockpit"})
        ]
        for (var v of views) {
            var texts = textsUnder(v)
            verify(texts.length > 0)
            for (var t of texts) {
                if (t.text === p.glyph) {
                    compare(t.style, Text.Normal, "glyph letter")
                    continue
                }
                compare(t.style, Text.Raised, t.text)
                verify(Qt.colorEqual(t.styleColor, "#99000000"), t.text)
            }
        }
        for (var plain of textsUnder(card(p, "cockpit")))
            compare(plain.style, Text.Normal, plain.text)
    }
}
