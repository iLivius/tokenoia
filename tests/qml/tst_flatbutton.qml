import QtQuick
import QtTest
import "../../src/tokenoia/dashboard/qml/view"
import "../../plasmoid/io.github.tokenoia/contents/ui/palette.js" as Palette

// The dashboard header's buttons: what assistive tools are told, and that a tap, Space, Return, Enter and the
// accessibility press action click an enabled button and nothing clicks a disabled one.
TestCase {
    id: tc
    name: "FlatButton"
    // Shown (TestCase hides itself by default), so the button can take focus and the pointer reaches it.
    visible: true
    width: 300
    height: 100
    when: windowShown

    property var pal: Palette.resolve("light", false, 0)

    Component { id: buttonC; FlatButton { pal: tc.pal } }
    SignalSpy { id: clicks; signalName: "clicked" }

    function make(props) {
        var b = createTemporaryObject(buttonC, tc, props)
        verify(b !== null)
        clicks.target = b
        clicks.clear()
        return b
    }

    function test_accessible_name_is_the_text() {
        var b = make({text: "Refresh", icon: "refresh"})
        compare(b.accessibleName, "Refresh")
        compare(b.Accessible.name, "Refresh")
        compare(b.Accessible.role, Accessible.Button)
        verify(b.Accessible.focusable)
        verify(b.activeFocusOnTab)
        b.text = "Refreshing…"
        compare(b.Accessible.name, "Refreshing…")
        compare(b.height, 28)
        verify(b.width > 28)
    }

    // The ⋮ button has no text: its name says what it opens, and it is square.
    function test_icon_only() {
        var b = make({icon: "dots", accessibleName: "Look, theme and transparency"})
        compare(b.Accessible.name, "Look, theme and transparency")
        compare(b.width, 28)
        compare(b.height, 28)
    }

    function test_keys_click() {
        var b = make({text: "Refresh", icon: "refresh"})
        b.forceActiveFocus()
        verify(b.activeFocus)
        keyClick(Qt.Key_Space)
        compare(clicks.count, 1)
        keyClick(Qt.Key_Return)
        compare(clicks.count, 2)
        keyClick(Qt.Key_Enter)
        compare(clicks.count, 3)
        // Other keys don't.
        keyClick(Qt.Key_A)
        keyClick(Qt.Key_Escape)
        compare(clicks.count, 3)
    }

    function test_tap_and_press_action() {
        var b = make({text: "Refresh", icon: "refresh"})
        mouseClick(b)
        compare(clicks.count, 1)
        b.Accessible.pressAction()
        compare(clicks.count, 2)
        // A right click isn't a click.
        mouseClick(b, b.width / 2, b.height / 2, Qt.RightButton)
        compare(clicks.count, 2)
    }

    function test_disabled_doesnt_click() {
        var b = make({text: "Refreshing…", icon: "refresh", enabled: false})
        b.forceActiveFocus()
        verify(!b.activeFocus)
        keyClick(Qt.Key_Space)
        keyClick(Qt.Key_Return)
        keyClick(Qt.Key_Enter)
        mouseClick(b)
        b.Accessible.pressAction()
        compare(clicks.count, 0)
        // Enabled again, it clicks.
        b.enabled = true
        mouseClick(b)
        compare(clicks.count, 1)
    }

    function test_focus_ring() {
        var b = make({text: "Refresh", icon: "refresh"})
        var ring = focusRing(b)
        verify(ring !== null)
        verify(!ring.visible)
        b.forceActiveFocus()
        verify(ring.visible)
        verify(Qt.colorEqual(ring.border.color, tc.pal.ok))
        compare(ring.border.width, 2)
    }

    // The Rectangle that draws the focus ring: the one with a 2 px border.
    function focusRing(b) {
        for (var i = 0; i < b.children.length; i++) {
            var c = b.children[i]
            if (c.border !== undefined && c.border.width === 2)
                return c
        }
        return null
    }
}
