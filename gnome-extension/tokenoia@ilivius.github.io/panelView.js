// What the top bar shows: the KDE widget's panel view (CompactView.qml, with Glyph.qml and the mini dial of Dial.qml),
// at the same sizes and in the same colours. Per provider, that is its letter on its tint, then a dial per window shown
// at a glance, or a dash while there is none. The numbers come from the service (_panel in src/tokenoia/tray_view.py).
// Nothing here needs GNOME Shell, so the tests draw it with gjs alone.

import Cairo from 'cairo';
import Pango from 'gi://Pango';
import PangoCairo from 'gi://PangoCairo';

const MARGIN = 1;           // around it all: the pace mark reaches 1 px out of a dial
const LETTER = 18;
const LETTER_GAP = 7;
const DIAL = 30;            // a dial's width
const DIAL_HEIGHT = 24;     // its ring is open at the bottom
const DIAL_GAP = 2;
const DASH = 8;
const PROVIDER_GAP = 12;
const RADIUS = 12;          // of the ring, to the middle of its stroke
const STROKE = 3;
export const HEIGHT = DIAL_HEIGHT + 2 * MARGIN;

const TINTS = {C: '#c4673f', X: '#2f8a73'};
const BADGE = '#ffb224';
// The widget's Dark and Light colours (palette.js), for a dark and a light top bar: the ring's by level, then the
// digits' from the first threshold on. Below it the digits have the top bar's own text colour, as the pace mark has.
const DARK = {
    normal: '#4cc2ff', warn: '#ffb224', critical: '#ff5d52', muted: '#9ba4b0',
    text: {warn: '#ffb224', critical: '#ff5d52'},
};
const LIGHT = {
    normal: '#1f6feb', warn: '#f0a020', critical: '#e5484d', muted: '#5d6570',
    text: {warn: '#b45f00', critical: '#cf2e2e'},
};
const TRACK_OPACITY = 0.24;   // of the text colour, as in the widget's Transparent theme

const dialsWidth = dials => dials.length ? dials.length * (DIAL + DIAL_GAP) - DIAL_GAP : DASH;

export function widthOf(providers) {
    return providers.reduce((width, {dials}) => width + LETTER + LETTER_GAP + dialsWidth(dials),
        2 * MARGIN + PROVIDER_GAP * Math.max(0, providers.length - 1));
}

// Draws the providers from the context's origin, widthOf(providers) wide and HEIGHT high. text is the top bar's text
// colour, as '#rrggbb', and family its font.
export function draw(cr, providers, text, family) {
    const [red, green, blue] = channels(text);
    const colours = 0.2126 * red + 0.7152 * green + 0.0722 * blue > 0.5 ? DARK : LIGHT;   // light text: a dark top bar
    cr.translate(MARGIN, MARGIN);
    let x = 0;
    for (const {letter, badge, dials} of providers) {
        drawLetter(cr, x, letter, badge, family);
        x += LETTER + LETTER_GAP;
        if (dials.length === 0) {
            setColour(cr, colours.muted);
            drawText(cr, '–', x + DASH / 2, DIAL_HEIGHT / 2, 12, Pango.Weight.NORMAL, family);
        }
        dials.forEach((dial, i) => drawDial(cr, x + i * (DIAL + DIAL_GAP), dial, colours, text, family));
        x += dialsWidth(dials) + PROVIDER_GAP;
    }
}

function drawLetter(cr, x, letter, badge, family) {
    const y = (DIAL_HEIGHT - LETTER) / 2;
    const corner = LETTER * 0.28;
    cr.newPath();
    [[1, 0], [1, 1], [0, 1], [0, 0]].forEach(([right, bottom], i) => cr.arc(
        x + (right ? LETTER - corner : corner), y + (bottom ? LETTER - corner : corner), corner,
        (i - 1) * Math.PI / 2, i * Math.PI / 2));
    cr.closePath();
    setColour(cr, TINTS[letter] ?? TINTS.C);
    cr.fill();
    setColour(cr, '#ffffff');
    drawText(cr, letter, x + LETTER / 2, y + LETTER / 2, 11, Pango.Weight.SEMIBOLD, family);
    if (badge) {
        const size = LETTER * 0.38;
        cr.newPath();
        cr.arc(x + LETTER - size * 0.1, y + size * 0.1, size / 2, 0, 2 * Math.PI);
        setColour(cr, BADGE);
        cr.fill();
    }
}

function drawDial(cr, x, {used, pace, level, stale}, colours, text, family) {
    const centre = DIAL / 2;
    const angle = percent => (150 + 2.4 * Math.max(0, Math.min(100, percent))) * Math.PI / 180;
    const ring = percent => {
        cr.newPath();
        cr.arc(x + centre, centre, RADIUS, angle(0), angle(percent));
        cr.stroke();
    };
    cr.setLineWidth(STROKE);
    cr.setLineCap(Cairo.LineCap.ROUND);
    setColour(cr, text, TRACK_OPACITY);
    ring(100);
    if (used > 0) {
        setColour(cr, stale ? colours.muted : colours[level] ?? colours.normal);
        ring(used);
    }
    if (pace !== null) {   // a mark across the ring, where an even use of the window would be by now
        const [dx, dy] = [Math.cos(angle(pace)), Math.sin(angle(pace))];
        const [inner, outer] = [RADIUS - STROKE / 2 - 1, RADIUS + STROKE / 2 + 1.5];
        cr.newPath();
        cr.moveTo(x + centre + dx * inner, centre + dy * inner);
        cr.lineTo(x + centre + dx * outer, centre + dy * outer);
        cr.setLineWidth(2);
        cr.setLineCap(Cairo.LineCap.SQUARE);
        setColour(cr, text);
        cr.stroke();
    }
    setColour(cr, stale ? colours.muted : colours.text[level] ?? text);
    drawText(cr, String(used), x + centre, centre, 11, Pango.Weight.MEDIUM, family);
}

// Draws string with its ink centred on (x, y).
function drawText(cr, string, x, y, size, weight, family) {
    const font = new Pango.FontDescription();
    font.set_family(family);
    font.set_absolute_size(size * Pango.SCALE);
    font.set_weight(weight);
    const layout = PangoCairo.create_layout(cr);
    layout.set_font_description(font);
    layout.set_text(string, -1);
    const [ink] = layout.get_extents();
    cr.newPath();
    cr.moveTo(x - (ink.x + ink.width / 2) / Pango.SCALE, y - (ink.y + ink.height / 2) / Pango.SCALE);
    PangoCairo.show_layout(cr, layout);
}

const channels = colour => [1, 3, 5].map(i => parseInt(colour.slice(i, i + 2), 16) / 255);

const setColour = (cr, colour, opacity = 1) => cr.setSourceRGBA(...channels(colour), opacity);
