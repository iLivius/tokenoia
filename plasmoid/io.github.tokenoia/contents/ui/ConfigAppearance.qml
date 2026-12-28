// The settings page: the same look, theme and transparency choices as the menus. Plasma fills the cfg_ properties
// from the widget's settings when the page opens, and saves them on Apply. Spec:
// docs/superpowers/specs/2026-11-29-tokenoia-phase2-glance-design.md 8.4.
import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kcmutils as KCM
import org.kde.kirigami as Kirigami
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.plasmoid

KCM.SimpleKCM {
    id: page

    property string cfg_look
    property string cfg_theme
    property int cfg_transparency
    // Plasma passes each setting's default too, and logs a warning for every one that isn't declared here.
    property string cfg_lookDefault
    property string cfg_themeDefault
    property int cfg_transparencyDefault

    // As in the transparency popover: up to 90 % in a panel, 100 % on the desktop.
    readonly property int maximum: Plasmoid.formFactor === PlasmaCore.Types.Planar ? 100 : 90

    Kirigami.FormLayout {
        // One choice per group: the form lays every button out under one parent, so they can't group themselves.
        QQC2.ButtonGroup { id: lookChoices }
        QQC2.ButtonGroup { id: themeChoices }

        QQC2.RadioButton {
            Kirigami.FormData.label: "Look:"
            text: "Cockpit"
            checked: page.cfg_look === "cockpit"
            QQC2.ButtonGroup.group: lookChoices
            onToggled: page.cfg_look = "cockpit"
        }
        QQC2.RadioButton {
            text: "Bars"
            checked: page.cfg_look === "bars"
            QQC2.ButtonGroup.group: lookChoices
            onToggled: page.cfg_look = "bars"
        }

        Item {
            Kirigami.FormData.isSection: true
        }

        QQC2.RadioButton {
            Kirigami.FormData.label: "Theme:"
            text: "System"
            checked: page.cfg_theme === "system"
            QQC2.ButtonGroup.group: themeChoices
            onToggled: page.cfg_theme = "system"
        }
        QQC2.RadioButton {
            text: "Light"
            checked: page.cfg_theme === "light"
            QQC2.ButtonGroup.group: themeChoices
            onToggled: page.cfg_theme = "light"
        }
        QQC2.RadioButton {
            text: "Dark"
            checked: page.cfg_theme === "dark"
            QQC2.ButtonGroup.group: themeChoices
            onToggled: page.cfg_theme = "dark"
        }
        QQC2.RadioButton {
            text: "Transparent"
            checked: page.cfg_theme === "transparent"
            QQC2.ButtonGroup.group: themeChoices
            onToggled: page.cfg_theme = "transparent"
        }

        RowLayout {
            Kirigami.FormData.label: "Transparency:"

            QQC2.Slider {
                id: slider

                from: 0
                to: page.maximum
                stepSize: 5
                snapMode: QQC2.Slider.SnapAlways
                value: page.cfg_transparency
                Accessible.name: "Transparency"
                // As in the popover, moving the slider switches to the theme it sets (spec 7.7.6).
                onMoved: {
                    page.cfg_transparency = Math.round(value)
                    page.cfg_theme = "transparent"
                }
            }
            QQC2.Label {
                text: Math.round(slider.value) + " %"
            }
        }
        QQC2.Label {
            text: "Switches to the transparent theme"
            font: Kirigami.Theme.smallFont
            opacity: 0.75
        }
    }
}
