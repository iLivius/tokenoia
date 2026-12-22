"""The tokenoia command.

Exit codes: 0 for success, which for dashboard means the window closed or a running one took the request; 1 for an
unknown offer id, when the service is already running, when status and refresh can't get an answer, when login finds
no Claude Code or can't start it, or when the dashboard can't start (PySide6 or a Qt Quick module missing); 2 for
invalid input (argparse's usage errors and an invalid config file included). login otherwise exits with the status of
Claude Code's own sign-in.
"""
import argparse
import contextlib
import json
import os
import signal
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from typing import TextIO
from uuid import uuid4

from tokenoia import full_version
from tokenoia.config import Config, ConfigError, load_config
from tokenoia.identity import machine_id
from tokenoia.model import Offer, Provider
from tokenoia.paths import config_path, db_path, state_dir
from tokenoia.providers.binaries import child_env, find_claude_binaries, newest_copy, pick_claude
from tokenoia.saved_state import load_saved_document
from tokenoia.store import Store
from tokenoia.timeutil import Clock, SystemClock, format_countdown, format_local, format_utc, parse_iso

TITLE_ERROR = "The title must not be empty"
NOT_RUNNING_HINT = "Start it with: systemctl --user start tokenoia"
NO_CLAUDE_HINT = ("Tokenoia found no Claude Code. Install Claude Code (the claude command) or the Claude Code "
                  "extension for VS Code, then run tokenoia login claude again.")
BUS_TIMEOUT_MS = 10_000
STATUS_TIMEOUT = 10.0   # seconds for claude auth status to answer
# The problems the next read doesn't solve by itself: a refresh that must wait says what they are instead.
_WAIT_WONT_FIX = frozenset({"no-binary", "update-claude", "update-codex"})


@dataclass(frozen=True)
class _Context:
    clock: Clock
    env: Mapping[str, str]
    out: TextIO
    err: TextIO
    bus_call: Callable[[str, tuple], object]


def main(argv: list[str] | None = None, *, clock: Clock = SystemClock(), env: Mapping[str, str] = os.environ,
         out=sys.stdout, err=sys.stderr, bus_call: Callable[[str, tuple], object] | None = None) -> int:
    """Run the command in argv (sys.argv[1:] by default) and return its exit status. All output goes to out and err.

    bus_call(method, args) calls a method of io.github.tokenoia.Service1 on the session bus and returns the reply
    (the single value of a one-value reply, otherwise the tuple). It raises ConnectionError when the service isn't
    there. Tests pass a stub; the default never starts the service.
    """
    # argparse writes to sys.stdout and sys.stderr, then calls sys.exit(): send its output to out and err, and
    # return its exit status (0 after --help, 2 for a usage error).
    with redirect_stdout(out), redirect_stderr(err):
        try:
            args = _parser(_expiry_example(clock.now())).parse_args(argv)
        except SystemExit as e:
            return int(e.code or 0)
    ctx = _Context(clock, env, out, err, bus_call or _session_bus_call)
    if args.handler is _service:
        return args.handler(args, ctx)
    try:
        return args.handler(args, ctx)
    except sqlite3.OperationalError as e:
        # Busy is mostly the service's write lock, held past the busy timeout. Anything else, such as a folder that
        # can't be written or a full disk, lasts: waiting won't help. One raised by hand, as Store's, has no code.
        if (getattr(e, "sqlite_errorcode", None) or 0) & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            print(f"tokenoia: the saved data is busy ({e}). Try again in a moment.", file=err)
        else:
            print(f"tokenoia: the saved data can't be used ({e})", file=err)
        return 1


