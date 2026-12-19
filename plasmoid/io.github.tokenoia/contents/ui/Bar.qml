// A horizontal usage bar following the mockups' BAR: a rounded track, the fill, and a 2 px even-pace
// tick that overhangs the track. The tick shows its tooltip on hover, drawn here rather than with
// Controls' ToolTip (this file stays QtQuick-only).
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
    // The even-pace tooltip; the panel turns it off, where Plasma shows its own tooltip and a tip drawn inside the
    // panel would be cut off at its edge.
    property bool paceTipEnabled: true

    readonly property real fillFraction: Math.max(0, Math.min(100, used)) / 100
    readonly property real paceX: (pace === null || pace === undefined) ? -1 : Math.max(0, Math.min(100, pace)) / 100 * width
    readonly property string paceTooltip: paceX < 0 ? "" : "Even pace: " + Math.round(pace) + " % of this window has passed"
    readonly property bool paceHovered: paceHover.hovered
    readonly property bool paceTipVisible: paceTipEnabled && paceHovered && paceTooltip !== ""
    // The text shadow FullView gives the Transparent theme on its own background: from 70 % transparency up it puts
    // the shadow's colour in pal.shadow.
    readonly property int textStyle: pal && pal.shadow ? Text.Raised : Text.Normal
    readonly property color textStyleColor: pal && pal.shadow ? pal.shadow : "transparent"

    implicitHeight: barHeight
    height: barHeight
    // Over its neighbours while its tooltip shows.
    z: paceTipVisible ? 1 : 0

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

    TextMetrics {
        id: tipMetrics
        font.pixelSize: 11
        text: root.paceTooltip
    }

    // The even-pace tooltip: a few px above the tick, kept inside the bar's width, or centred on a bar narrower than
    // the sentence (the label and the percentage beside it leave room); 240 px fit the sentence on one line.
    Rectangle {
        id: tip
        readonly property real textWidth: Math.min(Math.ceil(tipMetrics.advanceWidth), Math.max(root.width, 240) - 12)
        visible: root.paceTipVisible
        z: 1
        width: textWidth + 12
        height: tipText.implicitHeight + 8
        x: Math.max(Math.min(root.paceX - width / 2, root.width - width), Math.min(0, (root.width - width) / 2))
        y: tick.y - 4 - height
        radius: 4
        color: Palette.opaque(root.pal.bg)
        border.width: 1
        border.color: root.pal.bd

        Text {
            id: tipText
            x: 6; y: 4
            width: tip.textWidth
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            font.pixelSize: 11
            color: root.pal.tx
            style: root.textStyle
            styleColor: root.textStyleColor
            text: root.paceTooltip
        }
    }
}
