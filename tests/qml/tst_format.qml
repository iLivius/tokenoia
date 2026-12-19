import QtQuick
import QtTest
import "../../plasmoid/io.github.tokenoia/contents/ui/format.js" as Format

TestCase {
    name: "Format"

    function readCases() {
        var xhr = new XMLHttpRequest()
        xhr.open("GET", Qt.resolvedUrl("../fixtures/countdown_cases.json"), false)
        xhr.send()
        return JSON.parse(xhr.responseText)
    }

    // The fixture holds seconds; the same cases feed the Python format_countdown test.
    function test_countdown_cases() {
        var cases = readCases()
        verify(cases.length > 0)
        for (var i = 0; i < cases.length; i++)
            compare(Format.countdown(cases[i][0] * 1000), cases[i][1], "seconds " + cases[i][0])
    }

    function test_pace() {
        var min = 60000
        fuzzyCompare(Format.pace(0, 300 * min, 139 * min), 46.3333, 0.001)
        compare(Format.pace(0, 300 * min, 400 * min), 100)
        compare(Format.pace(100 * min, 300 * min, 50 * min), 0)
        compare(Format.pace(null, 300 * min, 10 * min), null)
        compare(Format.pace(0, null, 10 * min), null)
    }

    function test_ago() {
        compare(Format.ago(40000), "40 s ago")
        compare(Format.ago(180000), "3 min ago")
        compare(Format.ago(7200000), "2 h ago")
    }

    function test_parseIso() {
        compare(Format.parseIso("2026-12-10T22:00:00Z"), Date.UTC(2026, 11, 10, 22, 0, 0))
        compare(Format.parseIso(null), null)
        compare(Format.parseIso("not a time"), null)
    }
}
