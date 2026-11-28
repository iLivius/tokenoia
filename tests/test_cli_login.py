"""tokenoia login claude: runs the found Claude Code's own sign-in, attached to the user's terminal."""
import io
import os
import signal
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tokenoia import cli
from tokenoia.cli import main
from tokenoia.paths import config_path
from tokenoia.providers.binaries import FoundBinary

# A fake claude. It writes its argv and RUST_LOG, one per line, to $FAKE_RECORD and nothing to the terminal it
# inherits, then exits with $FAKE_EXIT. $FAKE_ACTION makes it send SIGINT to its parent, as a Ctrl+C in the terminal
# would, or to itself.
FAKE = """#!/bin/sh
{ printf '%s\\n' "$0" "$@"; printf 'RUST_LOG=%s\\n' "${RUST_LOG-unset}"; } > "$FAKE_RECORD"
case "$FAKE_ACTION" in
  interrupt-parent) kill -INT "$PPID"; sleep 0.2 ;;
  interrupt-self) kill -INT "$$"; sleep 5 ;;
esac
exit "${FAKE_EXIT:-0}"
"""


class LoginTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.record = self.dir / "record"
        self.env = {"HOME": str(self.dir), "XDG_CONFIG_HOME": str(self.dir / "config"),
                    "XDG_STATE_HOME": str(self.dir / "state"), "PATH": "/usr/bin:/bin",
                    "FAKE_RECORD": str(self.record), "RUST_LOG": "debug"}
        self.claude = self.fake("claude")

    def fake(self, name):
        path = self.dir / "bin" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(FAKE)
        path.chmod(0o755)
        return path

    def configure(self, text):
        path = config_path(self.env)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def login(self, **env):
        out, err = io.StringIO(), io.StringIO()
        code = main(["login", "claude"], env={**self.env, **env}, out=out, err=err)
        return code, out.getvalue(), err.getvalue()

    def found(self, *copies):
        """Patch the scan to return these copies; return the mock."""
        return self.enterContext(mock.patch.object(cli, "find_claude_binaries", return_value=list(copies)))

    def test_configured_copy_runs_auth_login(self):
        self.configure(f'[claude]\nbinary = "{self.claude}"\n')
        find = self.found()
        code, out, err = self.login(FAKE_EXIT="3")
        self.assertEqual((code, out, err), (3, f"Running {self.claude} auth login\n", ""))   # the child's exit status
        # child_env drops RUST_LOG; the configured copy replaces the scan.
        self.assertEqual(self.record.read_text().splitlines(), [str(self.claude), "auth", "login", "RUST_LOG=unset"])
        find.assert_not_called()

    def test_picks_the_copy_the_helper_would_use(self):
        old = self.fake("claude-old")
        find = self.found(FoundBinary(old, (2, 1, 226), "path"), FoundBinary(self.claude, (2, 1, 332), "vscode"))
        self.assertEqual(self.login()[0], 0)
        self.assertEqual(self.record.read_text().splitlines()[:3], [str(self.claude), "auth", "login"])
        find.assert_called_once_with(self.dir, "/usr/bin:/bin")

    def test_any_copy_can_sign_in(self):
        old, unknown = self.fake("claude-old"), self.fake("claude-unknown")
        self.found(FoundBinary(unknown, None, "path"), FoundBinary(old, (2, 1, 226), "native"))
        self.assertEqual(self.login()[0], 0)
        self.assertEqual(self.record.read_text().splitlines()[0], str(old))   # an unknown version counts as oldest

    def test_no_copy_found(self):
        self.found()
        code, out, err = self.login()
        self.assertEqual((code, out, len(err.splitlines())), (1, "", 1))
        self.assertIn("Install Claude Code", err)
        self.assertIn("VS Code", err)
        self.assertFalse(self.record.exists())

    def test_ctrl_c_reaches_the_child_alone(self):
        self.configure(f'[claude]\nbinary = "{self.claude}"\n')
        before = signal.getsignal(signal.SIGINT)
        # The terminal sends SIGINT to the whole foreground group: tokenoia ignores it and keeps waiting...
        self.assertEqual(self.login(FAKE_ACTION="interrupt-parent")[0], 0)
        # ...while the child gets it with the default action, and its status comes back as a shell reports it.
        self.assertEqual(self.login(FAKE_ACTION="interrupt-self")[0], 128 + signal.SIGINT)
        self.assertIs(signal.getsignal(signal.SIGINT), before)

    def test_copy_that_cannot_start(self):
        plain = self.dir / "bin" / "not-executable"
        plain.write_text("")
        self.configure(f'[claude]\nbinary = "{plain}"\n')
        code, out, err = self.login()
        self.assertEqual((code, len(err.splitlines())), (1, 1))
        self.assertIn("can't be started", err)

    def test_invalid_config(self):
        path = self.configure('[claude]\nbinary = "claude"\n')
        code, out, err = self.login()
        self.assertEqual((code, out, err), (2, "", f"{path}: claude.binary must be an absolute path or start with ~\n"))
        self.assertFalse(self.record.exists())


if __name__ == "__main__":
    unittest.main()
