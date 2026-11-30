# Tokenoia logo: the burning gauge, implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The docs' header logo, favicon and README banner show the burning gauge (H2), and the tagline ends "really are burning."

**Architecture:** One hand-written SVG, `docs/assets/logo.svg`, holds the mark in a single `<g id="mark">`. MkDocs uses that file as its logo and its favicon. `banner.svg` carries a verbatim copy of the element, plus an inline `<style>` whose flicker runs only under `prefers-reduced-motion: no-preference`. The tests read the files as XML and text, like the rest of `tests/test_docs_site.py`.

**Tech stack:** SVG with inline CSS animation; MkDocs 1.6.1 and Material 9.6.4 from apt; Python's unittest.

**Spec:** `docs/superpowers/specs/2026-11-30-tokenoia-logo-design.md`

## Global constraints

- **Self-contained SVGs:** no `script`, `foreignObject` or `image` element, no `http` other than the SVG namespace, and no `href` at all.
- **Colours:**
  - `#16181d` face, `#2f343c` rim, `#2d323a` track;
  - `#4cc2ff`, `#ffb224` and `#ff5d52` for the fill and the flame, `#ffe5a3` for the flame's core;
  - `#eef0f3` for the T and the name, `#9ba4b0` for the tagline;
  - `#0e1016` for the banner's page.
- **The tagline,** exactly: `It's not paranoia if your tokens really are burning.` In the banner it takes two lines, `It's not paranoia if your tokens` and `really are burning.`
- **Motion:** only in the banner, and only inside `@media (prefers-reduced-motion: no-preference)`. `logo.svg` never moves.
- **Scope:** `docs/assets`, `mkdocs.yml` and the docs tests. The widget's, tray's and desktop entry's icons stay as they are, and the dated design notes and plans keep the old tagline.
- **Commits** end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **Done** means `make test` passes and `make docs-check DOCS_STRICT=1` builds cleanly.

## Review focus

1. **A reader who asked for less motion** sees a still banner, because every `animation` declaration sits inside the no-preference block. Task 2's `test_banner_moves_only_without_reduced_motion` checks this.
2. **The banner on GitHub** is shown as an `<img>`, which fetches and follows nothing, so the file must reference nothing. Task 1 adds an `href` check to `test_svgs_are_self_contained`.
3. **Light backgrounds:** the favicon sits on light tab strips, where the dark disc must keep the mark legible. Task 1's look step checks it on white.
4. **16 px:** nothing is clipped at the canvas edges, and the ring and flame still read. Task 1's look step checks this.
5. **Other fonts:** in a fallback sans-serif, the name and the tagline must not run into the mark. The text starts 60 px right of the mark, and Task 2's look step checks it.

---

### Task 1: The mark as the docs' logo and favicon

**Files:**
- Create: `docs/assets/logo.svg`
- Modify: `mkdocs.yml` (the `favicon:` line and the `icon:` block)
- Delete: `docs/assets/favicon.svg`
- Test: `tests/test_docs_site.py`

**Interfaces:**
- Produces:
  - `docs/assets/logo.svg`, with exactly one `<g id="mark">`, whose flame groups carry `class="fire"`, `class="mid"` and `class="core"`;
  - in the tests, `LOGO`, `BANNER` and `_mark(path: Path) -> list[tuple[str, dict[str, str]]]`.

- [ ] **Step 1: Write the failing tests**

Next to the other constants and helpers:

```python
LOGO = ASSETS / "logo.svg"
BANNER = ASSETS / "banner.svg"


def _mark(path: Path) -> list[tuple[str, dict[str, str]]]:
    """Tag and attributes of every element of the file's <g id="mark">, in document order."""
    root = ET.fromstring(path.read_text(encoding="utf-8"))
    marks = [element for element in root.iter() if element.get("id") == "mark"]
    assert len(marks) == 1, f"{path.name} has {len(marks)} elements with id mark"
    return [(element.tag, dict(element.attrib)) for element in marks[0].iter()]
```

In `test_theme_settings`, add two entries to the settings it checks line by line, `"logo: assets/logo.svg"` and `"favicon: assets/logo.svg"`. Also add `self.assertNotIn("material/gauge", text)`.

In `DocsPicturesTest`, replace `test_svgs_are_self_contained` and add two tests:

