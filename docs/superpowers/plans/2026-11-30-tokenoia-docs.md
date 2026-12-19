# Tokenoia README and Docs Site Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A README of about 60 lines and a nine-page MkDocs site in the widget's Cockpit dark colours, checked in CI.

**Architecture:**
- **The site:** `mkdocs.yml` at the root builds `docs/*.md` with Material for MkDocs in a dark-only palette set in `docs/assets/extra.css`; the internal `docs/design` and `docs/superpowers` stay out.
- **Pictures:** rendered offscreen from the widget's own QML parts with the sample view.
- **Checks:** static unittest checks keep the colours, links, config keys and commands honest; `make docs-check` runs `mkdocs build --strict`.

**Tech Stack:** MkDocs 1.6.1 and Material for MkDocs 9.6.4 from Ubuntu's archive, QtQuick offscreen rendering through `qmltestrunner`, Python `unittest`.

**Spec:** `docs/superpowers/specs/2026-11-30-tokenoia-docs-design.md` (approved by the user on 2026-11-30).

## Global Constraints

- **Colours:**
  - page `#0e1016`;
  - surfaces `#16181d` and `#262a31`;
  - borders `#2d323a`;
  - text `#eef0f3`, muted text `#9ba4b0`;
  - links and the current page `#4cc2ff`;
  - amber `#ffb224` and red `#ff5d52` only in warning and danger notes.
- **Look:** dark only, with no light toggle; system fonts (`font: false`).
- **Toolchain:**
  - no pip: MkDocs and Material come from apt (`sudo apt install mkdocs mkdocs-material`);
  - plain `mkdocs.yml` settings only (theme, palette, extra CSS, Markdown extensions, built-in search): no other plugins, no hooks, no `extra_javascript`, no analytics;
  - `exclude_docs` keeps `design/` and `superpowers/` out of the site.
- **README:** about 60 lines; the test caps it at 80.
- **Pictures:** rendered from `tests/fixtures/view_sample.json` only, so no real account numbers.
- **No network:** no page loads anything from the network.
- **Wording:** today's README voice: plain sentences, a space before units (80 %), no exclamation marks.
- **Process rules:**
  - Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
  - Never push.
  - Work only in this worktree; never `cd` into the main checkout; leave `spike/` alone.
  - Install nothing: the user installs the two apt packages.

## Review Focus

1. **A fact dropped in the move.** One of today's README facts goes missing from the site: quiet-hours rules, the failed-start recovery commands, the advice to switch a provider off on the secondary, the 2-minute refresh limits. Task 3's key and command tests pin part of this; the reviewer diffs every README section against the pages.
2. **A broken relative link or picture path** in the README or a page. Pinned by the link tests in Tasks 3 and 4, and by `mkdocs build --strict`.
3. **A page that reaches the network** through a web font, a remote image, a script or an iframe. Pinned by Task 1's and Task 3's no-network tests.
4. **A picture made from anything but the sample view.** Pinned by Task 2's render-source test, alongside the existing fixture guard.
5. **The docs' colours drifting from the widget's.** Pinned by Task 1's palette test, which reads `palette.js`.

## Prerequisite (the user)

`sudo apt install mkdocs mkdocs-material`. The unit tests don't need it. `make docs-check` skips with a hint without it, and fails without it only under `DOCS_STRICT=1`, as in CI.

---

### Task 1: The site's skeleton in the Cockpit colours, make targets and the CI check

**Files:**
- Create:
  - `mkdocs.yml` and `docs/assets/extra.css`;
  - the nine pages as one-line stubs with their titles: `docs/index.md`, `docs/install.md`, `docs/glance.md`, `docs/use.md`, `docs/configuration.md`, `docs/two-machines.md`, `docs/privacy.md`, `docs/troubleshooting.md`, `docs/development.md`;
  - `tests/test_docs_site.py` and `tests/test_make_docs.py`.
- Modify:
  - `Makefile`: `.PHONY` gains `docs docs-check docs-images`;
  - `.github/workflows/ci.yml`;
  - `.gitignore`: add `site/`;
  - `docs/design/2026-11-27-tokenoia-design.md`, section 11.

**Interfaces:**
- **Produces, used by Tasks 2–4:**
  - the page file names above;
  - the nav titles, in this order: Home, Install, At a glance, Use, Configuration, Two machines, Privacy, Troubleshooting, Development;
  - `extra_css: [assets/extra.css]`.
