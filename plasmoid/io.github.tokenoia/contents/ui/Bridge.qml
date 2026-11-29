// The widget's only link to the Tokenoia service. It owns the two Plasma modules that carry no
// stability promise (workspace.dbus, plasma5support), so main.qml and the views stay free of them.
//
// Up: the service is on the session bus, so the bridge asks for GetSnapshot at once and every 60 s and
// listens to SnapshotChanged. Down: it runs `tokenoia status --json` every 60 s instead. Either way the
// views see `doc` change at most once per 30 s, and the last document wins.
import QtQuick
import org.kde.plasma.workspace.dbus as DBus
import org.kde.plasma.plasma5support as P5Support
import "format.js" as Format

Item {
    id: root

    // The parsed state document (null until the first one arrives).
    property var doc: null
    readonly property bool serviceUp: watcher.registered
    // True when `doc` came from the service, false when it came from the CLI fallback.
    property bool fromService: false
    property string errorText: ""
    property string refreshNote: ""
    // Identifies this widget instance to the service's SetWidgetActive bookkeeping.
    property string instanceId: ""
    // True in a panel: only a placed widget announces itself to the service.
    property bool announce: false

    readonly property string _service: "io.github.tokenoia"
    readonly property string _path: "/io/github/tokenoia"
    readonly property string _iface: "io.github.tokenoia.Service1"
    readonly property int _pollMs: 60000
    readonly property int _minGapMs: 30000
    readonly property string _fallbackCommand:
        "sh -c 'command -v tokenoia >/dev/null && exec tokenoia status --json || exec \"$HOME/.local/bin/tokenoia\" status --json'"

    // The throttle: `_latest` is always the newest document, `doc` is what the views were last given.
    property var _latest: null
    property bool _hasPending: false
    property double _lastPushMs: 0

    function refresh() {
        const providers = (root.doc && root.doc.view && root.doc.view.providers) || [];
        for (const p of providers) {
            // The reply is (accepted b, retry_after_s i), so reply.values is [accepted, retry_after_s].
            _call("Refresh", [p.id], "s", function (reply) {
                const values = reply && reply.values;
                if (values && values.length >= 2 && !values[0]) {
                    _holdNote(values[1]);
                }
            }, function (reply) {});
        }
    }

    function setWidgetActive(active) {
        if (root.serviceUp) {
            // Fire and forget: nothing waits on the reply.
            DBus.SessionBus.asyncCall(_message("SetWidgetActive", [root.instanceId, active], "sb"));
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

    // resolve and reject are each called with ONE argument: the DBusPendingReply, never raw D-Bus values
    // (plasma-workspace, components/dbus/dbusconnection.cpp). reply.value is the first out argument and
    // reply.values the list of all of them; resolve runs for a valid reply, reject otherwise, with the
    // details on reply.error.
    // The callback form: the module keeps the pending call and both callbacks alive itself. The plain
    // form returns a reply object that only a JS local would hold, which the garbage collector may free
    // before the answer arrives.
    function _call(member, args, signature, resolve, reject) {
        DBus.SessionBus.asyncCall(_message(member, args, signature), resolve, reject);
    }

    function _holdNote(retryAfterS) {
        root.refreshNote = "Refresh possible in " + Format.countdown(retryAfterS * 1000);
        noteTimer.interval = Math.max(1, retryAfterS) * 1000;
        noteTimer.restart();
    }

    function _fetchSnapshot() {
        _call("GetSnapshot", [], "", function (reply) {
            if (!reply || typeof reply.value !== "string") {
                root.errorText = "Tokenoia's service didn't answer.";
                return;
            }
            _accept(reply.value, true);
        }, function (reply) {
            root.errorText = "Tokenoia's service didn't answer.";
        });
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
        const wait = root._minGapMs - (Date.now() - root._lastPushMs);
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

    function _onServiceChange() {
        if (root.serviceUp) {
            cli.disconnectSource(root._fallbackCommand);
            _fetchSnapshot();
            if (root.announce) {
                setWidgetActive(true);
            }
        } else {
            _runFallback();
        }
    }

    Component.onCompleted: _onServiceChange()
    Component.onDestruction: if (root.announce) {
        setWidgetActive(false);
    }

    DBus.DBusServiceWatcher {
        id: watcher
        busType: DBus.BusType.Session
        watchedService: root._service
        onRegisteredChanged: root._onServiceChange()
    }

    // The watcher calls the function named "dbus" + the signal's member on itself, one JS argument per
    // D-Bus argument, and connects only once service, path and iface are all set. So SnapshotChanged(s)
    // arrives as dbusSnapshotChanged(json).
    DBus.SignalWatcher {
        busType: DBus.BusType.Session
        service: root._service
        path: root._path
        iface: root._iface

        function dbusSnapshotChanged(json) {
            root._accept(json, true);
        }
    }

    Timer {
        interval: root._pollMs
        repeat: true
        running: root.serviceUp
        onTriggered: root._fetchSnapshot()
    }

    Timer {
        interval: root._pollMs
        repeat: true
        running: !root.serviceUp
        onTriggered: root._runFallback()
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
