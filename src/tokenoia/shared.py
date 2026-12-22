"""The shared folder: two machines share offers, sent reminder keys and snoozes, and agree on which one notifies.

The user syncs a folder between the machines (Syncthing or Dropbox), and each machine keeps its part in one JSON file
there, SHARED_FILE. Every item is a (kind, id) pair whose last writer wins, by updated_at and then by the larger
machine_id, and a removal is a tombstone (deleted = true) that wins the same way. So merging two copies in either
order gives the same document, and a copy that lost a sync conflict loses nothing: its items come back from the
conflict copy the sync tool leaves, or from the store of the machine that wrote them.

Each machine also writes a heartbeat with its role. A secondary notifies only while no primary heartbeat is fresh.
"""
import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from fnmatch import fnmatchcase
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tokenoia.config import ROLES, Config
from tokenoia.model import Provider, SharedItem
from tokenoia.timeutil import Clock, parse_iso, to_iso

if TYPE_CHECKING:
    from tokenoia.store import Store

log = logging.getLogger(__name__)

SHARED_FILE = "tokenoia-shared.json"
HEARTBEAT_EVERY = timedelta(minutes=5)
HEARTBEAT_STALE = timedelta(minutes=15)
STARTUP_HOLD = timedelta(minutes=2)
SENT_KEEP = timedelta(days=30)

VERSION = 1
KINDS = ("offer", "sent", "snooze")
# The copies Syncthing and Dropbox leave beside the file when two machines changed it at once.
_STEM = SHARED_FILE.removesuffix(".json")
CONFLICT_PATTERNS = (f"{_STEM}.sync-conflict-*.json", f"{_STEM} (*conflicted copy*).json")


@dataclass
class SharedDoc:
    items: dict[tuple[str, str], SharedItem] = field(default_factory=dict)
    heartbeats: dict[str, tuple[str, datetime]] = field(default_factory=dict)   # machine id → (role, at)


def merge(a: SharedDoc, b: SharedDoc) -> SharedDoc:
    """Merge two documents: per item the last writer wins, and per machine the newest heartbeat.

    An item wins by updated_at, then by the larger machine_id. Items equal in both (the same machine wrote two
    versions in one second) are settled by their contents, so the merge never depends on the order of a and b.
    """
    items = dict(a.items)
    for key, item in b.items.items():
        if key not in items or _rank(item) > _rank(items[key]):
            items[key] = item
    heartbeats = dict(a.heartbeats)
    for machine, (role, at) in b.heartbeats.items():
        if machine not in heartbeats or (at, role) > heartbeats[machine][::-1]:
            heartbeats[machine] = (role, at)
    return SharedDoc(items, heartbeats)


def is_shared_name(name: str) -> bool:
    """Return whether a file name in the folder is the shared file or one of its conflict copies."""
    return name == SHARED_FILE or any(fnmatchcase(name, pattern) for pattern in CONFLICT_PATTERNS)


def read_shared(path: Path) -> SharedDoc | None:
    """Read a shared file. Return None when it is missing or doesn't parse, or when it is of another version.

    An entry of a version 1 file that doesn't validate is skipped, with a warning, and the rest is kept.
    """
    try:
        return _load(path)[0]
    except _NewerVersion:
        return None


def write_shared(path: Path, doc: SharedDoc, machine_id: str) -> None:
    """Write doc to path atomically: to a private temporary file of this machine, synced, then moved into place."""
    tmp = path.with_name(f".{SHARED_FILE}.{machine_id}.tmp")
    tmp.unlink(missing_ok=True)   # one left by a crash, which may have other permissions
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with open(fd, "w", encoding="utf-8") as f:
            f.write(_dumps(doc))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def should_notify(config: Config, doc: SharedDoc | None, now: datetime, *, machine_id: str | None = None) -> bool:
    """Return whether this machine shows notifications now.

    Never while muted. A primary always does, and so does a secondary without a shared folder. A secondary with one
    does only when no primary heartbeat is in doc, or the newest one is more than HEARTBEAT_STALE old. The heartbeats
    of machine_id, this machine, don't count: one switched from primary to secondary never waits on its own.
    """
    if config.mute_notifications:
        return False
    if config.role == "primary" or config.shared_folder is None:
        return True
    heartbeats = doc.heartbeats.items() if doc is not None else ()
    beats = [at for machine, (role, at) in heartbeats if role == "primary" and machine != machine_id]
    return not beats or now - max(beats) > HEARTBEAT_STALE