```python
    def test_svgs_are_self_contained(self) -> None:
        for name in ("banner.svg", "logo.svg"):
            self.assertTrue((ASSETS / name).is_file(), name)
            text = (ASSETS / name).read_text(encoding="utf-8")
            tags = {element.tag.rsplit("}", 1)[-1] for element in ET.fromstring(text).iter()}
            self.assertFalse(tags & {"script", "foreignObject", "image"}, name)
            self.assertNotIn("http", text.replace("http://www.w3.org/2000/svg", ""), name)
            # GitHub shows the README's banner as an image, which follows no link, even to another file.
            self.assertNotIn("href", text, name)

    def test_every_svg_is_used(self) -> None:
        users = MKDOCS_YML.read_text(encoding="utf-8") + README.read_text(encoding="utf-8")
        users += "".join(page.read_text(encoding="utf-8") for page in DOCS.glob("*.md"))
        for path in ASSETS.glob("*.svg"):
            self.assertIn(f"assets/{path.name}", users, path.name)

    def test_logo_is_square_and_still(self) -> None:
        self.assertTrue(LOGO.is_file(), "no docs/assets/logo.svg")
        root = ET.fromstring(LOGO.read_text(encoding="utf-8"))
        self.assertEqual(root.get("viewBox"), "0 0 128 128")
        self.assertEqual(root.get("width"), root.get("height"))
        # The header logo and the favicon never move; only the banner's flame flickers.
        tags = {element.tag.rsplit("}", 1)[-1] for element in root.iter()}
        self.assertFalse(tags & {"style", "animate", "animateTransform", "animateMotion", "set"})
        self.assertLessEqual({"fire", "mid", "core"}, {element.get("class") for element in root.iter()})
        self.assertTrue(_mark(LOGO))
```

- [ ] **Step 2: Run them to see them fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_docs_site -v`
Expected: three tests fail: `test_theme_settings` (no logo line), and `test_svgs_are_self_contained` and `test_logo_is_square_and_still` (no logo.svg). `test_every_svg_is_used` passes, since it guards Step 5.

- [ ] **Step 3: Create `docs/assets/logo.svg` and point MkDocs at it**

`docs/assets/logo.svg`, exactly:

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="128" height="128" role="img" aria-labelledby="title">
  <title id="title">Tokenoia</title>
  <g id="mark" transform="translate(-1 4.6)">
    <circle cx="63" cy="74" r="42" fill="#16181d" stroke="#2f343c" stroke-width="2"/>
    <path d="M37.02 89A30 30 0 1 1 88.98 89" fill="none" stroke="#2d323a" stroke-width="9" stroke-linecap="round"/>
    <path d="M37.02 89A30 30 0 0 1 73.26 45.81" fill="none" stroke="#4cc2ff" stroke-width="9" stroke-linecap="round"/>
    <path d="M73.26 45.81A30 30 0 0 1 83.84 52.42" fill="none" stroke="#ffb224" stroke-width="9"/>
    <path d="M83.84 52.42A30 30 0 0 1 88.98 59" fill="none" stroke="#ff5d52" stroke-width="9"/>
    <path d="M52 68H74M63 68V87" fill="none" stroke="#eef0f3" stroke-width="7" stroke-linecap="round"/>
    <g transform="translate(88.98 64) scale(0.9)">
      <g class="fire">
        <path d="M0 -68C6 -54 22 -44 22 -22C22 -8 12 0 0 0C-12 0 -22 -8 -22 -22C-22 -32 -16 -39 -10 -44C-10 -34 -7 -29 -3 -27C-5 -40 -4 -55 0 -68Z" fill="#ff5d52"/>
        <g class="mid"><path d="M0 -42C5 -34 12 -28 12 -18C12 -9 6 -4 0 -4C-6 -4 -12 -9 -12 -16C-12 -22 -8 -26 -5 -29C-5 -23 -3 -20 0 -19C-1 -26 -1 -34 0 -42Z" fill="#ffb224" transform="scale(1.3)"/></g>
        <g class="core"><path d="M0 -26C3 -21 6 -18 6 -13C6 -9 3 -6 0 -6C-3 -6 -6 -9 -6 -12C-6 -16 -3 -19 0 -26Z" fill="#ffe5a3" transform="scale(1.7)"/></g>
      </g>
    </g>
  </g>
</svg>
```

In `mkdocs.yml`, make two changes:
- set `favicon: assets/logo.svg`;
- replace the `icon:` block (`logo: material/gauge`) with `logo: assets/logo.svg`.

- [ ] **Step 4: Run the tests**

Run: `PYTHONPATH=src python3 -m unittest tests.test_docs_site -v`
Expected: only `test_every_svg_is_used` fails, on `favicon.svg`, which nothing uses now.

- [ ] **Step 5: Remove `favicon.svg`**

Run: `git rm -q docs/assets/favicon.svg && PYTHONPATH=src python3 -m unittest tests.test_docs_site -v`
Expected: all pass.

- [ ] **Step 6: Look at it**

1. Render `logo.svg` in a browser at 128, 32 and 16 px, on `#0e1016`, on `#16181d` and on white. Expected: nothing is clipped at the canvas edges, and at 16 px you see a dark disc, a blue arc and an orange flame.
2. Run `make docs-check DOCS_STRICT=1`. Expected: a clean build.
3. Run `make docs`. Expected: the header shows the mark, and the tab shows it as the favicon.

- [ ] **Step 7: Commit**

