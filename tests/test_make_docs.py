"""make docs-check without MkDocs: a hint naming the packages, then a pass; with DOCS_STRICT=1, as CI runs it, a
failure, so a docs break can't pass CI unseen."""
import os
import subprocess
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CI = REPO / ".github" / "workflows" / "ci.yml"
HINT = "mkdocs not found: sudo apt install mkdocs mkdocs-material"


class MakeDocsCheckTest(unittest.TestCase):
    def make(self, *variables):
        # Without the variables of the make that runs the tests, the nested make runs as if started by hand.
        env = {k: v for k, v in os.environ.items()
               if k not in ("MAKEFLAGS", "MAKELEVEL", "MFLAGS", "DOCS_STRICT", "MKDOCS")}
        return subprocess.run(["make", "--no-print-directory", "-C", str(REPO), "docs-check",
                               "MKDOCS=/nonexistent/mkdocs", *variables],
                              env=env, capture_output=True, text=True)

    def test_missing_mkdocs_passes_with_a_hint(self):
        result = self.make()
        self.assertEqual((result.returncode, result.stdout), (0, HINT + "\n"), result.stderr)

    def test_strict_fails_without_mkdocs(self):
        result = self.make("DOCS_STRICT=1")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(result.stdout.startswith(HINT + "\n"), result.stdout)

    def test_docs_without_mkdocs_gives_the_hint(self):
        env = {k: v for k, v in os.environ.items() if k not in ("MAKEFLAGS", "MAKELEVEL", "MFLAGS", "MKDOCS")}
        result = subprocess.run(["make", "--no-print-directory", "-C", str(REPO), "docs", "MKDOCS=/nonexistent/mkdocs"],
                                env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, HINT + "\n")
        self.assertNotIn("Error 127", result.stderr)

    def test_ci_checks_docs_strictly(self):
        text = CI.read_text()
        self.assertIn("run: make docs-check DOCS_STRICT=1\n", text)
        # The install command continues over several lines with a trailing backslash.
        lines = text.splitlines()
        index = next(i for i, line in enumerate(lines) if "apt-get install" in line)
        command = lines[index]
        while command.rstrip().endswith("\\"):
            index += 1
            command = command.rstrip()[:-1] + " " + lines[index].strip()
        self.assertIn(" mkdocs mkdocs-material", command)


if __name__ == "__main__":
    unittest.main()
