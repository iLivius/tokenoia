// Bridge.qml with its watcher pointed at a name nobody owns, as if the watcher never saw the service, while its calls
// still go to the stand-in service of itests/test_bridge_qml.py, on that test's private bus. Only that test runs this
// file; make test-qml reads tests/qml, and nothing here may reach the user's own session bus.
import QtQuick
import QtTest
import "../../plasmoid/io.github.tokenoia/contents/ui"

TestCase {
    id: tc
    name: "BridgeUnwatched"
    when: windowShown

    Component {
        id: bridgeC
        Bridge { announce: true; instanceId: "42"; watchedService: "io.github.tokenoia.Nobody" }
    }

    // At Plasma's start the watcher may never report the service (hands-on check, 2026-11-30); the bridge polls anyway.
    // The test checks on the stand-in's side that the claim, SetWidgetActive(42, true), arrived.
    function test_polls_without_the_watcher() {
        const b = createTemporaryObject(bridgeC, tc)
        verify(b !== null)
        tryVerify(() => b.doc !== null, 5000, "GetSnapshot's document arrives")
        verify(b.fromService)
        verify(b.serviceUp)
        compare(b.errorText, "")
    }
}
