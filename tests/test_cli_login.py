"""tokenoia login claude: runs the found Claude Code's own sign-in, attached to the user's terminal."""
import io
import signal
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tokenoia import cli
from tokenoia.cli import main
from tokenoia.paths import config_path
from tokenoia.providers.binaries import FoundBinary

# A fake claude. For auth status it adds its argv to $FAKE_RECORD.status, prints $FAKE_STATUS and exits with
# $FAKE_STATUS_EXIT (1 by default: not signed in). Otherwise it writes its argv, RUST_LOG and CLAUDE_CONFIG_DIR, one
# per line, to $FAKE_RECORD and nothing to the terminal it inherits, then exits with $FAKE_EXIT. $FAKE_ACTION makes it
# send SIGINT to its parent, as a Ctrl+C in the terminal would, or to itself.
FAKE = """#!/bin/sh
if [ "$1 $2" = "auth status" ]; then
  echo "$@" >> "$FAKE_RECORD.status"; printf '%s' "${FAKE_STATUS-}"; exit "${FAKE_STATUS_EXIT:-1}"
fi
{ printf '%s\\n' "$0" "$@"; printf 'RUST_LOG=%s\\n' "${RUST_LOG-unset}"
  printf 'CLAUDE_CONFIG_DIR=%s\\n' "${CLAUDE_CONFIG_DIR-unset}"; } > "$FAKE_RECORD"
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
        self.bus_calls = []
        self.bus_answer = ConnectionError("Tokenoia isn't on the bus")   # what the service answers Refresh

    def bus_call(self, method, args):
        self.bus_calls.append((method, args))
        if isinstance(self.bus_answer, Exception):
            raise self.bus_answer
        return self.bus_answer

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
        code = main(["login", "claude"], env={**self.env, **env}, out=out, err=err, bus_call=self.bus_call)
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
        self.assertEqual(self.record.read_text().splitlines(),
                         [str(self.claude), "auth", "login", "RUST_LOG=unset", "CLAUDE_CONFIG_DIR=unset"])
        find.assert_not_called()
        self.assertEqual(self.bus_calls, [])   # a failed sign-in asks the service for nothing

    def test_already_signed_in(self):
        self.configure(f'[claude]\nbinary = "{self.claude}"\n')
        self.bus_answer = (True, 0)
        code, out, err = self.login(FAKE_STATUS='{"loggedIn": true, "authMethod": "claude.ai"}', FAKE_STATUS_EXIT="0")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, "Claude Code is already signed in. To sign in again, for example with another account, "
                              "run: tokenoia login claude --force\nRefreshing Claude…\n")
        self.assertFalse(self.record.exists())   # no auth login
        self.assertEqual(Path(f"{self.record}.status").read_text(), "auth status\n")

    def test_force_signs_in_again(self):
        self.configure(f'[claude]\nbinary = "{self.claude}"\n')
        out, err = io.StringIO(), io.StringIO()
        code = main(["login", "claude", "--force"], env={**self.env, "FAKE_STATUS": '{"loggedIn": true}',
                                                         "FAKE_STATUS_EXIT": "0"}, out=out, err=err,
                    bus_call=self.bus_call)
        self.assertEqual((code, out.getvalue()), (0, f"Running {self.claude} auth login\n"
                                                     "Tokenoia picks the sign-in up at its next Claude read.\n"))
        self.assertFalse(Path(f"{self.record}.status").exists())   # not even asked

    def test_any_doubt_signs_in(self):
        # Signed out, an answer that isn't the JSON expected, or a copy too old to know auth status: the sign-in runs.
        self.configure(f'[claude]\nbinary = "{self.claude}"\n')
        for status, exit_code in (('{"loggedIn": false}', "1"), ('{"loggedIn": false}', "0"), ("Logged in", "0"),
                                  ('["loggedIn"]', "0"), ("", "2")):
            with self.subTest(status=status, exit_code=exit_code):
                self.record.unlink(missing_ok=True)
                code, out, _ = self.login(FAKE_STATUS=status, FAKE_STATUS_EXIT=exit_code)
                self.assertEqual(code, 0)
                self.assertTrue(out.startswith(f"Running {self.claude} auth login\n"), out)
                self.assertTrue(self.record.exists())

    def test_config_dir_reaches_the_child(self):
        work = self.dir / "claude-work"
        self.configure(f'[claude]\nbinary = "{self.claude}"\nconfig_dir = "{work}"\n')
        self.assertEqual(self.login()[0], 0)
        self.assertIn(f"CLAUDE_CONFIG_DIR={work}", self.record.read_text().splitlines())

    def test_sign_in_asks_the_service_to_read_claude(self):
        self.configure(f'[claude]\nbinary = "{self.claude}"\n')
        self.bus_answer = (True, 0)
        code, out, err = self.login()
        self.assertEqual((code, out, err), (0, f"Running {self.claude} auth login\nRefreshing Claude…\n", ""))
        self.assertEqual(self.bus_calls, [("Refresh", ("claude",))])
        self.bus_answer = (False, 75)
        self.assertEqual(self.login()[1].splitlines()[-1], "Claude can't be refreshed yet; try again in 75 s.")

    def test_sign_in_without_the_service(self):
        self.configure(f'[claude]\nbinary = "{self.claude}"\n')
        code, out, err = self.login()
        self.assertEqual((code, out, err), (0, f"Running {self.claude} auth login\n"
                                               "Tokenoia picks the sign-in up at its next Claude read.\n", ""))

    def test_sign_in_with_claude_switched_off(self):
        self.configure(f'[claude]\nenabled = false\nbinary = "{self.claude}"\n')
        code, out, err = self.login()
        self.assertEqual((code, out.splitlines()[-1], self.bus_calls),
                         (0, "Claude is switched off in Tokenoia's config.", []))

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
