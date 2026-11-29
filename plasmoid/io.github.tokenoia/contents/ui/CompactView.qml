// The panel view, following the mockups' compact(): per provider its glyph, then a 30 px mini dial per glance meter
// (Cockpit) or a 34 px bar with its percentage (Bars). The providers sit in a row, or stack in a vertical panel.
// It always takes the panel's own colours, whatever the Theme setting: Light or Dark text on a panel of the other
// kind would be unreadable (design 6.4). It has no timer of its own; the pace marks move with main.qml's clock. The
// marks show no tooltip of their own here: Plasma shows the widget's tooltip, and one drawn inside the panel would be
// cut off at its edge. A click opens or closes the popup through main.qml, which knows which popup the theme takes.
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.plasmoid
import "palette.js" as Palette
import "format.js" as Format

MouseArea {
    id: root

    property var view: null
    property string look: "cockpit"
    property bool vertical: false
    property real nowMs: Date.now()
    // Whether the widget's popup is open: Plasma's, or Tokenoia's own in the Transparent theme.
    property bool popupOpen: false

    // A click: open the popup (open is true) or close the open one.
    signal popupRequested(bool open)

    readonly property var providers: view && view.providers ? view.providers : []
    readonly property var items: view && view.items ? view.items : []
    readonly property bool cockpit: look !== "bars"
    readonly property bool panelIsDark: Kirigami.ColorUtils.brightnessForColor(Kirigami.Theme.backgroundColor)
                                        === Kirigami.ColorUtils.Dark
    readonly property var pal: Palette.resolve("system", panelIsDark, 0)
    // A stale meter (the last good reading of a provider in error) is all grey, its digits included.
    readonly property var stalePal: {
        const p = Object.assign({}, pal)
        p.ok = p.wa = p.waf = p.cr = p.crf = p.tx = pal.mu
        return p
    }
    readonly property real contentWidth: providers.length > 0 ? grid.implicitWidth : placeholder.width
    readonly property real contentHeight: providers.length > 0 ? grid.implicitHeight : placeholder.height
    // Read at press time: a press outside the open popup closes it before the click lands.
    property bool wasOpen: false

    // The panel sizes the widget along its length from these; across, the widget takes the panel's thickness.
    Layout.minimumWidth: vertical ? -1 : contentWidth
    Layout.preferredWidth: vertical ? -1 : contentWidth
    Layout.minimumHeight: vertical ? contentHeight : -1
    Layout.preferredHeight: vertical ? contentHeight : -1

    Accessible.role: Accessible.Button
    Accessible.name: "Tokenoia"
    Accessible.description: view && view.summary ? view.summary.join(", ") : ""

    onPressed: wasOpen = popupOpen
    onClicked: popupRequested(!wasOpen)

    function paceOf(m) { return Format.pace(Format.parseIso(m.starts_at), Format.parseIso(m.resets_at), root.nowMs) }
    function levelOf(m) { return m.level || "normal" }
    function palOf(m) { return m.stale ? root.stalePal : root.pal }

    // Before the first document there is nothing to draw; the icon keeps the widget there to click, so the popup can
    // say what is wrong.
    Kirigami.Icon {
        id: placeholder
        visible: root.providers.length === 0
        anchors.centerIn: parent
        width: Kirigami.Units.iconSizes.smallMedium
        height: width
        source: Plasmoid.icon
    }

    Grid {
        id: grid
        visible: root.providers.length > 0
        anchors.centerIn: parent
        columns: root.vertical ? 1 : Math.max(1, root.providers.length)
        spacing: 12

        Repeater {
            model: root.providers

            delegate: Grid {
                id: block

                required property var modelData
                readonly property var glance: (modelData.meters || []).filter(function (m) { return m.glance })

                columns: root.vertical ? 1 : 2
                columnSpacing: root.cockpit ? 7 : 6
                rowSpacing: 4
                horizontalItemAlignment: Grid.AlignHCenter
                verticalItemAlignment: Grid.AlignVCenter

                Glyph {
                    letter: block.modelData.glyph
                    tint: block.modelData.glyph === "X" ? "#2f8a73" : "#c4673f"
                    badge: root.items.some(function (i) { return i.provider === block.modelData.id && i.hot })
                }

                // Waiting for its first reading, or in error with nothing saved: no meter to draw.
                Text {
                    visible: block.glance.length === 0
                    text: "–"
                    textFormat: Text.PlainText
                    font.pixelSize: 12
                    color: root.pal.mu
                }

                Grid {
                    visible: root.cockpit && block.glance.length > 0
                    columns: root.vertical ? 1 : Math.max(1, block.glance.length)
                    spacing: 2

                    Repeater {
                        model: root.cockpit ? block.glance : []

                        delegate: Dial {
                            required property var modelData

                            size: 30
                            mini: true
                            used: modelData.used
                            pace: root.paceOf(modelData)
                            level: root.levelOf(modelData)
                            pal: root.palOf(modelData)
                            accessibleName: modelData.row_text
                            paceTipEnabled: false
                        }
                    }
                }

                // The percentage sits beside each bar, or under it in a vertical panel, where the row won't fit.
                Column {
                    visible: !root.cockpit && block.glance.length > 0
                    spacing: root.vertical ? 6 : 7

                    Repeater {
                        model: root.cockpit ? [] : block.glance

                        delegate: Grid {
                            id: cell

                            required property var modelData

                            columns: root.vertical ? 1 : 2
                            columnSpacing: 5
                            rowSpacing: 3
                            horizontalItemAlignment: Grid.AlignHCenter
                            verticalItemAlignment: Grid.AlignVCenter

                            Bar {
                                width: 34
                                barHeight: 4
                                used: cell.modelData.used
                                pace: root.paceOf(cell.modelData)
                                level: root.levelOf(cell.modelData)
                                pal: root.palOf(cell.modelData)
                                accessibleName: cell.modelData.row_text
                                paceTipEnabled: false
                            }
                            Text {
                                text: Math.round(cell.modelData.used) + "%"
                                textFormat: Text.PlainText
                                font.pixelSize: 11
                                lineHeight: 11
                                lineHeightMode: Text.FixedHeight
                                color: Palette.text(root.levelOf(cell.modelData), root.palOf(cell.modelData))
                            }
                        }
                    }
                }
            }
        }
    }
}
