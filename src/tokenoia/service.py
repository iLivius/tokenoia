"""The service: reads Claude and Codex, turns every read into events and notifications, delivers reminders as they fall
due, serves the D-Bus API, and runs as the systemd user unit (tokenoia service).

asyncio runs on GLib's default main context, so the read loops, the minute ticks, the providers' child processes, the
D-Bus traffic of the notifier and the API, and the shared folder's file monitor share one loop.
"""
import asyncio
import json
import logging
import math
import os
import signal
import sys
import time
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

from gi.events import GLibEventLoop
from gi.repository import Gio, GLib

from tokenoia import APP_ID, __version__, full_version
from tokenoia.claude_copies import ClaudeCopies
from tokenoia.config import Config, ConfigError, load_config
from tokenoia.dbus_api import SHELL_EXTENSION_NAME, DBusApi
from tokenoia.gate import DeliveryGate, log_key
from tokenoia.identity import machine_id
from tokenoia.launcher import DashboardOpener
from tokenoia.model import (HEALTH_OK, Credit, Event, Health, Provider, ProviderSnapshot, snapshot_from_dict,
                            snapshot_to_dict)
from tokenoia.notification import Notification
from tokenoia.notifier import DBusNotifier, Notifier
from tokenoia.paths import config_path, db_path, state_dir, state_json_path
from tokenoia.providers.binaries import FoundBinary, find_claude_binaries, find_codex_binary
from tokenoia.providers.claude_provider import ClaudeProvider
from tokenoia.providers.codex_parse import parse_rate_limits
from tokenoia.providers.codex_provider import CodexProvider
from tokenoia.providers.codex_redeem import Redeemer
from tokenoia.scheduler import Backoff, cadence_for, cadence_notes, codex_is_active, manual_refresh_gap
from tokenoia.sentinel import Sentinel, event_notification
from tokenoia.settings_file import ensure_settings, open_settings
from tokenoia.shared import HEARTBEAT_EVERY, SharedSync, is_shared_name
from tokenoia.state_doc import build_state, write_state_json
from tokenoia.store import SNOOZE, Store
from tokenoia.timeutil import Clock, SystemClock, parse_iso, to_iso
from tokenoia.tray import TrayItem
from tokenoia.tray_view import empty_tray_doc, refresh_row, tray_content, tray_doc
from tokenoia.widgets import WidgetPresence

log = logging.getLogger(__name__)

CLAUDE, CODEX = Provider.CLAUDE, Provider.CODEX
TICK_SECONDS = 60
SHARED_DEBOUNCE_SECONDS = 2.0   # how long the shared folder must stay unchanged before a pull
RESUME_JUMP = timedelta(minutes=2)       # wall time gained on monotonic time between two ticks that means a resume
PRUNE_EVERY = timedelta(hours=24)
ACCOUNT_CHECK_EVERY = timedelta(hours=1)   # the Codex account
CODEX_REFRESH_GAP = timedelta(minutes=2)   # the least time between a Codex read and a manual refresh
CODEX_UPDATE_GAP = timedelta(seconds=60)   # the least time between reads that a rate-limits notification brings on
FRESH_INVENTORY = timedelta(minutes=5)     # a credit reminder wants a full Codex read at most this old
ACTIVITY_SPAN = timedelta(minutes=15)      # the samples that tell whether Codex is in use
NO_TRAY_GRACE = timedelta(seconds=60)      # how long a host may take to show up before "no tray" is said
# The command, not the Extensions app, which Ubuntu doesn't install by default. It ends the text: no full stop to copy.
NO_TRAY = Notification("no-tray", "No tray found",
                       "Tokenoia can't show its tray item. To see it in the top bar, turn on Ubuntu AppIndicators "
                       "with this command, then log out and back in: gnome-extensions enable "
                       "ubuntu-appindicators@ubuntu.com")
EVENT_TTL = timedelta(hours=6)             # an event notification not shown by then is dropped
_NEVER = datetime.max.replace(tzinfo=UTC)  # the expiry of one that waits for something else to drop it


