import os
import tempfile
import time
import unittest
import warnings
from pathlib import Path
from unittest import mock

from tokenoia.providers import binaries
from tokenoia.providers.binaries import (CLAUDE_FLOOR, FoundBinary, cached_run_version, child_env, find_claude_binaries,
                                         find_codex_binary, newest_copy, npm_prefixes, older_claude_copies,
                                         parse_version, pick_claude, run_version)

PKG = ".npm-global/lib/node_modules/@anthropic-ai/claude-code"


class BinariesTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def write(self, rel, text):
        """Create a file holding text under the temp HOME and return its path."""
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def mk(self, rel):
        """Create an empty executable file under the temp HOME and return its path."""
        path = self.write(rel, "")
        path.chmod(0o755)
        return path

    def script(self, rel, body):
        """Create an executable #!/bin/sh script under the temp HOME and return its path."""
        path = self.write(rel, f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)
        return path

    def link(self, rel, target):
        """Create a symlink to target under the temp HOME and return its path."""
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(target)
        return path

    def fail_if_called(self, path):
        self.fail(f"run_version ran {path}")

    def find(self, path_env=""):
        # Only the temp HOME's npm prefix, so the real /usr prefixes are never scanned.
        return find_claude_binaries(self.home, path_env, run_version=self.fail_if_called,
                                    prefixes=[self.home / ".npm-global"])

    def test_parse_version(self):
        self.assertEqual(parse_version("2.1.226 (Claude Code)"), (2, 1, 226))
        self.assertEqual(parse_version("codex-cli 0.164.0-alpha.11.1"), (0, 164, 0))
        self.assertIsNone(parse_version("nope"))

    def test_child_env(self):
        env = {"PATH": "/bin", "RUST_LOG": "trace", "RUST_BACKTRACE": "1", "DEBUG": "1", "ANTHROPIC_LOG": "debug"}
        self.assertEqual(child_env(env), {"PATH": "/bin"})

    def test_pick_newest_meeting_floor(self):
        self.mk(".local/share/claude/versions/2.1.226")
        self.mk(".vscode/extensions/anthropic.claude-code-2.1.319-linux-x64/resources/native-binary/claude")
        self.mk(".cursor/extensions/anthropic.claude-code-2.1.330-linux-x64/resources/native-binary/claude")
        found = self.find()
        self.assertEqual((pick_claude(found).version, pick_claude(found).source), ((2, 1, 330), "cursor"))
        self.assertEqual(sorted(b.version for b in older_claude_copies(found)), [(2, 1, 226), (2, 1, 319)])

    def test_none_meets_floor(self):
        self.mk(".local/share/claude/versions/2.1.226")
        self.assertIsNone(pick_claude(self.find()))

    def test_native_versions_and_path_link_are_one_copy(self):
        self.mk(".local/share/claude/versions/2.1.126")
        self.mk(".local/share/claude/versions/2.1.212")
        self.link(".local/bin/claude", self.mk(".local/share/claude/versions/2.1.332"))
        found = self.find(str(self.home / ".local/bin"))
        self.assertEqual([(b.version, b.source) for b in found], [((2, 1, 332), "path")])
        self.assertEqual(older_claude_copies(found), [])

    def test_obsolete_and_superseded_editor_folders_skipped(self):
        self.mk(".vscode/extensions/anthropic.claude-code-2.1.295-linux-x64/resources/native-binary/claude")
        self.mk(".vscode/extensions/anthropic.claude-code-2.1.331-linux-x64/resources/native-binary/claude")
        self.mk(".cursor/extensions/anthropic.claude-code-2.1.333-linux-x64/resources/native-binary/claude")
        self.write(".cursor/extensions/.obsolete", '{"anthropic.claude-code-2.1.333-linux-x64": true}')
        self.assertEqual([(b.version, b.source) for b in self.find()], [((2, 1, 331), "vscode")])

    def test_npm_copy_listed_as_older(self):
        self.write(f"{PKG}/package.json", '{"version": "2.1.300"}')
        self.link(".npm-global/bin/claude", self.mk(f"{PKG}/bin/claude"))
        self.mk(".cursor/extensions/anthropic.claude-code-2.1.330-linux-x64/resources/native-binary/claude")
        found = self.find()
        self.assertEqual(pick_claude(found).source, "cursor")
        self.assertEqual([(b.version, b.source) for b in older_claude_copies(found)], [((2, 1, 300), "npm")])

    def test_npm_prefixes(self):
        self.assertEqual(npm_prefixes(Path("/h"), {"NPM_CONFIG_PREFIX": "/opt/npm"}),
                         [Path("/opt/npm"), Path("/h/.npm-global"), Path("/h/.local"), Path("/usr/local"),
                          Path("/usr")])

    def test_run_version_cached_by_mtime(self):
        p = self.script("bin/claude", 'echo x >> "$0.count"; echo "2.1.340 (Claude Code)"')
        self.assertEqual([cached_run_version(p), cached_run_version(p)], ["2.1.340 (Claude Code)"] * 2)
        os.utime(p, (1, 1))
        cached_run_version(p)
        self.assertEqual(len(Path(f"{p}.count").read_text().splitlines()), 2)

    def test_failed_probe_is_not_cached(self):
        p = self.script("bin/claude", 'echo x >> "$0.count"; [ "$(wc -l < "$0.count")" -ge 2 ] || exit 1; '
                                      'echo "2.1.340 (Claude Code)"')
        self.assertIsNone(cached_run_version(p))
        self.assertEqual(cached_run_version(p), "2.1.340 (Claude Code)")
        self.assertEqual(cached_run_version(p), "2.1.340 (Claude Code)")
        self.assertEqual(len(Path(f"{p}.count").read_text().splitlines()), 2)

    def test_codex_numeric_extension_order(self):
        self.mk(".vscode/extensions/openai.chatgpt-26.9.1-linux-x64/bin/linux-x86_64/codex")
        self.mk(".vscode/extensions/openai.chatgpt-26.51021.22027-linux-x64/bin/linux-x86_64/codex")
        self.mk(".vscode/extensions/openai.chatgpt-26.60000.1-linux-x64/bin/linux-x86_64/codex")
        self.write(".vscode/extensions/.obsolete", '{"openai.chatgpt-26.60000.1-linux-x64": true}')
        self.assertIn("26.51021.22027", str(find_codex_binary(self.home, "", prefixes=[]).path))
        self.mk("bin/codex")
        self.assertEqual(find_codex_binary(self.home, str(self.home / "bin"), prefixes=[]).source, "path")

    def test_floor_is_inclusive_and_unknown_versions_count_for_nothing(self):
        self.assertEqual(CLAUDE_FLOOR, (2, 1, 329))
        found = [FoundBinary(Path("/a"), None, "path"), FoundBinary(Path("/b"), (2, 1, 328), "vscode"),
                 FoundBinary(Path("/c"), (2, 1, 329), "cursor"), FoundBinary(Path("/d"), (2, 1, 329), "npm")]
        self.assertEqual(pick_claude(found), found[2])   # of equal versions, the copy found first
        self.assertEqual(older_claude_copies(found), [found[1]])
        self.assertIsNone(pick_claude(found[:2]))

    def test_newest_copy_whatever_its_version(self):
        found = [FoundBinary(Path("/a"), None, "path"), FoundBinary(Path("/b"), (2, 1, 226), "vscode"),
                 FoundBinary(Path("/c"), (2, 1, 226), "npm")]
        self.assertIs(newest_copy(found), found[1])   # unknown counts as oldest; of equal versions, the first found
        self.assertIs(newest_copy(found[:1]), found[0])
        self.assertIsNone(newest_copy([]))

    def test_native_versions_ignored_when_path_has_claude(self):
        self.mk(".local/share/claude/versions/2.1.333")   # newer, but nothing runs it
        self.link("bin/claude", self.mk(".local/share/claude/versions/2.1.331"))
        self.assertEqual([(b.version, b.source) for b in self.find(str(self.home / "bin"))], [((2, 1, 331), "path")])

    def test_path_copy_without_version_in_name_asks_the_binary(self):
        self.link("bin/claude", self.mk("lib/claude-code/cli.js"))
        asked = []
        found = find_claude_binaries(self.home, str(self.home / "bin"),
                                     run_version=lambda p: asked.append(p) or "2.1.331 (Claude Code)", prefixes=[])
        self.assertEqual(found, [FoundBinary(self.home / "bin/claude", (2, 1, 331), "path")])
        self.assertEqual(asked, [self.home / "bin/claude"])

    def test_copy_found_twice_is_listed_once(self):
        # npm's bin folder on PATH: the PATH copy and the npm copy are one file, and the PATH copy came first.
        self.write(f"{PKG}/package.json", '{"version": "2.1.330"}')
        self.link(".npm-global/bin/claude", self.mk(f"{PKG}/cli.js"))
        npm = self.home / ".npm-global"
        found = find_claude_binaries(self.home, str(npm / "bin"), run_version=lambda p: "2.1.330 (Claude Code)",
                                     prefixes=[npm])
        self.assertEqual([(b.version, b.source) for b in found], [((2, 1, 330), "path")])

    def test_only_executable_files_count(self):
        self.write(".local/share/claude/versions/2.1.341", "")   # not executable
        (self.home / ".local/share/claude/versions/2.1.340").mkdir()   # a folder
        self.mk(".local/share/claude/versions/latest")   # no version in the name
        self.mk(".local/share/claude/versions/2.1.330")
        self.write(".vscode/extensions/anthropic.claude-code-2.1.335-linux-x64/resources/native-binary/claude", "")
        self.assertEqual([(b.version, b.source) for b in self.find()], [((2, 1, 330), "native")])

    def test_editor_order_and_unreadable_obsolete(self):
        # An .obsolete that isn't JSON, can't be read (a folder) or isn't an object counts as empty.
        self.mk(".vscode/extensions/anthropic.claude-code-2.1.331-linux-x64/resources/native-binary/claude")
        self.write(".vscode/extensions/.obsolete", "{not json")
        self.mk(".vscode-insiders/extensions/anthropic.claude-code-2.1.334-linux-x64/resources/native-binary/claude")
        self.mk(".vscode-oss/extensions/anthropic.claude-code-2.1.333-linux-x64/resources/native-binary/claude")
        (self.home / ".vscode-oss/extensions/.obsolete").mkdir()
        self.mk(".cursor/extensions/anthropic.claude-code-2.1.332-linux-x64/resources/native-binary/claude")
        self.write(".cursor/extensions/.obsolete", '["anthropic.claude-code-2.1.332-linux-x64"]')
        self.assertEqual([(b.version, b.source) for b in self.find()],
                         [((2, 1, 331), "vscode"), ((2, 1, 334), "vscode-insiders"), ((2, 1, 333), "vscodium"),
                          ((2, 1, 332), "cursor")])

    def test_npm_copy_needs_its_bin_inside_the_package(self):
        self.write(f"{PKG}/package.json", '{"version": "2.1.300"}')
        entry = self.link(".npm-global/bin/claude", self.mk("elsewhere/claude"))
        self.assertEqual(self.find(), [])
        entry.unlink()
        self.link(".npm-global/bin/claude", self.mk(f"{PKG}/cli.js"))
        self.write(f"{PKG}/package.json", "not json")   # the version is then unknown
        self.assertEqual(self.find(), [FoundBinary(entry, None, "npm")])

    def test_npm_prefixes_add_nvm_versions_sorted(self):
        nvm = self.home / ".nvm/versions/node"
        for version in ("v22.1.0", "v18.20.4", "v20.11.1"):
            (nvm / version).mkdir(parents=True)
        self.assertEqual(npm_prefixes(self.home, {"NPM_CONFIG_PREFIX": ""}),   # an empty value counts as unset
                         [self.home / ".npm-global", self.home / ".local", Path("/usr/local"), Path("/usr"),
                          nvm / "v18.20.4", nvm / "v20.11.1", nvm / "v22.1.0"])

    def test_run_version_scrubs_env_and_closes_stdin(self):
        p = self.script("bin/claude", 'echo "$(readlink /proc/$$/fd/0) ${RUST_LOG-unset} ${ANTHROPIC_LOG-unset} $KEEP"')
        # The test's own stdin becomes a pipe for the call, so a child that inherited it wouldn't report /dev/null.
        read_end, write_end = os.pipe()
        saved_stdin = os.dup(0)
        try:
            os.dup2(read_end, 0)
            with mock.patch.dict(os.environ, {"RUST_LOG": "trace", "ANTHROPIC_LOG": "debug", "KEEP": "kept"}):
                output = run_version(p)
        finally:
            os.dup2(saved_stdin, 0)
            for fd in (saved_stdin, read_end, write_end):
                os.close(fd)
        self.assertEqual(output, "/dev/null unset unset kept")

    def test_run_version_none_on_failure(self):
        self.assertIsNone(run_version(self.script("bin/fails", 'echo "2.1.340 (Claude Code)"; exit 3')))
        self.assertIsNone(run_version(self.home / "bin/missing"))
        self.assertIsNone(run_version(self.write("bin/plain", '#!/bin/sh\necho "2.1.340 (Claude Code)"\n')))
        self.assertIsNone(run_version(self.mk("bin/empty")))   # no #! line: the exec fails with ENOEXEC

    def test_run_version_sends_sigterm_after_timeout_and_never_kills(self):
        # The child notes SIGTERM (SIGKILL can't be trapped), then runs on until the test creates the go file.
        p = self.script("bin/slow", "\n".join([
            "trap ': > \"$0.term\"' TERM",
            "i=0",
            'while [ ! -e "$0.go" ] && [ $i -lt 200 ]; do sleep 0.05; i=$((i + 1)); done',
            ': > "$0.done"',
        ]))
        term, go, done = (Path(f"{p}.{suffix}") for suffix in ("term", "go", "done"))
        with mock.patch.multiple(binaries, VERSION_TIMEOUT=0.3, TERM_TIMEOUT=0.3), warnings.catch_warnings():
            warnings.simplefilter("ignore", ResourceWarning)   # Popen's warning about the child it leaves running
            self.assertIsNone(run_version(p))
        self.assertFalse(done.exists())   # it returned while the child still runs
        go.touch()
        deadline = time.monotonic() + 10
        while not done.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(done.exists())   # the child finished on its own: it was never killed
        self.assertTrue(term.exists())

    def test_cached_run_version_none_when_gone(self):
        p = self.script("bin/claude", 'echo "2.1.340 (Claude Code)"')
        self.assertEqual(cached_run_version(p), "2.1.340 (Claude Code)")
        p.unlink()
        self.assertIsNone(cached_run_version(p))

    def test_codex_highest_extension_across_editors(self):
        self.assertIsNone(find_codex_binary(self.home, "", prefixes=[]))
        self.mk(".vscode/extensions/openai.chatgpt-26.9.1-linux-x64/bin/linux-x86_64/codex")
        newest = self.mk(".vscode-insiders/extensions/openai.chatgpt-26.10.0-linux-x64/bin/linux-x86_64/codex")
        self.mk(".cursor/extensions/openai.chatgpt-26.10.0-linux-x64/bin/linux-x86_64/codex")   # a tie: earlier wins
        self.assertEqual(find_codex_binary(self.home, "", prefixes=[]),
                         FoundBinary(newest, (26, 10, 0), "vscode-insiders"))

    def test_codex_npm_copy(self):
        # npm's copy under nvm: on no PATH the service has.
        prefix = self.home / ".nvm" / "versions" / "node" / "v24.1.0"
        package = ".nvm/versions/node/v24.1.0/lib/node_modules/@openai/codex"
        self.write(f"{package}/package.json", '{"version": "0.170.0"}')
        entry = self.link(".nvm/versions/node/v24.1.0/bin/codex", self.mk(f"{package}/bin/codex.js"))
        self.assertEqual(find_codex_binary(self.home, "", prefixes=[prefix]), FoundBinary(entry, (0, 170, 0), "npm"))
        # A newer extension copy wins; so does the one on PATH, whatever its version.
        newer = self.mk(".vscode/extensions/openai.chatgpt-26.10.0-linux-x64/bin/linux-x86_64/codex")
        self.assertEqual(find_codex_binary(self.home, "", prefixes=[prefix]).path, newer)
        on_path = self.mk("bin/codex")
        self.assertEqual(find_codex_binary(self.home, str(self.home / "bin"), prefixes=[prefix]).path, on_path)

    def test_codex_npm_entry_must_be_the_package(self):
        prefix = self.home / ".npm-global"
        self.link(".npm-global/bin/codex", self.mk("elsewhere/codex"))
        self.assertIsNone(find_codex_binary(self.home, "", prefixes=[prefix]))

    def test_extension_copies_follow_the_machine(self):
        # VS Code names an extension's folder for its target (linux-x64, linux-arm64); Codex's binary sits in a folder
        # named as uname -m names the machine.
        claude = self.mk(".vscode/extensions/anthropic.claude-code-2.1.331-linux-arm64/resources/native-binary/claude")
        codex = self.mk(".vscode/extensions/openai.chatgpt-26.10.0-linux-arm64/bin/linux-aarch64/codex")
        self.mk(".vscode/extensions/anthropic.claude-code-2.1.340-linux-x64/resources/native-binary/claude")
        with mock.patch("platform.machine", return_value="aarch64"):
            self.assertEqual(self.find(), [FoundBinary(claude, (2, 1, 331), "vscode")])
            self.assertEqual(find_codex_binary(self.home, "", prefixes=[]), FoundBinary(codex, (26, 10, 0), "vscode"))
        with mock.patch("platform.machine", return_value="riscv64"):   # no editor target known: none counts
            self.assertEqual(self.find(), [])
            self.assertIsNone(find_codex_binary(self.home, "", prefixes=[]))

    def test_codex_on_path_is_not_run(self):
        p = self.script("bin/codex", 'echo x >> "$0.count"; echo "codex-cli 0.164.0"')
        self.assertEqual(find_codex_binary(self.home, str(self.home / "bin"), prefixes=[]),
                         FoundBinary(p, None, "path"))
        self.assertFalse(Path(f"{p}.count").exists())
