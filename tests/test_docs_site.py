"""The documentation site: mkdocs.yml, the Cockpit colours in extra.css and the pages. Reads the files as text, so it
runs without MkDocs; make docs-check builds the site when MkDocs is installed."""
import os
import re
import struct
import subprocess
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from tokenoia import config as tokenoia_config

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
ASSETS = DOCS / "assets"
README = ROOT / "README.md"
MKDOCS_YML = ROOT / "mkdocs.yml"
EXTRA_CSS = ASSETS / "extra.css"
LOGO = ASSETS / "logo.svg"
BANNER = ASSETS / "banner.svg"
TAGLINE = "It's not paranoia if your tokens really are burning."
PALETTE_JS = ROOT / "plasmoid" / "io.github.tokenoia" / "contents" / "ui" / "palette.js"
IMAGE_SOURCES = ROOT / "tools" / "docs-images"
QML_HINT = ("qmltestrunner not found: sudo apt install qt6-declarative-dev-tools qml6-module-qttest "
            "qml6-module-qtquick qml6-module-qtquick-shapes")

NAV = [
    ("Home", "index.md"),
    ("Install", "install.md"),
    ("At a glance", "glance.md"),
    ("Use", "use.md"),
    ("Configuration", "configuration.md"),
    ("Two machines", "two-machines.md"),
    ("Privacy", "privacy.md"),
    ("Troubleshooting", "troubleshooting.md"),
    ("Development", "development.md"),
]
# The install, in the order the install page and the README's quick start give it.
INSTALL_COMMANDS = ["git clone https://github.com/iLivius/tokenoia.git", "cd tokenoia", "make install-user",
                    "tokenoia login claude", "systemctl --user enable --now tokenoia.service", "tokenoia status"]
# Where GitHub Pages publishes the site, from main (.github/workflows/docs.yml).
SITE_URL = "https://ilivius.github.io/tokenoia/"
# A Markdown link or image target: ](target) or ](target "title").
_LINK = re.compile(r'\]\(([^)\s]+)(?:\s+"[^"]*")?\)')
# One nav entry per line: "  - Title: file.md".
_NAV_LINE = re.compile(r"^[ \t]*-[ \t]+([^:\n]+):[ \t]+(\S+\.md)[ \t]*$", re.MULTILINE)


# Material's colour schemes, and the widget palette each one wears.
SCHEMES = {"default": "light", "slate": "dark"}


def _palette(name: str) -> dict[str, str]:
    """The widget's colours for its Light or Dark theme ("light" or "dark"), from that block of palette.js."""
    match = re.search(rf"\b{name}:\s*\{{([^}}]*)\}}", PALETTE_JS.read_text(encoding="utf-8"))
    assert match is not None, f"no {name}: {{ ... }} block in palette.js"
    return {key: value.lower() for key, value in re.findall(r'(\w+):\s*"(#[0-9a-fA-F]{6})"', match.group(1))}


def _palette_entries(text: str) -> list[dict[str, str]]:
    """The entries of mkdocs.yml's palette: list, each as key: value, with the toggle's keys as toggle.icon and
    toggle.name. Empty when the palette is a single mapping rather than a list."""
    block = re.search(r"(?m)^  palette:[ \t]*\n((?:(?:    .*)?\n)+)", text)
    assert block is not None, "no palette: under theme:"
    entries = []
    for item in re.split(r"(?m)^    - ", block.group(1))[1:]:
        entry, parent = {}, ""
        for line in ("      " + item).splitlines():
            match = re.match(r"( *)([\w.-]+):[ \t]*(.*?)[ \t]*$", line)
            if match is None:
                continue
            indent, key, value = len(match.group(1)), match.group(2), match.group(3).strip('"')
            if indent == 6:
                parent = "" if value else key
                if value:
                    entry[key] = value
            elif indent == 8 and parent:
                entry[f"{parent}.{key}"] = value
        entries.append(entry)
    return entries


def _declarations(body: str) -> dict[str, str]:
    """A CSS rule's declarations, property to value."""
    return {prop: value.strip() for prop, value in re.findall(r"([\w-]+)\s*:\s*([^;]+);?", body)}


