// The top of the dashboard window, following mockups/dashboard.html: the providers' letters and the view's headline,
// with its detail beneath, and at the right the Refresh and ⋮ buttons. Qt draws the window's own title bar, so the
// letters the mockup puts there sit here, before the headline. While the data is saved rather than live the headline
// is grey. Every text is plain: the headline comes from the service. Pure QtQuick.
pragma ComponentBehavior: Bound

import QtQuick
import "../shared"
import "../shared/palette.js" as Palette
import "../shared/cardinfo.js" as CardInfo

Item {
    id: root

    // The view's headline, {text, detail, level}, or null.
    property var headline: null
    property var providers: []
    property bool muted: false
    property bool refreshing: false
    property bool loading: false
    property var pal

    signal refreshRequested()
    signal menuRequested()

    // The ⋮ button, which the window's menu opens under.
    readonly property Item menuButton: dots
    readonly property string headlineText: headline && headline.text ? headline.text : ""
    readonly property string detailText: headline && headline.detail ? headline.detail : ""
    readonly property string level: headline && headline.level ? headline.level : "normal"
    // The height of the headline's first line, so the letters sit level with it; the buttons' height without one.
    readonly property real firstLine: headlineText !== "" && title.lineCount > 0
                                      ? title.implicitHeight / title.lineCount : 28
    // The text shadow the Transparent theme gets from 70 % transparency up, as in the shared files.
    readonly property int textStyle: pal && pal.shadow ? Text.Raised : Text.Normal
    readonly property color textStyleColor: pal && pal.shadow ? pal.shadow : "transparent"

    implicitHeight: Math.max(buttons.height, texts.implicitHeight)

    Row {
        id: letters
        visible: root.providers.length > 0
        y: Math.max(0, Math.round((root.firstLine - 14) / 2))
        spacing: 2

        Repeater {
            model: root.providers

            delegate: Glyph {
                required property var modelData
                size: 14
                letter: modelData.glyph || ""
                tint: CardInfo.glyphTint(modelData)
            }
        }
    }

    Column {
        id: texts
        x: root.providers.length > 0 ? letters.width + 10 : 0
        width: Math.max(0, buttons.x - 10 - texts.x)

        Text {
            id: title
            visible: root.headlineText !== ""
            width: parent.width
            wrapMode: Text.Wrap
            text: root.headlineText
            textFormat: Text.PlainText
            font.pixelSize: 15
            font.weight: Font.Medium
            color: root.muted ? root.pal.mu : Palette.text(root.level, root.pal)
            style: root.textStyle
            styleColor: root.textStyleColor
        }
        Text {
            visible: root.detailText !== ""
            width: parent.width
            topPadding: 3
            wrapMode: Text.Wrap
            text: root.detailText
            textFormat: Text.PlainText
            font.pixelSize: 12
            color: root.pal.mu
            style: root.textStyle
            styleColor: root.textStyleColor
        }
        // Before the first document.
        Text {
            visible: root.loading && root.headlineText === ""
            width: parent.width
            topPadding: 6
            text: "Reading Tokenoia…"
            textFormat: Text.PlainText
            font.pixelSize: 12
            color: root.pal.mu
            style: root.textStyle
            styleColor: root.textStyleColor
        }
    }

    Row {
        id: buttons
        anchors.right: parent.right
        spacing: 10

        FlatButton {
            text: root.refreshing ? "Refreshing…" : "Refresh"
            icon: "refresh"
            enabled: !root.refreshing
            pal: root.pal
            onClicked: root.refreshRequested()
        }
        FlatButton {
            id: dots
            icon: "dots"
            accessibleName: "Look, theme and transparency"
            pal: root.pal
            onClicked: root.menuRequested()
        }
    }
}
