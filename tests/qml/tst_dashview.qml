import QtQuick
import QtTest
import "../../src/tokenoia/dashboard/qml/view"
import "../../plasmoid/io.github.tokenoia/contents/ui/palette.js" as Palette
import "../../plasmoid/io.github.tokenoia/contents/ui/format.js" as Format

// Everything inside the dashboard window, from the Python suite's sample view: the service's status lines, the
// columns of cards, the reset credits and offers, the footer, and the header's buttons and right click. Also the
// window's colours (WindowPalette): each theme's, and the Transparent theme's text shadow from 70 % up.
TestCase {
    id: tc
    name: "DashboardView"
    // Shown (TestCase hides itself by default), so items count as visible and the pointer reaches them.
    visible: true
    width: 900
    height: 1200
    when: windowShown

    property var pal: Palette.resolve("light", false, 0)
    // The sample view's own instant: the state document's generated_at.
    readonly property real nowMs: Date.UTC(2026, 10, 28, 10, 4, 0)
    readonly property string banner: "Tokenoia isn't running. Start it with: systemctl --user start tokenoia"

    function sampleView() {
        var xhr = new XMLHttpRequest()
        xhr.open("GET", Qt.resolvedUrl("../fixtures/view_sample.json"), false)
        xhr.send()
        return JSON.parse(xhr.responseText)
    }

    // A state document around the sample view, as the service and state.json hold it.
    function sampleDoc() {
        return {version: 1, generated_at: "2026-11-28T10:04:00Z", view: sampleView()}
    }

    Component { id: viewC; DashboardView {} }
    Component { id: coloursC; WindowPalette {} }
    SignalSpy { id: spy }

    // A view of the service's data, unless props say otherwise.
    function view(props) {
        var all = {doc: sampleDoc(), fromService: true, serviceState: "up", loading: false, pal: tc.pal,
                   nowMs: tc.nowMs, width: 700}
        for (var k in props)
            all[k] = props[k]
        var v = createTemporaryObject(viewC, tc, all)
        verify(v !== null)
        return v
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

    // The first item under item for which test holds, or null.
    function itemUnder(item, test) {
        if (test(item))
            return item
        for (var i = 0; i < item.children.length; i++) {
            var found = itemUnder(item.children[i], test)
            if (found)
                return found
        }
        return null
    }

    // Counts target's signal from now on.
    function watch(target, signalName) {
        spy.target = target
        spy.signalName = signalName
        spy.clear()
        verify(spy.valid, signalName)
    }

    function refreshButton(v) {
        return itemUnder(v, function (i) { return i.accessibleName !== undefined && i.icon === "refresh" })
    }

    // The service is down and the dashboard shows the saved data: the banner, and every card muted.
    function test_banner_when_down() {
        var v = view({serviceState: "down", fromService: false})
        compare(v.statusText, tc.banner)
        var texts = shownTexts(v)
        verify(texts.indexOf(tc.banner) >= 0, JSON.stringify(texts))
        verify(texts.indexOf("Tokenoia isn't running and has no saved data.") < 0)
        compare(v.cardCount, 2)
        verify(v.cardAt(0).muted)
        verify(v.cardAt(1).muted)
        verify(Qt.colorEqual(v.cardAt(0).dialAt(0).fillColor, tc.pal.mu))
        // The headline is grey while the data is saved.
        verify(Qt.colorEqual(shownText(v, sampleView().headline.text).color, tc.pal.mu))
    }

    // Down with nothing saved: the banner and, under it, that there is nothing to show.
    function test_nothing_saved() {
        var v = view({doc: null, serviceState: "down", fromService: false})
        var texts = shownTexts(v)
        verify(texts.indexOf(tc.banner) >= 0, JSON.stringify(texts))
        verify(texts.indexOf("Tokenoia isn't running and has no saved data.") >= 0, JSON.stringify(texts))
        compare(v.cardCount, 0)
        compare(v.providers.length, 0)
        compare(v.updatedText, "")
    }

    function test_starting() {
        var v = view({doc: null, serviceState: "starting", fromService: false})
        compare(v.statusText, "Tokenoia is starting…")
        var line = shownText(v, "Tokenoia is starting…")
        verify(line !== undefined, JSON.stringify(shownTexts(v)))
        verify(Qt.colorEqual(line.color, tc.pal.mu))
        verify(shownTexts(v).indexOf(tc.banner) < 0)
        verify(shownTexts(v).indexOf("Tokenoia isn't running and has no saved data.") < 0)
        // An error replaces it.
        v.errorText = "Tokenoia didn't answer in time."
        compare(v.statusText, "")
        verify(shownTexts(v).indexOf("Tokenoia is starting…") < 0)
        verify(shownTexts(v).indexOf("Tokenoia didn't answer in time.") >= 0)
    }

    function test_error_line() {
        var v = view({errorText: "Tokenoia didn't answer in time."})
        compare(v.statusText, "")
        var line = shownText(v, "Tokenoia didn't answer in time.")
        verify(line !== undefined, JSON.stringify(shownTexts(v)))
        verify(Qt.colorEqual(line.color, Palette.text("critical", tc.pal)))
        compare(line.textFormat, Text.PlainText)
        // The cards stay.
        compare(v.cardCount, 2)
        v.errorText = ""
        verify(shownTexts(v).indexOf("Tokenoia didn't answer in time.") < 0)
    }

    // Before the first answer: no status line, and the header says it is reading.
    function test_loading() {
        var v = view({doc: null, loading: true, serviceState: "down", fromService: false})
        compare(v.statusText, "")
        var texts = shownTexts(v)
        verify(texts.indexOf("Reading Tokenoia…") >= 0, JSON.stringify(texts))
        verify(texts.indexOf(tc.banner) < 0, JSON.stringify(texts))
        verify(texts.indexOf("Tokenoia isn't running and has no saved data.") < 0, JSON.stringify(texts))
        // Once there is a headline, it goes.
        v.doc = sampleDoc()
        verify(shownTexts(v).indexOf("Reading Tokenoia…") < 0)
    }

    function test_up() {
        var v = view({})
        compare(v.statusText, "")
        var texts = shownTexts(v)
        verify(texts.indexOf(tc.banner) < 0, JSON.stringify(texts))
        verify(!v.cardAt(0).muted)
        var headline = sampleView().headline
        var title = shownText(v, headline.text)
        verify(title !== undefined, JSON.stringify(texts))
        verify(Qt.colorEqual(title.color, Palette.text(headline.level, tc.pal)))
        verify(texts.indexOf(headline.detail) >= 0, JSON.stringify(texts))
        // The legend, under the cards.
        verify(texts.indexOf("Even pace: how much of the window has passed. Past this mark, you'll run out before "
                             + "the reset.") >= 0, JSON.stringify(texts))
    }

    // One column, as the widget's popup, until two 420 px cards fit side by side 12 px apart inside the 14 px
    // padding: from 880 px.
    function test_columns() {
        var narrow = view({width: 879})
        compare(narrow.columns, 1)
        tryVerify(function () { return narrow.cardAt(1).y > narrow.cardAt(0).y && narrow.cardAt(1).x === 0 },
                  2000, "one card under the other")
        var wide = view({width: 880})
        compare(wide.columns, 2)
        compare(wide.cardAt(0).width, 420)
        compare(wide.cardAt(1).width, 420)
        tryVerify(function () { return wide.cardAt(1).y === wide.cardAt(0).y && wide.cardAt(1).x === 432 },
                  2000, "the cards side by side")
        // A single provider takes the whole column.
        var doc = sampleDoc()
        doc.view.providers = [doc.view.providers[0]]
        var single = view({doc: doc, width: 900})
        compare(single.columns, 1)
        compare(single.cardCount, 1)
        compare(single.cardAt(0).width, 600)
        // The columns follow the width.
        wide.width = 879
        compare(wide.columns, 1)
    }

    // Side by side, both cards are as tall as the taller one, also when a new document changes which one that is; one
    // under the other, each has its own height.
    function test_cards_side_by_side_are_equally_tall() {
        // The sample document with the i-th provider in error and without a reading, so its card has no dials.
        function without(i) {
            var doc = sampleDoc()
            var p = doc.view.providers[i]
            p.state = "error"
            p.message = "Couldn't read it."
            p.meters = []
            return doc
        }
        var v = view({doc: without(1), width: 900})
        for (var i of [1, 0, 1]) {
            v.doc = without(i)
            var small = v.cardAt(i), tall = v.cardAt(1 - i)
            compare(small.dialAt(0), null)
            verify(tall.dialAt(0) !== null)
            tryVerify(function () {
                return tall.implicitHeight > small.implicitHeight + 50 && tall.height === tall.implicitHeight
                       && small.height === tall.height && findChild(small, "box").height === tall.height
            }, 2000, "the card without dials, " + i + ", and its box are as tall as the other")
        }
        v.width = 480
        tryVerify(function () {
            return tall.height === tall.implicitHeight && small.height === small.implicitHeight
                   && tall.height > small.height + 50
        }, 2000, "one under the other")
    }

    // The content fills the width inside the 14 px padding, up to 600 px in one column and 960 px in two, and stays
    // in the middle of a wider window.
    function test_content_width() {
        var cases = [[480, 452, 14], [628, 600, 14], [879, 600, 140], [880, 852, 14], [988, 960, 14],
                     [1400, 960, 220]]
        for (var c of cases) {
            var v = view({width: c[0]})
            compare(v.contentWidth, c[1], "at " + c[0])
            compare(v.cardAt(0).width, v.columns === 2 ? (c[1] - 12) / 2 : c[1], "at " + c[0])
            var left = v.cardAt(0).mapToItem(v, 0, 0).x
            compare(left, c[2], "at " + c[0])
            // As much room on the right as on the left, give or take the pixel the rounding puts on the left.
            var last = v.cardAt(v.columns - 1)
            tryVerify(function () { return Math.abs(v.width - last.mapToItem(v, 0, 0).x - last.width - left) <= 1 },
                      2000, "as much room on the right at " + c[0])
        }
    }

    function test_items_box() {
        var v = view({})
        var texts = shownTexts(v)
        // One heading: the box's own, not the list's.
        compare(texts.filter(function (t) { return t === "Reset credits and offers" }).length, 1)
        verify(texts.indexOf("Codex reset credit") >= 0, JSON.stringify(texts))
        var list = itemUnder(v, function (i) { return i.showHeading !== undefined })
        verify(list !== null)
        compare(list.showHeading, false)
        compare(list.items.length, 3)
        var heading = shownText(v, "Reset credits and offers")
        compare(heading.font.pixelSize, 14)
        // Without items there is no box.
        var doc = sampleDoc()
        doc.view.items = []
        var empty = view({doc: doc})
        verify(shownTexts(empty).indexOf("Reset credits and offers") < 0)
        tryVerify(function () { return empty.implicitHeight < v.implicitHeight }, 2000,
                  "the view without the box is shorter")
    }

    function test_holds_and_note() {
        var holds = [{provider: "claude", name: "Claude", untilMs: tc.nowMs + 5 * 60000},
                     {provider: "codex", name: "Codex", untilMs: tc.nowMs + 2 * 3600000 + 30 * 60000}]
        var v = view({holds: holds})
        compare(v.footerRight, "Claude: refresh possible in 5 min · Codex: refresh possible in 2 h 30 min")
        verify(shownTexts(v).indexOf(v.footerRight) >= 0, JSON.stringify(shownTexts(v)))
        // A hold that has run out goes.
        v.nowMs = tc.nowMs + 10 * 60000
        compare(v.footerRight, "Codex: refresh possible in 2 h 20 min")
        // The note wins over the holds.
        v.note = "Tokenoia isn't running."
        compare(v.footerRight, "Tokenoia isn't running.")
        verify(shownTexts(v).indexOf("Tokenoia isn't running.") >= 0)
        v.note = ""
        v.holds = []
        compare(v.footerRight, "")
    }

    function test_updated() {
        var v = view({nowMs: tc.nowMs + 2 * 60000})
        compare(v.updatedText, "Updated 2 min ago")
        verify(shownTexts(v).indexOf("Updated 2 min ago") >= 0, JSON.stringify(shownTexts(v)))
        v.nowMs = tc.nowMs + 3 * 3600000
        compare(v.updatedText, "Updated " + Format.ago(3 * 3600000))
        // A document without a readable time says nothing.
        var doc = sampleDoc()
        doc.generated_at = null
        compare(view({doc: doc}).updatedText, "")
    }

    function test_refresh_button() {
        var v = view({})
        var b = refreshButton(v)
        verify(b !== null)
        compare(b.text, "Refresh")
        verify(b.enabled)
        watch(v, "refreshRequested")
        mouseClick(b)
        compare(spy.count, 1)
        // While a refresh runs, the button says so and doesn't click.
        v.refreshing = true
        compare(b.text, "Refreshing…")
        verify(!b.enabled)
        mouseClick(b)
        compare(spy.count, 1)
    }

    function test_menu_button() {
        var v = view({})
        compare(v.menuButton.accessibleName, "Look, theme and transparency")
        compare(v.menuButton.Accessible.name, "Look, theme and transparency")
        watch(v, "menuRequested")
        mouseClick(v.menuButton)
        compare(spy.count, 1)
    }

    // A right click anywhere asks for the menu where it was.
    function test_context_menu() {
        var v = view({})
        watch(v, "contextMenuRequested")
        mouseClick(v, 5, 6, Qt.RightButton)
        compare(spy.count, 1)
        fuzzyCompare(spy.signalArguments[0][0], 5, 1)
        fuzzyCompare(spy.signalArguments[0][1], 6, 1)
        // A left click there doesn't.
        mouseClick(v, 5, 6)
        compare(spy.count, 1)
    }

    function test_look() {
        var v = view({look: "bars"})
        compare(v.cardAt(0).look, "bars")
        compare(v.cardAt(0).barCount, 2)
        compare(v.cardAt(0).dialCount, 0)
        v.look = "cockpit"
        compare(v.cardAt(0).dialCount, 2)
    }

    // Every Text is plain, but the dial's own digits: the document's texts come from the service.
    function test_texts_are_plain() {
        var doc = sampleDoc()
        doc.view.headline = {text: "<b>Claude</b> weekly", detail: "<i>Before</i> its reset.", level: "warn"}
        doc.view.items[0].title = "<u>Codex</u> reset credit"
        var v = view({doc: doc, errorText: "<b>Not</b> JSON", note: "<i>note</i>"})
        var texts = textsUnder(v)
        verify(texts.length > 0)
        for (var t of texts) {
            if (t.text.indexOf("<span") > 0 && /^\d+</.test(t.text))
                continue   // Dial's digits: a number from Math.round, with its "%" styled
            compare(t.textFormat, Text.PlainText, t.text)
        }
    }

    // A text-shadow colour in pal.shadow raises every Text but the providers' letters. The window decides when, from
    // 70 % transparency up (test_text_shadow_from_70_percent).
    function test_text_shadow_follows_the_palette() {
        var raised = Palette.resolve("transparent", false, 80)
        raised.shadow = "#99000000"
        var v = view({pal: raised, errorText: "Tokenoia didn't answer in time.", note: "Tokenoia isn't running."})
        var letters = sampleView().providers.map(function (p) { return p.glyph })
        for (var t of textsUnder(v)) {
            if (letters.indexOf(t.text) >= 0)
                continue
            compare(t.style, Text.Raised, t.text)
            verify(Qt.colorEqual(t.styleColor, "#99000000"), t.text)
        }
        for (var n of textsUnder(view({})))
            compare(n.style, Text.Normal, n.text)
    }

    // The window's colours, as Dashboard.qml binds them to the bridge: palette.js's for each theme, either way the
    // System theme goes, without a shadow below 70 %. The Transparent theme's background lets the transparency through.
    function test_window_palette() {
        for (var theme of ["system", "light", "dark", "transparent"]) {
            for (var dark of [false, true]) {
                var colours = createTemporaryObject(coloursC, tc, {theme: theme, systemIsDark: dark, transparency: 60})
                verify(colours !== null)
                var want = Palette.resolve(theme, dark, 60)
                compare(Object.keys(colours.pal).sort(), Object.keys(want).sort(), theme)
                for (var key in want)
                    compare(colours.pal[key], want[key], theme + " " + key)
                verify(!colours.shadowed, theme)
            }
        }
        var glass = createTemporaryObject(coloursC, tc, {theme: "transparent", transparency: 40})
        compare(glass.pal.win, "#990e1016")
        glass.transparency = 60
        compare(glass.pal.win, "#660e1016")
        compare(glass.pal.bg, glass.pal.win)
        // A new palette each time, so a view bound to it sees the change.
        var before = glass.pal
        glass.transparency = 65
        verify(glass.pal !== before)
        compare(before.win, "#660e1016")
    }

    // From 70 % transparency up, in the Transparent theme only, the window's palette carries the shadow colour, and the
    // view raises every Text but the providers' letters with it (design 5.7, as the widget does).
    function test_text_shadow_from_70_percent() {
        var colours = createTemporaryObject(coloursC, tc, {theme: "transparent", transparency: 69})
        verify(colours !== null)
        var v = view({pal: colours.pal, errorText: "Tokenoia didn't answer in time.", note: "Tokenoia isn't running."})
        var letters = sampleView().providers.map(function (p) { return p.glyph })
        // Each Text's style: raised with the shadow colour, or plain.
        function expectRaised(raised, why) {
            var texts = textsUnder(v)
            verify(texts.length > 0)
            for (var t of texts) {
                if (raised && letters.indexOf(t.text) >= 0)
                    continue
                compare(t.style, raised ? Text.Raised : Text.Normal, why + ": " + t.text)
                if (raised)
                    verify(Qt.colorEqual(t.styleColor, "#99000000"), why + ": " + t.text)
            }
        }
        verify(!colours.shadowed)
        compare(colours.pal.shadow, undefined)
        expectRaised(false, "69 %")
        colours.transparency = 70
        verify(colours.shadowed)
        compare(colours.pal.shadow, "#99000000")
        v.pal = colours.pal
        expectRaised(true, "70 %")
        colours.transparency = 90
        verify(colours.shadowed)
        v.pal = colours.pal
        expectRaised(true, "90 %")
        // The other themes never raise their texts, whatever the transparency.
        for (var theme of ["system", "light", "dark"]) {
            colours.theme = theme
            verify(!colours.shadowed, theme)
            compare(colours.pal.shadow, undefined, theme)
            v.pal = colours.pal
            expectRaised(false, theme + " at 90 %")
        }
        colours.theme = "transparent"
        verify(colours.shadowed)
        colours.transparency = 0
        verify(!colours.shadowed)
        v.pal = colours.pal
        expectRaised(false, "0 %")
    }
}
