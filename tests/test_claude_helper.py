"""ClaudeHelper and ClaudeProvider, against the scripted fake claude in tests/fakes (never the real claude binary).

The protocol follows the Phase 0 recordings (tests/fixtures/claude/) and the Task 11 rulings: get_usage is the first
method; /usage runs only while the capabilities file says usage_command is true, and its report is the usage_report
key of the synthetic assistant line; the system/init line arrives only with the first user message.
"""
import asyncio
import json
import os
import sys
import tempfile
import threading
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from tokenoia.model import Health
from tokenoia.paths import state_dir
from tokenoia.providers.binaries import FoundBinary
from tokenoia.providers.claude_helper import (CLAUDE_FLAGS, DEFAULT_CAPABILITIES, ISOLATION_FALLBACK_FLAGS,
                                              ClaudeHelper, HelperBusy, classify_claude_error, parse_lockout)
from tokenoia.providers.claude_provider import ClaudeProvider
from tokenoia.timeutil import FakeClock

HELPER_LOG = "tokenoia.providers.claude_helper"
HERE = Path(__file__).resolve().parent
FAKE_CLAUDE = HERE / "fakes" / "fake_claude.py"
FIXTURES = HERE / "fixtures" / "claude"
BERLIN = ZoneInfo("Europe/Berlin")
T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
LOCKOUT_TXT = FIXTURES / "lockout.txt"
RECORDED_AS_OF = datetime(2026, 11, 28, 21, 20, 41, 465761, tzinfo=UTC)   # get_usage_max.json's seven_day_breakdown
RECORDED_WINDOWS = ["weekly_all", "weekly_scoped:fable"]                  # this Ultra account has no 5-hour window
GET_USAGE = {"subtype": "get_usage", "skip_behaviors": True}
ISOLATION = Health(False, "unavailable", "Claude Code loaded your plugins or MCP servers for the background check, "
                                         "so Tokenoia stopped using it.")
BUSY = Health(False, "unavailable", "Another Claude Code check is still running. Tokenoia will keep retrying; "
                                    "run tokenoia status for details.")
UNAVAILABLE = Health(False, "unavailable", "Claude usage is unavailable right now. Tokenoia will keep retrying; "
                                           "run tokenoia status for details.")
SIGN_IN = Health(False, "sign-in-claude", "Sign in to Claude Code: run tokenoia login claude.")


class ClaudeHelperTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.log = self.tmp / "fake.log"
        self.clock = FakeClock(T0)
        self.state = state_dir(self.env("ok"))   # self.tmp / "tokenoia": no test touches the real state folder
        self.state.mkdir(parents=True)
        # The /usage tests don't depend on the shipped default (get_usage first); tests of that default remove it.
        self.write_capabilities({"usage_command": True})
        self.resolve_calls = 0
        self.helpers, self.providers = [], []

    async def asyncTearDown(self):
        # Every child exits before the test's event loop closes: no ResourceWarning, no stray process.
        for p in self.providers:
            await p.close()
        for h in self.helpers:
            if not await h.stop(timeout=5):
                await h.terminate()

    def env(self, scenario, extra=None):
        return {**os.environ, "FAKE_SCENARIO": scenario, "FAKE_LOG": str(self.log), "XDG_STATE_HOME": str(self.tmp),
                **(extra or {})}

    def helper(self, scenario, env=None, **kw):
        h = ClaudeHelper(FAKE_CLAUDE, self.state, self.env(scenario, env), self.clock, BERLIN, **kw)
        self.helpers.append(h)
        return h

    def provider(self, scenario, mode="long-lived", resolve=None, first_binary=None, factory=None):
        """A ClaudeProvider over the fake. The default resolver counts its calls; with first_binary, its first call
        returns that path instead of the fake."""
        def default_resolve():
            self.resolve_calls += 1
            if first_binary is not None and self.resolve_calls == 1:
                return FoundBinary(first_binary, (2, 1, 332), "path")
            return FoundBinary(FAKE_CLAUDE, (2, 1, 332), "path")
        p = ClaudeProvider(resolve or default_resolve, self.clock, mode, self.state, self.env(scenario), BERLIN,
                           helper_factory=factory or ClaudeHelper)
        self.providers.append(p)
        return p

    @staticmethod
    def capturing(created, **options):
        """A helper_factory that keeps each helper it makes in created; options go to ClaudeHelper."""
        def factory(**kw):
            created.append(ClaudeHelper(**kw, **options))
            return created[-1]
        return factory

    def write_capabilities(self, data):
        (self.state / "claude-capabilities.json").write_text(json.dumps(data))

    def default_capabilities(self):
        """Back to the shipped default: no capabilities file."""
        (self.state / "claude-capabilities.json").unlink()

    def log_text(self):
        return self.log.read_text() if self.log.exists() else ""

    def log_lines(self):
        """The lines the fake received, all JSON."""
        return [line for line in self.log_text().splitlines() if line.startswith("{")]

    def requests(self):
        return [json.loads(line)["request"] for line in self.log_lines() if '"control_request"' in line]

    def starts(self):
        return self.log_text().splitlines().count("START")

    def argvs(self):
        return [json.loads(line[5:]) for line in self.log_text().splitlines() if line.startswith("ARGV ")]

    def cwd(self):
        return [line[4:] for line in self.log_text().splitlines() if line.startswith("CWD ")][-1]

    def env_names(self):
        return [json.loads(line[4:]) for line in self.log_text().splitlines() if line.startswith("ENV ")][-1]

    def capabilities(self):
        return json.loads((self.state / "claude-capabilities.json").read_text())

    async def wait_until(self, predicate, timeout=5.0):
        """Poll predicate every 10 ms until it holds; fail after timeout seconds."""
        deadline = asyncio.get_running_loop().time() + timeout
        while not predicate():
            if asyncio.get_running_loop().time() > deadline:
                self.fail("the condition never held")
            await asyncio.sleep(0.01)

    def fixture_ids(self, name):
        """The ids and account values in a fixture: each string under a key ending in id or uuid, or in an account
        block."""
        found = []

        def walk(value, key, in_account):
            if isinstance(value, dict):
                for k, v in value.items():
                    walk(v, k, in_account or k == "account")
            elif isinstance(value, list):
                for v in value:
                    walk(v, key, in_account)
            elif isinstance(value, str) and (in_account or key.lower().endswith(("id", "uuid"))):
                found.append(value)
        walk(json.loads((FIXTURES / name).read_text()), "", False)
        return found

    # Spawning

    async def test_spawn_flags_and_cwd(self):
        await self.helper("ok").read_usage()
        self.assertEqual(self.argvs()[-1][1:], CLAUDE_FLAGS)
        self.assertEqual(self.cwd(), str(self.state / "claude-probe"))

    async def test_child_runs_in_its_own_session(self):
        await self.helper("ok").start()
        self.assertIn("OWN_SESSION true", self.log_text().splitlines())

    async def test_child_env_scrubbed(self):
        await self.helper("ok", env={"RUST_LOG": "trace", "DEBUG": "1", "CLAUDE_CONFIG_DIR": "/cfg"}).read_usage()
        self.assertEqual(self.env_names(), ["CLAUDE_CONFIG_DIR"])

    async def test_safe_mode_fallback(self):
        s = await self.helper("no-safe-mode").read_usage()
        self.assertEqual(self.argvs()[-1][1:], ISOLATION_FALLBACK_FLAGS)
        self.assertTrue(s.health.ok)
        self.assertEqual(self.starts(), 2)   # respawned once

    # Reading usage

    async def test_get_usage_first_by_default(self):
        self.assertEqual(DEFAULT_CAPABILITIES, {"usage_command": False})
        self.default_capabilities()
        s = await self.helper("ok").read_usage()
        self.assertEqual(self.requests(), [{"subtype": "initialize", "hooks": None}, GET_USAGE])
        self.assertNotIn("/usage", self.log_text())
        # The inner response.response is parsed: its windows, its plan (subscription_type) and its as_of.
        self.assertEqual((s.health.ok, s.source, s.plan, [w.key for w in s.windows], s.data_as_of),
                         (True, "get_usage", "max", RECORDED_WINDOWS, RECORDED_AS_OF))

    async def test_get_usage_error_classified(self):
        self.default_capabilities()
        s = await self.helper("lockout").read_usage()   # get_usage answers an error naming the lockout
        self.assertEqual(s.health.code, "rate-limited")
        self.assertEqual((s.windows, s.source, s.data_as_of), ((), "none", None))

    async def test_usage_report_path(self):
        s = await self.helper("ok").read_usage()
        self.assertIn("/usage", self.log_text())
        self.assertNotIn("get_usage", self.log_text())
        # The report is the usage_report key of the synthetic assistant line. The recorded init line lists 18
        # plugins that don't load: the list alone doesn't fail isolation.
        self.assertEqual((s.health.ok, s.source, [w.key for w in s.windows]), (True, "usage_report", RECORDED_WINDOWS))
        self.assertNotIn("isolation_ok", self.capabilities())

    async def test_synthetic_usage_line_is_no_model_turn(self):
        h = self.helper("ok")
        await h.read_usage()
        await h.read_usage()
        self.assertIs(self.capabilities()["usage_command"], True)
        self.assertEqual(self.log_text().count("/usage"), 2)

    async def test_one_plan_string(self):
        h = self.helper("ok")
        self.assertEqual(await h.start(), (None, "Claude Ultra"))   # the recorded account block has no stable id
        self.assertEqual((await h.read_usage()).plan, "Claude Ultra")   # no get_usage answer yet: initialize's plan
        self.write_capabilities({"usage_command": False})
        self.assertEqual((await h.read_usage()).plan, "max")
        self.write_capabilities({"usage_command": True})
        s = await h.read_usage()
        self.assertEqual((s.source, s.plan), ("usage_report", "max"))   # the latest get_usage subscription_type

    async def test_get_usage_fallback(self):
        s = await self.helper("no-usage-report", usage_timeout=0.5).read_usage()
        reqs = [json.loads(line)["request"] for line in self.log_lines() if '"control_request"' in line]
        self.assertIn({"subtype": "get_usage", "skip_behaviors": True}, reqs)
        self.assertTrue(s.health.ok)

    async def test_null_report_classified_without_get_usage(self):
        s = await self.helper("null-report").read_usage()
        self.assertEqual(s.health.code, "rate-limited")
        self.assertNotIn("get_usage", self.log_text())

    async def test_null_report_alone_is_an_error(self):   # the result text names no known error
        s = await self.helper("null-report-plain").read_usage()
        self.assertEqual(s.health, UNAVAILABLE)
        self.assertNotIn("get_usage", self.log_text())

    async def test_error_result_classified_without_get_usage(self):   # is_error, with no known error text
        s = await self.helper("error-result").read_usage()
        self.assertEqual(s.health, UNAVAILABLE)
        self.assertNotIn("get_usage", self.log_text())

    async def test_usage_timeout_is_unavailable(self):
        s = await self.helper("silent", usage_timeout=0.3).read_usage()
        self.assertEqual(s.health.code, "unavailable")
        self.assertNotIn("get_usage", self.log_text())

    async def test_get_usage_timeout_is_unavailable(self):
        self.default_capabilities()
        s = await self.helper("silent", usage_timeout=0.3).read_usage()
        self.assertEqual(s.health, Health(False, "unavailable", "Claude Code didn't answer the usage check. "
                                          "Tokenoia will keep retrying; run tokenoia status for details."))

    def nvm_copy(self, interpreter="node"):
        """A Claude Code copy as npm installs it under nvm: a script run by `#!/usr/bin/env node`, with node beside it
        and on no PATH the service has. Here node is Python, and the script runs the fake."""
        bin_dir = self.tmp / "nvm" / "bin"
        bin_dir.mkdir(parents=True)
        node = bin_dir / "node"
        node.write_text(f"#!/bin/sh\nexec {sys.executable} \"$@\"\n")
        node.chmod(0o755)
        claude = bin_dir / "claude"
        claude.write_text(f"#!/usr/bin/env {interpreter}\nimport os, sys\n"
                          f"os.execv(sys.executable, [sys.executable, {str(FAKE_CLAUDE)!r}, *sys.argv[1:]])\n")
        claude.chmod(0o755)
        return claude

    async def test_an_nvm_copy_finds_its_node(self):
        h = ClaudeHelper(self.nvm_copy(), self.state, self.env("ok", {"PATH": "/usr/bin:/bin"}), self.clock, BERLIN)
        self.helpers.append(h)
        s = await h.read_usage()
        self.assertTrue(s.health.ok, s.health)

    async def test_a_copy_that_exits_at_once_says_so(self):
        h = ClaudeHelper(self.nvm_copy("no-such-node"), self.state, self.env("ok", {"PATH": "/usr/bin:/bin"}),
                         self.clock, BERLIN)
        self.helpers.append(h)
        s = await h.read_usage()
        self.assertEqual(s.health, Health(False, "unavailable", "Claude Code exited as soon as it started (status 127: "
                                          "a program it needs, such as node, wasn't found). Tokenoia will keep "
                                          "retrying; run tokenoia status for details."))

    async def test_model_turn_disables_command(self):
        h = self.helper("model-turn", usage_timeout=0.5)
        s = await h.read_usage()
        await h.read_usage()
        self.assertIs(self.capabilities()["usage_command"], False)
        self.assertEqual(self.log_text().count("/usage"), 1)
        # The read itself went on with get_usage: the model's reply mentions rate limits, but it is no error text.
        self.assertEqual((s.health.ok, s.source), (True, "get_usage"))

    async def test_parser_exception_is_an_error(self):
        p = self.provider("malformed")   # its /usage report has a row without a kind
        with self.assertLogs(HELPER_LOG, "WARNING") as logs:
            s = await p.read()
            await p.read()
        self.assertEqual((s.health, s.windows, s.source), (UNAVAILABLE, (), "none"))
        self.assertEqual(self.starts(), 2)   # an error restarts the long-lived helper
        self.assertTrue(all("KeyError" in line for line in logs.output))
        self.default_capabilities()          # get_usage: a utilization that isn't a number
        with self.assertLogs(HELPER_LOG, "WARNING"):
            self.assertEqual((await p.read()).health, UNAVAILABLE)

    # Sign-in and isolation

    async def test_not_signed_in(self):
        for capabilities in ({"usage_command": True}, {}):
            self.write_capabilities(capabilities)
            h = self.helper("signed-out")
            self.assertEqual((await h.read_usage()).health, SIGN_IN)
            self.assertTrue(await h.stop())
        self.assertEqual(self.requests(), [{"subtype": "initialize", "hooks": None}] * 2)
        self.assertNotIn("/usage", self.log_text())

    async def test_leaky_init_stops_helper(self):
        p = self.provider("leaky-init")
        with self.assertLogs(HELPER_LOG, "WARNING"):
            s = await p.read()
        self.assertEqual(s.health, Health(False, "unavailable", "Claude Code loaded your plugins or MCP servers for "
                                                                "the background check, so Tokenoia stopped using it."))
        self.assertIs(self.capabilities()["isolation_ok"], False)
        await p.read()
        self.assertEqual(self.starts(), 1)

    async def test_leaky_initialize_stops_helper(self):
        self.default_capabilities()   # a get_usage-only helper never sees an init line
        p = self.provider("leaky-initialize")
        with self.assertLogs(HELPER_LOG, "WARNING") as logs:
            s = await p.read()
        self.assertEqual(s.health, ISOLATION)
        self.assertEqual(self.capabilities(), {"isolation_ok": False, "isolation_version": [2, 1, 332]})
        self.assertNotIn("get_usage", self.log_text())
        self.assertEqual((await p.read()).health, ISOLATION)
        self.assertEqual(self.starts(), 1)
        self.assertNotIn("plugin-1", "\n".join(logs.output))

    async def test_hook_line_fails_isolation(self):
        self.default_capabilities()
        with self.assertLogs(HELPER_LOG, "WARNING"):
            s = await self.helper("hook").read_usage()
        self.assertEqual(s.health, ISOLATION)
        self.assertIs(self.capabilities()["isolation_ok"], False)

    async def test_isolation_off_spawns_nothing(self):
        self.write_capabilities({"usage_command": True, "isolation_ok": False, "isolation_version": [2, 1, 332]})
        self.assertEqual((await self.provider("ok").read()).health, ISOLATION)   # the same version resolves
        self.assertEqual((self.starts(), self.resolve_calls), (0, 1))

    async def test_isolation_cleared_after_an_update(self):
        self.write_capabilities({"usage_command": True, "isolation_ok": False, "isolation_version": [2, 1, 332]})
        s = await self.provider("ok", resolve=lambda: FoundBinary(FAKE_CLAUDE, (2, 1, 333), "path")).read()
        self.assertEqual((s.health.ok, self.starts()), (True, 1))
        self.assertEqual(self.capabilities(), {"usage_command": True})   # the record is gone

    async def test_isolation_checked_once_per_version(self):
        version = [(2, 1, 332)]
        p = self.provider("leaky-init", resolve=lambda: FoundBinary(FAKE_CLAUDE, version[0], "path"))
        with self.assertLogs(HELPER_LOG, "WARNING"):
            await p.read()
        self.assertEqual(self.capabilities()["isolation_version"], [2, 1, 332])
        self.assertEqual((await p.read()).health, ISOLATION)
        self.assertEqual(self.starts(), 1)
        version[0] = (2, 1, 333)   # an update: checked once more, and it fails again
        with self.assertLogs(HELPER_LOG, "WARNING"):
            self.assertEqual((await p.read()).health, ISOLATION)
        self.assertEqual((self.starts(), self.capabilities()["isolation_version"]), (2, [2, 1, 333]))
        await p.read()
        self.assertEqual(self.starts(), 2)

    async def test_isolation_without_a_recorded_version_is_checked_again(self):
        self.write_capabilities({"usage_command": True, "isolation_ok": False})   # written by a helper alone
        self.assertTrue((await self.provider("ok").read()).health.ok)
        self.assertEqual(self.starts(), 1)

    # Errors and lockouts

    def test_parse_lockout(self):
        self.assertEqual(parse_lockout("rate limited until 3:14am", datetime(2026, 11, 28, 1, 30, tzinfo=BERLIN),
                                       BERLIN), datetime(2026, 11, 28, 3, 14, tzinfo=BERLIN))
        self.assertEqual(parse_lockout("until 15:14", datetime(2026, 11, 28, 16, 0, tzinfo=BERLIN), BERLIN), None)
        self.assertEqual(parse_lockout("rate limited until 15:14", datetime(2026, 11, 28, 16, 0, tzinfo=BERLIN),
                                       BERLIN), datetime(2026, 11, 28, 17, 0, tzinfo=BERLIN))

    def test_parse_lockout_twelve_hour_clock_and_odd_times(self):
        eleven = datetime(2026, 11, 28, 11, 0, tzinfo=BERLIN)
        noon = parse_lockout("rate limited until 12:30pm", eleven, BERLIN)
        self.assertEqual((noon, noon.utcoffset()), (datetime(2026, 11, 28, 12, 30, tzinfo=BERLIN), timedelta(0)))
        self.assertEqual(parse_lockout("Rate Limited Until 12:15 AM", datetime(2026, 11, 27, 23, 0, tzinfo=BERLIN),
                                       BERLIN), datetime(2026, 11, 28, 0, 15, tzinfo=BERLIN))
        for text in ("rate limited until 13:30pm", "rate limited until 25:00", "rate limited until 10:75"):
            self.assertEqual(parse_lockout(text, eleven, BERLIN), eleven + timedelta(minutes=60), text)

    @unittest.skipUnless(LOCKOUT_TXT.exists(), "Phase 0 recorded no lockout")
    def test_recorded_lockout_text(self):
        self.assertEqual(classify_claude_error(LOCKOUT_TXT.read_text(), T0, BERLIN).code, "rate-limited")

    async def test_lockout_respected(self):
        p = self.provider("lockout")
        s = await p.read()
        self.assertEqual(s.health.code, "rate-limited")
        self.assertEqual((await p.read()).windows, ())
        self.assertEqual(self.starts(), 1)

    async def test_reads_resume_at_retry_at(self):
        p = self.provider("lockout")
        s = await p.read()   # 3:14 Berlin is 16 h away, so the lockout lasts 60 min
        self.assertEqual(s.health, Health(False, "rate-limited", "Claude limits can't be read until Sat 28 Nov 12:00.",
                                          T0 + timedelta(minutes=60)))
        self.clock.advance(timedelta(minutes=59))
        self.assertEqual((await p.read()).health, s.health)
        self.assertEqual(self.starts(), 1)
        self.clock.advance(timedelta(minutes=1))
        await p.read()
        self.assertEqual(self.starts(), 2)

    def test_classify_errors(self):
        now = datetime(2026, 11, 28, 1, 0, tzinfo=BERLIN)
        self.assertEqual(classify_claude_error("HTTP 401 unauthorized", now, BERLIN).code, "sign-in-claude")
        self.assertEqual(classify_claude_error("403 forbidden", now, BERLIN).message,
                         "Claude blocked the request (HTTP 403: region or network).")
        self.assertEqual(classify_claude_error("API Error: 429 Too Many Requests", now, BERLIN),
                         Health(False, "rate-limited", "Claude is limiting usage checks. Tokenoia will try again at "
                                "Sat 28 Nov 02:00.", datetime(2026, 11, 28, 2, 0, tzinfo=BERLIN)))
        self.assertEqual(classify_claude_error("boom", now, BERLIN).message,
                         "Claude usage is unavailable right now. Tokenoia will keep retrying; "
                         "run tokenoia status for details.")

    def test_classify_rules_in_order(self):
        now = datetime(2026, 11, 28, 1, 0, tzinfo=BERLIN)
        lockout = "Claude usage rate limited until 3:14am (HTTP 429)"
        self.assertEqual(classify_claude_error(lockout, datetime(2026, 11, 28, 1, 30, tzinfo=BERLIN), BERLIN),
                         Health(False, "rate-limited", "Claude limits can't be read until Sat 28 Nov 03:14.",
                                datetime(2026, 11, 28, 3, 14, tzinfo=BERLIN)))
        self.assertEqual(classify_claude_error(lockout, now, BERLIN).retry_at,   # 2 h 14 min away: now + 60 min
                         datetime(2026, 11, 28, 2, 0, tzinfo=BERLIN))
        for text in ("Rate limit reached", "TOO MANY REQUESTS", "429 after a 401"):
            self.assertEqual(classify_claude_error(text, now, BERLIN).code, "rate-limited", text)
        for text in ("HTTP 401 unauthorized", "Not logged in · Please run /login", "401 then 403"):
            self.assertEqual(classify_claude_error(text, now, BERLIN), SIGN_IN, text)
        self.assertEqual(classify_claude_error("", now, BERLIN), UNAVAILABLE)

    # Lifecycle

    async def test_stop_never_sigkill(self):
        h = self.helper("slow-exit")
        await h.start()
        self.assertTrue(await h.stop())
        self.assertEqual(h.returncode, 0)
        self.assertNotIn("SIGTERM", self.log_text())   # stop() closes stdin and waits: it never signals

    async def test_stubborn_child_is_never_killed(self):
        with patch("tokenoia.providers.claude_helper.STOP_TIMEOUT", 0.2):
            p = self.provider("stubborn", mode="on-demand")
            await p.read()
            s = await p.read()
            self.assertEqual((s.health.code, self.starts()), ("unavailable", 1))
            self.assertEqual((s.health, self.resolve_calls), (BUSY, 1))   # not even a new start is tried
            with self.assertRaises(HelperBusy):
                await self.helper("ok").start()
            await p.close()
            self.assertIn("SIGTERM", self.log_text())
        await self.helper("ok").start()   # succeeds: the lock was released when the child exited

    async def test_close_reaches_a_helper_whose_start_was_cancelled(self):
        p = self.provider("slow-start")   # answers initialize 0.5 s late
        read = asyncio.create_task(p.read())
        await self.wait_until(lambda: '"subtype":"initialize"' in self.log_text())
        read.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await read
        await p.close()
        self.assertIn("EXIT", self.log_text().splitlines())   # it exited on its own before close() returned

    async def test_start_cancelled_inside_the_spawn(self):
        # The cancel lands right after the fork, while asyncio connects the pipes, where asyncio would SIGKILL the
        # child. It is adopted instead and exits on the EOF of its stdin, and the lock stays taken until it has.
        h = self.helper("slow-exit")   # exits 1 s after EOF
        spawn = asyncio.create_subprocess_exec

        async def cancel_then_spawn(*args, **kwargs):
            starting.cancel()
            return await spawn(*args, **kwargs)

        with patch("asyncio.create_subprocess_exec", cancel_then_spawn):
            starting = asyncio.create_task(h.start())
            with self.assertRaises(asyncio.CancelledError):
                await starting
        self.assertTrue(h.running)
        with self.assertRaises(HelperBusy):
            await self.helper("ok").start()
        self.assertTrue(await h.stop())
        self.assertEqual(h.returncode, 0)   # not -9
        self.assertEqual([line for line in self.log_text().splitlines() if line in ("START", "EOF", "EXIT", "SIGTERM")],
                         ["START", "EOF", "EXIT"])
        await self.helper("ok").start()   # the lock went once the child had exited

    async def test_spawn_failing_after_a_cancel_releases_the_lock(self):
        h = self.helper("ok")

        async def cancel_then_fail(*args, **kwargs):
            starting.cancel()
            await asyncio.sleep(0)   # start() takes the cancel first
            raise FileNotFoundError("no such file")

        # Nobody waits for the failure: asyncio logs no "exception in shielded future" for it.
        with patch("asyncio.create_subprocess_exec", cancel_then_fail), self.assertNoLogs("asyncio"):
            starting = asyncio.create_task(h.start())
            with self.assertRaises(asyncio.CancelledError):
                await starting
            self.assertTrue(await h.stop())   # once the spawn has failed
            await asyncio.sleep(0)   # the failed task's done callbacks run
        self.assertFalse(h.running)
        await self.helper("ok").start()   # no child, so no lock

    async def test_close_reaches_a_helper_whose_stop_was_cancelled(self):
        p = self.provider("stubborn")   # ignores EOF, exits on SIGTERM
        await p.read()
        self.clock.advance(timedelta(minutes=61))
        read = asyncio.create_task(p.read())
        await self.wait_until(lambda: "EOF" in self.log_text().splitlines())   # the restart's stop() is waiting
        read.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await read
        with patch("tokenoia.providers.claude_helper.SHUTDOWN_STOP_TIMEOUT", 0.2):
            await p.close()
        self.assertIn("SIGTERM", self.log_text().splitlines())

    async def test_line_over_limit_dropped(self):
        with (patch("tokenoia.providers.claude_helper.STREAM_LIMIT", 4096),   # the limit is set at spawn
              patch("tokenoia.providers.claude_helper.START_TIMEOUT", 0.5)):
            with self.assertLogs(HELPER_LOG, "WARNING") as logs:
                s = await self.helper("ok").read_usage()   # the initialize reply, about 25 KB on one line
        self.assertEqual(s.health.code, "unavailable")
        self.assertEqual(len(logs.records), 1)
        self.assertNotIn("@", logs.output[0])

    async def test_terminate_waits_at_most_term_timeout(self):
        created = []
        p = self.provider("ignores-sigterm", factory=self.capturing(created))   # ignores EOF and SIGTERM
        await p.read()
        loop = asyncio.get_running_loop()
        with (patch("tokenoia.providers.claude_helper.SHUTDOWN_STOP_TIMEOUT", 0.2),
              patch("tokenoia.providers.claude_helper.TERM_TIMEOUT", 0.3)):
            began = loop.time()
            with self.assertLogs(HELPER_LOG, "WARNING") as logs:
                await p.close()
            took = loop.time() - began
        self.assertTrue(0.45 <= took < 3, took)   # stop() waited 0.2 s, then 0.3 s after SIGTERM
        self.assertIn("SIGTERM", self.log_text().splitlines())
        self.assertEqual(logs.output, [f"WARNING:{HELPER_LOG}:Claude Code still runs 0.3 s after SIGTERM"])
        self.assertIsNone(created[0].returncode)   # left running: never SIGKILLed
        Path(f"{self.log}.release").touch()        # ends the child cleanly: it exits on its own
        self.assertTrue(await created[0].stop(timeout=5))
        self.assertEqual(created[0].returncode, 0)

    def test_shutdown_fits_ubuntus_five_seconds(self):
        # Ubuntu's user manager gets 5 s to stop at logout and shutdown, then everything left is killed.
        from tokenoia.providers import claude_helper, codex_appserver
        for module in (claude_helper, codex_appserver):   # the two providers close together
            with self.subTest(module=module.__name__):
                self.assertLessEqual(module.SHUTDOWN_STOP_TIMEOUT + module.TERM_TIMEOUT, 3.5)

    async def test_single_instance(self):
        a, b = self.helper("ok"), self.helper("ok")
        await a.start()
        with self.assertRaises(HelperBusy):
            await b.start()

    async def test_lock_released_once_the_child_exits(self):
        a = self.helper("ok")
        await a.start()
        self.assertTrue(await a.stop())
        await self.helper("ok").start()

    async def test_busy_lock_spawns_nothing(self):
        await self.helper("ok").start()   # holds the lock
        self.assertEqual((await self.provider("ok").read()).health, BUSY)
        self.assertEqual(self.starts(), 1)

    async def test_concurrent_reads_are_serialized(self):
        p = self.provider("ok")
        a, b = await asyncio.gather(p.read(), p.read())
        self.assertTrue(a.health.ok and b.health.ok)
        self.assertEqual(self.starts(), 1)

    async def test_long_lived_restarts_after_60_minutes(self):
        p = self.provider("ok")
        await p.read()
        self.clock.advance(timedelta(minutes=59))
        await p.read()
        self.assertEqual(self.starts(), 1)
        self.clock.advance(timedelta(minutes=2))
        self.assertTrue((await p.read()).health.ok)
        self.assertEqual(self.starts(), 2)

    async def test_lasting_answers_keep_the_helper(self):
        self.default_capabilities()
        for scenario, health in (("no-limits", "no-limits"), ("no-plan-limits", "unavailable")):
            with self.subTest(scenario):
                starts = self.starts()
                p = self.provider(scenario)
                a, b = await p.read(), await p.read()
                self.assertEqual((a.health.code, b.health.code), (health, health))
                self.assertEqual(self.starts() - starts, 1)   # one helper for both reads
                await p.close()

    async def test_errors_and_sign_in_restart_the_helper(self):
        for scenario in ("error-result", "signed-out", "silent"):   # an error result, no sign-in, no answer
            with self.subTest(scenario):
                starts = self.starts()
                p = self.provider(scenario, factory=self.capturing([], usage_timeout=0.3))
                await p.read()
                await p.read()
                self.assertEqual(self.starts() - starts, 2)
                await p.close()

    async def test_child_exit_restarts_the_helper(self):
        created = []
        p = self.provider("exit-after-read", factory=self.capturing(created))
        await p.read()
        await self.wait_until(lambda: created[0].returncode is not None)
        self.assertTrue((await p.read()).health.ok)
        self.assertEqual(self.starts(), 2)

    async def test_on_demand_spawns_per_read(self):
        p = self.provider("ok", mode="on-demand")
        await p.read()
        await p.read()
        self.assertEqual(self.starts(), 2)

    # Finding the binary

    async def test_no_binary(self):
        s = await self.provider("ok", resolve=lambda: None).read()
        self.assertEqual(s.health,
                         Health(False, "no-binary", "Claude Code isn't installed, or Tokenoia can't find it."))
        self.assertEqual((s.windows, s.source, s.data_as_of), ((), "none", None))

    async def test_below_floor(self):
        s = await self.provider("ok", resolve=lambda: FoundBinary(FAKE_CLAUDE, (2, 1, 300), "npm")).read()
        self.assertEqual(s.health, Health(False, "update-claude", "Update Claude Code to 2.1.329 or newer."))
        self.assertEqual(self.starts(), 0)

    async def test_unknown_version_is_update(self):
        s = await self.provider("ok", resolve=lambda: FoundBinary(FAKE_CLAUDE, None, "path")).read()
        self.assertEqual((s.health.code, self.starts()), ("update-claude", 0))

    async def test_helper_reresolves_missing_binary(self):   # Review Focus 2
        s = await self.provider("ok", first_binary=self.tmp / "gone/claude").read()
        self.assertTrue(s.health.ok)
        self.assertEqual(self.resolve_calls, 2)

    async def test_second_spawn_failure_is_no_binary(self):
        calls = []

        def resolve():
            calls.append(1)
            return FoundBinary(self.tmp / "gone/claude", (2, 1, 332), "path")
        s = await self.provider("ok", resolve=resolve).read()
        self.assertEqual((s.health.code, len(calls), self.starts()), ("no-binary", 2, 0))

    async def test_resolve_runs_off_the_loop_at_every_start(self):
        on_loop_thread = []

        def resolve():
            on_loop_thread.append(threading.current_thread() is threading.main_thread())
            return FoundBinary(FAKE_CLAUDE, (2, 1, 332), "path")
        p = self.provider("ok", mode="on-demand", resolve=resolve)
        await p.read()
        await p.read()
        self.assertEqual(on_loop_thread, [False, False])

    # Logs

    async def test_logs_carry_no_account_data(self):
        with self.assertLogs("tokenoia", "DEBUG") as cm:
            await self.provider("ok").read()
        text = "\n".join(cm.output)
        self.assertNotIn("@", text)
        self.assertEqual([v for v in self.fixture_ids("initialize_response.json") if v in text], [])
