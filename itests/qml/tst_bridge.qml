// Bridge.qml against the stand-in service of itests/test_bridge_qml.py, on that test's private bus. Only that test
// runs this file: make test-qml reads tests/qml, and nothing here may reach the user's own session bus.
import QtQuick
import QtTest
import org.kde.plasma.workspace.dbus as DBus
import "../../plasmoid/io.github.tokenoia/contents/ui"

TestCase {
    id: tc
    name: "BridgeBus"
    when: windowShown

    Component {
        id: bridgeC
        // No wait between two documents, so the signal's document reaches `doc` at once.
        Bridge { announce: true; instanceId: "42"; minGapMs: 0 }
    }

    // Calls a method of the stand-in, as a client of the service would, and returns the reply's first value.
    function call(member, args, signature) {
        let reply = null
        DBus.SessionBus.asyncCall({service: "io.github.tokenoia", path: "/io/github/tokenoia",
                                   iface: "io.github.tokenoia.Service1", member: member, arguments: args,
                                   signature: signature},
                                  r => reply = {ok: true, value: r.value},
                                  r => reply = {ok: false, error: r.error ? r.error.message : "no error"})
        tryVerify(() => reply !== null, 5000, member + " is answered")
        verify(reply.ok, member + " failed: " + reply.error)
        return reply.value
    }

    // Whether the stand-in's calls listed in `doc`, from index `from` on, hold a GetSnapshot and then
    // SetWidgetActive(42, true).
    function resentAfter(doc, from) {
        const calls = doc.stand_in.calls.slice(from).map(c => JSON.stringify(c))
        const poll = calls.indexOf(JSON.stringify(["GetSnapshot"]))
        return poll >= 0 && calls.indexOf(JSON.stringify(["SetWidgetActive", "42", true]), poll) > poll
    }

    function test_bridge() {
        const b = createTemporaryObject(bridgeC, tc)
        verify(b !== null)

        tryVerify(() => b.doc !== null, 5000, "GetSnapshot's document arrives")
        verify(b.fromService)
        compare(b.doc.generated_at, "2026-11-29T10:00:00Z")
        compare(b.errorText, "")

        b.refresh()   // the stand-in refuses: (false, 40)
        tryCompare(b, "refreshNote", "Refresh possible in <1 min", 5000)

        call("MarkOfferUsed", ["o1"], "(s)")   // the stand-in publishes, as the service does
        tryVerify(() => b.doc.generated_at === "2026-11-29T10:05:00Z", 5000, "SnapshotChanged's document arrives")

        // Polling every 200 ms from here, each answered GetSnapshot sends SetWidgetActive(42, true) again.
        const before = b.doc.stand_in.calls.length
        b.pollMs = 200
        tryVerify(() => resentAfter(b.doc, before), 5000, "SetWidgetActive is sent again after a poll")

        // Going away, the widget withdraws its claim, which then comes before this test's own GetSnapshot.
        b.destroy()
        wait(50)
        const calls = JSON.parse(String(call("GetSnapshot", [], ""))).stand_in.calls
        compare(calls.slice(-2), [["SetWidgetActive", "42", false], ["GetSnapshot"]])
    }
}
