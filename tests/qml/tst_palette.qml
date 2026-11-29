import QtQuick
import QtTest
import "../../plasmoid/io.github.tokenoia/contents/ui/palette.js" as Palette

TestCase {
    name: "Palette"

    function test_resolve() {
        compare(Palette.resolve("system", true, 0).bg, "#16181d")
        compare(Palette.resolve("system", false, 0).bg, "#ffffff")
        compare(Palette.resolve("light", true, 0).bg, "#ffffff")
        compare(Palette.resolve("dark", false, 0).bg, "#16181d")
        compare(Palette.resolve("transparent", false, 75).bg, "#400e1016")
        compare(Palette.resolve("transparent", false, 0).bg, "#ff0e1016")
        compare(Palette.resolve("transparent", false, 75).tx, "#ffffff")
    }

    // An exact half rounds up: at 90 % the opacity is 0.1, and 25.5 of 255 makes 0x1a.
    function test_resolve_rounds_halves_up() {
        compare(Palette.resolve("transparent", false, 90).bg, "#1a0e1016")
        compare(Palette.resolve("transparent", false, 70).bg, "#4d0e1016")
        compare(Palette.resolve("transparent", false, 100).bg, "#000e1016")
    }

    function test_fill_and_text() {
        var light = Palette.resolve("light", false, 0)
        compare(Palette.fill("normal", light), "#1f6feb")
        compare(Palette.fill("warn", light), "#f0a020")
        compare(Palette.fill("critical", light), "#e5484d")
        compare(Palette.fill("bogus", light), "#1f6feb")
        compare(Palette.text("normal", light), "#1c1f24")
        compare(Palette.text("warn", light), "#b45f00")
        compare(Palette.text("critical", light), "#cf2e2e")
        compare(Palette.text("bogus", light), "#1c1f24")
        var dark = Palette.resolve("dark", false, 0)
        compare(Palette.fill("critical", dark), "#ff5d52")
        compare(Palette.text("critical", dark), "#ff5d52")
    }

    function test_opaque() {
        compare(Palette.opaque(Palette.resolve("transparent", false, 90).bg), "#0e1016")
        compare(Palette.opaque("#ffffff"), "#ffffff")
    }

    function test_popupTint() {
        compare(Palette.popupTint(90), "#73161820")
        compare(Palette.popupTint(0), "#ff161820")
    }
}
