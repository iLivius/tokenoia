// A provider's letter on its tint ("C" on Claude's, "X" on Codex's), with an optional amber badge dot
// at the top right for an expiring token.
import QtQuick

Item {
    id: root

    property string letter: ""
    property color tint: "#c4673f"
    property real size: 18
    property bool badge: false

    width: size
    height: size

    Rectangle {
        anchors.fill: parent
        radius: root.size * 0.28
        color: root.tint
        Text {
            anchors.centerIn: parent
            text: root.letter
            textFormat: Text.PlainText
            color: "#ffffff"
            font.pixelSize: Math.round(root.size * 0.6)
            font.weight: Font.DemiBold
        }
    }
    Rectangle {
        visible: root.badge
        readonly property real d: Math.max(6, root.size * 0.38)
        width: d; height: d; radius: d / 2
        x: root.size - d * 0.6
        y: -d * 0.4
        color: "#ffb224"
    }
}
