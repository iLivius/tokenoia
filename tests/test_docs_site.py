"""The documentation site: mkdocs.yml, the Cockpit colours in extra.css and the pages. Reads the files as text, so it
runs without MkDocs; make docs-check builds the site when MkDocs is installed."""
import os
import re
import struct
import subprocess
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
ASSETS = DOCS / "assets"
MKDOCS_YML = ROOT / "mkdocs.yml"
EXTRA_CSS = ASSETS / "extra.css"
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
# One nav entry per line: "  - Title: file.md".
_NAV_LINE = re.compile(r"^[ \t]*-[ \t]+([^:\n]+):[ \t]+(\S+\.md)[ \t]*$", re.MULTILINE)


def _dark_palette() -> dict[str, str]:
    """The widget's Dark colours, read from the dark: { ... } block of palette.js."""
    match = re.search(r"\bdark:\s*\{([^}]*)\}", PALETTE_JS.read_text(encoding="utf-8"))
    assert match is not None, "no dark: { ... } block in palette.js"
    return {key: value.lower() for key, value in re.findall(r'(\w+):\s*"(#[0-9a-fA-F]{6})"', match.group(1))}


def _png_size(path: Path) -> tuple[int, int]:
    """(width, height) from a PNG's IHDR chunk."""
    head = path.read_bytes()[:24]
    if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        raise AssertionError(f"{path.name} is not a PNG")
    return struct.unpack(">II", head[16:24])


def _css_rules(css: str) -> list[tuple[str, str]]:
    """(selector, declarations) for each rule, comments left out. extra.css nests no rules inside others."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    return [(selector.strip(), body) for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)]


class DocsSiteTest(unittest.TestCase):
    def test_nav_matches_pages(self) -> None:
        nav = [(title.strip(), name) for title, name in _NAV_LINE.findall(MKDOCS_YML.read_text(encoding="utf-8"))]
        self.assertEqual(nav, NAV)
        self.assertEqual(sorted(p.name for p in DOCS.glob("*.md")), sorted(name for _, name in NAV))

    def test_theme_settings(self) -> None:
        text = MKDOCS_YML.read_text(encoding="utf-8")
        for setting in ("name: material", "font: false", "scheme: slate"):
            self.assertRegex(text, rf"(?m)^\s*{re.escape(setting)}\s*$")
        # A toggle would add a light scheme. A repository link in the header makes Material fetch the repository's
        # facts from GitHub's API in the reader's browser, and scripts or analytics would load things from the network.
        for absent in ("toggle:", "extra_javascript", "analytics", "repo_url"):
            self.assertNotIn(absent, text)
        exclude = re.search(r"(?m)^exclude_docs:\s*\|\s*\n((?:[ \t]+\S.*(?:\n|$))+)", text)
        assert exclude is not None, "no exclude_docs block"
        self.assertEqual({line.strip() for line in exclude.group(1).splitlines()}, {"design/", "superpowers/"})
        plugins = re.search(r"(?m)^plugins:\s*\n((?:[ \t]+-.*(?:\n|$))+)", text)
        if plugins is not None:
            self.assertEqual([line.strip() for line in plugins.group(1).splitlines()], ["- search"])

    def test_colours_match_widget(self) -> None:
        css = EXTRA_CSS.read_text(encoding="utf-8").lower()
        dark = _dark_palette()
        for key in ("bg", "bg2", "tr", "tx", "mu", "ok", "wa", "cr"):
            self.assertIn(dark[key], css, f"palette.js dark.{key}")
        self.assertRegex(css, r"--md-default-bg-color:\s*#0e1016\b")
        # Amber and red mean warn and critical in the widget, so on the site they colour only warning and danger notes.
        for colour in (dark["wa"], dark["cr"]):
            for selector, body in _css_rules(css):
                if colour in body:
                    self.assertRegex(selector, r"warning|danger", f"{colour} in a rule for {selector!r}")

    def test_css_loads_nothing_remote(self) -> None:
        css = EXTRA_CSS.read_text(encoding="utf-8")
        self.assertNotIn("http", css)
        self.assertNotIn("@import", css)


class DocsPicturesTest(unittest.TestCase):
    def test_pictures_exist(self) -> None:
        for name in ("popup-cockpit.png", "popup-bars.png"):
            width, height = _png_size(ASSETS / name)
            self.assertGreaterEqual(width, 400, name)
            self.assertGreaterEqual(height, 600, name)
        self.assertLessEqual(_png_size(ASSETS / "panel.png")[1], 64)
        self.assertGreaterEqual(_png_size(ASSETS / "desktop.png")[0], 600)

    def test_svgs_are_self_contained(self) -> None:
        for name in ("banner.svg", "favicon.svg"):
            text = (ASSETS / name).read_text(encoding="utf-8")
            tags = {element.tag.rsplit("}", 1)[-1] for element in ET.fromstring(text).iter()}
            self.assertFalse(tags & {"script", "foreignObject", "image"}, name)
            self.assertNotIn("http", text.replace("http://www.w3.org/2000/svg", ""), name)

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
