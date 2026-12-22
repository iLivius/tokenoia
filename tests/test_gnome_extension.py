"""Tokenoia's GNOME Shell extension (gnome-extension/): its metadata, the names and the tray document it shares with the
service, and its JavaScript's syntax. The extension only runs inside GNOME Shell, so these tests read it rather than
run it: they catch the two sides drifting apart, and a file GNOME Shell would refuse to load.
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from gi.repository import Gio

from tokenoia import APP_ID
from tokenoia.dbus_api import INTERFACE, INTROSPECTION_XML, OBJECT_PATH, SHELL_EXTENSION_NAME
from tokenoia.tray_view import empty_tray_doc

REPO = Path(__file__).resolve().parents[1]
UUID = "tokenoia@ilivius.github.io"
FOLDER = REPO / "gnome-extension" / UUID
SOURCE = (FOLDER / "extension.js").read_text(encoding="utf-8")


def constant(name):
    """The string a top-level const of extension.js holds."""
    match = re.search(rf"^const {name} = '([^']*)';$", SOURCE, re.MULTILINE)
    if match is None:
        raise AssertionError(f"extension.js has no const {name}")
    return match.group(1)


class ExtensionTest(unittest.TestCase):
    def test_the_folder_holds_the_extension_alone(self):
        self.assertEqual(sorted(p.name for p in FOLDER.iterdir()), ["extension.js", "metadata.json"])

    def test_metadata(self):
        metadata = json.loads((FOLDER / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["uuid"], UUID)   # GNOME Shell loads an extension only from a folder named so
        self.assertEqual(metadata["name"], "Tokenoia")
        self.assertEqual(metadata["shell-version"], ["50"])
        self.assertNotIn("session-modes", metadata)   # off on the lock screen, as GNOME Shell does by default
        self.assertTrue(metadata["description"])

    def test_the_names_are_the_services(self):
        self.assertEqual(constant("SERVICE"), APP_ID)
        self.assertEqual(constant("OBJECT_PATH"), OBJECT_PATH)
        self.assertEqual(constant("INTERFACE"), INTERFACE)
        self.assertEqual(constant("PRESENCE"), SHELL_EXTENSION_NAME)
        self.assertEqual(constant("DESKTOP_ID"), f"{APP_ID}.desktop")
        self.assertTrue((REPO / "data" / f"{APP_ID}.desktop").exists())

    def test_it_calls_what_the_api_declares(self):
        [interface] = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION_XML).interfaces
        methods = {m.name: m for m in interface.methods}
        called = set(re.findall(r"this\._call\('(\w+)'", SOURCE))
        self.assertEqual(called, {"GetTray", "RefreshAll", "PrepareSettings"})
        for name in called:   # no arguments in, and a string or nothing out, as _call handles
            with self.subTest(method=name):
                self.assertEqual(methods[name].in_args, [])
                self.assertIn("".join(a.signature for a in methods[name].out_args), ("s", ""))
        self.assertIn("TrayChanged", {s.name for s in interface.signals})
        self.assertIn("'TrayChanged'", SOURCE)

    def test_it_reads_the_keys_the_service_writes(self):
        doc = empty_tray_doc()
        self.assertEqual(set(re.findall(r"\bdoc\??\.(\w+)", SOURCE)), set(doc))
        self.assertEqual(set(re.findall(r"\bdoc\.refresh\?\.(\w+)", SOURCE)), set(doc["refresh"]))

    def test_the_javascript_parses(self):
        # gjs, GNOME Shell's JavaScript engine, parses the module before it resolves its imports. GNOME Shell's own
        # modules exist only inside it, so here the run stops at the first of them: past the parse.
        gjs = shutil.which("gjs")
        if gjs is None:
            self.skipTest("gjs not found: sudo apt install gjs")
        result = subprocess.run([gjs, "-m", str(FOLDER / "extension.js")], capture_output=True, text=True,
                                timeout=60)
        output = result.stdout + result.stderr
        self.assertNotIn("SyntaxError", output)
        self.assertNotIn("Failed to parse module", output)
        self.assertIn("ImportError: Unable to load file from: resource:///org/gnome/shell/", output)


if __name__ == "__main__":
    unittest.main()
