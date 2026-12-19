"""make test-qml without a qmltestrunner: a hint naming the Qt packages, then a pass; with QML_STRICT=1, as CI runs it,
a failure, so a packaging break can't pass CI unseen."""
import os
import subprocess
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HINT = ("qmltestrunner not found: sudo apt install qt6-declarative-dev-tools qml6-module-qttest qml6-module-qtquick "
        "qml6-module-qtquick-shapes")


class MakeTestQmlTest(unittest.TestCase):
    def make(self, *variables):
        # Without the variables of the make that runs the tests, the nested make runs as if started by hand.
        env = {k: v for k, v in os.environ.items()
               if k not in ("MAKEFLAGS", "MAKELEVEL", "MFLAGS", "QML_STRICT", "QMLTESTRUNNER")}
        return subprocess.run(["make", "--no-print-directory", "-C", str(REPO), "test-qml",
                               "QMLTESTRUNNER=/nonexistent/qmltestrunner", *variables],
                              env=env, capture_output=True, text=True)

    def test_missing_runner_passes_with_a_hint(self):
        result = self.make()
        self.assertEqual((result.returncode, result.stdout), (0, HINT + "\n"), result.stderr)

    def test_strict_fails_without_a_runner(self):
        result = self.make("QML_STRICT=1")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(result.stdout.startswith(HINT + "\n"), result.stdout)

    def test_ci_runs_them_strictly(self):
        self.assertIn("run: make test-qml QML_STRICT=1\n", (REPO / ".github" / "workflows" / "ci.yml").read_text())


if __name__ == "__main__":
    unittest.main()
