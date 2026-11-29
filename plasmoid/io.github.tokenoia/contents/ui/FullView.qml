// The popup, following the mockups' popup(), and the whole widget on the desktop: "Tokenoia" with Refresh and ⋮, a
// ProviderCard per provider in the chosen look, the credits and offers, the even-pace legend and the age of the data.
// In the panel popup it paints the chosen theme over Plasma's own popup; on the desktop it draws its own rounded
// background, which can go fully transparent. Spec: docs/superpowers/specs/2026-11-29-tokenoia-phase2-glance-design.md
// 8.3 and 8.4.
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents
import "palette.js" as Palette
import "format.js" as Format

Item {
    id: root

    // From the bridge: the state document (null until one arrives) and what to tell the user about the service.
    property var doc: null
    property bool fromService: false
    property string errorText: ""
    property string refreshNote: ""
    // From the widget's settings.
    property string look: "cockpit"
    property string theme: "system"
    property int transparency: 40
    // True on the desktop, where this view is the whole widget.
    property bool desktop: false
    property real nowMs: Date.now()

    signal refreshRequested()
    // The ⋮ button asks for the look, theme and transparency menu, to open at `anchor`.
    signal menuRequested(Item anchor)

    readonly property var view: doc && doc.view ? doc.view : null
    readonly property var providers: view && view.providers ? view.providers : []
    readonly property var items: view && view.items ? view.items : []
    readonly property bool systemIsDark: Kirigami.ColorUtils.brightnessForColor(Kirigami.Theme.backgroundColor)
                                         === Kirigami.ColorUtils.Dark
    // From 70 % transparency up, the desktop's white text gets a soft shadow so it stays readable on the wallpaper.
    readonly property bool shadowed: desktop && theme === "transparent" && transparency >= 70
    readonly property string shadowColor: "#99000000"
    readonly property int textStyle: shadowed ? Text.Raised : Text.Normal
    // The cards, the list and the legend raise their text when the palette carries a shadow colour.
    readonly property var pal: {
        const p = Palette.resolve(theme, systemIsDark, transparency)
        if (shadowed)
            p.shadow = shadowColor
        return p
    }
    readonly property string updatedText: {
        const t = doc ? Format.parseIso(doc.generated_at) : null
        return t === null ? "" : "Updated " + Format.ago(nowMs - t)
    }
    readonly property int padX: 14
    readonly property int padY: 12

    Layout.preferredWidth: 386
    // Still room for a cockpit card's two 104 px dials side by side.
    Layout.minimumWidth: 280
    Layout.preferredHeight: content.implicitHeight + 2 * padY
    Layout.minimumHeight: Layout.preferredHeight

    Rectangle {
        anchors.fill: parent
        radius: root.desktop ? 12 : 10
        // In the popup, the Transparent theme's tint keeps at least 45 % opacity over Plasma's own background.
        color: !root.desktop && root.theme === "transparent" ? Palette.popupTint(root.transparency) : root.pal.bg
        border.width: root.desktop ? 1 : 0
        border.color: root.pal.bd
    }

    Column {
        id: content

        x: root.padX
        y: root.padY
        // Never laid out narrower than the minimum, even before Plasma gives the view its size.
        width: Math.max(root.width, root.Layout.minimumWidth) - 2 * root.padX

        RowLayout {
            width: parent.width
            spacing: 4

            Text {
                Layout.fillWidth: true
                text: "Tokenoia"
                font.pixelSize: 15
                font.weight: Font.Medium
                color: root.pal.tx
                style: root.textStyle
                styleColor: root.shadowColor
            }
            PlasmaComponents.ToolButton {
                id: refreshButton
                text: "Refresh"
                display: PlasmaComponents.AbstractButton.IconOnly
                icon.name: "view-refresh"
                icon.color: root.pal.tx
                onClicked: root.refreshRequested()
                PlasmaComponents.ToolTip { text: refreshButton.text }
            }
            PlasmaComponents.ToolButton {
                id: menuButton
                text: "Look, theme and transparency"
                display: PlasmaComponents.AbstractButton.IconOnly
                icon.name: "overflow-menu"
                icon.color: root.pal.tx
                onClicked: root.menuRequested(menuButton)
                PlasmaComponents.ToolTip { text: menuButton.text }
            }
        }

        // Above the saved data whenever that data came from `tokenoia status --json` rather than the service.
        Column {
            visible: !root.fromService
            width: parent.width
            topPadding: 10

            Rectangle {
                width: parent.width
                height: banner.implicitHeight + 16
                radius: 6
                color: root.pal.bg2

                Text {
                    id: banner
                    x: 10
                    y: 8
                    width: parent.width - 20
                    wrapMode: Text.Wrap
                    text: "Tokenoia isn't running. Start it with: systemctl --user start tokenoia"
                    font.pixelSize: 12
                    color: root.pal.tx
                    style: root.textStyle
                    styleColor: root.shadowColor
                }
            }
        }

        Text {
            visible: root.errorText !== ""
            width: parent.width
            topPadding: 8
            wrapMode: Text.Wrap
            text: root.errorText
            font.pixelSize: 12
            color: Palette.text("critical", root.pal)
            style: root.textStyle
            styleColor: root.shadowColor
        }

        // The cards carry no outer margin: the mockup puts 12 px above each cockpit panel, 14 px above each bar block.
        Column {
            width: parent.width
            spacing: root.look === "bars" ? 14 : 12
            topPadding: spacing

            Repeater {
                model: root.providers

                delegate: ProviderCard {
                    required property var modelData

                    width: content.width
                    provider: modelData
                    look: root.look
                    pal: root.pal
                    thresholds: root.view.thresholds
                    nowMs: root.nowMs
                }
            }
        }

        // The credits and offers sit below a divider, as in the mockup.
        Column {
            visible: root.items.length > 0
            width: parent.width
            topPadding: 14

            Rectangle {
                width: parent.width
                height: 1
                color: root.pal.bd
            }
            ItemsList {
                width: parent.width
                items: root.items
                pal: root.pal
                nowMs: root.nowMs
            }
        }

        Legend {
            visible: root.providers.length > 0
            width: parent.width
            look: root.look
            pal: root.pal
        }

        // The age of the data, and on the right the wait a refused refresh reported.
        Item {
            visible: root.updatedText !== "" || root.refreshNote !== ""
            width: parent.width
            implicitHeight: 12 + Math.max(updated.implicitHeight, note.implicitHeight)

            Text {
                id: updated
                y: 12
                text: root.updatedText
                font.pixelSize: 11
                color: root.pal.mu
                style: root.textStyle
                styleColor: root.shadowColor
            }
            Text {
                id: note
                y: 12
                anchors.right: parent.right
                text: root.refreshNote
                font.pixelSize: 11
                color: root.pal.mu
                style: root.textStyle
                styleColor: root.shadowColor
            }
        }
    }
}
