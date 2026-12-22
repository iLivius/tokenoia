"""The SQLite store: schema, migrations and queries.

The CLI and the service use the database at the same time. So it runs in WAL mode with a busy timeout, the
connection is in autocommit mode, and each write is a single statement or an explicit BEGIN IMMEDIATE
transaction: a writer waits for the other one instead of failing with "database is locked". That holds for the
first open of a new database too: the one step there that SQLite won't wait in, the switch to WAL, is retried.

Times are stored as to_iso text (UTC, whole seconds), which sorts in time order.
"""
import json
import os
import sqlite3
import time
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

from tokenoia.model import (Credit, Event, Offer, Provider, ProviderSnapshot, RedeemAttempt, SharedItem,
                            snapshot_from_dict, snapshot_to_dict)
from tokenoia.timeutil import parse_iso, to_iso

_BUSY_TIMEOUT_MS = 5000   # how long a statement waits for another connection's lock
SNOOZE = timedelta(hours=1)   # how long a snooze lasts: a live snooze was set this long before its until

# Entry i moves PRAGMA user_version from i to i + 1. Append new entries; never edit one that has shipped.
MIGRATIONS = [
    # 1: offers. Removing an offer leaves a tombstone (deleted = 1), so the shared folder can pass the removal on.
    """
    CREATE TABLE offers (
        id TEXT PRIMARY KEY,
        provider TEXT NOT NULL,
        title TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        link TEXT,
        used INTEGER NOT NULL,
        updated_at TEXT NOT NULL,
        machine_id TEXT NOT NULL,
        source TEXT NOT NULL,
        deleted INTEGER NOT NULL DEFAULT 0
    );
    """,
    # 2: Codex reset credits, the notification log and snoozes. A credit's last_seen_at is the last sync whose list
    # held it. notify_log.shared is 0 for keys recorded while muted, which stay on this machine. Clearing a snooze
    # leaves a tombstone (deleted = 1, updated_at = the time of the clear), so the shared folder can pass the clear
    # on. A live snooze has no updated_at: snooze() is given no time.
    """
    CREATE TABLE credits (
        id TEXT PRIMARY KEY,
        title TEXT,
        description TEXT,
        granted_at TEXT NOT NULL,
        expires_at TEXT,
        status TEXT NOT NULL,
        reset_type TEXT NOT NULL,
        last_seen_at TEXT NOT NULL
    );
    CREATE TABLE notify_log (
        key TEXT PRIMARY KEY,
        at TEXT NOT NULL,
        shared INTEGER NOT NULL
    );
    CREATE TABLE snoozes (
        key TEXT PRIMARY KEY,
        until TEXT NOT NULL,
        updated_at TEXT,
        deleted INTEGER NOT NULL DEFAULT 0
    );
    """,
    # 3: Codex redeem attempts, which stay on this machine. state goes requested → confirming → done | unknown, and
    # outcome is set with done or unknown. idempotency_key goes with every consume sent for the attempt.
    """
    CREATE TABLE redeem_attempts (
        attempt_id TEXT PRIMARY KEY,
        credit_id TEXT NOT NULL,
        idempotency_key TEXT NOT NULL,
        state TEXT NOT NULL,
        outcome TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """,
    # 4: snapshot history, the chart samples and meta. A snapshot row holds the snapshot JSON; healthy is 1 when the
    # read was ok. A sample is one window's used percent from a healthy read. meta holds small facts such as when a
    # read last started.
    """
    CREATE TABLE snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        provider TEXT NOT NULL,
        taken_at TEXT NOT NULL,
        healthy INTEGER NOT NULL,
        data TEXT NOT NULL
    );
    CREATE INDEX snapshots_by_provider ON snapshots (provider, taken_at, id);
    CREATE TABLE samples (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        provider TEXT NOT NULL,
        window_key TEXT NOT NULL,
        taken_at TEXT NOT NULL,
        used_percent REAL NOT NULL
    );
    CREATE INDEX samples_by_window ON samples (provider, window_key, taken_at, id);
    CREATE TABLE meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """,
    # 5: the sentinel's events. detail holds the event's detail as JSON, with times as to_iso text. key names the event,
    # so an event observed again after a restart is stored once.
    """
    CREATE TABLE events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,
        provider TEXT NOT NULL,
        window_key TEXT,
        at TEXT NOT NULL,
        detail TEXT NOT NULL,
        key TEXT NOT NULL UNIQUE,
        notify INTEGER NOT NULL
    );
    CREATE INDEX events_by_time ON events (at, id);
    """,
]

