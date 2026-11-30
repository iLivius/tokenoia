// FullView, which imports Kirigami and Plasma's components, so make test-qml can't load it. Only
// itests/test_bridge_qml.py runs this file, in its runner with a private bus and a temporary HOME.
import QtQuick
import QtQuick.Layouts
import QtTest
import org.kde.plasma.core as PlasmaCore
import "../../plasmoid/io.github.tokenoia/contents/ui"

TestCase {
    id: tc
    name: "FullView"
    // Shown (TestCase hides itself by default), so items count as visible.
    visible: true
    width: 420
    height: 700
    when: windowShown

    readonly property string banner: "Tokenoia isn't running. Start it with: systemctl --user start tokenoia"

    Component { id: fullC; FullView { width: 386 } }

    // The shown Texts under item.
    function shownTexts(item) {
        let found = item.text !== undefined && item.textFormat !== undefined && item.visible ? [item] : []
        for (let i = 0; i < item.children.length; i++)
            found = found.concat(shownTexts(item.children[i]))
        return found
    }

    function texts(item) { return shownTexts(item).map(t => t.text) }

    // The Rectangle the view draws its background with.
    function background(view) {
        for (let i = 0; i < view.children.length; i++) {
            const child = view.children[i]
            if (child.radius !== undefined && child.border !== undefined)
                return child
        }
        return null
    }

    function alpha(colour) { return Math.round(colour.a * 255) }

    // The sample view the Python suite and make test-qml share, in a state document.
    function sample() {
        const xhr = new XMLHttpRequest()
        xhr.open("GET", Qt.resolvedUrl("../../tests/fixtures/view_sample.json"), false)
        xhr.send()
        return {generated_at: "2026-11-28T10:02:00Z", view: JSON.parse(xhr.responseText)}
    }

    // Where the footer's "Updated …" line ends, in the view's coordinates.
    function footerBottom(view) {
        const updated = shownTexts(view).filter(t => t.text.startsWith("Updated "))[0]
        verify(updated !== undefined, "the footer shows")
        return updated.mapToItem(view, 0, updated.height).y
    }

    // A window that is never shown, as the panel's own popup is until it opens.
    Component {
        id: hiddenC
        Window {
            property alias view: hiddenView
            visible: false
            FullView { id: hiddenView; width: 386; serviceUp: true }
        }
    }

    // The panel's own popup in the Transparent theme (main.qml): a dialog that takes its size from the view.
    Component {
        id: popupC
        PlasmaCore.Dialog {
            property alias view: popupView
            visible: false
            backgroundHints: PlasmaCore.Dialog.NoBackground
            mainItem: FullView {
                id: popupView
                width: Layout.preferredWidth
                height: Layout.preferredHeight
                ownBackground: true
                serviceUp: true
            }
        }
    }

    function test_banner_follows_the_service() {
        verify(texts(createTemporaryObject(fullC, tc, {serviceUp: false})).indexOf(tc.banner) >= 0)
        verify(texts(createTemporaryObject(fullC, tc, {serviceUp: true})).indexOf(tc.banner) < 0)
    }

    function test_service_texts_are_plain() {
        const f = createTemporaryObject(fullC, tc, {serviceUp: false, errorText: "<b>No</b> answer",
                                                    refreshNote: "<i>Refresh possible in 2 min</i>"})
        const shown = shownTexts(f)
        for (const want of ["<b>No</b> answer", "<i>Refresh possible in 2 min</i>", tc.banner]) {
            const t = shown.filter(t => t.text === want)[0]
            verify(t !== undefined, want)
            compare(t.textFormat, Text.PlainText, want)
        }
    }

    // On its own background (the desktop, and the panel's own popup in the Transparent theme) the view goes as clear
    // as the setting says, inside a border.
    function test_own_background_has_no_floor() {
        const at75 = background(createTemporaryObject(fullC, tc, {ownBackground: true, theme: "transparent",
                                                                  transparency: 75}))
        compare(alpha(at75.color), 0x40)
        compare(at75.border.width, 1)
        const at90 = background(createTemporaryObject(fullC, tc, {ownBackground: true, theme: "transparent",
                                                                  transparency: 90}))
        compare(alpha(at90.color), 0x1a)
    }

    // In Plasma's popup, which only the System, Light and Dark themes use, Plasma's frame is the edge.
    function test_plasma_popup_draws_no_edge() {
        const bg = background(createTemporaryObject(fullC, tc, {theme: "dark"}))
        verify(Qt.colorEqual(bg.color, "#16181d"))
        compare(bg.border.width, 0)
    }

    // On its own background the text gets the soft shadow from 70 % transparency up.
    function test_own_background_text_shadow_from_70() {
        for (const [transparency, style] of [[70, Text.Raised], [60, Text.Normal]]) {
            const f = createTemporaryObject(fullC, tc, {ownBackground: true, theme: "transparent", transparency})
            const title = shownTexts(f).filter(t => t.text === "Tokenoia")[0]
            verify(title !== undefined)
            compare(title.style, style, "at " + transparency + " %")
        }
    }

    // Qt lays a window's items out only as it draws them, so a view in a hidden window keeps the size it had. Laid out
    // on request, its preferred height ends the view's padding below the footer, with an error line or a note too.
    function test_lays_out_while_hidden() {
        const view = createTemporaryObject(hiddenC, tc).view
        const empty = view.Layout.preferredHeight
        view.doc = tc.sample()
        wait(50)
        compare(view.Layout.preferredHeight, empty, "nothing lays out the hidden view")
        view.layOut()
        verify(view.Layout.preferredHeight > empty)
        compare(view.Layout.preferredHeight, footerBottom(view) + view.padY, "with the document")
        view.errorText = "Tokenoia returned something that isn't JSON."
        view.layOut()
        compare(view.Layout.preferredHeight, footerBottom(view) + view.padY, "with an error line")
        view.refreshNote = "Refresh possible in <1 min"
        view.layOut()
        compare(view.Layout.preferredHeight, footerBottom(view) + view.padY, "with a note")
    }

    // A document, or an error line, that arrives while the own popup is hidden: laid out before it shows, the popup
    // opens at the view's full height, footer included, rather than at the height it had when last shown. The footer
    // is measured once the popup has drawn, when the view is laid out whatever happened before.
    function test_own_popup_opens_at_full_height() {
        const popup = createTemporaryObject(popupC, tc)
        popup.view.doc = tc.sample()
        popup.view.layOut()
        popup.visible = true
        const first = popup.height
        verify(waitForRendering(popup.view))
        compare(first, footerBottom(popup.view) + popup.view.padY, "the first opening")
        popup.visible = false
        popup.view.errorText = "Tokenoia returned something that isn't JSON."
        popup.view.layOut()
        popup.visible = true
        const second = popup.height
        verify(waitForRendering(popup.view))
        compare(second, footerBottom(popup.view) + popup.view.padY, "with an error line since")
        popup.visible = false
    }
}
