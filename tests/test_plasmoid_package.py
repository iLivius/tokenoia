"""The Plasma widget's package files: metadata.json, the KConfigXT defaults and the QML that wires them up."""
import json
import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import tokenoia

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "plasmoid" / "io.github.tokenoia"
UI = PKG / "contents" / "ui"
_UNSTABLE = ("org.kde.plasma.workspace.dbus", "org.kde.plasma.plasma5support")
_KCFG = "{http://www.kde.org/standards/kcfg/1.0}"
# A quoted import names a file or folder relative to the importing file: import "format.js" as Format.
_QUOTED_IMPORT = re.compile(r'^\s*import\s+"([^"]+)"', re.MULTILINE)


def _block(text: str, opening: str) -> str:
    """The QML block that `opening` (ending in "{") starts, from its opening brace to the matching closing one."""
    if opening not in text:
        raise AssertionError(f"no {opening!r} block")
    start = text.index(opening) + len(opening) - 1
    depth = 0
    for end in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[end], 0)
        if depth == 0:
            return text[start:end + 1]
    raise AssertionError(f"no closing brace for {opening!r}")


def _own_lines(block: str) -> set[str]:
    """A block's own bindings and handlers, one per line, leaving out those of the objects nested in it."""
    lines, depth = set(), 0
    for line in block.splitlines():
        stripped = line.strip()
        if depth == 1 and stripped and not stripped.startswith("//") and not {"{", "}"} & set(stripped):
            lines.add(stripped)
        depth += line.count("{") - line.count("}")
    return lines