```bash
git add tests/test_docs_site.py docs/assets/logo.svg mkdocs.yml
git commit -m "feat: the burning gauge as the docs' logo and favicon

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 2: The banner's burning gauge and the new tagline

**Files:**
- Modify: `docs/assets/banner.svg` (redrawn), `mkdocs.yml:4` (`site_description`)
- Test: `tests/test_docs_site.py`

**Interfaces:**
- Consumes:
  - logo.svg's `<g id="mark">` element, copied verbatim;
  - `LOGO`, `BANNER` and `_mark` from Task 1;
  - the classes `fire`, `mid` and `core`.

- [ ] **Step 1: Write the failing tests**

With the other constants:

```python
TAGLINE = "It's not paranoia if your tokens really are burning."
```

In `DocsPicturesTest`:

```python
    def test_banner_carries_the_logo_mark(self) -> None:
        self.assertEqual(_mark(BANNER), _mark(LOGO))

    def test_banner_moves_only_without_reduced_motion(self) -> None:
        root = ET.fromstring(BANNER.read_text(encoding="utf-8"))
        styles = [element.text or "" for element in root.iter() if element.tag.rsplit("}", 1)[-1] == "style"]
        self.assertEqual(len(styles), 1)
        block = re.search(r"@media \(prefers-reduced-motion: no-preference\)\s*\{(.*)\}\s*$", styles[0], re.DOTALL)
        assert block is not None, "no prefers-reduced-motion: no-preference block"
        self.assertIn("animation", block.group(1))
        self.assertNotIn("animation", styles[0].replace(block.group(0), ""))

    def test_tagline(self) -> None:
        site = re.search(r"(?m)^site_description:\s*(.+?)\s*$", MKDOCS_YML.read_text(encoding="utf-8"))
        assert site is not None, "no site_description"
        self.assertEqual(site.group(1), TAGLINE)
        root = ET.fromstring(BANNER.read_text(encoding="utf-8"))
        texts = [(element.text or "").strip() for element in root.iter() if element.tag.rsplit("}", 1)[-1] == "text"]
        self.assertEqual(texts[0], "Tokenoia")
        self.assertEqual(" ".join(texts[1:]), TAGLINE)
        for path in (BANNER, MKDOCS_YML, README, *DOCS.glob("*.md")):
            self.assertNotIn("running out", path.read_text(encoding="utf-8"), path.name)
```

- [ ] **Step 2: Run them to see them fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_docs_site -v`
Expected: all three fail. The banner has no mark and no style, and the description still ends "running out".

- [ ] **Step 3: Redraw the banner and change the description**

`docs/assets/banner.svg` becomes the file below, with logo.svg's whole `<g id="mark">` element, copied verbatim, in place of the comment:

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 320" width="1280" height="320" role="img" aria-labelledby="title">
  <title id="title">Tokenoia: Claude and Codex usage limits on the Linux desktop</title>
  <style>
    @keyframes flick { 0%, 100% { transform: scale(1, 1); } 30% { transform: scale(1.03, 0.95); } 55% { transform: scale(0.97, 1.05); } 80% { transform: scale(1.02, 0.98); } }
    @keyframes lick { 0%, 100% { transform: scale(1, 1); } 40% { transform: scale(0.94, 1.08); } 70% { transform: scale(1.04, 0.95); } }
    @media (prefers-reduced-motion: no-preference) {
      .fire, .mid, .core { transform-box: fill-box; transform-origin: 50% 100%; }
      .fire { animation: flick 2.2s ease-in-out infinite; }
      .mid { animation: lick 1.5s ease-in-out infinite; }
      .core { animation: lick 1.1s ease-in-out infinite reverse; }
    }
  </style>
  <rect x="0.5" y="0.5" width="1279" height="319" rx="24" fill="#0e1016" stroke="#2d323a"/>
  <g transform="translate(262 34) scale(1.98)">
    <!-- logo.svg's <g id="mark"> element, verbatim -->
  </g>
  <g font-family="system-ui, 'Noto Sans', Ubuntu, Cantarell, sans-serif">
    <text x="536" y="160" font-size="100" font-weight="600" fill="#eef0f3" letter-spacing="-1">Tokenoia</text>
    <text x="540" y="216" font-size="30" fill="#9ba4b0">It's not paranoia if your tokens</text>
    <text x="540" y="256" font-size="30" fill="#9ba4b0">really are burning.</text>
  </g>
</svg>
```

The comment goes. The outer group's translation and scale may move a little to keep the whole group centred. In `mkdocs.yml`, set `site_description: It's not paranoia if your tokens really are burning.`

- [ ] **Step 4: Run the tests**

Run: `PYTHONPATH=src python3 -m unittest tests.test_docs_site -v`, then `make test` and `make docs-check DOCS_STRICT=1`.
Expected: everything passes, and the build is clean.

- [ ] **Step 5: Look at it**

Open the banner on its own, then on Home with `make docs`. Expected:
- the group sits centred, and the name and the tagline clear the mark;
- the flame flickers from its base, and nothing else moves;
- with reduced motion emulated (Chrome's `--force-prefers-reduced-motion`), the flame stays still.

- [ ] **Step 6: Commit**

```bash
git add tests/test_docs_site.py docs/assets/banner.svg mkdocs.yml
git commit -m "docs: the banner's burning gauge and its new tagline

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```
