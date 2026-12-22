"""Find the official claude and codex binaries, read their versions, and apply the Claude Code version floor.

Only copies that can run count. Leftovers that nothing runs (old native versions, superseded or uninstalled editor
extension folders) are skipped, because updating can't clear them (design 7.3).
"""
import contextlib
import json
import os
import platform
import re
import shutil
import subprocess
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

CLAUDE_FLOOR = (2, 1, 329)

# A --version probe gets SIGTERM after VERSION_TIMEOUT seconds, then has TERM_TIMEOUT seconds to exit. Both are read at
# call time.
VERSION_TIMEOUT = 10.0
TERM_TIMEOUT = 5.0

# The editors whose extension folders are searched, in this order: (folder under HOME, source label).
_EDITORS = ((".vscode", "vscode"), (".vscode-insiders", "vscode-insiders"), (".vscode-oss", "vscodium"),
            (".cursor", "cursor"))
# platform.machine() -> (the editors' name for the target, in an extension folder's -linux-<target> suffix, and Codex's
# name for it, in the extension's bin/linux-<machine> folder). Another machine has no editor copies Tokenoia knows.
_TARGETS = {"x86_64": ("x64", "x86_64"), "aarch64": ("arm64", "aarch64")}
_SCRUBBED = frozenset({"RUST_LOG", "RUST_BACKTRACE", "DEBUG", "ANTHROPIC_LOG"})
_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")

# cached_run_version's successful outputs by (path, st_mtime); failed probes are not cached. The resolvers call it from worker threads (asyncio.to_thread).
_version_cache: dict[tuple[Path, float], str] = {}
_version_cache_lock = threading.Lock()


@dataclass(frozen=True)
class FoundBinary:
    """A copy of claude or codex: its path, its version (None when unknown) and where it was found."""
    path: Path
    version: tuple[int, ...] | None
    source: str


def parse_version(text: str) -> tuple[int, ...] | None:
    """Return the first x.y.z version in text as numbers, or None."""
    match = _VERSION.search(text)
    return tuple(int(part) for part in match.groups()) if match else None


def child_env(env: Mapping[str, str], binary: Path | None = None) -> dict[str, str]:
    """Return a copy of env for a child process, without the variables that turn on the CLIs' debug output.

    With binary, its folder goes first on PATH when PATH doesn't hold it: npm's copy under nvm starts with
    `#!/usr/bin/env node`, and its node sits beside it, on no PATH the service has.
    """
    child = {name: value for name, value in env.items() if name not in _SCRUBBED}
    if binary is not None:
        folder, path = str(binary.parent), child.get("PATH", "")
        if folder not in path.split(os.pathsep):
            child["PATH"] = folder + os.pathsep + path if path else folder
    return child


def run_version(path: Path) -> str | None:
    """Run path --version with stdin closed, and return its stripped output.

    Return None when it can't start or exits non-zero, or when it still runs after VERSION_TIMEOUT seconds: it then
    gets SIGTERM and TERM_TIMEOUT seconds to exit. It is never sent SIGKILL, so a child that ignores SIGTERM is left
    running.
    """
    try:
        proc = subprocess.Popen([str(path), "--version"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=child_env(os.environ, path))
    except OSError:
        return None
    try:
        out, _ = proc.communicate(timeout=VERSION_TIMEOUT)
    except subprocess.TimeoutExpired:
        proc.terminate()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=TERM_TIMEOUT)
        proc.stdout.close()
        return None
    return out.decode("utf-8", "replace").strip() if proc.returncode == 0 else None


def cached_run_version(path: Path) -> str | None:
    """Return run_version(path), cached by path and modification time (os.stat follows symlinks).

    Return None, without caching it, when path can't be stat'ed: the file is gone. Only successful probes are cached:
    when run_version returns None (spawn error, non-zero exit, timeout) so does this, and the next call probes again.
    """
    try:
        key = (path, os.stat(path).st_mtime)
    except OSError:
        return None
    with _version_cache_lock:
        if key in _version_cache:
            return _version_cache[key]
    output = run_version(path)   # outside the lock: the probe can take VERSION_TIMEOUT + TERM_TIMEOUT seconds
    if output is not None:
        with _version_cache_lock:
            _version_cache[key] = output
    return output


def npm_prefixes(home: Path, env: Mapping[str, str]) -> list[Path]:
    """Return the npm prefixes to search for Claude Code and Codex, in order.

    They are $NPM_CONFIG_PREFIX when it is set and not empty, ~/.npm-global, ~/.local, /usr/local, /usr, then each
    Node version that nvm installed.
    """
    prefixes = [Path(env["NPM_CONFIG_PREFIX"])] if env.get("NPM_CONFIG_PREFIX") else []
    prefixes += [home / ".npm-global", home / ".local", Path("/usr/local"), Path("/usr")]
    return prefixes + sorted((home / ".nvm" / "versions" / "node").glob("*"))


