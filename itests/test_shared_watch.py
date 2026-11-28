"""The shared folder's file monitor and its debounce, on the service's GLib event loop."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

# Imported at module level, during test discovery: PyGObject 3.56 raises DeprecationWarnings of its own while it
# loads GLib and gi.events, and unittest prints the warnings raised while tests run.
from gi.events import GLibEventLoop
from gi.repository import GLib

from tokenoia import service as service_module
from tokenoia.shared import SHARED_FILE, SharedDoc, write_shared

DEBOUNCE = 0.3   # stands in for SHARED_DEBOUNCE_SECONDS, so the test runs in about two seconds
CONFLICT_COPY = "tokenoia-shared.sync-conflict-20261128-120000-ABCDEFG.json"


class SharedWatchTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.pulls: list[float] = []   # time.monotonic() of each pull

    def test_changes_pull_once_after_they_stop(self):
        with mock.patch.object(service_module, "SHARED_DEBOUNCE_SECONDS", DEBOUNCE):
            asyncio.run(self.changes(), loop_factory=lambda: GLibEventLoop(GLib.MainContext.default()))

    async def wait_for_pulls(self, count, timeout=5):
        deadline = time.monotonic() + timeout
        while len(self.pulls) < count:
            if time.monotonic() > deadline:
                self.fail(f"{len(self.pulls)} pull(s) after {timeout} s, expected {count}")
            await asyncio.sleep(0.02)

    async def changes(self):
        watch = service_module._SharedWatch(self.dir, lambda: self.pulls.append(time.monotonic()))
        try:
            # A burst of atomic writes, each a temporary file moved into place: one pull, DEBOUNCE after the last.
            for _ in range(3):
                write_shared(self.dir / SHARED_FILE, SharedDoc(), "m2")
                last = time.monotonic()
                await asyncio.sleep(DEBOUNCE / 6)
            await self.wait_for_pulls(1)
            self.assertGreaterEqual(self.pulls[0] - last, DEBOUNCE * 0.9)
            await asyncio.sleep(DEBOUNCE * 2)
            self.assertEqual(len(self.pulls), 1)
            # Other files in the folder are no reason to pull.
            (self.dir / "notes.txt").write_text("x")
            (self.dir / "tokenoia-shared.json.bak").write_text("{}")
            await asyncio.sleep(DEBOUNCE * 2)
            self.assertEqual(len(self.pulls), 1)
            # A conflict copy is.
            (self.dir / CONFLICT_COPY).write_text("{}")
            await self.wait_for_pulls(2)
        finally:
            watch.close()

    def test_failed_pull_logged_and_watching_goes_on(self):
        calls = []

        def pull():
            calls.append(time.monotonic())
            if len(calls) == 1:
                raise OSError("the folder went away")
            self.pulls.append(calls[-1])

        async def scenario():
            watch = service_module._SharedWatch(self.dir, pull)
            try:
                write_shared(self.dir / SHARED_FILE, SharedDoc(), "m2")
                deadline = time.monotonic() + 5
                while not calls and time.monotonic() < deadline:
                    await asyncio.sleep(0.02)
                write_shared(self.dir / SHARED_FILE, SharedDoc(), "m2")
                await self.wait_for_pulls(1)
            finally:
                watch.close()

        with mock.patch.object(service_module, "SHARED_DEBOUNCE_SECONDS", DEBOUNCE), \
                self.assertLogs("tokenoia.service", "ERROR") as logs:
            asyncio.run(scenario(), loop_factory=lambda: GLibEventLoop(GLib.MainContext.default()))
        [record] = logs.records
        self.assertEqual(record.getMessage(), "A pull from the shared folder failed")
