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
}
