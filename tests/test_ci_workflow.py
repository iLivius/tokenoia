"""CI's commands reach the shell as written. A trailing backslash continues a command only inside a literal
block (`run: |`): in a plain or folded value, YAML turns the line break into a space, so the shell gets an
escaped space glued to the next word. That is how apt came to look for " qt6-declarative-dev-tools" on GitHub."""
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CI = REPO / ".github" / "workflows" / "ci.yml"


class CiWorkflowTest(unittest.TestCase):
    def test_backslash_line_breaks_sit_in_literal_blocks(self):
        lines = CI.read_text().splitlines()
        for number, line in enumerate(lines, 1):
            if line.rstrip().endswith("\\"):
                key = next((k for k in reversed(lines[:number]) if re.match(r"\s*(- )?run:", k)), "")
                self.assertRegex(key, r"run:\s*\|", f"ci.yml line {number} continues a command outside a `run: |` block")


if __name__ == "__main__":
    unittest.main()
