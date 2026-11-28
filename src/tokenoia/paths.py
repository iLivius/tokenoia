"""Where Tokenoia keeps its files, following the XDG Base Directory spec.

Each function reads the environment it is given (os.environ by default), so tests can pass their own.
"""
import os
from collections.abc import Mapping
from pathlib import Path


def config_dir(env: Mapping[str, str] = os.environ) -> Path:
    return (_xdg(env, "XDG_CONFIG_HOME") or Path(env["HOME"], ".config")) / "tokenoia"


def config_path(env: Mapping[str, str] = os.environ) -> Path:
    return config_dir(env) / "config.toml"


def state_dir(env: Mapping[str, str] = os.environ) -> Path:
    return (_xdg(env, "XDG_STATE_HOME") or Path(env["HOME"], ".local", "state")) / "tokenoia"


def runtime_dir(env: Mapping[str, str] = os.environ) -> Path:
    """$XDG_RUNTIME_DIR/tokenoia, or run/ in the state directory when there is no runtime directory."""
    runtime = _xdg(env, "XDG_RUNTIME_DIR")
    return runtime / "tokenoia" if runtime else state_dir(env) / "run"


def db_path(env: Mapping[str, str] = os.environ) -> Path:
    return state_dir(env) / "tokenoia.db"


def state_json_path(env: Mapping[str, str] = os.environ) -> Path:
    return runtime_dir(env) / "state.json"


def claude_probe_dir(env: Mapping[str, str] = os.environ) -> Path:
    return state_dir(env) / "claude-probe"


def _xdg(env: Mapping[str, str], name: str) -> Path | None:
    # The spec says to ignore an empty or relative value, as if the variable were unset.
    value = env.get(name, "")
    return Path(value) if os.path.isabs(value) else None
