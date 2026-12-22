import QtQuick
import QtTest
import "../../src/tokenoia/dashboard/qml/view"

// The System theme's light or dark. The enum is spelled Qt.ColorScheme.Dark, so this pins that it resolves in QML.
TestCase {
    id: tc
    name: "SystemScheme"

    Component { id: schemeC; SystemScheme {} }

    function make(props) {
        var s = createTemporaryObject(schemeC, tc, props)
        verify(s !== null)
        return s
    }

    function test_color_scheme_enum() {
        verify(Qt.ColorScheme !== undefined)
        compare(Qt.ColorScheme.Unknown, 0)
        compare(Qt.ColorScheme.Light, 1)
        compare(Qt.ColorScheme.Dark, 2)
    }

    // Left alone, it reads Qt's own scheme, whatever this platform reports.
    function test_follows_qt() {
        var s = make({})
        compare(s.colorScheme, Qt.styleHints.colorScheme)
        compare(s.hintDark, false)
        compare(s.isDark, Qt.styleHints.colorScheme === Qt.ColorScheme.Dark)
    }

    // Qt's answer wins; the portal's hint counts only while Qt can't tell.
    function test_dark_light_and_unknown() {
        var s = make({colorScheme: Qt.ColorScheme.Dark})
        verify(s.isDark)
        s.hintDark = true
        verify(s.isDark)
        s.colorScheme = Qt.ColorScheme.Light
        verify(!s.isDark)
        s.colorScheme = Qt.ColorScheme.Unknown
        verify(s.isDark)
        s.hintDark = false
        verify(!s.isDark)
    }

    function test_unknown_with_the_hint_is_dark() {
        verify(make({colorScheme: Qt.ColorScheme.Unknown, hintDark: true}).isDark)
        verify(!make({colorScheme: Qt.ColorScheme.Unknown, hintDark: false}).isDark)
        verify(!make({colorScheme: Qt.ColorScheme.Light, hintDark: true}).isDark)
    }
}