class Service:
    """Reads the providers, notifies, and delivers the reminders that fall due, one tick at a time.

    Reads (read_now) run one at a time per provider; each is stored, goes through the sentinel, and ends in state.json
    and the API's signals, except a failure held back for a second read (_hold_back). A read loop per provider runs
    from start() to close(), and the minute tick wakes it. Between reads, a tick publishes what changed without one,
    such as an offer added with the CLI (_publish_if_changed).
    claude, codex, redeemer and binaries are left out for a provider switched off in config, whatever is passed.
    binaries goes to ClaudeCopies, which scans with it at the first tick and then hourly; resolve_claude_binary() and
    warnings() ask it.

    Every notification passes the DeliveryGate: an event's as its read ends, retried while it isn't shown until
    EVENT_TTL after the event, or its window's reset, whichever comes first; at every tick, the due snoozes and
    reminders, then those about this machine alone (_local_notifications). Logs name notifications by key, with any
    credit id in it hashed (log_key).

    With shared, the shared folder's SharedSync, the service pulls at construction and after a resume, pushes at the
    end of every tick and, as a primary, beats every HEARTBEAT_EVERY. After each such pull, a primary's gate holds
    notifications for STARTUP_HOLD. Quiet hours and the times in the copy follow tz, or the system's zone when tz is
    None.

    Tokenoia's GNOME Shell extension shows the tray document (tray_view.tray_doc), which every tray refresh brings up
    to date and sends with TrayChanged when it changed, whatever tray_show is. With extension_watched, run_service
    watches the extension's bus name and reports it (set_extension_present), and the tray item waits for the first
    report. settings_path is the settings file that PrepareSettings makes.
    """

    def __init__(self, config: Config, store: Store, notifier: Notifier, clock: Clock,
                 tz: tzinfo | None = None, *, shared: SharedSync | None = None, claude: ClaudeProvider | None = None,
                 codex: CodexProvider | None = None, redeemer: Redeemer | None = None, api: DBusApi | None = None,
                 monotonic: Callable[[], float] = time.monotonic,
                 binaries: Callable[[], list[FoundBinary]] | None = None, state_json: Path | None = None,
                 machine_id: str = "", desktop: str = "",
                 presence_watch: Callable[[str, Callable[[], None]], int] | None = None,
                 presence_unwatch: Callable[[int], None] | None = None,
                 open_dashboard: Callable[[str | None], None] | None = None,
                 settings_path: Path | None = None, extension_watched: bool = False) -> None:
        self._config = config
        self._store = store
        self._clock = clock
        self._tz = tz
        self._shared = shared
        self._claude = claude if config.claude_enabled else None
        self._codex = codex if config.codex_enabled else None
        self._redeemer = redeemer if config.codex_enabled else None
        self.api = api   # assigned after construction by run_service, which registers the API on the service
        self._monotonic = monotonic
        self._state_json = state_json
        self._machine_id = machine_id
        self._desktop = desktop
        self._open_dashboard = open_dashboard
        self.tray: TrayItem | None = None   # assigned after construction by run_service, unless tray_show is "never"
        self._tray_timer: asyncio.TimerHandle | None = None   # the tray refresh due when the Refresh row's wait ends
        self._tray_doc = empty_tray_doc()   # the GNOME Shell extension's, as TrayChanged sent it last
        self._settings_path = settings_path
        # Whether the GNOME Shell extension runs: None until run_service's watch first answers, and the tray item waits
        # for that answer, so it never shows for a moment at login beside the extension's dials.
        self._extension: bool | None = None if extension_watched else False
        self._extension_seen = False   # the extension has run at some time in this run
        self._published: str | None = None   # the _between_reads of the last document published; None before one
        self._started_at: datetime | None = None
        # Without watch functions, a widget's claim lasts until it says false or lets it lapse.
        self._presence = WidgetPresence(presence_watch or (lambda sender, on_vanished: 0),
                                        presence_unwatch or (lambda watch_id: None),
                                        lambda active: self._refresh_tray(self._clock.now()))
        self._sentinel = Sentinel(config.thresholds)
        self._cadence = cadence_for(config)
        for note in cadence_notes(config):
            log.warning("%s", note)
        self._gate = DeliveryGate(config, store, notifier, tz, shared)
        self._last_beat: datetime | None = None
        self._last_tick: tuple[datetime, float] | None = None   # (wall time, monotonic time) at the last tick
        self._last_prune: datetime | None = None
        # Reads
        self._read_locks = {p: asyncio.Lock() for p in Provider}
        self._reading: dict[Provider, tuple[asyncio.Task, bool]] = {}   # the read in flight, and whether it is full
        self._read_end: dict[Provider, datetime] = {}   # when this run's latest read ended
        self._next_due: dict[Provider, datetime] = {}
        self._retry_pending: dict[Provider, datetime] = {}   # a held-back failure's second read: when it is due
        self._refresh_accepted: dict[Provider, datetime] = {}   # when refresh() last accepted one, in this run
        self._wake = {p: asyncio.Event() for p in Provider}
        self._backoff = {CLAUDE: self._claude_backoff(), CODEX: Backoff(self._cadence.codex_idle)}
        self._codex_full_wanted = True   # a full read at startup, and after a sign-in
        self._codex_account: Health | None = None
        self._account_checked_at: datetime | None = None
        self._forced_full: asyncio.Task | None = None   # the full read a credit reminder waits for
        self._forced_full_end: datetime | None = None
        self._copies = ClaudeCopies(binaries if config.claude_enabled else None, config.claude_binary, clock,
                                    self._spawn, lambda: self._publish_if_changed(self._clock.now()))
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
        self._started_at = self._clock.now()
        self._publish(self._clock.now())   # so that state.json follows this run's config from the start
        loop = asyncio.get_running_loop()
        if self._claude is not None:
            self._loops.append(loop.create_task(self._claude_loop()))
        if self._codex is not None:
            self._loops.append(loop.create_task(self._codex_loop()))

    def tick(self) -> list[Notification]:
        """Catch a resume, prune daily, scan for Claude Code copies hourly, deliver what is due, wake the read loops,
        push to the shared folder, let the widget claims that weren't renewed lapse, and publish what changed between
        reads, such as an offer added with the CLI (_publish_if_changed). Return the notifications sent in this tick."""
        now = self._clock.now()
        self._check_resume(now)
        if self._last_prune is not None and not timedelta(0) <= now - self._last_prune < PRUNE_EVERY:
            self._prune(now)
        self._copies.scan_if_due(now)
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
        self._presence.expire(self._monotonic())
        self._publish_if_changed(now)   # else it refreshes the tray item, whose tooltip countdowns move with the clock
        return sent

    async def read_now(self, provider: Provider, with_credit_details: bool = False) -> ProviderSnapshot:
        """Read provider now and return the snapshot as stored; a failure held back for a second read (_hold_back)
        comes back unstored, in whole seconds all the same.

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
        """Return the warnings of the state document: those about the Claude Code copies (ClaudeCopies.warnings)."""
        return self._copies.warnings()

    def resolve_claude_binary(self) -> FoundBinary | None:
        """Return the Claude Code copy the next helper runs (ClaudeCopies.resolve). ClaudeProvider calls it in a worker
        thread at every start."""
        return self._copies.resolve()

    # ApiHandlers (dbus_api)

    def get_snapshot(self) -> dict:
        return self._state_doc(self._clock.now())

    def get_history(self, provider: str, window_key: str, since: datetime) -> list[tuple[datetime, float]]:
        return self._store.history(Provider(provider), window_key, since)

    def refresh(self, provider: str) -> tuple[bool, int]:
        """Start a read now, a full one for Codex, unless one came too recently: then return (False, the seconds left),
        the wait that _refresh_wait gives. A switched-off provider answers (False, 0)."""
        p = Provider(provider)
        if self._reader(p) is None:
            return False, 0
        now = self._clock.now()
        if (wait := self._refresh_wait(p, now)) > timedelta(0):
            return False, math.ceil(wait.total_seconds())
        self._refresh_accepted[p] = now
        self._spawn(self._refresh(p))
        return True, 0

    def set_widget_active(self, sender: str, instance: str, active: bool) -> None:
        """Record that a panel widget shows the numbers, renewing its claim, or stopped, so the tray item steps aside
        (WidgetPresence)."""
        self._presence.set_active(sender, instance, active, self._monotonic())

    def get_tray(self) -> dict:
        return self._tray_doc

    def refresh_all(self) -> None:
        """The Refresh of the tray item and of the GNOME Shell extension: read every provider that is switched on, as
        the widget's refresh does. Then refresh both, so the Refresh row shows at once what the click changed, whether
        it was accepted or refused."""
        for p in Provider:
            if self._config.enabled(p):
                self.refresh(p)
        self._refresh_tray(self._clock.now())

    def prepare_settings(self) -> str:
        """The GNOME Shell extension's "Settings…": make the settings file from its template if it is missing, and
        return its file URI. The extension opens it, so the editor starts from GNOME Shell, which gives it the focus."""
        if self._settings_path is None:
            raise NotImplementedError("this service has no settings file")
        return ensure_settings(self._settings_path)

    def set_extension_present(self, present: bool) -> None:
        """Record whether the GNOME Shell extension runs, as run_service's watch of its bus name reports it. While it
        does, the tray item steps aside with tray_show "auto" (tray_view.status); once it has, "No tray found" isn't
        sent in this run. The first report also lets the tray item show at all, with extension_watched."""
        if present == self._extension:
            return
        self._extension = present
        self._extension_seen = self._extension_seen or present
        self._refresh_tray(self._clock.now())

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

        "snooze-1h" brings the reminder back in an hour. "default", a click on the notification itself, opens the
        dashboard through open_dashboard(token), when the service has one; a failure there is logged by type. token is
        the activation token the notification server sent along, or None.
        """
        if action_id == "snooze-1h":
            until = self._clock.now() + SNOOZE
            self._store.snooze(key, until)
            log.info("Snoozed %s until %s", log_key(key), to_iso(until))
        elif action_id == "default":
            if self._open_dashboard is not None:
                try:
                    self._open_dashboard(token)
                except Exception as e:
                    log.warning("Opening the dashboard failed (%s)", type(e).__name__)

    async def close(self) -> None:
        """Stop for shutdown: the tray refresh still to come and the read loops; then the API, unexported before its
        redeem calls are cancelled and answered; then every read and task in flight; then claude.close() and
        codex.close() together.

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
        """Read p and run the result through the flow, unless _hold_back holds it back. While closing, the snapshot is
        neither stored nor notified.

        refresh() counts the wait from the read's start, so the tray's Refresh row shows it from then: during the read,
        and after a failure held back, which publishes nothing."""
        started = self._clock.now()
        prev = self._store.latest_snapshot(p)
        prev_ok = self._store.latest_snapshot(p, healthy_only=True)
        self._store.set_meta(f"last_read_started:{p}", to_iso(started))
        self._refresh_tray(started)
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
        if self._hold_back(p, snapshot, full, prev):
            return snapshot_from_dict(snapshot_to_dict(snapshot))   # in whole seconds, as a stored read would be
        return self._take(p, snapshot, full, prev, prev_ok)

    def _take(self, p: Provider, snapshot: ProviderSnapshot, full: bool, prev: ProviderSnapshot | None,
              prev_ok: ProviderSnapshot | None, read: bool = True) -> ProviderSnapshot:
        """Store snapshot, observe it, notify its events, then write state.json and emit the signals.

        read is False for a rate-limits notification taken in place of a read: it touches neither the backoff nor the
        schedule. Either way, a failure held back for a second read is settled: once a healthy update is shown, the
        next failure is a first one again.
        """
        snapshot = snapshot_from_dict(snapshot_to_dict(snapshot))   # whole seconds, exactly as stored
        now = snapshot.taken_at
        delay = None
        self._retry_pending.pop(p, None)
        if read:
            if snapshot.health.ok:
                self._backoff[p].reset()
            else:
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
        if snapshot.health.ok:   # a problem's notification that waits is news no more
            self._gate.drop_held(f"source-problem:{p.value}:", "the problem is over")
        for event in events:
            if (n := event_notification(event, self._tz)) is not None:
                self._gate.deliver_event(n, now, _expiry(event, snapshot))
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

    def _hold_back(self, p: Provider, snapshot: ProviderSnapshot, full: bool, prev: ProviderSnapshot | None) -> bool:
        """Hold back a read that failed as unavailable while p shows no problem (prev, the latest stored snapshot, is
        healthy or missing): store and notify nothing, and read p again _refresh_gap(p) after it, in full if this read
        was. A failed read that ends before that second read is due, brought forward by another trigger, is held back
        too; the second read is taken as it comes. Return whether snapshot was held back.

        In daily use most such failures were one-offs: errors of Codex's own requests, and reads made before the
        network was back after a suspend. A lasting failure shows a gap later, and notifies at the stored read after.
        """
        if snapshot.health.ok or snapshot.health.code != "unavailable" or (prev is not None and not prev.health.ok):
            return False
        due = self._retry_pending.get(p)
        if due is not None and snapshot.taken_at >= due:
            return False   # the second read
        if due is None:
            gap = self._refresh_gap(p)
            due = self._retry_pending[p] = snapshot.taken_at + gap
            log.info("A %s read failed: reading again in %d min before showing it", p.display,
                     gap // timedelta(minutes=1))
        else:
            log.info("A %s read failed before its second read was due: held back as well", p.display)
        self._read_end[p] = snapshot.taken_at
        self._next_due[p] = due
        if p is CODEX and full:
            self._codex_full_wanted = True
        return True

    def _refresh_gap(self, p: Provider) -> timedelta:
        """The least time between a read of p and a manual refresh; a held-back failure's second read waits as long."""
        return manual_refresh_gap(self._config) if p is CLAUDE else CODEX_REFRESH_GAP

    def _refresh_wait(self, p: Provider, now: datetime) -> timedelta:
        """How long a manual refresh of p must still wait at now; timedelta(0) when it can start a read. It changes
        nothing, so refresh() and the tray's Refresh row (_tray_refresh_wait) can both ask it.

        Claude waits manual_refresh_gap after its last read started, and for the end of a rate-limit lockout (the
        retry_at of a rate-limited health); the error backoff doesn't hold a refresh back, so a read right after
        tokenoia login claude works. Codex waits CODEX_REFRESH_GAP after its last read started. A refresh accepted in
        this run counts as a read started then: its read starts a moment later, and the tray shows the wait at once.

        The problems that the next read doesn't solve by itself (no-binary, update-claude and update-codex) wait the
        gap alone, as every problem but a lockout does. So they never keep the Refresh row greyed out for longer, and
        once the user has installed or updated the binary, a click reads it again.
        """
        waits = [timedelta(0)]
        for started in (self._meta_time(f"last_read_started:{p}"), self._refresh_accepted.get(p)):
            if started is not None and started <= now:   # one in the future: the clock went back, which holds nothing
                waits.append(started + self._refresh_gap(p) - now)
        latest = self._store.latest_snapshot(p) if p is CLAUDE else None
        if latest is not None and latest.health.code == "rate-limited" and latest.health.retry_at is not None:
            waits.append(latest.health.retry_at - now)
        return max(waits)

    def _tray_refresh_wait(self, now: datetime) -> timedelta:
        """How long the tray's Refresh must wait before a click starts any read: the soonest _refresh_wait of the
        providers read here, or timedelta(0) when one of them can be refreshed now, or when none is read here."""
        return min((self._refresh_wait(p, now) for p in Provider if self._reader(p) is not None), default=timedelta(0))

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
        tick. Codex reads at once, Claude only when its read is due; a failure held back before the suspend is
        forgotten, so a failed read after it gets a second read of its own. With a shared folder, a pull, and a primary
        holds notifications for STARTUP_HOLD."""
        mono = self._monotonic()
        last, self._last_tick = self._last_tick, (now, mono)
        if last is None:
            return
        gained = (now - last[0]) - timedelta(seconds=mono - last[1])
        if gained < -RESUME_JUMP:
            # The clock went back, as when another system set the hardware clock to local time. The reads due keep
            # the time left to them: by the new clock they were due that much later, and would wait for it. The times
            # that _hold_back and _read_codex_soon compare with the clock move back too: when a held-back failure's
            # second read is due, and when each read ended.
            log.info("The clock went back %d min: the reads keep their pace", -gained // timedelta(minutes=1))
            for times in (self._next_due, self._retry_pending, self._read_end):
                for p, at in times.items():
                    times[p] = at + gained
            for event in self._wake.values():
                event.set()
            return
        if gained <= RESUME_JUMP:
            return
        log.info("The clock moved %d min further than the time that passed: reading again",
                 gained // timedelta(minutes=1))
        self._retry_pending.clear()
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
        """Retry the held event notifications, then deliver the due snoozes and reminders and the notifications about
        this machine alone, all through the gate. Return those sent."""
        gated, snoozing = self._gate.gates(now)
        quiet_until = self._gate.quiet_until(now)
        sent = self._gate.retry_held(now, quiet_until, gated)
        credits, offers = self._store.list_credits(), self._store.list_offers()
        credits, credits_wait = self._reminder_credits(credits, now, snoozing, gated, quiet_until)
        sent += self._gate.deliver_reminders(credits, offers, credits_wait, now, snoozing, gated, quiet_until)
        sent += self._gate.deliver_local(self._local_notifications(now), now, quiet_until)
        return sent

    def _local_notifications(self, now: datetime) -> list[Notification]:
        """Return the notifications about this machine alone, which the gate's deliver_local sends with shared=False:
        no other machine gates them, and their keys stay here. One is about older Claude Code copies, when there are
        some; another says that no tray is there to show the tray item, on GNOME after NO_TRAY_GRACE. It counts only
        while neither a tray nor Tokenoia's GNOME Shell extension has been there in this run: GNOME Shell switches
        extensions off while the screen is locked, so one that goes later is no sign of a missing extension."""
        found = []
        if (n := self._copies.old_copy_notification()) is not None:
            found.append(n)
        if (self.tray is not None and self._started_at is not None and not self.tray.host_seen()
                and not self._extension_seen and now - self._started_at >= NO_TRAY_GRACE
                and "GNOME" in self._desktop.split(":")):
            found.append(NO_TRAY)
        return found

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
        if self._codex is None or not self._gate.credit_reminder_goes_out(credits, now, snoozing, gated, quiet_until):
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

    async def _full_read_for_reminders(self) -> None:
        try:
            await self.read_now(CODEX, with_credit_details=True)
        finally:
            self._forced_full_end = self._clock.now()

    def _pull_and_hold(self) -> None:
        """Pull from the shared folder; on a primary, the gate then holds notifications for STARTUP_HOLD."""
        self._shared.pull()
        self._gate.hold_after_pull(self._clock.now())

    # The rest

    def _publish(self, now: datetime, doc: dict | None = None) -> None:
        """Write state.json, emit SnapshotChanged and update the tray item with doc, the state document at now (built
        here unless the caller has it), and keep its _between_reads, against which _publish_if_changed compares."""
        if doc is None:
            doc = self._state_doc(now)
        self._published = _between_reads(doc)
        if self._state_json is not None:
            try:
                write_state_json(self._state_json, doc)
            except OSError as e:
                log.warning("state.json can't be written: %s", e.strerror or type(e).__name__)
        if self.api is not None:
            self.api.emit_snapshot_changed(doc)
        self._refresh_tray(now, doc)

    def _publish_if_changed(self, now: datetime) -> None:
        """Publish when the parts of the state document that change between reads (_between_reads) differ from those
        published last, and otherwise refresh the tray item alone. The document is built once, for either.

        Ticks call it for what publishes nothing by itself: the offers that the CLI writes straight to the store, and
        those pulled from the shared folder. So does the end of a scan for Claude Code copies, whose warnings a tick
        may have published already. A document that can't be built, as with a store locked past its timeout, is
        logged by type, and the next tick tries again.
        """
        try:
            doc = self._state_doc(now)
        except Exception as e:
            log.warning("The state document can't be built (%s)", type(e).__name__)
            return
        if _between_reads(doc) != self._published:
            self._publish(now, doc)
        else:
            self._refresh_tray(now, doc)

    def _refresh_tray(self, now: datetime, doc: dict | None = None) -> None:
        """Show the view of the state document (built here unless the caller has it) in the GNOME Shell extension's
        tray document, sent with TrayChanged when it changed, and in the tray item, once the first report about the
        extension is in (set_extension_present). Both get the Refresh row for the wait at now, and are refreshed
        again when that wait ends (_refresh_tray_after)."""
        try:   # the tray is a view: its failure never reaches a read, the start, a tick or a D-Bus handler
            view = (doc or self._state_doc(now))["view"]
            if view is None:   # build_state logged why; the item and the extension keep what they showed
                return
            wait = self._tray_refresh_wait(now)
            refresh = refresh_row(wait)
            if (tray := tray_doc(view, now, refresh)) != self._tray_doc:
                self._tray_doc = tray
                if self.api is not None:
                    self.api.emit_tray_changed(tray)
            if self.tray is not None and self._extension is not None:
                self.tray.update(tray_content(view, self._presence.active, self._config.tray_show, refresh,
                                              extension=self._extension))
            self._refresh_tray_after(wait)
        except Exception as e:
            log.warning("The tray item can't be updated (%s)", type(e).__name__)

    def _refresh_tray_after(self, wait: timedelta) -> None:
        """Refresh the tray item once more when wait ends, so the Refresh row comes back then, not at the next tick, up
        to TICK_SECONDS later. It replaces the refresh still pending; no wait, or a service that is closing, sets none.

        The loop's timers run on monotonic time, which stops during a suspend: the tick after a resume shows the row
        as it is, and sets the timer again."""
        if self._tray_timer is not None:
            self._tray_timer.cancel()
            self._tray_timer = None
        if wait > timedelta(0) and not self._closing:
            self._tray_timer = asyncio.get_running_loop().call_later(wait.total_seconds(), self._tray_wait_over)

    def _tray_wait_over(self) -> None:
        self._tray_timer = None
        self._refresh_tray(self._clock.now())

    def _state_doc(self, now: datetime) -> dict:
        providers = [p for p in Provider if self._config.enabled(p)]
        latest = {p: self._store.latest_snapshot(p) for p in providers}
        last_good = {p: self._store.latest_snapshot(p, healthy_only=True)
                     for p, s in latest.items() if s is not None and not s.health.ok}
        return build_state(latest, self._store.list_credits(), self._store.list_offers(), self.warnings(),
                           self._config.role, now, providers=providers, last_good=last_good,
                           thresholds=self._config.thresholds, tz=self._tz)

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
        if self._tray_timer is not None:   # and no new one is set while closing (_refresh_tray_after)
            self._tray_timer.cancel()
            self._tray_timer = None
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


def _between_reads(doc: dict) -> str:
    """The parts of a state document that can change between reads, as JSON text to compare: the offers, which the
    CLI and the shared folder change; the warnings, which a scan for Claude Code copies changes; and each provider's
    last good reading, which the daily prune can drop once the provider has failed for a week. The rest changes only
    with a read, which publishes anyway, or with the clock: generated_at and the view's countdowns move at every tick,
    and must not publish every minute. Compared as text, since a NaN reading never equals itself as a float."""
    last_good = {p: section["last_good"] if section else None for p, section in doc["providers"].items()}
    return json.dumps([doc["offers"], doc["warnings"], last_good], sort_keys=True)


def _expiry(event: Event, snapshot: ProviderSnapshot) -> datetime:
    """EVENT_TTL after the event, or the reset of its window in the snapshot that raised it, whichever comes first. A
    scheduled reset counts from the reset itself, not from the read that found it, which may come days later. A
    problem's notification waits as long as the problem lasts: a healthy read drops it (Gate.drop_held)."""
    if event.kind == "source-problem":
        return _NEVER
    reset_at = event.detail.get("reset_at") if event.kind == "scheduled-reset" else None
    expires = (parse_iso(reset_at) if reset_at is not None else event.at) + EVENT_TTL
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