def _png_size(path: Path) -> tuple[int, int]:
    """(width, height) from a PNG's IHDR chunk."""
    head = path.read_bytes()[:24]
    if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        raise AssertionError(f"{path.name} is not a PNG")
    return struct.unpack(">II", head[16:24])


def _code_block_with(text: str, needle: str) -> str:
    """The first fenced code block that contains needle."""
    for block in re.findall(r"```[^\n]*\n(.*?)```", text, re.DOTALL):
        if needle in block:
            return block
    raise AssertionError(f"no code block with {needle!r}")


def _relative_targets(text: str) -> list[str]:
    """Link, image and src targets that point into the repository: no scheme, no same-page anchor."""
    targets = _LINK.findall(text) + re.findall(r'\bsrc="([^"]+)"', text)
    return [t for t in targets if not re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", t) and not t.startswith("#")]


def _css_rules(css: str) -> list[tuple[str, str]]:
    """(selector, declarations) for each rule, comments left out. extra.css nests no rules inside others."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    return [(selector.strip(), body) for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)]


def _mark(path: Path) -> list[tuple[str, dict[str, str]]]:
    """Tag and attributes of every element of the file's <g id="mark">, in document order."""
    root = ET.fromstring(path.read_text(encoding="utf-8"))
    marks = [element for element in root.iter() if element.get("id") == "mark"]
    assert len(marks) == 1, f"{path.name} has {len(marks)} elements with id mark"
    return [(element.tag, dict(element.attrib)) for element in marks[0].iter()]


def _motion_outside_no_preference(svg: str) -> list[str]:
    """What in an SVG would still move for a reader who asked for less motion: an SVG animation element, a style
    attribute with an animation, or an animation declared outside the <style>'s no-preference blocks."""
    root = ET.fromstring(svg)
    found = []
    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1]
        if tag in ("animate", "animateTransform", "animateMotion", "set"):
            found.append(f"an <{tag}> element")
        if "animation" in element.get("style", ""):
            found.append(f"a style attribute on <{tag}>")
        if tag == "style":
            css = element.text or ""
            # Cut out each no-preference block, up to its matching brace, last first, and look at what is left.
            starts = [m.start() for m in re.finditer(r"@media\s*\(\s*prefers-reduced-motion:\s*no-preference\s*\)", css)]
            for start in reversed(starts):
                end, depth = css.index("{", start) + 1, 1
                while depth and end < len(css):
                    depth += {"{": 1, "}": -1}.get(css[end], 0)
                    end += 1
                css = css[:start] + css[end:]
            if "animation" in css:
                found.append("an animation outside the no-preference block")
    return found


