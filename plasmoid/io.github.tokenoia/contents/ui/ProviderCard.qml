// One provider's block in the popup, in either look, following the mockups' head / blockCock /
// blockBars. "cockpit" puts the glance meters on 104 px dials inside an inset panel; "bars" draws
// every meter as a labelled bar. A provider that is in error, waiting or stale is drawn muted (all
// fills in pal.mu) with its message. Every text is plain, never markup: names, plans, labels and
// messages come from the service. Pure QtQuick, so qmltestrunner loads it. The texts and the muted
// palette come from cardinfo.js, which the GNOME dashboard's card shares.
import QtQuick
import "palette.js" as Palette
import "cardinfo.js" as CardInfo

Item {
    id: root

    property var provider
    property string look: "cockpit"
    property var pal
    property var thresholds: [80, 95]
    property real nowMs: Date.now()

    readonly property bool cockpit: look !== "bars"
    readonly property var meters: (provider && provider.meters) ? provider.meters : []
    readonly property var dialMeters: cockpit ? meters.filter(function (m) { return m.glance }) : []
    readonly property var barMeters: cockpit ? meters.filter(function (m) { return !m.glance }) : meters
    readonly property int dialCount: dialMeters.length
    readonly property int barCount: barMeters.length
    readonly property bool stale: CardInfo.isStale(provider)
    readonly property bool muted: CardInfo.isMuted(provider)
    // Muted cards swap every level colour for the grey, so Dial and Bar need no extra mode.
    readonly property var meterPal: muted ? CardInfo.mutedPalette(pal) : pal
    readonly property string headNote: CardInfo.headNote(provider, root.nowMs)
    readonly property string message: CardInfo.message(provider)
    readonly property real pad: cockpit ? 10 : 0
    // The text shadow FullView gives the Transparent theme on its own background: from 70 % transparency up it puts
    // the shadow's colour in pal.shadow.
    readonly property int textStyle: pal && pal.shadow ? Text.Raised : Text.Normal
    readonly property color textStyleColor: pal && pal.shadow ? pal.shadow : "transparent"

    implicitHeight: box.height
    height: implicitHeight

    function paceOf(m) { return CardInfo.paceOf(m, root.nowMs) }
    // "resets 13:05", "window ended 13:05" once that has passed, or that the provider reported no reset time.
    function resetsOf(m) { return CardInfo.resetsOf(m, root.nowMs) }
    // The time left until the reset, or "" when it has passed or there is no reset time.
    function countdownOf(m) { return CardInfo.countdownOf(m, root.nowMs) }
    function nameOf(m) { return CardInfo.nameOf(provider, m, root.nowMs) }
    function levelOf(m) { return CardInfo.levelOf(m) }
    function glyphTint() { return CardInfo.glyphTint(provider) }
    function dialAt(i) { return dialRep.itemAt(i) ? dialRep.itemAt(i).dial : null }
    function barAt(i) { return barRep.itemAt(i) ? barRep.itemAt(i).bar : null }

    Rectangle {
        id: box
        width: parent.width
        height: body.implicitHeight + 2 * root.pad
        radius: 10
        color: root.cockpit ? root.pal.inset : "transparent"

        Column {
            id: body
            x: root.pad; y: root.pad
            width: parent.width - 2 * root.pad
            spacing: 0

            Row {
                width: parent.width
                spacing: 8
                Glyph {
                    id: glyph
                    anchors.verticalCenter: parent.verticalCenter
                    size: 18
                    letter: root.provider ? root.provider.glyph : ""
                    tint: root.glyphTint()
                }
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: root.provider ? root.provider.name : ""
                    textFormat: Text.PlainText
                    font.pixelSize: 14; font.weight: Font.Medium
                    color: root.pal.tx
                    style: root.textStyle
                    styleColor: root.textStyleColor
                }
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: root.provider ? (root.provider.plan || "") : ""
                    textFormat: Text.PlainText
                    font.pixelSize: 12
                    color: root.pal.mu
                    style: root.textStyle
                    styleColor: root.textStyleColor
                }
                Item {
                    width: Math.max(0, parent.width - x - noteText.width - 8)
                    height: 1
                    // Fills the row so the note sits at the right edge.
                    x: glyph.width + 8
                }
                Text {
                    id: noteText
                    anchors.verticalCenter: parent.verticalCenter
                    text: root.headNote
                    textFormat: Text.PlainText
                    font.pixelSize: 11
                    color: root.pal.mu
                    style: root.textStyle
                    styleColor: root.textStyleColor
                }
            }

            Text {
                visible: root.message !== ""
                width: parent.width
                topPadding: 8
                wrapMode: Text.WordWrap
                text: root.message
                textFormat: Text.PlainText
                font.pixelSize: 12
                color: root.pal.tx
                style: root.textStyle
                styleColor: root.textStyleColor
            }

            // Cockpit: two columns of dials with the reset time and countdown beneath.
            Grid {
                visible: root.dialCount > 0
                width: parent.width
                columns: 2
                columnSpacing: 6
                topPadding: 8
                Repeater {
                    id: dialRep
                    model: root.dialMeters
                    Item {
                        id: cell
                        readonly property alias dial: d
                        width: (body.width - 6) / 2
                        height: col.implicitHeight
                        // Over the next cell while the dial's tooltip, which may overhang, shows.
                        z: d.paceTipVisible ? 1 : 0
                        Column {
                            id: col
                            anchors.horizontalCenter: parent.horizontalCenter
                            spacing: 4
                            Dial {
                                id: d
                                anchors.horizontalCenter: parent.horizontalCenter
                                size: 104
                                face: true; ticks: true
                                label: modelData.short
                                used: modelData.used
                                pace: root.paceOf(modelData)
                                level: root.levelOf(modelData)
                                thresholds: root.thresholds
                                pal: root.meterPal
                                accessibleName: root.nameOf(modelData)
                            }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                text: root.resetsOf(modelData)
                                textFormat: Text.PlainText
                                font.pixelSize: 11
                                color: root.pal.mu
                                style: root.textStyle
                                styleColor: root.textStyleColor
                            }
                            Text {
                                visible: root.countdownOf(modelData) !== ""
                                anchors.horizontalCenter: parent.horizontalCenter
                                text: "in " + root.countdownOf(modelData)
                                textFormat: Text.PlainText
                                font.pixelSize: 12
                                color: root.pal.tx
                                style: root.textStyle
                                styleColor: root.textStyleColor
                            }
                        }
                    }
                }
            }

            // Bars: every meter in the bars look, the non-glance ones in the cockpit.
            Column {
                width: parent.width
                spacing: 0
                Repeater {
                    id: barRep
                    model: root.barMeters
                    Column {
                        id: row
                        readonly property alias bar: b
                        width: body.width
                        Item { width: 1; height: 10 }
                        Item {
                            width: parent.width
                            height: Math.max(lbl.implicitHeight, 14)
                            Text {
                                id: lbl
                                x: 0; width: 56
                                anchors.verticalCenter: parent.verticalCenter
                                text: modelData.label
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                                font.pixelSize: 12
                                color: root.pal.mu
                                style: root.textStyle
                                styleColor: root.textStyleColor
                            }
                            Bar {
                                id: b
                                x: 66; width: parent.width - 66 - 48
                                anchors.verticalCenter: parent.verticalCenter
                                barHeight: root.cockpit ? 5 : 8
                                used: modelData.used
                                pace: root.paceOf(modelData)
                                level: root.levelOf(modelData)
                                pal: root.meterPal
                                accessibleName: root.nameOf(modelData)
                            }
                            Text {
                                width: 38
                                x: parent.width - 38
                                anchors.verticalCenter: parent.verticalCenter
                                horizontalAlignment: Text.AlignRight
                                text: Math.round(modelData.used) + "%"
                                textFormat: Text.PlainText
                                font.pixelSize: root.cockpit ? 12 : 14
                                font.weight: root.cockpit ? Font.Normal : Font.Medium
                                color: (!root.cockpit && root.levelOf(modelData) !== "normal" && !root.muted)
                                       ? Palette.text(root.levelOf(modelData), root.pal) : root.pal.tx
                                style: root.textStyle
                                styleColor: root.textStyleColor
                            }
                        }
                        Text {
                            visible: !root.cockpit
                            x: 66
                            topPadding: 3
                            text: root.resetsOf(modelData)
                                  + (root.countdownOf(modelData) !== "" ? " · in " + root.countdownOf(modelData) : "")
                            textFormat: Text.PlainText
                            font.pixelSize: 11
                            color: root.pal.mu
                            style: root.textStyle
                            styleColor: root.textStyleColor
                        }
                    }
                }
            }

            // Forecasts: a warning line per meter that will hit its limit early.
            Repeater {
                model: root.meters.filter(function (m) { return !!m.forecast_text })
                Row {
                    spacing: 6
                    topPadding: 9
                    Text {
                        text: "⚠"
                        textFormat: Text.PlainText
                        font.pixelSize: 13
                        color: root.muted ? root.pal.mu : Palette.text(root.levelOf(modelData), root.pal)
                        style: root.textStyle
                        styleColor: root.textStyleColor
                    }
                    Text {
                        width: body.width - 20
                        wrapMode: Text.WordWrap
                        text: modelData.label + ": " + modelData.forecast_text
                        textFormat: Text.PlainText
                        font.pixelSize: 12
                        color: root.muted ? root.pal.mu : Palette.text(root.levelOf(modelData), root.pal)
                        style: root.textStyle
                        styleColor: root.textStyleColor
                    }
                }
            }
        }
    }
}
