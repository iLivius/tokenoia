"""Checks on CI's workflow file, for mistakes that only show once GitHub runs it."""
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CI = REPO / ".github" / "workflows" / "ci.yml"


class CiWorkflowTest(unittest.TestCase):
    def test_backslash_line_breaks_sit_in_literal_blocks(self):
        # A trailing backslash continues a command only inside a literal block (`run: |`): in a plain or folded value,
        # YAML turns the line break into a space, so the shell gets an escaped space glued to the next word. That is
        # how apt came to look for " qt6-declarative-dev-tools" on GitHub.
        lines = CI.read_text().splitlines()
        for number, line in enumerate(lines, 1):
            if line.rstrip().endswith("\\"):
                key = next((k for k in reversed(lines[:number]) if re.match(r"\s*(- )?run:", k)), "")
                self.assertRegex(key, r"run:\s*\|", f"ci.yml line {number} continues a command outside a `run: |` block")

    def test_packages_come_from_azures_mirror(self):
        # GitHub's runners sit in Azure. From there archive.ubuntu.com sent the packages at about 160 kB/s, and the
        # install took 17 to 25 minutes. Ubuntu's Azure mirror sits next to the runners; apt must know it before it updates.
        step = re.search(r"- name: Install system packages\n(.*?)\n\s*- ", CI.read_text(), re.S).group(1)
        self.assertIn("azure.archive.ubuntu.com", step)
        self.assertLess(step.index("azure.archive.ubuntu.com"), step.index("apt-get update"))


if __name__ == "__main__":
    unittest.main()