class DocsSiteTest(unittest.TestCase):
    def test_nav_matches_pages(self) -> None:
        nav = [(title.strip(), name) for title, name in _NAV_LINE.findall(MKDOCS_YML.read_text(encoding="utf-8"))]
        self.assertEqual(nav, NAV)
        self.assertEqual(sorted(p.name for p in DOCS.glob("*.md")), sorted(name for _, name in NAV))

    def test_theme_settings(self) -> None:
        text = MKDOCS_YML.read_text(encoding="utf-8")
        for setting in ("name: material", "font: false", "logo: assets/logo.svg", "favicon: assets/logo.svg"):
            self.assertRegex(text, rf"(?m)^\s*{re.escape(setting)}\s*$")
        self.assertNotIn("material/gauge", text)
        # Scripts or analytics would load things from the network.
        for absent in ("extra_javascript", "analytics"):
            self.assertNotIn(absent, text)
        exclude = re.search(r"(?m)^exclude_docs:\s*\|\s*\n((?:[ \t]+\S.*(?:\n|$))+)", text)
        assert exclude is not None, "no exclude_docs block"
        self.assertEqual({line.strip() for line in exclude.group(1).splitlines()}, {"design/", "superpowers/"})
        plugins = re.search(r"(?m)^plugins:\s*\n((?:[ \t]+-.*(?:\n|$))+)", text)
        if plugins is not None:
            self.assertEqual([line.strip() for line in plugins.group(1).splitlines()], ["- search"])

    def test_header_links_the_repository_without_asking_github(self) -> None:
        # Material marks its own link data-md-component="source", and its script then asks GitHub's API for the
        # version, stars and forks from the reader's browser. The site's copy of the link leaves the mark out.
        text = MKDOCS_YML.read_text(encoding="utf-8")
        for setting in ("repo_url: https://github.com/iLivius/tokenoia", "repo_name: iLivius/tokenoia",
                        "repo: fontawesome/brands/github", "custom_dir: tools/docs-theme"):
            self.assertRegex(text, rf"(?m)^\s*{re.escape(setting)}\s*$")
        link = (ROOT / "tools" / "docs-theme" / "partials" / "source.html").read_text(encoding="utf-8")
        markup = re.sub(r"\{#.*?#\}", "", link, flags=re.DOTALL)
        self.assertIn('<a href="{{ config.repo_url }}"', markup)
        self.assertIn('class="md-source"', markup)
        self.assertNotIn("data-md-component", markup)

    def test_site_url_is_where_pages_publishes(self) -> None:
        # MkDocs writes the canonical links, the sitemap and the 404 page's asset paths from it.
        self.assertRegex(MKDOCS_YML.read_text(encoding="utf-8"), rf"(?m)^site_url:\s*{re.escape(SITE_URL)}\s*$")

    def test_palette_follows_the_system_and_toggles(self) -> None:
        # Light and dark, both in the widget's colours. The media queries make the site follow the reader's system
        # setting until they use the toggle in the header; Material then remembers their pick.
        custom = {"primary": "custom", "accent": "custom"}
        self.assertEqual(_palette_entries(MKDOCS_YML.read_text(encoding="utf-8")), [
            {"media": "(prefers-color-scheme: light)", "scheme": "default", **custom,
             "toggle.icon": "material/brightness-7", "toggle.name": "Switch to dark mode"},
            {"media": "(prefers-color-scheme: dark)", "scheme": "slate", **custom,
             "toggle.icon": "material/brightness-4", "toggle.name": "Switch to light mode"},
        ])

    def test_each_scheme_wears_the_widgets_palette(self) -> None:
        rules = dict(_css_rules(EXTRA_CSS.read_text(encoding="utf-8").lower()))
        for scheme, name in SCHEMES.items():
            palette = _palette(name)
            with self.subTest(scheme=scheme):
                block = _declarations(rules[f'[data-md-color-scheme="{scheme}"]'])
                for key in ("bg", "bg2", "tr", "tx", "mu", "ok", "waf", "crf"):
                    self.assertIn(palette[key], block.values(), f"palette.js {name}.{key}")
                self.assertEqual(block["--md-typeset-color"], palette["tx"])
                self.assertEqual(block["--md-typeset-a-color"], palette["ok"])
        # The dark page is the widget's glass, a shade under its cards; the light page is the white of its cards.
        self.assertEqual(_declarations(rules['[data-md-color-scheme="slate"]'])["--md-default-bg-color"], "#0e1016")
        self.assertEqual(_declarations(rules['[data-md-color-scheme="default"]'])["--md-default-bg-color"],
                         _palette("light")["bg"])

    def test_header_and_hovers_follow_the_scheme(self) -> None:
        # primary: custom and accent: custom hand them to extra.css: the header is a surface in the widget's card
        # colour, with its text colour on it, and hovers take the link blue.
        rules = dict(_css_rules(EXTRA_CSS.read_text(encoding="utf-8").lower()))
        for scheme, name in SCHEMES.items():
            palette = _palette(name)
            with self.subTest(scheme=scheme):
                header = _declarations(rules[f'[data-md-color-scheme="{scheme}"][data-md-color-primary="custom"]'])
                self.assertEqual(header["--md-primary-fg-color"], palette["bg"])
                self.assertEqual(header["--md-primary-bg-color"], palette["tx"])
                hover = _declarations(rules[f'[data-md-color-scheme="{scheme}"][data-md-color-accent="custom"]'])
                self.assertEqual(hover["--md-accent-fg-color"], palette["ok"])

    def test_amber_and_red_mark_only_warnings_and_dangers(self) -> None:
        # Amber and red mean warn and critical in the widget, so on the site they colour only warning and danger notes:
        # each scheme names its own as --tokenoia-warn and --tokenoia-critical, and only those notes' rules use them.
        colours = {_palette(name)[key] for name in SCHEMES.values() for key in ("wa", "waf", "cr", "crf")}
        for selector, body in _css_rules(EXTRA_CSS.read_text(encoding="utf-8").lower()):
            for prop, value in _declarations(body).items():
                with self.subTest(selector=selector, property=prop):
                    if any(colour in value for colour in colours):
                        self.assertIn(prop, ("--tokenoia-warn", "--tokenoia-critical"))
                    if re.search(r"var\(--tokenoia-(warn|critical)\b", value):
                        self.assertRegex(selector, r"warning|danger")
        for scheme in SCHEMES:
            with self.subTest(scheme=scheme):
                block = _declarations(dict(_css_rules(EXTRA_CSS.read_text(encoding="utf-8").lower()))
                                      [f'[data-md-color-scheme="{scheme}"]'])
                self.assertIn("--tokenoia-warn", block)
                self.assertIn("--tokenoia-critical", block)

    def test_css_loads_nothing_remote(self) -> None:
        css = EXTRA_CSS.read_text(encoding="utf-8")
        self.assertNotIn("http", css)
        self.assertNotIn("@import", css)