_OFFER_COLUMNS = "id, provider, title, expires_at, link, used, updated_at, machine_id, source"
_CREDIT_COLUMNS = "id, title, description, granted_at, expires_at, status, reset_type"
_ATTEMPT_COLUMNS = "attempt_id, credit_id, idempotency_key, state, outcome, created_at, updated_at"
_EVENT_COLUMNS = "kind, provider, window_key, at, detail, key, notify"


def _make_private(path: Path) -> None:
    """Create path with mode 0600 when missing; an existing one, and its -wal and -shm files, made by an earlier
    install with the umask's mode, get 0600 too."""
    os.close(os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600))
    for file in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
        with suppress(FileNotFoundError):
            if file.stat().st_mode & 0o077:
                file.chmod(0o600)


class Store:
    def __init__(self, path: Path) -> None:
        """Open the database at path, creating it, and its folder with mode 0700 (an existing folder keeps its mode),
        when missing. The database is the owner's alone (mode 0600), and so are the -wal and -shm files, which SQLite
        creates with the database's mode."""
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if str(path) != ":memory:":   # SQLite's name for a database in memory: no file to make private
            _make_private(path)
        self._db = sqlite3.connect(path, autocommit=True)
        try:
            # The timeout comes first, so the steps below wait for locks the other process holds (all but one
            # step, which _use_wal retries).
            self._db.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
            self._use_wal()
            self._migrate()
        except BaseException:
            self._db.close()
            raise

    def close(self) -> None:
        self._db.close()

    def add_offer(self, o: Offer) -> None:
        self._db.execute(
            f"INSERT INTO offers ({_OFFER_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (o.id, o.provider.value, o.title, to_iso(o.expires_at), o.link, o.used, to_iso(o.updated_at),
             o.machine_id, o.source))

    def get_offer(self, id: str) -> Offer | None:
        """Return the offer, or None when there is no such offer or it was removed."""
        row = self._db.execute(f"SELECT {_OFFER_COLUMNS} FROM offers WHERE id = ? AND deleted = 0", (id,)).fetchone()
        return _offer(row) if row else None

    def list_offers(self, include_used: bool = False) -> list[Offer]:
        """Return the offers that weren't removed, soonest expiry first. Used ones only with include_used."""
        rows = self._db.execute(
            f"SELECT {_OFFER_COLUMNS} FROM offers WHERE deleted = 0 AND (used = 0 OR ?) ORDER BY expires_at, id",
            (include_used,))
        return [_offer(row) for row in rows]

    def mark_offer_used(self, id: str, at: datetime, machine_id: str) -> bool:
        """Mark the offer used. Return False when there is no such offer or it was removed."""
        cursor = self._db.execute(
            "UPDATE offers SET used = 1, updated_at = ?, machine_id = ? WHERE id = ? AND deleted = 0",
            (to_iso(at), machine_id, id))
        return cursor.rowcount == 1

    def remove_offer(self, id: str, at: datetime, machine_id: str) -> bool:
        """Remove the offer, leaving a tombstone. Return False when there is no such offer or it was removed."""
        cursor = self._db.execute(
            "UPDATE offers SET deleted = 1, updated_at = ?, machine_id = ? WHERE id = ? AND deleted = 0",
            (to_iso(at), machine_id, id))
        return cursor.rowcount == 1

    def sync_credits(self, credits: Sequence[Credit] | None, seen_at: datetime,
                     complete: bool = True) -> tuple[list[Credit], list[Credit]]:
        """Store the credits of a detail list read at seen_at, and return (new, gone).

        new holds the listed credits never stored before; a listed credit stored before takes the list's fields. A
        stored available credit missing from the list gets status "gone" and comes back in gone, unless complete is
        False: a list capped below the available count proves nothing about the credits it leaves out. None in place
        of a list means the details are unknown, and changes nothing.
        """
        if credits is None:
            return [], []
        listed = {c.id for c in credits}
        rows = [(c.id, c.title, c.description, to_iso(c.granted_at),
                 to_iso(c.expires_at) if c.expires_at is not None else None, c.status, c.reset_type, to_iso(seen_at))
                for c in credits]
        with self._transaction():
            stored = self.list_credits(None)
            known = {c.id for c in stored}
            new = [c for c in credits if c.id not in known]
            gone = [replace(c, status="gone") for c in stored
                    if complete and c.status == "available" and c.id not in listed]
            self._db.executemany(
                f"INSERT OR REPLACE INTO credits ({_CREDIT_COLUMNS}, last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                rows)
            self._db.executemany("UPDATE credits SET status = 'gone' WHERE id = ?", [(c.id,) for c in gone])
        return new, gone

    def credits_count(self) -> int:
        """Return how many credits were ever stored, gone ones included."""
        return self._db.execute("SELECT COUNT(*) FROM credits").fetchone()[0]

    def list_credits(self, status: str | None = "available") -> list[Credit]:
        """Return the credits with that status, or all of them for None: soonest expiry first, no expiry last."""
        rows = self._db.execute(
            f"SELECT {_CREDIT_COLUMNS} FROM credits WHERE ? IS NULL OR status = ? ORDER BY expires_at NULLS LAST, id",
            (status, status))
        return [_credit(row) for row in rows]

    def is_sent(self, key: str) -> bool:
        """Return whether the notification with this key was recorded, as sent or as muted."""
        return self._db.execute("SELECT 1 FROM notify_log WHERE key = ?", (key,)).fetchone() is not None

    def record_sent(self, keys: Iterable[str], at: datetime, shared: bool = True) -> None:
        """Record that the notifications with these keys went out, or were muted, at the given time.

        A key recorded before keeps its first record. Keys recorded while muted take shared=False: they stay on this
        machine, since only shared keys go to the shared folder.
        """
        rows = [(key, to_iso(at), shared) for key in keys]
        with self._transaction():
            self._db.executemany(
                "INSERT INTO notify_log (key, at, shared) VALUES (?, ?, ?) ON CONFLICT (key) DO NOTHING", rows)

    def snooze(self, key: str, until: datetime) -> None:
        """Snooze the notification with this key until the given time, reviving a cleared snooze."""
        self._db.execute("INSERT OR REPLACE INTO snoozes (key, until, updated_at, deleted) VALUES (?, ?, NULL, 0)",
                         (key, to_iso(until)))

    def due_snoozes(self, now: datetime) -> list[str]:
        """Return the keys whose snoozes ran out by now and weren't cleared, earliest first."""
        rows = self._db.execute("SELECT key FROM snoozes WHERE deleted = 0 AND until <= ? ORDER BY until, key",
                                (to_iso(now),))
        return [key for (key,) in rows]

    def clear_snooze(self, key: str, at: datetime) -> None:
        """Clear the snooze, leaving a tombstone dated at. Clearing it again changes nothing."""
        self._db.execute("UPDATE snoozes SET deleted = 1, updated_at = ? WHERE key = ? AND deleted = 0",
                         (to_iso(at), key))

    def export_sync_items(self) -> list[SharedItem]:
        """Return what this machine shares: offers and snoozes, tombstones included, and the keys recorded as shared.

        Each item carries its time: an offer its updated_at, a sent key its record time, a live snooze the time it
        was set (until - SNOOZE) and a cleared one the time of the clear. Sent keys and snoozes come with an empty
        machine_id, which the caller fills in with its own.
        """
        items = []
        rows = self._db.execute(f"SELECT {_OFFER_COLUMNS}, deleted FROM offers ORDER BY id")
        for offer_id, provider, title, expires_at, link, used, updated_at, machine_id, source, deleted in rows:
            data = {"provider": provider, "title": title, "expires_at": expires_at, "link": link, "used": bool(used),
                    "source": source}
            items.append(SharedItem("offer", offer_id, data, parse_iso(updated_at), machine_id, bool(deleted)))
        for key, at in self._db.execute("SELECT key, at FROM notify_log WHERE shared = 1 ORDER BY key"):
            items.append(SharedItem("sent", key, {"at": at}, parse_iso(at), ""))
        for key, until, updated_at, deleted in self._db.execute(
                "SELECT key, until, updated_at, deleted FROM snoozes ORDER BY key"):
            at = parse_iso(_snooze_time(until, updated_at, deleted))
            items.append(SharedItem("snooze", key, {"until": until}, at, "", bool(deleted)))
        return items

    def apply_sync_item(self, item: SharedItem) -> bool:
        """Apply an item from the shared folder when it is newer than the local one. Return whether anything changed.

        Newer means a later time, or the same time and a larger machine id. A sent key or snooze stored here has no
        machine id, so a remote one at the same time wins when it differs: the file's merge already settled that tie.
        A tombstone applies like any other version, and one for an item never stored here is kept, so an older copy
        can't bring the item back. A sent key is only ever added. A live snooze also records its key as sent (shared),
        so this machine never sends that key again as a new reminder.
        """
        if item.kind not in ("offer", "sent", "snooze"):
            raise ValueError(f"unknown shared item kind {item.kind!r}")
        at = to_iso(item.updated_at)
        with self._transaction():
            if item.kind == "offer":
                row = self._db.execute("SELECT updated_at, machine_id FROM offers WHERE id = ?", (item.id,)).fetchone()
                if row is not None and (at, item.machine_id) <= row:
                    return False
                d = item.data
                self._db.execute(
                    f"INSERT OR REPLACE INTO offers ({_OFFER_COLUMNS}, deleted) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (item.id, d["provider"], d["title"], d["expires_at"], d["link"], d["used"], at, item.machine_id,
                     d["source"], item.deleted))
                return True
            if item.kind == "sent":
                if item.deleted:
                    return False
                cursor = self._db.execute(
                    "INSERT INTO notify_log (key, at, shared) VALUES (?, ?, 1) ON CONFLICT (key) DO NOTHING",
                    (item.id, item.data["at"]))
                return cursor.rowcount == 1
            # a snooze
            until = item.data["until"]
            row = self._db.execute("SELECT until, updated_at, deleted FROM snoozes WHERE key = ?",
                                   (item.id,)).fetchone()
            if row is not None:
                local_until, local_updated, local_deleted = row
                if (at, item.machine_id) <= (_snooze_time(*row), ""):
                    return False
                if (bool(local_deleted), local_until) == (item.deleted, until) and \
                        (not item.deleted or local_updated == at):
                    return False
            if item.deleted:
                self._db.execute(
                    "INSERT OR REPLACE INTO snoozes (key, until, updated_at, deleted) VALUES (?, ?, ?, 1)",
                    (item.id, until, at))
            else:
                self.snooze(item.id, parse_iso(until))
                self._db.execute(
                    "INSERT INTO notify_log (key, at, shared) VALUES (?, ?, 1) ON CONFLICT (key) DO NOTHING",
                    (item.id, at))
            return True

    def save_redeem_attempt(self, a: RedeemAttempt) -> None:
        """Store a new attempt, or the state, outcome and updated_at of a stored one.

        A stored attempt keeps its credit, idempotency key and created_at, so no save can give it a second key.
        """
        self._db.execute(
            f"INSERT INTO redeem_attempts ({_ATTEMPT_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (attempt_id) "
            "DO UPDATE SET state = excluded.state, outcome = excluded.outcome, updated_at = excluded.updated_at",
            (a.attempt_id, a.credit_id, a.idempotency_key, a.state, a.outcome, to_iso(a.created_at),
             to_iso(a.updated_at)))

    def get_redeem_attempt(self, attempt_id: str) -> RedeemAttempt | None:
        """Return the attempt, or None when there is no such attempt."""
        row = self._db.execute(f"SELECT {_ATTEMPT_COLUMNS} FROM redeem_attempts WHERE attempt_id = ?",
                               (attempt_id,)).fetchone()
        return _attempt(row) if row else None

    def list_redeem_attempts(self, state: str) -> list[RedeemAttempt]:
        """Return the attempts in that state, oldest first."""
        rows = self._db.execute(
            f"SELECT {_ATTEMPT_COLUMNS} FROM redeem_attempts WHERE state = ? ORDER BY created_at, attempt_id", (state,))
        return [_attempt(row) for row in rows]

    def add_snapshot(self, s: ProviderSnapshot) -> None:
        """Store the snapshot, and one sample per window when the read was healthy."""
        taken_at = to_iso(s.taken_at)
        data = json.dumps(snapshot_to_dict(s))
        with self._transaction():
            self._db.execute("INSERT INTO snapshots (provider, taken_at, healthy, data) VALUES (?, ?, ?, ?)",
                             (s.provider.value, taken_at, s.health.ok, data))
            if s.health.ok:
                self._db.executemany(
                    "INSERT INTO samples (provider, window_key, taken_at, used_percent) VALUES (?, ?, ?, ?)",
                    [(s.provider.value, w.key, taken_at, w.used_percent) for w in s.windows])

    def latest_snapshot(self, provider: Provider, healthy_only: bool = False) -> ProviderSnapshot | None:
        """Return the last snapshot added, or the last healthy one, or None. Added, not taken: after the clock went
        back, the newest read carries an earlier time than the reads before it."""
        row = self._db.execute(
            "SELECT data FROM snapshots WHERE provider = ? AND (healthy = 1 OR NOT ?) "
            "ORDER BY id DESC LIMIT 1", (provider.value, healthy_only)).fetchone()
        return snapshot_from_dict(json.loads(row[0])) if row else None

    def history(self, provider: Provider, window_key: str, since: datetime) -> list[tuple[datetime, float]]:
        """Return the samples of the window taken at or after since, oldest first."""
        rows = self._db.execute(
            "SELECT taken_at, used_percent FROM samples WHERE provider = ? AND window_key = ? AND taken_at >= ? "
            "ORDER BY taken_at, id", (provider.value, window_key, to_iso(since)))
        return [(parse_iso(taken_at), percent) for taken_at, percent in rows]

    def add_event(self, e: Event) -> None:
        """Store the event, unless an event with the same key is stored already."""
        self._db.execute(
            f"INSERT INTO events ({_EVENT_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (key) DO NOTHING",
            (e.kind, e.provider.value, e.window_key, to_iso(e.at), json.dumps(e.detail), e.key, e.notify))

    def list_events(self, since: datetime) -> list[Event]:
        """Return the events at or after since, oldest first; events at the same time in the order they were added."""
        rows = self._db.execute(f"SELECT {_EVENT_COLUMNS} FROM events WHERE at >= ? ORDER BY at, id", (to_iso(since),))
        return [_event(row) for row in rows]

    def get_meta(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self._db.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                         (key, value))

    def prune(self, now: datetime) -> None:
        """Thin out the history: nothing older than 90 days, and one per hour past 7 days.

        Of the samples between 7 and 90 days old, the last of each provider, window and UTC hour stays; of the
        snapshots past 7 days, the last of each provider and UTC hour. A provider's latest snapshot always stays.
        """
        cut90, cut7 = to_iso(now - timedelta(days=90)), to_iso(now - timedelta(days=7))
        with self._transaction():
            self._db.execute("DELETE FROM samples WHERE taken_at < ?", (cut90,))
            # A later row of the same hour: its taken_at lies between this row's and the hour's end ("…T10:99"
            # sorts after every "…T10:mm:ssZ"), so the index reads only that hour, not all the older history.
            self._db.execute(
                "DELETE FROM samples WHERE taken_at < ? AND EXISTS (SELECT 1 FROM samples n WHERE "
                "n.provider = samples.provider AND n.window_key = samples.window_key "
                "AND n.taken_at >= samples.taken_at AND n.taken_at < min(?, substr(samples.taken_at, 1, 13) || ':99') "
                "AND (n.taken_at, n.id) > (samples.taken_at, samples.id))", (cut7, cut7))
            # latest holds each provider's newest snapshot, which no rule may delete.
            latest = ("id NOT IN (SELECT (SELECT l.id FROM snapshots l WHERE l.provider = p.provider "
                      "ORDER BY l.taken_at DESC, l.id DESC LIMIT 1) FROM (SELECT DISTINCT provider FROM snapshots) p)")
            self._db.execute(f"DELETE FROM snapshots WHERE taken_at < ? AND {latest}", (cut90,))
            self._db.execute(
                f"DELETE FROM snapshots WHERE taken_at < ? AND {latest} AND EXISTS (SELECT 1 FROM snapshots n WHERE "
                "n.provider = snapshots.provider AND n.taken_at >= snapshots.taken_at "
                "AND n.taken_at < min(?, substr(snapshots.taken_at, 1, 13) || ':99') "
                "AND (n.taken_at, n.id) > (snapshots.taken_at, snapshots.id))", (cut7, cut7))

    def _use_wal(self) -> None:
        # To switch a new database, still in rollback-journal mode, to WAL, SQLite reads its header and then takes
        # the write lock to rewrite it. It never waits to turn a read lock into a write lock (that could deadlock),
        # so while another connection holds the write lock (the other process in the middle of its own switch, say),
        # the pragma fails at once with SQLITE_BUSY, busy timeout or not. Retry it for as long as the timeout would
        # have waited. On a database already in WAL mode, the pragma only reads.
        deadline = time.monotonic() + _BUSY_TIMEOUT_MS / 1000
        while True:
            try:
                mode = self._db.execute("PRAGMA journal_mode = WAL").fetchone()[0]
                break
            except sqlite3.OperationalError as e:
                if e.sqlite_errorcode & 0xFF != sqlite3.SQLITE_BUSY or time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)
        if mode != "wal":   # SQLite keeps the old mode when it can't use WAL, as for an in-memory database
            raise sqlite3.OperationalError(f"the database cannot use WAL mode (its journal mode is {mode})")

    def _migrate(self) -> None:
        if self._user_version() >= len(MIGRATIONS):
            return
        # When the CLI and the service open a new database together, both get here. BEGIN IMMEDIATE lets one
        # migrate while the other waits; the version read again under the lock then shows the waiter the work done.
        with self._transaction():
            for version in range(self._user_version(), len(MIGRATIONS)):
                self._db.executescript(MIGRATIONS[version])
                self._db.execute(f"PRAGMA user_version = {version + 1}")

    def _user_version(self) -> int:
        return self._db.execute("PRAGMA user_version").fetchone()[0]

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        """Run the block as one BEGIN IMMEDIATE transaction, rolled back if the block raises.

        BEGIN IMMEDIATE takes the write lock up front, waiting for another writer to finish. A transaction that read
        first would have to upgrade its lock to write, and SQLite fails that at once with "database is locked" when
        another connection got the lock or wrote meanwhile.
        """
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:   # SQLite rolls back by itself after some errors
                self._db.execute("ROLLBACK")
            raise


