// "Reset credits and offers": each item's title and a chip with its expiry, amber when it is about
// to lapse. Follows the mockups' credits(). Pure QtQuick.
import QtQuick
import "format.js" as Format

Item {
    id: root

    property var items: []
    property var pal
    property real nowMs: Date.now()

    implicitHeight: col.height
    height: implicitHeight

    function rowAt(i) { return rep.itemAt(i) }
    function countdownOf(it) {
        var e = Format.parseIso(it.expires_at)
        return e === null ? "" : Format.countdown(e - root.nowMs)
    }

    Column {
        id: col
        width: parent.width
        topPadding: 10
        spacing: 7

        Text {
            text: "Reset credits and offers"
            font.pixelSize: 12
            color: root.pal.mu
        }
        Repeater {
            id: rep
            model: root.items
            Row {
                id: row
                readonly property alias chip: chipBox
                readonly property color chipColor: chipBox.color
                width: col.width
                spacing: 8
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: modelData.kind === "offer" ? "★" : "↺"
                    font.pixelSize: 13
                    color: modelData.hot ? root.pal.wa : root.pal.mu
                }
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    width: parent.width - 21 - chipBox.width - 16
                    elide: Text.ElideRight
                    text: modelData.title
                    font.pixelSize: 12
                    color: root.pal.tx
                }
                Rectangle {
                    id: chipBox
                    anchors.verticalCenter: parent.verticalCenter
                    width: chipText.implicitWidth + 16
                    height: chipText.implicitHeight + 4
                    radius: height / 2
                    color: modelData.hot ? root.pal.hot : root.pal.bg2
                    Text {
                        id: chipText
                        anchors.centerIn: parent
                        text: modelData.expires_text + " · in " + root.countdownOf(modelData)
                        font.pixelSize: 11
                        color: modelData.hot ? root.pal.wa : root.pal.mu
                    }
                }
            }
        }
    }
}