def _parser(example: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tokenoia", description="Claude Code and Codex usage on the Linux desktop.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {full_version()}")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)

    offers = commands.add_parser("offers", help="keep track of offers that expire, such as a free Claude reset")
    actions = offers.add_subparsers(dest="action", metavar="ACTION", required=True)
    add = actions.add_parser("add", help="add an offer")
    add.add_argument("--provider", required=True, choices=[p.value for p in Provider])
    add.add_argument("--title", required=True)
    add.add_argument("--expires", required=True, metavar="TIME", help=f"with Z or a UTC offset, e.g. {example}")
    add.add_argument("--link", metavar="URL", help="where to redeem it")
    add.set_defaults(handler=_offers_add)
    listing = actions.add_parser("list", help="list the offers not used yet")
    listing.add_argument("--all", action="store_true", help="include the used ones")
    listing.set_defaults(handler=_offers_list)
    used = actions.add_parser("used", help="mark an offer used")
    used.add_argument("id", metavar="ID")
    used.set_defaults(handler=_offers_used)
    remove = actions.add_parser("remove", help="remove an offer")
    remove.add_argument("id", metavar="ID")
    remove.set_defaults(handler=_offers_remove)

    status = commands.add_parser("status", help="show the usage limits")
    status.add_argument("--json", action="store_true", help="print the state document as JSON")
    status.set_defaults(handler=_status)
    refresh = commands.add_parser("refresh", help="ask the service to read the limits now")
    refresh.add_argument("provider", nargs="?", choices=[p.value for p in Provider], help="both when left out")
    refresh.set_defaults(handler=_refresh)
    login = commands.add_parser("login", help="sign in to Claude Code, through the copy Tokenoia uses")
    login.add_argument("provider", choices=[Provider.CLAUDE.value])
    login.add_argument("--force", action="store_true", help="sign in again, even when Claude Code is signed in")
    login.set_defaults(handler=_login)

    service = commands.add_parser("service", help="run the service (the systemd user unit starts it)")
    service.set_defaults(handler=_service)
    dashboard = commands.add_parser("dashboard", help="open the dashboard window (needs PySide6)")
    dashboard.set_defaults(handler=_dashboard)
    return parser


def _offers_add(args: argparse.Namespace, ctx: _Context) -> int:
    now = ctx.clock.now()
    expires = _parse_expiry(args.expires, now)
    if isinstance(expires, str):
        print(expires, file=ctx.err)
        return 2
    title = " ".join(args.title.split())   # one line, as notifications need
    if not title:
        print(TITLE_ERROR, file=ctx.err)
        return 2
    link = (args.link or "").strip() or None
    offer = Offer(uuid4().hex[:8], Provider(args.provider), title, expires, link, False, now, _machine_id(ctx.env))
    with _open_store(ctx.env) as store:
        store.add_offer(offer)
    print(f"Added offer {offer.id}", file=ctx.out)
    return 0


def _offers_list(args: argparse.Namespace, ctx: _Context) -> int:
    with _open_store(ctx.env) as store:
        offers = store.list_offers(include_used=args.all)
        used_ones = not offers and not args.all and bool(store.list_offers(include_used=True))
    if not offers:
        print("No offers (tokenoia offers list --all shows the used ones)" if used_ones else "No offers", file=ctx.out)
    for o in offers:
        used = " · used" if o.used else ""
        print(f"[{o.id}] {o.provider.display}: {o.title} · expires {format_local(o.expires_at)} "
              f"({format_utc(o.expires_at)}){used}", file=ctx.out)
    return 0


def _offers_used(args: argparse.Namespace, ctx: _Context) -> int:
    with _open_store(ctx.env) as store:
        found = store.mark_offer_used(args.id, ctx.clock.now(), _machine_id(ctx.env))
    if not found:
        print(f"No offer with id {args.id}", file=ctx.err)
        return 1
    print(f"Marked offer {args.id} as used", file=ctx.out)
    return 0


def _offers_remove(args: argparse.Namespace, ctx: _Context) -> int:
    with _open_store(ctx.env) as store:
        found = store.remove_offer(args.id, ctx.clock.now(), _machine_id(ctx.env))
    if not found:
        print(f"No offer with id {args.id}", file=ctx.err)
        return 1
    print(f"Removed offer {args.id}", file=ctx.out)
    return 0


def format_status(doc: dict, now: datetime, tz: tzinfo | None = None) -> str:
    """Format the state document for the terminal, one block per provider, then offers and warnings."""
    lines = []
    for provider in Provider:
        if provider.value not in doc["providers"]:   # switched off in the config
            continue
        name = provider.display
        section = doc["providers"][provider.value]
        if section is None:
            lines.append(f"{name}: no data yet")
        elif not section["health"]["ok"]:
            lines.append(f"{name}: {section['health']['message']}")
        else:
            lines.extend(_provider_lines(name, section, now, tz))
    offers = sorted((o for o in doc["offers"] if not o["used"] and parse_iso(o["expires_at"]) > now),
                    key=lambda o: parse_iso(o["expires_at"]))
    if offers:
        lines.append("Offers")
        for o in offers:
            expires = parse_iso(o["expires_at"])
            lines.append(f"  [{o['id']}] {Provider(o['provider']).display}: {o['title']} · "
                         f"expires {format_local(expires, tz)} ({format_utc(expires)})")
    lines.extend(f"Note: {w['message']}" for w in doc["warnings"])
    return "\n".join(lines) + "\n"


def _provider_lines(name: str, section: dict, now: datetime, tz: tzinfo | None) -> list[str]:
    plan = f" ({section['plan']})" if section["plan"] else ""
    if section["data_as_of"] is None:
        age = "age unknown (may be up to 60 min old)"
    else:
        age = f"as of {format_countdown(now - parse_iso(section['data_as_of']))} ago"
    lines = [f"{name}{plan} · {age}"]
    width = max((len(w["label"]) for w in section["windows"]), default=0)
    width = max(12, width + 1)   # 12 fits the usual labels, with a space to spare; a longer one widens the column
    for w in section["windows"]:
        if w["resets_at"] is None:
            resets = "no reset time reported"
        else:
            at = parse_iso(w["resets_at"])
            resets = (f"resets {format_local(at, tz)}" if at > now
                      else "window ended; the next one starts with your next message")
        lines.append(f"  {w['label']:<{width}} {round(min(w['used_percent'], 100)):>3} %   {resets}")
    available = section.get("credits_available")
    if isinstance(available, (int, float)) and available > 0:
        # Only the expiries still ahead, as the view lists them: a saved document can be weeks old.
        expiries = [t for c in section.get("credits") or []
                    if c["status"] == "available" and c["expires_at"] is not None
                    and (t := parse_iso(c["expires_at"])) > now]
        line = f"  Reset credits: {available} available"
        if expiries:
            first = min(expiries)
            line += f", next expires {format_local(first, tz)} ({format_utc(first)})"
        lines.append(line)
    return lines


def _status(args: argparse.Namespace, ctx: _Context) -> int:
    try:
        now = ctx.clock.now()
        doc, live, problem = _fetch_state(ctx, now)
        if doc is None:
            print(f"Tokenoia isn't running and has no saved data. {NOT_RUNNING_HINT}", file=ctx.err)
            return 1
        if problem:   # an invalid config, which the saved document was built without
            print(problem, file=ctx.err)
        if args.json:
            print(json.dumps(doc, ensure_ascii=False), file=ctx.out)
            return 0
        text = format_status(doc, now)
        if not live:   # a saved document's generated_at dates the data it shows (build_saved), or state.json's write
            text = (f"(Tokenoia isn't running; showing data saved "
                    f"{format_countdown(now - parse_iso(doc['generated_at']))} ago)\n{text}")
    except Exception as e:   # a bus, database or file problem, or a document of another shape: one line, no traceback
        print(f"Tokenoia status failed: {_one_line(e)}", file=ctx.err)
        return 1
    ctx.out.write(text)
    return 0


def _fetch_state(ctx: _Context, now: datetime) -> tuple[dict | None, bool, str | None]:
    """Return the service's document, or while it is down the saved one (load_saved_document), None when there is
    none; whether it came from the service; and None or the config's problem, which only a saved document has.

    The saved document is built from the database, so it survives a reboot and shows the offers edited with the CLI
    meanwhile, and its view is built for now: the text and --json forms show the same thing as the dashboard.
    """
    try:
        return json.loads(ctx.bus_call("GetSnapshot", ())), True, None
    except ConnectionError:
        pass
    doc, problem = load_saved_document(ctx.env, now)
    return doc, False, problem


def _refresh(args: argparse.Namespace, ctx: _Context) -> int:
    config = _load_config(ctx)
    if config is None:
        return 2
    enabled = [p for p in Provider if config.enabled(p)]
    if args.provider and Provider(args.provider) not in enabled:
        print(f"{Provider(args.provider).display} is switched off in Tokenoia's config.", file=ctx.out)
        return 0
    providers = [Provider(args.provider)] if args.provider else enabled
    try:
        for provider in providers:
            print(_ask_refresh(ctx, provider), file=ctx.out)
    except ConnectionError:
        print(f"Tokenoia isn't running. {NOT_RUNNING_HINT}", file=ctx.err)
        return 1
    except Exception as e:
        print(f"Tokenoia refresh failed: {_one_line(e)}", file=ctx.err)
        return 1
    return 0


def _ask_refresh(ctx: _Context, provider: Provider) -> str:
    """Ask the service to read provider now, and return the line that says how it answered."""
    accepted, retry_after = ctx.bus_call("Refresh", (provider.value,))
    if accepted:
        return f"Refreshing {provider.display}…"
    if (health := _health(ctx, provider)) is not None and health.get("code") in _WAIT_WONT_FIX:
        return f"{provider.display}: {health['message']}"
    return f"{provider.display} can't be refreshed yet; try again in {retry_after} s."


def _health(ctx: _Context, provider: Provider) -> dict | None:
    """The provider's health in the service's document, or None when it can't be had: it only picks a message."""
    try:
        section = json.loads(ctx.bus_call("GetSnapshot", ()))["providers"].get(provider.value)
        return section["health"] if section else None
    except Exception:   # the plain wait message is the fallback
        return None


def _login(args: argparse.Namespace, ctx: _Context) -> int:
    """Run <claude> auth login attached to this terminal and return its exit status. Without --force, first ask
    <claude> auth status, and when it is signed in already, say so and skip the sign-in.

    The copy is the configured [claude] binary, else the one the service's helper would use, else the newest copy found:
    any copy can sign in. The child gets the configured CLAUDE_CONFIG_DIR, as the service's helper does, inherits
    stdin, stdout and stderr, and is never signalled from here. After a sign-in that worked, the running service is
    asked to read Claude at once.
    """
    config = _load_config(ctx)
    if config is None:
        return 2
    binary = _claude_for_login(config, ctx.env)
    if binary is None:
        print(NO_CLAUDE_HINT, file=ctx.err)
        return 1
    env = ctx.env
    if config.claude_config_dir is not None:
        env = {**env, "CLAUDE_CONFIG_DIR": str(config.claude_config_dir)}
    if not args.force and _signed_in(binary, env):
        print("Claude Code is already signed in. To sign in again, for example with another account, run: "
              "tokenoia login claude --force", file=ctx.out)
        _after_sign_in(ctx, config)
        return 0
    print(f"Running {binary} auth login", file=ctx.out)
    ctx.out.flush()   # before the child writes to the same terminal
    ctx.err.flush()
    with _ctrl_c_to_child_only():
        try:
            child = subprocess.Popen([str(binary), "auth", "login"], env=child_env(env))
        except OSError as e:
            print(f"Claude Code at {binary} can't be started: {e.strerror or type(e).__name__}", file=ctx.err)
            return 1
        status = child.wait()
    if status == 0:
        _after_sign_in(ctx, config)
    return status if status >= 0 else 128 - status   # killed by signal N: 128 + N, as shells report it


def _signed_in(binary: Path, env: Mapping[str, str]) -> bool:
    """Whether <binary> auth status says it is signed in: it exits 0 within STATUS_TIMEOUT seconds and prints a JSON
    object whose loggedIn is true. Anything else, such as a copy too old to know the command, counts as not signed in,
    so the sign-in runs. A probe still running at the timeout gets SIGTERM and half as long again to exit; it is never
    sent SIGKILL."""
    try:
        proc = subprocess.Popen([str(binary), "auth", "status"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=child_env(env, binary))
    except OSError:
        return False
    try:
        out, _ = proc.communicate(timeout=STATUS_TIMEOUT)
    except subprocess.TimeoutExpired:
        proc.terminate()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=STATUS_TIMEOUT / 2)
        proc.stdout.close()
        return False
    try:
        answer = json.loads(out)
    except ValueError:
        return False
    return proc.returncode == 0 and isinstance(answer, dict) and answer.get("loggedIn") is True


def _after_sign_in(ctx: _Context, config: Config) -> None:
    """Ask the running service to read Claude now, so the sign-in shows at once, and say how it answered. The sign-in
    worked either way, so nothing here changes the exit status."""
    if not config.claude_enabled:
        print("Claude is switched off in Tokenoia's config.", file=ctx.out)
        return
    try:
        print(_ask_refresh(ctx, Provider.CLAUDE), file=ctx.out)
    except ConnectionError:
        print("Tokenoia picks the sign-in up at its next Claude read.", file=ctx.out)
    except Exception as e:
        print(f"Tokenoia refresh failed: {_one_line(e)}", file=ctx.err)


def _claude_for_login(config: Config, env: Mapping[str, str]) -> Path | None:
    if config.claude_binary is not None:
        return config.claude_binary
    found = find_claude_binaries(Path(env.get("HOME") or Path.home()), env.get("PATH", ""))
    chosen = pick_claude(found) or newest_copy(found)
    return chosen.path if chosen is not None else None


@contextmanager
def _ctrl_c_to_child_only() -> Iterator[None]:
    """Ignore SIGINT in this process meanwhile, as a shell does while its foreground job runs.

    A Ctrl+C reaches the whole foreground process group, the child included, which handles it as it likes. A handler
    that does nothing, rather than SIG_IGN, lets the child start with SIGINT's default action: exec resets handlers,
    but keeps ignored signals ignored.
    """
    try:
        previous = signal.signal(signal.SIGINT, lambda signum, frame: None)
    except ValueError:   # not the main thread, where no signal arrives anyway
        yield
        return
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)


