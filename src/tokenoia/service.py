"""The service: reads Claude and Codex, turns every read into events and notifications, delivers reminders as they fall
due, serves the D-Bus API, and runs as the systemd user unit (tokenoia service).

asyncio runs on GLib's default main context, so the read loops, the minute ticks, the providers' child processes, the
D-Bus traffic of the notifier and the API, and the shared folder's file monitor share one loop.
"""
import asyncio
import hashlib
import logging
import math
import os
import signal
import sys
import threading
import time
from collections.abc import Awaitable, Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, tzinfo
from enum import Enum, auto
from pathlib import Path
from typing import Any

from gi.events import GLibEventLoop
from gi.repository import Gio, GLib

from tokenoia import APP_ID, __version__
from tokenoia.config import Config, ConfigError, load_config
from tokenoia.dbus_api import DBusApi
from tokenoia.identity import machine_id
from tokenoia.model import (HEALTH_OK, Credit, Event, Health, Offer, Provider, ProviderSnapshot, snapshot_from_dict,
                            snapshot_to_dict)
from tokenoia.notification import Notification, Urgency
from tokenoia.notifier import DBusNotifier, Notifier
from tokenoia.paths import config_path, db_path, state_dir, state_json_path
from tokenoia.providers.binaries import (CLAUDE_FLOOR, FoundBinary, cached_run_version, find_claude_binaries,
                                         find_codex_binary, newest_copy, older_claude_copies, parse_version,
                                         pick_claude)
from tokenoia.providers.claude_provider import ClaudeProvider
from tokenoia.providers.codex_parse import parse_rate_limits
from tokenoia.providers.codex_provider import CodexProvider
from tokenoia.providers.codex_redeem import Redeemer
from tokenoia.reminders import Reminder, due_reminders
from tokenoia.scheduler import Backoff, cadence_for, codex_is_active, manual_refresh_gap
from tokenoia.sentinel import Sentinel, event_notification
from tokenoia.shared import HEARTBEAT_EVERY, STARTUP_HOLD, SharedSync, is_shared_name, should_notify
from tokenoia.state_doc import build_state, write_state_json
from tokenoia.store import SNOOZE, Store
from tokenoia.timeutil import Clock, SystemClock, parse_iso, to_iso

log = logging.getLogger(__name__)

CLAUDE, CODEX = Provider.CLAUDE, Provider.CODEX
TICK_SECONDS = 60
SHARED_DEBOUNCE_SECONDS = 2.0   # how long the shared folder must stay unchanged before a pull
RESUME_JUMP = timedelta(minutes=2)       # wall time gained on monotonic time between two ticks that means a resume
PRUNE_EVERY = timedelta(hours=24)
SCAN_EVERY = timedelta(hours=1)          # Claude Code copies
ACCOUNT_CHECK_EVERY = timedelta(hours=1)   # the Codex account
CODEX_REFRESH_GAP = timedelta(minutes=2)   # the least time between a Codex read and a manual refresh
CODEX_UPDATE_GAP = timedelta(seconds=60)   # the least time between reads that a rate-limits notification brings on
FRESH_INVENTORY = timedelta(minutes=5)     # a credit reminder wants a full Codex read at most this old
ACTIVITY_SPAN = timedelta(minutes=15)      # the samples that tell whether Codex is in use
EVENT_TTL = timedelta(hours=6)             # an event notification not shown by then is dropped


class _Delivery(Enum):
    SENT = auto()     # shown, and recorded
    MUTED = auto()    # recorded without being shown
    HELD = auto()     # kept, unrecorded, until the quiet hours end
    FAILED = auto()   # the notifier couldn't show it: unrecorded, so the next tick tries again
    GATED = auto()    # another machine notifies, or the startup hold is on: not shown, not recorded


@dataclass(frozen=True)
class _Held:
    """A notification that wasn't shown. A reminder (expires_at None) waits only for the end of the quiet hours, and is
    then rebuilt from current data. An event notification goes out from here at the first tick that lets it, unless
    its key was sent meanwhile (here or on the other machine) or expires_at has passed."""
    notification: Notification
    expires_at: datetime | None