class SharedSync:
    """This machine's side of the shared folder: pull() takes the file in, push() writes this machine's part out.

    doc is the last merged document: the file, its conflict copies and this machine's heartbeat, plus the heartbeats
    of the doc before it. Carried forward, a primary's heartbeat survives a file that stops parsing; the merge keeps
    the newest heartbeat per machine, so that never makes one older. It is None until a file has been read or built.

    A muted machine (muted, from mute_notifications) sends no heartbeat: beat() only pushes. Mute silences this
    machine, not the other one too, which a primary heartbeat would gate.
    """

    def __init__(self, folder: Path, store: "Store", machine_id: str, role: str, clock: Clock, *,
                 muted: bool = False) -> None:
        self._folder = folder
        self._path = folder / SHARED_FILE
        self._store = store
        self._machine_id = machine_id
        self._role = role
        self._clock = clock
        self._muted = muted
        self._heartbeat: tuple[str, datetime] | None = None   # this machine's last heartbeat
        self._doc: SharedDoc | None = None
        self._newer_file = False   # whether the last push found a file of a newer version
        self._write_problem: str | None = None   # why the last push couldn't write, logged once until it can

    @property
    def doc(self) -> SharedDoc | None:
        return self._doc

    @property
    def machine_id(self) -> str:
        return self._machine_id

    def pull(self) -> int:
        """Apply the file and its conflict copies to the store, then push(). Return how many local items changed.

        The conflict copies stay: another machine may not have pulled them yet.
        """
        copies = [doc for doc in map(read_shared, self._conflict_copies()) if doc is not None]
        remote = SharedDoc()
        for doc in (read_shared(self._path), *copies):
            if doc is not None:
                remote = merge(remote, doc)
        changed = sum(self._store.apply_sync_item(item) for item in remote.items.values())
        if changed:
            log.info("Took %d change(s) from the shared folder", changed)
        self._doc = merge(merge(self._known_heartbeats(), remote), self._local())
        self.push()
        return changed

    def push(self) -> None:
        """Merge this machine's items and last heartbeat into the file, and write it when that changes it.

        The heartbeats of doc go along, so writing over a file that doesn't parse keeps the heartbeats known here.
        Sent keys older than SENT_KEEP are dropped. A file of a newer version is never written over: an older build
        would erase what the newer one wrote. A missing shared folder is made, mode 0700, when its parent exists.
        """
        try:
            current, text = _load(self._path)
        except _NewerVersion:
            if not self._newer_file:
                log.warning("The shared file comes from a newer version of Tokenoia: leaving it as it is")
            self._newer_file = True
            return
        self._newer_file = False
        merged = merge(merge(current or SharedDoc(), self._local()), self._known_heartbeats())
        cutoff = self._clock.now() - SENT_KEEP
        merged.items = {key: item for key, item in merged.items.items()
                        if item.kind != "sent" or item.updated_at >= cutoff}
        self._doc = merged
        if _dumps(merged) == text:
            return
        if not self._folder.is_dir():
            try:
                self._folder.mkdir(mode=0o700)   # never its parents: those are the sync tool's to make
            except FileNotFoundError:
                return self._cant_write("The shared folder's parent folder doesn't exist, so nothing is shared: is "
                                        "your sync tool set up? Tokenoia makes the shared folder itself once its "
                                        "parent is there")
            except OSError as e:
                return self._cant_write(f"The shared folder can't be made: {e.strerror}")
        try:
            write_shared(self._path, merged, self._machine_id)
        except OSError as e:
            return self._cant_write(f"The shared file can't be written: {e.strerror}")
        if self._write_problem is not None:
            log.info("The shared file can be written again")
            self._write_problem = None

    def _cant_write(self, problem: str) -> None:
        """Log problem, unless it is the one the last push logged: a push comes every minute."""
        if problem != self._write_problem:
            log.warning("%s", problem)
        self._write_problem = problem

    def beat(self) -> None:
        """Record this machine's heartbeat, with its role and the current time, and push() it. Muted, only push()."""
        if not self._muted:
            self._heartbeat = (self._role, self._clock.now())
        self.push()

    def _local(self) -> SharedDoc:
        """Return this machine's items, with its machine id on those the store keeps without one, and heartbeat."""
        items = {}
        for item in self._store.export_sync_items():
            if not item.machine_id:
                item = replace(item, machine_id=self._machine_id)
            items[item.kind, item.id] = item
        heartbeats = {self._machine_id: self._heartbeat} if self._heartbeat is not None else {}
        return SharedDoc(items, heartbeats)

    def _known_heartbeats(self) -> SharedDoc:
        return SharedDoc(heartbeats=dict(self._doc.heartbeats) if self._doc is not None else {})

    def _conflict_copies(self) -> list[Path]:
        return sorted({p for pattern in CONFLICT_PATTERNS for p in self._folder.glob(pattern)})


