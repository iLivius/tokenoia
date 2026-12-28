// The popup pictures for the docs: docs/assets/popup-cockpit.png and popup-bars.png in the Dark theme, for dark pages,
// and popup-cockpit-light.png and popup-bars-light.png in the Light theme, for light ones. They show the popup's cards,
// list and legend, built from the widget's own parts and the sample view. make docs-images runs this file and
// make test-qml never does; it checks nothing, it only takes the pictures.
pragma ComponentBehavior: Bound

import QtQuick
import QtTest
import "../../plasmoid/io.github.tokenoia/contents/ui"
import "../../plasmoid/io.github.tokenoia/contents/ui/palette.js" as Palette
import "../../plasmoid/io.github.tokenoia/contents/ui/format.js" as Format

Item {
    id: rootItem

    width: 1900
    height: 1600

    property var view: null
    // The clock the sample was made for, so countdowns and pace marks come out the same at every run.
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

    // Each picture is drawn at twice its size, so it stays sharp on HiDPI screens; the pages show it at half.
    Row {
        spacing: 40

        Repeater {
            id: shots
            model: ["cockpit", "bars"]

            Item {
                id: shot
                required property string modelData
                readonly property string look: modelData
                width: frame.width * 2
                height: frame.height * 2

                // The popup on the docs' page colour in that theme, so the picture's edges melt into the page.
                Rectangle {
                    id: frame
                    scale: 2
                    transformOrigin: Item.TopLeft
                    width: popup.width + 32
                    height: popup.height + 32
                    color: rootItem.theme === "dark" ? "#0e1016" : rootItem.pal.bg

                    Rectangle {
                        id: popup
                        x: 16
                        y: 16
                        width: 410
                        height: column.implicitHeight + 24
                        radius: 10
                        color: rootItem.pal.bg
                        border.width: 1
                        border.color: rootItem.pal.bd

                        Column {
                            id: column
                            x: 12
                            y: 12
                            width: 386
                            spacing: 12

                            Repeater {
                                model: rootItem.view ? rootItem.view.providers : []
                                ProviderCard {
                                    required property var modelData
                                    width: 386
                                    provider: modelData
                                    look: shot.look
                                    pal: rootItem.pal
                                    thresholds: rootItem.view.thresholds
                                    nowMs: rootItem.nowMs
                                }
                            }
                            ItemsList {
                                width: 386
                                items: rootItem.view ? rootItem.view.items : []
                                pal: rootItem.pal
                                nowMs: rootItem.nowMs
                            }
                            Legend {
                                width: 386
                                look: shot.look
                                pal: rootItem.pal
                            }
                        }
                    }
                }
            }
        }
    }

    TestCase {
        name: "DocsPopup"
        when: windowShown

        function save(item, name) {
            const path = Qt.resolvedUrl("../../docs/assets/" + name).toString().replace(/^file:\/\//, "")
            // save() returns nothing; it throws when the file can't be written.
            grabImage(item).save(path)
        }

        function test_popups_data() {
            return [{tag: "dark", suffix: ""}, {tag: "light", suffix: "-light"}]
        }

        function test_popups(data) {
            rootItem.theme = data.tag
            wait(300)
            save(shots.itemAt(0), "popup-cockpit" + data.suffix + ".png")
            save(shots.itemAt(1), "popup-bars" + data.suffix + ".png")
        }
    }
}
