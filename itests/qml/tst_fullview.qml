// FullView, which imports Kirigami and Plasma's components, so make test-qml can't load it. Only
// itests/test_bridge_qml.py runs this file, in its runner with a private bus and a temporary HOME.
import QtQuick
import QtTest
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

    // Over Plasma's own popup background the tint keeps at least 45 % opacity, so white text stays readable.
    function test_plasma_popup_tint_keeps_its_floor() {
        const tint = background(createTemporaryObject(fullC, tc, {theme: "transparent", transparency: 90}))
        compare(alpha(tint.color), 0x73)
        compare(tint.border.width, 0)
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
}
