// "Reset credits and offers": each item's title and a chip with its expiry, amber when it is about
// to lapse. Follows the mockups' credits(). Pure QtQuick. Every text is plain: a title is the user's
// or the service's words, never markup.
import QtQuick
import "format.js" as Format

Item {
    id: root

    property var items: []
    property var pal
    property real nowMs: Date.now()
    // The dashboard turns the heading off and draws its own, larger one above the list.
    property bool showHeading: true

    // The text shadow FullView gives the Transparent theme on its own background: from 70 % transparency up it puts
    // the shadow's colour in pal.shadow.
    readonly property int textStyle: pal && pal.shadow ? Text.Raised : Text.Normal
    readonly property color textStyleColor: pal && pal.shadow ? pal.shadow : "transparent"

    implicitHeight: col.height
    height: implicitHeight

    function rowAt(i) { return rep.itemAt(i) }
    // "Wed 02 Dec 20:30 · in 3 d 10 h", or "no expiry" for an item that has none.
    function chipOf(it) {
        var e = Format.parseIso(it.expires_at)
        return e === null || !it.expires_text ? "no expiry" : it.expires_text + " · in " + Format.countdown(e - root.nowMs)
    }

    Column {
        id: col
        width: parent.width
        topPadding: 10
        spacing: 7

        Text {
            visible: root.showHeading
            text: "Reset credits and offers"
            textFormat: Text.PlainText
            font.pixelSize: 12
            color: root.pal.mu
            style: root.textStyle
            styleColor: root.textStyleColor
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
                    id: glyph
                    width: 13   // both glyphs are a little narrower, so the titles line up
                    horizontalAlignment: Text.AlignHCenter
                    anchors.verticalCenter: parent.verticalCenter
                    text: modelData.kind === "offer" ? "★" : "↺"
                    textFormat: Text.PlainText
                    font.pixelSize: 13
                    color: modelData.hot ? root.pal.wa : root.pal.mu
                    style: root.textStyle
                    styleColor: root.textStyleColor
                }
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    width: parent.width - glyph.width - chipBox.width - 2 * row.spacing
                    elide: Text.ElideRight
                    text: modelData.title
                    textFormat: Text.PlainText
                    font.pixelSize: 12
                    color: root.pal.tx
                    style: root.textStyle
                    styleColor: root.textStyleColor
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
                        text: root.chipOf(modelData)
                        textFormat: Text.PlainText
                        font.pixelSize: 11
                        color: modelData.hot ? root.pal.wa : root.pal.mu
                        style: root.textStyle
                        styleColor: root.textStyleColor
                    }
                }
            }
        }
    }
}
