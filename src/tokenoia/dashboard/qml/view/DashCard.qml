// One provider's card in the dashboard window: the head (glyph, name, plan and the age of the reading), then each meter
// shown at a glance on a 132 px dial (Cockpit) or on a large bar (Bars). Cockpit follows the widget's popup: the dial
// has no needle, so its number reads clearly, and its reset and countdown are beneath; Bars puts the reset and the
// forecast under each bar. In both looks: a thin bar for each other meter (the per-model windows), the provider's extra
// line (Claude's extra usage, Codex's credits), and at the end a warning line for each dial's meter that reaches its
// limit before its reset at this pace: the large bars carry their own, and view.py works out no forecast for a thin
// bar's meter. A provider in error, waiting or stale is drawn muted, every fill in pal.mu, and so is every card while
// the dashboard shows saved data (forceMuted). Every text is plain, never markup: names, plans, labels and messages
// come from the service. Pure QtQuick: the dials, bars and glyph are the widget's own, through ../shared, and the
// texts come from cardinfo.js, as the widget's ProviderCard has them.
// Design: docs/design/2026-11-27-tokenoia-design.md 7.7.3 and 7.7.6.
pragma ComponentBehavior: Bound

import QtQuick
import "../shared"
import "../shared/palette.js" as Palette
import "../shared/cardinfo.js" as CardInfo

