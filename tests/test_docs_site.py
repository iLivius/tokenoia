"""The documentation site: mkdocs.yml, the Cockpit colours in extra.css and the pages. Reads the files as text, so it
runs without MkDocs; make docs-check builds the site when MkDocs is installed."""
import importlib.util
import io
import os
import re
import struct
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from tokenoia import config as tokenoia_config
from tokenoia.cli import format_status, main
from tokenoia.dashboard import requirements
from tokenoia.dbus_api import INTROSPECTION_XML
from tokenoia.model import Offer, Provider
from tokenoia.notification import Urgency
from tokenoia.providers.binaries import find_claude_binaries
from tokenoia.reminders import due_reminders
from tokenoia.service import NO_TRAY, with_service_path
from tokenoia.settings_file import TEMPLATE
from tokenoia.shared import SENT_KEEP
from tokenoia.view import build_view

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
ASSETS = DOCS / "assets"
README = ROOT / "README.md"
SRC = ROOT / "src" / "tokenoia"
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
# Tokenoia's PPA, its own package source, which brings new versions with the system's updates.
PPA = "ppa:ilivius/tokenoia"
PPA_PAGE = "https://launchpad.net/~ilivius/+archive/ubuntu/tokenoia"
PPA_COMMANDS = [f"sudo add-apt-repository {PPA}", "sudo apt install tokenoia"]
# Without the PPA: the newest release's package, for an install and for an update. Every release has it attached under
# this one name, so GitHub's link to the newest one never changes. -O replaces an earlier download: without it, wget
# saves the new file as tokenoia.deb.1, and apt installs the old one again. In /tmp, apt's own user can read the file.
# It can't in a home folder, which Ubuntu closes to other users, and apt ends with a notice about that. But /tmp is
# everyone's: wget fails when another user has left a file of this name there, and then the && keeps apt from
# installing that one.
DOWNLOAD_COMMANDS = [
    "wget -O /tmp/tokenoia.deb https://github.com/iLivius/tokenoia/releases/latest/download/tokenoia.deb &&",
    "  sudo apt install /tmp/tokenoia.deb"]
# The install, as the install page and the README's quick start give it.
INSTALL_COMMANDS = [*PPA_COMMANDS, "tokenoia login claude", "systemctl --user enable --now tokenoia.service",
                    "tokenoia status"]
# The install from source, on the install page alone. ~/.local/bin joins PATH only at the next login, so the commands
# right after the install name the tokenoia command in full.
SOURCE_COMMANDS = ["git clone https://github.com/iLivius/tokenoia.git", "cd tokenoia", "make install-user",
                   "~/.local/bin/tokenoia login claude", "systemctl --user enable --now tokenoia.service",
                   "~/.local/bin/tokenoia status"]
# Where GitHub Pages publishes the site, from main (.github/workflows/docs.yml).
SITE_URL = "https://ilivius.github.io/tokenoia/"
# A Markdown link or image target: ](target) or ](target "title").
_LINK = re.compile(r'\]\(([^)\s]+)(?:\s+"[^"]*")?\)')
# The pictures in the widget's own colours come twice: under this name for dark pages, and as NAME-light for light ones.
THEMED_PICTURES = ["banner.svg", "gnome.png", "panel.png", "popup-bars.png", "popup-cockpit.png"]
# And these once: the desktop's is the Transparent theme over a wallpaper, and the logo is a dark dial everywhere.
OTHER_PICTURES = ["desktop.png", "logo.svg"]
# The marks that say which pages a picture is for. The site's theme and GitHub both hide the one that doesn't fit.
DARK_PAGES, LIGHT_PAGES = "gh-dark-mode-only", "gh-light-mode-only"
# A picture on a docs page: ![text](assets/name#mark){ size }.
_PICTURE = re.compile(r"!\[([^\]]*)\]\(assets/([^)#\s]+)(?:#([^)\s]*))?\)(\{[^}\n]*\})?")
# One nav entry per line: "  - Title: file.md".
_NAV_LINE = re.compile(r"^[ \t]*-[ \t]+([^:\n]+):[ \t]+(\S+\.md)[ \t]*$", re.MULTILINE)
# An apt install, inline or in a code block, up to its closing backtick or the end of its line.
_APT_INSTALL = re.compile(r"sudo apt install [^`\n]*[^`\s]")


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


