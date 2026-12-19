// The popup, following the mockups' popup(), and the whole widget on the desktop: "Tokenoia" with Refresh and ⋮, a
// ProviderCard per provider in the chosen look, the credits and offers, the even-pace legend and the age of the data.
// In Plasma's popup (the System, Light and Dark themes) it paints the theme over Plasma's own background. On the
// desktop, and in the panel's own popup in the Transparent theme, it draws its own rounded background instead, which
// goes as clear as the setting says. The ⋮ menu reports choices as signals; main.qml saves them. Spec:
// docs/superpowers/specs/2026-11-29-tokenoia-phase2-glance-design.md 8.3 and 8.4.
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Templates as T
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents
import "palette.js" as Palette
import "format.js" as Format

Item {
    id: root

    // From the bridge: the state document (null until one arrives), whether the service is answering, and what to tell
    // the user about it.
    property var doc: null
    property bool serviceUp: false
    property string errorText: ""
    property string refreshNote: ""
    // From the widget's settings.
    property string look: "cockpit"
    property string theme: "system"
    property int transparency: 40
    // True on the desktop, where this view is the whole widget.
    property bool desktop: false
    // True where nothing of Plasma's is drawn behind this view: on the desktop, and in the panel's own popup in the
    // Transparent theme (main.qml).
    property bool ownBackground: false
    property real nowMs: Date.now()

    signal refreshRequested()
    // From the ⋮ menu: a look ("cockpit" or "bars") or a theme ("system", "light", "dark" or "transparent") was picked,
    // "Transparency…", whose popover should open by `anchor`, or "Configure Tokenoia…", for the widget's settings.
    signal lookChosen(string choice)
    signal themeChosen(string choice)
    signal transparencyRequested(Item anchor)
    signal configureRequested()

    // Where the ⋮ menu opens, so the right-click menu can open the transparency popover there too.
    readonly property Item menuAnchor: menuButton
    readonly property var view: doc && doc.view ? doc.view : null
    readonly property var providers: view && view.providers ? view.providers : []
    readonly property var items: view && view.items ? view.items : []
    readonly property bool systemIsDark: Kirigami.ColorUtils.brightnessForColor(Kirigami.Theme.backgroundColor)
                                         === Kirigami.ColorUtils.Dark
    // From 70 % transparency up, white text on the view's own background gets a soft shadow, so it stays readable over
    // the wallpaper or the windows that show through.
    readonly property bool shadowed: ownBackground && theme === "transparent" && transparency >= 70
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

    // Lays the view out now rather than when its window next draws. Qt lays a window's items out only as it draws
    // them, so in a hidden window, as the panel's own popup is until it opens, the view keeps the size it had when last
    // shown. main.qml has it lay itself out just before that popup opens, so the popup opens at the size of what it
    // shows instead of resizing once it is on screen.
    function layOut() {
        _layOut(root)
    }

    // Children first, so every column and row already has its children's final sizes when it places them.
    function _layOut(item: Item) {
        for (let i = 0; i < item.children.length; i++)
            _layOut(item.children[i])
        item.ensurePolished()
    }

    // One look and one theme are checked at a time, and picking the checked one again leaves it checked.
    T.ButtonGroup { id: lookChoices }
    T.ButtonGroup { id: themeChoices }

    Rectangle {
        anchors.fill: parent
        radius: root.desktop ? 12 : 10
        // In a panel the Transparent theme always shows in the widget's own popup (main.qml), so its glass never lies
        // over Plasma's popup background, where white text could get lost on a light Plasma style.
        color: root.pal.bg
        // Plasma's popup has a frame of its own; on its own background the view draws its edge itself.
        border.width: root.ownBackground ? 1 : 0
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
                // A press on the button doesn't close the open menu (see its closePolicy), so a click toggles it.
                onClicked: menu.opened ? menu.close() : menu.open()
                PlasmaComponents.ToolTip { text: menuButton.text }

                // The right-click menu's entries (main.qml), in Plasma's own menu, so it stays legible over any theme.
                // It closes after a choice, on Esc and on a press outside.
                PlasmaComponents.Menu {
                    id: menu

                    // Set by the entries that open a window of their own ("Transparency…", "Configure Tokenoia…"):
                    // the request runs once the menu has gone, so the two never fight over focus.
                    property var afterClose: null

                    // Under the button with the right edges aligned, as in the mockup.
                    x: menuButton.width - width
                    y: menuButton.height
                    closePolicy: T.Popup.CloseOnEscape | T.Popup.CloseOnPressOutsideParent
                    onClosed: {
                        const request = afterClose
                        afterClose = null
                        if (request)
                            request()
                    }

                    PlasmaComponents.MenuItem {
                        text: "Look"
                        enabled: false
                        font: Kirigami.Theme.smallFont
                    }
                    PlasmaComponents.MenuItem {
                        text: "Cockpit"
                        checkable: true
                        checked: root.look === "cockpit"
                        T.ButtonGroup.group: lookChoices
                        onTriggered: root.lookChosen("cockpit")
                    }
                    PlasmaComponents.MenuItem {
                        text: "Bars"
                        checkable: true
                        checked: root.look === "bars"
                        T.ButtonGroup.group: lookChoices
                        onTriggered: root.lookChosen("bars")
                    }
                    PlasmaComponents.MenuSeparator {}
                    PlasmaComponents.MenuItem {
                        text: "Theme"
                        enabled: false
                        font: Kirigami.Theme.smallFont
                    }
                    PlasmaComponents.MenuItem {
                        text: "System"
                        checkable: true
                        checked: root.theme === "system"
                        T.ButtonGroup.group: themeChoices
                        onTriggered: root.themeChosen("system")
                    }
                    PlasmaComponents.MenuItem {
                        text: "Light"
                        checkable: true
                        checked: root.theme === "light"
                        T.ButtonGroup.group: themeChoices
                        onTriggered: root.themeChosen("light")
                    }
                    PlasmaComponents.MenuItem {
                        text: "Dark"
                        checkable: true
                        checked: root.theme === "dark"
                        T.ButtonGroup.group: themeChoices
                        onTriggered: root.themeChosen("dark")
                    }
                    PlasmaComponents.MenuItem {
                        text: "Transparent"
                        checkable: true
                        checked: root.theme === "transparent"
                        T.ButtonGroup.group: themeChoices
                        onTriggered: root.themeChosen("transparent")
                    }
                    PlasmaComponents.MenuItem {
                        text: "Transparency…"
                        onTriggered: menu.afterClose = () => root.transparencyRequested(menuButton)
                    }
                    PlasmaComponents.MenuSeparator {}
                    PlasmaComponents.MenuItem {
                        text: "Refresh"
                        icon.name: "view-refresh"
                        onTriggered: root.refreshRequested()
                    }
                    // Plasma adds this to the right-click menu itself; here it is the way to the settings from the
                    // popup and from the desktop widget.
                    PlasmaComponents.MenuItem {
                        text: "Configure Tokenoia…"
                        icon.name: "configure"
                        onTriggered: menu.afterClose = () => root.configureRequested()
                    }
                }
            }
        }

        // While the service isn't answering, above the data `tokenoia status --json` saved.
        Column {
            visible: !root.serviceUp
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
                    textFormat: Text.PlainText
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
            textFormat: Text.PlainText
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
                textFormat: Text.PlainText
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
                textFormat: Text.PlainText
                font.pixelSize: 11
                color: root.pal.mu
                style: root.textStyle
                styleColor: root.shadowColor
            }
        }
    }
}
