// The widget's settings: one page with the menus' look, theme and transparency choices. Its source is found under
// contents/ui. Spec: docs/superpowers/specs/2026-11-29-tokenoia-phase2-glance-design.md 8.4.
import org.kde.plasma.configuration

ConfigModel {
    ConfigCategory {
        name: "Appearance"
        icon: "preferences-desktop-color"
        source: "ConfigAppearance.qml"
    }
}
