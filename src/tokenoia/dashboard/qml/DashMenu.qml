// The dashboard's menu, with the widget's entries (FullView.qml): the look and the theme to choose, the way to the
// transparency popover, Refresh, and the way to the settings file; then the version. Dashboard.qml makes two, one under
// ⋮ and one at a right click. It is a Qt Quick menu drawn in the window (Popup.Item): Qt 6.10 has no native menus for
// Qt Quick on GNOME. It closes after a choice, on Esc, on a press outside (as Dashboard.qml sets) and when the window
// loses focus.
import QtQuick
import QtQuick.Controls

Menu {
    id: menu

    required property QtObject bridge
    // Set by the entries that open something of their own ("Transparency…", "Configure Tokenoia…"): the request runs
    // once the menu has gone, so the two never fight over focus.
    property var afterClose: null

    signal transparencyChosen()
    signal configureChosen()

    popupType: Popup.Item

    // Fusion draws a menu's edge and separators darker than the menu itself, which can't be seen in the dark theme, so
    // both are drawn here, in the theme's border colour.
    component Line: MenuSeparator {
        id: line
        contentItem: Rectangle {
            implicitWidth: 188
            implicitHeight: 1
            color: line.palette.mid
        }
    }
    background: Rectangle {
        implicitWidth: 200
        implicitHeight: 20
        color: menu.palette.base
        border.color: menu.palette.mid
    }

    // A click on an entry sets its checked state itself, which would end a binding to the bridge, so the states are
    // set from the bridge each time the menu opens.
    onAboutToShow: {
        cockpitItem.checked = menu.bridge.look === "cockpit"
        barsItem.checked = menu.bridge.look === "bars"
        systemItem.checked = menu.bridge.theme === "system"
        lightItem.checked = menu.bridge.theme === "light"
        darkItem.checked = menu.bridge.theme === "dark"
        transparentItem.checked = menu.bridge.theme === "transparent"
    }
    onClosed: {
        const request = menu.afterClose
        menu.afterClose = null
        if (request)
            request()
    }

    ButtonGroup { id: lookChoices }
    ButtonGroup { id: themeChoices }

    MenuItem {
        text: "Look"
        enabled: false
    }
    MenuItem {
        id: cockpitItem
        text: "Cockpit"
        checkable: true
        ButtonGroup.group: lookChoices
        onTriggered: menu.bridge.setLook("cockpit")
    }
    MenuItem {
        id: barsItem
        text: "Bars"
        checkable: true
        ButtonGroup.group: lookChoices
        onTriggered: menu.bridge.setLook("bars")
    }
    Line {}
    MenuItem {
        text: "Theme"
        enabled: false
    }
    MenuItem {
        id: systemItem
        text: "System"
        checkable: true
        ButtonGroup.group: themeChoices
        onTriggered: menu.bridge.setTheme("system")
    }
    MenuItem {
        id: lightItem
        text: "Light"
        checkable: true
        ButtonGroup.group: themeChoices
        onTriggered: menu.bridge.setTheme("light")
    }
    MenuItem {
        id: darkItem
        text: "Dark"
        checkable: true
        ButtonGroup.group: themeChoices
        onTriggered: menu.bridge.setTheme("dark")
    }
    MenuItem {
        id: transparentItem
        text: "Transparent"
        checkable: true
        ButtonGroup.group: themeChoices
        onTriggered: menu.bridge.setTheme("transparent")
    }
    MenuItem {
        text: "Transparency…"
        onTriggered: menu.afterClose = () => menu.transparencyChosen()
    }
    Line {}
    MenuItem {
        text: "Refresh"
        onTriggered: menu.bridge.refresh()
    }
    MenuItem {
        text: "Configure Tokenoia…"
        onTriggered: menu.afterClose = () => menu.configureChosen()
    }
    Line {}
    // The version this window runs, which app.py sets: one left open over an update still runs the version before.
    MenuItem {
        objectName: "versionItem"
        text: "Tokenoia " + Qt.application.version
        enabled: false
    }
}
