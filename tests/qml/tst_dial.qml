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

    // The label under the digits: 11 px on the widget's 104 px dials and smaller ones, in step with larger ones.
    function test_label_size() {
        for (var c of [[104, 11], [60, 11], [132, 14]]) {
            var d = make({size: c[0], face: true, ticks: true, used: 34, label: "5h"})
            var label = null
            for (var i = 0; i < d.children.length; i++)
                if (d.children[i].text === "5h")
                    label = d.children[i]
            verify(label !== null, "size " + c[0])
            compare(label.font.pixelSize, c[1], "size " + c[0])
        }
    }

    // The first item under item for which test holds, or null.
    function under(item, test) {
        if (test(item))
            return item
        for (var i = 0; i < item.children.length; i++) {
            var found = under(item.children[i], test)
            if (found)
                return found
        }
        return null
    }

    // A per-model window's long name stays inside the face, and its two windows still read apart.
    function test_long_labels_stay_in_the_dial() {
        for (var size of [104, 132]) {
            for (var name of ["weekly · Sonnet", "GPT-5.3-Codex-Spark · 5-hour", "GPT-5.3-Codex-Spark · Weekly"]) {
                var d = make({size: size, face: true, ticks: true, used: 85, label: name})
                var label = under(d, function (i) { return /Sonnet|Spark/.test(i.text || "") })
                verify(label !== null, name)
                verify(label.contentWidth <= size * 0.82 + 1, name + " at " + size + " px: " + label.contentWidth)
                verify(!label.truncated, name)
                verify(label.y + label.height <= size, name + " at " + size + " px ends inside the face")
            }
        }
    }

    // The digits fit between the ticks at 0 and 100, whose inner ends lie at 30 degrees below the centre's level, in a
    // wide font too: DejaVu Sans is the default where no other font is installed, as in CI. They keep their usual size
    // where that fits, and shrink no more than they must.
    function test_the_digits_clear_the_ticks_in_any_font() {
        var installed = Qt.fontFamilies()
        for (var family of ["the default", "DejaVu Sans", "DejaVu Sans Mono", "Noto Sans", "Lato"]) {
            if (family !== "the default" && installed.indexOf(family) < 0)
                continue
            for (var size of [104, 132]) {
                for (var used of [7, 82, 100]) {
                    var d = make({size: size, face: true, ticks: true, used: used})
                    var digits = under(d, function (i) { return i.objectName === "digits" })
                    if (family !== "the default")
                        digits.family = family
                    var tick = under(d, function (i) { return i.major === true })
                    var gap = 2 * (tick.rad - tick.len) * Math.cos(Math.PI / 6)
                    var what = used + "% in " + family + " at " + size + " px: " + digits.implicitWidth + " in " + gap
                    verify(digits.implicitWidth <= gap + 2, what)
                    verify(digits.fs === digits.usualFs || digits.implicitWidth > gap - 4, what + ", too small")
                }
            }
        }
    }

    // Without a reset time there is no pace, and nothing of its marker cuts into the amber band at 3 o'clock.
    function test_no_pace_leaves_the_band_whole() {
        var d = make({size: 132, face: true, ticks: true, used: 0, pace: null, thresholds: [80, 95]})
        waitForRendering(d)
        var shot = grabImage(d)
        var x = Math.round(d.c + d.r + d.sw / 2 + 2.5) - 1
        var amber = shot.pixel(x, 56)   // on the band, clear of 3 o'clock
        for (var y = 60; y <= 72; y++) {
            var p = shot.pixel(x, y)
            verify(Math.abs(p.r - amber.r) + Math.abs(p.g - amber.g) + Math.abs(p.b - amber.b) < 0.45,
                   "x " + x + ", y " + y + ": " + p + ", the band " + amber)
        }
    }

    // Qt smooths a rotated Rectangle only when asked: without it the ticks are steps on a real graphics card.
    function test_ticks_are_smooth() {
        var d = make({size: 132, face: true, ticks: true, used: 34})
        var ticks = d.children.filter(function (i) { return i.major !== undefined })
        compare(ticks.length, 11)
        for (var t of ticks)
            verify(t.antialiasing)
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
