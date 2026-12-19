// Bridge.qml against the stand-in service of itests/test_bridge_qml.py, which holds the first two GetSnapshots back and
// answers them, each with the document of its own time, just before the third, on that test's private bus. Only that
// test runs this file; its runner has an empty PATH and a temporary HOME, so the fallback finds no tokenoia to run.
import QtQuick
import QtTest
import "../../plasmoid/io.github.tokenoia/contents/ui"

TestCase {
    id: tc
    name: "BridgeOlderAnswer"
    when: windowShown

    Component {
        id: bridgeC
        // The watcher points at a name nobody owns, so the bridge's calls come from its clock alone: the first at once,
        // the retry's at 600 ms and the poll's at 1.2 s, each given up after 300 ms.
        Bridge {
            announce: true
            instanceId: "42"
            minGapMs: 0
            watchedService: "io.github.tokenoia.Nobody"
            callTimeoutMs: 300
            retryMs: 600
            pollMs: 1200
        }
    }

    // The two earlier answers come when the third round has started: only the third counts, so the document the views
    // get is its own, which lists all three calls, and never an older one.
    function test_older_answers_dropped() {
        const b = createTemporaryObject(bridgeC, tc)
        verify(b !== null)
        tryVerify(() => b.doc !== null, 5000, "a document arrives")
        compare(b.doc.stand_in.calls.length, 3, "the third call's document")
        verify(b.serviceUp)
    }
}
