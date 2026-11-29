// The Tokenoia widget. In a panel it shows CompactView, with FullView in the popup; placed on the desktop it shows
// FullView itself, on its own background. One Bridge feeds both views, and this file owns the clock their countdowns
// and pace marks read. Spec: docs/superpowers/specs/2026-11-29-tokenoia-phase2-glance-design.md 8.3.
pragma ComponentBehavior: Bound

import QtQuick
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore

PlasmoidItem {
    id: root

    readonly property bool inPanel: Plasmoid.formFactor === PlasmaCore.Types.Horizontal
                                    || Plasmoid.formFactor === PlasmaCore.Types.Vertical
    readonly property bool planar: Plasmoid.formFactor === PlasmaCore.Types.Planar
    readonly property var view: bridge.doc && bridge.doc.view ? bridge.doc.view : null
    // Set by the timers below and by every new document, so the panel's pace marks move without a timer of their own.
    property real nowMs: Date.now()

    // Only the desktop draws an applet background, and there FullView draws its own.
    Plasmoid.backgroundHints: PlasmaCore.Types.NoBackground
    preferredRepresentation: planar ? fullRepresentation : null

    toolTipMainText: "Tokenoia"
    toolTipSubText: view && view.summary ? view.summary.join("\n") : ""
    // An offer title the user typed shows as typed, markup characters included.
    toolTipTextFormat: Text.PlainText

    compactRepresentation: CompactView {
        plasmoidItem: root
        view: root.view
        look: Plasmoid.configuration.look
        vertical: Plasmoid.formFactor === PlasmaCore.Types.Vertical
        nowMs: root.nowMs
    }

    fullRepresentation: FullView {
        doc: bridge.doc
        fromService: bridge.fromService
        errorText: bridge.errorText
        refreshNote: bridge.refreshNote
        look: Plasmoid.configuration.look
        theme: Plasmoid.configuration.theme
        transparency: Plasmoid.configuration.transparency
        desktop: root.planar
        nowMs: root.nowMs
        onRefreshRequested: bridge.refresh()
    }

    // The bridge reads announce and instanceId when the service registers, so they are bound here, before it completes.
    Bridge {
        id: bridge
        announce: root.inPanel
        instanceId: String(Plasmoid.id)
        onDocChanged: root.nowMs = Date.now()
    }

    // Countdowns tick every second while the popup is open. On the desktop the full view is always shown, which
    // Plasma may also report as expanded, so the desktop keeps to its own 30 s timer.
    Timer {
        interval: 1000
        repeat: true
        triggeredOnStart: true
        running: root.expanded && !root.planar
        onTriggered: root.nowMs = Date.now()
    }

    Timer {
        interval: 30000
        repeat: true
        running: root.planar
        onTriggered: root.nowMs = Date.now()
    }
}
