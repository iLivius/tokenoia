import QtQuick
import QtTest
import "../../plasmoid/io.github.tokenoia/contents/ui"
import "../../plasmoid/io.github.tokenoia/contents/ui/palette.js" as Palette

TestCase {
    id: tc
    name: "Dial"
    // Shown (TestCase hides itself by default), so items count as visible and the pointer reaches them.
    visible: true
    width: 200
    height: 200
    when: windowShown

    property var light: Palette.resolve("light", false, 0)

    Component {
        id: dialC
        Dial { pal: tc.light }
    }

    function make(props) {
        var d = createTemporaryObject(dialC, tc, props)
        verify(d !== null)
        return d
    }

    function test_value_angle() {
        compare(make({used: 0}).valueAngle, 150)
        compare(make({used: 50}).valueAngle, 270)
        compare(make({used: 100}).valueAngle, 390)
        compare(make({used: 120}).valueAngle, 390)
        compare(make({used: -5}).valueAngle, 150)
    }

    function test_pace_angle() {
        compare(make({used: 10, pace: null}).paceAngle, null)
        fuzzyCompare(make({used: 10, pace: 46}).paceAngle, 260.4, 1e-9)
    }

    function test_fill_color() {
        compare(make({level: "normal"}).fillColor, "#1f6feb")
        compare(make({level: "warn"}).fillColor, "#f0a020")
        compare(make({level: "critical"}).fillColor, "#e5484d")
    }

    function test_accessible_name() {
        var d = make({accessibleName: "Claude 5 h window, 82 % used"})
        compare(d.Accessible.name, "Claude 5 h window, 82 % used")
    }

    function test_pace_tooltip() {
        compare(make({pace: 46}).paceTooltip, "Even pace: 46 % of this window has passed")
        compare(make({pace: null}).paceTooltip, "")
    }

    function test_digits() {
        compare(make({used: 82, level: "warn"}).digitsText, "82")
        compare(make({used: 82.4}).digitsText, "82")
        compare(make({used: 82.5}).digitsText, "83")   // halves up, as the tray label and the row texts round
    }

    // The first shown Text under item whose text is `want`, or null.
    function shownText(item, want) {
        if (item.text === want && item.visible)
            return item
        for (var i = 0; i < item.children.length; i++) {
            var found = shownText(item.children[i], want)
            if (found)
                return found
        }
        return null
    }

    function test_pace_tooltip_on_hover() {
        var d = make({size: 104, face: true, ticks: true, used: 30, pace: 46})
        var want = "Even pace: 46 % of this window has passed"
        verify(!d.paceTipVisible)
        compare(shownText(d, want), null)
        mouseMove(d, d.paceMarker.x, d.paceMarker.y)
        tryVerify(function () { return d.paceTipVisible }, 2000, "the pointer rests on the marker")
        verify(shownText(d, want) !== null)
        mouseMove(tc, tc.width - 1, tc.height - 1)
        tryVerify(function () { return !d.paceTipVisible }, 2000, "the pointer left the marker")
        compare(shownText(d, want), null)
    }

    function test_pace_tooltip_switched_off() {
        // The panel turns it off: Plasma shows its own tooltip there, and a tip drawn inside the panel is cut off.
        var d = make({size: 30, mini: true, used: 30, pace: 46, paceTipEnabled: false})
        mouseMove(d, d.paceMarker.x, d.paceMarker.y)
        wait(50)
        verify(!d.paceTipVisible)
        mouseMove(tc, tc.width - 1, tc.height - 1)
    }

    // Amber from the lowest threshold to the highest, red from the highest to 100; none without thresholds or ticks.
    function test_threshold_bands() {
        function bands(props) {
            var d = make(props)
            return [d.amberStart, d.amberSweep, d.redStart, d.redSweep]
        }
        function near(got, want) {
            compare(got.length, want.length)
            for (var i = 0; i < want.length; i++)
                fuzzyCompare(got[i], want[i], 1e-9, "band value " + i + " of " + JSON.stringify(got))
        }
        near(bands({ticks: true, thresholds: [80, 95]}), [342, 36, 378, 12])
        near(bands({ticks: true, thresholds: [90]}), [366, 0, 366, 24])
        near(bands({ticks: true, thresholds: [50, 80, 95]}), [270, 108, 378, 12])
        near(bands({ticks: true, thresholds: [95, 50]}), [270, 108, 378, 12])
        compare(bands({ticks: true, thresholds: []})[1], 0)
        compare(bands({ticks: true, thresholds: []})[3], 0)
        compare(bands({ticks: false, thresholds: [80, 95]})[1], 0)
        compare(bands({ticks: false, thresholds: [80, 95]})[3], 0)
    }

    function test_height_grows_with_face() {
        var plain = make({size: 104})
        var face = make({size: 104, face: true})
        compare(face.height, 104)
        verify(plain.height < 104)
    }
}
