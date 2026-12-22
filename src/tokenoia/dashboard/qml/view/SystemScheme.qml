// Whether the System theme is dark: Qt's colour scheme, and while Qt can't tell (Unknown, as before its platform
// theme has heard from the desktop portal), the portal's answer that the dashboard read before its first frame
// (hintDark). Pure QtQml.
import QtQml

QtObject {
    property bool hintDark: false
    // Qt's colour scheme, a Qt.ColorScheme value. It follows Qt; the tests set it, since what Qt reports depends on
    // the platform.
    property int colorScheme: Qt.styleHints.colorScheme
    readonly property bool isDark: colorScheme === Qt.ColorScheme.Dark
                                   || (colorScheme === Qt.ColorScheme.Unknown && hintDark)
}
