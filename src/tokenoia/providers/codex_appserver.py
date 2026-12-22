"""The JSON-RPC client for the Codex app-server: one codex app-server child, spoken to over its stdin and stdout.

The protocol is JSON-RPC without the "jsonrpc" key, one JSON object per line in each direction. Logs carry method names,
error codes and sanitized texts only: never a protocol line, a result or the child's stderr, which can all carry account
data.
"""
import asyncio
import collections
import contextlib
import itertools
import json
import logging
import os
import re
import signal
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path

from tokenoia.providers.binaries import child_env
from tokenoia.providers.spawn import ShieldedSpawn

log = logging.getLogger(__name__)

ALLOWED_METHODS = frozenset({"initialize", "account/read", "account/rateLimits/read",
                             "account/rateLimitResetCredit/consume", "account/usage/read"})

# Read at call time, so tests can shorten them.
START_TIMEOUT = 15.0             # seconds start() waits for the initialize result
STOP_TIMEOUT = 10.0              # seconds stop() waits for the child to exit once its stdin is closed
# At service shutdown (close): Ubuntu gives the user manager 5 s to stop at logout and shutdown
# (user@.service.d/timeout.conf), then kills what is left, so close() waits 3.5 s at most.
SHUTDOWN_STOP_TIMEOUT = 2.0      # seconds close() waits once the child's stdin is closed
TERM_TIMEOUT = 1.5               # seconds close() waits after SIGTERM
STREAM_LIMIT = 4 * 1024 * 1024   # bytes: a longer line from the child is dropped

_STDERR_LINES = 200
_STDERR_LINE_BYTES = 1024   # of each stderr line kept, so the ring buffer stays small

_HTTP_STATUS = re.compile(r"\bfailed:\s*(\d{3})\b", re.IGNORECASE)
_URL = re.compile(r"\b[a-z][a-z0-9+.-]{0,15}://\S*", re.IGNORECASE)
# The lookbehind lets an email start only where a run of address characters starts, so a long run without an @ is
# scanned once, not once per character.
_IDENTIFIER = re.compile(
    r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)*"            # an email
    r"|(?i:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"   # a UUID
    r"|\b(?:eyJ|sk-)\S*"                                   # a token: a JWT or an API key
    r"|(?i:[0-9a-f]{20,})")                                # a run of 20 or more hex digits


def sanitize_error_text(text: str) -> str:
    """Return an app-server error text that is safe to show and log.

    It is "HTTP <status>" when the text has a "failed: <status>" part. Otherwise everything from "body=" onwards and
    every URL go; each email, UUID, token starting with eyJ or sk- (at a word start) and run of 20 or more hex digits
    becomes [redacted]; runs of whitespace become one space; and the first 80 characters are returned.
    """
    if match := _HTTP_STATUS.search(text):
        return f"HTTP {match.group(1)}"
    return _redact(text)[:80]


def _redact(text: str) -> str:
    """Return text cut at "body=", without URLs, with identifiers made [redacted] and whitespace runs made one space."""
    text = _URL.sub("", text.partition("body=")[0])
    return " ".join(_IDENTIFIER.sub("[redacted]", text).split())


class RpcError(Exception):
    """An error answer from the app-server. message is the answer's text after sanitize_error_text.

    mentions() checks the whole text, redacted like message but not cut at 80 characters, so a phrase further on still
    counts. That text stays private: it never reaches a repr, a str or a log.
    """

    def __init__(self, code: int, message: str) -> None:
        self.code = code
        self.message = sanitize_error_text(message)
        self._redacted = _redact(message)
        super().__init__(f"{code}: {self.message}")

    def mentions(self, *phrases: str) -> bool:
        """Whether the redacted, uncut text contains any of phrases, ignoring case."""
        text = self._redacted.lower()
        return any(phrase.lower() in text for phrase in phrases)


