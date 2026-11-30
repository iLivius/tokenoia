"""The documentation site: mkdocs.yml, the Cockpit colours in extra.css and the pages. Reads the files as text, so it
runs without MkDocs; make docs-check builds the site when MkDocs is installed."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
MKDOCS_YML = ROOT / "mkdocs.yml"
EXTRA_CSS = DOCS / "assets" / "extra.css"
PALETTE_JS = ROOT / "plasmoid" / "io.github.tokenoia" / "contents" / "ui" / "palette.js"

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


if __name__ == "__main__":
    unittest.main()
