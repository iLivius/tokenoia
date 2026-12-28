"""Tokenoia's GNOME Shell extension (gnome-extension/): its metadata, the names and the tray document it shares with the
service, its JavaScript's syntax, and what panelView.js draws. The extension only runs inside GNOME Shell, so most of
these tests read it rather than run it: they catch the two sides drifting apart, and a file GNOME Shell would refuse to
load. panelView.js needs nothing of GNOME Shell's, so gjs, its JavaScript engine, runs it here.
"""
import json
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

from gi.repository import Gio

from tokenoia import APP_ID
from tokenoia.dbus_api import INTERFACE, INTROSPECTION_XML, OBJECT_PATH, SHELL_EXTENSION_NAME
from tokenoia.tray_view import empty_tray_doc, tray_doc

REPO = Path(__file__).resolve().parents[1]
UUID = "tokenoia@ilivius.github.io"
FOLDER = REPO / "gnome-extension" / UUID
SOURCE = (FOLDER / "extension.js").read_text(encoding="utf-8")
WIDGET = REPO / "plasmoid" / "io.github.tokenoia" / "contents" / "ui"


def constant(name):
    """The string a top-level const of extension.js holds."""
    match = re.search(rf"^const {name} = '([^']*)';$", SOURCE, re.MULTILINE)
    if match is None:
        raise AssertionError(f"extension.js has no const {name}")
    return match.group(1)


class ExtensionTest(unittest.TestCase):
    def test_the_folder_holds_the_extension_alone(self):
        self.assertEqual(sorted(p.name for p in FOLDER.iterdir()), ["extension.js", "metadata.json", "panelView.js"])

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

    def test_it_names_neither_install(self):
        # The same file comes with make install-user and with the .deb package, whose users have no clone to run it in.
        self.assertNotIn("install-user", SOURCE)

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


def widget_colours(theme):
    """A theme's colours in the KDE widget's palette.js, by their names there."""
    block = re.search(rf"\b{theme}: {{(.*?)\n    }}", (WIDGET / "palette.js").read_text(encoding="utf-8"), re.DOTALL)
    return dict(re.findall(r'(\w+): "(#\w+)"', block.group(1)))


def hex_colour(rgb):
    """"#rrggbb" for an SVG's "rgb(100%, 69.8%, 14.1%)"."""
    return "#" + "".join(f"{round(float(part) * 2.55):02x}" for part in re.findall(r"([\d.]+)%", rgb))


