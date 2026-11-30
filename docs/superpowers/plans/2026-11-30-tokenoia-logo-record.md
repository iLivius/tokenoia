# Tokenoia logo: rulings and follow-ups

The record of the decisions taken on the user's behalf while building the burning-gauge logo, the review's findings, and what was verified. The plan is `docs/superpowers/plans/2026-11-30-tokenoia-logo.md`, and the design `docs/superpowers/specs/2026-11-30-tokenoia-logo-design.md`. The plan was executed inline, then reviewed by one fresh reviewer on the plan's commits.

## Rulings made during the build

- **Task 1, a readable guard.** `test_every_svg_is_used` asserts that the list of unused SVGs is empty. The plan's `assertIn` per file printed every page into its failure message. Cost: none.
- **Final, the review's range.** The review covered this plan's commits (4fa6fca..e902aa8): the docs work under them had its own final review, and the branch sits on the unmerged Phase 2 branch. Cost: an interaction with the earlier docs work could go unseen. The reviewer looked, and found only the header colour below.

## Fixed after the review

- **The reduced-motion guard.** `test_banner_moves_only_without_reduced_motion` missed three kinds of motion: an animation rule after the media block, an SVG animation element, and an inline style. A helper now does two things:
  - it cuts out each no-preference block up to its matching brace and looks for animation in what is left;
  - it flags SVG animation elements and animated `style` attributes.

  `test_motion_check_sees_motion_outside_the_block` pins it with four moving banners, three of which got through before the fix.

## Changed by the user after the review

- **The flicker stops.** Motion that lasts more than 5 s needs a way to pause it (WCAG 2.2.2), and an image has none. So the user chose a set number of loops: 2 × 2.2 s, 3 × 1.5 s and 4 × 1.1 s. That makes about 4.5 s, after which the flame rests in its normal pose (`test_banner_flicker_stops_within_five_seconds`).

## Deferred minors

- **CSS references.** `test_svgs_are_self_contained` doesn't look inside the banner's `<style>` for `@import`, `url()` or `//` targets. It also checks a fixed list of files instead of every SVG in `docs/assets`.
- **The token in the header.** The token's face (`#16181d`) is the docs header's own colour, and its rim is about 0.4 px at 24 px. So the header shows the arc, the T and the flame, without the coin's outline.

## Set aside by the review, and why each stands

- **The flame's shapes,** the amber tongue in the red notch included, come from the sketch the user approved.
- **The arc's zone angles** (290° and 314°) don't follow the widget's 80 and 95 %. The choice is stylised, and the amber and red segments sit entirely under the flame: the visible gauge is blue plus the flame, as in the sketch.
- **Reduced motion in Firefox and Safari** is unverified, since it was checked in Chrome only. The opt-in no-preference block leaves the flame still in any browser that doesn't evaluate the feature.
- **Safari's SVG favicon:** the old favicon was SVG too.
- **The class names** `.fire`, `.mid` and `.core` would leak if the banner were inlined into a page. GitHub and Material show it as an image.
- **Small offsets:**
  - the mark sits about a unit off its canvas' centre (the spec's shift);
  - the text block's centre is a little below the mark's;
  - wide fallback fonts drift the group right (DejaVu Sans: centre about 663 of 1280), with no collision or overflow.
- **Material's `alt="logo"`** on the header image is theme behaviour; the link's `aria-label` names it.
- **The plan's checkboxes** stay unticked, because the ledger was the tracking record.

## Verification

- **Tests:** `make test` passes 648 tests (1 skipped), and `make docs-check DOCS_STRICT=1` builds cleanly.
- **The logo:** rendered in Chrome at 128, 32, 24 and 16 px on the page, header and white backgrounds, it shows nothing clipped and stays legible at 16 px.
- **The banner:** measured in Chrome, the group spans x 301.6 to 980.4 of 1280.
- **Motion:**
  - in headless Chrome, the banner runs `flick`, `lick` and `lick` normally, and nothing with `--force-prefers-reduced-motion`;
  - the reviewer confirmed it through an `<img>`, as GitHub shows it;
  - the animations end at 4.4, 4.5 and 4.4 s, and from 4.6 s every layer is at rest, with the flame's base fixed throughout.