def _snooze_time(until: str, updated_at: str | None, deleted: int) -> str:
    """Return a snooze row's time as to_iso text: when it was set (live) or cleared (a tombstone)."""
    if deleted and updated_at is not None:
        return updated_at
    return to_iso(parse_iso(until) - SNOOZE)


def _offer(row: tuple) -> Offer:
    offer_id, provider, title, expires_at, link, used, updated_at, machine_id, source = row
    return Offer(offer_id, Provider(provider), title, parse_iso(expires_at), link, bool(used), parse_iso(updated_at),
                 machine_id, source)


def _credit(row: tuple) -> Credit:
    credit_id, title, description, granted_at, expires_at, status, reset_type = row
    return Credit(credit_id, title, description, parse_iso(granted_at),
                  parse_iso(expires_at) if expires_at is not None else None, status, reset_type)


def _attempt(row: tuple) -> RedeemAttempt:
    attempt_id, credit_id, idempotency_key, state, outcome, created_at, updated_at = row
    return RedeemAttempt(attempt_id, credit_id, idempotency_key, state, outcome, parse_iso(created_at),
                         parse_iso(updated_at))


def _event(row: tuple) -> Event:
    kind, provider, window_key, at, detail, key, notify = row
    return Event(kind, Provider(provider), window_key, parse_iso(at), json.loads(detail), key, bool(notify))
