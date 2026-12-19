"""The Claude Code copies on this machine: a cached scan for them, the copy the Claude helper runs, and the warning and
notification about copies older than the version floor, which can sign the user out when several run at once.

A scan may run claude --version for up to 10 s, so the service's ticks scan in a worker thread and cache the list,
and the resolver, which ClaudeProvider calls in a worker thread of its own, scans only when the cache can't answer.
"""
import asyncio
import logging
import os
import threading
from collections.abc import Callable, Coroutine
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from tokenoia.notification import Notification
from tokenoia.providers.binaries import (CLAUDE_FLOOR, FoundBinary, cached_run_version, newest_copy,
                                         older_claude_copies, parse_version, pick_claude)
from tokenoia.timeutil import Clock

log = logging.getLogger(__name__)

SCAN_EVERY = timedelta(hours=1)


class ClaudeCopies:
    """The Claude Code copies that binaries (None: no scan) lists, in a worker thread at the first scan_if_due() and
    then hourly; the Claude provider resolves its binary through resolve(), off that list. configured is the [claude]
    binary, which replaces discovery.

    spawn runs a coroutine as a task that the service cancels at close(), and starts nothing once it is closing (it
    returns None then). on_change runs on the loop when a scan changed warnings().
    """

    def __init__(self, binaries: Callable[[], list[FoundBinary]] | None, configured: Path | None, clock: Clock,
                 spawn: Callable[[Coroutine[Any, Any, Any]], asyncio.Task | None],
                 on_change: Callable[[], None]) -> None:
        self._binaries = binaries
        self._configured = configured
        self._clock = clock
        self._spawn = spawn
        self._on_change = on_change
        # The tick's scans and the resolver's share _scan_lock; _found is only ever replaced.
        self._scan_lock = threading.Lock()
        self._scans = 0   # how many scans finished
        self._found: list[FoundBinary] | None = None
        self._scanned_at: datetime | None = None
        self._scan_task: asyncio.Task | None = None
        self._resolved: FoundBinary | None = None   # the copy the resolver returned last

    def scan_if_due(self, now: datetime) -> None:
        """Scan at the first call, then hourly, in a worker thread: a scan may run claude --version for up to 10 s."""
        if self._binaries is None or (self._scan_task is not None and not self._scan_task.done()):
            return
        if self._scanned_at is not None and timedelta(0) <= now - self._scanned_at < SCAN_EVERY:
            return
        self._scan_task = self._spawn(self._scan_off_the_loop(self._scans))

    def resolve(self) -> FoundBinary | None:
        """Return the Claude Code copy the next helper runs; called in a worker thread.

        A configured [claude] binary replaces discovery, with its version from cached_run_version, so the floor still
        applies; None when it isn't an executable file. Otherwise it is pick_claude's copy from the cached scan, or,
        when that is None, the newest copy in it, so that only old copies give update-claude rather than no-binary.
        It scans first when no scan has run yet, or when the file it returned last is missing or not executable (the
        retry after a failed spawn); a scan in flight is waited for and its list used.
        """
        configured = self._configured
        if configured is not None:
            if not _is_executable(configured):
                return None
            output = cached_run_version(configured)
            return FoundBinary(configured, parse_version(output) if output else None, "config")
        if self._binaries is None:
            return None
        seen, found, last = self._scans, self._found, self._resolved
        if found is None or (last is not None and not _is_executable(last.path)):
            found = self._scan(seen)
        self._resolved = pick_claude(found) or newest_copy(found)
        return self._resolved

    def warnings(self) -> list[dict]:
        """Return the state document's warnings about the copies: one old-claude-copy warning when the cached scan
        lists Claude Code copies older than the floor, with each one's path and version."""
        older = self.older()
        if not older:
            return []
        copies = [{"path": str(b.path), "version": _version_text(b.version)} for b in older]
        listed = ", ".join(f"{c['path']} ({c['version']})" for c in copies)
        return [{"code": "old-claude-copy", "copies": copies,
                 "message": f"Older Claude Code copies can sign you out when several run at once: {listed}. "
                            f"Update them to {_version_text(CLAUDE_FLOOR)} or newer."}]

    def older(self) -> list[FoundBinary]:
        """Return the copies in the cached scan whose version is below the floor, in the order found."""
        found = self._found
        return older_claude_copies(found) if self._binaries is not None and found else []

    def old_copy_notification(self) -> Notification | None:
        """One notification per distinct set of older copies, keyed by their sorted versions."""
        older = self.older()
        if not older:
            return None
        versions = ",".join(_version_text(v) for v in sorted(b.version for b in older))
        return Notification(f"old-claude-copy:{versions}", "Older Claude Code copies found",
                            f"Update {len(older)} older Claude Code install(s) to {_version_text(CLAUDE_FLOOR)} or "
                            "newer: they can sign you out when several run at once.")

    async def _scan_off_the_loop(self, seen: int) -> None:
        before = self.warnings()
        await asyncio.to_thread(self._scan, seen)
        if self.warnings() != before:
            self._on_change()

    def _scan(self, seen: int) -> list[FoundBinary]:
        """Scan for Claude Code copies and cache the list; called in worker threads.

        When a scan finished since the caller read _scans as seen (it waited for that scan), take its list instead.
        """
        with self._scan_lock:
            if self._scans != seen and self._found is not None:
                return self._found
            try:
                found = self._binaries()
            except Exception as e:
                log.warning("Looking for Claude Code failed (%s)", type(e).__name__)
                found = self._found or []
            self._found, self._scanned_at = found, self._clock.now()
            self._scans += 1
            return found


def _is_executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def _version_text(version: tuple[int, ...]) -> str:
    return ".".join(map(str, version))