- **Makefile:**
  - `DOCS_PACKAGES = mkdocs mkdocs-material`;
  - `MKDOCS` names a binary, else the first `mkdocs` on PATH;
  - `DOCS_STRICT=1` turns the missing-tool skip into a failure.

- [ ] **Step 1: Write the failing tests**

`tests/test_docs_site.py` (no mkdocs needed; read `mkdocs.yml` as text, as `test_plasmoid_package.py` reads QML):

- `test_nav_matches_pages`:
  - the nav lines `- <Title>: <file>.md` appear in the order and with the titles above;
  - each file exists;
  - `docs/*.md` holds no other top-level page.
- `test_theme_settings`:
  - `mkdocs.yml` has `name: material`, `font: false` and `scheme: slate`;
  - it has no `toggle:`, no `extra_javascript`, no `analytics` and no `repo_url`. With `repo_url` set, Material fetches repository facts from GitHub's API in the reader's browser;
  - `exclude_docs` lists `design/` and `superpowers/`;
  - any `plugins:` lists only `search`.
- `test_colours_match_widget`:
  - parse the `dark: {...}` block of `palette.js`, then assert that `extra.css` contains `dark.bg`, `dark.bg2`, `dark.tr`, `dark.tx`, `dark.mu`, `dark.ok`, `dark.wa` and `dark.cr` (`#16181d #262a31 #2d323a #eef0f3 #9ba4b0 #4cc2ff #ffb224 #ff5d52`), plus `--md-default-bg-color: #0e1016`;
  - split the CSS into rule blocks: `#ffb224` and `#ff5d52` appear only in blocks whose selector mentions `warning` or `danger`.
- `test_css_loads_nothing_remote`: `extra.css` contains neither `http` nor `@import`.

`tests/test_make_docs.py` mirrors `tests/test_make_qml.py`:

- **Hint:** `HINT = "mkdocs not found: sudo apt install mkdocs mkdocs-material"`.
- `test_missing_mkdocs_passes_with_a_hint`: `make docs-check MKDOCS=/nonexistent/mkdocs` exits 0 and prints exactly `HINT + "\n"`.
- `test_strict_fails_without_mkdocs`: with `DOCS_STRICT=1` the exit code is non-zero and the output starts with `HINT`.
- `test_ci_checks_docs_strictly`: `ci.yml` contains `run: make docs-check DOCS_STRICT=1\n`, and its apt-get line names `mkdocs mkdocs-material`.

- [ ] **Step 2: Run the new tests and see them fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_docs_site tests.test_make_docs -v`
Expected: FAIL, because `mkdocs.yml`, `extra.css` and the targets are missing.

- [ ] **Step 3: Implement**

- **`mkdocs.yml`:**
  - `site_name: Tokenoia`;
  - `site_description:` the tagline "It's not paranoia if your tokens really are running out.";
  - no `repo_url`. The GitHub link is a plain footer link: `extra.social` with `icon: fontawesome/brands/github` and `link: https://github.com/iLivius/tokenoia`;
  - `theme`: `name: material`, `font: false`, `palette: {scheme: slate, primary: custom, accent: custom}`, `icon: {logo: material/gauge}`, and `features: [navigation.top, navigation.footer, content.code.copy, search.highlight, toc.follow]`;
  - `markdown_extensions`: `admonition`, `attr_list`, `md_in_html`, `tables`, `toc` with `permalink: true`, `pymdownx.details`, `pymdownx.superfences`, `pymdownx.highlight`, `pymdownx.inlinehilite`;
  - `exclude_docs`: `design/` and `superpowers/`;
  - `extra_css: [assets/extra.css]`;
  - the nav.
- **`extra.css`:** under `[data-md-color-scheme="slate"]`, set Material's variables from the Global Constraints:
  - `--md-default-bg-color` `#0e1016`;
  - the header, footer and code surfaces `#16181d`, with code highlights on `#262a31`;
  - borders `#2d323a`;
  - `--md-default-fg-color` `#eef0f3`, with the lighter steps `#9ba4b0`;
  - `--md-typeset-a-color`, `--md-accent-fg-color` and the current nav item `#4cc2ff`;
  - `.admonition.warning`/`details.warning` borders and titles `#ffb224`, and `.danger` `#ff5d52`;
  - `note`/`tip`/`info` use `#4cc2ff`.

  Explain any non-obvious selector in a comment that says why.
