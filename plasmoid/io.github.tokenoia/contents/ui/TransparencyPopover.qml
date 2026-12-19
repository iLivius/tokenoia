// "Transparency…", following the mockups' POP(): a slider for how see-through the Transparent theme is, its value,
// the note that moving it switches to that theme, and Done. Native menus can't hold a slider, so the menus open this
// instead. In a panel it is a Plasma dialog beside the part of the widget it was asked from; on the desktop it is a
// popup inside the widget. Both take Plasma's own colours, so they stay legible over any theme. It closes on Done, on
// Esc and on a click outside. Spec: docs/superpowers/specs/2026-11-29-tokenoia-phase2-glance-design.md 8.4.
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Templates as T
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents
import org.kde.plasma.core as PlasmaCore

Item {
    id: root

    // True on the desktop, where the popover is a popup inside the widget; in a panel it is a dialog of its own.
    property bool desktop: false
    // The widget's item: the desktop popup stays inside it.
    property Item container: null
    // The panel's edge: the dialog opens on the side away from it.
    property int edge: PlasmaCore.Types.BottomEdge
    // The saved transparency, in percent.
    property int value: 40
    // As in the mockups: up to 90 % for the panel's popup, which opens over windows, and 100 % on the desktop widget,
    // which sits on the wallpaper.
    readonly property int maximum: desktop ? 100 : 90

    // The user moved the slider to `percent`.
    signal moved(int percent)

    // Opens the popover by `anchor`: the ⋮ button, or in a panel the widget itself when the right-click menu asked.
    function open(anchor: Item) {
        if (desktop) {
            // Under the anchor with the right edges aligned, as the ⋮ menu opens, and kept inside the widget.
            const at = anchor.mapToItem(container, anchor.width, anchor.height)
            popup.x = Math.max(0, Math.min(at.x - popup.width, container.width - popup.width))
            popup.y = Math.max(0, Math.min(at.y + Kirigami.Units.smallSpacing, container.height - popup.height))
            popup.open()
        } else {
            dialog.visualParent = anchor
            dialog.visible = true
            // A Plasma dialog doesn't activate itself, and without focus neither Esc nor a click outside reaches it.
            dialog.requestActivate()
            dialogPanel.forceActiveFocus()
        }
    }

    function close() {
        dialog.visible = false
        popup.close()
    }

    // The popover's content, the same in both forms.
    component Panel: FocusScope {
        id: panel

        property int value
        property int maximum

        signal moved(int percent)
        signal done()

        implicitWidth: Kirigami.Units.gridUnit * 14
        implicitHeight: column.implicitHeight

        ColumnLayout {
            id: column

            width: parent.width
            spacing: Kirigami.Units.smallSpacing

            RowLayout {
                Layout.fillWidth: true

                PlasmaComponents.Label {
                    Layout.fillWidth: true
                    text: "Transparency"
                }
                PlasmaComponents.Label {
                    text: Math.round(slider.value) + " %"
                }
            }
            PlasmaComponents.Slider {
                id: slider

                Layout.fillWidth: true
                focus: true
                from: 0
                to: panel.maximum
                stepSize: 5
                snapMode: T.Slider.SnapAlways
                value: panel.value
                Accessible.name: "Transparency"
                onMoved: panel.moved(Math.round(value))
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: Kirigami.Units.largeSpacing

                // Secondary text, as Plasma's DescriptiveLabel draws it.
                PlasmaComponents.Label {
                    Layout.fillWidth: true
                    text: "Switches to the transparent theme"
                    wrapMode: Text.Wrap
                    font: Kirigami.Theme.smallFont
                    opacity: 0.75
                }
                PlasmaComponents.Button {
                    text: "Done"
                    onClicked: panel.done()
                }
            }
        }
    }

    // The panel form. Like Plasma's own "Alternative Widgets" dialog, it stays on top so a panel popup can't cover it.
    PlasmaCore.Dialog {
        id: dialog

        visible: false
        location: root.edge
        flags: Qt.WindowStaysOnTopHint
        hideOnWindowDeactivate: true

        mainItem: Panel {
            id: dialogPanel

            focus: true
            value: root.value
            maximum: root.maximum
            onMoved: percent => root.moved(percent)
            onDone: root.close()
            // Plasma keeps the dialog open while the window it opened from has focus (the panel popup, for the ⋮
            // menu), and Qt still counts it active then; but its content loses focus, and a click there is outside.
            onActiveFocusChanged: {
                if (!activeFocus)
                    root.close()
            }

            // Window-wide, so Esc works whichever control has focus; this window is the popover's own.
            Shortcut {
                sequence: "Escape"
                onActivated: root.close()
            }
        }
    }

    // The desktop form, drawn inside the widget's window.
    PlasmaComponents.Popup {
        id: popup

        parent: root.container
        focus: true
        closePolicy: T.Popup.CloseOnEscape | T.Popup.CloseOnPressOutside

        contentItem: Panel {
            focus: true
            value: root.value
            maximum: root.maximum
            onMoved: percent => root.moved(percent)
            onDone: popup.close()
        }
    }
}
