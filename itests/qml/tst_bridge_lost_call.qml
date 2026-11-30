// Bridge.qml against the stand-in service of itests/test_bridge_qml.py, which never answers the first GetSnapshot, on
// that test's private bus. Only that test runs this file; its runner has an empty PATH and a temporary HOME, so the
// fallback finds no tokenoia to run.
import QtQuick
import QtTest
import "../../plasmoid/io.github.tokenoia/contents/ui"

TestCase {
    id: tc
    name: "BridgeLostCall"
    when: windowShown

    Component {
        id: bridgeC
        // The watcher points at a name nobody owns, so only the guard and the retry can bring a document; their
        // timings are shortened, the guard first.
        Bridge {
            announce: true
            instanceId: "42"
            watchedService: "io.github.tokenoia.Nobody"
            callTimeoutMs: 300
            retryMs: 2000
        }
    }

    function test_lost_first_call() {
        const b = createTemporaryObject(bridgeC, tc)
        verify(b !== null)
        // The guard gives the unanswered call up, and the fallback runs.
        tryVerify(() => b.errorText.startsWith("Tokenoia isn't installed or can't run: "), 1500,
                  "the unanswered call is given up")
        compare(b.doc, null)
        // The retry asks again, and that call is answered.
        tryVerify(() => b.doc !== null, 5000, "the retry's document arrives")
        verify(b.fromService)
        verify(b.serviceUp)
        compare(b.errorText, "")
    }
}