- **Makefile:**
  - `docs`: serve with `mkdocs serve`.
  - `docs-check`: resolve `MKDOCS`. If the binary is missing, print `HINT`, then exit 1 under `DOCS_STRICT=1` and 0 otherwise. If present, run `"$mk" build --strict --site-dir "$(mktemp -d)"`.
  - Comment both targets in the Makefile's style.
- **CI:** append `mkdocs mkdocs-material` to the apt-get line, and add a step `- name: Docs` with `run: make docs-check DOCS_STRICT=1` after the QML tests.
- **Main spec, section 11:** add "From the user, docs, 2026-11-30: a shorter README and MkDocs documentation in the Cockpit palette, the widget's own Dark colours; design in docs/superpowers/specs/2026-11-30-tokenoia-docs-design.md."

- [ ] **Step 4: Run the new tests, and the site build if mkdocs is installed**

Run: `PYTHONPATH=src python3 -m unittest tests.test_docs_site tests.test_make_docs -v`, then `make docs-check`.
Expected: PASS. `make docs-check` prints MkDocs' "Documentation built" line, or the hint when mkdocs is missing.

- [ ] **Step 5: Commit**

`git add mkdocs.yml docs/assets/extra.css docs/*.md tests/test_docs_site.py tests/test_make_docs.py Makefile .github/workflows/ci.yml .gitignore docs/design/2026-11-27-tokenoia-design.md`
`git commit -m "feat: the docs site's skeleton in the Cockpit colours, make docs and a strict CI build" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`

### Task 2: Pictures (banner, favicon and the widget renders)

**Files:**
- Create:
  - the drawings `docs/assets/banner.svg` and `docs/assets/favicon.svg`;
  - the render sources `tools/docs-images/tst_popup.qml`, `tools/docs-images/tst_panel.qml` and `tools/docs-images/tst_desktop.qml`;
  - their outputs `docs/assets/popup-cockpit.png`, `docs/assets/popup-bars.png`, `docs/assets/panel.png` and `docs/assets/desktop.png`.
- Modify: `Makefile` (`docs-images`), `mkdocs.yml` (`theme.favicon: assets/favicon.svg`), `tests/test_docs_site.py`.

**Interfaces:**
- **Consumes:**
  - the widget's pure components in `plasmoid/io.github.tokenoia/contents/ui`: `ProviderCard`, `ItemsList`, `Legend`, `Dial`, `Glyph`, with `palette.js` `resolve()` and `format.js` `parseIso()`;
  - the sample view `tests/fixtures/view_sample.json`.
- **Produces:** the six asset paths above, embedded by Tasks 3 and 4.

The scratch harness from the Phase 2 checks is the model: `tst_cards.qml` and `tst_shot.qml` in the session scratchpad. It loads the sample by XHR, builds the cards, then `grabImage(board).save(...)`.

- [ ] **Step 1: Write the failing tests** (in `tests/test_docs_site.py`)

- `test_pictures_exist`:
  - each PNG starts with the PNG signature;
  - from the IHDR chunk: both popups are at least 400 × 600, `panel.png` is at most 64 px high, and `desktop.png` is at least 600 px wide.
- `test_svgs_are_self_contained`:
  - both SVGs parse with ElementTree;
  - neither holds `<script>`, `<foreignObject>` or `<image>`;
  - no `http` appears other than the SVG namespace.
- `test_render_sources_use_the_sample_only`:
  - every `tools/docs-images/*.qml` reads `tests/fixtures/view_sample.json` and no other `.json`;
  - none holds an absolute `/home/` path;
  - imports are relative (`"../../plasmoid/..."`).
