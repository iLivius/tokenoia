"""The Plasma widget's package files: metadata.json and the KConfigXT defaults."""
import json
import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import tokenoia

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "plasmoid" / "io.github.tokenoia"
_UNSTABLE = ("org.kde.plasma.workspace.dbus", "org.kde.plasma.plasma5support")
_KCFG = "{http://www.kde.org/standards/kcfg/1.0}"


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
        ui = PKG / "contents" / "ui"
        bridge = ui / "Bridge.qml"
        self.assertTrue(bridge.is_file())
        text = bridge.read_text(encoding="utf-8")
        for module in _UNSTABLE:
            self.assertIn(module, text)
        for path in sorted(ui.iterdir()):
            if path.suffix in (".qml", ".js") and path.name != "Bridge.qml":
                content = path.read_text(encoding="utf-8")
                for module in _UNSTABLE:
                    self.assertNotIn(module, content, f"{path.name} imports {module}")


if __name__ == "__main__":
    unittest.main()
