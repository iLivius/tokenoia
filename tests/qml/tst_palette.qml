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

    // The dashboard window's keys, from its mockup: the window, a card's fill and border, and a Cockpit card's fill.
    function test_dashboard_keys() {
        var want = {
            light: {win: "#eff0f1", card: "#ffffff", cardBd: "#d3d7dc", cockpitCard: "#ffffff"},
            dark: {win: "#16181d", card: "#1e2127", cardBd: "#2c3139", cockpitCard: "#101216"},
            transparent: {win: "#990e1016", card: "#12ffffff", cardBd: "#24ffffff", cockpitCard: "#12ffffff"}
        }
        for (var theme in want)
            for (var key in want[theme])
                compare(Palette.resolve(theme, false, 40)[key], want[theme][key], theme + "." + key)
        compare(Palette.resolve("system", true, 40).win, "#16181d")
        compare(Palette.resolve("system", false, 40).win, "#eff0f1")
    }

    // In the Transparent theme the window's background is bg: both follow the transparency.
    function test_transparent_win_is_bg() {
        var pal = Palette.resolve("transparent", false, 40)
        compare(pal.win, "#990e1016")
        compare(pal.win, pal.bg)
        compare(Palette.resolve("transparent", false, 90).win, "#1a0e1016")
        compare(Palette.resolve("transparent", false, 0).win, "#ff0e1016")
    }
}
