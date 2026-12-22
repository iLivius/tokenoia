"""Codex usage and account health, read through one long-lived codex app-server child."""
import asyncio
import contextlib
import logging
import os
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from pathlib import Path

from tokenoia.model import HEALTH_OK, Health, Provider, ProviderSnapshot
from tokenoia.providers.binaries import FoundBinary
from tokenoia.providers.codex_appserver import AppServerClient, RpcError, sanitize_error_text
from tokenoia.providers.codex_parse import main_bucket, parse_rate_limits
from tokenoia.timeutil import Clock

log = logging.getLogger(__name__)

RESTART_AGE = timedelta(minutes=60)

_SIGN_IN = Health(False, "sign-in-codex", "Sign in to Codex with your ChatGPT account.")
_SIGN_IN_AGAIN = Health(False, "sign-in-codex", "Sign in to Codex again (HTTP 401).")
_UPDATE = Health(False, "update-codex", "Update Codex: this version doesn't report usage limits.")
_NO_ANSWER = Health(False, "unavailable",
                    "Codex didn't answer. Tokenoia will keep retrying; run tokenoia status for details.")
# Its first sentence is all the tray's menu shows (tray_view._menu_rows), so it says what most people need to do. Both
# lines are commented out in the file that "Settings…" makes, and a new value behind a "#" does nothing: hence "(no #)".
_NO_BINARY = Health(False, "no-binary", "No Codex found; if you don't use it, set enabled = false (no #) under "
                                        "[codex]. If you do, point binary (no #) under [codex] in config.toml at "
                                        "your copy.")
_CLOSED = Health(False, "unavailable", "Tokenoia is shutting down, so it no longer reads Codex.")


def _usage_unavailable(reason: str) -> Health:
    return Health(False, "unavailable", f"Codex usage is unavailable ({reason}). Tokenoia will keep retrying; "
                                        "run tokenoia status for details.")


_UNEXPECTED = _usage_unavailable("unexpected response")


def classify_codex_error(err: RpcError) -> Health:
    """Return the health that an error answer from the app-server stands for.

    The checks read the whole redacted text (RpcError.mentions), not just the 80 characters of err.message.
    """
    if err.code == -32601:   # method not found
        return _UPDATE
    if err.code == -32600 and err.mentions("authentication required", "not signed in", "chatgpt"):
        return _SIGN_IN
    if err.code == -32603 and err.mentions(" 401"):
        return _SIGN_IN_AGAIN
    return _usage_unavailable(sanitize_error_text(err.message))


class _Unhealthy(Exception):
    """A step failed, and health says how."""

    def __init__(self, health: Health) -> None:
        super().__init__(health.code)
        self.health = health


class CodexProvider:
    """Reads Codex rate limits and checks the account through one codex app-server child, restarted as rarely as the
    rules allow: each start writes Codex's own files under ~/.codex.

    last_account is the account object of the latest successful check_account(), last_bucket the main rate-limit bucket
    of the latest successful read(), and last_full_read when the latest successful read sent without
    excludeResetCreditDetails happened. on_notification goes to every child started from then on.

    The public entry points (read, check_account, maybe_restart, consume and close) run one at a time under one
    asyncio.Lock, since the Redeemer calls the provider outside the service's read lock. Each only takes the lock and
    delegates to a private helper that takes none; the restarts those helpers run inside stay on that unlocked path,
    because asyncio.Lock is not reentrant. close() is final: no child starts after it.
    """

    def __init__(self, resolve_binary: Callable[[], FoundBinary | None], clock: Clock, codex_home: Path | None,
                 client_version: str, rpc_timeout: float = 15.0, env: Mapping[str, str] = os.environ) -> None:
        self.last_account: dict | None = None
        self.last_bucket: dict | None = None
        self.last_full_read: datetime | None = None
        self.on_notification: Callable[[str, dict], None] | None = None
        self._resolve_binary = resolve_binary
        self._clock = clock
        self._codex_home = codex_home
        self._client_version = client_version
        self._rpc_timeout = rpc_timeout
        self._env = env
        self._client: AppServerClient | None = None   # the started child that calls go to
        # The health that the last call on that child ended in, when it was sign-in-codex, a timeout or a child exit.
        self._restart_reason: Health | None = None
        # Every child spawned and not yet seen to exit, _client included, from before its start() to after its stop(),
        # so close() reaches each one even when a start or a stop was cancelled. An old child that still runs blocks
        # new starts until it has exited; they fail with the health it maps to.
        self._children: dict[AppServerClient, Health] = {}
        self._account_health: Health | None = None    # the latest check_account() result
        self._exclude_supported = True                # until the app-server rejects excludeResetCreditDetails
        self._lock = asyncio.Lock()                   # the public entry points run one at a time
        self._closed = False                          # set by close(), after which no child starts

    async def read(self, with_credit_details: bool) -> ProviderSnapshot:
        """Read the rate limits, and the reset credits' details when with_credit_details is set.

        While the latest check_account() returned sign-in-codex, it returns that health at once: no restart, no read.
        """
        async with self._lock:
            return await self._read(with_credit_details)

    async def check_account(self) -> Health:
        """Read the account (account/read) and return its health; sets last_account.

        After a sign-in-codex result the next check always runs on a fresh child, because a running app-server keeps a
        stale login.
        """
        async with self._lock:
            return await self._check_account()

    async def maybe_restart(self) -> None:
        """Restart the child when it is older than 60 minutes, or the last call on it ended in a sign-in-codex health,
        a timeout or a child exit. A failed start shows in the next read or check."""
        async with self._lock:
            with contextlib.suppress(_Unhealthy):
                await self._maybe_restart()

    async def consume(self, credit_id: str, idempotency_key: str, timeout: float = 15.0, *,
                      before_send: Callable[[], None] | None = None) -> str:
        """Redeem the reset credit credit_id (account/rateLimitResetCredit/consume) and return the answer's outcome:
        reset, nothingToReset, noCredit or alreadyRedeemed by the schema, or "" when the answer has no outcome.

        No answer within timeout seconds raises TimeoutError, an error answer RpcError, and a failed send
        ConnectionError: no child can start, the provider is closed, or the child exits before answering. It starts a
        child when none runs, but never restarts a running one, and a timeout doesn't make a restart due, so a retry
        with the same key reaches the same child.

        before_send runs under the lock once a running child is assured, just before the request is written. When it
        hasn't run, nothing was written; when it raises, nothing is written either.
        """
        async with self._lock:
            return await self._consume(credit_id, idempotency_key, timeout, before_send)

    async def close(self) -> None:
        """Stop every child for service shutdown (AppServerClient.close()), one whose start or stop was cancelled too.

        It is final: no child starts after it. read() and check_account() then answer unhealthy at once, maybe_restart()
        does nothing, and consume() raises ConnectionError before anything is written. It waits for a call in progress
        to end; the service cancels its calls first, so a hung one doesn't hold it up.
        """
        async with self._lock:
            await self._close()

    async def _read(self, with_credit_details: bool) -> ProviderSnapshot:
        if self._signed_out():
            return _unhealthy(self._account_health, self._clock.now())
        try:
            await self._maybe_restart()
            result, full = await self._read_rate_limits(with_credit_details)
        except RpcError as e:
            return _unhealthy(self._rpc_failed("account/rateLimits/read", e), self._clock.now())
        except _Unhealthy as e:
            return _unhealthy(e.health, self._clock.now())
        now = self._clock.now()
        try:
            snapshot = parse_rate_limits(result, now)
            bucket = main_bucket(result)
        except Exception as e:   # a result not shaped as expected
            log.warning("Codex account/rateLimits/read returned an unexpected response (%s)", type(e).__name__)
            return _unhealthy(_UNEXPECTED, now)
        self.last_bucket = bucket
        if full:
            self.last_full_read = now
        return snapshot

    async def _read_rate_limits(self, with_credit_details: bool) -> tuple[dict, bool]:
        """Return the account/rateLimits/read result, and whether it was sent without excludeResetCreditDetails."""
        if not with_credit_details and self._exclude_supported:
            try:
                return await self._call("account/rateLimits/read", {"excludeResetCreditDetails": True}), False
            except RpcError as e:
                if e.code not in (-32600, -32602) or not e.mentions("excludeResetCreditDetails"):
                    raise
            log.info("Codex rejected excludeResetCreditDetails: reads go without it from now on")
            self._exclude_supported = False
        return await self._call("account/rateLimits/read"), True

    async def _check_account(self) -> Health:
        try:
            if self._signed_out():
                log.debug("Checking the Codex account on a fresh app-server")
                await self._restart(self._account_health)
            else:
                await self._maybe_restart()
            result = await self._call("account/read", {"refreshToken": False})
        except RpcError as e:
            health = self._rpc_failed("account/read", e)
        except _Unhealthy as e:
            health = e.health
        else:
            health = self._account_checked(result)
        self._account_health = health
        return health

    def _account_checked(self, result: dict) -> Health:
        """Set last_account from an account/read result, and return the health of that account."""
        try:
            account = result["account"]
            chatgpt = account is not None and account.get("type") == "chatgpt"
        except (TypeError, KeyError, AttributeError) as e:
            log.warning("Codex account/read returned an unexpected response (%s)", type(e).__name__)
            return _UNEXPECTED
        self.last_account = account
        if chatgpt:
            return HEALTH_OK
        log.debug("Codex account/read: no ChatGPT sign-in")
        self._restart_reason = _SIGN_IN
        return _SIGN_IN

    def _signed_out(self) -> bool:
        return self._account_health is not None and self._account_health.code == "sign-in-codex"

    def _rpc_failed(self, method: str, err: RpcError) -> Health:
        health = classify_codex_error(err)
        log.debug("Codex %s answered error %d: %s", method, err.code, health.code)
        if health.code == "sign-in-codex":
            self._restart_reason = health
        return health

    async def _consume(self, credit_id: str, idempotency_key: str, timeout: float,
                       before_send: Callable[[], None] | None) -> str:
        method = "account/rateLimitResetCredit/consume"
        try:
            client = await self._running_client()
        except _Unhealthy as e:   # nothing is written: no child can start, or the provider is closed
            raise ConnectionError(e.health.message) from None
        if before_send is not None:
            before_send()
        self._restart_reason = None
        try:
            result = await client.call(method, {"creditId": credit_id, "idempotencyKey": idempotency_key}, timeout)
        except TimeoutError:
            # Unlike other calls, no restart is due: the Redeemer's retry, with the same key, goes to this same child.
            log.debug("Codex %s timed out", method)
            raise
        except ConnectionError as e:
            log.debug("Codex %s failed: %s", method, type(e).__name__)
            self._restart_reason = _NO_ANSWER
            raise
        except RpcError as e:
            self._rpc_failed(method, e)
            raise
        outcome = result.get("outcome") if isinstance(result, dict) else None
        return outcome if isinstance(outcome, str) else ""

    async def _call(self, method: str, params: dict | None = None) -> dict:
        """Call method on the running child, starting one when none runs.

        An error answer raises RpcError. _Unhealthy is raised when no child can start, and when the call times out or
        the child exits, which makes a restart due.
        """
        client = await self._running_client()
        self._restart_reason = None
        try:
            return await client.call(method, params, self._rpc_timeout)
        except (TimeoutError, ConnectionError) as e:
            log.debug("Codex %s failed: %s", method, type(e).__name__)
            self._restart_reason = _NO_ANSWER
            raise _Unhealthy(_NO_ANSWER) from None

    async def _running_client(self) -> AppServerClient:
        """Return the client of the running child, starting a child when none runs (none started yet, or it exited).

        Raises _Unhealthy when none can start.
        """
        if self._client is None or self._client.returncode is not None:
            await self._restart()
        return self._client

    async def _maybe_restart(self) -> None:
        client = self._client
        if client is None:
            return
        if self._restart_reason is not None or self._clock.now() - client.started_at > RESTART_AGE:
            log.debug("Restarting the Codex app-server")
            await self._restart(self._restart_reason or _NO_ANSWER)

    async def _restart(self, lingering_health: Health = _NO_ANSWER) -> None:
        """Stop the current child, if any, and start a new one. Raises _Unhealthy when none can start.

        If the old child still runs after stop(), starts fail with lingering_health until it has exited.
        """
        if self._client is not None:
            old, self._client = self._client, None
            self._children[old] = lingering_health
            await old.stop()   # cancelled or not, old stays in _children until it is seen to exit
        self._restart_reason = None
        self._client = await self._start()

    async def _start(self) -> AppServerClient:
        """Start a child and return its client. Raises _Unhealthy when none can start, and always after close()."""
        if self._closed:   # every child start comes through here
            raise _Unhealthy(_CLOSED)
        # _client is None here, so a child left after dropping those that exited (or never spawned) is an old one
        # that still runs: no new child starts until it has exited.
        self._children = {child: health for child, health in self._children.items() if child.running}
        if self._children:
            log.debug("An old Codex app-server still runs: no new one starts until it exits")
            raise _Unhealthy(next(iter(self._children.values())))
        for _ in range(2):   # a spawn failure resolves the binary again and retries once: an update may have moved it
            binary = self._resolve_binary()
            if binary is None:
                break
            try:
                return await self._spawn(binary)
            except OSError as e:   # the spawn failed: FileNotFoundError, PermissionError and the like
                log.debug("Couldn't start the Codex app-server (%s)", type(e).__name__)
        raise _Unhealthy(_NO_BINARY)

    async def _spawn(self, binary: FoundBinary) -> AppServerClient:
        """Start the app-server at binary and return its client, its started_at set.

        A spawn failure raises OSError; a failed handshake raises _Unhealthy, once the child is stopped.
        """
        env = self._env if self._codex_home is None else {**self._env, "CODEX_HOME": str(self._codex_home)}
        client = AppServerClient([str(binary.path), "app-server"], env, self._client_version)
        client.on_notification = self.on_notification
        self._children[client] = _NO_ANSWER   # close() reaches it from now on, even if this start is cancelled
        try:
            await client.start()
        except RpcError as e:
            health = classify_codex_error(e)
            log.debug("Codex initialize answered error %d: %s", e.code, health.code)
        except (TimeoutError, ConnectionError) as e:
            health = _NO_ANSWER
            log.debug("Codex initialize failed: %s", type(e).__name__)
        else:
            client.started_at = self._clock.now()
            return client
        self._children[client] = health
        await client.stop()   # if it still runs after that, it blocks new starts until it has exited
        raise _Unhealthy(health)

    async def _close(self) -> None:
        self._closed = True
        children, self._children, self._client = list(self._children), {}, None
        await asyncio.gather(*(child.close() for child in children))


def _unhealthy(health: Health, taken_at: datetime) -> ProviderSnapshot:
    """An unhealthy snapshot: only the provider, taken_at and health. The service keeps the last good data_as_of."""
    return ProviderSnapshot(provider=Provider.CODEX, taken_at=taken_at, data_as_of=None, account=None, plan=None,
                            windows=(), credits=None, credits_available=None, extra={}, health=health, source="none")
