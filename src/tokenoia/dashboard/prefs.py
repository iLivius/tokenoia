"""The dashboard's Look, Theme and Transparency, kept in ~/.config/tokenoia/dashboard.json.

Not in config.toml: the user edits that one by hand, from a commented template, and rewriting it would drop the
comments. The defaults are the widget's. Reading never fails: a missing or unreadable file gives the defaults, an
invalid value resets its own key, a transparency outside 0..90 is clamped, and unknown keys are dropped. Writing is
atomic, with the file at mode 0600 in a 0700 folder, and never raises. Logs name exception types and keys, never the
file's text or path.
"""
import json
import logging
import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

from tokenoia.paths import config_dir

log = logging.getLogger(__name__)

LOOKS = ("cockpit", "bars")
THEMES = ("system", "light", "dark", "transparent")
MAX_TRANSPARENCY = 90   # the widget's slider away from the desktop


@dataclass(frozen=True)
class Prefs:
    look: str = "cockpit"
    theme: str = "system"
    transparency: int = 40   # percent, 0..MAX_TRANSPARENCY; it shows only in the Transparent theme


def prefs_path(env: Mapping[str, str]) -> Path:
    return config_dir(env) / "dashboard.json"


def load(env: Mapping[str, str]) -> Prefs:
    """Read the prefs from the file in env's config folder."""
    try:
        data = json.loads(prefs_path(env).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Prefs()
    except (OSError, ValueError, RecursionError) as e:   # ValueError: not JSON, or not UTF-8
        log.warning("The dashboard's settings can't be read (%s), so it uses the defaults", type(e).__name__)
        return Prefs()
    if not isinstance(data, dict):
        log.warning("The dashboard's settings hold no JSON object (%s), so it uses the defaults", type(data).__name__)
        return Prefs()
    defaults, values, invalid = Prefs(), {}, []
    for key, valid in (("look", lambda v: v in LOOKS), ("theme", lambda v: v in THEMES),
                       ("transparency", lambda v: isinstance(v, int) and not isinstance(v, bool))):
        if key not in data:
            continue
        if valid(data[key]):
            values[key] = data[key]
        else:
            invalid.append(key)
    if invalid:   # the keys only: the values are the file's text
        log.warning("The dashboard's settings hold invalid values, so these use their defaults: %s", ", ".join(invalid))
    if "transparency" in values:
        values["transparency"] = min(max(values["transparency"], 0), MAX_TRANSPARENCY)
    return Prefs(**{**asdict(defaults), **values})


def save(env: Mapping[str, str], prefs: Prefs) -> bool:
    """Write prefs to the file in env's config folder, atomically: to a private temporary file in the same folder,
    synced, then moved into place. Return whether that worked; a failure is logged by type, never raised."""
    path = prefs_path(env)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        text = json.dumps(asdict(prefs), indent=2) + "\n"
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp.unlink(missing_ok=True)   # one left by a crash, which may have other permissions
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with open(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception as e:   # the path is under the user's home, so only the type is logged
        log.warning("The dashboard's settings can't be saved (%s)", type(e).__name__)
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False
    return True
