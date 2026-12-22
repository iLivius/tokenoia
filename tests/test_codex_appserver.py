"""AppServerClient and CodexProvider, against the scripted fake app-server in tests/fakes (never a real codex)."""
import asyncio
import json
import logging
import os
import tempfile
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from tests.fakes.fake_codex_appserver import REJECTIONS
from tokenoia.model import Health
from tokenoia.providers.binaries import FoundBinary
from tokenoia.providers.codex_appserver import AppServerClient, RpcError, sanitize_error_text
from tokenoia.providers.codex_provider import CodexProvider, classify_codex_error
from tokenoia.timeutil import FakeClock

APPSERVER = "tokenoia.providers.codex_appserver"
FAKE = Path(__file__).parent / "fakes" / "fake_codex_appserver.py"
FIXTURE = Path(__file__).parent / "fixtures" / "codex" / "ratelimits_plus.json"
T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
UNAVAILABLE = Health(False, "unavailable",
                     "Codex didn't answer. Tokenoia will keep retrying; run tokenoia status for details.")
SIGN_IN = Health(False, "sign-in-codex", "Sign in to Codex with your ChatGPT account.")


class CodexAppServerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.log = self.tmp / "fake.log"
        self.clock = FakeClock(T0)
        self.resolve_calls = 0
        self.clients, self.providers = [], []

    async def asyncTearDown(self):
        # Every child exits before the test's event loop closes: no ResourceWarning, no stray process.
        for closable in self.clients + self.providers:
            await closable.close()

    def env(self, scenario):
        return {**os.environ, "FAKE_SCENARIO": scenario, "FAKE_LOG": str(self.log), "FAKE_FIXTURE": str(FIXTURE)}

    def client(self, scenario):
        c = AppServerClient([str(FAKE), "app-server"], self.env(scenario), "0.1.0")
        self.clients.append(c)
        return c

    def provider(self, scenario, first_binary=None):
        """A CodexProvider over the fake. Its resolver counts calls; with first_binary, its first call returns that."""
        def resolve():
            self.resolve_calls += 1
            if first_binary is not None and self.resolve_calls == 1:
                return FoundBinary(first_binary, None, "path")
            return FoundBinary(FAKE, None, "path")
        p = CodexProvider(resolve, self.clock, None, "0.1.0", env=self.env(scenario))
        self.providers.append(p)
        return p

    def log_text(self):
        return self.log.read_text() if self.log.exists() else ""

    def log_lines(self):
        """The lines the fake received, all JSON."""
        return [line for line in self.log_text().splitlines() if line.startswith("{")]

    def starts(self):
        return self.log_text().splitlines().count("START")

    def argv(self):
        return [json.loads(line[5:]) for line in self.log_text().splitlines() if line.startswith("ARGV ")][-1]

    def times(self):
        """{("RECV" | "SENT", request id): the fake's time.monotonic()}."""
        out = {}
        for line in self.log_text().splitlines():
            kind, _, rest = line.partition(" ")
            if kind in ("RECV", "SENT"):
                id_, t = rest.split()
                out[kind, int(id_)] = float(t)
        return out

    async def wait_until(self, predicate, timeout=5.0):
        """Poll predicate every 10 ms until it holds; fail after timeout seconds."""
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() > deadline:
                self.fail("the condition never held")
            await asyncio.sleep(0.01)

    async def test_handshake_lines(self):
        c = self.client("ok")
        await c.start()
        await c.stop()   # returns once the fake has read every line and exited on EOF
        lines = self.log_lines()
        self.assertEqual(json.loads(lines[0]), {"id": 0, "method": "initialize", "params": {
            "clientInfo": {"name": "tokenoia", "title": "Tokenoia", "version": "0.1.0"}}})
        self.assertEqual(json.loads(lines[1]), {"method": "initialized"})
        self.assertNotIn("jsonrpc", lines[0])

    async def test_argv_exact(self):
        await self.provider("ok").read(False)
        self.assertEqual(self.argv(), ["app-server"])

    async def test_disallowed_method(self):
        c = self.client("ok")
        await c.start()
        with self.assertRaises(ValueError):
            await c.call("account/logout")
        self.assertNotIn("account/logout", "".join(self.log_lines()))

    async def test_server_request_is_not_a_response(self):
        c = self.client("server-request")
        await c.start()
        self.assertEqual((await c.call("account/read", {"refreshToken": False}))["account"]["type"], "chatgpt")
        self.assertIn({"id": 1, "error": {"code": -32601, "message": "Method not found"}},
                      [json.loads(line) for line in self.log_lines()])

    async def test_read_falls_back_without_exclude(self):
        p = self.provider("reject-exclude")
        s = await p.read(False)
        await p.read(False)
        reads = [json.loads(line) for line in self.log_lines() if "rateLimits/read" in line]
        self.assertEqual([("params" in r) for r in reads], [True, False, False])
        self.assertTrue(s.health.ok)

    async def test_read_falls_back_on_a_long_rejection(self):
        rejection = REJECTIONS["reject-exclude-long"]
        self.assertGreater(rejection.index("excludeResetCreditDetails"), 80)
        self.assertNotIn("excludeResetCreditDetails", RpcError(-32602, rejection).message)   # cut at 80 characters
        s = await self.provider("reject-exclude-long").read(False)
        reads = [json.loads(line) for line in self.log_lines() if "rateLimits/read" in line]
        self.assertEqual(([("params" in r) for r in reads], s.health.ok), ([True, False], True))

    async def test_garbage_ignored_and_timeout(self):
        c = self.client("garbage-then-silent")
        await c.start()
        with self.assertRaises(TimeoutError):
            await c.call("account/rateLimits/read", timeout=0.3)

    async def test_auth_401_sanitized(self):
        s = await self.provider("auth-401").read(False)
        self.assertEqual(s.health, Health(False, "sign-in-codex", "Sign in to Codex again (HTTP 401)."))
        self.assertNotIn("secret", repr(s))
        self.assertEqual((s.windows, s.source), ((), "none"))

    def test_sanitize_redacts_identifiers(self):
        for secret in ("user@example.com", "123e4567-e89b-12d3-a456-426614174000", "eyJhbGciOiJIUzI1NiJ9.e30.sig",
                       "sk-proj-abc123", "0123456789abcdef0123"):
            self.assertEqual(sanitize_error_text(f"bad token {secret} here"), "bad token [redacted] here")
        self.assertEqual(sanitize_error_text("disk-full in task-runner"), "disk-full in task-runner")

    async def test_method_missing_means_update(self):
        self.assertEqual((await self.provider("no-method").read(False)).health.code, "update-codex")

    async def test_not_signed_in_stops_reads(self):
        p = self.provider("not-signed-in")
        self.assertEqual((await p.check_account()).code, "sign-in-codex")
        s = await p.read(False)
        self.assertEqual((s.health.code, s.source), ("sign-in-codex", "none"))
        self.assertFalse(any("rateLimits/read" in line for line in self.log_lines()))
        await p.check_account()
        self.assertEqual(self.starts(), 2)

    async def test_check_after_sign_in_always_on_fresh_child(self):
        p = self.provider("not-signed-in")
        await p.check_account()
        await p.maybe_restart()   # restarts: the last call ended in sign-in-codex
        await p.check_account()   # a fresh child again, though the running one is new: it may predate a sign-in
        self.assertEqual(self.starts(), 3)

    async def test_last_account_bucket_and_full_read(self):
        p = self.provider("ok")
        await p.check_account()
        await p.read(False)
        self.assertEqual((p.last_account["planType"], p.last_bucket["planType"], p.last_full_read),
                         ("plus", "plus", None))
        await p.read(True)
        self.assertEqual(p.last_full_read, T0)

    async def test_one_request_in_flight(self):
        c = self.client("slow")
        await c.start()
        await asyncio.gather(c.call("account/read", {"refreshToken": False}),
                             c.call("account/read", {"refreshToken": False}))
        t = self.times()
        self.assertGreaterEqual(t["RECV", 2], t["SENT", 1])   # id 0 is initialize

    async def test_restart_after_60_minutes(self):
        p = self.provider("ok")
        await p.read(False)
        self.clock.advance(timedelta(minutes=61))
        await p.maybe_restart()
        await p.read(False)
        self.assertEqual(self.starts(), 2)

    async def test_respawn_reresolves_missing_binary(self):   # Review Focus 2
        p = self.provider("ok", first_binary=self.tmp / "gone/codex")
        s = await p.read(False)
        self.assertTrue(s.health.ok)
        self.assertEqual(self.resolve_calls, 2)

    async def test_stop_closes_stdin(self):
        c = self.client("ok")
        await c.start()
        await c.stop()
        self.assertEqual(c.returncode, 0)

    async def test_logs_carry_no_account_data(self):   # modules log through logging.getLogger(__name__)
        with self.assertLogs("tokenoia", "DEBUG") as logs:
            logging.getLogger("tokenoia").debug("marker")
            p = self.provider("ok")
            await p.check_account()
            await p.read(True)
        self.assertNotIn("@", "\n".join(logs.output))
        self.assertNotIn("acct-123", "\n".join(logs.output))

    async def test_notifications_routed_from_start_on(self):
        got = []
        c = self.client("ok")
        c.on_notification = lambda method, params: got.append((method, params))
        await c.start()   # the fake sends a notification before the initialize result, as the real one does around it
        self.assertEqual(got, [("remoteControl/status/changed", {"status": "disabled"})])
        await c.call("account/read", {"refreshToken": False})
        self.assertEqual(got[1:], [("account/updated", {"authMode": "chatgpt", "planType": "plus"})])
        p = self.provider("ok")
        p.on_notification = lambda method, params: got.append(method)
        await p.check_account()
        self.clock.advance(timedelta(minutes=61))
        await p.check_account()   # the restarted child gets the handler too
        self.assertEqual(got[2:], ["remoteControl/status/changed", "account/updated"] * 2)

    async def test_notification_handler_error_logged_without_content(self):
        def fail(method, params):
            raise ValueError("user@example.com")
        c = self.client("ok")
        c.on_notification = fail
        with self.assertLogs(APPSERVER, "WARNING") as logs:
            await c.start()
            result = await c.call("account/read", {"refreshToken": False})   # the reader went on
        self.assertEqual(result["account"]["planType"], "plus")
        self.assertEqual(len(logs.records), 2)
        self.assertIn("ValueError", logs.output[0])
        self.assertNotIn("@", "\n".join(logs.output))

    async def test_line_over_limit_dropped_and_reading_goes_on(self):
        with mock.patch(f"{APPSERVER}.STREAM_LIMIT", 600):   # the limit is set at spawn
            c = self.client("ok")
            await c.start()
        with self.assertLogs(APPSERVER, "WARNING") as logs:
            with self.assertRaises(TimeoutError):   # its answer, about 1.2 KB on one line, is dropped
                await c.call("account/rateLimits/read", timeout=0.5)
        self.assertNotIn("acct", "\n".join(logs.output))
        self.assertEqual((await c.call("account/read", {"refreshToken": False}))["account"]["type"], "chatgpt")

    async def test_child_exit_mid_call(self):
        c = self.client("exit-on-request")
        await c.start()
        began = time.monotonic()
        with self.assertRaises(ConnectionError):
            await c.call("account/read", {"refreshToken": False})
        with self.assertRaises(ConnectionError):   # and at once from then on
            await c.call("account/read", {"refreshToken": False})
        self.assertLess(time.monotonic() - began, 5)   # not the 15 s timeout
        p = self.provider("exit-on-request")
        self.assertEqual((await p.read(False)).health, UNAVAILABLE)
        await p.read(False)   # the exit made a restart due
        self.assertEqual(self.starts(), 3)

    async def test_old_child_kept_until_it_exits(self):
        p = self.provider("stubborn")   # ignores EOF, exits on SIGTERM
        self.assertTrue((await p.read(False)).health.ok)
        self.clock.advance(timedelta(minutes=61))
        with mock.patch(f"{APPSERVER}.STOP_TIMEOUT", 0.2), mock.patch(f"{APPSERVER}.SHUTDOWN_STOP_TIMEOUT", 0.2):
            self.assertEqual((await p.read(False)).health, UNAVAILABLE)   # the restart's stop() left it running
            self.assertEqual((await p.read(False)).health, UNAVAILABLE)
            self.assertEqual(self.starts(), 1)
            await p.close()
        self.assertIn("SIGTERM", self.log_text().splitlines())

    async def test_close_reaches_a_child_whose_stop_was_cancelled(self):
        p = self.provider("stubborn")   # ignores EOF, exits on SIGTERM
        await p.read(False)
        self.clock.advance(timedelta(minutes=61))
        read = asyncio.create_task(p.read(False))
        await self.wait_until(lambda: "EOF" in self.log_text().splitlines())   # the restart's stop() is waiting
        read.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await read
        with mock.patch(f"{APPSERVER}.SHUTDOWN_STOP_TIMEOUT", 0.2):
            await p.close()
        self.assertIn("SIGTERM", self.log_text().splitlines())

    async def test_close_reaches_a_child_whose_start_was_cancelled(self):
        p = self.provider("slow")   # answers 0.2 s late
        read = asyncio.create_task(p.read(False))
        await self.wait_until(lambda: "RECV 0" in self.log_text())   # initialize is waiting for its answer
        read.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await read
        await p.close()
        self.assertIn("EXIT", self.log_text().splitlines())   # it exited on its own before close() returned: no SIGKILL

    async def test_start_cancelled_inside_the_spawn(self):
        # The cancel lands right after the fork, while asyncio connects the pipes, where asyncio would SIGKILL the
        # child. It is adopted instead, and exits on the EOF of its stdin.
        c = self.client("ok")
        spawn = asyncio.create_subprocess_exec

        async def cancel_then_spawn(*args, **kwargs):
            starting.cancel()
            return await spawn(*args, **kwargs)

        with mock.patch("asyncio.create_subprocess_exec", cancel_then_spawn):
            starting = asyncio.create_task(c.start())
            with self.assertRaises(asyncio.CancelledError):
                await starting
        self.assertTrue(c.running)
        await c.stop()
        self.assertEqual(c.returncode, 0)   # not -9
        self.assertEqual([line for line in self.log_text().splitlines() if line in ("START", "EOF", "EXIT")],
                         ["START", "EOF", "EXIT"])

    async def test_child_env_and_session(self):
        record, wrapper = self.tmp / "child.json", self.tmp / "codex"
        wrapper.write_text(
            "#!/usr/bin/env python3\nimport json, os, sys\n"
            f"with open({str(record)!r}, 'w') as f:\n"
            "    json.dump({'home': os.environ.get('CODEX_HOME'), 'rust_log': os.environ.get('RUST_LOG'),\n"
            "               'own_session': os.getsid(0) == os.getpid()}, f)\n"
            f"os.execv({str(FAKE)!r}, [{str(FAKE)!r}] + sys.argv[1:])\n")
        wrapper.chmod(0o755)
        p = CodexProvider(lambda: FoundBinary(wrapper, None, "path"), self.clock, self.tmp / "codex-home", "0.1.0",
                          env={**self.env("ok"), "RUST_LOG": "trace"})
        self.providers.append(p)
        self.assertTrue((await p.read(False)).health.ok)
        self.assertEqual(json.loads(record.read_text()),
                         {"home": str(self.tmp / "codex-home"), "rust_log": None, "own_session": True})

    def test_classify_codex_error(self):
        self.assertEqual(classify_codex_error(RpcError(-32601, "Method not found")).code, "update-codex")
        for text in ("codex account authentication required to read rate limits", "Not signed in",
                     "Log in with ChatGPT first"):
            self.assertEqual(classify_codex_error(RpcError(-32600, text)), SIGN_IN)
        self.assertEqual(classify_codex_error(RpcError(-32603, "GET usage failed: 401; body=x")),
                         Health(False, "sign-in-codex", "Sign in to Codex again (HTTP 401)."))
        unavailable = classify_codex_error(RpcError(-32603, "fetch https://chatgpt.com/x timed out body=secret"))
        self.assertEqual(unavailable, Health(False, "unavailable", "Codex usage is unavailable (fetch timed out). "
                                             "Tokenoia will keep retrying; run tokenoia status for details."))
        self.assertEqual(classify_codex_error(RpcError(-32600, "bad request")).code, "unavailable")

    def test_classify_reads_past_80_characters(self):
        pad = "the usage request for this account went through two refreshes and a retry before the answer: "
        self.assertGreater(len(pad), 80)
        signed_out = RpcError(-32600, pad + "authentication required")
        self.assertEqual(classify_codex_error(signed_out), SIGN_IN)
        self.assertNotIn("authentication", repr(signed_out) + str(signed_out))   # the uncut text stays private
        self.assertEqual(classify_codex_error(RpcError(-32603, pad + "status 401 from the backend")).code,
                         "sign-in-codex")
        self.assertFalse(RpcError(-32600, pad + "user@example.com").mentions("@"))   # redacted, though not cut
