"""The headless Claude Code helper: one claude -p child in stream-json mode, spoken to over its stdin and stdout.

The protocol follows the Phase 0 recordings of claude 2.1.332 (tests/fixtures/claude/) and the Task 11 rulings:
- initialize first. Its reply carries the account block and the commands and agents that loaded;
- get_usage reads the usage (DEFAULT_CAPABILITIES). /usage runs only while the capabilities file says usage_command is
  true, with get_usage as its fallback. Its report is the usage_report key of the synthetic assistant line whose
  local_command_run.command is "usage", followed by the turn's result line;
- the system/init line arrives only with the first user message, so a get_usage-only helper never sees one. Isolation
  is judged by what loaded: the initialize reply's commands and agents, the init line whenever it arrives, and hook
  lines. The init line's plugins list alone never fails it, since it lists plugins that don't load under --safe-mode.

Logs carry spawns, request kinds, health codes and exception types only: never a protocol line, the initialize reply,
an account value, a plan or the child's stderr.
"""
import asyncio
import collections
import contextlib
import fcntl
import itertools
import json
import logging
import os
import re
import signal
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path

from tokenoia.model import Health, Provider, ProviderSnapshot
from tokenoia.paths import claude_probe_dir
from tokenoia.providers.binaries import child_env
from tokenoia.providers.claude_parse import account_from_initialize, parse_get_usage, parse_usage_report
from tokenoia.providers.spawn import ShieldedSpawn
from tokenoia.timeutil import Clock, format_local

log = logging.getLogger(__name__)

CLAUDE_FLAGS = ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                "--no-session-persistence", "--safe-mode"]
# For a build that rejects --safe-mode: no MCP servers and no hooks, set by flags instead.
ISOLATION_FALLBACK_FLAGS = [flag for flag in CLAUDE_FLAGS if flag != "--safe-mode"] + [
    "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--settings", '{"disableAllHooks":true}']
# Ruling (Phase 0): get_usage first. It costs a third of /usage's CPU and carries a fetched-at field.
DEFAULT_CAPABILITIES = {"usage_command": False}

# Read at call time, so tests can shorten them.
STOP_TIMEOUT = 30.0              # seconds stop() waits by default for the child to exit once its stdin is closed
# At service shutdown (ClaudeProvider.close): Ubuntu gives the user manager 5 s to stop at logout and shutdown
# (user@.service.d/timeout.conf), then kills what is left, so stop() and terminate() wait 3.5 s at most together.
SHUTDOWN_STOP_TIMEOUT = 2.0      # seconds stop() waits at shutdown
TERM_TIMEOUT = 1.5               # seconds terminate(), used only at shutdown, waits after SIGTERM
START_TIMEOUT = 30.0             # seconds start() waits for the initialize reply (Phase 0: 0.8 to 1.5 s)
STREAM_LIMIT = 4 * 1024 * 1024   # bytes: a longer line from the child is dropped

LOCK_FILE = "claude-helper.lock"
CAPABILITIES_FILE = "claude-capabilities.json"

ISOLATION_FAILED = Health(False, "unavailable", "Claude Code loaded your plugins or MCP servers for the background "
                                                "check, so Tokenoia stopped using it.")
_NO_ANSWER = Health(False, "unavailable", "Claude Code didn't answer the usage check. Tokenoia will keep retrying; "
                                          "run tokenoia status for details.")
_SIGN_IN = Health(False, "sign-in-claude", "Sign in to Claude Code: run tokenoia login claude.")
_BLOCKED = Health(False, "unavailable", "Claude blocked the request (HTTP 403: region or network).")
_UNAVAILABLE = Health(False, "unavailable", "Claude usage is unavailable right now. Tokenoia will keep retrying; "
                                            "run tokenoia status for details.")

_LOCKOUT = re.compile(r"rate limited until (\d{1,2}):(\d{2})\s*([ap]m)?", re.IGNORECASE)
_LOCKOUT_HORIZON = timedelta(hours=2)   # a lockout time further away than this counts as unknown
_RETRY_DELAY = timedelta(minutes=60)    # the wait after a rate limit whose end is unknown
_USAGE_COMMAND = {"type": "user", "message": {"role": "user", "content": "/usage"}}
_STDERR_LINES = 200
_STDERR_LINE_BYTES = 1024   # of each stderr line kept, so the ring buffer stays small


