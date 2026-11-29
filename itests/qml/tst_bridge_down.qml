// Bridge.qml with nobody owning io.github.tokenoia on itests/test_bridge_qml.py's private bus. Only that test runs
// this file; its runner has an empty PATH and a temporary HOME, so the fallback finds no tokenoia to run.
import QtQuick
import QtTest
import "../../plasmoid/io.github.tokenoia/contents/ui"

TestCase {
    id: tc
    name: "BridgeDown"
    when: windowShown

    Component {
        id: bridgeC
        Bridge { announce: true; instanceId: "42" }
    }

    function test_service_down() {
        const b = createTemporaryObject(bridgeC, tc)
        verify(b !== null)
        verify(!b.serviceUp)
        tryVerify(() => b.errorText !== "", 5000, "the fallback reports")
        verify(b.errorText.startsWith("Tokenoia isn't installed or can't run: "), b.errorText)
        compare(b.doc, null)

        b.refresh()
        compare(b.refreshNote, "Tokenoia isn't running.")
    }
}