class PanelViewTest(unittest.TestCase):
    """What panelView.js draws in the top bar: the KDE widget's panel view (CompactView.qml), in the widget's own
    colours. gjs draws it into an SVG file, where a test can read each line and its colour."""
    SCRIPT = """
        import Cairo from 'cairo';
        const [module, file, providers, text] = ARGV;
        const {HEIGHT, draw, widthOf} = await import(module);
        const size = [widthOf(JSON.parse(providers)), HEIGHT];
        const surface = new Cairo.SVGSurface(file, ...size);
        const cr = new Cairo.Context(surface);
        draw(cr, JSON.parse(providers), text, 'sans-serif');
        cr.$dispose();
        surface.finish();
        print(JSON.stringify(size));
    """

    def setUp(self):
        self.gjs = shutil.which("gjs")
        if self.gjs is None:
            self.skipTest("gjs not found: sudo apt install gjs")
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def draw(self, providers, text="#ffffff"):
        """Draw the providers on a top bar with that text colour. Sets size; lines, each as (colour, opacity, width,
        first point, last point); shapes, the filled ones' colours; and texts, each as (colour, characters)."""
        (self.dir / "draw.js").write_text(self.SCRIPT, encoding="utf-8")
        result = subprocess.run([self.gjs, "-m", str(self.dir / "draw.js"), (FOLDER / "panelView.js").as_uri(),
                                 str(self.dir / "drawn.svg"), json.dumps(providers), text],
                                capture_output=True, text=True, timeout=60)
        if "Typelib file for namespace 'Pango" in result.stderr:
            self.skipTest("Pango's typelibs not found: sudo apt install gir1.2-pango-1.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.size = tuple(json.loads(result.stdout))
        self.lines, self.shapes, self.texts = [], [], []
        svg = "{http://www.w3.org/2000/svg}"
        for element in ET.parse(self.dir / "drawn.svg").getroot():
            if element.tag == f"{svg}g" and element.get("fill"):
                self.texts.append((hex_colour(element.get("fill")), len(element.findall(f"{svg}use"))))
            elif element.tag == f"{svg}path" and element.get("stroke"):
                numbers = [round(float(n), 1) for n in re.findall(r"-?[\d.]+", element.get("d"))]
                self.lines.append((hex_colour(element.get("stroke")), float(element.get("stroke-opacity")),
                                   float(element.get("stroke-width")), tuple(numbers[:2]), tuple(numbers[-2:])))
            elif element.tag == f"{svg}path":
                self.shapes.append(hex_colour(element.get("fill")))

    @staticmethod
    def provider(*dials, letter="C", badge=False):
        return {"letter": letter, "badge": badge,
                "dials": [{"used": 50, "pace": None, "level": "normal", "stale": False, **dial} for dial in dials]}

    def test_a_dial(self):
        self.draw([self.provider({"used": 25, "pace": 50})])
        self.assertEqual(self.size, (57, 26))   # an 18 px letter, 7 px, a 30 x 24 px dial, and 1 px around them
        start, quarter, end = (29.6, 21.0), (29.6, 9.0), (50.4, 21.0)   # of the ring, 240 degrees around (40, 15)
        self.assertEqual(self.lines, [("#ffffff", 0.24, 3.0, start, end),   # the track
                                      (widget_colours("dark")["ok"], 1.0, 3.0, start, quarter),   # a quarter used
                                      ("#ffffff", 1.0, 2.0, (40.0, 5.5), (40.0, 0.0))])   # half of the window passed
        self.assertEqual(self.shapes, ["#c4673f"])
        self.assertEqual(self.texts, [("#ffffff", 1), ("#ffffff", 2)])   # C, 25

    def test_the_colours_are_the_widgets(self):
        for theme, text in (("dark", "#ffffff"), ("light", "#222222")):   # by the top bar's text colour
            colours = widget_colours(theme)
            for dial, ring, digits in (({"level": "normal"}, colours["ok"], text),
                                       ({"level": "warn"}, colours["waf"], colours["wa"]),
                                       ({"level": "critical"}, colours["crf"], colours["cr"]),
                                       ({"stale": True}, colours["mu"], colours["mu"])):
                with self.subTest(theme=theme, **dial):
                    self.draw([self.provider(dial)], text)
                    self.assertEqual([line[0] for line in self.lines], [text, ring])
                    self.assertEqual(self.texts[-1], (digits, 2))
        x, other = re.search(r'glyph === "X" \? "(#\w+)" : "(#\w+)"',
                             (WIDGET / "cardinfo.js").read_text(encoding="utf-8")).groups()
        glyph = (WIDGET / "Glyph.qml").read_text(encoding="utf-8")
        [dot] = re.findall(r'^        color: "(#\w+)"', glyph, re.MULTILINE)
        self.draw([self.provider(letter="C"), self.provider(letter="X", badge=True)])
        self.assertEqual(self.shapes, [other, x, dot])

    def test_the_ends_of_the_scale(self):
        self.draw([self.provider({"used": 0})])
        self.assertEqual(len(self.lines), 1)   # the track alone: no round dot at 0, and no mark without a pace
        self.assertEqual(self.texts[-1], ("#ffffff", 1))
        self.draw([self.provider({"used": 104, "level": "critical"})])
        track, ring = self.lines
        self.assertEqual(ring[3:], track[3:])   # full, and no further
        self.assertEqual(self.texts[-1][1], 3)   # 104, as the widget says it

    def test_no_dial(self):
        self.draw([self.provider(), self.provider({}, letter="X")])
        self.assertEqual(self.size[0], 2 + (18 + 7 + 8) + 12 + (18 + 7 + 30))
        dash = (widget_colours("dark")["mu"], 1)
        self.assertEqual(self.texts, [("#ffffff", 1), dash, ("#ffffff", 1), ("#ffffff", 2)])
        self.draw([])
        self.assertEqual((self.lines, self.shapes, self.texts), ([], [], []))

    def test_it_draws_the_services_document(self):
        view = json.loads((REPO / "tests" / "fixtures" / "view_sample.json").read_text(encoding="utf-8"))
        self.draw(tray_doc(view, datetime(2026, 11, 28, 10, 4, tzinfo=UTC))["providers"])
        self.assertEqual(self.size, (188, 26))
        self.assertEqual([characters for _, characters in self.texts], [1, 2, 2, 1, 2, 2])   # C 34 61 X 22 47
        self.assertEqual(len(self.lines), 4 * 3)   # a track, a ring and a mark per dial


if __name__ == "__main__":
    unittest.main()
