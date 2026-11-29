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

    def test_kebab_menu_opens_settings(self) -> None:
        """The ⋮ menu ends with "Configure Tokenoia…", which main.qml hands to Plasma's own configure action."""
        full = (UI / "FullView.qml").read_text(encoding="utf-8")
        self.assertIn('text: "Configure Tokenoia…"', full)
        main = (UI / "main.qml").read_text(encoding="utf-8")
        self.assertIn('internalAction("configure")', main)


if __name__ == "__main__":
    unittest.main()
