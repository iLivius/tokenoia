// Everything inside the dashboard window, following mockups/dashboard.html without its history chart and reset
// timeline: the header with the providers' letters, the headline, Refresh and ⋮; the service's status, as lines under
// the header; a card per provider, one under the other as in the widget's popup, or two side by side in a wide window;
// the reset credits and offers; the even-pace legend; and the age of the data, with the note or the refresh holds on
// the right. In a wide window all of it stays a centred column, at most 600 px wide, or 960 px with two columns. While
// the service is down it shows the data saved last, muted, under the banner. Every text is plain: the document's texts
// come from the service. Pure QtQuick: the window around it (Dashboard.qml) adds the menus and the scrolling, which
// need Qt Quick Controls.
// Design: docs/design/2026-11-27-tokenoia-design.md 7.7.3 and 7.7.6.
pragma ComponentBehavior: Bound

import QtQuick
import "../shared"
import "../shared/palette.js" as Palette
import "../shared/format.js" as Format

Item {
    id: root

    // The state document (null until there is one) and where it came from: the service, or the saved state.
    property var doc: null
    property bool fromService: false
    // "up", "starting" or "down"; loading is true only until the first answer.
    property string serviceState: "down"
    property bool loading: true
    property string errorText: ""
    // The footer's short-lived note, such as "Tokenoia isn't running." after a Refresh.
    property string note: ""
    // The providers that refused a refresh: [{provider, name, untilMs}].
    property var holds: []
    property bool refreshing: false
    property string look: "cockpit"
    property var pal
    property double nowMs: Date.now()

    signal refreshRequested()
    signal menuRequested()
    // A right click, at x and y in this view.
    signal contextMenuRequested(real x, real y)

    // The header's ⋮ button, which the window's menu opens under.
    readonly property Item menuButton: header.menuButton
    readonly property var view: doc && doc.view ? doc.view : null
    readonly property var providers: view && view.providers ? view.providers : []
    readonly property var items: view && view.items ? view.items : []
    // Two columns when two cards of at least 420 px fit side by side, 12 px apart, inside the 14 px padding: below that
    // a card's two dials would crowd each other and their texts would wrap, as the widget's popup never lets them.
    readonly property int columns: providers.length >= 2 && width - 28 >= 852 ? 2 : 1
    // The width of everything inside the 14 px padding, so the cards don't stretch across a wide window.
    readonly property real contentWidth: Math.max(0, Math.min(width - 28, columns === 2 ? 960 : 600))
    readonly property int cardCount: cardRep.count
    // The line under the header: the banner while the service is down, or that it is starting. Nothing while an
    // error shows instead, or before the first answer.
    readonly property string statusText: loading ? ""
                                         : serviceState === "down"
                                           ? "Tokenoia isn't running. Start it with: systemctl --user start tokenoia"
                                         : serviceState === "starting" && errorText === "" ? "Tokenoia is starting…"
                                         : ""
    // Under the banner, when there is nothing saved to show either.
    readonly property string noDataText: !loading && !doc && serviceState === "down"
                                         ? "Tokenoia isn't running and has no saved data." : ""
    // The status lines, in order: the banner or "starting", the error, and "no saved data".
    readonly property var statusLines: {
        const lines = []
        if (statusText !== "")
            lines.push({text: statusText, color: serviceState === "down" ? pal.tx : pal.mu})
        if (errorText !== "")
            lines.push({text: errorText, color: Palette.text("critical", pal)})
        if (noDataText !== "")
            lines.push({text: noDataText, color: pal.mu})
        return lines
    }
    readonly property string updatedText: {
        const t = doc ? Format.parseIso(doc.generated_at) : null
        return t === null ? "" : "Updated " + Format.ago(nowMs - t)
    }
    // The note, else each refresh hold that hasn't run out.
    readonly property string footerRight: note !== "" ? note
                                          : holds.filter(h => h.untilMs > nowMs)
                                                 .map(h => h.name + ": refresh possible in "
                                                           + Format.countdown(h.untilMs - nowMs))
                                                 .join(" · ")
    // The text shadow the Transparent theme gets from 70 % transparency up, as in the shared files.
    readonly property int textStyle: pal && pal.shadow ? Text.Raised : Text.Normal
    readonly property color textStyleColor: pal && pal.shadow ? pal.shadow : "transparent"

    implicitHeight: content.implicitHeight + 28

    // Test hook: the i-th provider's card.
    function cardAt(i) { return cardRep.itemAt(i) }

    TapHandler {
        acceptedButtons: Qt.RightButton
        onTapped: (point, button) => root.contextMenuRequested(point.position.x, point.position.y)
    }

    Column {
        id: content
        x: Math.round((root.width - root.contentWidth) / 2)
        y: 14
        width: root.contentWidth

        DashHeader {
            id: header
            width: parent.width
            headline: root.view ? root.view.headline : null
            providers: root.providers
            muted: !root.fromService
            refreshing: root.refreshing
            loading: root.loading
            pal: root.pal
            onRefreshRequested: root.refreshRequested()
            onMenuRequested: root.menuRequested()
        }

        Column {
            id: statuses
            visible: root.statusLines.length > 0
            width: parent.width
            topPadding: 10
            spacing: 8

            Repeater {
                model: root.statusLines

                delegate: Rectangle {
                    id: line
                    required property var modelData
                    width: statuses.width
                    height: lineText.implicitHeight + 16
                    radius: 6
                    color: root.pal.bg2

                    Text {
                        id: lineText
                        x: 10
                        y: 8
                        width: parent.width - 20
                        wrapMode: Text.Wrap
                        text: line.modelData.text
                        textFormat: Text.PlainText
                        font.pixelSize: 12
                        color: line.modelData.color
                        style: root.textStyle
                        styleColor: root.textStyleColor
                    }
                }
            }
        }

        Grid {
            id: cards
            readonly property real cardWidth: (cards.width - (cards.columns - 1) * cards.columnSpacing) / cards.columns
            // Side by side, both cards are as tall as the taller one, as in the mockup's grid.
            readonly property real leastHeight: {
                let tallest = 0
                for (let i = 0; columns === 2 && i < cardRep.count; i++)
                    tallest = Math.max(tallest, cardRep.itemAt(i) ? cardRep.itemAt(i).implicitHeight : 0)
                return tallest
            }
            visible: root.providers.length > 0
            width: parent.width
            topPadding: 14
            columns: root.columns
            columnSpacing: 12
            rowSpacing: 12

            Repeater {
                id: cardRep
                model: root.providers

                delegate: DashCard {
                    required property var modelData
                    width: cards.cardWidth
                    height: Math.max(implicitHeight, cards.leastHeight)
                    provider: modelData
                    look: root.look
                    pal: root.pal
                    thresholds: root.view && root.view.thresholds ? root.view.thresholds : [80, 95]
                    nowMs: root.nowMs
                    forceMuted: !root.fromService
                }
            }
        }

        // The reset credits and offers, read-only, in a box styled as the cards.
        Item {
            id: itemsBox
            visible: root.items.length > 0
            width: parent.width
            height: itemsCard.height + 12

            Rectangle {
                id: itemsCard
                y: 12
                width: parent.width
                height: itemsColumn.implicitHeight + 24
                radius: 10
                color: root.look !== "bars" ? root.pal.cockpitCard : root.pal.card
                border.width: 1
                border.color: root.pal.cardBd

                Column {
                    id: itemsColumn
                    x: 12
                    y: 12
                    width: parent.width - 24

                    Text {
                        text: "Reset credits and offers"
                        textFormat: Text.PlainText
                        font.pixelSize: 14
                        font.weight: Font.Medium
                        color: root.pal.tx
                        style: root.textStyle
                        styleColor: root.textStyleColor
                    }
                    ItemsList {
                        width: parent.width
                        showHeading: false
                        items: root.items
                        pal: root.pal
                        nowMs: root.nowMs
                    }
                }
            }
        }

        Legend {
            visible: root.providers.length > 0
            width: parent.width
            look: root.look
            pal: root.pal
        }

        // The age of the data, and on the right the note or the refresh holds.
        Item {
            visible: root.updatedText !== "" || root.footerRight !== ""
            width: parent.width
            implicitHeight: 12 + Math.max(updated.implicitHeight, footerNote.implicitHeight)

            Text {
                id: updated
                y: 12
                text: root.updatedText
                textFormat: Text.PlainText
                font.pixelSize: 11
                color: root.pal.mu
                style: root.textStyle
                styleColor: root.textStyleColor
            }
            Text {
                id: footerNote
                y: 12
                anchors.right: parent.right
                width: Math.min(implicitWidth, Math.max(0, parent.width - updated.implicitWidth - 12))
                horizontalAlignment: Text.AlignRight
                wrapMode: Text.Wrap
                text: root.footerRight
                textFormat: Text.PlainText
                font.pixelSize: 11
                color: root.pal.mu
                style: root.textStyle
                styleColor: root.textStyleColor
            }
        }
    }
}