- `test_docs_images_needs_a_runner`: `make docs-images QMLTESTRUNNER=/nonexistent/qmltestrunner` fails, printing `qmltestrunner not found: sudo apt install` followed by the four Qt packages, the same hint as `test-qml`.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_docs_site -v`
Expected: FAIL, because the pictures, sources and target are missing.

- [ ] **Step 3: Implement**

- **Render sources.** Each QML file:
  - imports `../../plasmoid/io.github.tokenoia/contents/ui` relatively;
  - loads the sample from `Qt.resolvedUrl("../../tests/fixtures/view_sample.json")`;
  - pins `nowMs` to `Format.parseIso("2026-11-28T10:04:00Z")`;
  - saves to the local path of `Qt.resolvedUrl("../../docs/assets/<name>.png")`.
- **`popup-cockpit.png` and `popup-bars.png`:** `Palette.resolve("dark", true, 0)`, a 410 px column on `pal.bg`, with one `ProviderCard` per sample provider, then `ItemsList` and `Legend`; look `cockpit` and `bars` respectively.
- **`panel.png`:** a 30 px strip in `pal.bg`: `Glyph` "C", then that provider's glance meters as mini `Dial`s; a 12 px gap; `Glyph` "X" with its own mini dials. The values come from the sample, never hard-coded.
- **`desktop.png`:** the Cockpit cards drawn with `Palette.resolve("transparent", true, 60)` over a flat two-tone backdrop drawn in QML, so the see-through shows; no photos.
- **`docs-images` target:** the same runner discovery as `test-qml`. A missing runner prints the hint and exits 1. Otherwise it runs `QT_QPA_PLATFORM=offscreen QML_XHR_ALLOW_FILE_READ=1 "$runner" -input tools/docs-images`.
- **`banner.svg`:**
  - `viewBox="0 0 1280 320"`, on a rounded `#0e1016` rect (`rx="24"`);
  - two dials in the mockups' Dial geometry: track `#2d323a`, used arcs 62 % in `#4cc2ff` and 83 % in `#ffb224`, a white pace tick, and the value in the centre;
  - "Tokenoia" in `#eef0f3` and the tagline in `#9ba4b0`, with `font-family="system-ui, 'Noto Sans', Ubuntu, Cantarell, sans-serif"`.
- **`favicon.svg`:** one such dial, 64 × 64.

- [ ] **Step 4: Render, look, test**

Run: `make docs-images`.
Expected: four PNGs are written. Open each with the Read tool and check it matches the widget: legible text, no clipping, sample numbers only.

Run: `PYTHONPATH=src python3 -m unittest tests.test_docs_site -v`.
Expected: PASS.

- [ ] **Step 5: Commit**

`git add docs/assets tools/docs-images Makefile mkdocs.yml tests/test_docs_site.py`
`git commit -m "feat: the docs' banner, favicon and widget pictures, rendered from the sample view" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`

### Task 3: The nine pages

**Files:**
- Modify: the nine `docs/*.md` pages and `tests/test_docs_site.py`.

**Interfaces:**
- **Consumes:** Task 1's page names, Task 2's pictures.
- **Sources:**
  - today's README, as of commit `9e2eec3`, before Task 4 replaces it;
  - the main spec `docs/design/2026-11-27-tokenoia-design.md`, for the architecture overview;
  - `docs/superpowers/plans/2026-11-29-tokenoia-phase2-gnome-check.md`, for the GNOME tray steps.

Each page opens with one plain sentence saying what it covers. Every fact of today's README lands on the page the site map names:

| Page | Sections and content |
|---|---|
| `index.md` | the banner; one paragraph on what and why; `popup-cockpit.png`; "Where to next" links to Install, At a glance, Privacy |
| `install.md` | Prerequisites; Install, with the four commands as in today's README; Update; Uninstall; "If the service doesn't start", with the invalid-config, restart-limit and `reset-failed` facts |
| `glance.md` | Panel, Desktop, Look and theme, Transparency, the even-pace mark, The tray on KDE, The tray on GNOME (AppIndicators, "No tray found"), "Settings…" in the tray menu; with `panel.png`, both popups and `desktop.png` |
| `use.md` | `status`, `--json`, `refresh` with its limits, `login claude`, `offers add/list/used/remove`, how often each provider is read |
| `configuration.md` | a table of every key (key, default, meaning), grouped by `[tray]`, `[claude]`, `[codex]` and the top level; the TOML block as in today's README; quiet hours; switching a provider off |
| `two-machines.md` | the three numbered steps and the warning about the secondary, from today's README |
| `privacy.md` | what Tokenoia never opens, how each provider is read, what is stored and where, the shared-folder file, redeeming turned off |
| `troubleshooting.md` | journal commands, an invalid config, the restart limit, "No tray found", older Claude Code copies, the widget after an update (log out and back in), "Refresh possible in …" |
| `development.md` | `make test`, `make test-integration`, `make test-qml`, `make docs`, `make docs-check`, `make docs-images`, and the Qt and docs packages; an architecture overview in about ten lines (service, providers, store, D-Bus API, state document, tray, widget bridge), with links to the design notes on GitHub |

