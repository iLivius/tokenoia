// The Tokenoia widget. In a panel it shows CompactView, with FullView in Plasma's popup, or in the Transparent theme
// in a frameless popup of the widget's own; placed on the desktop it shows FullView itself, on its own background.
// One Bridge feeds every view, and this file owns the clock their countdowns and pace marks read, the right-click
// menu, and the saving of look, theme and transparency from either menu. Spec:
// docs/superpowers/specs/2026-11-29-tokenoia-phase2-glance-design.md 8.3 and 8.4.
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore

PlasmoidItem {
    id: root

    readonly property bool inPanel: Plasmoid.formFactor === PlasmaCore.Types.Horizontal
                                    || Plasmoid.formFactor === PlasmaCore.Types.Vertical
    readonly property bool planar: Plasmoid.formFactor === PlasmaCore.Types.Planar
    // Plasma draws its popup's frame, and blurs what lies behind it, under anything the widget paints there. So in a
    // panel the Transparent theme opens a popup of the widget's own, which the slider can truly clear (spec 7.7.6).
    readonly property bool usesOwnPopup: inPanel && Plasmoid.configuration.theme === "transparent"
    // The widget's own popup, which exists only while the theme calls for it.
    readonly property PlasmaCore.Dialog ownPopup: ownPopupLoader.item as PlasmaCore.Dialog
    readonly property bool popupOpen: expanded || (ownPopup?.visible ?? false)
    readonly property var view: bridge.doc && bridge.doc.view ? bridge.doc.view : null
    // Set by the timers below and by every new document, so the panel's pace marks move without a timer of their own.
    property real nowMs: Date.now()

    // Only the desktop draws an applet background, and there FullView draws its own.
    Plasmoid.backgroundHints: PlasmaCore.Types.NoBackground
    preferredRepresentation: planar ? fullRepresentation : null

    toolTipMainText: "Tokenoia"
    toolTipSubText: view && view.summary ? view.summary.join("\n") : ""
    // An offer title the user typed shows as typed, markup characters included.
    toolTipTextFormat: Text.PlainText

    compactRepresentation: CompactView {
        view: root.view
        look: Plasmoid.configuration.look
        vertical: Plasmoid.formFactor === PlasmaCore.Types.Vertical
        nowMs: root.nowMs
        popupOpen: root.popupOpen
        onPopupRequested: open => root.setPopupOpen(open)
    }

    fullRepresentation: FullView {
        doc: bridge.doc
        serviceUp: bridge.serviceUp
        errorText: bridge.errorText
        refreshNote: bridge.refreshNote
        look: Plasmoid.configuration.look
        theme: Plasmoid.configuration.theme
        transparency: Plasmoid.configuration.transparency
        desktop: root.planar
        ownBackground: root.planar
        nowMs: root.nowMs
        onRefreshRequested: bridge.refresh()
        onLookChosen: choice => Plasmoid.configuration.look = choice
        onThemeChosen: choice => Plasmoid.configuration.theme = choice
        onTransparencyRequested: anchor => popover.open(anchor)
        // The same action as the right-click menu's "Configure Tokenoia…", which Plasma adds there.
        onConfigureRequested: Plasmoid.internalAction("configure")?.trigger()
    }

    // The Transparent theme's popup in a panel: a frameless window of the widget's own, with nothing of Plasma's drawn
    // or blurred behind it. Like the transparency popover's dialog, it opens beside the widget and stays on top; it
    // closes on Esc, on a click outside and on a second click on the widget.
    Loader {
        id: ownPopupLoader

        active: root.usesOwnPopup

        sourceComponent: PlasmaCore.Dialog {
            id: ownDialog

            // How many times the view has taken its height back since the popup last opened (see its onHeightChanged).
            property int refits: 0

            visible: false
            visualParent: root.compactRepresentationItem
            location: Plasmoid.location
            backgroundHints: PlasmaCore.Dialog.NoBackground
            flags: Qt.WindowStaysOnTopHint
            hideOnWindowDeactivate: true
            onVisibleChanged: {
                if (ownDialog.visible)
                    ownDialog.refits = 0
            }

            // Wired as the fullRepresentation above is, but on its own background.
            mainItem: FullView {
                id: ownView

                // The dialog takes its size from its content.
                width: Layout.preferredWidth
                height: Layout.preferredHeight
                // It also sets the view to its window's size whenever the window is resized, as the compositor may do
                // with a size from before the content grew, which would cut the footer off. The view then takes its
                // height back once that is over, and the window follows. It tries three times an opening at most, in
                // case something keeps the window short for reasons of its own, and never past the screen, where the
                // window may rightly stop.
                onHeightChanged: {
                    if (height < Layout.preferredHeight && Layout.preferredHeight <= Screen.desktopAvailableHeight
                            && ownDialog.refits < 3)
                        Qt.callLater(ownView.fitHeight)
                }
                doc: bridge.doc
                serviceUp: bridge.serviceUp
                errorText: bridge.errorText
                refreshNote: bridge.refreshNote
                look: Plasmoid.configuration.look
                theme: Plasmoid.configuration.theme
                transparency: Plasmoid.configuration.transparency
                ownBackground: true
                nowMs: root.nowMs
                onRefreshRequested: bridge.refresh()
                onLookChosen: choice => Plasmoid.configuration.look = choice
                onThemeChosen: choice => Plasmoid.configuration.theme = choice
                onTransparencyRequested: anchor => popover.open(anchor)
                onConfigureRequested: Plasmoid.internalAction("configure")?.trigger()

                function fitHeight() {
                    if (height < Layout.preferredHeight) {
                        ownDialog.refits++
                        height = Qt.binding(() => Layout.preferredHeight)
                    }
                }

                // Window-wide, as in the transparency popover, so Esc works whichever control has focus. An open ⋮
                // menu takes the Esc first, and closes itself.
                Shortcut {
                    sequence: "Escape"
                    onActivated: ownDialog.visible = false
                }
            }
        }
    }

    // Opens or closes the popup: Tokenoia's own in the Transparent theme, Plasma's otherwise.
    function setPopupOpen(open: bool) {
        if (!root.usesOwnPopup) {
            root.expanded = open
            return
        }
        // Plasma's popup never shows in this theme, neither beside the own popup nor instead of it.
        root.expanded = false
        if (open) {
            // Laid out first, the view gives the dialog the size of what it shows now, not of what it showed when the
            // popup was last open (FullView.layOut).
            (root.ownPopup.mainItem as FullView)?.layOut()
            root.ownPopup.visible = true
            // A Plasma dialog doesn't activate itself, and without focus neither Esc nor a click outside reaches it.
            root.ownPopup.requestActivate()
        } else {
            root.ownPopup.visible = false
        }
    }

    // In the Transparent theme, whatever opens Plasma's popup, such as the widget's keyboard shortcut, opens or closes
    // the widget's own popup instead. Setting expanded back runs this handler again, which then does nothing.
    onExpandedChanged: {
        if (root.expanded && root.usesOwnPopup) {
            root.expanded = false
            root.setPopupOpen(!(root.ownPopup?.visible ?? false))
        }
    }

    // When the theme moves the panel to the other kind of popup, the open one closes: Plasma's here, and the widget's
    // own with its loader. The next click opens the other kind.
    onUsesOwnPopupChanged: root.expanded = false

    // The right-click menu; Plasma adds "Configure Tokenoia…" itself. Plasma shows it as a QMenu, and an Action's
    // submenu has to be a QMenu, which QML can't create, so "Look" and "Theme" head their choices in one menu, as in
    // the mockup. The actions are listed by id: written inline, qmllint can't find this list on the attached type.
    Plasmoid.contextualActions: [lookHeading, cockpitLook, barsLook, themeHeading, systemTheme, lightTheme, darkTheme,
        transparentTheme, transparencyAction, actionsSeparator, refreshAction]

    PlasmaCore.Action { id: lookHeading; isSeparator: true; text: "Look" }
    Choice { id: cockpitLook; setting: "look"; choice: "cockpit"; text: "Cockpit"; actionGroup: lookChoices }
    Choice { id: barsLook; setting: "look"; choice: "bars"; text: "Bars"; actionGroup: lookChoices }
    PlasmaCore.Action { id: themeHeading; isSeparator: true; text: "Theme" }
    Choice { id: systemTheme; setting: "theme"; choice: "system"; text: "System"; actionGroup: themeChoices }
    Choice { id: lightTheme; setting: "theme"; choice: "light"; text: "Light"; actionGroup: themeChoices }
    Choice { id: darkTheme; setting: "theme"; choice: "dark"; text: "Dark"; actionGroup: themeChoices }
    Choice {
        id: transparentTheme
        setting: "theme"
        choice: "transparent"
        text: "Transparent"
        actionGroup: themeChoices
    }
    PlasmaCore.Action {
        id: transparencyAction
        text: "Transparency…"
        onTriggered: root.openTransparency()
    }
    PlasmaCore.Action { id: actionsSeparator; isSeparator: true }
    PlasmaCore.Action {
        id: refreshAction
        text: "Refresh"
        icon.name: "view-refresh"
        onTriggered: bridge.refresh()
    }

    // One look and one theme are checked at a time: an action group is exclusive unless told otherwise.
    PlasmaCore.ActionGroup { id: lookChoices }
    PlasmaCore.ActionGroup { id: themeChoices }

    // A menu choice: checked while `setting` holds `choice`, and picking it saves that.
    component Choice: PlasmaCore.Action {
        required property string setting
        required property string choice

        checkable: true
        checked: Plasmoid.configuration[setting] === choice
        onTriggered: Plasmoid.configuration[setting] = choice
    }

    // "Transparency…" from either menu. Moving its slider switches to the Transparent theme (spec 7.7.6).
    TransparencyPopover {
        id: popover
        desktop: root.planar
        container: root
        edge: Plasmoid.location
        value: Plasmoid.configuration.transparency
        onMoved: percent => {
            Plasmoid.configuration.transparency = percent
            Plasmoid.configuration.theme = "transparent"
        }
    }

    // From the right-click menu: beside the widget in a panel; on the desktop under the ⋮ button, as from the ⋮ menu.
    function openTransparency() {
        const full = root.fullRepresentationItem as FullView
        popover.open(root.planar && full ? full.menuAnchor : root)
    }

    // The bridge reads announce and instanceId from its first call, made as it completes, so they are bound here.
    Bridge {
        id: bridge
        announce: root.inPanel
        instanceId: String(Plasmoid.id)
        onDocChanged: root.nowMs = Date.now()
    }

    // Countdowns tick every second while either popup is open. On the desktop the full view is always shown, which
    // Plasma may also report as expanded, so the desktop keeps to its own 30 s timer.
    Timer {
        interval: 1000
        repeat: true
        triggeredOnStart: true
        running: root.popupOpen && !root.planar
        onTriggered: root.nowMs = Date.now()
    }

    Timer {
        interval: 30000
        repeat: true
        running: root.planar
        onTriggered: root.nowMs = Date.now()
    }
}