def _load_config(ctx: _Context) -> Config | None:
    """Return the config, or None after printing why it is invalid."""
    try:
        return load_config(config_path(ctx.env))
    except ConfigError as e:
        print(e, file=ctx.err)
        return None


def _one_line(e: Exception) -> str:
    return " ".join(f"{type(e).__name__}: {e}".split())


def _session_bus_call(method: str, args: tuple) -> object:
    """Call method of the service on the session bus without starting the service (see main)."""
    from gi.repository import Gio, GLib   # imported here, as loading GLib doubles the start time of other commands

    from tokenoia.dbus_api import BUS_NAME, INTERFACE, INTROSPECTION_XML, NO_SERVICE_ERRORS, OBJECT_PATH

    [interface] = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION_XML).interfaces
    signature = "(" + "".join(a.signature for a in interface.lookup_method(method).in_args) + ")"
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error as e:
        raise ConnectionError(e.message) from None   # no session bus
    try:
        reply = bus.call_sync(BUS_NAME, OBJECT_PATH, INTERFACE, method, GLib.Variant(signature, args), None,
                              Gio.DBusCallFlags.NO_AUTO_START, BUS_TIMEOUT_MS, None)
    except GLib.Error as e:
        if (Gio.DBusError.get_remote_error(e) in NO_SERVICE_ERRORS
                or e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT)):
            raise ConnectionError(e.message) from None
        raise
    values = reply.unpack()
    return values[0] if len(values) == 1 else values


