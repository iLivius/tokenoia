// The desktop picture for the docs, docs/assets/desktop.png: the widget on the desktop in the Transparent theme at
// 60 %, its own background and the Cockpit cards over a flat two-tone backdrop drawn here (sky and hills, no photo),
// so the see-through shows. From the sample view. make docs-images runs this file and make test-qml never does; it
// checks nothing, it only takes the picture.
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Shapes
import QtTest
import "../../plasmoid/io.github.tokenoia/contents/ui"
import "../../plasmoid/io.github.tokenoia/contents/ui/palette.js" as Palette
import "../../plasmoid/io.github.tokenoia/contents/ui/format.js" as Format

Item {
    id: rootItem

    width: 1400
    height: 2000

    property var view: null
    // The clock the sample was made for, so countdowns and pace marks come out the same at every run.
    readonly property real nowMs: Format.parseIso("2026-11-28T10:04:00Z")
    readonly property var pal: Palette.resolve("transparent", true, 60)

    Component.onCompleted: {
        const request = new XMLHttpRequest()
        request.open("GET", Qt.resolvedUrl("../../tests/fixtures/view_sample.json"), false)
        request.send()
        view = JSON.parse(request.responseText)
    }

    // Drawn at twice its size, so it stays sharp on HiDPI screens; the pages show it at half.
    Item {
        id: shot
        width: scene.width * 2
        height: scene.height * 2

        Rectangle {
            id: scene
            scale: 2
            transformOrigin: Item.TopLeft
            width: 640
            height: card.height + 96
            color: "#3b5b8c"
            clip: true

            // The hills cross behind the card, so the picture shows what lies under the glass.
            Shape {
                anchors.fill: parent
                ShapePath {
                    fillColor: "#16324a"
                    strokeColor: "transparent"
                    startX: 0
                    startY: scene.height * 0.62
                    PathQuad { x: scene.width; y: scene.height * 0.48; controlX: scene.width * 0.5; controlY: scene.height * 0.30 }
                    PathLine { x: scene.width; y: scene.height }
                    PathLine { x: 0; y: scene.height }
                    PathLine { x: 0; y: scene.height * 0.62 }
                }
            }

            // The desktop widget's own background, as FullView draws it: a 12 px radius and a 1 px border.
            Rectangle {
                id: card
                x: (scene.width - width) / 2
                y: 48
                width: 410
                height: column.implicitHeight + 24
                radius: 12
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
                            look: "cockpit"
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
                        look: "cockpit"
                        pal: rootItem.pal
                    }
                }
            }
        }
    }

    TestCase {
        name: "DocsDesktop"
        when: windowShown

        function test_desktop() {
            wait(300)
            const path = Qt.resolvedUrl("../../docs/assets/desktop.png").toString().replace(/^file:\/\//, "")
            // save() returns nothing; it throws when the file can't be written.
            grabImage(shot).save(path)
        }
    }
}