class DocsPagesTest(unittest.TestCase):
    def page(self, name: str) -> str:
        return (DOCS / name).read_text(encoding="utf-8")

    def test_every_config_key_is_documented(self) -> None:
        text = self.page("configuration.md")
        for table, key, _, _ in tokenoia_config._KEYS:
            # Redeeming stays off until a release adds a confirmation dialog, so the page leaves it out, as the
            # settings template does.
            if (table, key) == ("codex", "redeem_enabled"):
                continue
            with self.subTest(key=f"{table}.{key}" if table else key):
                self.assertIn(f"`{key}`", text)
                if table:
                    self.assertIn(f"[{table}]", text)
        self.assertNotIn("redeem_enabled", text)

    def test_every_command_is_documented(self) -> None:
        text = self.page("use.md")
        for command in ("tokenoia status", "tokenoia status --json", "tokenoia refresh", "tokenoia login claude",
                        "tokenoia offers add", "tokenoia offers list", "tokenoia offers used", "tokenoia offers remove"):
            self.assertIn(command, text)

    def test_install_page_commands(self) -> None:
        text = self.page("install.md")
        block = _code_block_with(text, INSTALL_COMMANDS[0])
        positions = [block.find(command) for command in INSTALL_COMMANDS]
        self.assertNotIn(-1, positions)
        self.assertEqual(positions, sorted(positions))
        for command in ("systemctl --user reset-failed tokenoia", "journalctl --user -u tokenoia"):
            self.assertIn(command, text)

    def test_install_page_gets_and_updates_the_code(self) -> None:
        text = self.page("install.md")
        apt = re.search(r"`sudo apt install ([^`]+)`", text)
        assert apt is not None, "no apt line on the install page"
        self.assertIn("git", apt.group(1).split())
        update = text.split("\n## Update\n", 1)[1].split("\n## ", 1)[0]
        self.assertLess(update.index("git pull"), update.index("make install-user"))

    def test_notifications_are_listed(self) -> None:
        # One line per kind the sentinel and the reminders send (sentinel.py, reminders.py).
        text = self.page("glance.md")
        self.assertIn("## Notifications", text)
        for phrase in ("80 % or 95 %", "when you reach it", "a weekly limit resets", "comes back", "reset early",
                       "new reset credit", "unused Codex reset credits", "72 h, 24 h and 1 h",
                       "can't read Claude or Codex"):
            self.assertIn(phrase, text)
        self.assertIn("when a weekly limit resets or a limit is reset early", self.page("index.md"))

    def test_failed_reads_are_described(self) -> None:
        # A read that fails as unavailable is read again after the manual-refresh gap before it shows (service.py),
        # and the error backoff stops doubling at 60 min (scheduler.py).
        text = self.page("use.md")
        self.assertIn("reads again 2 minutes later", text)
        self.assertIn("at most an hour apart", text)

    def test_config_warning_matches_the_code(self) -> None:
        # config.py only logs a key it doesn't know, so a typo never stops the service; a bad value does.
        text = self.page("configuration.md")
        self.assertNotIn("wrong key", text)
        self.assertIn("A wrong value stops the service", text)
        self.assertIn("is ignored", text)

    def test_panel_shows_the_glance_windows(self) -> None:
        # The panel and the tray show the main windows, plus any other window past the first threshold (view.py).
        text = self.page("glance.md")
        self.assertNotIn("a small dial per window", text)
        self.assertNotIn("a row per window,", text)
        self.assertIn("first threshold", text)

    def test_internal_links_resolve(self) -> None:
        for path in sorted(DOCS.glob("*.md")):
            for target in _relative_targets(path.read_text(encoding="utf-8")):
                with self.subTest(page=path.name, target=target):
                    self.assertTrue((path.parent / target.split("#", 1)[0]).exists())

    def test_pages_load_nothing_remote(self) -> None:
        for path in sorted(DOCS.glob("*.md")):
            text = path.read_text(encoding="utf-8")
            with self.subTest(page=path.name):
                self.assertNotIn("<script", text)
                self.assertNotIn("<iframe", text)
                self.assertNotRegex(text, r"!\[[^\]]*\]\(https?:")
                self.assertNotRegex(text, r'<img[^>]+src="https?:')