Admonitions:
- `!!! warning` only where something can break or sign the user out: older Claude Code copies, an invalid config;
- `!!! note` or `!!! tip` for the rest;
- no `danger` unless a page truly needs it.

- [ ] **Step 1: Write the failing tests** (in `tests/test_docs_site.py`)

- `test_every_config_key_is_documented`:
  - every `(table, key)` in `tokenoia.config._KEYS` except `("codex", "redeem_enabled")` appears in `configuration.md` as `` `key` ``, and each table appears as `[table]`;
  - redeeming stays undocumented on purpose, as in the settings template.
- `test_every_command_is_documented`: `use.md` contains `tokenoia status`, `tokenoia status --json`, `tokenoia refresh`, `tokenoia login claude`, `tokenoia offers add`, `tokenoia offers list`, `tokenoia offers used` and `tokenoia offers remove`.
- `test_install_page_commands`:
  - `install.md` contains, in order, `make install-user`, `tokenoia login claude`, `systemctl --user enable --now tokenoia.service` and `tokenoia status`;
  - it also contains `systemctl --user reset-failed tokenoia` and `journalctl --user -u tokenoia`.
- `test_internal_links_resolve`: every relative link and image target in `docs/*.md` (`](…)` without a scheme, an anchor stripped) exists.
- `test_pages_load_nothing_remote`: no page holds `<script`, `<iframe` or an image whose target starts with `http`.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_docs_site -v`
Expected: FAIL, because the stubs lack the content.

- [ ] **Step 3: Write the pages**

- [ ] **Step 4: Test, build, look**

Run: `PYTHONPATH=src python3 -m unittest tests.test_docs_site -v`, then `make docs-check`.
Expected: PASS, and "Documentation built" with no warnings.

Then serve with `make docs` through the browser pane (`preview_start`, a `.claude/launch.json` entry for `mkdocs serve` on port 8000, never committed), and look at each page: colours, pictures, code copy buttons, and amber or red only in warnings.

- [ ] **Step 5: Commit**

`git add docs/*.md tests/test_docs_site.py`
`git commit -m "docs: the nine site pages, every README fact kept" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`

### Task 4: The README

**Files:**
- Modify: `README.md` (rewritten) and `tests/test_docs_site.py`.

**Interfaces:**
- **Consumes:** Task 2's `banner.svg` and `popup-cockpit.png`, Task 3's pages.

The design's seven items, in order:
1. The banner: `<p align="center"><img src="docs/assets/banner.svg" alt="Tokenoia: Claude and Codex usage limits on the Linux desktop" width="100%"></p>`.
2. The badges:
   - CI: `https://github.com/iLivius/tokenoia/actions/workflows/ci.yml/badge.svg`, linking to the workflow;
   - the shields.io static badges `license-MIT`, `KDE_Plasma-6` and `GNOME-tray`, with `labelColor=16181d` and colour `4cc2ff`.
3. One paragraph.
4. "What you get", in four lines.
5. `popup-cockpit.png`.
6. "Quick start", with the four commands in the order the install page uses.
7. Privacy in two lines; "Documentation" links to `docs/index.md`, `docs/install.md`, `docs/configuration.md` and `docs/privacy.md`; status; not affiliated; license.

- [ ] **Step 1: Write the failing tests** (in `tests/test_docs_site.py`)

- `test_readme_is_short`: at most 80 lines.
- `test_readme_links_resolve`: every relative link and image target exists.
- `test_readme_quick_start_matches_install_page`: the four commands appear in the README in the same order as in `install.md`.
- `test_readme_points_to_the_docs`: the README links each of `docs/index.md`, `docs/install.md`, `docs/configuration.md` and `docs/privacy.md`.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_docs_site -v`
Expected: FAIL, because today's README runs to 133 lines and has no docs links.

- [ ] **Step 3: Rewrite the README**

- [ ] **Step 4: Run the full suites**

Run: `make test`, `make test-qml QML_STRICT=1`, `make test-integration` and `make docs-check`.
Expected: all PASS, and the build has no warnings.

- [ ] **Step 5: Commit**

`git add README.md tests/test_docs_site.py`
`git commit -m "docs: a one-screen README with the banner, quick start and links into the docs" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`
