// The panel pictures for the docs: docs/assets/panel.png, a dark panel for dark pages, and panel-light.png, a light one
// for light pages. They show the readout CompactView draws in the Cockpit look, each provider's glyph and then a 30 px
// mini dial per glance meter, from the sample view. make docs-images runs this file and make test-qml never does; it
// checks nothing, it only takes the pictures.
pragma ComponentBehavior: Bound

import QtQuick
import QtTest
import "../../plasmoid/io.github.tokenoia/contents/ui"
import "../../plasmoid/io.github.tokenoia/contents/ui/palette.js" as Palette
import "../../plasmoid/io.github.tokenoia/contents/ui/format.js" as Format

Item {
    id: rootItem

    width: 800
    height: 120

    property var view: null
    // The clock the sample was made for, so the pace notches come out the same at every run.
    readonly property real nowMs: Format.parseIso("2026-11-28T10:04:00Z")
    // The theme drawn now: "dark" or "light".
    property string theme: "dark"
    readonly property var pal: Palette.resolve(theme, false, 0)

    Component.onCompleted: {
        const request = new XMLHttpRequest()
        request.open("GET", Qt.resolvedUrl("../../tests/fixtures/view_sample.json"), false)
        request.send()
        view = JSON.parse(request.responseText)
    }

    // Drawn at twice its size, so it stays sharp on HiDPI screens; the pages show it at half.
    Item {
        id: shot
        width: strip.width * 2
        height: strip.height * 2

        // A strip as tall as the dials, like a 30 px panel. The glyph tints and the spacing follow CompactView.
        Rectangle {
            id: strip
            scale: 2
            transformOrigin: Item.TopLeft
            width: row.implicitWidth + 24
            height: 30
            color: rootItem.pal.win

            Row {
                id: row
                x: 12
                anchors.verticalCenter: parent.verticalCenter
                spacing: 12

                Repeater {
                    model: rootItem.view ? rootItem.view.providers : []

                    Row {
                        id: block
                        required property var modelData
                        readonly property var provider: modelData
                        spacing: 7

                        Glyph {
                            anchors.verticalCenter: parent.verticalCenter
                            letter: block.provider.glyph
                            tint: block.provider.glyph === "X" ? "#2f8a73" : "#c4673f"
                            badge: (rootItem.view.items || []).some(function (i) { return i.provider === block.provider.id && i.hot })
                        }

                        Row {
                            anchors.verticalCenter: parent.verticalCenter
                            spacing: 2

                            Repeater {
                                model: (block.provider.meters || []).filter(function (m) { return m.glance })
                                Dial {
                                    required property var modelData
                                    size: 30
                                    mini: true
                                    used: modelData.used
                                    pace: Format.pace(Format.parseIso(modelData.starts_at), Format.parseIso(modelData.resets_at),
                                                      rootItem.nowMs)
                                    level: modelData.level || "normal"
                                    pal: rootItem.pal
                                    paceTipEnabled: false
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    TestCase {
        name: "DocsPanel"
        when: windowShown

        function test_panel_data() {
            return [{tag: "dark", name: "panel.png"}, {tag: "light", name: "panel-light.png"}]
        }

        function test_panel(data) {
            rootItem.theme = data.tag
            wait(300)
            const path = Qt.resolvedUrl("../../docs/assets/" + data.name).toString().replace(/^file:\/\//, "")
            // save() returns nothing; it throws when the file can't be written.
            grabImage(shot).save(path)
        }
    }
}
