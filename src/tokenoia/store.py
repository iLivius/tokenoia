"""The SQLite store: schema, migrations and queries.

The CLI and the service use the database at the same time. So it runs in WAL mode with a busy timeout, the
connection is in autocommit mode, and each write is a single statement or an explicit BEGIN IMMEDIATE
transaction: a writer waits for the other one instead of failing with "database is locked". That holds for the
first open of a new database too: the one step there that SQLite won't wait in, the switch to WAL, is retried.

Times are stored as to_iso text (UTC, whole seconds), which sorts in time order.
"""
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from tokenoia.model import Offer, Provider
from tokenoia.timeutil import parse_iso, to_iso

_BUSY_TIMEOUT_MS = 5000   # how long a statement waits for another connection's lock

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
]

_OFFER_COLUMNS = "id, provider, title, expires_at, link, used, updated_at, machine_id, source"


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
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
        self._db.execute("BEGIN IMMEDIATE")
        try:
            for version in range(self._user_version(), len(MIGRATIONS)):
                self._db.executescript(MIGRATIONS[version])
                self._db.execute(f"PRAGMA user_version = {version + 1}")
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:   # SQLite rolls back by itself after some errors
                self._db.execute("ROLLBACK")
            raise

    def _user_version(self) -> int:
        return self._db.execute("PRAGMA user_version").fetchone()[0]


def _offer(row: tuple) -> Offer:
    offer_id, provider, title, expires_at, link, used, updated_at, machine_id, source = row
    return Offer(offer_id, Provider(provider), title, parse_iso(expires_at), link, bool(used), parse_iso(updated_at),
                 machine_id, source)
