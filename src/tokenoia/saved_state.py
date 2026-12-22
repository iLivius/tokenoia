"""The saved state document, for a client that finds the service down: `tokenoia status` and the dashboard.

It is built from tokenoia.db, where the service keeps its readings, credits and offers, and where the CLI writes the
offers it edits while the service is down. state.json, which the service writes at every publish, stands in only when
the database is missing, can't be read or holds no reading or offer yet: it lives in the runtime folder, which every
logout and reboot empties. Either way the document is marked stale and its view is built for the current time and
config, so `tokenoia status --json` and the dashboard show the same thing. Nothing here logs.
"""
import json
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from datetime import datetime
from pathlib import Path

from tokenoia.config import Config, ConfigError, load_config
from tokenoia.model import Provider
from tokenoia.paths import config_path, db_path, state_json_path
from tokenoia.state_doc import build_state, build_view_or_none
from tokenoia.store import Store
from tokenoia.timeutil import to_iso


def build_saved(store: Store, config: Config, now: datetime) -> dict | None:
    """Return the state document the service would publish from store with config at now, but saved: with "stale":
    true, no warnings, and a generated_at that is the time of the newest reading it shows. None when it would show
    neither a reading nor an offer, as from a database that `tokenoia offers list` made before the service's first
    read: such a document holds no saved data, and nothing in it has a time to date it by.

    The inputs are the ones Service._state_doc gives build_state, so the two show the same readings, credits and offers,
    and the view is built for now in the system's zone, as the service's (run_service gives it no zone). The warnings,
    about old Claude Code copies, come from a scan that runs each copy found: none is known without the service.

    generated_at dates the readings, as `tokenoia status` says "showing data saved N ago" from it and the dashboard
    "Updated N ago": an offer changed since doesn't make them newer. A document that shows no reading takes its newest
    offer's change instead.
    """
    providers = [p for p in Provider if config.enabled(p)]
    latest = {p: store.latest_snapshot(p) for p in providers}
    last_good = {p: store.latest_snapshot(p, healthy_only=True)
                 for p, s in latest.items() if s is not None and not s.health.ok}
    offers = store.list_offers()
    taken = [s.taken_at for s in (*latest.values(), *last_good.values()) if s is not None]
    if not taken and not offers:   # the credits show only with a Codex reading, so there is nothing at all
        return None
    doc = build_state(latest, store.list_credits(), offers, [], config.role, now, providers=providers,
                      last_good=last_good, thresholds=config.thresholds)
    doc["generated_at"] = to_iso(max(taken or [o.updated_at for o in offers]))
    return {**doc, "stale": True}


def rebuild_saved(doc: dict, env: Mapping[str, str], now: datetime) -> tuple[dict, str | None]:
    """Return a copy of doc, a saved state document, with "stale": true and its view rebuilt for now; and None.

    The saved view's countdowns and levels are as old as the file, so the view is built again with the thresholds of
    the config in env (build_view_or_none: null when that fails). An invalid config keeps the saved view, and its
    ConfigError's text, the line the CLI prints for it, comes second instead of None.
    """
    try:
        config = load_config(config_path(env))
    except ConfigError as e:
        return {**doc, "stale": True}, str(e)
    doc = {**doc, "view": build_view_or_none(doc, config.thresholds, now)}
    return {**doc, "stale": True}, None


def load_saved_document(env: Mapping[str, str], now: datetime) -> tuple[dict | None, str | None]:
    """Return the saved state document in env, its view built for now, and None or the config's problem; or (None,
    None) when there is no saved data: no state.json, and no database or one that holds no reading or offer yet.

    The document comes from tokenoia.db (_from_db) when it exists, can be read and shows a reading or an offer, and
    from state.json (rebuild_saved) otherwise: a database that shows neither (build_saved) counts as none, so status
    says there is no saved data, with the hint to start the service, rather than "saved <1 min ago". A database that
    can't be read, with no state.json to stand in, raises its error (sqlite3.Error or OSError); so does state.json with
    OSError (the file can't be read) or ValueError (it holds no JSON object). They are the caller's.
    """
    path = db_path(env)
    db_error: Exception | None = None
    if path.exists():   # Store() creates a missing database, and its folder: never one just to read it
        try:
            if (saved := _from_db(path, env, now)) is not None:
                return saved
        except (OSError, sqlite3.Error) as e:
            db_error = e
    try:
        text = state_json_path(env).read_text(encoding="utf-8")
    except FileNotFoundError:
        if db_error is not None:
            raise db_error from None   # saved data that can't be read isn't "no saved data"
        return None, None
    doc = json.loads(text)
    if not isinstance(doc, dict):
        raise ValueError("The saved state isn't a JSON object.")
    return rebuild_saved(doc, env, now)


def _from_db(path: Path, env: Mapping[str, str], now: datetime) -> tuple[dict, str | None] | None:
    """Return build_saved of the database at path with the config in env, and None; or None when it shows nothing. An
    invalid config gives way to the defaults, so the readings and offers still show, and its ConfigError's text, the
    line the CLI prints for it, comes second instead of None."""
    try:
        config, problem = load_config(config_path(env)), None
    except ConfigError as e:
        config, problem = Config(), str(e)
    # Opening the store migrates a database that an older Tokenoia made, as the offers commands do too.
    with closing(Store(path)) as store:
        doc = build_saved(store, config, now)
    return None if doc is None else (doc, problem)
