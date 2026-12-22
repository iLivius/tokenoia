// "Transparency…" from the window's menus, after the widget's popover (TransparencyPopover.qml) and the mockup's
// POP(): how see-through the Transparent theme is, as a slider from 0 to 90 % in steps of 5 with its value, the note
// that moving it switches to that theme, and Done. A Qt Quick popup drawn in the window (Popup.Item), in its middle.
// It takes the window's Fusion palette (Dashboard.qml), opaque in every theme, so it reads well over whatever shows
// through. It closes on Done, on Esc and on a press outside. The bridge saves the value once the slider has rested.
import QtQuick
import QtQuick.Controls

Popup {
    id: popup

    required property QtObject bridge
    property var pal

    popupType: Popup.Item
    modal: false
    focus: true
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
    anchors.centerIn: Overlay.overlay
    width: 240
    topPadding: 10
    bottomPadding: 10
    leftPadding: 12
    rightPadding: 12

    Column {
        width: popup.availableWidth
        spacing: 6

        Item {
            width: parent.width
            height: Math.max(heading.implicitHeight, percent.implicitHeight)

            Label {
                id: heading
                text: "Transparency"
                font.pixelSize: 13
            }
            Label {
                id: percent
                x: parent.width - width
                text: Math.round(slider.value) + " %"
                font.pixelSize: 13
            }
        }
        // The widget's range and steps. It has the keys while the popover is open: the arrows move it a step.
        Slider {
            id: slider
            width: parent.width
            focus: true
            from: 0
            to: 90
            stepSize: 5
            snapMode: Slider.SnapAlways
            value: popup.bridge.transparency
            Accessible.name: "Transparency"
            onMoved: popup.bridge.setTransparency(Math.round(value))
        }
        Label {
            width: parent.width
            text: "Moving the slider switches to the Transparent theme."
            wrapMode: Text.Wrap
            font.pixelSize: 11
            color: popup.pal.mu
        }
        Item {
            width: parent.width
            height: done.implicitHeight

            Button {
                id: done
                x: parent.width - width
                text: "Done"
                onClicked: popup.close()
            }
        }
    }
}