def _light(name: str) -> str:
    """The light version of a picture: panel.png's is panel-light.png."""
    stem, suffix = name.rsplit(".", 1)
    return f"{stem}-light.{suffix}"


def _code_block_with(text: str, needle: str) -> str:
    """The first fenced code block that contains needle."""
    for block in re.findall(r"```[^\n]*\n(.*?)```", text, re.DOTALL):
        if needle in block:
            return block
    raise AssertionError(f"no code block with {needle!r}")


def _commands(block: str) -> list[str]:
    """The commands of a shell code block, one per line: each line up to its comment, without trailing spaces."""
    return [command for line in block.splitlines() if (command := re.sub(r"(^|\s)#.*", "", line).rstrip())]


def _relative_targets(text: str) -> list[str]:
    """Link, image, src and srcset targets that point into the repository: no scheme, no same-page anchor."""
    targets = _LINK.findall(text) + re.findall(r'\bsrc(?:set)?="([^"]+)"', text)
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

    def test_top_level_keys_go_above_the_first_table(self) -> None:
        # A key below a table line belongs to that table: role added at the end of the file Settings… makes lands in
        # [codex], where Tokenoia ignores it. So the pages say where the top-level keys go.
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

        def role(text: str) -> str:
            (folder / "config.toml").write_text(text, encoding="utf-8")
            return tokenoia_config.load_config(folder / "config.toml").role

        with self.assertLogs("tokenoia.config", "WARNING") as logs:
            self.assertEqual(role(TEMPLATE + 'role = "secondary"\n'), "primary")
        self.assertIn("ignoring unknown keys: codex.role", logs.output[0])
        top, tables = TEMPLATE.split("\n[tray]\n", 1)
        self.assertEqual(role(f'{top}\nrole = "secondary"\n\n[tray]\n{tables}'), "secondary")
        claim = "above the first table line, such as `[tray]`"
        self.assertIn(claim, self.page("configuration.md").split("\n### Top level\n", 1)[1].split("\n### ", 1)[0])
        self.assertIn(claim, self.page("two-machines.md"))

    def test_every_command_is_documented(self) -> None:
        text = self.page("use.md")
        for command in ("tokenoia status", "tokenoia status --json", "tokenoia dashboard", "tokenoia refresh",
                        "tokenoia login claude", "tokenoia offers add", "tokenoia offers list", "tokenoia offers used",
                        "tokenoia offers remove"):
            self.assertIn(command, text)

    def test_login_says_what_it_does_when_signed_in(self) -> None:
        # Signed in already, tokenoia login claude doesn't sign in again, but asks the service to read Claude all the
        # same, as after a sign-in that works (cli._login).
        home = self.enterContext(tempfile.TemporaryDirectory())
        calls = []
        with (mock.patch("tokenoia.cli._claude_for_login", return_value=Path("/usr/bin/claude")),
              mock.patch("tokenoia.cli._signed_in", return_value=True)):
            code = main(["login", "claude"], env={"HOME": home, "XDG_CONFIG_HOME": home}, out=io.StringIO(),
                        err=io.StringIO(), bus_call=lambda method, args: calls.append((method, args)) or (True, 0))
        self.assertEqual((code, calls), (0, [("Refresh", ("claude",))]))
        section = self.page("use.md").split("\n## Sign in to Claude Code\n", 1)[1].split("\n## ", 1)[0]
        self.assertNotIn("stops there", section)
        self.assertIn("or when Claude Code was signed in already, it asks the running service to read Claude", section)

    def test_install_page_commands(self) -> None:
        text = self.page("install.md")
        self.assertEqual(_commands(_code_block_with(text, INSTALL_COMMANDS[0])), INSTALL_COMMANDS)
        self.assertEqual(_commands(_code_block_with(text, SOURCE_COMMANDS[0])), SOURCE_COMMANDS)
        # A copy in the home folder, as everyone with v0.1.0 has, runs instead of the package's, so it has to go first.
        self.assertLess(text.index("`make uninstall-user`"), text.index(INSTALL_COMMANDS[0]))
        self.assertLess(text.index(INSTALL_COMMANDS[0]), text.index(SOURCE_COMMANDS[0]))
        for command in ("systemctl --user reset-failed tokenoia", "journalctl --user -u tokenoia",
                        "systemctl --user disable --now tokenoia.service"):
            self.assertIn(command, text)

    def test_an_install_without_the_ppa(self) -> None:
        # The system's updates don't bring this one new versions, so the page has to say how to get them.
        section = self.page("install.md").split("\n### Without the PPA\n", 1)[1].split("\n## ", 1)[0]
        self.assertEqual(_commands(_code_block_with(section, DOWNLOAD_COMMANDS[0])), DOWNLOAD_COMMANDS)
        self.assertIn("To update it, run both lines again.", section)

    def test_every_file_names_the_same_ppa(self) -> None:
        # The pages install from the PPA that make ppa-source's last line uploads to.
        self.assertIn(f"dput {PPA} ", (ROOT / "Makefile").read_text(encoding="utf-8"))
        for path in (ROOT / "Makefile", README, *sorted(DOCS.glob("*.md"))):
            text = path.read_text(encoding="utf-8")
            with self.subTest(file=path.name):
                self.assertLessEqual(set(re.findall(r"\bppa:[^\s`]+", text)), {PPA})
                self.assertLessEqual(set(re.findall(r"https://launchpad\.net/~[^\s)]*", text)), {PPA_PAGE})

    def test_an_update_comes_with_the_systems(self) -> None:
        section = self.page("install.md").split("\n## Update\n", 1)[1].split("\n## ", 1)[0]
        self.assertEqual(_commands(_code_block_with(section, "sudo apt update")),
                         [f"sudo apt update && {PPA_COMMANDS[1]}"])
        self.assertIn("](#without-the-ppa)", section)
        # Plasma's settings window has an "About" page for every widget, with the version from its metadata.json.
        self.assertIn('choose "Configure Tokenoia…", then "About"', section)

    def test_no_page_names_one_versions_package(self) -> None:
        # A version in the package's file name or address would be out of date with the next release.
        for path in (README, *sorted(DOCS.glob("*.md"))):
            text = path.read_text(encoding="utf-8")
            with self.subTest(page=path.name):
                self.assertNotRegex(text, r"tokenoia_\d[^\s`]*\.deb")
                self.assertNotRegex(text, r"/releases/download/")

    def test_install_page_says_how_to_check(self) -> None:
        # The line tokenoia status prints for a provider with no reading yet (cli.format_status), as the page quotes it.
        waiting = format_status({"providers": {"claude": None}, "offers": [], "warnings": []},
                                datetime(2026, 12, 1, tzinfo=UTC)).strip()
        text = self.page("install.md")
        self.assertIn("\n## Check that it works\n", text)
        section = text.split("\n## Check that it works\n", 1)[1].split("\n## ", 1)[0]
        self.assertIn("systemctl --user status tokenoia", section)
        self.assertIn(f"`{waiting}`", section)

    def test_uninstall_removes_the_ppa_too(self) -> None:
        section = self.page("install.md").split("\n## Uninstall\n", 1)[1].split("\n## ", 1)[0]
        commands = _commands(_code_block_with(section, "sudo apt remove tokenoia"))
        self.assertEqual(commands[-1], f"sudo add-apt-repository --remove {PPA}")

    def test_uninstall_names_the_dashboards_cache(self) -> None:
        # The dashboard names its app "tokenoia", with no organization (dashboard/app.py), so Qt keeps its QML cache in
        # ~/.cache/tokenoia. make uninstall-user leaves it, as it leaves the data and the settings. The scripts of the
        # package touch no home folder.
        source = (SRC / "dashboard" / "app.py").read_text(encoding="utf-8")
        self.assertIn('QGuiApplication.setApplicationName("tokenoia")', source)
        self.assertNotIn("setOrganizationName", source)
        section = self.page("install.md").split("\n## Uninstall\n", 1)[1].split("\n## ", 1)[0]
        self.assertIn("the dashboard's cache in `~/.cache/tokenoia`", section)
        self.assertIn("`rm -rf ~/.local/state/tokenoia ~/.config/tokenoia ~/.cache/tokenoia`", section)

    def test_an_install_from_source_gets_and_updates_the_code(self) -> None:
        section = self.page("install.md").split("\n## From source\n", 1)[1].split("\n## ", 1)[0]
        apt = re.search(r"`sudo apt install ([^`]+)`", section)
        assert apt is not None, "no apt line for an install from source"
        self.assertIn("git", apt.group(1).split())
        update = section.split("**To update,**", 1)[1].split("\n", 1)[0]
        self.assertLess(update.index("git pull"), update.index("make install-user"))

    def test_install_page_says_where_claude_code_is_found(self) -> None:
        # find_claude_binaries lists the first claude on PATH alone, and looks in Claude Code's native install folder
        # only when PATH has none. The service puts ~/.local/bin, where the native installer links its claude, first
        # when the session's PATH lacks it, and the system folders last (service.with_service_path).
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for path in (home / ".local/share/claude/versions/2.1.400", home / "a/claude", home / "b/claude"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("#!/bin/sh\nexit 1\n")
            path.chmod(0o755)
        on_path = find_claude_binaries(home, f"{home / 'a'}:{home / 'b'}", run_version=lambda binary: "2.1.350",
                                       prefixes=[])
        self.assertEqual([(b.path, b.source) for b in on_path], [(home / "a" / "claude", "path")])
        self.assertEqual([b.source for b in find_claude_binaries(home, "", prefixes=[])], ["native"])
        self.assertEqual(with_service_path({"HOME": "/home/jo", "PATH": "/opt/bin"})["PATH"],
                         "/home/jo/.local/bin:/opt/bin:/usr/local/bin:/usr/bin:/bin")
        text = self.page("install.md")
        for claim in ("On PATH, it takes the first copy only.",
                      "If `~/.local/bin` is missing from it, the service puts that folder first. It adds "
                      "`/usr/local/bin`, `/usr/bin` and `/bin` at the end, when they are missing.",
                      "If there's no `claude` on PATH, Tokenoia also looks in Claude Code's native install folder."):
            self.assertIn(claim, text)

    def test_dashboard_packages_match_the_code(self) -> None:
        # The line the dashboard and the service give when PySide6 is missing (requirements.APT_LINE). The install
        # page lists it, and every page that installs the dashboard's PySide6 gives that same line, whole.
        self.assertIn(requirements.APT_LINE, _APT_INSTALL.findall(self.page("install.md")))
        for path in (README, *sorted(DOCS.glob("*.md"))):
            for line in _APT_INSTALL.findall(path.read_text(encoding="utf-8")):
                if "python3-pyside6.qtquick" in line.split():
                    with self.subTest(page=path.name):
                        self.assertEqual(line, requirements.APT_LINE)

    def test_dashboard_log_is_where_the_page_says(self) -> None:
        # The service starts the dashboard in a scope of its own (launcher.py), so the journal files the dashboard's
        # lines under that scope, which -u tokenoia leaves out. They keep the service's identifier, which -t finds.
        text = self.page("troubleshooting.md")
        section = text.split("\n## The dashboard doesn't open\n", 1)[1].split("\n## ", 1)[0]
        self.assertIn("journalctl --user -t tokenoia", section)

    def test_no_tray_fix_names_the_command(self) -> None:
        # Ubuntu doesn't install the Extensions app by default, so the page and the "No tray found" notification
        # (service.NO_TRAY) give the command that turns AppIndicators on.
        command = "gnome-extensions enable ubuntu-appindicators@ubuntu.com"
        text = self.page("troubleshooting.md")
        section = text.split("\n## No label in the top bar on GNOME\n", 1)[1].split("\n## ", 1)[0]
        self.assertIn(f"`{command}`", section)
        self.assertIn("`sudo apt install gnome-shell-extension-prefs`", section)
        self.assertTrue(NO_TRAY.body.endswith(f": {command}"), NO_TRAY.body)

    def test_the_extension_is_turned_on_after_a_login(self) -> None:
        # GNOME Shell finds a new extension only at login: until then, gnome-extensions enable answers that the
        # extension does not exist. So the install page says to log in again before turning it on, as make
        # install-user does (tests/test_install.py).
        section = self.page("install.md").split("\n## The GNOME Shell extension\n", 1)[1].split("\n## ", 1)[0]
        self.assertLess(section.index("log out and back in"),
                        section.index("gnome-extensions enable tokenoia@ilivius.github.io"))
        self.assertIn("does not exist", section)

    def test_notifications_are_listed(self) -> None:
        # One line per kind the sentinel and the reminders send (sentinel.py, reminders.py).
        text = self.page("glance.md")
        self.assertIn("## Notifications", text)
        for phrase in ("80 % or 95 %", "when you reach it", "a weekly limit resets", "comes back", "reset early",
                       "new reset credit", "unused Codex reset credits", "72 h, 24 h and 1 h",
                       "can't read Claude or Codex"):
            self.assertIn(phrase, text)
        self.assertIn("when a weekly limit resets or a limit is reset early", self.page("index.md"))
        # The notices about the machine itself (service.py, claude_copies.py), the one a failed start sends
        # (service.py) and the reminders' button (reminders.py), quoted as the code shows them: a text changed on one
        # side alone fails here.
        section = text.split("\n## Notifications\n", 1)[1].split("\n## ", 1)[0]
        for shown, source in (("No tray found", "service.py"), ("Older Claude Code copies found", "claude_copies.py"),
                              ("Tokenoia couldn't start", "service.py"), ("Snooze 1 h", "reminders.py")):
            with self.subTest(shown=shown):
                self.assertIn(f'"{shown}"', section)
                self.assertIn(f'"{shown}"', (SRC / source).read_text(encoding="utf-8"))

    def test_quiet_hours_name_what_goes_out_at_once(self) -> None:
        # Quiet hours hold every notification below CRITICAL (gate.py), and "Tokenoia couldn't start" goes out past
        # the gate (service.py). Of the reminders, only the one due within the hour is CRITICAL (reminders.py). So
        # glance.md names that reminder and the failed start as the two that don't wait, and configuration.md the first.
        now = datetime(2026, 12, 1, tzinfo=UTC)

        def urgency(left: timedelta) -> Urgency:
            offer = Offer("a1b2c3d4", Provider.CLAUDE, "A free reset", now + left, None, False, now, "machine")
            [reminder] = due_reminders([], [offer], now, lambda key: False, UTC)
            return reminder.notification.urgency

        self.assertEqual([urgency(timedelta(hours=hours)) for hours in (71, 23, 0.5)],
                         [Urgency.NORMAL, Urgency.NORMAL, Urgency.CRITICAL])
        section = self.page("glance.md").split("\n## Notifications\n", 1)[1].split("\n## ", 1)[0]
        self.assertIn('wait for the morning, all but the 1 h reminders and "Tokenoia couldn\'t start"', section)
        self.assertIn("one due within the hour, the critical kind, goes out at once", self.page("configuration.md"))

    def test_home_pages_say_what_the_numbers_and_reminders_are(self) -> None:
        # Every number is the share of a limit used (view.py), never what is left. Tokenoia finds the Codex reset
        # credits by itself, but a free reset or other offer gets reminders only once tokenoia offers add has added it.
        self.assertIn("\n## Offers\n", self.page("use.md"))
        for path, offers in ((README, "docs/use.md#offers"), (DOCS / "index.md", "use.md#offers")):
            text = path.read_text(encoding="utf-8")
            with self.subTest(page=path.name):
                self.assertNotIn("usage is left", text)
                self.assertIn(f"[`tokenoia offers add`]({offers})", text)

    def test_dbus_api_is_listed(self) -> None:
        # The D-Bus API item lists each method and signal of the service's interface (dbus_api.INTROSPECTION_XML) in a
        # nested list, one per line, and no other name.
        [interface] = ET.fromstring(INTROSPECTION_XML)
        names = [element.get("name") for element in interface if element.tag in ("method", "signal")]
        self.assertTrue(names)
        text = self.page("development.md")
        self.assertIn("\n- **The D-Bus API**", text)
        item = text.split("\n- **The D-Bus API**", 1)[1].split("\n- ", 1)[0]
        self.assertCountEqual(re.findall(r"(?m)^ {4}- `(\w+)`", item), names)

    def test_privacy_page_says_how_long_the_shared_file_keeps_things(self) -> None:
        # Each push drops the sent keys older than shared.SENT_KEEP, and nothing else. A removed offer stays as a
        # tombstone with its title and link (store.remove_offer, export_sync_items), and a push writes what the
        # database holds back into a file that was deleted.
        shared = self.page("privacy.md").split("`tokenoia-shared.json`", 1)[1].split("\n## ", 1)[0]
        self.assertIn(f"The keys of the notifications sent are kept for {SENT_KEEP.days} days, and the rest stays, "
                      "removed offers included.", shared)
        self.assertIn("If you delete the file, each machine writes it again from its database.", shared)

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

    def test_the_page_promises_only_the_warnings_the_view_has(self) -> None:
        # Claude's Fable window at 75 % after 2 of its 7 days runs out before its reset; it is on a thin bar.
        now = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
        window = {"key": "weekly_scoped:fable", "kind": "model_weekly", "label": "Weekly · Fable",
                  "used_percent": 75.0, "resets_at": "2026-12-04T10:00:00Z", "duration_minutes": 10080,
                  "is_headline": False}
        main = {**window, "key": "weekly_all", "kind": "weekly", "label": "Weekly", "used_percent": 20.0}
        health = {"ok": True, "code": "ok", "message": "", "retry_at": None, "since": None}
        section = {"health": health, "plan": "max", "source": "x", "taken_at": "2026-11-29T10:00:00Z",
                   "data_as_of": "2026-11-29T10:00:00Z", "windows": [main, window], "credits_available": None,
                   "credits": None, "extra": {}, "last_good": None}
        view = build_view({"providers": {"claude": section}, "offers": []}, (80, 95), now, UTC)
        fable = view["providers"][0]["meters"][1]
        self.assertEqual((fable["glance"], fable["forecast_text"]), (False, None))
        page = (DOCS / "glance.md").read_text(encoding="utf-8")
        self.assertNotIn("a warning for each window you'll run out of", page)
        self.assertIn("a warning for each window on a large dial that you'll run out of", page)

    def test_switching_codex_off_fits_the_file_settings_makes(self) -> None:
        # The file that the tray's "Settings…" and the dashboard's "Configure Tokenoia…" make has a live [codex] line
        # (settings_file.TEMPLATE). The two lines that switch Codex off, added to it, declare that table twice: the file
        # is no longer valid TOML, and the service stops. So the README and the configuration page give the two lines
        # for a new file, name both entries, and say how to change that file instead.
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

        def load(text: str) -> tokenoia_config.Config:
            (folder / "config.toml").write_text(text, encoding="utf-8")
            return tokenoia_config.load_config(folder / "config.toml")

        labels = ("Settings…", "Configure Tokenoia…")
        self.assertIn(f'"label": _V("s", "{labels[0]}")', (SRC / "tray.py").read_text(encoding="utf-8"))
        self.assertIn(f'text: "{labels[1]}"', (SRC / "dashboard" / "qml" / "DashMenu.qml").read_text(encoding="utf-8"))
        lines = TEMPLATE.splitlines()
        at = next(i for i in range(lines.index("[codex]"), len(lines)) if lines[i].startswith("# enabled = true"))
        lines[at] = lines[at].removeprefix("# ").replace("true", "false", 1)   # the change the pages describe
        self.assertFalse(load("\n".join(lines)).codex_enabled)
        for path, start in ((README, "\nNo Codex?"), (DOCS / "configuration.md", "\n## Switching a provider off\n")):
            section = path.read_text(encoding="utf-8").split(start, 1)[1].split("\n## ", 1)[0]
            before, block = section.split("```toml\n", 1)
            block = block.split("```", 1)[0]
            with self.subTest(page=path.name):
                self.assertFalse(load(block).codex_enabled)   # a new file
                with self.assertRaises(tokenoia_config.ConfigError):
                    load(TEMPLATE + block)
                self.assertTrue(before.endswith("A new file needs only these two lines:\n\n"))
                self.assertIn("remove the `#` from `# enabled = true` and change `true` to `false`", section)
                # Both entries that make the file, by their labels in the menus: on GNOME without the AppIndicators
                # extension there is no tray, and the dashboard's entry is the only one.
                # And whose entry each is: the KDE widget has a "Configure Tokenoia…" too, which makes no such file.
                for owned in ('the tray\'s "Settings…"', 'the dashboard\'s "Configure Tokenoia…"'):
                    self.assertIn(owned, section)
                self.assertIn("second `[codex]` line", section)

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
        # The quick start is the install page's block, command for command, so the two can't drift apart.
        install = (DOCS / "install.md").read_text(encoding="utf-8")
        self.assertEqual(_commands(_code_block_with(README.read_text(encoding="utf-8"), INSTALL_COMMANDS[0])),
                         _commands(_code_block_with(install, INSTALL_COMMANDS[0])))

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

    def test_pictures_come_in_dark_and_light(self) -> None:
        both = [version for name in THEMED_PICTURES for version in (name, _light(name))]
        self.assertEqual(sorted(p.name for p in ASSETS.iterdir() if p.suffix in (".png", ".svg")),
                         sorted(both + OTHER_PICTURES))
        for name in THEMED_PICTURES:
            if name.endswith(".png"):
                with self.subTest(picture=name):
                    self.assertEqual(_png_size(ASSETS / _light(name)), _png_size(ASSETS / name))
                    self.assertNotEqual((ASSETS / _light(name)).read_bytes(), (ASSETS / name).read_bytes())

    def test_pages_show_the_picture_that_fits(self) -> None:
        shown = set()
        for page in sorted(DOCS.glob("*.md")):
            pictures = _PICTURE.findall(page.read_text(encoding="utf-8"))
            with self.subTest(page=page.name):
                dark = [(name, text, size) for text, name, mark, size in pictures if mark == DARK_PAGES]
                light = [(name, text, size) for text, name, mark, size in pictures if mark == LIGHT_PAGES]
                self.assertEqual(light, [(_light(name), text, size) for name, text, size in dark])
                self.assertEqual({name for name, _, _ in dark} - set(THEMED_PICTURES), set())
                # A picture on its own suits both kinds of page.
                self.assertEqual({name for _, name, mark, _ in pictures if mark not in (DARK_PAGES, LIGHT_PAGES)}
                                 - set(OTHER_PICTURES), set())
                shown.update(name for name, _, _ in dark)
        self.assertEqual(shown, set(THEMED_PICTURES))

    def test_the_theme_knows_the_marks(self) -> None:
        spec = importlib.util.find_spec("material")
        if spec is None or spec.origin is None:
            self.skipTest("Material for MkDocs isn't installed")
        styles = Path(spec.origin).parent / "templates" / "assets" / "stylesheets"
        css = "".join(path.read_text(encoding="utf-8") for path in sorted(styles.glob("*.css")))
        for scheme, name in SCHEMES.items():
            hidden = {"light": DARK_PAGES, "dark": LIGHT_PAGES}[name]
            with self.subTest(scheme=scheme):
                self.assertRegex(css, rf'\[data-md-color-scheme="?{scheme}"?\] img\[src\$="#{hidden}"\][^{{}}]*'
                                      r"\{display:none\}")

    def test_the_readme_shows_the_picture_that_fits(self) -> None:
        # GitHub swaps the pictures of a <picture> with the reader's theme there.
        text = README.read_text(encoding="utf-8")
        pictures = re.findall(r'<picture><source media="\(prefers-color-scheme: dark\)" srcset="docs/assets/([^"]+)">'
                              r'<img src="docs/assets/([^"]+)" alt="[^"]+" width="[^"]+"></picture>', text)
        self.assertEqual([dark for dark, _ in pictures], ["banner.svg", "popup-cockpit.png", "gnome.png"])
        self.assertEqual([light for _, light in pictures], [_light(dark) for dark, _ in pictures])
        self.assertEqual(len(re.findall(r"docs/assets/", text)), 2 * len(pictures))

    def test_the_light_banner_is_the_banner_in_light_colours(self) -> None:
        # Only the card, its edge and the words change: the logo's mark is the same on both, and so is its flicker.
        dark, light = _palette("dark"), _palette("light")
        colours = {"#0e1016": light["bg"], **{dark[key]: light[key] for key in ("tr", "tx", "mu")}}

        def parts(path: Path) -> list[tuple[str, dict[str, str], str]]:
            root = ET.fromstring(path.read_text(encoding="utf-8"))
            return [(element.tag.rsplit("}", 1)[-1], dict(element.attrib), element.text or "") for element in root.iter()]

        want = [(tag, {key: colours.get(value, value) for key, value in attributes.items()}
                 if tag in ("rect", "text") else attributes, text) for tag, attributes, text in parts(BANNER)]
        self.assertEqual(parts(ASSETS / _light(BANNER.name)), want)
        self.assertNotEqual(want, parts(BANNER))

    def test_svgs_are_self_contained(self) -> None:
        for name in ("banner.svg", _light("banner.svg"), "logo.svg"):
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
