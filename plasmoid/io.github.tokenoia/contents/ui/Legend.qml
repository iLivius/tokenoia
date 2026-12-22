// The even-pace legend line: the mark for the current look (a triangle on the dials, a tick on the
// bars) and the sentence that explains it. Follows the mockups' legend(). Pure QtQuick + Shapes.
import QtQuick
import QtQuick.Shapes

Item {
    id: root

    property string look: "cockpit"
    property var pal
    readonly property string sentence: "Even pace: how much of the window has passed. Past this mark, you'll run out before the reset."
    // The text shadow FullView gives the Transparent theme on its own background: from 70 % transparency up it puts
    // the shadow's colour in pal.shadow.
    readonly property int textStyle: pal && pal.shadow ? Text.Raised : Text.Normal
    readonly property color textStyleColor: pal && pal.shadow ? pal.shadow : "transparent"

    implicitHeight: row.height + 12
    height: implicitHeight

    TextMetrics {
        id: whole
        font: words.font
        text: root.sentence
    }

    Row {
        id: row
        y: 12
        width: parent.width
        spacing: 7

        Item {
            width: root.look === "bars" ? 2 : 10
            height: 12
            anchors.verticalCenter: parent.verticalCenter
            Rectangle {
                visible: root.look === "bars"
                anchors.fill: parent
                radius: 1
                color: root.pal.pace
            }
            Shape {
                visible: root.look !== "bars"
                anchors.verticalCenter: parent.verticalCenter
                width: 10; height: 9
                preferredRendererType: Shape.CurveRenderer
                ShapePath {
                    fillColor: root.pal.pace
                    strokeColor: "transparent"
                    startX: 5; startY: 9
                    PathLine { x: 0; y: 0 }
                    PathLine { x: 10; y: 0 }
                    PathLine { x: 5; y: 9 }
                }
            }
        }
        Text {
            id: words
            width: parent.width - 10 - 7
            wrapMode: Text.WordWrap
            // Where the two sentences don't fit on one line, each takes its own, rather than leave a last word alone.
            text: whole.advanceWidth > width ? root.sentence.replace(". ", ".\n") : root.sentence
            textFormat: Text.PlainText
            font.pixelSize: 11
            color: root.pal.mu
            style: root.textStyle
            styleColor: root.textStyleColor
        }
    }
}
