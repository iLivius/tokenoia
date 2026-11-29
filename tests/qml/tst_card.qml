import QtQuick
import QtTest
import "../../plasmoid/io.github.tokenoia/contents/ui"
import "../../plasmoid/io.github.tokenoia/contents/ui/palette.js" as Palette
import "../../plasmoid/io.github.tokenoia/contents/ui/format.js" as Format

TestCase {
    id: tc
    name: "Card"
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

    function test_legend_text() {
        var sentence = "Even pace: how much of the window has passed. Past this mark, you'll run out before the reset."
        verify(hasText(createTemporaryObject(legendC, tc, {pal: tc.pal, look: "cockpit"}), sentence))
        verify(hasText(createTemporaryObject(legendC, tc, {pal: tc.pal, look: "bars"}), sentence))
    }
}