class PlasmoidPackageTest(unittest.TestCase):
    def test_metadata(self) -> None:
        meta = json.loads((PKG / "metadata.json").read_text(encoding="utf-8"))
        match = re.search(r"Copyright \(c\) \d+ (.+)", (ROOT / "LICENSE").read_text(encoding="utf-8"))
        assert match is not None
        plugin = meta["KPlugin"]
        self.assertEqual(plugin["Id"], "io.github.tokenoia")
        self.assertEqual(plugin["Name"], "Tokenoia")
        self.assertEqual(plugin["Description"], "Claude and Codex usage limits at a glance")
        self.assertEqual(plugin["Icon"], "utilities-system-monitor")
        self.assertEqual(plugin["Category"], "System Information")
        self.assertEqual(plugin["License"], "MIT")
        self.assertEqual(plugin["Version"], tokenoia.__version__)
        self.assertEqual(plugin["Authors"], [{"Name": match.group(1).strip()}])
        self.assertEqual(meta["KPackageStructure"], "Plasma/Applet")
        self.assertEqual(meta["X-Plasma-API-Minimum-Version"], "6.0")

    def test_config_defaults(self) -> None:
        root = ET.parse(PKG / "contents" / "config" / "main.xml").getroot()
        groups = root.findall(f"{_KCFG}group")
        self.assertEqual([g.get("name") for g in groups], ["General"])
        entries = {e.get("name"): e for e in groups[0].findall(f"{_KCFG}entry")}
        self.assertEqual({k: (e.get("type"), e.findtext(f"{_KCFG}default")) for k, e in entries.items()},
                         {"look": ("String", "cockpit"), "theme": ("String", "system"),
                          "transparency": ("Int", "40")})
        t = entries["transparency"]
        self.assertEqual((t.findtext(f"{_KCFG}min"), t.findtext(f"{_KCFG}max")), ("0", "100"))

    def test_unstable_imports_only_in_bridge(self) -> None:
        """Only Bridge.qml may import the Plasma modules that carry no stability promise."""
        bridge = UI / "Bridge.qml"
        self.assertTrue(bridge.is_file())
        text = bridge.read_text(encoding="utf-8")
        for module in _UNSTABLE:
            self.assertIn(module, text)
        for path in sorted(UI.iterdir()):
            if path.suffix in (".qml", ".js") and path.name != "Bridge.qml":
                content = path.read_text(encoding="utf-8")
                for module in _UNSTABLE:
                    self.assertNotIn(module, content, f"{path.name} imports {module}")

    def test_views_exist_and_main_wires_them(self) -> None:
        """main.qml puts CompactView in the panel and FullView in the popup or on the desktop, with no applet frame."""
        for name in ("main.qml", "CompactView.qml", "FullView.qml"):
            self.assertTrue((UI / name).is_file(), name)
        main = (UI / "main.qml").read_text(encoding="utf-8")
        for word in ("compactRepresentation", "fullRepresentation", "NoBackground"):
            self.assertIn(word, main)
        qml = sorted(UI.glob("*.qml"))
        self.assertTrue(qml)
        for path in qml:
            for target in _QUOTED_IMPORT.findall(path.read_text(encoding="utf-8")):
                self.assertTrue((path.parent / target).exists(), f"{path.name} imports missing {target}")

    def test_menu_and_settings_wired(self) -> None:
        """The right-click menu offers look and theme as exclusive groups, and the settings page edits the same keys."""
        main = (UI / "main.qml").read_text(encoding="utf-8")
        for word in ("contextualActions", "ActionGroup"):
            self.assertIn(word, main)
        config = (PKG / "contents" / "config" / "config.qml").read_text(encoding="utf-8")
        self.assertIn("ConfigAppearance.qml", config)
        page = (UI / "ConfigAppearance.qml").read_text(encoding="utf-8")
        for key in ("cfg_look", "cfg_theme", "cfg_transparency"):
            self.assertIn(key, page)

    def test_settings_page_takes_all_that_plasma_passes(self) -> None:
        """Plasma's settings window passes the page every setting and its default, as cfg_NAME and cfg_NAMEDefault, and
        logs a warning for each one that the page doesn't declare, every time it opens."""
        types = {"String": "string", "Int": "int"}
        entries = ET.parse(PKG / "contents" / "config" / "main.xml").getroot().iter(f"{_KCFG}entry")
        passed = {f"cfg_{entry.get('name')}{suffix}": types[entry.get("type")]
                  for entry in entries for suffix in ("", "Default")}
        page = (UI / "ConfigAppearance.qml").read_text(encoding="utf-8")
        self.assertEqual({name: kind for kind, name in re.findall(r"(?m)^    property (\w+) (cfg_\w+)$", page)}, passed)

    def test_kebab_menu_opens_settings(self) -> None:
        """The ⋮ menu ends with "Configure Tokenoia…", which main.qml hands to Plasma's own configure action."""
        full = (UI / "FullView.qml").read_text(encoding="utf-8")
        self.assertIn('text: "Configure Tokenoia…"', full)
        main = (UI / "main.qml").read_text(encoding="utf-8")
        self.assertIn('internalAction("configure")', main)

    def test_transparent_theme_opens_own_popup(self) -> None:
        """In a panel, the Transparent theme sends a click to Tokenoia's own frameless dialog instead of Plasma's
        popup; the dialog holds a FullView wired as the popup's is, drawing its own background (spec 7.7.6)."""
        main = (UI / "main.qml").read_text(encoding="utf-8")
        self.assertIn('readonly property bool usesOwnPopup: inPanel && Plasmoid.configuration.theme === "transparent"',
                      main)
        route = _block(main, "function setPopupOpen(open: bool) {")
        for word in ("root.usesOwnPopup", "root.expanded = open", "ownPopup.visible = true",
                     "ownPopup.visible = false"):
            self.assertIn(word, route)
        compact = _own_lines(_block(main, "compactRepresentation: CompactView {"))
        self.assertIn("onPopupRequested: open => root.setPopupOpen(open)", compact)
        dialog = _block(main, "PlasmaCore.Dialog {")
        for line in ("backgroundHints: PlasmaCore.Dialog.NoBackground", "visualParent: root.compactRepresentationItem",
                     "hideOnWindowDeactivate: true"):
            self.assertIn(line, _own_lines(dialog))
        own = _own_lines(_block(dialog, "mainItem: FullView {"))
        self.assertIn("ownBackground: true", own)
        full = _own_lines(_block(main, "fullRepresentation: FullView {"))
        self.assertIn("ownBackground: root.planar", full)
        self.assertLessEqual(full - {"desktop: root.planar", "ownBackground: root.planar"}, own)

    def test_transparent_theme_never_shows_plasmas_popup(self) -> None:
        """While the Transparent theme uses the widget's own popup, whatever opens Plasma's popup (the widget's keyboard
        shortcut, say) sets expanded back and opens or closes the own popup instead; and the own popup's path keeps
        expanded false before it shows or hides, so the two popups never show together."""
        main = (UI / "main.qml").read_text(encoding="utf-8")
        redirect = _block(main, "onExpandedChanged: {")
        for word in ("if (root.expanded && root.usesOwnPopup)", "root.expanded = false",
                     "root.setPopupOpen(!(root.ownPopup?.visible ?? false))"):
            self.assertIn(word, redirect)
        self.assertLess(redirect.index("root.expanded = false"), redirect.index("root.setPopupOpen("))
        route = _block(main, "function setPopupOpen(open: bool) {")
        own_path = route[route.index("return"):]
        closed = own_path.index("root.expanded = false")
        self.assertLess(closed, own_path.index("ownPopup.visible = true"))
        self.assertLess(closed, own_path.index("ownPopup.visible = false"))

    def test_own_popup_opens_at_its_content_size(self) -> None:
        """The own popup takes its size from its view. A hidden window's items are laid out only once it draws, so the
        view lays itself out before the popup shows (itests/qml/tst_fullview.qml checks FullView's side); and when the
        dialog sets the view to a smaller window's size, the view takes its height back once that is over."""
        main = (UI / "main.qml").read_text(encoding="utf-8")
        route = _block(main, "function setPopupOpen(open: bool) {")
        self.assertIn(".layOut()", route)
        self.assertLess(route.index(".layOut()"), route.index("ownPopup.visible = true"))
        view = _block(_block(main, "PlasmaCore.Dialog {"), "mainItem: FullView {")
        for line in ("width: Layout.preferredWidth", "height: Layout.preferredHeight"):
            self.assertIn(line, _own_lines(view))
        heal = _block(view, "onHeightChanged: {")
        for word in ("height < Layout.preferredHeight", "Qt.callLater("):
            self.assertIn(word, heal)
        self.assertIn("height = Qt.binding(() => Layout.preferredHeight)", view)

    def test_own_popup_refits_at_most_three_times(self) -> None:
        """The view takes its height back at most three times an opening, so a window held short for reasons of its
        own can't keep the two resizing each other; a new opening gives it three tries again."""
        main = (UI / "main.qml").read_text(encoding="utf-8")
        dialog = _block(main, "PlasmaCore.Dialog {")
        self.assertIn("property int refits: 0", _own_lines(dialog))
        reset = _block(dialog, "onVisibleChanged: {")
        for word in ("if (ownDialog.visible)", "ownDialog.refits = 0"):
            self.assertIn(word, reset)
        view = _block(dialog, "mainItem: FullView {")
        self.assertIn("ownDialog.refits < 3", _block(view, "onHeightChanged: {"))
        fit = _block(view, "function fitHeight() {")
        self.assertIn("ownDialog.refits++", fit)
        self.assertLess(fit.index("ownDialog.refits++"), fit.index("height = Qt.binding("))


if __name__ == "__main__":
    unittest.main()