def _service(args: argparse.Namespace, ctx: _Context) -> int:
    from tokenoia.service import run_service   # imported here, as loading GLib doubles the start time of other commands

    return run_service(ctx.env)


def _dashboard(args: argparse.Namespace, ctx: _Context) -> int:
    from tokenoia.dashboard.launch import run   # imported here, as loading GLib doubles other commands' start time

    return run(ctx.env, ctx.err)


def _expiry_example(now: datetime) -> str:
    """An --expires value a week from now, at 22:00 UTC: an example that is never in the past."""
    return f"{now + timedelta(days=7):%Y-%m-%d}T22:00Z"


def _parse_expiry(text: str, now: datetime) -> datetime | str:
    """Parse text as an ISO 8601 time with Z or an offset that lies after now, or return the error to print."""
    example = _expiry_example(now)
    try:
        t = datetime.fromisoformat(text)
        if t.utcoffset() is None:   # its zone isn't guessed
            return f"The expiry needs a time zone: Z for UTC, or an offset such as +01:00, e.g. {example}"
        t = parse_iso(text)
    except (ValueError, OverflowError):   # OverflowError: an offset that moves it outside years 1 to 9999
        return f"The expiry must be a date and time, e.g. {example}"
    if t <= now:
        # With the year: around New Year a wrong year is the likely slip, and the day and month alone look ahead.
        return (f"The expiry is in the past: {format_local(t, year=True)} ({format_utc(t)}). Give a future time, "
                f"e.g. {example}")
    return t


def _open_store(env: Mapping[str, str]) -> closing:
    return closing(Store(db_path(env)))


def _machine_id(env: Mapping[str, str]) -> str:
    return machine_id(fallback=state_dir(env) / "machine-id")