def parse_lockout(text: str, now: datetime, tz: tzinfo | None = None) -> datetime | None:
    """Return when the "rate limited until H:MM" lockout in text ends, in UTC, or None when text names none.

    That is the next time after now that a clock in tz (the system's zone when None) shows H:MM, read as a 12-hour
    time when am or pm follows. When it is more than 2 h away, or isn't a time of day (13:30pm, 25:00), the result is
    now + 60 min instead.
    """
    match = _LOCKOUT.search(text)
    if match is None:
        return None
    now = now.astimezone(UTC)
    fallback = now + _RETRY_DELAY
    hour, minute, meridiem = int(match[1]), int(match[2]), (match[3] or "").lower()
    if meridiem:
        if not 1 <= hour <= 12:
            return fallback
        hour = hour % 12 + (12 if meridiem == "pm" else 0)
    if hour > 23 or minute > 59:
        return fallback
    until = _next_wall_time(now, hour, minute, tz)
    return until if timedelta(0) < until - now <= _LOCKOUT_HORIZON else fallback


def classify_claude_error(text: str, now: datetime, tz: tzinfo | None = None) -> Health:
    """Return the health that an error text from Claude Code stands for. The first matching rule wins:

    a lockout ("rate limited until 3:14am"); a rate limit (429, "rate limit" or "too many requests", ignoring case),
    retried 60 min after now; a sign-in problem (401 or /login); a block (403); anything else.
    """
    return _recognised_error(text, now, tz) or _UNAVAILABLE


@dataclass(frozen=True)
class Capabilities:
    """What the capabilities file in state says, with the defaults filled in."""
    usage_command: bool                         # /usage first (get_usage as its fallback), or get_usage only
    isolation_ok: bool                          # false once Claude Code loaded plugins, MCP servers or hooks
    isolation_version: tuple[int, ...] | None   # the Claude Code version that failed isolation, when recorded


def read_capabilities(state: Path) -> Capabilities:
    """Return what the capabilities file in state says.

    A missing key (or file), or one of the wrong type, means DEFAULT_CAPABILITIES["usage_command"], an isolation_ok of
    true and no isolation_version.
    """
    data = _load_json_object(state / CAPABILITIES_FILE)
    usage_command, isolation_ok, version = (data.get(key) for key in ("usage_command", "isolation_ok",
                                                                       "isolation_version"))
    valid_version = isinstance(version, list) and all(type(part) is int for part in version)
    return Capabilities(
        usage_command=usage_command if isinstance(usage_command, bool) else DEFAULT_CAPABILITIES["usage_command"],
        isolation_ok=isolation_ok if isinstance(isolation_ok, bool) else True,
        isolation_version=tuple(version) if valid_version else None)


