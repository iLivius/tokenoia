"""Claude usage and health, read through the headless Claude Code helper (claude_helper).

In long-lived mode one helper serves every read. It is restarted after 60 minutes or when its child exits, and stopped
after a read that ends in an error or a sign-in-claude health (a running claude keeps a stale login), so the next read
starts a fresh one. A parsed answer that stays unhealthy as long as the account does (no limits, or no plan limits for
this sign-in) keeps it. In on-demand mode each read starts and stops a helper of its own. Never two helpers at once:
while an earlier child still runs, or another helper holds the lock, a read reports that and spawns nothing.

A failed isolation check is recorded in the capabilities file with the Claude Code version that failed it. No helper
starts while the resolved version is that one; another version clears the record and is checked once.
"""
import asyncio
import logging
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, tzinfo
from pathlib import Path

from tokenoia.model import Health, ProviderSnapshot
from tokenoia.providers import claude_helper
from tokenoia.providers.binaries import CLAUDE_FLOOR, FoundBinary
from tokenoia.providers.claude_helper import (ISOLATION_FAILED, ClaudeHelper, HelperBusy, HelperFailed,
                                              read_capabilities, unhealthy_snapshot, write_capabilities)
from tokenoia.providers.claude_parse import NO_LIMITS, NO_SIGN_IN_LIMITS
from tokenoia.timeutil import Clock

log = logging.getLogger(__name__)

MODES = ("long-lived", "on-demand")
RESTART_AGE = timedelta(minutes=60)

_NO_BINARY = Health(False, "no-binary", "Claude Code isn't installed, or Tokenoia can't find it.")
_UPDATE = Health(False, "update-claude", f"Update Claude Code to {'.'.join(map(str, CLAUDE_FLOOR))} or newer.")
_BUSY = Health(False, "unavailable", "Another Claude Code check is still running. Tokenoia will keep retrying; "
                                     "run tokenoia status for details.")
