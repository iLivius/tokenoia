"""Claude usage and health, read through the headless Claude Code helper (claude_helper).

In long-lived mode one helper serves every read; it is restarted after 60 minutes, or when its child exits, and stopped
after any read that isn't healthy, so the next read starts a fresh one. In on-demand mode each read starts and stops
a helper of its own. Never two helpers at once: while an earlier child still runs, or another process holds the
helper lock, a read reports that and spawns nothing.
"""
import asyncio
import logging
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, tzinfo
from pathlib import Path

from tokenoia.model import Health, ProviderSnapshot
from tokenoia.providers.binaries import CLAUDE_FLOOR, FoundBinary
from tokenoia.providers.claude_helper import (ISOLATION_FAILED, ClaudeHelper, HelperBusy, HelperFailed,
                                              read_capabilities, unhealthy_snapshot)
from tokenoia.timeutil import Clock

log = logging.getLogger(__name__)

MODES = ("long-lived", "on-demand")
RESTART_AGE = timedelta(minutes=60)

_NO_BINARY = Health(False, "no-binary", "Claude Code isn't installed, or Tokenoia can't find it.")
_UPDATE = Health(False, "update-claude", f"Update Claude Code to {'.'.join(map(str, CLAUDE_FLOOR))} or newer.")
_BUSY = Health(False, "unavailable", "Another Claude Code check is still running. Tokenoia will keep retrying; "
                                     "run tokenoia status for details.")
_CLOSED = Health(False, "unavailable", "Tokenoia is shutting down, so it no longer reads Claude.")


class _Unhealthy(Exception):
    """No helper could be had, and health says why."""

    def __init__(self, health: Health) -> None:
        super().__init__(health.code)
        self.health = health


class ClaudeProvider:
    """Reads Claude usage through ClaudeHelper children, one read at a time.

    resolve_binary runs, in a worker thread, at every helper start: it returns the newest Claude Code copy, whatever
    its version, or None. helper_factory is called with the keywords binary, state, env, clock and tz. Every helper
    whose child may still run stays reachable from close(), from before its start until it is seen to exit. close()
    is final: no helper starts after it.
    """

    def __init__(self, resolve_binary: Callable[[], FoundBinary | None], clock: Clock, mode: str, state: Path,
                 env: Mapping[str, str], tz: tzinfo | None = None,
                 helper_factory: Callable[..., ClaudeHelper] = ClaudeHelper) -> None:
        if mode not in MODES:
            raise ValueError(f"{mode!r} isn't a Claude helper mode")
        self._resolve_binary = resolve_binary
        self._clock = clock
        self._mode = mode
        self._state = state
        self._env = env
        self._tz = tz
        self._helper_factory = helper_factory
        self._helper: ClaudeHelper | None = None   # the started helper that reads go to
        self._started_at: datetime | None = None    # when it started
        self._helpers: list[ClaudeHelper] = []     # every helper whose child may still run, _helper included
        self._lockout: Health | None = None         # the latest rate-limited health with a retry_at
        self._lock = asyncio.Lock()                 # read() and close() run one at a time
        self._closed = False

    async def read(self) -> ProviderSnapshot:
        """Read the usage. Every outcome is a snapshot; an unhealthy one has no windows.

        It spawns nothing while the capabilities file says isolation failed, while a rate-limited health's retry_at
        is in the future, or while an earlier child still runs.
        """
        async with self._lock:
            return await self._read()

    async def close(self) -> None:
        """Stop every helper for service shutdown: stop(), then terminate() if its child still runs. Never SIGKILL.

        It is final: read() then answers unhealthy at once. It waits for a read in progress to end; the service
        cancels its reads first.
        """
        async with self._lock:
            self._closed = True
            helpers, self._helpers, self._helper = self._helpers, [], None
            await asyncio.gather(*(_shut_down(helper) for helper in helpers))

    async def _read(self) -> ProviderSnapshot:
        now = self._clock.now()
        if self._closed:
            return unhealthy_snapshot(_CLOSED, now)
        if not read_capabilities(self._state)["isolation_ok"]:
            log.debug("Claude Code failed the isolation check earlier: no helper starts")
            await self._retire()
            return unhealthy_snapshot(ISOLATION_FAILED, now)
        if self._lockout is not None and self._lockout.retry_at > now:
            log.debug("Claude is rate-limited: no read before its retry time")
            return unhealthy_snapshot(self._lockout, now)
        if self._helper is not None and (self._helper.returncode is not None or now - self._started_at > RESTART_AGE):
            log.debug("Restarting the Claude Code helper")
            await self._retire()
        if self._helper is None:
            try:
                self._helper = await self._start_helper()
            except _Unhealthy as e:
                return unhealthy_snapshot(e.health, self._clock.now())
        snapshot = await self._helper.read_usage()
        if snapshot.health.code == "rate-limited" and snapshot.health.retry_at is not None:
            self._lockout = snapshot.health
        if self._mode == "on-demand" or not snapshot.health.ok:
            await self._retire()   # an error restarts the helper: the next read starts a fresh one
        return snapshot

    async def _start_helper(self) -> ClaudeHelper:
        """Start a helper and return it. Raises _Unhealthy when none can start, and always after close()."""
        if self._closed:   # every helper start comes through here
            raise _Unhealthy(_CLOSED)
        # _helper is None here, so a helper left after dropping those whose child exited (or never spawned) is an
        # earlier one that still runs: no new one starts until it has exited.
        self._helpers = [helper for helper in self._helpers if helper.running]
        if self._helpers:
            log.debug("An earlier Claude Code helper still runs: no new one starts until it exits")
            raise _Unhealthy(_BUSY)
        for _ in range(2):   # a spawn failure resolves the binary again and retries once: an update may have moved it
            # In a worker thread: a scan or a claude --version probe can take up to 10 s.
            found = await asyncio.to_thread(self._resolve_binary)
            if found is None:
                raise _Unhealthy(_NO_BINARY)
            if found.version is None or found.version < CLAUDE_FLOOR:
                raise _Unhealthy(_UPDATE)
            helper = self._helper_factory(binary=found.path, state=self._state, env=self._env, clock=self._clock,
                                          tz=self._tz)
            self._helpers.append(helper)   # close() reaches it from now on, even if this start is cancelled
            try:
                await helper.start()
            except HelperBusy:
                self._helpers.remove(helper)
                log.debug("Another Claude Code helper holds the lock")
                raise _Unhealthy(_BUSY) from None
            except OSError as e:   # the spawn failed: FileNotFoundError, PermissionError and the like
                self._helpers.remove(helper)
                log.debug("Couldn't start Claude Code (%s)", type(e).__name__)
                continue
            except HelperFailed as e:
                await helper.stop()   # if it still runs after that, it blocks new starts until it has exited
                raise _Unhealthy(e.health) from None
            self._started_at = self._clock.now()
            return helper
        raise _Unhealthy(_NO_BINARY)

    async def _retire(self) -> None:
        """Stop the current helper, if any. One whose child still runs after stop() stays in _helpers until it exits."""
        helper, self._helper = self._helper, None
        if helper is not None:
            await helper.stop()


async def _shut_down(helper: ClaudeHelper) -> None:
    if not await helper.stop():
        await helper.terminate()
