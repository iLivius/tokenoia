"""The state document: what the service knows now, as JSON-ready data.

The service serves it over D-Bus (GetSnapshot and SnapshotChanged) and writes it to state.json. While the service is
down, `tokenoia status` and the dashboard build it from the store instead, and read state.json only when the store has
nothing to give (saved_state). It never contains an account, not even its hash.
"""
import json
import logging
import os
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, tzinfo
from pathlib import Path

from tokenoia.model import Credit, Offer, Provider, ProviderSnapshot, snapshot_to_dict
from tokenoia.timeutil import to_iso
from tokenoia.view import build_view

log = logging.getLogger(__name__)

VERSION = 1


def build_state(snapshots: Mapping[Provider, ProviderSnapshot | None], credits: Sequence[Credit],
                offers: Sequence[Offer], warnings: Sequence[dict], role: str, now: datetime, *,
                providers: Collection[Provider] = tuple(Provider),
                last_good: Mapping[Provider, ProviderSnapshot | None] = {},
                thresholds: Sequence[int] = (80, 95), tz: tzinfo | None = None) -> dict:
    """Return the state document.

    It covers providers, the ones switched on; a switched-off provider has no key at all. A provider with no snapshot
    yet, or none in snapshots, is None. credits is the store's list (store.list_credits()): it replaces the Codex
    snapshot's own credits, while credits_available stays the snapshot's.

    Every section has "last_good": the latest healthy reading ({taken_at, data_as_of, windows}) from last_good, when
    the section's health isn't ok, and null otherwise. "view" is build_view of the finished document, with thresholds
    and tz (None: the system's zone), or null when that fails (build_view_or_none).
    """
    sections = {}
    for provider in Provider:
        if provider not in providers:
            continue
        snapshot = snapshots.get(provider)
        if snapshot is None:
            sections[provider.value] = None
            continue
        if provider is Provider.CODEX:
            snapshot = replace(snapshot, credits=tuple(credits))
        section = snapshot_to_dict(snapshot, include_account=False)
        del section["provider"]   # the key it is filed under
        section["last_good"] = _last_good(last_good.get(provider)) if not snapshot.health.ok else None
        sections[provider.value] = section
    doc = {
        "version": VERSION,
        "generated_at": to_iso(now),
        "role": role,
        "providers": sections,
        "offers": [{"id": o.id, "provider": o.provider.value, "title": o.title, "expires_at": to_iso(o.expires_at),
                    "link": o.link, "used": o.used} for o in offers],
        "warnings": [dict(w) for w in warnings],
    }
    doc["view"] = build_view_or_none(doc, thresholds, now, tz)
    return doc


def build_view_or_none(doc: dict, thresholds: Sequence[int], now: datetime, tz: tzinfo | None = None) -> dict | None:
    """build_view, or None when it raises: state.json, GetSnapshot and every publish need the document, and neither a
    bug in the view nor an odd reading (Python's json takes NaN and Infinity, which the view can't round) may stop
    them. The tray, the widget and the CLI do without a view. The log names the exception's type only."""
    try:
        return build_view(doc, thresholds, now, tz)
    except Exception as e:
        log.warning("The view can't be built (%s)", type(e).__name__)
        return None


def _last_good(snapshot: ProviderSnapshot | None) -> dict | None:
    """The part of a healthy snapshot that an errored section keeps showing, or None when there is none."""
    if snapshot is None:
        return None
    d = snapshot_to_dict(snapshot, include_account=False)
    return {"taken_at": d["taken_at"], "data_as_of": d["data_as_of"], "windows": d["windows"]}


def write_state_json(path: Path, doc: dict) -> None:
    """Write doc to path atomically: to a private temporary file in the same folder, synced, then moved into place.

    The folder is made (mode 0700) when missing. The file has mode 0600.
    """
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    text = json.dumps(doc, ensure_ascii=False)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.unlink(missing_ok=True)   # one left by a crash, which may have other permissions
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with open(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise

