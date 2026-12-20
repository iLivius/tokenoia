# Tokenoia README and documentation site: design

Date: 2026-11-30. Status: awaiting the user's approval. Branch: `claude/docs-site`, cut from the Phase 2 branch.

## Intent

A newcomer should learn in one screen what Tokenoia does, see it, and install it. Everything else moves to a documentation site in the widget's dark Cockpit colours. The site can be read on this machine now and is ready to publish the day the repository goes public.

## From the user (2026-11-30)

- A meaningful, informative, great-looking README that isn't long-winded, and MkDocs documentation.
- A black or dark palette. After the proposal: Cockpit, the widget's own Dark colours.
- A proposal before any page is drafted (this note).

## Goals, non-goals, anti-goals

- **Goals:**
  - a README of about 60 lines, with a banner;
  - a site of nine pages;
  - every fact in today's README kept somewhere in the site;
  - `mkdocs build --strict` passes with Ubuntu's packages, and CI checks it.
- **Non-goals:** publishing now; ~~a light theme~~ (added on 2026-12-20, below); versioned or translated docs; generated API reference.
- **Anti-goals:**
  - marketing prose or walls of text;
  - pictures with real account numbers;
  - pages that load anything from the network (web fonts, analytics);
  - pip in the toolchain.

## Constraints

- **No hosting while private.** GitHub Pages doesn't publish private repositories on GitHub Free. Until the repository goes public, the site is read with `mkdocs serve`, and the deploy workflow comes then.
- **No pip.** Tokenoia installs nothing with pip, and Ubuntu 26.04 packages MkDocs 1.6.1 and Material for MkDocs 9.6.4 (`sudo apt install mkdocs mkdocs-material`).
- **The theme is winding down.** Material for MkDocs is in maintenance mode, and MkDocs 2.0 won't run it. Its successor, Zensical, reads `mkdocs.yml`. The config sticks to plain settings (theme, palette, extra CSS, Markdown extensions), so a later switch changes the tool, not the pages.
- **Internal notes stay out.** `docs/design` and `docs/superpowers` hold design notes and plans; they stay out of the site.

## Approaches

- **A. MkDocs and Material from apt** (recommended; the user then chose the palette): no pip, it matches the codebase, and the look is familiar. Its cost is a theme in maintenance mode.
- **B. Zensical now:** maintained, fast, and reads the same config. It is alpha (0.0.x) and installs only with pip or uv.
- **C. MkDocs' built-in themes:** dropped, because none has a good dark scheme.

## Look

- **Colours.** Dark only, with no light toggle. *Changed on 2026-12-20, at the user's request: a light scheme in the widget's Light colours too, with a toggle in the header, following the reader's system setting until they use it (design notes, 11).* The colours come from the widget's Dark set in `palette.js`:
  - page `#0e1016`;
  - surfaces `#16181d` and `#262a31`;
  - borders `#2d323a`;
  - text `#eef0f3`, muted text `#9ba4b0`;
  - links and the current page `#4cc2ff`.
- **Amber and red stay meaningful.** Amber `#ffb224` and red `#ff5d52` appear only in warning and danger notes. In the widget, too, they mark only the warn and critical levels.
- **Fonts.** System fonts (`font: false`), so no page fetches Google Fonts.
- **Banner.** A hand-made SVG with two Cockpit dials, the name and the tagline "It's not paranoia if your tokens really are running out." It's dark, so it reads on GitHub's light and dark themes alike.
- **Pictures.**
  - What: the panel readout, the popup in both looks, and the desktop widget.
  - How: rendered offscreen from the widget's QML with `tests/fixtures/view_sample.json`, committed as PNG, with a script to render them again.

## README, about 60 lines

1. The banner, then badges: CI, MIT, KDE Plasma 6, GNOME.
2. One paragraph: Claude Code and Codex limits and resets on the Linux desktop.
3. What you get, in four lines:
   - the KDE widget;
   - the tray readout on KDE and GNOME;
   - alerts at 80 % and 95 %, at a limit, and on resets;
   - reminders 72 h, 24 h and 1 h before a free reset or a Codex reset credit expires.
4. One picture: the popup in the Cockpit look.
5. Quick start: the four install commands.
6. Privacy in two lines: it never touches your login tokens, makes no network requests of its own, and has no telemetry.
7. Links to the docs; status (early development, Ubuntu and Kubuntu 26.04); not affiliated with Anthropic or OpenAI; MIT.

## Site map

| Page | Holds | From today's README |
|---|---|---|
| Home | what Tokenoia is and why, the banner, a glance picture | the introduction |
| Install | prerequisites, install, update, uninstall, recovering from a failed start | Prerequisites, Install |
| At a glance | the panel and desktop widget, looks, themes, transparency, the even-pace mark; the tray on KDE and GNOME | At a glance |
| Use | `status`, `refresh`, `login`, `offers`; how often each provider is read | Use |
| Configuration | every `config.toml` key in a table; quiet hours; switching a provider off | Configuration |
| Two machines | the roles and the shared folder | Two machines |
| Privacy | what is read, what is stored, what is never touched | What Tokenoia does with your credentials |
| Troubleshooting | the journal, an invalid config, "No tray found", old Claude Code copies, the widget after an update | notes from several sections |
| Development | tests, CI, a short architecture overview, links to the design notes | Development |

## Left to the builder (Claude's calls)

- **Layout:**
  - `mkdocs.yml` at the root;
  - pages in `docs/*.md`;
  - pictures and `extra.css` in `docs/assets/`;
  - `exclude_docs` keeps `design/` and `superpowers/` out of the site.
- **CI:** a docs step in the existing job: `apt-get install mkdocs mkdocs-material`, then `mkdocs build --strict`.
- **Make targets:**
  - `make docs` serves the site locally.
  - `make docs-images` renders the pictures. It needs the Plasma QML modules, so it runs on a desktop, not in CI.
- **Wording:** today's README voice: plain sentences, a space before units (80 %), no exclamation marks.
- **PR:** this branch gets its own PR into main after the Phase 2 PR merges.
