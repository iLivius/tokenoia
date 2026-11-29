import QtQuick
import QtTest
import "../../plasmoid/io.github.tokenoia/contents/ui"
import "../../plasmoid/io.github.tokenoia/contents/ui/palette.js" as Palette

TestCase {
    id: tc
    name: "Dial"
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

    function test_height_grows_with_face() {
        var plain = make({size: 104})
        var face = make({size: 104, face: true})
        compare(face.height, 104)
        verify(plain.height < 104)
    }
}
