"""Both providers against their fake peers on the service's event loop: a GLibEventLoop over the default main context.

The unit tests run the providers on asyncio's default loop; these check that their child processes, pipes and timers
work the same on the loop the service runs.
"""
import asyncio
import importlib.util
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

# Imported at module level, during test discovery: PyGObject 3.56 raises DeprecationWarnings of its own while it
# loads GLib and gi.events, and unittest prints the warnings raised while tests run.
from gi.events import GLibEventLoop
from gi.repository import GLib

from tokenoia.paths import state_dir
from tokenoia.providers.binaries import FoundBinary
from tokenoia.providers.codex_appserver import AppServerClient
from tokenoia.providers.codex_provider import CodexProvider
from tokenoia.timeutil import FakeClock

FAKES = Path(__file__).resolve().parents[1] / "tests" / "fakes"
FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)


def on_glib_loop(coro):
    return asyncio.run(coro, loop_factory=lambda: GLibEventLoop(GLib.MainContext.default()))


class GLibLoopTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_codex_on_glib_loop(self):
        fake = FAKES / "fake_codex_appserver.py"
        env = {**os.environ, "FAKE_SCENARIO": "ok", "FAKE_LOG": str(self.tmp / "fake.log"),
               "FAKE_FIXTURE": str(FIXTURES / "codex" / "ratelimits_plus.json")}

        async def body():
            provider = CodexProvider(lambda: FoundBinary(fake, None, "path"), FakeClock(T0), None, "0.1.0", env=env)
            try:
                snapshot = await provider.read(True)
            finally:
                await provider.close()
            self.assertEqual((snapshot.health.ok, snapshot.plan), (True, "plus"))
            client = AppServerClient([str(fake), "app-server"], env, "0.1.0")
            try:
                await client.start()
                await client.stop()
            finally:
                await client.close()   # a no-op once the child has exited
            self.assertEqual(client.returncode, 0)

        on_glib_loop(body())

    @unittest.skipUnless(importlib.util.find_spec("tokenoia.providers.claude_provider"), "needs Task 11")
    def test_claude_on_glib_loop(self):
        from tokenoia.providers.claude_helper import ClaudeHelper
        from tokenoia.providers.claude_provider import ClaudeProvider

        fake = FAKES / "fake_claude.py"
        env = {**os.environ, "FAKE_SCENARIO": "ok", "FAKE_LOG": str(self.tmp / "fake.log"),
               "XDG_STATE_HOME": str(self.tmp)}
        state = state_dir(env)
        state.mkdir(parents=True, exist_ok=True)
        clock = FakeClock(T0)

        async def body():
            provider = ClaudeProvider(lambda: FoundBinary(fake, (2, 1, 332), "path"), clock, "long-lived", state, env)
            try:
                snapshot = await provider.read()
            finally:
                await provider.close()
            self.assertTrue(snapshot.health.ok, snapshot.health)
            helper = ClaudeHelper(binary=fake, state=state, env=env, clock=clock)
            try:
                await helper.start()
                stopped = await helper.stop()
            finally:
                if helper.returncode is None:
                    await helper.terminate()
            self.assertTrue(stopped)
            self.assertEqual(helper.returncode, 0)

        on_glib_loop(body())