_CLOSED = Health(False, "unavailable", "Tokenoia is shutting down, so it no longer reads Claude.")
# Parsed answers after which a long-lived helper is kept: they stay unhealthy as long as the account does.
_LASTING = (NO_LIMITS, NO_SIGN_IN_LIMITS)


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
        self._version: tuple[int, ...] | None = None   # the Claude Code version it runs
        self._helpers: list[ClaudeHelper] = []     # every helper whose child may still run, _helper included
        self._lockout: Health | None = None         # the latest rate-limited health with a retry_at
        self._lock = asyncio.Lock()                 # read() and close() run one at a time
        self._closed = False

    async def read(self) -> ProviderSnapshot:
        """Read the usage. Every outcome is a snapshot; an unhealthy one has no windows.

        It spawns nothing while the capabilities file says isolation failed for the version resolve_binary returns,
        while a rate-limited health's retry_at is in the future, or while an earlier child still runs.
        """
        async with self._lock:
            return await self._read()

    async def close(self) -> None:
        """Stop every helper for service shutdown: stop(), then terminate() if its child still runs. Never SIGKILL.

        It returns within SHUTDOWN_STOP_TIMEOUT + TERM_TIMEOUT seconds once it has the lock: a child that ignores
        SIGTERM is left running, with a warning. It is final: read() then answers unhealthy at once. It waits for a read
        in progress to end; the service cancels its reads first.
        """
        async with self._lock:
            self._closed = True
            helpers, self._helpers, self._helper = self._helpers, [], None
            await asyncio.gather(*(_shut_down(helper) for helper in helpers))

    async def _read(self) -> ProviderSnapshot:
        now = self._clock.now()
        if self._closed:
            return unhealthy_snapshot(_CLOSED, now)
        found = None   # the binary resolved for the isolation record, which the next start then uses
        capabilities = read_capabilities(self._state)
        if not capabilities.isolation_ok:
            await self._retire()   # a helper that failed the check stops
            found = await asyncio.to_thread(self._resolve_binary)
            if (health := _binary_health(found)) is not None:
                return unhealthy_snapshot(health, self._clock.now())
            if found.version == capabilities.isolation_version:
                log.debug("Claude Code failed the isolation check: no helper starts until its version changes")
                return unhealthy_snapshot(ISOLATION_FAILED, self._clock.now())
            log.debug("Claude Code's version changed since it failed the isolation check: checking it once more")
            write_capabilities(self._state, isolation_ok=None, isolation_version=None)
        if self._lockout is not None and self._lockout.retry_at > now:
            log.debug("Claude is rate-limited: no read before its retry time")
            return unhealthy_snapshot(self._lockout, now)
        if self._helper is not None and (self._helper.returncode is not None or now - self._started_at > RESTART_AGE):
            log.debug("Restarting the Claude Code helper")
            await self._retire()
        if self._helper is None:
            try:
                self._helper = await self._start_helper(found)
            except _Unhealthy as e:
                return unhealthy_snapshot(e.health, self._clock.now())
        snapshot = await self._helper.read_usage()
        health = snapshot.health
        if health == ISOLATION_FAILED:
            self._isolation_failed(self._version)
        if health.code == "rate-limited" and health.retry_at is not None:
            self._lockout = health
        # An error (no answer, a child exit, an error result, isolation, a parser exception) or a sign-in-claude
        # health restarts a long-lived helper: the next read starts a fresh one.
        if self._mode == "on-demand" or not (health.ok or health in _LASTING):
            await self._retire()
        return snapshot

    async def _start_helper(self, first: FoundBinary | None = None) -> ClaudeHelper:
        """Start a helper and return it, on first when given, otherwise on a binary resolved now. Raises _Unhealthy
        when none can start, and always after close()."""
        if self._closed:   # every helper start comes through here
            raise _Unhealthy(_CLOSED)
        # _helper is None here, so a helper left after dropping those whose child exited (or never spawned) is an
        # earlier one that still runs: no new one starts until it has exited.
        self._helpers = [helper for helper in self._helpers if helper.running]
        if self._helpers:
            log.debug("An earlier Claude Code helper still runs: no new one starts until it exits")
            raise _Unhealthy(_BUSY)
        # A spawn failure resolves the binary again and retries once: an update may have moved it. Resolving runs in a
        # worker thread, since a scan or a claude --version probe can take up to 10 s.
        for attempt in range(2):
            found = first if attempt == 0 and first is not None else await asyncio.to_thread(self._resolve_binary)
            if (health := _binary_health(found)) is not None:
                raise _Unhealthy(health)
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
                if e.health == ISOLATION_FAILED:
                    self._isolation_failed(found.version)
                await helper.stop()   # if it still runs after that, it blocks new starts until it has exited
                raise _Unhealthy(e.health) from None
            self._started_at, self._version = self._clock.now(), found.version
            return helper
        raise _Unhealthy(_NO_BINARY)

    def _isolation_failed(self, version: tuple[int, ...]) -> None:
        """Record the version that failed the isolation check, beside the isolation_ok false the helper wrote."""
        write_capabilities(self._state, isolation_ok=False, isolation_version=list(version))

    async def _retire(self) -> None:
        """Stop the current helper, if any. One whose child still runs after stop() stays in _helpers until it exits."""
        helper, self._helper = self._helper, None
        if helper is not None:
            await helper.stop()


def _binary_health(found: FoundBinary | None) -> Health | None:
    """no-binary or update-claude when found can't run a helper, otherwise None."""
    if found is None:
        return _NO_BINARY
    if found.version is None or found.version < CLAUDE_FLOOR:
        return _UPDATE
    return None


async def _shut_down(helper: ClaudeHelper) -> None:
    if not await helper.stop(timeout=claude_helper.SHUTDOWN_STOP_TIMEOUT):   # read now, so tests can shorten it
        await helper.terminate()