class _NewerVersion(Exception):
    """The file is of a version above VERSION."""


def _rank(item: SharedItem) -> tuple:
    return item.updated_at, item.machine_id, item.deleted, json.dumps(item.data, sort_keys=True)


def _dumps(doc: SharedDoc) -> str:
    items = [{"kind": i.kind, "id": i.id, "data": i.data, "updated_at": to_iso(i.updated_at),
              "machine_id": i.machine_id, "deleted": i.deleted} for _, i in sorted(doc.items.items())]
    heartbeats = {machine: {"role": role, "at": to_iso(at)} for machine, (role, at) in sorted(doc.heartbeats.items())}
    return json.dumps({"version": VERSION, "items": items, "heartbeats": heartbeats}, sort_keys=True,
                      ensure_ascii=False) + "\n"


def _load(path: Path) -> tuple[SharedDoc | None, str | None]:
    """Return the file's document and its text: (None, None) when missing, (None, text) when it doesn't parse.

    Raises _NewerVersion for a file of a newer version.
    """
    what = "The shared file" if path.name == SHARED_FILE else "A conflict copy of the shared file"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, None
    except (OSError, UnicodeDecodeError) as e:
        log.warning("%s can't be read: %s", what, getattr(e, "strerror", None) or type(e).__name__)
        return None, None
    try:
        data = json.loads(text)
    except ValueError:
        log.warning("%s doesn't parse as JSON: ignoring it", what)
        return None, text
    version = data.get("version") if isinstance(data, dict) else None
    if isinstance(version, int) and not isinstance(version, bool) and version > VERSION:
        raise _NewerVersion
    if version != VERSION or isinstance(version, bool) or not isinstance(data.get("items"), list) \
            or not isinstance(data.get("heartbeats"), dict):
        log.warning("%s is not a version %d document: ignoring it", what, VERSION)
        return None, text
    doc, skipped = SharedDoc(), 0
    for raw in data["items"]:
        try:
            item = _item(raw)
        except (KeyError, TypeError, ValueError):
            skipped += 1
            continue
        doc = merge(doc, SharedDoc({(item.kind, item.id): item}))
    for machine, raw in data["heartbeats"].items():
        try:
            _check(isinstance(raw, dict) and raw["role"] in ROLES)
            doc = merge(doc, SharedDoc(heartbeats={machine: (raw["role"], _time(raw["at"]))}))
        except (KeyError, TypeError, ValueError):
            skipped += 1
    if skipped:
        log.warning("%s holds %d invalid entr%s: skipped", what, skipped, "y" if skipped == 1 else "ies")
    return doc, text


def _check(ok: bool) -> None:
    if not ok:
        raise ValueError("invalid")


def _str(value: Any, empty: bool = True) -> str:
    _check(isinstance(value, str) and (empty or value != ""))
    return value


def _time(value: Any) -> datetime:
    """Parse a to_iso-like timestamp to whole seconds; a naive or malformed one raises ValueError."""
    return parse_iso(_str(value)).replace(microsecond=0)


def _iso(value: Any) -> str:
    return to_iso(_time(value))


def _offer_data(d: dict[str, Any]) -> dict[str, Any]:
    _check(d["provider"] in {p.value for p in Provider} and isinstance(d["used"], bool)
           and (d["link"] is None or isinstance(d["link"], str)))
    return {"provider": d["provider"], "title": _str(d["title"]), "expires_at": _iso(d["expires_at"]),
            "link": d["link"], "used": d["used"], "source": _str(d["source"])}


_DATA: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "offer": _offer_data,
    "sent": lambda d: {"at": _iso(d["at"])},
    "snooze": lambda d: {"until": _iso(d["until"])},
}


def _item(raw: Any) -> SharedItem:
    _check(isinstance(raw, dict) and raw["kind"] in KINDS and isinstance(raw["data"], dict))
    deleted = raw.get("deleted", False)
    _check(isinstance(deleted, bool))
    return SharedItem(raw["kind"], _str(raw["id"], empty=False), _DATA[raw["kind"]](raw["data"]),
                      _time(raw["updated_at"]), _str(raw["machine_id"]), deleted)