class AppServerClient:
    """One codex app-server child and the requests made to it, one at a time.

    on_notification(method, params) runs for each notification the child sends, from start() on: the app-server sends
    some before it is told initialized. An exception it raises is logged by type and dropped. started_at is set by
    whoever starts the client (CodexProvider), for its restart rule.
    """

    def __init__(self, argv: list[str], env: Mapping[str, str], client_version: str) -> None:
        self.on_notification: Callable[[str, dict], None] | None = None
        self.started_at: datetime | None = None
        self._argv = list(argv)
        self._env = child_env(env, Path(argv[0]))
        self._client_version = client_version
        self._proc: asyncio.subprocess.Process | None = None
        self._spawning: ShieldedSpawn | None = None   # the spawn, which a cancelled start() leaves running
        self._readers: list[asyncio.Task] = []
        self._ids = itertools.count()
        self._pending: dict[int, asyncio.Future] = {}   # request id -> the future its answer (or None) completes
        self._lock = asyncio.Lock()                     # one request in flight at a time
        self._stdin_closed = False
        self._stdout_ended = False
        # Private and never logged, because it can carry account data: kept only so the child never blocks on stderr.
        self._stderr: collections.deque[bytes] = collections.deque(maxlen=_STDERR_LINES)

    @property
    def returncode(self) -> int | None:
        """The child's exit status, or None while it runs (and before start())."""
        return None if self._proc is None else self._proc.returncode

    @property
    def running(self) -> bool:
        """Whether the child is being spawned, or has been spawned and not yet seen to exit."""
        return self._spawn_pending() or (self._proc is not None and self._proc.returncode is None)

    async def start(self) -> dict:
        """Spawn the child, run the handshake (initialize, then initialized) and return the initialize result.

        A spawn failure raises OSError, such as FileNotFoundError or PermissionError. No initialize result within
        START_TIMEOUT seconds raises TimeoutError; a child that exits first, ConnectionError; an error answer, RpcError.
        After any of those the child's stdin is closed, so it exits on its own; stop() waits for it. A cancel during
        the spawn leaves the spawn running: its child is adopted all the same, its stdin closed.
        """
        if self._proc is not None or self._spawn_pending():
            raise RuntimeError("this app-server client was already started")
        pipe = asyncio.subprocess.PIPE
        # A session of its own, so a Ctrl+C in the terminal running the service doesn't reach the child.
        self._spawning = ShieldedSpawn(self._argv, adopt=self._adopt, abandon=lambda _: self._close_stdin(),
                                       stdin=pipe, stdout=pipe, stderr=pipe, env=self._env, start_new_session=True,
                                       limit=STREAM_LIMIT)
        await self._spawning.result()
        params = {"clientInfo": {"name": "tokenoia", "title": "Tokenoia", "version": self._client_version}}
        try:
            async with self._lock:
                result = await self._request("initialize", params, START_TIMEOUT)
                await self._write({"method": "initialized"})
        except BaseException:
            self._close_stdin()
            raise
        return result

    async def call(self, method: str, params: dict | None = None, timeout: float = 15.0) -> dict:
        """Send a request and return its result. Requests go one at a time.

        A method outside ALLOWED_METHODS raises ValueError before anything is written. An error answer raises RpcError.
        No answer within timeout seconds raises TimeoutError, and a late answer is then dropped. A child that has
        exited, or exits before answering, raises ConnectionError at once.
        """
        if method not in ALLOWED_METHODS:
            raise ValueError(f"{method!r} isn't an allowed app-server method")
        async with self._lock:
            return await self._request(method, params, timeout)

    async def stop(self, timeout: float | None = None) -> None:
        """Close the child's stdin and wait up to timeout seconds (None: STOP_TIMEOUT, read now) for it to exit, after
        the spawn, if one is in progress.

        A child that still runs then is left running, never signalled, and returncode stays None.
        """
        if self._spawning is not None:
            await self._spawning.wait()
        if self._proc is None:
            return
        self._close_stdin()
        await self._wait(STOP_TIMEOUT if timeout is None else timeout)

    async def close(self) -> None:
        """Stop the child at service shutdown: stop() with SHUTDOWN_STOP_TIMEOUT, then SIGTERM if it still runs.

        After SIGTERM it waits up to TERM_TIMEOUT seconds more. It never sends SIGKILL: a child that outlives that is
        left running, with a warning.
        """
        await self.stop(SHUTDOWN_STOP_TIMEOUT)
        if self._proc is None or self._proc.returncode is not None:
            return
        log.debug("Sending SIGTERM to the Codex app-server")
        # Not Popen.send_signal, which polls first and so can reap an exited child behind the child watcher's back.
        # The watcher hasn't seen this one exit (returncode is None), so its pid is still its own.
        with contextlib.suppress(ProcessLookupError):
            os.kill(self._proc.pid, signal.SIGTERM)
        if not await self._wait(TERM_TIMEOUT):
            log.warning("The Codex app-server still runs %g s after SIGTERM", TERM_TIMEOUT)

    def _adopt(self, proc: asyncio.subprocess.Process) -> None:
        """Take on the child that the spawn returned, and start reading its output."""
        self._proc = proc
        log.debug("Started the Codex app-server")
        self._readers = [asyncio.create_task(self._read_stdout()), asyncio.create_task(self._drain_stderr())]

    def _spawn_pending(self) -> bool:
        return self._spawning is not None and self._spawning.pending

    async def _request(self, method: str, params: dict | None, timeout: float) -> dict:
        if self._proc is None:
            raise RuntimeError("this app-server client hasn't been started")
        id_ = next(self._ids)
        request = {"id": id_, "method": method}
        if params is not None:
            request["params"] = params
        answer = asyncio.get_running_loop().create_future()
        self._pending[id_] = answer
        try:
            async with asyncio.timeout(timeout):
                await self._write(request)
                response = await answer
        finally:
            del self._pending[id_]   # from now on an answer to id_ is dropped
        if response is None:
            raise ConnectionError("the Codex app-server exited before answering")
        if "error" in response:
            raise _rpc_error(response["error"])
        return response["result"]

    async def _write(self, message: dict) -> None:
        if self._stdout_ended or self._stdin_closed:
            raise ConnectionError("the Codex app-server has exited, or is being stopped")
        self._proc.stdin.write(_encode(message))
        await self._proc.stdin.drain()   # a dead child raises BrokenPipeError or ConnectionResetError here

    def _close_stdin(self) -> None:
        if self._proc is not None and not self._stdin_closed:
            self._stdin_closed = True
            self._proc.stdin.close()

    async def _wait(self, timeout: float) -> bool:
        """Wait up to timeout seconds for the child to exit and for its output to end. Return whether it exited."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        try:
            await asyncio.wait_for(self._proc.wait(), timeout)
        except TimeoutError:
            return False
        # Normally done by now. A grandchild holding the pipes open must not hold up the caller beyond the timeout.
        if pending := [task for task in self._readers if not task.done()]:
            await asyncio.wait(pending, timeout=max(0.0, deadline - loop.time()))
        return True

    async def _read_stdout(self) -> None:
        try:
            await _pump(self._proc.stdout, self._dispatch, "output")
        finally:
            self._stdout_ended = True
            # None stands for "exited first". An exception set here could go unretrieved (and logged as such) when
            # the request's own write fails at the same time.
            for answer in self._pending.values():
                if not answer.done():
                    answer.set_result(None)

    async def _drain_stderr(self) -> None:
        await _pump(self._proc.stderr, lambda line: self._stderr.append(line[:_STDERR_LINE_BYTES]), "stderr")

    def _dispatch(self, line: bytes) -> None:
        """Route one line from the child: a request of its own, a notification or an answer. Others are ignored."""
        try:
            message = json.loads(line)
        except (ValueError, RecursionError):   # not JSON, or not UTF-8
            return
        if not isinstance(message, dict):
            return
        if "method" in message:
            if "id" in message:
                self._refuse(message["id"])
            else:
                self._notify(message["method"], message.get("params"))
        elif "id" in message and ("result" in message or "error" in message):
            id_ = message["id"]
            answer = self._pending.get(id_) if type(id_) is int else None
            if answer is not None and not answer.done():
                answer.set_result(message)

    def _refuse(self, id_: object) -> None:
        """Answer a request from the child with Method not found: Tokenoia serves none."""
        log.debug("Refused a request from the Codex app-server")
        if not self._stdin_closed:
            # Not drained: the reader must never wait on the child, which may be waiting on it.
            self._proc.stdin.write(_encode({"id": id_, "error": {"code": -32601, "message": "Method not found"}}))

    def _notify(self, method: object, params: object) -> None:
        if self.on_notification is None or not isinstance(method, str):
            return
        try:
            self.on_notification(method, params if isinstance(params, dict) else {})
        except Exception as e:   # a handler's bug must not stop the reader
            log.warning("The Codex notification handler raised %s", type(e).__name__)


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
                log.warning("Dropped an over-long line from the Codex app-server's %s", name)
            await stream.readexactly(e.consumed)   # what is buffered; the rest of the line ends at the next newline
            dropping = True
            continue
        except OSError as e:   # the pipe failed, which ends it too
            log.debug("Reading the Codex app-server's %s failed (%s)", name, type(e).__name__)
            return
        if dropping:
            dropping = False
        else:
            handle(line)


def _encode(message: dict) -> bytes:
    return json.dumps(message, separators=(",", ":")).encode() + b"\n"


def _rpc_error(error: object) -> RpcError:
    """Return the RpcError for an answer's error object, which should hold an int code and a str message."""
    code = error.get("code") if isinstance(error, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    return RpcError(code if type(code) is int else 0, message if isinstance(message, str) else "")
