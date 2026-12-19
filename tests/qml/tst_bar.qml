import QtQuick
import QtTest
import "../../plasmoid/io.github.tokenoia/contents/ui"
import "../../plasmoid/io.github.tokenoia/contents/ui/palette.js" as Palette

TestCase {
    id: tc
    name: "Bar"
    // Shown (TestCase hides itself by default), so items count as visible and the pointer reaches them.
    visible: true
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
        var b = make({used: 34, pace: 46})
        b.y = 60   // room above the bar for the tip
        var want = "Even pace: 46 % of this window has passed"
        verify(!b.paceTipVisible)
        mouseMove(b, b.paceX, b.barHeight / 2)
        tryVerify(function () { return b.paceTipVisible }, 2000, "the pointer rests on the tick")
        verify(shownText(b, want) !== null)
        mouseMove(tc, tc.width - 1, tc.height - 1)
        tryVerify(function () { return !b.paceTipVisible }, 2000, "the pointer left the tick")
        compare(shownText(b, want), null)
    }

    function test_pace_tooltip_switched_off() {
        var b = make({used: 34, pace: 46, paceTipEnabled: false})
        mouseMove(b, b.paceX, b.barHeight / 2)
        wait(50)
        verify(!b.paceTipVisible)
        mouseMove(tc, tc.width - 1, tc.height - 1)
    }

    function test_height() {
        compare(make({}).height, 8)
        compare(make({barHeight: 6}).height, 6)
    }
}
