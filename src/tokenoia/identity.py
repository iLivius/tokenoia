"""Hashed identities: an id for this machine, and keys for accounts.

Both are SHA-256 hashes with a fixed prefix, not salted, cut to 16 hex characters, so the raw values are never
stored or shared.
"""
import os
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from tokenoia.paths import state_dir


def machine_id(path: Path = Path("/etc/machine-id"), fallback: Path | None = None) -> str:
    """Return a stable id for this machine, hashed from path.

    When path is missing or empty, the id is hashed from fallback (state_dir()/machine-id by default) instead,
    which gets a random id the first time.
    """
    contents = _read_stripped(path)
    if not contents:
        if fallback is None:
            fallback = state_dir() / "machine-id"
        contents = _read_stripped(fallback)
        # An empty fallback (an interrupted first write) would hash to the same id on every such machine.
        if not contents:
            contents = uuid4().hex.encode()
            fallback.parent.mkdir(mode=0o700, parents=True, exist_ok=True)   # the state folder, private
            fd = os.open(fallback, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_CLOEXEC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(contents + b"\n")
    return sha256(b"tokenoia:" + contents).hexdigest()[:16]


def hash_account(raw: str) -> str:
    """Return the key for a stable account id. Pass only such an id, never an email."""
    return sha256(b"tokenoia-account:" + raw.encode()).hexdigest()[:16]


def _read_stripped(path: Path) -> bytes:
    try:
        return path.read_bytes().strip()
    except FileNotFoundError:
        return b""
