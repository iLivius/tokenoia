"""The state document: what the service knows now, as JSON-ready data.

The service writes it to state.json, which the CLI reads while the service is down, and serves it over D-Bus
(GetSnapshot and SnapshotChanged). It never contains an account, not even its hash.
"""
import json
import os
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from tokenoia.model import Credit, Offer, Provider, ProviderSnapshot, snapshot_to_dict
from tokenoia.timeutil import to_iso

VERSION = 1


def build_state(snapshots: Mapping[Provider, ProviderSnapshot | None], credits: Sequence[Credit],
                offers: Sequence[Offer], warnings: Sequence[dict], role: str, now: datetime, *,
                providers: Collection[Provider] = tuple(Provider)) -> dict:
    """Return the state document.

    It covers providers, the ones switched on; a switched-off provider has no key at all. A provider with no snapshot
    yet, or none in snapshots, is None. credits is the store's list (store.list_credits()): it replaces the Codex
    snapshot's own credits, while credits_available stays the snapshot's.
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
        sections[provider.value] = section
    return {
        "version": VERSION,
        "generated_at": to_iso(now),
        "role": role,
        "providers": sections,
        "offers": [{"id": o.id, "provider": o.provider.value, "title": o.title, "expires_at": to_iso(o.expires_at),
                    "link": o.link, "used": o.used} for o in offers],
        "warnings": [dict(w) for w in warnings],
    }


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