class ReadmeTest(unittest.TestCase):
    def test_readme_is_short(self) -> None:
        self.assertLessEqual(len(README.read_text(encoding="utf-8").splitlines()), 80)

    def test_readme_links_resolve(self) -> None:
        for target in _relative_targets(README.read_text(encoding="utf-8")):
            with self.subTest(target=target):
                self.assertTrue((ROOT / target.split("#", 1)[0]).exists())

    def test_readme_quick_start_matches_install_page(self) -> None:
        # The quick start is the install page's block, so the two can't drift apart.
        block = _code_block_with(README.read_text(encoding="utf-8"), INSTALL_COMMANDS[0])
        positions = [block.find(command) for command in INSTALL_COMMANDS]
        self.assertNotIn(-1, positions)
        self.assertEqual(positions, sorted(positions))

    def test_readme_links_the_site(self) -> None:
        self.assertIn(f"]({SITE_URL})", README.read_text(encoding="utf-8"))

    def test_readme_badges_link_the_site(self) -> None:
        # The badge row under the banner is the first thing a visitor sees, so the site has a badge there.
        badges = re.search(r'(?s)<p align="center">[ \t]*\n(.*?)</p>', README.read_text(encoding="utf-8"))
        assert badges is not None, "no badge row"
        self.assertIn(f'<a href="{SITE_URL}">', badges.group(1))

    def test_readme_claims_match_the_code(self) -> None:
        text = README.read_text(encoding="utf-8")
        # A scheduled reset notifies only for a weekly window or a limit you had reached (sentinel.py), and the panel
        # shows the glance windows, not every window.
        self.assertIn("when a weekly limit resets or a limit is reset early", text)
        self.assertNotIn("when a limit resets", text)
        self.assertNotIn("for every window, in the panel", text)

    def test_readme_points_to_the_docs(self) -> None:
        targets = set(_relative_targets(README.read_text(encoding="utf-8")))
        for page in ("docs/index.md", "docs/install.md", "docs/configuration.md", "docs/privacy.md"):
            self.assertIn(page, targets)


