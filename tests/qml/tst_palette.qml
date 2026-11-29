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

    function test_fill_and_text() {
        var light = Palette.resolve("light", false, 0)
        compare(Palette.fill("ok", light), "#1f6feb")
        compare(Palette.fill("warn", light), "#f0a020")
        compare(Palette.fill("crit", light), "#e5484d")
        compare(Palette.text("ok", light), "#1c1f24")
        compare(Palette.text("warn", light), "#b45f00")
        compare(Palette.text("crit", light), "#cf2e2e")
    }

    function test_popupTint() {
        compare(Palette.popupTint(90), "#73161820")
        compare(Palette.popupTint(0), "#ff161820")
    }
}
