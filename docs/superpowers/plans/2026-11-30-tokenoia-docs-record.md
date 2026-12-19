# Tokenoia README and docs site: rulings and follow-ups

The record of the decisions taken on the user's behalf while building the README and the docs site (plan: `docs/superpowers/plans/2026-11-30-tokenoia-docs.md`, design: `docs/superpowers/specs/2026-11-30-tokenoia-docs-design.md`), the findings left for later, and what is still to check. Executed inline, then reviewed by one fresh reviewer on the whole branch.

## Rulings made during the build

Each says what was decided, why, and what it costs if wrong.

- **Task 2, 2x pictures.** The pictures are drawn at 2x inside a scale-2 wrapper item, because offscreen `grabImage` stays 1x even with `QT_SCALE_FACTOR`. They stay sharp on HiDPI screens, and the pages show them at half. Cost: PNGs about 4x the bytes (the largest is 143 KiB).
- **Task 2, `save()`.** The render sources call `grabImage(...).save(path)` without `verify()`: Qt 6's `save()` returns nothing and throws when it fails. Cost: none.
- **Task 2, the banner's layout.** Its dials and text are centred in the 1280 px canvas, checked in Chromium. Cost: none.
- **Task 3, install command order.** The test checks the order inside the install code block, because a Prerequisites mention of `tokenoia login claude` would otherwise break it. Cost: none.
- **Task 3, the guard tests.** The link and no-network tests pass on stub pages by nature; a mutation check showed they catch a broken link, a script tag and a remote image. Cost: none.
- **Task 3, two corrections to the old README.** Quiet hours are off by default; the old README's `"22:30-07:30"` was an example. `state.json` lives in `$XDG_RUNTIME_DIR/tokenoia`. Cost: none.
- **Task 4, two more links.** The README's Documentation list also links At a glance and Troubleshooting. Cost: two lines.
- **Task 4, the guards again.** The README's link and quick-start tests passed on the old README by nature; they guard the rewrite. Cost: none.
- **Final, a re-grade.** "Per window overstates the panel and tray" went from Minor to Important, because it is the README's first bullet. It was fixed.
- **Final, a merge gate.** The strict build (`make docs-check`) and a look at the site in a browser waited for MkDocs to be installed. Both passed on 2026-11-30, with MkDocs 1.6.1 and Material 9.6.4 from apt (see Verification). Cost: none.

## Fixed after the review

- **A fact left out.** No page said Tokenoia notifies when you reach a limit, when a weekly limit resets, or when a limit is reset early. The README's "when a limit resets" overstated it. Now At a glance lists every notification, and the README and Home say it as the code does.
- **Typos in the config.** The configuration warning said a wrong key stops the service; only a wrong value or invalid TOML does, and an unknown key is logged and ignored.
- **What the panel shows.** It shows each provider's main windows plus any window past the first threshold, and the tray lists the same.

Each fix has a test that failed first.

## Deferred minors

From the review; none changes what a reader can do.

- **The docs on GitHub.** README links open GitHub's rendering of `docs/*.md`, which shows the MkDocs syntax as written: `{ width="…" }`, `!!!` notes, and 2x pictures at double size. Point the links at the site when it is published.
- **The GNOME label example.** glance.md gives `C 34% · X 22%`, but the pictured sample would read `C 61% · X 47%`.
- **A copy-button trap.** use.md's `tokenoia refresh [claude|codex]` sits in a copyable block and pastes as a shell pipe.
- **A stale comment.** `src/tokenoia/settings_file.py:17` says the template matches the README's Configuration block, which now lives in `docs/configuration.md`.
- **Two test gaps.**
  - The config-key test can't tell the `[codex]` rows from the `[claude]` ones.
  - The no-network tests miss `<link>`, `<style>` or `@import`, media tags, and `//` targets.
- **A near-red number colour.** Code highlighting keeps Material's coral numbers, close to the widget's critical red.
- **Admonition selectors.** The `details`/`summary` overrides lose to Material's `:is()` rules for `???` blocks and the admonition aliases.
- **An incomplete D-Bus list.** development.md lists four of the API's members; GetHistory, MarkOfferUsed, RequestRedeem and ConfirmRedeem are missing.
- **`make docs` without MkDocs** prints no install hint.
- **The popup pictures** leave out FullView's title row, with its Refresh and ⋮ buttons.
- **Paths with spaces.** The render sources don't decode escaped characters, so a checkout path with a space fails the render, loudly.
- **A mislabelled colour.** `#2d323a` is palette.js's track colour; its border colour is `#30353e`.
- **Small README polish.**
  - A link shows no change on hover.
  - The quick start has no `git clone` step.
  - The site falls back to Material's sans-serif instead of the desktop font.

## Set aside by the review, and why each stands

- **Saved data.** "Shows the data it saved last" holds within a login session, since `state.json` is in the runtime folder; carried over, and `tokenoia status` says when there is none.
- **XDG paths.** The default XDG paths are stated as facts, as before (a Phase 1 deferred finding).
- **The secondary's interval.** `interval_minutes` is ignored on a secondary; Two machines already says the secondary checks Claude every 30 minutes.
- **Undocumented features.** Notification buttons, snoozes and `tokenoia offers list --all` are undocumented, as before; new content, outside this move.
- **Invalid TOML.** It names a line, not a key; install.md keeps the old wording.
- **The GNOME check list.** Its stale line ("no Settings" in the tray menu) belongs to the Phase 2 PR and was reported to the user.
- **Publishing.** No deploy workflow and no `site_url`: a non-goal while the repository is private.
- **The pictures.** Their size is accepted by Task 2's ruling. Re-renders may differ between machines, and the PNGs are committed.
- **Runner discovery.** It repeats `test-qml`'s, as the plan asked.
- **Material's phone layout and search** were checked in the browser look; both work.

## Verification

At the fix pass:
- `make test`: 641 OK (1 skipped);
- the docs tests: 21 OK;
- `make test-qml QML_STRICT=1`: 45 passed;
- `make test-integration`: 50 OK;
- `make docs-images`: 9 passed.

At the merge gate, once MkDocs was installed:
- `make docs-check DOCS_STRICT=1`: a clean build, no warnings;
- the site in a browser (`mkdocs serve`): Home, Install, At a glance, Configuration and Troubleshooting at desktop and tablet widths, Home at phone width, and a search for "quiet hours" (four pages found).
