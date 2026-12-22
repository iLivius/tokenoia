"""The QML the GNOME dashboard shares with the Plasma widget, and the dashboard's own QML.

The shared files stay in the widget's ui/, which kpackagetool installs as it is, and the dashboard links each one into
its qml/shared/: file by file, since ui/ also holds the Plasma-only files. The shared files and the dashboard's view
import only what qmltestrunner's packages give, so make test-qml loads them; only the window's own files may add the
modules of the dashboard's apt line. Reads the files as text, so it runs without Qt.
"""
import os
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "plasmoid" / "io.github.tokenoia" / "contents" / "ui"
QML = ROOT / "src" / "tokenoia" / "dashboard" / "qml"
SHARED_DIR = QML / "shared"
VIEW = QML / "view"
SHARED = ("Bar.qml", "Dial.qml", "Glyph.qml", "ItemsList.qml", "Legend.qml", "palette.js", "format.js", "cardinfo.js")
# Five levels up from qml/shared/ is the repository's root.
LINK_TARGET = "../../../../../plasmoid/io.github.tokenoia/contents/ui/{}"
# The modules each folder's files may import. The shared files and the view get what the QML test packages give
# (Makefile QML_PACKAGES); the window's files in qml/ itself also get the Controls, Layouts and Window modules.
SHARED_MODULES = {"QtQuick", "QtQuick.Shapes"}
VIEW_MODULES = SHARED_MODULES | {"QtQml"}
WINDOW_MODULES = VIEW_MODULES | {"QtQuick.Controls", "QtQuick.Layouts", "QtQuick.Window"}
# console.* would put the document's text in the journal. A Loader or a component made from a URL would read a file
# after the start, which an update may have replaced by then.
FORBIDDEN = ("console.", "Loader", "createComponent(")
# A module import: import QtQuick.Shapes, or in JavaScript .import QtQuick.LocalStorage 2.0 as Sql.
_MODULE_IMPORT = re.compile(r"^[ \t]*\.?import[ \t]+([A-Za-z_][\w.]*)", re.MULTILINE)
# A quoted import, relative to the importing file: import "../shared", or in JavaScript .import "format.js" as Format.
_QUOTED_IMPORT = re.compile(r'^[ \t]*\.?import[ \t]+"([^"]+)"', re.MULTILINE)


def _dashboard_files() -> list[Path]:
    """The dashboard's own QML and JavaScript files, without the links in shared/."""
    return sorted(p for p in QML.rglob("*") if p.suffix in (".qml", ".js") and SHARED_DIR not in p.parents)


class SharedFilesTest(unittest.TestCase):
    def test_widget_keeps_the_real_files(self) -> None:
        """Each shared file is a regular file in the widget's ui/, which kpackagetool installs and tests/qml import."""
        for name in SHARED:
            with self.subTest(name=name):
                self.assertTrue((UI / name).is_file())
                self.assertFalse((UI / name).is_symlink())

    def test_dashboard_links_each_shared_file(self) -> None:
        """qml/shared/ holds one relative link per shared file and nothing else. A link to the whole of ui/ would bring
        the Plasma-only files along, and copies would drift."""
        self.assertEqual(sorted(p.name for p in SHARED_DIR.iterdir()), sorted(SHARED))
        for name in SHARED:
            link = SHARED_DIR / name
            with self.subTest(name=name):
                self.assertTrue(link.is_symlink())
                self.assertEqual(os.readlink(link), LINK_TARGET.format(name))
                self.assertTrue(link.exists(), "the link dangles")
                self.assertEqual(link.resolve(), (UI / name).resolve())

    def test_shared_imports(self) -> None:
        """The shared files import QtQuick, QtQuick.Shapes and one another only. cardinfo.js imports format.js alone
        and uses nothing of Qt's, so it stays plain JavaScript that any card can call."""
        dial = (UI / "Dial.qml").read_text(encoding="utf-8")
        self.assertEqual(_MODULE_IMPORT.findall(dial), ["QtQuick", "QtQuick.Shapes"])
        self.assertEqual(_QUOTED_IMPORT.findall(dial), ["palette.js"])
        for name in SHARED:
            text = (UI / name).read_text(encoding="utf-8")
            with self.subTest(name=name):
                self.assertLessEqual(set(_MODULE_IMPORT.findall(text)), SHARED_MODULES)
                self.assertLessEqual(set(_QUOTED_IMPORT.findall(text)), set(SHARED))
        cardinfo = (UI / "cardinfo.js").read_text(encoding="utf-8")
        self.assertEqual(_QUOTED_IMPORT.findall(cardinfo), ["format.js"])
        self.assertEqual(_MODULE_IMPORT.findall(cardinfo), [])
        self.assertNotIn("Qt.", cardinfo)


class DashboardQmlTest(unittest.TestCase):
    def test_imports(self) -> None:
        """view/ holds everything the QML tests load, so its files import only the test packages' modules; the window's
        files in qml/ may add Controls, Layouts and Window. Every quoted import resolves."""
        allowed = {QML: WINDOW_MODULES, VIEW: VIEW_MODULES}
        for path in _dashboard_files():
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=str(path.relative_to(QML))):
                self.assertIn(path.parent, allowed, "the dashboard's QML sits in qml/ and qml/view/ only")
                self.assertLessEqual(set(_MODULE_IMPORT.findall(text)), allowed.get(path.parent, set()))
                for target in _QUOTED_IMPORT.findall(text):
                    self.assertTrue((path.parent / target).exists(), f"{path.name} imports missing {target}")

    def test_no_logging_and_no_late_loading(self) -> None:
        """No dashboard or shared file logs, so QML never puts the document's text in the journal, and none loads a
        file after the start."""
        for path in [*_dashboard_files(), *(UI / name for name in SHARED)]:
            text = path.read_text(encoding="utf-8")
            for word in FORBIDDEN:
                with self.subTest(path=path.name, word=word):
                    self.assertNotIn(word, text)

    def test_every_qml_test_runs(self) -> None:
        # Qt Test takes a function whose name ends in _data as another test's table and never runs it by itself.
        for path in sorted([*ROOT.glob("tests/qml/tst_*.qml"), *ROOT.glob("itests/qml/tst_*.qml")]):
            names = set(re.findall(r"function (test_\w+)\(", path.read_text(encoding="utf-8")))
            with self.subTest(path.name):
                tables = {n for n in names if n.endswith("_data")}
                self.assertEqual({n for n in tables if n.removesuffix("_data") not in names}, set())


if __name__ == "__main__":
    unittest.main()
