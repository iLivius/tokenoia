"""One version, written by hand in tokenoia/__init__.py: pyproject.toml, the Plasma widget's metadata.json and the GNOME
Shell extension's repeat it, and these tests keep them in step. An install adds the commit it comes from, when git can
tell, and the .deb package adds deb."""
import io
import json
import re
import tomllib
import unittest
from pathlib import Path
from unittest import mock

import tokenoia
from tokenoia.cli import main

REPO = Path(__file__).resolve().parents[1]


class VersionTest(unittest.TestCase):
    def test_pyproject_repeats_it(self):
        with open(REPO / "pyproject.toml", "rb") as f:
            self.assertEqual(tomllib.load(f)["project"]["version"], tokenoia.__version__)

    def test_the_widget_repeats_it(self):
        metadata = json.loads((REPO / "plasmoid" / "io.github.tokenoia" / "metadata.json").read_text())
        self.assertEqual(metadata["KPlugin"]["Version"], tokenoia.__version__)

    def test_the_gnome_extension_repeats_it(self):
        metadata = json.loads((REPO / "gnome-extension" / "tokenoia@ilivius.github.io" / "metadata.json").read_text())
        self.assertEqual(metadata["version-name"], tokenoia.__version__)

    def test_it_is_a_version(self):
        self.assertRegex(tokenoia.__version__, r"^\d+\.\d+\.\d+$")

    def test_version_option(self):
        out = io.StringIO()
        self.assertEqual(main(["--version"], out=out, err=io.StringIO()), 0)
        self.assertEqual(out.getvalue(), f"tokenoia {tokenoia.full_version()}\n")

    def test_the_installed_commit_joins_it(self):
        self.assertEqual(tokenoia.full_version(), tokenoia.__version__)   # from the source tree: no commit
        build = mock.Mock(COMMIT="v0.1.0-12-g1e48a57-dirty")
        with mock.patch.dict("sys.modules", {"tokenoia._build": build}):
            self.assertEqual(tokenoia.full_version(), f"{tokenoia.__version__} (v0.1.0-12-g1e48a57-dirty)")


if __name__ == "__main__":
    unittest.main()
