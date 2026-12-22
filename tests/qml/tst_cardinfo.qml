import QtQuick
import QtTest
import "../../plasmoid/io.github.tokenoia/contents/ui"
import "../../plasmoid/io.github.tokenoia/contents/ui/cardinfo.js" as CardInfo
import "../../plasmoid/io.github.tokenoia/contents/ui/format.js" as Format
import "../../plasmoid/io.github.tokenoia/contents/ui/palette.js" as Palette
import "../../src/tokenoia/dashboard/qml/shared/cardinfo.js" as LinkedCardInfo

// cardinfo.js, the card texts the widget's ProviderCard and the dashboard's card share: the values tst_card reads off
// the card, the branches it doesn't reach, and ProviderCard's wrappers, which must follow their inputs as before.
TestCase {
    id: tc
    name: "CardInfo"

    property var pal: Palette.resolve("light", false, 0)
    // The sample view's own instant: the state document's generated_at.
    readonly property real nowMs: Date.UTC(2026, 10, 28, 10, 4, 0)
    readonly property string signInAgain: "Sign in again to keep reading Claude usage."

    function sampleView() {
        var xhr = new XMLHttpRequest()
        xhr.open("GET", Qt.resolvedUrl("../fixtures/view_sample.json"), false)
        xhr.send()
        return JSON.parse(xhr.responseText)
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

    // A provider whose reading failed, shown with its last good one, as the view builds it.
    function staleProvider() {
        var p = sampleView().providers[0]
        p.state = "error"
        p.message = tc.signInAgain
        p.stale_as_of = "2026-11-28T09:30:00Z"
        return p
    }

    // A provider with no reading yet, as the view builds it.
    function waitingProvider() {
        return {id: "codex", name: "Codex", glyph: "X", plan: null, state: "waiting",
                message: "Waiting for the first reading", data_as_of: null, stale_as_of: null, meters: [],
                extra_text: null}
    }

    // The text the card showed for a stale reading before cardinfo.js: Qt.formatTime in the local zone.
    function asOf(iso) {
        return "as of " + Qt.formatTime(new Date(Format.parseIso(iso)), "HH:mm")
    }

    // tst_card's test_cockpit_counts and test_countdown_text: the dial's name, the reset, the countdown and the age.
    function test_sample_texts() {
        var p = sampleView().providers[0]
        var m = p.meters[0]
        compare(CardInfo.nameOf(p, m, tc.nowMs), "Claude 5h, 34 percent used, even pace 40 percent, resets 13:05")
        compare(CardInfo.resetsOf(m, tc.nowMs), "resets 13:05")
        compare(CardInfo.countdownOf(m, tc.nowMs), Format.countdown(Format.parseIso(m.resets_at) - tc.nowMs))
        compare(CardInfo.countdownOf(m, tc.nowMs), "3 h 1 min")
        compare(CardInfo.headNote(p, tc.nowMs), "read 2 min ago")
        compare(CardInfo.paceOf(m, tc.nowMs), 119 / 300 * 100)
        compare(CardInfo.levelOf(m), "normal")
        compare(CardInfo.message(p), "")
        compare(CardInfo.isStale(p), false)
        compare(CardInfo.isMuted(p), false)
    }

    // tst_card's test_error_message: the message shows and every fill turns grey, in a copy of the palette.
    function test_error_message() {
        var p = sampleView().providers[0]
        p.state = "error"
        p.message = tc.signInAgain
        compare(CardInfo.message(p), tc.signInAgain)
        compare(CardInfo.isStale(p), false)
        compare(CardInfo.isMuted(p), true)
        var muted = CardInfo.mutedPalette(tc.pal)
        compare(Palette.fill(CardInfo.levelOf(p.meters[0]), muted), tc.pal.mu)
        var levels = ["ok", "wa", "waf", "cr", "crf"]
        for (var k in tc.pal)
            compare(muted[k], levels.indexOf(k) >= 0 ? tc.pal.mu : tc.pal[k], k)
        compare(tc.pal.ok, "#1f6feb")
    }

    // tst_card's test_no_reset_time: the words instead of a reset, no countdown and no even pace.
    function test_no_reset_time() {
        var p = providerWithoutReset()
        var m = p.meters[0]
        compare(CardInfo.resetsOf(m, tc.nowMs), "no reset time reported")
        compare(CardInfo.countdownOf(m, tc.nowMs), "")
        compare(CardInfo.paceOf(m, tc.nowMs), null)
        compare(CardInfo.nameOf(p, m, tc.nowMs), "Claude 5h, 12 percent used")
    }

    // Once the reset has passed, in a saved or a stale reading or until the next one: as `tokenoia status` says it, and
    // no countdown.
    function test_a_reset_that_has_passed() {
        var p = sampleView().providers[0]
        var m = p.meters[0]
        var reset = Format.parseIso(m.resets_at)
        compare(CardInfo.resetsOf(m, reset - 1000), "resets 13:05")
        compare(CardInfo.countdownOf(m, reset - 1000), "<1 min")
        for (var after of [0, 60000, 9 * 3600000]) {
            compare(CardInfo.resetsOf(m, reset + after), "window ended 13:05")
            compare(CardInfo.countdownOf(m, reset + after), "")
        }
        compare(CardInfo.nameOf(p, m, reset + 60000),
                "Claude 5h, 34 percent used, even pace 100 percent, window ended 13:05")
        compare(CardInfo.resetsOf(providerWithoutReset().meters[0], reset), "no reset time reported")
    }

    // The stale branch, which tst_card doesn't reach: the time of the last good reading, whatever the time now.
    function test_stale() {
        var p = staleProvider()
        compare(CardInfo.isStale(p), true)
        compare(CardInfo.isMuted(p), true)
        compare(CardInfo.message(p), tc.signInAgain)
        compare(CardInfo.headNote(p, tc.nowMs), asOf("2026-11-28T09:30:00Z"))
        compare(CardInfo.headNote(p, tc.nowMs + 3600000), asOf("2026-11-28T09:30:00Z"))
        p.stale_as_of = "not a time"
        compare(CardInfo.headNote(p, tc.nowMs), "")
    }

    // No reading yet: muted, with the waiting message and no age.
    function test_waiting() {
        var p = waitingProvider()
        compare(CardInfo.message(p), "Waiting for the first reading")
        compare(CardInfo.isStale(p), false)
        compare(CardInfo.isMuted(p), true)
        compare(CardInfo.headNote(p, tc.nowMs), "")
    }

    function test_no_provider() {
        for (var p of [null, undefined]) {
            compare(CardInfo.isStale(p), false)
            compare(CardInfo.isMuted(p), false)
            compare(CardInfo.headNote(p, tc.nowMs), "")
            compare(CardInfo.message(p), "")
            compare(CardInfo.glyphTint(p), "#c4673f")
        }
    }

    function test_level_and_tint() {
        compare(CardInfo.levelOf({level: "critical"}), "critical")
        compare(CardInfo.levelOf({level: null}), "normal")
        compare(CardInfo.levelOf({}), "normal")
        var view = sampleView()
        compare(CardInfo.glyphTint(view.providers[0]), "#c4673f")
        compare(CardInfo.glyphTint(view.providers[1]), "#2f8a73")
    }

    // hhmm stands in for Qt.formatTime(…, "HH:mm"), as the library uses nothing of Qt's: both give the local time.
    function test_hhmm() {
        compare(CardInfo.hhmm(new Date(2026, 10, 28, 9, 7).getTime()), "09:07")
        compare(CardInfo.hhmm(new Date(2026, 10, 28, 0, 0).getTime()), "00:00")
        compare(CardInfo.hhmm(new Date(2026, 10, 28, 23, 59, 59).getTime()), "23:59")
        var instants = [0, tc.nowMs, Date.UTC(2026, 10, 28, 9, 30), Date.UTC(2026, 2, 29, 0, 59),
                        Date.UTC(2026, 2, 29, 1, 30), Date.UTC(2026, 9, 25, 0, 59), Date.UTC(2026, 9, 25, 1, 30),
                        Date.UTC(2026, 6, 1, 23, 45, 30)]
        for (var t of instants)
            compare(CardInfo.hhmm(t), Qt.formatTime(new Date(t), "HH:mm"), new Date(t).toISOString())
    }

    // The dashboard reads cardinfo.js through its link in qml/shared/, beside the link to format.js.
    function test_through_the_dashboards_link() {
        var p = sampleView().providers[0]
        compare(LinkedCardInfo.headNote(p, tc.nowMs), "read 2 min ago")
        compare(LinkedCardInfo.countdownOf(p.meters[0], tc.nowMs), "3 h 1 min")
    }

    Component { id: cardC; ProviderCard { width: 320 } }

    function card(provider) {
        var c = createTemporaryObject(cardC, tc, {provider: provider, look: "cockpit", pal: tc.pal, nowMs: tc.nowMs})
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

    // The first Glyph under item.
    function glyphUnder(item) {
        if (item.letter !== undefined)
            return item
        for (var i = 0; i < item.children.length; i++) {
            var g = glyphUnder(item.children[i])
            if (g !== null)
                return g
        }
        return null
    }

    // ProviderCard keeps its properties and functions, each passing its provider and its time to the library.
    function test_card_wrappers() {
        for (var p of [sampleView().providers[0], staleProvider(), waitingProvider(), providerWithoutReset()]) {
            var c = card(p)
            compare(c.stale, CardInfo.isStale(p), p.state)
            compare(c.muted, CardInfo.isMuted(p), p.state)
            compare(c.headNote, CardInfo.headNote(p, tc.nowMs), p.state)
            compare(c.message, CardInfo.message(p), p.state)
            compare(c.meterPal.ok, c.muted ? tc.pal.mu : tc.pal.ok, p.state)
            compare(c.glyphTint(), CardInfo.glyphTint(p), p.state)
            for (var m of p.meters) {
                compare(c.paceOf(m), CardInfo.paceOf(m, tc.nowMs), m.key)
                compare(c.resetsOf(m), CardInfo.resetsOf(m, tc.nowMs), m.key)
                compare(c.countdownOf(m), CardInfo.countdownOf(m, tc.nowMs), m.key)
                compare(c.nameOf(m), CardInfo.nameOf(p, m, tc.nowMs), m.key)
                compare(c.levelOf(m), CardInfo.levelOf(m), m.key)
            }
        }
        compare(card(staleProvider()).headNote, asOf("2026-11-28T09:30:00Z"))
    }

    // The card's bindings still follow the time, the provider and the palette through the wrappers.
    function test_card_follows_its_inputs() {
        var c = card(sampleView().providers[0])
        compare(c.headNote, "read 2 min ago")
        verify(hasText(c, "in 3 h 1 min"))
        compare(c.dialAt(0).accessibleName, "Claude 5h, 34 percent used, even pace 40 percent, resets 13:05")

        c.nowMs = tc.nowMs + 30 * 60000
        compare(c.headNote, "read 32 min ago")
        verify(hasText(c, "in 2 h 31 min"))
        compare(c.dialAt(0).accessibleName, "Claude 5h, 34 percent used, even pace 50 percent, resets 13:05")
        compare(c.dialAt(0).pace, 149 / 300 * 100)

        c.nowMs = Format.parseIso(c.provider.meters[0].resets_at)
        verify(hasText(c, "window ended 13:05"))
        verify(!hasText(c, "resets 13:05"))

        c.provider = staleProvider()
        verify(c.stale)
        verify(c.muted)
        compare(c.headNote, asOf("2026-11-28T09:30:00Z"))
        verify(hasText(c, tc.signInAgain))
        compare(c.meterPal.ok, tc.pal.mu)
        compare(c.dialAt(0).fillColor, tc.pal.mu)

        c.pal = Palette.resolve("dark", false, 0)
        compare(c.meterPal.ok, "#9ba4b0")
        compare(c.meterPal.mu, "#9ba4b0")

        c.provider = sampleView().providers[1]
        verify(!c.stale)
        verify(!c.muted)
        compare(c.message, "")
        compare(c.meterPal.ok, "#4cc2ff")
        compare(c.dialAt(0).fillColor, "#4cc2ff")
        compare(glyphUnder(c).tint, "#2f8a73")
    }
}