def with_service_path(env: Mapping[str, str]) -> dict[str, str]:
    """A copy of env whose PATH is the session's, with ~/.local/bin first and /usr/local/bin, /usr/bin and /bin last
    where they are missing.

    The unit leaves the session's PATH alone, so a folder the user added, such as nvm's, still reaches the service.
    ~/.local/bin, where the native Claude Code and the tokenoia command live, may be missing from it: until the next
    login after the folder was made, or when the session's login shell doesn't read ~/.profile, as zsh doesn't. It
    then goes first, where ~/.profile puts it: only the first claude on PATH counts, and an older one in
    /usr/local/bin, say, would hide the native Claude Code.
    """
    home = env.get("HOME") or str(Path.home())
    folders = [f for f in env.get("PATH", "").split(os.pathsep) if f]
    if (local := f"{home}/.local/bin") not in folders:
        folders.insert(0, local)
    folders += [f for f in ("/usr/local/bin", "/usr/bin", "/bin") if f not in folders]
    return {**env, "PATH": os.pathsep.join(folders)}


def run_service(env: Mapping[str, str] = os.environ) -> int:
    """Run the service until SIGTERM or SIGINT, and return the exit status.

    The status is 0 after a signal, 1 when another instance owns the bus name, and 2 when the config file is invalid.
    The config is read before the name is asked for, so an invalid one exits before systemd sees the service up; its
    error goes to one desktop notification, best effort, and to stderr. The log goes to stderr, which the systemd
    journal keeps. It names notifications by key, never by their text.
    """
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    return asyncio.run(_main(with_service_path(env)), loop_factory=lambda: GLibEventLoop(GLib.MainContext.default()))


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
    extension_watch: int | None = None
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
        presence_watch, presence_unwatch = _presence_watching(connection)
        notifier = DBusNotifier(connection, lambda key, action_id, token: service.on_action(key, action_id, token))
        # Notification clicks open the dashboard too, so the opener exists without a tray.
        opener = DashboardOpener(connection, env, notifier)
        service = Service(config, store, notifier, clock, shared=shared, claude=claude, codex=codex,
                          redeemer=redeemer, binaries=lambda: find_claude_binaries(Path.home(), env.get("PATH", "")),
                          state_json=state_json_path(env), machine_id=machine,
                          desktop=env.get("XDG_CURRENT_DESKTOP", ""), presence_watch=presence_watch,
                          presence_unwatch=presence_unwatch,
                          open_dashboard=lambda token: opener.open(token, explicit=False),
                          settings_path=config_path(env), extension_watched=True)
        service.api = DBusApi(connection, service)
        # Tokenoia's GNOME Shell extension owns its name while it runs. Gio answers from the main context, once the
        # loop runs, whether the name has an owner or not: the tray item waits for that first answer.
        extension_watch = Gio.bus_watch_name_on_connection(
            connection, SHELL_EXTENSION_NAME, Gio.BusNameWatcherFlags.NONE,
            lambda *_: service.set_extension_present(True), lambda *_: service.set_extension_present(False))
        if config.tray_show != "never":
            service.tray = TrayItem(connection, service.refresh_all,
                                    lambda token: open_settings(config_path(env), token),
                                    on_dashboard=lambda token: opener.open(token, explicit=True))
        if shared is not None:
            try:
                watch = _SharedWatch(config.shared_folder, shared.pull)
            except GLib.Error as e:
                log.warning("The shared folder can't be watched, so it is read only at startup: %s", e.message)
        switched_off = [p.display for p in Provider if not config.enabled(p)]
        log.info("Tokenoia %s started as %s%s%s%s", full_version(), config.role,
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
            if extension_watch is not None:
                Gio.bus_unwatch_name(extension_watch)
            if service is not None and service.tray is not None:
                service.tray.close()
            if watch is not None:
                watch.close()
            store.close()
    return 0


def _presence_watching(connection: Gio.DBusConnection) -> tuple[Callable[[str, Callable[[], None]], int],
                                                                Callable[[int], None]]:
    """The closures WidgetPresence watches bus names with. Gio calls the vanished callback from the main context,
    never inside the watch call, so the caller can store the id first. unwatch runs from within that callback, so it
    is deferred: unwatching inside GDBus's own dispatch isn't safe."""
    def watch(sender: str, on_vanished: Callable[[], None]) -> int:
        return Gio.bus_watch_name_on_connection(connection, sender, Gio.BusNameWatcherFlags.NONE, None,
                                                lambda *_: on_vanished())

    def unwatch(watch_id: int) -> None:
        def later() -> bool:
            Gio.bus_unwatch_name(watch_id)
            return False
        GLib.idle_add(later)

    return watch, unwatch


def _notify_start_failure(error: ConfigError) -> None:
    """Show why the service couldn't start, naming the config file and the key, in one desktop notification: best
    effort, so nothing when no session bus can be reached. A failed send is logged by the notifier.

    It goes without the desktop-entry hint: the service leaves the bus right after, and GNOME drops a known app's
    notifications as soon as their sender leaves."""
    try:
        connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error:
        return
    DBusNotifier(connection).send(Notification("start-failed", "Tokenoia couldn't start",
                                               f"{error}. Fix it, then run systemctl --user restart tokenoia."),
                                  desktop_entry=False)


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
