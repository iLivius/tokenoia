// A horizontal usage bar following the mockups' BAR: a rounded track, the fill, and a 2 px even-pace
// tick that overhangs the track. The tooltip text is exposed as `paceTooltip` / `paceHovered` so the
// parent can bind a ToolTip (this file stays QtQuick-only).
import QtQuick
import "palette.js" as Palette

Item {
    id: root

    property real used: 0
    property var pace: null
    property string level: "normal"
    property var pal
    property real barHeight: 8
    property string accessibleName: ""

    readonly property real fillFraction: Math.max(0, Math.min(100, used)) / 100
    readonly property real paceX: (pace === null || pace === undefined) ? -1 : Math.max(0, Math.min(100, pace)) / 100 * width
    readonly property string paceTooltip: paceX < 0 ? "" : "Even pace: " + Math.round(pace) + " % of this window has passed"
    readonly property bool paceHovered: paceHover.hovered

    implicitHeight: barHeight
    height: barHeight

    Accessible.role: Accessible.ProgressBar
    Accessible.name: accessibleName

    Rectangle {
        anchors.fill: parent
        radius: root.barHeight / 2
        color: root.pal.tr
    }
    Rectangle {
        width: root.fillFraction * root.width
        height: parent.height
        radius: root.barHeight / 2
        color: Palette.fill(root.level, root.pal)
    }
    Rectangle {
        id: tick
        visible: root.paceX >= 0
        readonly property real over: Math.max(2, Math.round(root.barHeight * 0.4))
        x: root.paceX - 1
        y: -over
        width: 2
        height: root.barHeight + 2 * over
        radius: 1
        color: root.pal.pace
        HoverHandler { id: paceHover }
    }
}
