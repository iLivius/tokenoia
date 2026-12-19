# Tokenoia logo: the burning gauge (design)

Date: 2026-11-30. Status: approved by the user in conversation (the H2 mark, where it goes, and the tagline's new ending). Branch: `claude/docs-site`.

## Intent

The README and the docs get a catchier logo: tokens burning, merged with the widget's Cockpit gauge. The user's words were "something on the line of tokens burning", then "a hybrid between the burning token and cruise control". Cruise control is the user's name for the Cockpit gauges (design 7.7). The mark should say what Tokenoia watches: your tokens burning as you use them.

## Goals, non-goals, anti-goals

- **Goals:**
  - one mark, the burning gauge, in the README banner, the docs header and the browser tab;
  - flat, in the widget's dark Cockpit colours, and legible from 16 px up;
  - the tagline's second line becomes "really are burning.": "It's not paranoia if your tokens really are burning."
- **Non-goals:** the widget's, tray's and desktop entry's icons (unchanged); a wordmark with the mark as a letter; a social-preview picture; a light variant.
- **Anti-goals:**
  - an SVG that loads anything from elsewhere (fonts, images, scripts, links);
  - motion that can't be stopped;
  - rewriting history: the dated design notes and plans keep the old tagline.

## Constraints

- **Self-contained SVGs:** no `script`, `foreignObject` or `image` element, no `http` reference other than the SVG namespace (`test_svgs_are_self_contained`). GitHub shows the README's banner as an image, which loads nothing else and runs no script; inline CSS works.
- **Colours** come from palette.js's dark set:
  - bg `#16181d`: the token's face;
  - bez `#2f343c`: its rim;
  - tr `#2d323a`: the track;
  - ok `#4cc2ff`, wa `#ffb224`, cr `#ff5d52`: the fill and the flame;
  - tx `#eef0f3`: the T and the name;
  - mu `#9ba4b0`: the tagline.

  The page is `#0e1016`, and the flame's core adds `#ffe5a3`.
- **Toolchain:** MkDocs 1.6.1 with Material 9.6.4 from apt, and `make docs-check` builds strictly.

## Approaches

- **A. Burning token:** a coin with a T under a flame. It reads at any size.
- **B. Dial on fire:** the Cockpit dial, its arc burning through amber and red.
- **C. Hex token:** a flame inside a hexagonal token; more emblem than picture.

The user picked A, then asked for a hybrid of the burning token and the Cockpit gauge. Two hybrids followed:

- **H1. Crown:** the token is a Cockpit dial, engulfed in fire. It is the loudest and legible at any size, but the gauge shrinks to a detail.
- **H2. Tip:** the token's rim is the gauge's arc, and the flame burns where the arc has reached. The token and the gauge weigh the same, and it matches the dial in the widget. At 16 px it shrinks to a ring with an orange tip.

The user chose H2.

## Decided

- **The mark (H2),** on a 128 × 128 canvas, shifted by (−1, 4.6) so it sits centred:
  - a disc of radius 42 at (63, 74), `#16181d`, with a 2-unit `#2f343c` rim;
  - the 240° gauge, as in Dial.qml: radius 30, 9 wide; the track `#2d323a` from 150° to 390° with round caps; the fill from 150° to 330° (75 %), `#4cc2ff` to 290° (round start cap), `#ffb224` to 314°, `#ff5d52` to 330°;
  - a T: a crossbar from (52, 68) to (74, 68) and a stem from (63, 68) to (63, 87), 7 wide, round caps, `#eef0f3`;
  - the flame, upright, its base at (88.98, 64), just below the fill's end, scaled 0.9. It has three layers from the approved sketch: red `#ff5d52`, amber `#ffb224` scaled 1.3 and a pale core `#ffe5a3` scaled 1.7 (exact paths in the plan).
- **Where it goes:** `docs/assets/logo.svg` holds the mark. MkDocs uses it as the header logo (`theme.logo`, replacing the `material/gauge` icon) and as the favicon (`theme.favicon`), so `favicon.svg` goes.
- **The banner** (`docs/assets/banner.svg`, 1280 × 320, shown by the README and by Home) keeps its frame, the name and the tagline's layout. The mark takes the place of the two sample dials. The tagline reads "It's not paranoia if your tokens" / "really are burning."
- **The flicker** (my call; shown live in the sketch, not rejected): in the banner only, the flame flickers gently. Three loops (2.2 s, 1.5 s and 1.1 s) scale each layer from its base, inside `@media (prefers-reduced-motion: no-preference)`, so the flame stays still for anyone who asked for less motion. After the review, the user chose to stop it within 5 s, since motion that lasts longer needs a way to pause it (WCAG 2.2.2) and an image has none. The loops run 2, 3 and 4 times (about 4.5 s), then the flame rests in its normal pose. The header logo and the favicon never move.
- **The tagline elsewhere:** `site_description` in mkdocs.yml takes the new line.

## Left to the builder

- The banner's exact positions and the mark's scale in it, keeping the group centred as in the approved sketch (the mark at about 1.98×, the name at x ≈ 536).
- How the tests pin the decisions. At a minimum they check four things:
  - the banner carries logo.svg's mark;
  - only the banner animates, and only without a reduced-motion preference;
  - the new tagline appears in both places;
  - no SVG in the assets is left unused.