class DocsPicturesTest(unittest.TestCase):
    def test_pictures_exist(self) -> None:
        for name in ("popup-cockpit.png", "popup-bars.png"):
            width, height = _png_size(ASSETS / name)
            self.assertGreaterEqual(width, 400, name)
            self.assertGreaterEqual(height, 600, name)
        self.assertLessEqual(_png_size(ASSETS / "panel.png")[1], 64)
        self.assertGreaterEqual(_png_size(ASSETS / "desktop.png")[0], 600)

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
        self.assertEqual(sorted(p.name for p in ASSETS.glob("*.svg") if f"assets/{p.name}" not in users), [])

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

    def test_banner_carries_the_logo_mark(self) -> None:
        self.assertEqual(_mark(BANNER), _mark(LOGO))

    def test_banner_moves_only_without_reduced_motion(self) -> None:
        text = BANNER.read_text(encoding="utf-8")
        self.assertEqual(_motion_outside_no_preference(text), [])
        # Everyone else sees the flame flicker.
        self.assertIn("animation", text)

    def test_banner_flicker_stops_within_five_seconds(self) -> None:
        # Motion that lasts more than 5 s needs a way to pause it (WCAG 2.2.2), and an image has none, so the flame
        # flickers a few times and comes to rest in its normal pose.
        root = ET.fromstring(BANNER.read_text(encoding="utf-8"))
        css = "".join(element.text or "" for element in root.iter() if element.tag.rsplit("}", 1)[-1] == "style")
        declarations = re.findall(r"animation:\s*([^;]+);", css)
        self.assertTrue(declarations)
        for declaration in declarations:
            with self.subTest(animation=declaration):
                tokens = declaration.split()
                self.assertNotIn("infinite", tokens)
                times = [float(t[:-2]) / 1000 if t.endswith("ms") else float(t[:-1])
                         for t in tokens if re.fullmatch(r"\d*\.?\d+m?s", t)]
                counts = [float(t) for t in tokens if re.fullmatch(r"\d*\.?\d+", t)]
                duration, delay = (times + [0.0, 0.0])[:2]
                self.assertLessEqual(delay + duration * (counts[0] if counts else 1), 5)
        keyframes = re.findall(r"@keyframes\s+\w+\s*\{(.*?)\}\s*\}", css, re.DOTALL)
        self.assertTrue(keyframes)
        for body in keyframes:
            self.assertRegex(body, r"0%,\s*100%\s*\{\s*transform:\s*scale\(1,\s*1\);?\s*\}")

    def test_motion_check_sees_motion_outside_the_block(self) -> None:
        banner = BANNER.read_text(encoding="utf-8")
        rule = "    .mid { animation: lick 1.5s infinite; }\n"
        moving = {
            "a rule before the block": banner.replace("    @media", rule + "    @media", 1),
            "a rule after the block": banner.replace("  </style>", rule + "  </style>", 1),
            "an SVG animation element": banner.replace(
                "</title>", '</title>\n  <animate attributeName="opacity" values="1;0.5;1" dur="2s" repeatCount="indefinite"/>', 1),
            "a style attribute": banner.replace(
                '<text x="540" y="256"', '<text style="animation: lick 1.1s infinite" x="540" y="256"', 1),
        }
        for case, svg in moving.items():
            with self.subTest(case=case):
                self.assertNotEqual(svg, banner)
                self.assertTrue(_motion_outside_no_preference(svg))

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

    def test_render_sources_use_the_sample_only(self) -> None:
        sources = sorted(IMAGE_SOURCES.glob("*.qml"))
        self.assertEqual([p.name for p in sources], ["tst_desktop.qml", "tst_panel.qml", "tst_popup.qml"])
        for path in sources:
            text = path.read_text(encoding="utf-8")
            with self.subTest(source=path.name):
                # The sample holds no account data (test_fixtures_sanitized), so neither can the pictures.
                self.assertEqual(set(re.findall(r'"([^"]+\.json)"', text)), {"../../tests/fixtures/view_sample.json"})
                self.assertNotIn("/home/", text)
                imports = re.findall(r'^\s*import\s+"([^"]+)"', text, re.MULTILINE)
                self.assertTrue(imports)
                for target in imports:
                    self.assertTrue(target.startswith("../../plasmoid/io.github.tokenoia/contents/ui"), target)

    def test_docs_images_needs_a_runner(self) -> None:
        # Without the variables of the make that runs the tests, the nested make runs as if started by hand.
        env = {k: v for k, v in os.environ.items() if k not in ("MAKEFLAGS", "MAKELEVEL", "MFLAGS", "QMLTESTRUNNER")}
        result = subprocess.run(["make", "--no-print-directory", "-C", str(ROOT), "docs-images",
                                 "QMLTESTRUNNER=/nonexistent/qmltestrunner"], env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, QML_HINT + "\n")


if __name__ == "__main__":
    unittest.main()