class Service:
    """Reads the providers, notifies, and delivers the reminders that fall due, one tick at a time.

    Reads (read_now) run one at a time per provider; each is stored, goes through the sentinel, and ends in state.json
    and the API's signals. A read loop per provider runs from start() to close(), and the minute tick wakes it.
    claude, codex and redeemer are left out for a provider switched off in config, whatever is passed. binaries
    (None: no scan) lists the Claude Code copies, in a worker thread at the first tick and then hourly; the Claude
    provider resolves its binary through resolve_claude_binary(), off that list.

    Every notification passes one gate. A key already sent is dropped, except a due snooze's reminder; mute records it
    unshown; with shared, should_notify and the startup hold gate it (neither shown, recorded nor pushed); quiet hours
    hold it, unless CRITICAL. Held reminders wait for the first tick outside quiet hours, which rebuilds them from
    current data and the current countdown. Event notifications that weren't shown, for whatever reason, are retried
    at every tick until EVENT_TTL after the event, or their window's reset, whichever comes first. The notification
    about older Claude Code copies concerns this machine alone: no other machine gates it, and its key stays here.
    Logs name notifications by key, with any credit id in it hashed (_log_key).

    With shared, the shared folder's SharedSync, the service pulls at construction and after a resume, pushes at the
    end of every tick and, as a primary, beats every HEARTBEAT_EVERY. A primary holds notifications for STARTUP_HOLD
    after such a pull, so that what the other machine sent meanwhile arrives first. A tick runs the snooze step only
    while should_notify, mute included, is True and the hold is off: clearing a snooze leaves a tombstone that syncs,
    so only the machine that notifies may clear one. Without a shared folder, a muted machine clears its snoozes, which
    stay on this machine. Quiet hours and the times in the copy follow tz, or the system's zone when tz is None.
    """

    def __init__(self, config: Config, store: Store, notifier: Notifier, clock: Clock,
                 tz: tzinfo | None = None, *, shared: SharedSync | None = None, claude: ClaudeProvider | None = None,
                 codex: CodexProvider | None = None, redeemer: Redeemer | None = None, api: DBusApi | None = None,
                 monotonic: Callable[[], float] = time.monotonic,
                 binaries: Callable[[], list[FoundBinary]] | None = None, state_json: Path | None = None,
                 machine_id: str = "") -> None:
        self._config = config
        self._store = store
        self._notifier = notifier
        self._clock = clock
        self._tz = tz
        self._shared = shared
        self._claude = claude if config.claude_enabled else None
        self._codex = codex if config.codex_enabled else None
        self._redeemer = redeemer if config.codex_enabled else None
        self._binaries = binaries if config.claude_enabled else None
        self.api = api   # assigned after construction by run_service, which registers the API on the service
        self._monotonic = monotonic
        self._state_json = state_json
        self._machine_id = machine_id
        self._sentinel = Sentinel(config.thresholds)
        self._cadence = cadence_for(config)
        self._held: dict[str, _Held] = {}
        self._hold_until: datetime | None = None   # the end of the startup hold
        self._last_beat: datetime | None = None
        self._last_tick: tuple[datetime, float] | None = None   # (wall time, monotonic time) at the last tick
        self._last_prune: datetime | None = None
        # Reads
        self._read_locks = {p: asyncio.Lock() for p in Provider}
        self._reading: dict[Provider, tuple[asyncio.Task, bool]] = {}   # the read in flight, and whether it is full
        self._read_end: dict[Provider, datetime] = {}   # when this run's latest read ended
        self._next_due: dict[Provider, datetime] = {}
        self._wake = {p: asyncio.Event() for p in Provider}
        self._backoff = {CLAUDE: self._claude_backoff(), CODEX: Backoff(self._cadence.codex_idle)}
        self._codex_full_wanted = True   # a full read at startup, and after a sign-in
        self._codex_account: Health | None = None
        self._account_checked_at: datetime | None = None
        self._forced_full: asyncio.Task | None = None   # the full read a credit reminder waits for
        self._forced_full_end: datetime | None = None
        # Claude Code copies. The tick's scans and the resolver's share _scan_lock; _found is only ever replaced.
        self._scan_lock = threading.Lock()
        self._scans = 0   # how many scans finished
        self._found: list[FoundBinary] | None = None
        self._scanned_at: datetime | None = None
        self._scan_task: asyncio.Task | None = None
        self._resolved: FoundBinary | None = None   # the copy the resolver returned last
        # Tasks, and shutdown
        self._loops: list[asyncio.Task] = []
        self._tasks: set[asyncio.Task] = set()
        self._closing = False
        self._shutdown: asyncio.Task | None = None
        if self._codex is not None:
            self._codex.on_notification = self._on_codex_notification
        if shared is not None:
            self._pull_and_hold()

    async def start(self) -> None:
        """Prune the history, settle the redeem attempts an interruption left half done, write state.json, then start
        the read loops."""
        self._prune(self._clock.now())
        if self._redeemer is not None:
            try:
                await self._run(self._redeemer.resume_pending())
            except asyncio.CancelledError:
                if not self._closing:
                    raise
            except Exception as e:
                log.warning("Resuming the interrupted redeem attempts failed (%s)", type(e).__name__)
        if self._closing:
            return
        self._publish(self._clock.now())   # so that state.json follows this run's config from the start
        loop = asyncio.get_running_loop()
        if self._claude is not None:
            self._loops.append(loop.create_task(self._claude_loop()))
        if self._codex is not None:
            self._loops.append(loop.create_task(self._codex_loop()))

    def tick(self) -> list[Notification]:
        """Catch a resume, prune daily, scan for Claude Code copies hourly, deliver what is due, wake the read loops and
        push to the shared folder. Return the notifications sent in this tick."""
        now = self._clock.now()
        self._check_resume(now)
        if self._last_prune is not None and not timedelta(0) <= now - self._last_prune < PRUNE_EVERY:
            self._prune(now)
        self._scan_if_due(now)
        sent = self._deliver_due(now)
        for wake in self._wake.values():
            wake.set()
        if self._shared is not None:
            if self._config.role == "primary" and not (
                    self._last_beat is not None and timedelta(0) <= now - self._last_beat < HEARTBEAT_EVERY):
                self._last_beat = now
                self._shared.beat()   # beat() pushes
            else:
                self._shared.push()
        return sent

    async def read_now(self, provider: Provider, with_credit_details: bool = False) -> ProviderSnapshot:
        """Read provider now and return the snapshot as stored.

        Reads of a provider run one at a time. A call that finds one in flight waits for it, and returns its snapshot
        when it was a full read or when this call needs no credit details; otherwise it then runs a full read of its
        own. Callers that are cancelled leave the read running; close() cancels it.
        """
        if self._reader(provider) is None:
            raise ValueError(f"{provider.display} isn't read by this service")
        while (current := self._reading.get(provider)) is not None:
            task, full = current
            snapshot = await asyncio.shield(task)
            if full or not with_credit_details:
                return snapshot
        task = asyncio.get_running_loop().create_task(self._locked_read(provider, with_credit_details))
        self._reading[provider] = (task, with_credit_details)
        return await asyncio.shield(task)

    def warnings(self) -> list[dict]:
        """Return the warnings of the state document: one old-claude-copy warning when the cached scan lists Claude
        Code copies older than the floor, with each one's path and version."""
        older = self._older_copies()
        if not older:
            return []
        copies = [{"path": str(b.path), "version": _version_text(b.version)} for b in older]
        listed = ", ".join(f"{c['path']} ({c['version']})" for c in copies)
        return [{"code": "old-claude-copy", "copies": copies,
                 "message": f"Older Claude Code copies can sign you out when several run at once: {listed}. "
                            f"Update them to {_version_text(CLAUDE_FLOOR)} or newer."}]

    def resolve_claude_binary(self) -> FoundBinary | None:
        """Return the Claude Code copy the next helper runs. ClaudeProvider calls it in a worker thread at every start.

        A configured [claude] binary replaces discovery, with its version from cached_run_version, so the floor still
        applies; None when it isn't an executable file. Otherwise it is pick_claude's copy from the cached scan, or,
        when that is None, the newest copy in it, so that only old copies give update-claude rather than no-binary.
        It scans first when no scan has run yet, or when the file it returned last is missing or not executable (the
        retry after a failed spawn); a scan in flight is waited for and its list used.
        """
        configured = self._config.claude_binary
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

    # ApiHandlers (dbus_api)

    def get_snapshot(self) -> dict:
        return self._state_doc(self._clock.now())

    def get_history(self, provider: str, window_key: str, since: datetime) -> list[tuple[datetime, float]]:
        return self._store.history(Provider(provider), window_key, since)

    def refresh(self, provider: str) -> tuple[bool, int]:
        """Start a read now, a full one for Codex, unless one came too recently: then return (False, the seconds left).

        Claude waits manual_refresh_gap after its last read started, and for the end of a rate-limit lockout (the
        retry_at of a rate-limited health); the error backoff doesn't hold a refresh back, so a read right after
        tokenoia login claude works. Codex waits CODEX_REFRESH_GAP after its last read started. A switched-off
        provider answers (False, 0).
        """
        p = Provider(provider)
        if self._reader(p) is None:
            return False, 0
        now = self._clock.now()
        waits = [timedelta(0)]
        started = self._meta_time(f"last_read_started:{p}")
        if started is not None:
            gap = manual_refresh_gap(self._config) if p is CLAUDE else CODEX_REFRESH_GAP
            waits.append(min(started, now) + gap - now)
        latest = self._store.latest_snapshot(p) if p is CLAUDE else None
        if latest is not None and latest.health.code == "rate-limited" and latest.health.retry_at is not None:
            waits.append(latest.health.retry_at - now)
        if (wait := max(waits)) > timedelta(0):
            return False, math.ceil(wait.total_seconds())
        self._spawn(self._refresh(p))
        return True, 0

    async def request_redeem(self, credit_id: str) -> dict:
        redeemer = self._redeem_on()
        try:
            summary = await redeemer.request(credit_id)
        except ValueError as e:
            return {"eligible": False, "reason": str(e)}
        return {"eligible": True, "attempt_id": summary.attempt_id, "credit_title": summary.credit_title,
                "expires_text": summary.expires_text, "resets_text": summary.resets_text}

    async def confirm_redeem(self, attempt_id: str) -> dict:
        """Redeem, then read Codex in full, so that the store, the sentinel and state.json see the result."""
        redeemer = self._redeem_on()
        outcome, message = await redeemer.confirm(attempt_id)
        await self.read_now(CODEX, with_credit_details=True)
        return {"outcome": outcome, "message": message}

    def mark_offer_used(self, offer_id: str) -> bool:
        found = self._store.mark_offer_used(offer_id, self._clock.now(), self._machine_id)
        if found:
            self._publish(self._clock.now())
        return found

    def on_action(self, key: str, action_id: str, token: str | None) -> None:
        """Handle the action the user picked on the notification with this key.

        "snooze-1h" brings the reminder back in an hour. "default", a click on the notification itself, does nothing
        yet. token is the activation token the notification server sent along, or None.
        """
        if action_id == "snooze-1h":
            until = self._clock.now() + SNOOZE
            self._store.snooze(key, until)
            log.info("Snoozed %s until %s", _log_key(key), to_iso(until))

    async def close(self) -> None:
        """Stop for shutdown: the read loops; then the API, unexported before its redeem calls are cancelled and
        answered; then every read and task in flight; then claude.close() and codex.close() together.

        It runs to its end even when the caller is cancelled, since a provider whose close() is cut short leaves
        children that asyncio would kill. A failed close() is logged by type. Nothing read once it has begun is
        stored or notified. A second call waits for the first.
        """
        if self._shutdown is None:
            self._closing = True
            self._shutdown = asyncio.get_running_loop().create_task(self._shut_down())
        await _to_the_end(self._shutdown)

    # Reads

    async def _locked_read(self, p: Provider, full: bool) -> ProviderSnapshot:
        try:
            async with self._read_locks[p]:
                return await self._read(p, full)
        finally:
            if self._reading.get(p, (None,))[0] is asyncio.current_task():
                del self._reading[p]

    async def _read(self, p: Provider, full: bool) -> ProviderSnapshot:
        """Read p and run the result through the flow. While closing, the snapshot is neither stored nor notified."""
        started = self._clock.now()
        prev = self._store.latest_snapshot(p)
        prev_ok = self._store.latest_snapshot(p, healthy_only=True)
        self._store.set_meta(f"last_read_started:{p}", to_iso(started))
        try:
            if p is CODEX:
                await self._codex.maybe_restart()
                snapshot = await self._codex.read(full)
            else:
                snapshot = await self._claude.read()
        except Exception as e:   # a provider's bug: the read counts as failed
            log.warning("Reading %s failed (%s)", p.display, type(e).__name__)
            snapshot = _failed_read(p, self._clock.now())
        if self._closing:
            return snapshot
        return self._take(p, snapshot, full, prev, prev_ok)

    def _take(self, p: Provider, snapshot: ProviderSnapshot, full: bool, prev: ProviderSnapshot | None,
              prev_ok: ProviderSnapshot | None, read: bool = True) -> ProviderSnapshot:
        """Store snapshot, observe it, notify its events, then write state.json and emit the signals.

        read is False for a rate-limits notification taken in place of a read: it touches neither the backoff nor the
        schedule.
        """
        snapshot = snapshot_from_dict(snapshot_to_dict(snapshot))   # whole seconds, exactly as stored
        now = snapshot.taken_at
        delay = None
        if read and snapshot.health.ok:
            self._backoff[p].reset()
        elif read:
            delay = self._backoff[p].failure()
        if not snapshot.health.ok:
            snapshot = _as_stored_unhealthy(snapshot, prev, prev_ok, delay if p is CLAUDE else None)
        self._store.add_snapshot(snapshot)
        new, first_inventory = (), False
        if p is CODEX and snapshot.credits is not None:
            first_inventory = self._store.credits_count() == 0
            listed = sum(c.status == "available" for c in snapshot.credits)
            complete = snapshot.credits_available is None or listed >= snapshot.credits_available
            new, _ = self._store.sync_credits(snapshot.credits, now, complete=complete)
        if p is CODEX and full and snapshot.health.ok:
            self._store.set_meta("last_full_read:codex", to_iso(now))
        events = self._sentinel.observe(prev, snapshot, new, prev_ok, first_inventory)
        for event in events:
            self._store.add_event(event)
        for event in events:
            if (n := event_notification(event, self._tz)) is not None:
                self._deliver_event(n, now, _expiry(event, snapshot))
        if read:
            self._schedule_after(p, snapshot, full, delay)
            if p is CODEX and not full and _count_changed(prev_ok, snapshot):
                self._spawn(self.read_now(CODEX, with_credit_details=True))
        self._publish(now)
        if self.api is not None:
            for event in events:
                self.api.emit_event(_event_payload(event))
        return snapshot

    def _schedule_after(self, p: Provider, snapshot: ProviderSnapshot, full: bool, delay: timedelta | None) -> None:
        """Set when p's next read is due: one interval after this read ended, or the error delay after it, and for
        Claude never before its retry_at."""
        end = snapshot.taken_at
        self._read_end[p] = end
        if p is CLAUDE:
            due = end + self._cadence.claude
            if snapshot.health.retry_at is not None:
                due = max(due, snapshot.health.retry_at)
        else:
            if full:
                self._codex_full_wanted = False
            due = end + (delay if delay is not None else self._codex_interval(snapshot, end))
        self._next_due[p] = due

    def _codex_interval(self, snapshot: ProviderSnapshot, now: datetime) -> timedelta:
        headline = next((w.key for w in snapshot.windows if w.is_headline), None)
        if headline is not None and codex_is_active(self._store.history(CODEX, headline, now - ACTIVITY_SPAN), now):
            return self._cadence.codex_active
        return self._cadence.codex_idle

    def _due(self, p: Provider, now: datetime) -> datetime:
        """When p's next read is due. Before this run's first read: Codex at once; Claude one interval after the last
        read started, in any run, and never before the latest stored snapshot's retry_at."""
        if (due := self._next_due.get(p)) is not None:
            return due
        if p is CODEX:
            return now
        times = [now]
        if (started := self._meta_time("last_read_started:claude")) is not None:
            times.append(min(started, now) + self._cadence.claude)
        latest = self._store.latest_snapshot(CLAUDE)
        if latest is not None and latest.health.retry_at is not None:
            times.append(latest.health.retry_at)
        return max(times)

    def _codex_full_due(self, now: datetime) -> bool:
        if self._codex_full_wanted:
            return True
        last = self._meta_time("last_full_read:codex")
        return last is None or not timedelta(0) <= now - last < self._cadence.codex_details

    async def _claude_loop(self) -> None:
        while True:
            try:
                self._wake[CLAUDE].clear()
                now = self._clock.now()
                due = self._due(CLAUDE, now)
                if now >= due:
                    await self._loop_read(CLAUDE, False, now)
                else:
                    await self._sleep(CLAUDE, due - now)
            except Exception as e:
                await self._loop_failed(CLAUDE, e)

    async def _codex_loop(self) -> None:
        """Check the account at startup and hourly; read when due, in full at startup, after a sign-in and when the
        last full read is codex_details old."""
        while True:
            try:
                self._wake[CODEX].clear()
                now = self._clock.now()
                checked = self._account_checked_at
                if checked is None or not timedelta(0) <= now - checked < ACCOUNT_CHECK_EVERY:
                    await self._check_codex_account()
                    continue
                due = self._due(CODEX, now)
                if now >= due:
                    await self._loop_read(CODEX, self._codex_full_due(now), now)
                else:
                    await self._sleep(CODEX, min(due, checked + ACCOUNT_CHECK_EVERY) - now)
            except Exception as e:
                await self._loop_failed(CODEX, e)

    async def _loop_failed(self, p: Provider, e: Exception) -> None:
        """A step of p's read loop raised (a store that is locked, say): log it by type and try again a tick later, as
        _tick_forever does, rather than let the loop end unseen."""
        log.warning("The %s read loop failed (%s); it goes on", p.display, type(e).__name__)
        self._wake[p].clear()
        await self._sleep(p, timedelta(seconds=TICK_SECONDS))

    async def _loop_read(self, p: Provider, full: bool, now: datetime) -> None:
        before = self._next_due.get(p)
        try:
            await self.read_now(p, with_credit_details=full)
        except Exception as e:   # a store that can't be written, say: the loop goes on
            log.warning("Reading %s failed (%s)", p.display, type(e).__name__)
        if self._next_due.get(p) == before:   # nothing moved it on: wait an interval rather than spin
            self._next_due[p] = now + (self._cadence.claude if p is CLAUDE else self._cadence.codex_idle)

    async def _sleep(self, p: Provider, delay: timedelta) -> None:
        """Sleep for delay, at most a tick, or until tick() wakes the loop. The wall clock decides when a read is due,
        and the monotonic one asyncio sleeps on stops during a suspend."""
        try:
            async with asyncio.timeout(min(max(delay.total_seconds(), 0.0), TICK_SECONDS)):
                await self._wake[p].wait()
        except TimeoutError:
            pass

    async def _check_codex_account(self) -> None:
        signed_out = self._codex_signed_out()
        try:
            health = await self._codex.check_account()
        except Exception as e:
            log.warning("Checking the Codex account failed (%s)", type(e).__name__)
            health = None
        self._account_checked_at = self._clock.now()
        if health is None:
            return
        self._codex_account = health
        if signed_out and health.ok:
            log.info("Codex is signed in again")
            self._codex_full_wanted = True
            self._next_due[CODEX] = self._account_checked_at

    def _codex_signed_out(self) -> bool:
        return self._codex_account is not None and self._codex_account.code == "sign-in-codex"

    async def _refresh(self, p: Provider) -> None:
        if p is CODEX:
            if self._codex_signed_out():
                await self._check_codex_account()
            await self.read_now(CODEX, with_credit_details=True)
        else:
            await self.read_now(CLAUDE)

    def _check_resume(self, now: datetime) -> None:
        """Read again after a suspend: wall time that ran on more than RESUME_JUMP past monotonic time since the last
        tick. Codex reads at once, Claude only when its read is due; with a shared folder, a pull, and a primary holds
        notifications for STARTUP_HOLD."""
        mono = self._monotonic()
        last, self._last_tick = self._last_tick, (now, mono)
        if last is None:
            return
        gained = (now - last[0]) - timedelta(seconds=mono - last[1])
        if gained <= RESUME_JUMP:
            return
        log.info("The clock moved %d min further than the time that passed: reading again",
                 gained // timedelta(minutes=1))
        if self._codex is not None:
            self._spawn(self.read_now(CODEX, with_credit_details=self._codex_full_due(now)))
        if self._claude is not None and self._due(CLAUDE, now) <= now:
            self._spawn(self.read_now(CLAUDE))
        if self._shared is not None:
            self._pull_and_hold()

    def _on_codex_notification(self, method: str, params: dict) -> None:
        """Take account/rateLimits/updated: its windows replace those of the latest snapshot, in place of a read; when
        it carries none that can be used, the next read is brought forward to CODEX_UPDATE_GAP after the last."""
        if method != "account/rateLimits/updated" or self._closing:
            return
        update = _rate_limits_update(params, self._clock.now())
        if update is None:
            log.debug("Codex sent a rate-limits update without usable limits: reading soon")
            self._read_codex_soon()
        else:
            self._spawn(self._take_codex_update(update))

    async def _take_codex_update(self, update: ProviderSnapshot) -> None:
        async with self._read_locks[CODEX]:
            latest = self._store.latest_snapshot(CODEX)
            if self._closing or (latest is not None and latest.taken_at > update.taken_at):
                return   # a read since the update arrived has newer data
            # Only onto a healthy snapshot of the same plan: the update carries neither account nor credits.
            if latest is None or not latest.health.ok or update.plan not in (None, latest.plan):
                self._read_codex_soon()
                return
            others = tuple(w for w in latest.windows if not w.key.startswith("codex:"))
            snapshot = replace(latest, taken_at=update.taken_at, data_as_of=update.taken_at,
                               windows=update.windows + others, credits=None, health=HEALTH_OK, source="app-server")
            self._take(CODEX, snapshot, False, latest, latest, read=False)

    def _read_codex_soon(self) -> None:
        now = self._clock.now()
        end = self._read_end.get(CODEX)
        soon = now if end is None else max(now, end + CODEX_UPDATE_GAP)
        due = self._next_due.get(CODEX)
        if due is None or soon < due:
            self._next_due[CODEX] = soon
            self._wake[CODEX].set()

    # Delivery

    def _deliver_due(self, now: datetime) -> list[Notification]:
        """Retry the held event notifications, deliver the due snoozes and reminders, and the old-copy notification."""
        gated, snoozing = self._gates(now)
        quiet_until = self._quiet_until(now)
        if quiet_until is None:
            # The first tick outside quiet hours. The reminders due below include each held one, rebuilt from current
            # data with the current countdown, unless its item is gone, used or expired, or a smaller offset of it
            # went out meanwhile. So no reminder goes out from the dict itself.
            released = [key for key, held in self._held.items() if held.expires_at is None]
            if released:
                log.info("Quiet hours are over: %d held reminder(s) released", len(released))
            for key in released:
                del self._held[key]
        sent = self._retry_held_events(now, quiet_until, gated)
        credits, offers = self._store.list_credits(), self._store.list_offers()
        credits, credits_wait = self._reminder_credits(credits, now, snoozing, gated, quiet_until)
        due: list[tuple[Reminder, str | None]] = []   # each with the key of the snooze it ends, if any
        for key in self._store.due_snoozes(now) if snoozing else ():
            if credits_wait and key.startswith("credit:"):
                continue   # its reminder waits for a fresh inventory, or Codex is switched off: the snooze stays
            reminder = self._rebuild_snoozed(key, credits, offers, now)
            if reminder is None:
                self._store.clear_snooze(key, now)
            else:
                due.append((reminder, key))
        due += [(r, None) for r in due_reminders(credits, offers, now, self._store.is_sent, self._tz)]
        for reminder, snooze in due:
            n = reminder.notification
            delivery = self._deliver(n, reminder.keys_to_record, now, quiet_until, gated)
            if delivery is _Delivery.SENT:
                sent.append(n)
            elif delivery is _Delivery.HELD:
                self._hold(n, None, quiet_until)
            if snooze is not None and delivery in (_Delivery.SENT, _Delivery.MUTED):
                self._store.clear_snooze(snooze, now)
        # About this machine's own copies: no other machine notifies for it, and its key stays here.
        if (n := self._old_copy_notification()) is not None and not self._store.is_sent(n.key):
            delivery = self._deliver(n, (n.key,), now, quiet_until, False, shared=False)
            if delivery is _Delivery.SENT:
                sent.append(n)
            elif delivery is _Delivery.HELD:
                self._hold(n, None, quiet_until)
        return sent

    def _retry_held_events(self, now: datetime, quiet_until: datetime | None, gated: bool) -> list[Notification]:
        sent = []
        for key, held in list(self._held.items()):
            if held.expires_at is None:
                continue
            if self._store.is_sent(key):   # here, or on the other machine through the shared folder
                del self._held[key]
                continue
            if now >= held.expires_at:
                del self._held[key]
                log.info("Dropped %s: it expired before it could be shown", _log_key(key))
                continue
            delivery = self._deliver(held.notification, (key,), now, quiet_until, gated)
            if delivery in (_Delivery.SENT, _Delivery.MUTED):
                del self._held[key]
            if delivery is _Delivery.SENT:
                sent.append(held.notification)
        return sent

    def _deliver_event(self, n: Notification, now: datetime, expires_at: datetime) -> None:
        """Pass an event's notification through the gate as its read ends; hold it when it doesn't go out."""
        if self._store.is_sent(n.key) or n.key in self._held:
            return
        gated, _ = self._gates(now)
        quiet_until = self._quiet_until(now)
        delivery = self._deliver(n, (n.key,), now, quiet_until, gated)
        if delivery in (_Delivery.HELD, _Delivery.FAILED, _Delivery.GATED):
            self._hold(n, expires_at, quiet_until if delivery is _Delivery.HELD else None)

    def _hold(self, n: Notification, expires_at: datetime | None, quiet_until: datetime | None) -> None:
        if n.key not in self._held:
            log.info("Holding %s%s", _log_key(n.key), "" if quiet_until is None else f" until {to_iso(quiet_until)}")
        self._held[n.key] = _Held(n, expires_at)

    def _reminder_credits(self, credits: list[Credit], now: datetime, snoozing: bool, gated: bool,
                          quiet_until: datetime | None) -> tuple[list[Credit], bool]:
        """Return the credits whose reminders may go out now, and whether the reminders of the others wait.

        None while Codex is switched off, or while the latest healthy read's credits_available is 0. A credit
        reminder that would go out now (not muted or gated, and not held by quiet hours unless it is CRITICAL) needs a
        fresh inventory: a healthy full read at most FRESH_INVENTORY old, whose count isn't below the stored credits.
        Without one it waits for a full read, which this starts unless one is in flight; once such a read ended
        without making it fresh, the stored credits are used: a missed expiry is worse than a stale reminder. Without
        a Codex provider (a test's Service), the stored credits are used.
        """
        if not self._config.codex_enabled:
            return [], True
        latest = self._store.latest_snapshot(CODEX, healthy_only=True)
        if latest is not None and latest.credits_available == 0:
            return [], False
        if self._codex is None or not self._credit_reminder_goes_out(credits, now, snoozing, gated, quiet_until):
            return credits, False   # held or gated: a full read waits until it would go out
        last_full = self._meta_time("last_full_read:codex")
        if (last_full is not None and timedelta(0) <= now - last_full <= FRESH_INVENTORY and latest is not None
                and latest.credits_available is not None and latest.credits_available >= len(credits)):
            return credits, False
        if self._forced_full is not None and not self._forced_full.done():
            return [], True
        if self._forced_full_end is not None and timedelta(0) <= now - self._forced_full_end <= FRESH_INVENTORY:
            return credits, False
        self._forced_full = self._spawn(self._full_read_for_reminders())
        return [], True

    def _credit_reminder_goes_out(self, credits: list[Credit], now: datetime, snoozing: bool, gated: bool,
                                  quiet_until: datetime | None) -> bool:
        """Whether a credit reminder (a snoozed one included) is due and would be shown now."""
        if gated or self._config.mute_notifications:
            return False
        reminders = due_reminders(credits, [], now, self._store.is_sent, self._tz)
        if snoozing:
            reminders += [r for key in self._store.due_snoozes(now) if key.startswith("credit:")
                          if (r := self._rebuild_snoozed(key, credits, [], now)) is not None]
        return any(quiet_until is None or r.notification.urgency is Urgency.CRITICAL for r in reminders)

    async def _full_read_for_reminders(self) -> None:
        try:
            await self.read_now(CODEX, with_credit_details=True)
        finally:
            self._forced_full_end = self._clock.now()

    def _pull_and_hold(self) -> None:
        """Pull from the shared folder, and on a primary hold notifications for STARTUP_HOLD."""
        self._shared.pull()
        if self._config.role == "primary":
            self._hold_until = self._clock.now() + STARTUP_HOLD

    def _gates(self, now: datetime) -> tuple[bool, bool]:
        """Return (gated, snoozing) for a tick at now.

        gated: this machine must leave notifications to another one, or is in its startup hold. Muting doesn't gate:
        a muted machine records its keys locally, as if it had notified. snoozing: the tick may run the snooze step,
        which with a shared folder needs should_notify, mute included, and no hold.
        """
        if self._shared is None:
            return False, True
        if self._hold_until is not None:
            if now < self._hold_until:
                return True, False
            self._hold_until = None
        doc, machine = self._shared.doc, self._shared.machine_id
        gated = not should_notify(replace(self._config, mute_notifications=False), doc, now, machine_id=machine)
        return gated, should_notify(self._config, doc, now, machine_id=machine)

    def _rebuild_snoozed(self, key: str, credits: list[Credit], offers: list[Offer], now: datetime) -> Reminder | None:
        """Rebuild the snoozed reminder with this key from current data, with the current countdown.

        Return None when it is no longer its item's reminder: the item is gone, used or expired, or a smaller offset
        of it has passed, which the reminders due now cover.
        """
        reminders = due_reminders(credits, offers, now, lambda k: k != key, self._tz)
        return next((r for r in reminders if r.notification.key == key), None)

    def _deliver(self, n: Notification, keys: Sequence[str], now: datetime,
                 quiet_until: datetime | None, gated: bool, shared: bool = True) -> _Delivery:
        """Show n, or say why not: muted (its keys recorded, on this machine only), gated, held for quiet hours
        (until quiet_until; a CRITICAL notification goes out during quiet hours too) or failed.

        keys are recorded once n has been shown or muted; with shared False, they stay on this machine either way.
        """
        if self._config.mute_notifications:
            self._store.record_sent(keys, now, shared=False)
            log.info("Muted %s", _log_key(n.key))
            return _Delivery.MUTED
        if gated:
            return _Delivery.GATED
        if quiet_until is not None and n.urgency < Urgency.CRITICAL:
            return _Delivery.HELD
        if self._notifier.send(n) is None:   # the notifier logs why
            return _Delivery.FAILED
        self._store.record_sent(keys, now, shared=shared)
        log.info("Sent %s", _log_key(n.key))
        return _Delivery.SENT

    def _quiet_until(self, now: datetime) -> datetime | None:
        """Return the end of the quiet hours under way at now, or None outside quiet hours."""
        quiet_hours = self._config.quiet_hours
        if quiet_hours is None:
            return None
        if self._tz is None:
            time.tzset()   # follow a change of the system zone, as format_local does
        local = now.astimezone(self._tz)
        return quiet_hours.end_after(local) if quiet_hours.contains(local) else None

    # Claude Code copies

    def _scan_if_due(self, now: datetime) -> None:
        """Scan at the first tick, then hourly, in a worker thread: a scan may run claude --version for up to 10 s."""
        if self._binaries is None or (self._scan_task is not None and not self._scan_task.done()):
            return
        if self._scanned_at is not None and timedelta(0) <= now - self._scanned_at < SCAN_EVERY:
            return
        self._scan_task = self._spawn(self._scan_off_the_loop(self._scans))

    async def _scan_off_the_loop(self, seen: int) -> None:
        before = self.warnings()
        await asyncio.to_thread(self._scan, seen)
        if self.warnings() != before:
            self._publish(self._clock.now())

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

    def _older_copies(self) -> list[FoundBinary]:
        found = self._found
        return older_claude_copies(found) if self._binaries is not None and found else []

    def _old_copy_notification(self) -> Notification | None:
        """One notification per distinct set of older copies, keyed by their sorted versions."""
        older = self._older_copies()
        if not older:
            return None
        versions = ",".join(_version_text(v) for v in sorted(b.version for b in older))
        return Notification(f"old-claude-copy:{versions}", "Older Claude Code copies found",
                            f"Update {len(older)} older Claude Code install(s) to {_version_text(CLAUDE_FLOOR)} or "
                            "newer: they can sign you out when several run at once.")

    # The rest

    def _publish(self, now: datetime) -> None:
        """Write state.json, then emit SnapshotChanged."""
        doc = self._state_doc(now)
        if self._state_json is not None:
            try:
                write_state_json(self._state_json, doc)
            except OSError as e:
                log.warning("state.json can't be written: %s", e.strerror or type(e).__name__)
        if self.api is not None:
            self.api.emit_snapshot_changed(doc)

    def _state_doc(self, now: datetime) -> dict:
        providers = [p for p in Provider if self._config.enabled(p)]
        return build_state({p: self._store.latest_snapshot(p) for p in providers}, self._store.list_credits(),
                           self._store.list_offers(), self.warnings(), self._config.role, now, providers=providers)

    def _prune(self, now: datetime) -> None:
        self._last_prune = now   # whether or not it works: the next try comes a day later
        try:
            self._store.prune(now)
        except Exception as e:
            log.warning("Pruning the history failed (%s)", type(e).__name__)

    def _claude_backoff(self) -> Backoff:
        """The Claude error backoff, seeded from the latest stored snapshot's retry_at, so a restart keeps it."""
        latest = self._store.latest_snapshot(CLAUDE)
        if latest is not None and latest.health.retry_at is not None and latest.health.retry_at > latest.taken_at:
            return Backoff(self._cadence.claude, initial=latest.health.retry_at - latest.taken_at)
        return Backoff(self._cadence.claude)

    def _meta_time(self, key: str) -> datetime | None:
        value = self._store.get_meta(key)
        try:
            return parse_iso(value) if value is not None else None
        except ValueError:
            return None

    def _reader(self, p: Provider) -> ClaudeProvider | CodexProvider | None:
        return self._claude if p is CLAUDE else self._codex

    def _redeem_on(self) -> Redeemer:
        if not self._config.codex_redeem_enabled or self._redeemer is None:
            raise NotImplementedError("[codex] redeem_enabled is false")
        return self._redeemer

    def _spawn(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task | None:
        """Run coro as a task that close() cancels, and log its failure by type. Nothing starts once closing."""
        if self._closing:
            coro.close()
            return None
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (e := task.exception()) is not None:
            log.warning("A background step failed (%s)", type(e).__name__)

    async def _run(self, coro: Coroutine[Any, Any, Any]) -> None:
        """Await coro as a task that close() cancels."""
        if (task := self._spawn(coro)) is not None:
            await task

    async def _shut_down(self) -> None:
        loops, self._loops = self._loops, []
        await _cancel(loops)   # first, so that no read starts meanwhile
        try:
            if self.api is not None:
                self.api.close()   # before the cancel, so that no redeem call starts after it
                await self.api.cancel_pending()
        except Exception as e:
            log.warning("Closing the D-Bus API failed (%s)", type(e).__name__)
        finally:   # whatever the API did, the providers close, or asyncio would kill their children
            # The providers' close() waits for the call in progress, so every read and redeem goes first.
            await _cancel([task for task, _ in self._reading.values()] + list(self._tasks))
            providers = [(p, reader) for p in Provider if (reader := self._reader(p)) is not None]
            results = await asyncio.gather(*(reader.close() for _, reader in providers), return_exceptions=True)
            for (p, _), result in zip(providers, results):
                if isinstance(result, BaseException):
                    log.warning("Closing the %s provider failed (%s)", p.display, type(result).__name__)


def _as_stored_unhealthy(snapshot: ProviderSnapshot, prev: ProviderSnapshot | None, prev_ok: ProviderSnapshot | None,
                         claude_delay: timedelta | None) -> ProviderSnapshot:
    """An unhealthy read as stored: no windows, the data_as_of of the last healthy read, health.since carried over from
    prev while the code stays the same, and for a failed Claude read without a retry_at of its own, the backoff's."""
    health = snapshot.health
    if prev is not None and not prev.health.ok and prev.health.code == health.code:
        since = prev.health.since or prev.taken_at
    else:
        since = snapshot.taken_at
    retry_at = health.retry_at
    if retry_at is None and claude_delay is not None:
        retry_at = snapshot.taken_at + claude_delay
    return replace(snapshot, windows=(), data_as_of=prev_ok.data_as_of if prev_ok is not None else None,
                   health=replace(health, since=since, retry_at=retry_at))


def _count_changed(prev_ok: ProviderSnapshot | None, snapshot: ProviderSnapshot) -> bool:
    """Whether a healthy read's credits_available and the last healthy read's are both known and differ."""
    return (snapshot.health.ok and prev_ok is not None and None not in (prev_ok.credits_available,
                                                                        snapshot.credits_available)
            and prev_ok.credits_available != snapshot.credits_available)


def _expiry(event: Event, snapshot: ProviderSnapshot) -> datetime:
    """EVENT_TTL after the event, or the reset of its window in the snapshot that raised it, whichever comes first."""
    expires = event.at + EVENT_TTL
    for w in snapshot.windows:
        if w.key == event.window_key and w.resets_at is not None:
            expires = min(expires, w.resets_at)
    return expires


def _event_payload(event: Event) -> dict:
    """EventRaised's JSON: the event, with its time as to_iso text (its detail holds to_iso text already)."""
    return {"kind": event.kind, "provider": event.provider.value, "window_key": event.window_key,
            "at": to_iso(event.at), "key": event.key, "notify": event.notify, "detail": event.detail}


def _failed_read(p: Provider, now: datetime) -> ProviderSnapshot:
    health = Health(False, "unavailable",
                    f"Tokenoia couldn't read {p.display} usage (an internal error). It will keep retrying.")
    return ProviderSnapshot(p, now, None, None, None, (), None, None, {}, health, "none")


def _rate_limits_update(params: dict, now: datetime) -> ProviderSnapshot | None:
    """Parse the main bucket that an account/rateLimits/updated notification carries; None without a usable one."""
    bucket = params.get("rateLimits")
    if not isinstance(bucket, dict) or bucket.get("limitId", "codex") not in ("codex", None):
        return None
    try:
        snapshot = parse_rate_limits({"rateLimits": bucket}, now)
    except Exception:   # not shaped as expected
        return None
    return snapshot if snapshot.windows else None


def _log_key(key: str) -> str:
    """A notification key as logs show it: a credit id in it is replaced by ~ and the first 8 hex digits of its
    SHA-256, as in credit:~1a2b3c4d:24h and new-credit:~1a2b3c4d. Other keys carry no credit id and pass unchanged."""
    if key.startswith("new-credit:"):
        return "new-credit:" + _short_hash(key.removeprefix("new-credit:"))
    if key.startswith("credit:"):
        credit_id, colon, label = key.removeprefix("credit:").rpartition(":")
        return f"credit:{_short_hash(credit_id)}:{label}" if colon else "credit:" + _short_hash(label)
    return key


def _short_hash(text: str) -> str:
    return "~" + hashlib.sha256(text.encode()).hexdigest()[:8]


def _is_executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def _version_text(version: tuple[int, ...]) -> str:
    return ".".join(map(str, version))


async def _cancel(tasks: list[asyncio.Task]) -> None:
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def _to_the_end(aw: Awaitable[Any]) -> Any:
    """Await aw to its end, even when the caller is cancelled meanwhile; then pass the cancellation on."""
    future = asyncio.ensure_future(aw)
    cancelled = False
    while not future.done():
        try:
            await asyncio.shield(future)
        except asyncio.CancelledError:
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError
    return future.result()


def run_service(env: Mapping[str, str] = os.environ) -> int:
    """Run the service until SIGTERM or SIGINT, and return the exit status.

    The status is 0 after a signal, 1 when another instance owns the bus name, and 2 when the config file is invalid.
    The config is read before the name is asked for, so an invalid one exits before systemd sees the service up; its
    error goes to one desktop notification, best effort, and to stderr. The log goes to stderr, which the systemd
    journal keeps. It names notifications by key, never by their text.
    """
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    return asyncio.run(_main(env), loop_factory=lambda: GLibEventLoop(GLib.MainContext.default()))


async def _main(env: Mapping[str, str]) -> int:
    loop = asyncio.get_running_loop()
    service: Service | None = None
    ticking: asyncio.Task | None = None
    stopping: asyncio.Task | None = None
    stopped = asyncio.Event()

    async def stop() -> None:
        try:
            if ticking is not None:   # ticks stop first
                await _cancel([ticking])
            if service is not None:
                await service.close()
        except Exception as e:
            log.error("Stopping failed (%s)", type(e).__name__)
        finally:
            stopped.set()

    def on_signal() -> None:   # a plain function: add_signal_handler refuses coroutines
        nonlocal stopping
        if stopping is None:
            log.info("Stopping")
            stopping = loop.create_task(stop())

    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, on_signal)
    # Before the name: an invalid config then fails the start itself, and the unit's RestartPreventExitStatus=2 keeps
    # systemd from restarting the service into the same error.
    try:
        config = load_config(config_path(env))
    except ConfigError as e:
        _notify_start_failure(e)
        print(e, file=sys.stderr)
        return 2
    # The name tells systemd (Type=dbus) that the service is up, so it is owned only once a signal can stop it. The
    # connection is the shared one, never closed: closing it would end the process.
    connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    if not await _own_name(connection):
        print("Tokenoia is already running.", file=sys.stderr)
        return 1
    if stopping is not None:   # a signal came while the bus answered
        return 0
    store = Store(db_path(env))
    watch: _SharedWatch | None = None
    try:
        clock = SystemClock()
        machine = machine_id(fallback=state_dir(env) / "machine-id")
        claude = codex = redeemer = shared = None
        if config.claude_enabled:
            claude_env = env if config.claude_config_dir is None else {
                **env, "CLAUDE_CONFIG_DIR": str(config.claude_config_dir)}
            # The resolver runs only within reads, which start after service is set.
            claude = ClaudeProvider(lambda: service.resolve_claude_binary(), clock, config.claude_helper_mode,
                                    state_dir(env), claude_env)
        if config.codex_enabled:
            codex = CodexProvider(_codex_resolver(config, env), clock, config.codex_home, __version__, env=env)
            redeemer = Redeemer(store, codex, clock)
        if config.shared_folder is not None:
            shared = SharedSync(config.shared_folder, store, machine, config.role, clock,
                                muted=config.mute_notifications)
        # Built on the loop's thread, so the notifier's actions arrive on the default main context, which the loop
        # runs. They can only come for a notification the service sent, so service is set by then.
        notifier = DBusNotifier(connection, lambda key, action_id, token: service.on_action(key, action_id, token))
        service = Service(config, store, notifier, clock, shared=shared, claude=claude, codex=codex,
                          redeemer=redeemer, binaries=lambda: find_claude_binaries(Path.home(), env.get("PATH", "")),
                          state_json=state_json_path(env), machine_id=machine)
        service.api = DBusApi(connection, service)
        if shared is not None:
            try:
                watch = _SharedWatch(config.shared_folder, shared.pull)
            except GLib.Error as e:
                log.warning("The shared folder can't be watched, so it is read only at startup: %s", e.message)
        switched_off = [p.display for p in Provider if not config.enabled(p)]
        log.info("Tokenoia %s started as %s%s%s%s", __version__, config.role,
                 " with a shared folder" if shared is not None else "",
                 ", notifications muted" if config.mute_notifications else "",
                 f", {' and '.join(switched_off)} switched off" if switched_off else "")
        await service.start()
        if stopping is None:   # no signal came during the start
            ticking = loop.create_task(_tick_forever(service))
        await stopped.wait()
    finally:
        try:
            if service is not None:   # done already after a signal; not after a start() that raised
                await service.close()
        finally:
            if watch is not None:
                watch.close()
            store.close()
    return 0


def _notify_start_failure(error: ConfigError) -> None:
    """Show why the service couldn't start, naming the config file and the key, in one desktop notification: best
    effort, so nothing when no session bus can be reached. A failed send is logged by the notifier."""
    try:
        connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error:
        return
    DBusNotifier(connection).send(Notification("start-failed", "Tokenoia couldn't start",
                                               f"{error}. Fix it, then run systemctl --user restart tokenoia."))


def _codex_resolver(config: Config, env: Mapping[str, str]) -> Callable[[], FoundBinary | None]:
    """The configured [codex] binary, or else find_codex_binary on env's PATH, at every app-server start."""
    if config.codex_binary is not None:
        configured = FoundBinary(config.codex_binary, None, "config")
        return lambda: configured
    return lambda: find_codex_binary(Path.home(), env.get("PATH", ""))


class _SharedWatch:
    """Calls on_change once changes in folder to the shared file or a conflict copy stop for SHARED_DEBOUNCE_SECONDS.

    Built inside the running loop, which must run on GLib's default main context, where the monitor's signals arrive.
    """

    def __init__(self, folder: Path, on_change: Callable[[], object]) -> None:
        self._on_change = on_change
        self._loop = asyncio.get_running_loop()
        self._timer: asyncio.TimerHandle | None = None
        # The local VFS, not Gio.File.new_for_path: that loads GVfs, which starts the gvfs daemon over D-Bus.
        folder_file = Gio.Vfs.get_local().get_file_for_path(str(folder))
        self._monitor = folder_file.monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
        self._monitor.connect("changed", self._changed)

    def close(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._monitor.cancel()

    def _changed(self, monitor: Gio.FileMonitor, file: Gio.File, other: Gio.File | None,
                 event: Gio.FileMonitorEvent) -> None:
        # A rename (the atomic replace of the file) names the new name in other.
        if any(f is not None and is_shared_name(f.get_basename()) for f in (file, other)):
            if self._timer is not None:
                self._timer.cancel()
            self._timer = self._loop.call_later(SHARED_DEBOUNCE_SECONDS, self._fire)

    def _fire(self) -> None:
        self._timer = None
        try:
            self._on_change()
        except Exception:
            log.exception("A pull from the shared folder failed")


async def _own_name(connection: Gio.DBusConnection) -> bool:
    """Ask the bus for the service's name without queueing for it, and return whether this process got it."""
    answer = asyncio.get_running_loop().create_future()

    def settle(owned: bool) -> None:
        if not answer.done():   # the name is lost again when the connection closes
            answer.set_result(owned)

    # The bus name is the app id.
    Gio.bus_own_name_on_connection(connection, APP_ID, Gio.BusNameOwnerFlags.DO_NOT_QUEUE,
                                   lambda *_: settle(True), lambda *_: settle(False))
    return await answer


async def _tick_forever(service: Service) -> None:
    """Tick at once, then every TICK_SECONDS. A tick that fails is logged, and the next one runs on time."""
    while True:
        try:
            service.tick()
        except Exception:
            log.exception("A tick failed")
        await asyncio.sleep(TICK_SECONDS)
