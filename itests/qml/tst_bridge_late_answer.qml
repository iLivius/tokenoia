// Bridge.qml against the stand-in service of itests/test_bridge_qml.py, which holds the first GetSnapshot back and
// answers it just before the next GetSnapshot, here the test's own, on that test's private bus. Only that test runs
// this file; its runner has an empty PATH and a temporary HOME, so the fallback finds no tokenoia to run.
import QtQuick
import QtTest
import org.kde.plasma.workspace.dbus as DBus
import "../../plasmoid/io.github.tokenoia/contents/ui"

TestCase {
    id: tc
    name: "BridgeLateAnswer"
    when: windowShown

    Component {
        id: bridgeC
        // The watcher points at a name nobody owns and the retry is a minute off, so within the test the bridge makes
        // no call but its first, which the guard gives up after 300 ms.
        Bridge {
            announce: true
            instanceId: "42"
            minGapMs: 0
            watchedService: "io.github.tokenoia.Nobody"
            callTimeoutMs: 300
            retryMs: 60000
        }
    }

    // Calls GetSnapshot as another client would, and waits for the answer. The stand-in answers the bridge's held call
    // just before, over this same connection.
    function snapshot() {
        let answered = false
        DBus.SessionBus.asyncCall({service: "io.github.tokenoia", path: "/io/github/tokenoia",
                                   iface: "io.github.tokenoia.Service1", member: "GetSnapshot", arguments: [],
                                   signature: ""}, r => answered = true, r => answered = true)
        tryVerify(() => answered, 5000, "the test's own GetSnapshot is answered")
    }

    function test_late_answer_counts() {
        const b = createTemporaryObject(bridgeC, tc)
        verify(b !== null)
        tryVerify(() => b.errorText.startsWith("Tokenoia isn't installed or can't run: "), 2000,
                  "the guard gives the call up, and the fallback runs")
        compare(b.doc, null)
        verify(!b.serviceUp)
        snapshot()
        // The answer to the given-up call, the latest round, counts as any answer does, without waiting for a poll.
        tryVerify(() => b.doc !== null, 1000, "the late answer's document arrives")
        compare(b.doc.stand_in.calls.length, 1, "the document of the bridge's own call")
        verify(b.fromService)
        verify(b.serviceUp)
        compare(b.errorText, "")
    }
}
