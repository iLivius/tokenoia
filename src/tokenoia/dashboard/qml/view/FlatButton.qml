// A flat button for the dashboard's header, after mockups/dashboard.html's Refresh and ⋮: a 28 px high outline with
// rounded corners, filled while the pointer is over it, holding a 14 px icon ("refresh", "dots" or none) and its text.
// It takes focus on Tab and shows a ring while it has it, clicks on Return, Enter and Space as on a tap, and tells
// assistive tools it is a button that can be pressed. Pure QtQuick + Shapes, so the QML tests load it with their own
// Qt packages, which hold no Qt Quick Controls. Design: docs/design/2026-11-27-tokenoia-design.md 7.7.3.
import QtQuick
import QtQuick.Shapes

Item {
    id: root

    property string text: ""
    // "refresh", "dots" or "".
    property string icon: ""
    property var pal
    property string accessibleName: text

    signal clicked()

    readonly property bool hovered: hover.hovered
    readonly property color contentColor: enabled ? pal.tx : pal.mu
    // The text shadow the Transparent theme gets from 70 % transparency up, as in the shared files.
    readonly property int textStyle: pal && pal.shadow ? Text.Raised : Text.Normal
    readonly property color textStyleColor: pal && pal.shadow ? pal.shadow : "transparent"

    implicitHeight: 28
    // Square with only an icon; else 10 px of padding on each side.
    implicitWidth: text === "" ? 28 : content.implicitWidth + 20
    activeFocusOnTab: true

    Accessible.role: Accessible.Button
    Accessible.name: root.accessibleName
    Accessible.focusable: true
    Accessible.onPressAction: root.activate()

    Keys.onReturnPressed: root.activate()
    Keys.onEnterPressed: root.activate()
    Keys.onSpacePressed: root.activate()

    // A disabled button doesn't click, however it is reached.
    function activate() {
        if (root.enabled)
            root.clicked()
    }

    Rectangle {
        anchors.fill: parent
        radius: 6
        // Qt 6 still sends hover to a disabled item, so the fill asks for both.
        color: root.enabled && hover.hovered ? root.pal.bg2 : "transparent"
        border.width: 1
        border.color: root.pal.bd
    }

    // The focus ring.
    Rectangle {
        visible: root.activeFocus
        anchors.fill: parent
        radius: 6
        color: "transparent"
        border.width: 2
        border.color: root.pal.ok
    }

    Row {
        id: content
        anchors.centerIn: parent
        spacing: 6

        Item {
            visible: root.icon !== ""
            anchors.verticalCenter: parent.verticalCenter
            width: 14
            height: 14

            // An arc most of the way round, clockwise from the top right, and an arrowhead at its end pointing on.
            Shape {
                id: arrow
                // The arc's centre and radius, and the angle where it ends, in radians clockwise from 3 o'clock.
                readonly property real cx: 7
                readonly property real cy: 7.5
                readonly property real r: 4.8
                readonly property real a: 255 * Math.PI / 180
                // Where the arc ends, the way on from there, and the way out from the centre.
                readonly property real ex: cx + Math.cos(a) * r
                readonly property real ey: cy + Math.sin(a) * r
                readonly property real tx: -Math.sin(a)
                readonly property real ty: Math.cos(a)
                readonly property real nx: Math.cos(a)
                readonly property real ny: Math.sin(a)

                visible: root.icon === "refresh"
                anchors.fill: parent
                preferredRendererType: Shape.CurveRenderer

                ShapePath {
                    strokeColor: root.contentColor
                    strokeWidth: 1.6
                    fillColor: "transparent"
                    capStyle: ShapePath.RoundCap
                    PathAngleArc {
                        centerX: arrow.cx; centerY: arrow.cy; radiusX: arrow.r; radiusY: arrow.r
                        startAngle: -45; sweepAngle: 300
                    }
                }
                ShapePath {
                    strokeColor: "transparent"
                    fillColor: root.contentColor
                    startX: arrow.ex + arrow.tx * 3; startY: arrow.ey + arrow.ty * 3
                    PathLine { x: arrow.ex + arrow.nx * 2.6; y: arrow.ey + arrow.ny * 2.6 }
                    PathLine { x: arrow.ex - arrow.nx * 2.6; y: arrow.ey - arrow.ny * 2.6 }
                    PathLine { x: arrow.ex + arrow.tx * 3; y: arrow.ey + arrow.ty * 3 }
                }
            }

            // Three dots, one above the other.
            Column {
                visible: root.icon === "dots"
                anchors.centerIn: parent
                spacing: 2
                Rectangle { width: 3; height: 3; radius: 1.5; color: root.contentColor }
                Rectangle { width: 3; height: 3; radius: 1.5; color: root.contentColor }
                Rectangle { width: 3; height: 3; radius: 1.5; color: root.contentColor }
            }
        }

        Text {
            visible: root.text !== ""
            anchors.verticalCenter: parent.verticalCenter
            text: root.text
            textFormat: Text.PlainText
            font.pixelSize: 12
            color: root.contentColor
            style: root.textStyle
            styleColor: root.textStyleColor
        }
    }

    HoverHandler { id: hover }
    TapHandler {
        enabled: root.enabled
        onTapped: root.activate()
    }
}
