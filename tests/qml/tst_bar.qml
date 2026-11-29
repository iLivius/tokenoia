import QtQuick
import QtTest
import "../../plasmoid/io.github.tokenoia/contents/ui"
import "../../plasmoid/io.github.tokenoia/contents/ui/palette.js" as Palette

TestCase {
    id: tc
    name: "Bar"
    width: 300
    height: 100
    when: windowShown

    property var light: Palette.resolve("light", false, 0)

    Component {
        id: barC
        Bar { pal: tc.light; width: 200 }
    }

    function make(props) {
        var b = createTemporaryObject(barC, tc, props)
        verify(b !== null)
        return b
    }

    function test_bar_geometry() {
        var b = make({used: 34, pace: 46})
        fuzzyCompare(b.fillFraction, 0.34, 1e-9)
        compare(b.paceX, 92)
        compare(make({used: 150}).fillFraction, 1)
        compare(make({used: 20}).paceX, -1)
        compare(make({used: 20, pace: null}).paceX, -1)
    }

    function test_accessible_name() {
        compare(make({accessibleName: "Weekly, 34 % used"}).Accessible.name, "Weekly, 34 % used")
    }

    function test_pace_tooltip() {
        compare(make({pace: 46}).paceTooltip, "Even pace: 46 % of this window has passed")
    }

    function test_height() {
        compare(make({}).height, 8)
        compare(make({barHeight: 6}).height, 6)
    }
}
