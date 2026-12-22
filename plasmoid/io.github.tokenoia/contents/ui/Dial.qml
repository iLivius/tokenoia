// The usage dial: a 240 degree ring (150 to 390 degrees, clockwise from 3 o'clock), drawn from the
// mockups' DIAL geometry. Pure QtQuick + Shapes so qmltestrunner loads it without Plasma; colours come
// from the palette object in `pal`. The even-pace marker shows its tooltip on hover, drawn here rather
// than with Controls' ToolTip.
import QtQuick
import QtQuick.Shapes
import "palette.js" as Palette

Item {
    id: root

    property real size: 104
    property real used: 0          // percent of the window used
    property var pace: null        // percent of the window elapsed, or null
    property string level: "normal"
    property var thresholds: [80, 95]
    property var pal
    property bool mini: false
    property bool face: false
    property bool ticks: false
    property bool needle: false
    property string label: ""
    property string accessibleName: ""
    // The even-pace tooltip; the panel turns it off, where Plasma shows its own tooltip and a tip drawn inside the
    // panel would be cut off at its edge.
    property bool paceTipEnabled: true

    readonly property real clampedUsed: Math.max(0, Math.min(100, used))
    readonly property real valueAngle: 150 + 2.4 * clampedUsed
    readonly property var paceAngle: (pace === null || pace === undefined) ? null : 150 + 2.4 * pace
    readonly property color fillColor: Palette.fill(level, pal)
    readonly property string paceTooltip: paceAngle === null ? "" : "Even pace: " + Math.round(pace) + " % of this window has passed"
    readonly property bool paceHovered: paceHover.hovered
    readonly property bool paceTipVisible: paceTipEnabled && paceHovered && paceTooltip !== ""
    readonly property string digitsText: String(Math.round(used))
    // The text shadow FullView gives the Transparent theme on its own background: from 70 % transparency up it puts
    // the shadow's colour in pal.shadow.
    readonly property int textStyle: pal && pal.shadow ? Text.Raised : Text.Normal
    readonly property color textStyleColor: pal && pal.shadow ? pal.shadow : "transparent"

    // Geometry, as in the mockup.
    readonly property real c: size / 2
    readonly property real sw: Math.max(3, size * 0.075)
    readonly property real r: size / 2 - sw / 2 - (face ? size * 0.13 : mini ? 1.5 : size * 0.07)
    readonly property real a0: paceAngle === null ? 0 : paceAngle * Math.PI / 180
    readonly property bool loud: level !== "normal"
    // The centre of the even-pace marker's hover area, just outside the ring.
    readonly property real paceReach: r + sw / 2 + Math.max(3.5, size * 0.05)
    readonly property point paceMarker: Qt.point(c + Math.cos(a0) * paceReach, c + Math.sin(a0) * paceReach)
    // The threshold bands: amber from the lowest threshold to the highest, red from the highest to 100. So one
    // threshold draws red alone, and there are none without thresholds, or without ticks (mini and plain dials).
    readonly property bool hasBands: ticks && !!thresholds && thresholds.length > 0
    readonly property real amberStart: hasBands ? pct(Math.min.apply(null, thresholds)) : 0
    readonly property real redStart: hasBands ? pct(Math.max.apply(null, thresholds)) : 0
    readonly property real amberSweep: hasBands ? redStart - amberStart : 0
    readonly property real redSweep: hasBands ? 390 - redStart : 0

    width: size
    height: face ? size : Math.ceil(c + r * 0.5 + sw / 2 + (mini ? 1.5 : size * 0.12))
    // Over its neighbours while its tooltip shows.
    z: paceTipVisible ? 1 : 0

    Accessible.role: Accessible.Graphic
    Accessible.name: accessibleName

    function pct(p) { return 150 + 2.4 * Math.max(0, Math.min(100, p)) }

    // Bezel disc for the "face" variant.
    Rectangle {
        visible: root.face
        x: 1; y: 1
        width: root.size - 2; height: width; radius: width / 2
        color: root.pal.face
        border.color: root.pal.bez
        border.width: 1.5
    }

    Shape {
        anchors.fill: parent
        preferredRendererType: Shape.CurveRenderer

        // Track.
        ShapePath {
            strokeColor: root.pal.tr
            strokeWidth: root.sw
            fillColor: "transparent"
            capStyle: ShapePath.RoundCap
            PathAngleArc {
                centerX: root.c; centerY: root.c; radiusX: root.r; radiusY: root.r
                startAngle: 150; sweepAngle: 240
            }
        }
        // Threshold bands just outside the ring.
        ShapePath {
            strokeColor: root.pal.waf
            strokeWidth: 2
            fillColor: "transparent"
            PathAngleArc {
                centerX: root.c; centerY: root.c; radiusX: root.r + root.sw / 2 + 2.5; radiusY: radiusX
                startAngle: root.amberStart
                sweepAngle: root.amberSweep
            }
        }
        ShapePath {
            strokeColor: root.pal.crf
            strokeWidth: 2
            fillColor: "transparent"
            PathAngleArc {
                centerX: root.c; centerY: root.c; radiusX: root.r + root.sw / 2 + 2.5; radiusY: radiusX
                startAngle: root.redStart
                sweepAngle: root.redSweep
            }
        }
        // Value arc.
        ShapePath {
            strokeColor: root.fillColor
            strokeWidth: root.clampedUsed > 0 ? root.sw : 0
            fillColor: "transparent"
            capStyle: ShapePath.RoundCap
            PathAngleArc {
                centerX: root.c; centerY: root.c; radiusX: root.r; radiusY: root.r
                startAngle: 150; sweepAngle: root.valueAngle - 150
            }
        }
        // Even-pace triangle, outside the ring, pointing in.
        ShapePath {
            id: tri
            readonly property real ts: Math.max(3.5, root.size * 0.05)
            readonly property real ro: root.r + root.sw / 2
            readonly property real ux: Math.cos(root.a0)
            readonly property real uy: Math.sin(root.a0)
            readonly property real bx: root.c + ux * (ro + ts * 1.7)
            readonly property real by: root.c + uy * (ro + ts * 1.7)
            strokeColor: root.face && root.paceAngle !== null ? root.pal.face : "transparent"
            strokeWidth: 1
            fillColor: (root.paceAngle === null || root.mini) ? "transparent" : root.pal.pace
            startX: root.c + ux * (ro - 1); startY: root.c + uy * (ro - 1)
            PathLine { x: tri.bx - tri.uy * tri.ts; y: tri.by + tri.ux * tri.ts }
            PathLine { x: tri.bx + tri.uy * tri.ts; y: tri.by - tri.ux * tri.ts }
            PathLine { x: tri.startX; y: tri.startY }
        }
        // Mini variant: a notch across the ring.
        ShapePath {
            id: notch
            readonly property real ux: Math.cos(root.a0)
            readonly property real uy: Math.sin(root.a0)
            strokeColor: (root.paceAngle !== null && root.mini) ? root.pal.pace : "transparent"
            strokeWidth: 2
            fillColor: "transparent"
            startX: root.c + ux * (root.r - root.sw / 2 - 1); startY: root.c + uy * (root.r - root.sw / 2 - 1)
            PathLine { x: root.c + notch.ux * (root.r + root.sw / 2 + 1.5); y: root.c + notch.uy * (root.r + root.sw / 2 + 1.5) }
        }
        // Needle.
        ShapePath {
            id: nd
            readonly property real va: root.valueAngle * Math.PI / 180
            strokeColor: root.needle ? root.pal.tx : "transparent"
            strokeWidth: 2.2
            fillColor: "transparent"
            capStyle: ShapePath.RoundCap
            startX: root.c; startY: root.c
            PathLine {
                x: root.c + Math.cos(nd.va) * (root.r - root.sw / 2 - 5)
                y: root.c + Math.sin(nd.va) * (root.r - root.sw / 2 - 5)
            }
        }
    }

    // Ticks every 10 %, longer at 0, 50 and 100.
    Repeater {
        model: root.ticks ? 11 : 0
        Rectangle {
            readonly property bool major: index % 5 === 0
            readonly property real ang: root.pct(index * 10)
            readonly property real len: root.size * (major ? 0.07 : 0.04)
            readonly property real rad: root.r - root.sw / 2 - 2
            width: len; height: major ? 1.6 : 1
            color: root.pal.tick
            antialiasing: true   // Qt smooths a rotated Rectangle's edges only when asked
            // Centre of the tick, rotated so its length runs along the radius.
            x: root.c + Math.cos(ang * Math.PI / 180) * (rad - len / 2) - width / 2
            y: root.c + Math.sin(ang * Math.PI / 180) * (rad - len / 2) - height / 2
            rotation: ang
        }
    }

    // Needle hub.
    Rectangle {
        visible: root.needle
        readonly property real d: root.size * 0.09
        x: root.c - d / 2; y: root.c - d / 2; width: d; height: d; radius: d / 2
        color: root.pal.bez
        border.color: root.pal.tx
        border.width: 1.5
    }

    // The digits: "82%" (just "82" on the mini dial). "100%" is drawn smaller, clear of the ticks at 0 and 100, and in
    // a wide font, such as DejaVu Sans, every number shrinks as far as it must to clear them.
    Text {
        id: digits
        objectName: "digits"
        // The metrics below read this, not font.family: that one notifies with the size too, which they set.
        property string family: Qt.application.font.family
        readonly property bool wide: root.digitsText.length > 2
        readonly property real usualFs: Math.round(root.size * (root.needle || wide ? 0.17 : 0.22))
        readonly property real usualPfs: Math.round(root.size * (wide ? 0.08 : root.needle ? 0.09 : 0.11))
        // Between the inner ends of those ticks. They lie just under the digits, so 2 px more still clear them.
        readonly property real room: 2 * (root.r - root.sw / 2 - 2 - root.size * 0.07) * Math.cos(Math.PI / 6) + 2
        readonly property real usualWidth: numberSize.advanceWidth + percentSize.advanceWidth
        readonly property real fit: root.ticks && usualWidth > room ? room / usualWidth : 1
        readonly property real fs: root.mini ? 11 : Math.floor(usualFs * fit)
        readonly property real pfs: Math.floor(usualPfs * fit)
        readonly property real base: root.mini ? root.c + 4 : root.needle ? root.c + root.r * 0.52 : root.c + root.size * 0.07
        x: 0; width: root.size
        y: base - fs * 0.78
        horizontalAlignment: Text.AlignHCenter
        textFormat: Text.RichText
        font.family: family
        font.pixelSize: fs
        font.weight: Font.Medium
        color: root.loud ? Palette.text(root.level, root.pal) : root.pal.tx
        style: root.textStyle
        styleColor: root.textStyleColor
        text: root.mini ? root.digitsText
              : root.digitsText + "<span style='font-size:" + pfs + "px;color:" + root.pal.mu + "'>%</span>"
    }
    // The number and its "%" at their usual size.
    TextMetrics {
        id: numberSize
        font.family: digits.family
        font.pixelSize: digits.usualFs
        font.weight: Font.Medium
        text: root.digitsText
    }
    TextMetrics {
        id: percentSize
        font.family: digits.family
        font.pixelSize: digits.usualPfs
        font.weight: Font.Medium
        text: "%"
    }

    // The label under the digits: 11 px on the widget's 104 px dials, and in step with larger ones. On a dial with a
    // face, whose lower part is free, a per-model window's ("weekly · Fable") takes a second line, and one that is
    // still too wide shrinks to stay inside the bezel.
    Text {
        objectName: "label"
        visible: root.label !== ""
        readonly property real base: root.c + root.r * (root.needle ? 0.86 : 0.8)
        readonly property real fs: Math.max(11, Math.round(root.size * 0.105))
        width: root.size * (root.face ? 0.82 : 1)
        x: (root.size - width) / 2
        y: base - fs * 0.78
        horizontalAlignment: Text.AlignHCenter
        fontSizeMode: Text.HorizontalFit
        minimumPixelSize: 8
        lineHeight: 0.95
        textFormat: Text.PlainText
        font.pixelSize: fs
        color: root.pal.mu
        style: root.textStyle
        styleColor: root.textStyleColor
        text: root.face ? root.label.replace(" · ", "\n") : root.label
    }

    // Hover area on the even-pace marker.
    Item {
        id: paceArea
        visible: root.paceAngle !== null
        x: root.paceMarker.x - 8
        y: root.paceMarker.y - 8
        width: 16; height: 16
        HoverHandler { id: paceHover }
    }

    TextMetrics {
        id: tipMetrics
        font.pixelSize: 11
        text: root.paceTooltip
    }

    // The even-pace tooltip: a few px above the marker, centred on the dial and at most a little wider than it,
    // so it stays inside the card; longer text wraps.
    Rectangle {
        id: tip
        readonly property real textWidth: Math.min(Math.ceil(tipMetrics.advanceWidth), Math.max(root.width, 150) - 12)
        visible: root.paceTipVisible
        z: 1
        width: textWidth + 12
        height: tipText.implicitHeight + 8
        x: (root.width - width) / 2
        y: paceArea.y - 4 - height
        radius: 4
        color: Palette.opaque(root.pal.bg)
        border.width: 1
        border.color: root.pal.bd

        Text {
            id: tipText
            x: 6; y: 4
            width: tip.textWidth
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            font.pixelSize: 11
            color: root.pal.tx
            style: root.textStyle
            styleColor: root.textStyleColor
            text: root.paceTooltip
        }
    }
}