Item {
    id: root

    property var provider
    property string look: "cockpit"
    property var pal
    property var thresholds: [80, 95]
    property double nowMs: Date.now()
    // True while the dashboard shows saved data rather than the service's: the card is muted whatever its state.
    property bool forceMuted: false

    readonly property bool cockpit: look !== "bars"
    readonly property var meters: (provider && provider.meters) ? provider.meters : []
    readonly property var glanceMeters: meters.filter(function (m) { return m.glance })
    readonly property var otherMeters: meters.filter(function (m) { return !m.glance })
    readonly property int dialCount: cockpit ? glanceMeters.length : 0
    readonly property int barCount: cockpit ? 0 : glanceMeters.length
    readonly property int rowCount: otherMeters.length
    readonly property bool muted: CardInfo.isMuted(provider) || forceMuted
    // Muted cards swap every level colour for the grey, so Dial and Bar need no extra mode.
    readonly property var meterPal: muted ? CardInfo.mutedPalette(pal) : pal
    readonly property string message: CardInfo.message(provider)
    readonly property string extraText: provider && provider.extra_text ? provider.extra_text : ""
    // The warning lines' meters: those that reach their limit before their reset at this pace, but the large bars'.
    readonly property var forecastMeters: (cockpit ? meters : otherMeters).filter(function (m) {
        return !!m.forecast_text
    })
    // The text shadow the Transparent theme gets from 70 % transparency up, as in the shared files.
    readonly property int textStyle: pal && pal.shadow ? Text.Raised : Text.Normal
    readonly property color textStyleColor: pal && pal.shadow ? pal.shadow : "transparent"

    objectName: "card-" + (provider ? provider.id : "")
    implicitHeight: body.implicitHeight + 24
    height: implicitHeight

    // Test hooks: the Dial or Bar of the i-th glance meter, and the Bar of the i-th other meter.
    function dialAt(i) { return dialRep.itemAt(i) ? dialRep.itemAt(i).dial : null }
    function barAt(i) { return barRep.itemAt(i) ? barRep.itemAt(i).bar : null }
    function rowAt(i) { return rowRep.itemAt(i) ? rowRep.itemAt(i).bar : null }
    // Under a large bar: when it reaches its limit at this pace, or that it lasts until the reset; else nothing.
    function forecastOf(m) { return m.forecast_text ? m.forecast_text : m.lasts ? "Lasts until the reset" : "" }
    function forecastColorOf(m) {
        return m.forecast_text && !root.muted ? Palette.text(CardInfo.levelOf(m), root.pal) : root.pal.mu
    }
    function percentOf(m) { return Math.round(m.used) + "%" }

    Rectangle {
        id: box
        objectName: "box"
        width: parent.width
        height: parent.height   // side by side, both cards are as tall as the taller one
        radius: 10
        color: root.cockpit ? root.pal.cockpitCard : root.pal.card
        border.width: 1
        border.color: root.pal.cardBd

        Column {
            id: body
            x: 12
            y: 12
            width: parent.width - 24

            // The head: the glyph, the name and the plan, and at the right the age of the reading.
            Item {
                width: parent.width
                height: Math.max(glyph.height, nameText.implicitHeight)

                Glyph {
                    id: glyph
                    anchors.verticalCenter: parent.verticalCenter
                    size: 20
                    letter: root.provider ? root.provider.glyph : ""
                    tint: CardInfo.glyphTint(root.provider)
                }
                Text {
                    id: nameText
                    x: glyph.width + 8
                    anchors.verticalCenter: parent.verticalCenter
                    text: root.provider ? root.provider.name : ""
                    textFormat: Text.PlainText
                    font.pixelSize: 15
                    font.weight: Font.Medium
                    color: root.pal.tx
                    style: root.textStyle
                    styleColor: root.textStyleColor
                }
                Text {
                    id: planText
                    x: nameText.x + nameText.width + 8
                    width: Math.max(0, noteText.x - planText.x - 8)
                    anchors.verticalCenter: parent.verticalCenter
                    elide: Text.ElideRight
                    text: root.provider ? (root.provider.plan || "") : ""
                    textFormat: Text.PlainText
                    font.pixelSize: 12
                    color: root.pal.mu
                    style: root.textStyle
                    styleColor: root.textStyleColor
                }
                Text {
                    id: noteText
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    text: CardInfo.headNote(root.provider, root.nowMs)
                    textFormat: Text.PlainText
                    font.pixelSize: 11
                    color: root.pal.mu
                    style: root.textStyle
                    styleColor: root.textStyleColor
                }
            }

            // Why there is no fresh reading: an error, or no reading yet.
            Text {
                visible: root.message !== ""
                width: parent.width
                topPadding: 8
                wrapMode: Text.Wrap
                text: root.message
                textFormat: Text.PlainText
                font.pixelSize: 12
                color: root.pal.mu
                style: root.textStyle
                styleColor: root.textStyleColor
            }

            // Cockpit: the glance meters on dials, two to a row, each with its reset and countdown beneath.
            Grid {
                id: dials
                visible: root.dialCount > 0
                width: parent.width
                topPadding: 10
                columns: Math.max(1, Math.min(2, root.dialCount))
                columnSpacing: 4
                rowSpacing: 10

                Repeater {
                    id: dialRep
                    model: root.cockpit ? root.glanceMeters : []

                    delegate: Item {
                        id: cell
                        required property var modelData
                        readonly property alias dial: d
                        readonly property string countdown: CardInfo.countdownOf(modelData, root.nowMs)

                        width: (dials.width - (dials.columns - 1) * dials.columnSpacing) / dials.columns
                        height: col.implicitHeight
                        // Over the next cell while the dial's tooltip, which may overhang, shows.
                        z: d.paceTipVisible ? 1 : 0

                        Column {
                            id: col
                            width: parent.width
                            spacing: 4

                            Dial {
                                id: d
                                anchors.horizontalCenter: parent.horizontalCenter
                                size: 132
                                face: true
                                ticks: true
                                label: cell.modelData.short
                                used: cell.modelData.used
                                pace: CardInfo.paceOf(cell.modelData, root.nowMs)
                                level: CardInfo.levelOf(cell.modelData)
                                thresholds: root.thresholds
                                pal: root.meterPal
                                accessibleName: CardInfo.nameOf(root.provider, cell.modelData, root.nowMs)
                            }
                            Text {
                                width: parent.width
                                topPadding: 2
                                horizontalAlignment: Text.AlignHCenter
                                wrapMode: Text.Wrap
                                text: CardInfo.resetsOf(cell.modelData, root.nowMs)
                                textFormat: Text.PlainText
                                font.pixelSize: 12
                                color: root.pal.mu
                                style: root.textStyle
                                styleColor: root.textStyleColor
                            }
                            Text {
                                visible: cell.countdown !== ""
                                width: parent.width
                                horizontalAlignment: Text.AlignHCenter
                                text: "in " + cell.countdown
                                textFormat: Text.PlainText
                                font.pixelSize: 14
                                color: root.pal.tx
                                style: root.textStyle
                                styleColor: root.textStyleColor
                            }
                        }
                    }
                }
            }

            // Bars: each glance meter as a large bar, its label and percentage above it, its reset and forecast below.
            Repeater {
                id: barRep
                model: root.cockpit ? [] : root.glanceMeters

                delegate: Column {
                    id: block
                    required property var modelData
                    readonly property alias bar: b
                    readonly property string countdown: CardInfo.countdownOf(modelData, root.nowMs)
                    readonly property string forecast: root.forecastOf(modelData)

                    width: body.width
                    topPadding: 14
                    // Over the next block while the bar's tooltip, which shows above the bar, is up.
                    z: b.paceTipVisible ? 1 : 0

                    Item {
                        width: parent.width
                        height: percentText.implicitHeight

                        Text {
                            width: Math.max(0, percentText.x - 8)
                            anchors.baseline: percentText.baseline
                            elide: Text.ElideRight
                            text: block.modelData.label
                            textFormat: Text.PlainText
                            font.pixelSize: 13
                            color: root.pal.mu
                            style: root.textStyle
                            styleColor: root.textStyleColor
                        }
                        Text {
                            id: percentText
                            anchors.right: parent.right
                            text: root.percentOf(block.modelData)
                            textFormat: Text.PlainText
                            font.pixelSize: 22
                            font.weight: Font.Medium
                            color: Palette.text(CardInfo.levelOf(block.modelData), root.meterPal)
                            style: root.textStyle
                            styleColor: root.textStyleColor
                        }
                    }
                    Item { width: 1; height: 6 }
                    Bar {
                        id: b
                        width: parent.width
                        barHeight: 10
                        used: block.modelData.used
                        pace: CardInfo.paceOf(block.modelData, root.nowMs)
                        level: CardInfo.levelOf(block.modelData)
                        pal: root.meterPal
                        accessibleName: CardInfo.nameOf(root.provider, block.modelData, root.nowMs)
                    }
                    Item { width: 1; height: 7 }
                    // The reset on the left and the forecast on the right; the forecast goes below when both don't fit.
                    Item {
                        id: under
                        readonly property bool oneLine: block.forecast === ""
                                                        || resetText.implicitWidth + 8 + forecastText.implicitWidth
                                                           <= under.width
                        width: parent.width
                        height: block.forecast === "" ? resetText.height
                                : under.oneLine ? Math.max(resetText.height, forecastText.height)
                                : resetText.height + forecastText.height

                        Text {
                            id: resetText
                            width: parent.width
                            wrapMode: Text.Wrap
                            text: CardInfo.resetsOf(block.modelData, root.nowMs)
                                  + (block.countdown !== "" ? " · in " + block.countdown : "")
                            textFormat: Text.PlainText
                            font.pixelSize: 11
                            color: root.pal.mu
                            style: root.textStyle
                            styleColor: root.textStyleColor
                        }
                        Text {
                            id: forecastText
                            visible: block.forecast !== ""
                            anchors.right: parent.right
                            y: under.oneLine ? 0 : resetText.height
                            width: Math.min(implicitWidth, parent.width)
                            horizontalAlignment: Text.AlignRight
                            wrapMode: Text.Wrap
                            text: block.forecast
                            textFormat: Text.PlainText
                            font.pixelSize: 11
                            color: root.forecastColorOf(block.modelData)
                            style: root.textStyle
                            styleColor: root.textStyleColor
                        }
                    }
                }
            }

            // In both looks: the meters not shown at a glance, such as a model's weekly window, as thin bars.
            Column {
                visible: root.rowCount > 0
                width: parent.width
                topPadding: 12
                spacing: 12

                Repeater {
                    id: rowRep
                    model: root.otherMeters

                    // Three columns, as the mockup's grid: a 96 px label, the bar, and a 36 px percentage, 10 px apart.
                    delegate: Item {
                        id: row
                        required property var modelData
                        readonly property alias bar: rb

                        width: body.width
                        height: Math.max(rowLabel.implicitHeight, rowPercent.implicitHeight)
                        // Over the next row while the bar's tooltip, which shows above the bar, is up.
                        z: rb.paceTipVisible ? 1 : 0

                        Text {
                            id: rowLabel
                            width: 96
                            anchors.verticalCenter: parent.verticalCenter
                            elide: Text.ElideMiddle   // the end tells a model's 5-hour and weekly windows apart
                            text: row.modelData.label
                            textFormat: Text.PlainText
                            font.pixelSize: 12
                            color: root.pal.mu
                            style: root.textStyle
                            styleColor: root.textStyleColor
                        }
                        Bar {
                            id: rb
                            x: 106
                            width: Math.max(0, parent.width - 96 - 36 - 20)
                            anchors.verticalCenter: parent.verticalCenter
                            barHeight: 5
                            used: row.modelData.used
                            pace: CardInfo.paceOf(row.modelData, root.nowMs)
                            level: CardInfo.levelOf(row.modelData)
                            pal: root.meterPal
                            accessibleName: CardInfo.nameOf(root.provider, row.modelData, root.nowMs)
                        }
                        Text {
                            id: rowPercent
                            x: parent.width - 36
                            width: 36
                            anchors.verticalCenter: parent.verticalCenter
                            horizontalAlignment: Text.AlignRight
                            text: root.percentOf(row.modelData)
                            textFormat: Text.PlainText
                            font.pixelSize: 12
                            color: root.pal.tx
                            style: root.textStyle
                            styleColor: root.textStyleColor
                        }
                    }
                }
            }

            // Claude's extra usage, or Codex's reset credits.
            Text {
                visible: root.extraText !== ""
                width: parent.width
                topPadding: 12
                wrapMode: Text.Wrap
                text: root.extraText
                textFormat: Text.PlainText
                font.pixelSize: 11
                color: root.pal.mu
                style: root.textStyle
                styleColor: root.textStyleColor
            }

            // A warning line for each meter that reaches its limit before its reset at this pace, in its level's
            // colour, as the widget's popup has it.
            Repeater {
                model: root.forecastMeters

                delegate: Item {
                    id: warning
                    required property var modelData
                    readonly property color colour: root.muted ? root.pal.mu
                                                    : Palette.text(CardInfo.levelOf(modelData), root.pal)

                    width: body.width
                    height: warningText.implicitHeight + 12

                    Text {
                        id: warningSign
                        y: 12
                        text: "⚠"
                        textFormat: Text.PlainText
                        font.pixelSize: 13
                        color: warning.colour
                        style: root.textStyle
                        styleColor: root.textStyleColor
                    }
                    Text {
                        id: warningText
                        x: warningSign.width + 6
                        y: 12
                        width: Math.max(0, parent.width - x)
                        wrapMode: Text.Wrap
                        text: warning.modelData.label + ": " + warning.modelData.forecast_text
                        textFormat: Text.PlainText
                        font.pixelSize: 13
                        color: warning.colour
                        style: root.textStyle
                        styleColor: root.textStyleColor
                    }
                }
            }
        }
    }
}