def find_claude_binaries(home: Path, path_env: str, run_version: Callable[[Path], str | None] = cached_run_version,
                         prefixes: Sequence[Path] | None = None) -> list[FoundBinary]:
    """Return every Claude Code copy that can run, in the order found. An empty list means none is installed.

    The order is: claude on path_env (otherwise the newest native version), the newest extension folder of each
    editor, then the npm installs under prefixes (None means npm_prefixes(home, os.environ)). A copy reached twice,
    by its resolved path, is listed once, as found first. A PATH copy whose target's name holds no version gets its
    version from run_version.
    """
    found: list[FoundBinary] = []
    seen: set[Path] = set()

    def add(binary: FoundBinary | None) -> None:
        if binary and (resolved := binary.path.resolve()) not in seen:
            seen.add(resolved)
            found.append(binary)

    if on_path := shutil.which("claude", path=path_env):
        path = Path(on_path).absolute()   # a relative PATH entry would break once a helper runs in another folder
        version = parse_version(path.resolve().name)
        if version is None and (output := run_version(path)) is not None:
            version = parse_version(output)
        add(FoundBinary(path, version, "path"))
    else:
        versions = home / ".local" / "share" / "claude" / "versions"
        add(_newest(((parse_version(name), versions / name) for name in _names(versions)), "native"))
    for copy in _extension_copies(home, "anthropic.claude-code-", "resources/native-binary/claude"):
        add(copy)
    for prefix in npm_prefixes(home, os.environ) if prefixes is None else prefixes:
        package = prefix / "lib" / "node_modules" / "@anthropic-ai" / "claude-code"
        entry = prefix / "bin" / "claude"
        if _is_executable(entry) and entry.resolve().is_relative_to(package.resolve()):
            add(FoundBinary(entry, _package_version(package / "package.json"), "npm"))
    return found


def pick_claude(found: list[FoundBinary], floor: tuple[int, ...] = CLAUDE_FLOOR) -> FoundBinary | None:
    """Return the newest copy at or above floor, or None. Of equal versions, the copy found first wins."""
    return max((b for b in found if b.version is not None and b.version >= floor), key=lambda b: b.version,
               default=None)


def newest_copy(found: list[FoundBinary]) -> FoundBinary | None:
    """Return the copy with the highest version, whatever it is, or None. Unknown versions count as oldest; of equal
    versions, the copy found first wins."""
    return max(found, key=lambda b: (b.version is not None, b.version or ()), default=None)


def older_claude_copies(found: list[FoundBinary], floor: tuple[int, ...] = CLAUDE_FLOOR) -> list[FoundBinary]:
    """Return the copies whose known version is below floor, in the order found."""
    return [b for b in found if b.version is not None and b.version < floor]


def find_codex_binary(home: Path, path_env: str, prefixes: Sequence[Path] | None = None) -> FoundBinary | None:
    """Return codex on path_env, otherwise the highest-versioned copy of the editor extensions' and of npm's under
    prefixes (None means npm_prefixes(home, os.environ)), or None when there is none.

    A PATH copy's version is None: Codex has no version floor, so it isn't run. Of equal versions, an extension copy
    wins over npm's, and the editor searched first over the others; an npm copy without a version counts as oldest.
    """
    if on_path := shutil.which("codex", path=path_env):
        return FoundBinary(Path(on_path).absolute(), None, "path")
    target = _TARGETS.get(platform.machine())
    copies = _extension_copies(home, "openai.chatgpt-", f"bin/linux-{target[1]}/codex") if target else []
    for prefix in npm_prefixes(home, os.environ) if prefixes is None else prefixes:
        package = prefix / "lib" / "node_modules" / "@openai" / "codex"
        entry = prefix / "bin" / "codex"
        if _is_executable(entry) and entry.resolve().is_relative_to(package.resolve()):
            copies.append(FoundBinary(entry, _package_version(package / "package.json"), "npm"))
    return max(copies, key=lambda b: (b.version is not None, b.version or ()), default=None)


def _extension_copies(home: Path, prefix: str, binary: str) -> list[FoundBinary]:
    """Return the newest copy of binary in each editor's extensions folder, in editor order.

    A copy lives in a <prefix><version>-linux-<target> folder, whose name gives its version; target is this machine's
    (_TARGETS). It counts only when it is executable and the editor's .obsolete file doesn't list its folder (as
    uninstalled or superseded).
    """
    if (target := _TARGETS.get(platform.machine())) is None:
        return []
    suffix = f"-linux-{target[0]}"
    copies = []
    for folder, label in _EDITORS:
        extensions = home / folder / "extensions"
        obsolete = _obsolete(extensions / ".obsolete")
        names = [n for n in _names(extensions) if n.startswith(prefix) and n.endswith(suffix) and n not in obsolete]
        newest = _newest(((parse_version(n[len(prefix):-len(suffix)]), extensions / n / binary) for n in names),
                         label)
        if newest:
            copies.append(newest)
    return copies


def _newest(candidates: Iterable[tuple[tuple[int, ...] | None, Path]], source: str) -> FoundBinary | None:
    """Return the executable candidate with the highest version, skipping unversioned ones. Ties go to the first."""
    best: FoundBinary | None = None
    for version, path in candidates:
        if version is not None and (best is None or version > best.version) and _is_executable(path):
            best = FoundBinary(path, version, source)
    return best


def _names(folder: Path) -> list[str]:
    """Return the names in folder, sorted, or none when it can't be listed."""
    try:
        return sorted(os.listdir(folder))
    except OSError:
        return []


def _is_executable(path: Path) -> bool:
    """Whether path is a regular file (after following symlinks) that this process may execute."""
    return path.is_file() and os.access(path, os.X_OK)


def _obsolete(path: Path) -> set[str]:
    """Return the folder names in an editor's .obsolete file, a JSON object keyed by them.

    A file that is missing or can't be read or parsed, or that holds something other than an object, counts as empty.
    """
    data = _read_json(path)
    return set(data) if isinstance(data, dict) else set()


def _package_version(path: Path) -> tuple[int, ...] | None:
    """Return the version in an npm package.json, or None when it has none that parses."""
    data = _read_json(path)
    version = data.get("version") if isinstance(data, dict) else None
    return parse_version(version) if isinstance(version, str) else None


def _read_json(path: Path) -> object:
    """Return the JSON value in path, or None when the file can't be read or parsed."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
