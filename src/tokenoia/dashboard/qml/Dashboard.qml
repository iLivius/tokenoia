// The dashboard's window: DashboardView in a ScrollView, the ⋮ and right-click menus, the transparency popover, and
// the keys. app.py loads it with the bridge (app.QmlBridge), the model and the prefs as QML sees them, and shows it
// once the first document is in, so the window opens with data. Qt draws the title bar. The window itself is clear and
// its background is the theme's, so the Transparent theme lets the desktop show through; app.py asks for windows with
// an alpha channel for that. The menus, the popover and the scroll bars are Qt Quick Controls in the Fusion style,
// which app.py chooses: the palette below is made for it, and keeps them opaque and legible in every theme. Design:
// docs/design/2026-11-27-tokenoia-design.md 7.7.
import QtQuick
import QtQuick.Controls
import "view"
import "shared/palette.js" as Palette

ApplicationWindow {
    id: win

    required property QtObject bridge

    // Parsed once per change: a status change doesn't touch the document, so the cards stay as they are.
    readonly property var doc: bridge.docJson ? JSON.parse(bridge.docJson) : null
    readonly property var holds: JSON.parse(bridge.holdsJson || "[]")
    property double nowMs: Date.now()
    // From 70 % transparency up, the Transparent theme raises the texts with a soft shadow, as the widget does.
    readonly property bool shadowed: colours.shadowed
    readonly property var pal: colours.pal

    visible: false
    title: "Tokenoia"
    // The smallest size still holds ⋮'s menu whole, under its button (menuFits).
    minimumWidth: 360
    minimumHeight: 440
    // Clear, under a background in the theme's colour: a window's surface keeps the format it was made with, so it is
    // see-through from the start, and the Transparent theme can come and go.
    color: "transparent"
    background: Rectangle {
        color: win.pal.win
    }

    // Fusion's colours from the theme's, opaque, so the menus and the popover read well over anything. The highlighted
    // entry's text takes the background's colour, which stands out on the highlight in every theme. The Transparent
    // theme's surface colours are see-through tints, so the buttons, the slider and the scroll bars take each as it
    // shows over the opaque background; the light and dark themes' are opaque, and Qt.tint gives them as they are.
    palette.window: Palette.opaque(pal.bg)
    palette.base: Palette.opaque(pal.bg)
    palette.windowText: pal.tx
    palette.buttonText: pal.tx
    palette.button: Qt.tint(Palette.opaque(pal.bg), pal.bg2)
    palette.highlight: pal.ok
    palette.highlightedText: Palette.opaque(pal.bg)
    palette.mid: Qt.tint(Palette.opaque(pal.bg), pal.bd)
    palette.dark: Qt.tint(Palette.opaque(pal.bg), pal.bd)
    palette.placeholderText: pal.mu
    // The entries' text, set per group: a colour set on the palette itself goes to every group, the disabled one too,
    // so the two forms would overwrite each other. Disabled entries, the menus' headings ("Look", "Theme"), are muted,
    // as in the widget's menu.
    palette.active.text: pal.tx
    palette.inactive.text: pal.tx
    palette.disabled.text: pal.mu

    // The width the window opens at: one column of cards, each with room for its two dials side by side, as in the
    // widget's popup.
    readonly property int openingWidth: 480

    // Opens as tall as what it shows (fitHeight). Qt sizes the window's content only once the window shows, so the view
    // is laid out at the opening width here to measure it, then follows the window again.
    Component.onCompleted: {
        width = openingWidth
        view.width = openingWidth - scroll.leftPadding - scroll.rightPadding
        fitHeight()
        view.width = Qt.binding(() => scroll.availableWidth)
    }

    // The window's height while a provider still waits for its first reading, or there is no document yet; else 0. The
    // next document then fits the window again, unless the user has changed its height or maximized it.
    property int waitingHeight: 0
    onDocChanged: {
        if (waitingHeight > 0 && height === waitingHeight && visibility === Window.Windowed)
            Qt.callLater(fitHeight)
    }

    // Makes the window as tall as what it shows, up to 90 % of the screen; the content scrolls past that. The available
    // height Qt gives is that of all the screens together, so the screen's own height counts too: a taller one beside
    // it doesn't raise the cap.
    function fitHeight() {
        layOut(view)
        const free = Math.min(Screen.height, Screen.desktopAvailableHeight)
        height = Math.max(minimumHeight, Math.min(Math.ceil(view.implicitHeight), Math.round(free * 0.9)))
        waitingHeight = view.view && view.providers.every(p => p.state !== "waiting") ? 0 : height
    }

    // Lays item out now rather than when the window next draws, children first, so every column and row already has
    // its children's final sizes when it places them.
    function layOut(item: Item) {
        for (let i = 0; i < item.children.length; i++)
            layOut(item.children[i])
        item.ensurePolished()
    }

    // The menus close when the window loses focus, as other apps' menus do.
    onActiveChanged: {
        if (!active) {
            buttonMenu.close()
            contextMenu.close()
        }
    }

    // Opens ⋮'s menu, under the button: Shift+F10 and the Menu key.
    function openMenu() {
        contextMenu.close()
        transparencyPopup.close()
        buttonMenu.open()
    }

    // Whether the open menu shows whole, inside the window. Qt keeps a menu of the Item type with margins 0 (Fusion's)
    // inside the window by moving it and, as a last resort, shrinking it so it scrolls, so the check is that neither
    // happened: the menu is as tall as its entries, and ⋮'s is still under its button. The right-click menu may move,
    // as a menu at the pointer does. Half a pixel of slack for rounding.
    function menuFits() {
        const menu = buttonMenu.opened ? buttonMenu : contextMenu.opened ? contextMenu : null
        if (!menu || !menu.parent)
            return false
        const p = menu.parent.mapToItem(null, menu.x, menu.y)
        return p.x >= -0.5 && p.y >= -0.5 && p.x + menu.width <= win.width + 0.5
               && p.y + menu.height <= win.height + 0.5
               && menu.height >= menu.implicitHeight - 0.5
               && (menu !== buttonMenu || menu.y >= view.menuButton.height - 0.5)
    }

    // Whether the System theme is dark: Qt's colour scheme, or while Qt can't tell, the desktop portal's answer that
    // app.py read before the first frame.
    SystemScheme {
        id: scheme
        hintDark: win.bridge.portalDark
    }

    // The theme's colours, with the texts' shadow from 70 % transparency up.
    WindowPalette {
        id: colours
        theme: win.bridge.theme
        systemIsDark: scheme.isDark
        transparency: win.bridge.transparency
    }

    // The countdowns' tick, only while the window is on screen; when it shows again, the first tick comes at once.
    Timer {
        interval: 1000
        repeat: true
        triggeredOnStart: true
        running: win.bridge.exposed
        onTriggered: win.nowMs = Date.now()
    }

    ScrollView {
        id: scroll
        anchors.fill: parent
        contentWidth: availableWidth

        DashboardView {
            id: view
            objectName: "view"
            width: scroll.availableWidth
            doc: win.doc
            fromService: win.bridge.fromService
            serviceState: win.bridge.serviceState
            loading: win.bridge.loading
            errorText: win.bridge.errorText
            note: win.bridge.note
            holds: win.holds
            refreshing: win.bridge.refreshing
            look: win.bridge.look
            pal: win.pal
            nowMs: win.nowMs
            onRefreshRequested: win.bridge.refresh()
            // A press on ⋮ doesn't close its menu (closePolicy below), so ⋮ toggles it, as the widget's does.
            onMenuRequested: buttonMenu.opened ? buttonMenu.close() : buttonMenu.open()
            // At the click itself: a menu opened without a position goes where Qt believes the cursor is, which
            // Wayland doesn't report reliably.
            onContextMenuRequested: (x, y) => {
                const p = view.mapToItem(win.contentItem, x, y)
                contextMenu.popup(win.contentItem, p.x, p.y)
            }
        }
    }

    // ⋮'s menu, under the button with the right edges aligned.
    DashMenu {
        id: buttonMenu
        objectName: "buttonMenu"
        bridge: win.bridge
        parent: view.menuButton
        x: view.menuButton.width - width
        y: view.menuButton.height
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
        onTransparencyChosen: transparencyPopup.open()
        onConfigureChosen: win.bridge.openSettings()
    }

    // The right-click menu.
    DashMenu {
        id: contextMenu
        objectName: "contextMenu"
        bridge: win.bridge
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        onTransparencyChosen: transparencyPopup.open()
        onConfigureChosen: win.bridge.openSettings()
    }

    // "Transparency…", in the middle of the window.
    TransparencyPopup {
        id: transparencyPopup
        objectName: "transparencyPopup"
        bridge: win.bridge
        pal: win.pal
    }

    // Esc closes the window. While a menu or the popover is open, that takes Esc instead (CloseOnEscape): Qt tries
    // shortcuts before the focused item, so this one stands aside then.
    Shortcut {
        sequence: "Esc"
        enabled: !buttonMenu.opened && !contextMenu.opened && !transparencyPopup.opened
        onActivated: win.close()
    }
    Shortcut {
        sequences: ["Ctrl+W", "Ctrl+Q"]
        onActivated: win.close()
    }
    Shortcut {
        sequences: ["F5", "Ctrl+R"]
        onActivated: win.bridge.refresh()
    }
    Shortcut {
        sequences: ["Shift+F10", "Menu"]
        onActivated: win.openMenu()
    }
}
