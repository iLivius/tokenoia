// The widget's only link to the Tokenoia service. It owns the two Plasma modules that carry no
// stability promise (workspace.dbus, plasma5support), so main.qml and the views stay free of them.
//
// The bridge asks the service for GetSnapshot at once and every 60 s, and listens to SnapshotChanged; in a panel it
// also claims the tray's place with SetWidgetActive, renewed with every answer. When GetSnapshot fails, or goes 10 s
// without an answer, it runs `tokenoia status --json` instead. Either way the views see `doc` change at most once per
// 30 s, and the last document wins.
//
// Nothing early decides for good. In the hands-on check (2026-11-30) a widget that Plasma restored at its start never
// asked at all and lived on SnapshotChanged alone, while the same widget added later polled as it should. So the
// bridge asks on its own clock whatever the bus watcher says, gives up a call that goes unanswered, and asks again
// 5 s after the start, as a call made while Plasma is still starting can be lost. The watcher only hurries it along.
import QtQuick
import org.kde.plasma.workspace.dbus as DBus
import org.kde.plasma.plasma5support as P5Support
import "format.js" as Format

Item {
    id: root

    // The parsed state document (null until the first one arrives).
    property var doc: null
    // Whether the service answered the last GetSnapshot; the banner and Refresh go by it.
    readonly property bool serviceUp: _answered
    // True when `doc` came from the service, false when it came from the CLI fallback.
    property bool fromService: false
    property string errorText: ""
    property string refreshNote: ""
    // Identifies this widget instance to the service's SetWidgetActive bookkeeping.
    property string instanceId: ""
    // True in a panel: only a placed widget announces itself to the service.
    property bool announce: false
    // How often the bridge polls, and the least time between two documents reaching the views (spec 8.2: 60 s and
    // 30 s). The bus test (itests/qml/tst_bridge.qml) shortens them.
    property int pollMs: 60000
    property int minGapMs: 30000
    // How long a GetSnapshot may go unanswered before its round counts as failed, and how soon after the start the
    // bridge asks again unless the service has answered by then. The bus test (itests/qml/tst_bridge_lost_call.qml)
    // shortens them.
    property int callTimeoutMs: 10000
    property int retryMs: 5000
    // The name the watcher watches: always the service's, except in the bus test (itests/qml/tst_bridge_unwatched.qml),
    // which points it at a name nobody owns while the calls still go to the service.
    property string watchedService: "io.github.tokenoia"

    readonly property string _service: "io.github.tokenoia"
    readonly property string _path: "/io/github/tokenoia"
    readonly property string _iface: "io.github.tokenoia.Service1"
    // How long the footer says so when Refresh finds the service down.
    readonly property int _downNoteMs: 10000
    readonly property string _fallbackCommand:
        "sh -c 'command -v tokenoia >/dev/null && exec tokenoia status --json || exec \"$HOME/.local/bin/tokenoia\" status --json'"

    property bool _answered: false
    // The latest GetSnapshot round and where it stands: "waiting" for its answer, "late" once the guard has given it up,
    // or "done". Only the latest round counts, and only once. When the guard gives a round up the bridge falls back,
    // but an answer that still comes for that round counts as any answer does, unless a newer round has started, so a
    // service slower than the guard isn't shown as down until the next poll. Everything else that comes late is
    // dropped: no round counts twice, and an older document never replaces a newer one.
    property int _round: 0
    property string _roundState: "done"
    // The throttle: `_latest` is always the newest document, `doc` is what the views were last given.
    property var _latest: null
    property bool _hasPending: false
    property double _lastPushMs: 0

    function refresh() {
        if (!root.serviceUp) {
            _showNote("Tokenoia isn't running.", root._downNoteMs);
            return;
        }
        const providers = (root.doc && root.doc.view && root.doc.view.providers) || [];
        for (const p of providers) {
            // The reply is (accepted b, retry_after_s i), so reply.values is [accepted, retry_after_s].
            _call("Refresh", [p.id], "(s)", function (reply) {
                const values = reply && reply.values;
                if (values && values.length >= 2 && !_unwrap(values[0])) {
                    _holdNote(Number(_unwrap(values[1])));
                }
            }, function (reply) {});
        }
    }

    function setWidgetActive(active) {
        if (root.serviceUp) {
            // Fire and forget: nothing waits on the reply.
            DBus.SessionBus.asyncCall(_message("SetWidgetActive", [root.instanceId, active], "(sb)"));
        }
    }

    function _message(member, args, signature) {
        return {
            service: root._service,
            path: root._path,
            iface: root._iface,
            member: member,
            arguments: args,
            signature: signature
        };
    }

    // asyncCall as plasma-workspace 6.6.7 does it, checked on a private bus (itests/test_bridge_qml.py):
    // - `signature` is the whole body's, in parentheses: "(s)", "(sb)", or "" for no arguments. A bare "s" sends an
    //   empty body, which the service refuses.
    // - resolve and reject each get ONE argument, the DBusPendingReply: reply.value is the first out argument and
    //   reply.values all of them; resolve runs for a valid reply, reject otherwise, with the details on reply.error.
    // - Strings and integers come wrapped in a typed object whose `value` holds them (booleans come plain), so every
    //   value is read through _unwrap.
    // - The callback form: the module keeps the pending call and both callbacks alive itself. The plain form returns
    //   a reply object that only a JS local would hold, which the garbage collector may free before the answer.
    function _call(member, args, signature, resolve, reject) {
        DBus.SessionBus.asyncCall(_message(member, args, signature), resolve, reject);
    }

    function _unwrap(v) {
        return (v !== null && typeof v === "object" && "value" in v) ? v.value : v;
    }

    // Shows `text` in the popup's footer for `ms` milliseconds.
    function _showNote(text, ms) {
        root.refreshNote = text;
        noteTimer.interval = ms;
        noteTimer.restart();
    }

    function _holdNote(retryAfterS) {
        _showNote("Refresh possible in " + Format.countdown(retryAfterS * 1000), Math.max(1, retryAfterS) * 1000);
    }

    // One round: GetSnapshot, or the fallback when it fails. It replaces the round in flight, if any.
    function _poll() {
        const round = ++root._round;
        root._roundState = "waiting";
        callGuard.restart();
        _call("GetSnapshot", [], "", function (reply) {
            const text = reply ? _unwrap(reply.value) : undefined;
            if (typeof text === "string") {
                _roundAnswered(round, text);
            } else {
                _roundFailed(round);
            }
        }, function (reply) {
            _roundFailed(round);
        });
    }

    // `round` was answered. The answer counts while that round is the latest and not done, even once the guard gave it
    // up.
    function _roundAnswered(round, text) {
        if (round !== root._round || root._roundState === "done") {
            return;
        }
        root._roundState = "done";
        callGuard.stop();
        root._answered = true;
        cli.disconnectSource(root._fallbackCommand);
        _accept(text, true);
        // Again after every answer: a claim sent while the service was starting is lost (its name comes before its
        // object), and the service drops a claim that goes 5 minutes without one.
        if (root.announce) {
            setWidgetActive(true);
        }
    }

    // `round` failed. That counts only while the round is the latest and still waiting.
    function _roundFailed(round) {
        if (round === root._round && root._roundState === "waiting") {
            _fail();
        }
    }

    // Asks now, and again after retryMs unless the service has answered by then: a call made while Plasma is still
    // starting, or just as the service takes its name (which comes before its object), can be lost or refused. The
    // retry, like the guard in _poll, is set before the call, so a call that throws can't skip it.
    function _pollSoon() {
        retry.restart();
        _poll();
    }

    // The latest round failed, or the service is gone; `late` when it is the guard that gave the round up, so that its
    // answer still counts should it come. Until the service answers again the data comes from the fallback.
    function _fail(late) {
        root._roundState = late ? "late" : "done";
        callGuard.stop();
        root._answered = false;
        _runFallback();
    }

    // Parses a document and hands it to the throttle. `fromService` says which path it came from.
    function _accept(text, fromService) {
        let parsed;
        try {
            parsed = JSON.parse(text);
        } catch (e) {
            root.errorText = "Tokenoia returned something that isn't JSON.";
            return;
        }
        root.errorText = "";
        root.fromService = fromService;
        root._latest = parsed;
        const wait = root.minGapMs - (Date.now() - root._lastPushMs);
        if (wait <= 0) {
            _push();
        } else {
            root._hasPending = true;
            pushTimer.interval = wait;
            pushTimer.restart();
        }
    }

    function _push() {
        pushTimer.stop();
        root._hasPending = false;
        root._lastPushMs = Date.now();
        root.doc = root._latest;
    }

    function _runFallback() {
        if (!root.serviceUp) {
            cli.connectSource(root._fallbackCommand);
        }
    }

    Component.onCompleted: _pollSoon()
    Component.onDestruction: if (root.announce) {
        setWidgetActive(false);
    }

    // A hint only, as at Plasma's start it may report nothing: the name coming asks at once, its going switches to the
    // fallback at once.
    DBus.DBusServiceWatcher {
        id: watcher
        busType: DBus.BusType.Session
        watchedService: root.watchedService
        onRegisteredChanged: {
            if (watcher.registered) {
                root._pollSoon();
            } else {
                root._fail();
            }
        }
    }

    // The watcher calls the function named "dbus" + the signal's member on itself, one JS argument per
    // D-Bus argument, and connects only once service, path and iface are all set. So SnapshotChanged(s)
    // arrives as dbusSnapshotChanged(json), its text wrapped like a reply's.
    DBus.SignalWatcher {
        busType: DBus.BusType.Session
        service: root._service
        path: root._path
        iface: root._iface

        function dbusSnapshotChanged(json) {
            root._accept(root._unwrap(json), true);
        }
    }

    // Every 60 s, whatever the watcher says.
    Timer {
        interval: root.pollMs
        repeat: true
        running: true
        onTriggered: root._poll()
    }

    // Gives up the round in flight when it goes callTimeoutMs without an answer, so a lost call can't hold up polling;
    // the answer still counts should it come later.
    Timer {
        id: callGuard
        interval: root.callTimeoutMs
        onTriggered: root._fail(true)
    }

    Timer {
        id: retry
        interval: root.retryMs
        onTriggered: if (!root.serviceUp) {
            root._poll();
        }
    }

    // Delivers the newest held document once the 30 s gap has passed.
    Timer {
        id: pushTimer
        onTriggered: if (root._hasPending) {
            root._push();
        }
    }

    Timer {
        id: noteTimer
        onTriggered: root.refreshNote = ""
    }

    P5Support.DataSource {
        id: cli
        engine: "executable"
        connectedSources: []
        onNewData: (sourceName, data) => {
            disconnectSource(sourceName);
            if (root.serviceUp) {
                return;
            }
            const stdout = String(data["stdout"] || "");
            if (data["exit code"] !== 0 || stdout.trim() === "") {
                const first = String(data["stderr"] || "").split("\n")[0];
                root.errorText = "Tokenoia isn't installed or can't run: " + first;
                return;
            }
            root._accept(stdout, false);
        }
    }
}