def write_capabilities(state: Path, **changes: object) -> None:
    """Merge changes into the capabilities file in state, keeping its other keys; a change to None removes its key.

    The file is replaced whole. One that can't be written is logged and left as it was.
    """
    path = state / CAPABILITIES_FILE
    data = _load_json_object(path)
    for key, value in changes.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(json.dumps(data, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    except OSError as e:
        log.warning("The Claude capabilities file can't be written (%s)", type(e).__name__)


def unhealthy_snapshot(health: Health, taken_at: datetime) -> ProviderSnapshot:
    """A snapshot no parser built: only the provider, taken_at and health. The service keeps the last good
    data_as_of."""
    return ProviderSnapshot(provider=Provider.CLAUDE, taken_at=taken_at, data_as_of=None, account=None, plan=None,
                            windows=(), credits=None, credits_available=None, extra={}, health=health, source="none")


class HelperBusy(Exception):
    """Another Claude Code helper holds the lock: its child hasn't exited yet."""


class HelperFailed(Exception):
    """The helper's child was spawned but can't be used, and health says why. Its stdin is closed, so it exits on its
    own; stop() waits for that."""

    def __init__(self, health: Health) -> None:
        super().__init__(health.code)
        self.health = health


def _exited_at_once(status: int | None) -> Health:
    """The health of a child that exited before it answered initialize, with its exit status. 127 is env's, or the
    shell's, for a program not found: npm's copy needs node."""
    why = f"status {status}: a program it needs, such as node, wasn't found" if status == 127 else f"status {status}"
    return Health(False, "unavailable", f"Claude Code exited as soon as it started ({why}). Tokenoia will keep "
                                        "retrying; run tokenoia status for details.")


class _ExitedAtStart(Exception):
    """The child exited before it answered initialize."""


@dataclass
class _UsageTurn:
    """A /usage turn in progress. It ends at its result line."""
    result: asyncio.Future      # the result line, or None when the child's output ended first
    report_seen: bool = False   # whether the synthetic usage line carried a usage_report key
    report: object = None       # that key's value
    model_turn: bool = False    # whether a real model turn ran


class ClaudeHelper:
    """One headless claude child, started at most once, and the usage reads made through it, one at a time.

    The child runs in the probe folder (paths.claude_probe_dir), with child_env(env) and a session of its own. From its
    spawn until it has exited, the helper holds an exclusive flock on state/claude-helper.lock, so no two helpers run
    at once, in this process or another. The usage method follows the capabilities file in state, read at each read.
    stop() never signals the child; terminate() sends SIGTERM and is for service shutdown only. Nothing here sends
    SIGKILL.
    """

    def __init__(self, binary: Path, state: Path, env: Mapping[str, str], clock: Clock, tz: tzinfo | None = None,
                 usage_timeout: float = 60.0) -> None:
        self._binary = Path(binary)
        self._state = Path(state)
        self._env = env
        self._clock = clock
        self._tz = tz
        self._usage_timeout = usage_timeout
        self._proc: asyncio.subprocess.Process | None = None
        self._spawning: ShieldedSpawn | None = None   # the latest spawn, which a cancelled start() leaves running
        self._readers: list[asyncio.Task] = []
        self._reaper: asyncio.Task | None = None   # releases the lock once the child has exited
        self._lock_fd: int | None = None
        self._stdin_closed = False
        self._stdout_ended = False
        # Private and never logged, because it can carry account data; only the --safe-mode check reads it.
        self._stderr: collections.deque[bytes] = collections.deque(maxlen=_STDERR_LINES)
        self._ids = itertools.count(1)
        self._pending: dict[str, asyncio.Future] = {}   # request_id -> the future its control_response completes
        self._turn: _UsageTurn | None = None
        self._read_lock = asyncio.Lock()
        self._account: str | None = None
        self._plan: str | None = None   # one plan string for both routes: get_usage's latest, else initialize's
        self._signed_in = False
        # Why the child can't be used any more: no answer, or plugins or MCP servers loaded (which stays the reason).
        self._broken: Health | None = None

    @property
    def returncode(self) -> int | None:
        """The child's exit status, or None while it runs (and before start())."""
        return None if self._proc is None else self._proc.returncode

    @property
    def running(self) -> bool:
        """Whether a child is being spawned, or was spawned and hasn't been seen to exit, its output read to the end.
        Until then the helper holds the lock."""
        return self._spawn_pending() or (self._reaper is not None and not self._reaper.done())

    async def start(self) -> tuple[str | None, str | None]:
        """Spawn the child, send initialize and return (account key, plan) from its reply.

        Raises HelperBusy when another helper holds the lock, and OSError when the spawn fails: no child runs then.
        Raises HelperFailed when the reply doesn't come within START_TIMEOUT seconds, is an error, or shows that
        plugins or MCP servers loaded (which is written to the capabilities file). A child that exits at once with an
        unknown-option error naming --safe-mode is spawned again, once, with ISOLATION_FALLBACK_FLAGS. A cancel during
        a spawn leaves the spawn running: its child is adopted all the same, its stdin closed.
        """
        if self._proc is not None or self._spawn_pending():
            raise RuntimeError("this Claude helper was already started")
        try:
            await self._spawn(CLAUDE_FLAGS)
            try:
                return await self._initialize()
            except _ExitedAtStart:
                if not self._rejected_safe_mode():
                    raise self._failed(_exited_at_once(self.returncode)) from None
            log.debug("Claude Code rejected --safe-mode: starting it again with the isolation flags")
            await self._spawn(ISOLATION_FALLBACK_FLAGS)
            try:
                return await self._initialize()
            except _ExitedAtStart:
                raise self._failed(_exited_at_once(self.returncode)) from None
        except BaseException:
            self._close_stdin()   # the child exits on its own, and the lock is released once it has
            raise

    async def read_usage(self) -> ProviderSnapshot:
        """Read the usage, starting the child first when it hasn't been started (HelperBusy and OSError pass through).

        Every outcome is a snapshot. No answer within usage_timeout seconds, or a child that has exited, gives the
        "didn't answer" health, and the helper is broken from then on: every later read returns that health.
        """
        async with self._read_lock:
            if self._proc is None:
                try:
                    await self.start()
                except HelperFailed as e:
                    return self._unhealthy(e.health)
            if self._broken is not None:
                return self._unhealthy(self._broken)
            if not self._signed_in:
                log.debug("Claude Code isn't signed in")
                return self._unhealthy(_SIGN_IN)
            if read_capabilities(self._state).usage_command:
                snapshot = await self._read_with_command()
            else:
                snapshot = await self._read_with_get_usage()
            if self._broken is ISOLATION_FAILED:   # an init or hook line during the read
                snapshot = self._unhealthy(ISOLATION_FAILED)
            log.debug("Claude usage read: %s", snapshot.health.code)
            return snapshot

    async def stop(self, timeout: float | None = None) -> bool:
        """Close the child's stdin and wait up to timeout seconds (None: STOP_TIMEOUT, read now) for it to exit, after
        the spawn, if one is in progress.

        Return True once it has exited, and when none was started. It never signals the child: one that still runs is
        left running, and keeps the lock until it exits.
        """
        if self._spawning is not None:
            await self._spawning.wait()
        if self._proc is None:
            return True
        self._close_stdin()
        await asyncio.wait([self._reaper], timeout=STOP_TIMEOUT if timeout is None else timeout)
        return self._proc.returncode is not None

    async def terminate(self) -> None:
        """Send the child SIGTERM, then wait up to TERM_TIMEOUT seconds (read now) for it to exit.

        Only ClaudeProvider.close() calls it, at service shutdown and after stop(). A child that has already exited
        gets no signal. It never sends SIGKILL: a child that outlives the wait is left running, with a warning, and
        keeps the lock until it exits.
        """
        if self._proc is None or self._proc.returncode is not None:
            return
        log.debug("Sending SIGTERM to Claude Code")
        # Not Popen.send_signal, which polls first and so can reap an exited child behind the child watcher's back.
        # The watcher hasn't seen this one exit (returncode is None), so its pid is still its own.
        with contextlib.suppress(ProcessLookupError):
            os.kill(self._proc.pid, signal.SIGTERM)
        await asyncio.wait([self._reaper], timeout=TERM_TIMEOUT)
        if self._proc.returncode is None:
            log.warning("Claude Code still runs %g s after SIGTERM", TERM_TIMEOUT)

    async def _spawn(self, flags: list[str]) -> None:
        """Take the lock, then spawn the child with flags and start reading its output.

        Raises HelperBusy when the lock is taken, and OSError when the spawn fails, after releasing the lock. A cancel
        leaves the spawn running, and keeps the lock: the reaper of the child it adopts releases it, and a spawn that
        fails does.
        """
        self._acquire_lock()
        try:
            probe = claude_probe_dir(self._env)
            probe.mkdir(parents=True, exist_ok=True)
            pipe = asyncio.subprocess.PIPE
            # A session of its own, so a Ctrl+C in the terminal running the service doesn't reach the child.
            self._spawning = ShieldedSpawn(
                [str(self._binary), *flags], adopt=lambda proc: self._adopt(proc, flags),
                abandon=lambda _: self._close_stdin(), failed=self._release_lock, stdin=pipe, stdout=pipe,
                stderr=pipe, cwd=probe, env=child_env(self._env, self._binary), start_new_session=True,
                limit=STREAM_LIMIT)
        except BaseException:   # nothing was spawned
            self._release_lock()
            raise
        await self._spawning.result()

    def _adopt(self, proc: asyncio.subprocess.Process, flags: list[str]) -> None:
        """Take on the child that the spawn returned: read its output, and release the lock once it has exited."""
        log.debug("Started Claude Code%s", "" if flags is CLAUDE_FLAGS else " with the isolation fallback flags")
        # A respawn comes only after the earlier child's reaper, and so its readers, finished: nothing of it is left.
        self._proc, self._stdin_closed, self._stdout_ended = proc, False, False
        self._stderr = collections.deque(maxlen=_STDERR_LINES)
        self._readers = [asyncio.create_task(self._read_stdout(proc)),
                         asyncio.create_task(self._drain_stderr(proc, self._stderr))]
        self._reaper = asyncio.create_task(self._reap(proc, self._readers))

    async def _initialize(self) -> tuple[str | None, str | None]:
        """Send initialize and take in its reply. Raises _ExitedAtStart when the child exits before answering, and
        HelperFailed as start() says."""
        try:
            response = await self._request("init", {"subtype": "initialize", "hooks": None}, START_TIMEOUT)
        except TimeoutError:
            log.debug("Claude initialize got no answer")
            raise self._failed(_NO_ANSWER) from None
        except ConnectionError:   # the child exited, or is exiting, before it answered
            if await self._exited(START_TIMEOUT):
                raise _ExitedAtStart from None
            raise self._failed(_NO_ANSWER) from None
        if self._broken is ISOLATION_FAILED:   # a hook line came first
            raise self._failed(ISOLATION_FAILED)
        if (error := _error_text(response)) is not None:
            health = classify_claude_error(error, self._clock.now(), self._tz)
            log.debug("Claude initialize answered an error: %s", health.code)
            raise self._failed(health)
        inner = response.get("response")
        try:
            leaks = _initialize_leaks(inner)
            account, plan = account_from_initialize(inner)
            signed_in = _signed_in(inner)
        except Exception as e:   # a reply not shaped as recorded
            log.warning("Claude initialize returned an unexpected response (%s)", type(e).__name__)
            raise self._failed(_UNAVAILABLE) from None
        if leaks:
            self._isolation_failed()
            raise self._failed(ISOLATION_FAILED)
        log.debug("Claude initialize answered")
        self._account, self._plan, self._signed_in = account, plan, signed_in
        return account, plan

    async def _read_with_get_usage(self) -> ProviderSnapshot:
        log.debug("Asking Claude Code for usage: get_usage")
        try:
            response = await self._request("usage", {"subtype": "get_usage", "skip_behaviors": True},
                                           self._usage_timeout)
        except (TimeoutError, ConnectionError) as e:
            return self._no_answer("get_usage", e)
        taken_at = self._clock.now()
        if (error := _error_text(response)) is not None:
            health = classify_claude_error(error, taken_at, self._tz)
            log.debug("Claude get_usage answered an error: %s", health.code)
            return self._unhealthy(health, taken_at)
        try:
            snapshot = parse_get_usage(response.get("response"), self._account, taken_at)
        except Exception as e:   # a reply not shaped as recorded
            return self._unexpected("get_usage", e, taken_at)
        if isinstance(snapshot.plan, str) and snapshot.plan:
            self._plan = snapshot.plan
        return snapshot

    async def _read_with_command(self) -> ProviderSnapshot:
        log.debug("Asking Claude Code for usage: /usage")
        turn = _UsageTurn(asyncio.get_running_loop().create_future())
        self._turn = turn
        try:
            async with asyncio.timeout(self._usage_timeout):
                await self._write(_USAGE_COMMAND)
                result = await turn.result
            if result is None:
                raise ConnectionError("Claude Code's output ended before the /usage turn did")
        except (TimeoutError, ConnectionError) as e:
            return self._no_answer("/usage", e)
        except BaseException:   # cancelled: a late result line could pass for the next turn's
            self._break(_NO_ANSWER)
            raise
        finally:
            self._turn = None
            if turn.model_turn:
                log.info("Claude Code ran a model turn for /usage: usage reads use get_usage from now on")
                write_capabilities(self._state, usage_command=False)
        taken_at = self._clock.now()
        if turn.report is not None:
            try:
                return parse_usage_report(turn.report, self._account, self._plan, taken_at)
            except Exception as e:   # a report not shaped as recorded
                return self._unexpected("/usage", e, taken_at)
        text = _result_text(result)
        # A null report or an error result is an error. A model's reply is no error text, however it reads.
        if turn.report_seen or result.get("is_error") is True or (
                not turn.model_turn and _recognised_error(text, taken_at, self._tz) is not None):
            health = classify_claude_error(text, taken_at, self._tz)
            log.debug("Claude /usage reported an error: %s", health.code)
            return self._unhealthy(health, taken_at)
        log.debug("Claude /usage gave no usage report")   # the command is unsupported
        return await self._read_with_get_usage()

    async def _request(self, kind: str, request: dict, timeout: float) -> dict:
        """Send a control request and return the response object of its control_response.

        No answer within timeout seconds raises TimeoutError, and a late answer is then dropped. A failed write, or
        output that ends first, raises ConnectionError.
        """
        request_id = f"{kind}-{next(self._ids)}"
        answer = asyncio.get_running_loop().create_future()
        self._pending[request_id] = answer
        try:
            async with asyncio.timeout(timeout):
                await self._write({"type": "control_request", "request_id": request_id, "request": request})
                response = await answer
        finally:
            del self._pending[request_id]   # from now on an answer to request_id is dropped
        if response is None:
            raise ConnectionError("Claude Code's output ended before it answered")
        return response

    async def _write(self, message: dict) -> None:
        if self._stdout_ended or self._stdin_closed:
            raise ConnectionError("Claude Code has exited, or is being stopped")
        self._proc.stdin.write(json.dumps(message, separators=(",", ":")).encode() + b"\n")
        await self._proc.stdin.drain()   # a dead child raises BrokenPipeError or ConnectionResetError here

    async def _exited(self, timeout: float) -> bool:
        """Wait up to timeout seconds for the child to exit and its output to be read. Return whether it was."""
        await asyncio.wait([self._reaper], timeout=timeout)
        return self._reaper.done()

    def _spawn_pending(self) -> bool:
        return self._spawning is not None and self._spawning.pending

    def _rejected_safe_mode(self) -> bool:
        text = b"".join(self._stderr).decode("utf-8", "replace")
        return "unknown option" in text and "--safe-mode" in text

    def _dispatch(self, raw: bytes) -> None:
        """Route one line from the child. Lines that aren't JSON objects, and types the helper doesn't use, are
        ignored."""
        try:
            line = json.loads(raw)
        except (ValueError, RecursionError):   # not JSON, or not UTF-8
            return
        if not isinstance(line, dict):
            return
        kind = line.get("type")
        if kind == "control_response":
            response = line.get("response")
            request_id = response.get("request_id") if isinstance(response, dict) else None
            answer = self._pending.get(request_id) if isinstance(request_id, str) else None
            if answer is not None and not answer.done():
                answer.set_result(response)
        elif kind == "system":
            subtype = line.get("subtype")
            if (isinstance(subtype, str) and subtype.startswith("hook")) or (
                    subtype == "init" and _init_line_leaks(line)):
                self._isolation_failed()
        elif kind == "assistant" and self._turn is not None:
            run = line.get("local_command_run")
            if isinstance(run, dict) and run.get("command") == "usage":
                self._turn.report_seen, self._turn.report = "usage_report" in line, line.get("usage_report")
            elif _is_model_turn(line):
                self._turn.model_turn = True
        elif kind == "result" and self._turn is not None and not self._turn.result.done():
            self._turn.result.set_result(line)

    def _isolation_failed(self) -> None:
        """Plugins, MCP servers or hooks loaded: record that, and stop the child by closing its stdin."""
        if self._broken is ISOLATION_FAILED:
            return
        self._broken = ISOLATION_FAILED
        log.warning("Claude Code loaded plugins, MCP servers or hooks for the usage check, so Tokenoia stopped it")
        write_capabilities(self._state, isolation_ok=False)
        self._close_stdin()

    def _break(self, health: Health) -> None:
        if self._broken is not ISOLATION_FAILED:
            self._broken = health

    def _failed(self, health: Health) -> HelperFailed:
        """Mark the helper broken, close the child's stdin, and return the HelperFailed to raise."""
        self._break(health)
        self._close_stdin()
        return HelperFailed(self._broken)

    def _no_answer(self, kind: str, err: Exception) -> ProviderSnapshot:
        log.debug("Claude %s got no answer (%s)", kind, type(err).__name__)
        self._break(_NO_ANSWER)
        return self._unhealthy(_NO_ANSWER)

    def _unexpected(self, kind: str, err: Exception, taken_at: datetime) -> ProviderSnapshot:
        log.warning("Claude %s returned an unexpected response (%s)", kind, type(err).__name__)
        return self._unhealthy(_UNAVAILABLE, taken_at)

    def _unhealthy(self, health: Health, taken_at: datetime | None = None) -> ProviderSnapshot:
        return unhealthy_snapshot(health, taken_at or self._clock.now())

    def _close_stdin(self) -> None:
        if self._proc is not None and not self._stdin_closed:
            self._stdin_closed = True
            self._proc.stdin.close()

    def _acquire_lock(self) -> None:
        self._state.mkdir(mode=0o700, parents=True, exist_ok=True)   # the state folder, private
        fd = os.open(self._state / LOCK_FILE, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise HelperBusy("another Claude Code helper is running") from None
        except BaseException:
            os.close(fd)
            raise
        self._lock_fd = fd

    def _release_lock(self) -> None:
        if self._lock_fd is not None:
            fd, self._lock_fd = self._lock_fd, None
            os.close(fd)   # closing the descriptor releases the flock

    async def _reap(self, proc: asyncio.subprocess.Process, readers: list[asyncio.Task]) -> None:
        """Release the lock once the child has exited and its output has been read to the end."""
        try:
            await proc.wait()
            await asyncio.wait(readers)
        finally:
            self._release_lock()

    async def _read_stdout(self, proc: asyncio.subprocess.Process) -> None:
        try:
            await _pump(proc.stdout, self._dispatch, "output")
        finally:
            self._stdout_ended = True
            # None stands for "the output ended first".
            for answer in self._pending.values():
                if not answer.done():
                    answer.set_result(None)
            if self._turn is not None and not self._turn.result.done():
                self._turn.result.set_result(None)

    @staticmethod
    async def _drain_stderr(proc: asyncio.subprocess.Process, ring: collections.deque[bytes]) -> None:
        await _pump(proc.stderr, lambda line: ring.append(line[:_STDERR_LINE_BYTES]), "stderr")


async def _pump(stream: asyncio.StreamReader, handle: Callable[[bytes], None], name: str) -> None:
    """Pass each line of stream to handle until it ends. A line longer than the stream's limit is dropped whole."""
    dropping = False   # inside an over-long line: skip up to its newline
    while True:
        try:
            line = await stream.readuntil(b"\n")
        except asyncio.IncompleteReadError as e:   # the end; partial is a last line without a newline
            if e.partial and not dropping:
                handle(e.partial)
            return
        except asyncio.LimitOverrunError as e:
            if not dropping:
                log.warning("Dropped an over-long line from Claude Code's %s", name)
            await stream.readexactly(e.consumed)   # what is buffered; the rest of the line ends at the next newline
            dropping = True
            continue
        except OSError as e:   # the pipe failed, which ends it too
            log.debug("Reading Claude Code's %s failed (%s)", name, type(e).__name__)
            return
        if dropping:
            dropping = False
        else:
            handle(line)


def _recognised_error(text: str, now: datetime, tz: tzinfo | None) -> Health | None:
    """The health of classify_claude_error's first matching rule, or None when only its last rule (anything else)
    applies."""
    now = now.astimezone(UTC)
    if _LOCKOUT.search(text):
        until = parse_lockout(text, now, tz)
        return Health(False, "rate-limited", f"Claude limits can't be read until {format_local(until, tz)}.", until)
    lowered = text.lower()
    if "429" in text or "rate limit" in lowered or "too many requests" in lowered:
        retry = now + _RETRY_DELAY
        return Health(False, "rate-limited",
                      f"Claude is limiting usage checks. Tokenoia will try again at {format_local(retry, tz)}.", retry)
    if "401" in text or "/login" in lowered:
        return _SIGN_IN
    if "403" in text:
        return _BLOCKED
    return None


def _next_wall_time(now: datetime, hour: int, minute: int, tz: tzinfo | None) -> datetime:
    """The first moment after now when a clock in tz (the system's zone when None) shows hour:minute, in UTC."""
    if tz is None:
        time.tzset()   # as format_local does, so a long-running process follows a zone change
        wall_now = now.astimezone().replace(tzinfo=None)
    else:
        wall_now = now.astimezone(tz).replace(tzinfo=None)
    wall = wall_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if wall <= wall_now:
        wall += timedelta(days=1)
    # The astimezone() of a naive datetime reads it in the system's zone.
    return (wall if tz is None else wall.replace(tzinfo=tz)).astimezone(UTC)


def _initialize_leaks(inner: dict) -> bool:
    """Whether the initialize reply lists a command or agent that isn't a built-in: builtin false, or a
    plugin-namespaced name (one with a colon)."""
    entries = _entries(inner.get("commands")) + _entries(inner.get("agents"))
    return any((isinstance(e, dict) and e.get("builtin") is False) or ":" in _name(e) for e in entries)


def _init_line_leaks(line: dict) -> bool:
    """Whether a system/init line lists an MCP server, or a plugin-namespaced skill, slash command or agent.

    Its plugins list alone never counts: under --safe-mode it lists 17 or 18 plugins that don't load (Phase 0).
    """
    if line.get("mcp_servers"):
        return True
    return any(":" in _name(e) for field in ("skills", "slash_commands", "agents") for e in _entries(line.get(field)))


def _signed_in(inner: dict) -> bool:
    """Whether the initialize reply's account block shows a sign-in: a subscriptionType or an email (Phase 0: without
    a sign-in it holds only tokenSource and apiProvider)."""
    block = inner.get("account")
    return isinstance(block, dict) and bool(block.get("subscriptionType") or block.get("email"))


def _is_model_turn(line: dict) -> bool:
    """Whether an assistant line is a real model turn: a model other than "<synthetic>", or token counts that aren't
    all zero."""
    message = line.get("message") if isinstance(line.get("message"), dict) else {}
    if message.get("model") != "<synthetic>":
        return True
    usage = message.get("usage") if isinstance(message.get("usage"), dict) else {}
    return any(key.endswith("_tokens") and isinstance(value, (int, float)) and value != 0
               for key, value in usage.items())


def _error_text(response: dict) -> str | None:
    """The text of an error answer to a control request (subtype "error"), or None for any other answer."""
    if response.get("subtype") != "error":
        return None
    error = response.get("error")
    return error if isinstance(error, str) else ""


def _result_text(result: dict) -> str:
    """A result line's text: its result, and the error texts it lists."""
    return "\n".join(part for part in [result.get("result"), *_entries(result.get("errors"))] if isinstance(part, str))


def _entries(value: object) -> list:
    return value if isinstance(value, list) else []


def _name(entry: object) -> str:
    """The name of a command, agent or skill entry: the entry itself when it is a string, else its "name"."""
    name = entry.get("name") if isinstance(entry, dict) else entry
    return name if isinstance(name, str) else ""


def _load_json_object(path: Path) -> dict:
    """The JSON object in path, or an empty one when the file is missing, can't be read, or holds anything else."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}
