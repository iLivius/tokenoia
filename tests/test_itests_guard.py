"""The itests package loads only with the marker that make test-integration sets inside dbus-run-session.

Each check imports the package alone, in a child process whose session bus address leads nowhere, so not even a
broken guard lets a test reach a bus.
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class ItestsGuardTest(unittest.TestCase):
    def import_itests(self, **marker):
        env = {k: v for k, v in os.environ.items() if k != "TOKENOIA_ITEST_BUS"}
        env.update(marker, DBUS_SESSION_BUS_ADDRESS="unix:path=/nonexistent/bus")
        return subprocess.run([sys.executable, "-c", "import itests"], cwd=REPO, env=env, capture_output=True,
                              text=True)

    def test_refused_without_the_marker(self):
        result = self.import_itests()
        self.assertEqual(result.returncode, 1)
        self.assertIn("ImportError: The integration tests need a private session bus: run them with make "
                      "test-integration", result.stderr)

    def test_loaded_with_the_marker(self):
        result = self.import_itests(TOKENOIA_ITEST_BUS="1")
        self.assertEqual((result.returncode, result.stderr), (0, ""))


if __name__ == "__main__":
    unittest.main()
