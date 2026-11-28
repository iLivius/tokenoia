"""The tokenoia command.

Exit codes: 0 for success; 1 for an unknown offer id, when the service is already running, or when status and refresh
can't get an answer; 2 for invalid input (argparse's usage errors and an invalid config file included).
"""
import argparse
import json
import os
import sys
from collections.abc import Callable, Mapping
from contextlib import closing, redirect_stderr, redirect_stdout
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import TextIO
from uuid import uuid4

from tokenoia.identity import machine_id
from tokenoia.model import Offer, Provider
from tokenoia.paths import db_path, state_dir, state_json_path
from tokenoia.store import Store
from tokenoia.timeutil import Clock, SystemClock, format_countdown, format_local, format_utc, parse_iso

EXPIRY_ERROR = "The expiry must be a future date and time, e.g. 2026-12-10T22:00Z"
TITLE_ERROR = "The title must not be empty"
NOT_RUNNING_HINT = "Start it with: systemctl --user start tokenoia"
BUS_TIMEOUT_MS = 10_000
_NO_SERVICE_ERRORS = frozenset(f"org.freedesktop.DBus.Error.{name}" for name in (
    "ServiceUnknown", "NameHasNoOwner", "UnknownMethod", "UnknownObject", "UnknownInterface"))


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
            args = _parser().parse_args(argv)
        except SystemExit as e:
            return int(e.code or 0)
    return args.handler(args, _Context(clock, env, out, err, bus_call or _session_bus_call))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tokenoia", description="Claude Code and Codex usage on the Linux desktop.")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)

    offers = commands.add_parser("offers", help="keep track of offers that expire, such as a free Claude reset")
    actions = offers.add_subparsers(dest="action", metavar="ACTION", required=True)
    add = actions.add_parser("add", help="add an offer")
    add.add_argument("--provider", required=True, choices=[p.value for p in Provider])
    add.add_argument("--title", required=True)
    add.add_argument("--expires", required=True, metavar="TIME", help="with Z or a UTC offset, e.g. 2026-12-10T22:00Z")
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

    service = commands.add_parser("service", help="run the service (the systemd user unit starts it)")
    service.set_defaults(handler=_service)
    return parser


def _offers_add(args: argparse.Namespace, ctx: _Context) -> int:
    now = ctx.clock.now()
    expires = _future_time(args.expires, now)
    if expires is None:
        print(EXPIRY_ERROR, file=ctx.err)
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
    for w in section["windows"]:
        if w["resets_at"] is None:
            resets = "no reset time reported"
        else:
            at = parse_iso(w["resets_at"])
            resets = (f"resets {format_local(at, tz)}" if at > now
                      else "window ended; the next one starts with your next message")
        lines.append(f"  {w['label']:<12} {round(min(w['used_percent'], 100)):>3} %   {resets}")
    available = section.get("credits_available")
    if isinstance(available, (int, float)) and available > 0:
        expiries = [parse_iso(c["expires_at"]) for c in section.get("credits") or []
                    if c["status"] == "available" and c["expires_at"] is not None]
        line = f"  Reset credits: {available} available"
        if expiries:
            first = min(expiries)
            line += f", next expires {format_local(first, tz)} ({format_utc(first)})"
        lines.append(line)
    return lines


def _status(args: argparse.Namespace, ctx: _Context) -> int:
    try:
        doc, live = _fetch_state(ctx)
        if doc is None:
            print(f"Tokenoia isn't running and has no saved data. {NOT_RUNNING_HINT}", file=ctx.err)
            return 1
        if args.json:
            print(json.dumps(doc if live else {**doc, "stale": True}, ensure_ascii=False), file=ctx.out)
            return 0
        now = ctx.clock.now()
        text = format_status(doc, now)
        if not live:
            text = (f"(Tokenoia isn't running; showing data saved "
                    f"{format_countdown(now - parse_iso(doc['generated_at']))} ago)\n{text}")
    except Exception as e:   # a bus or file problem, or a document of another shape: one line, no traceback
        print(f"Tokenoia status failed: {_one_line(e)}", file=ctx.err)
        return 1
    ctx.out.write(text)
    return 0


def _fetch_state(ctx: _Context) -> tuple[dict | None, bool]:
    """Return the document and whether it came from the service; (None, False) when there is neither."""
    try:
        return json.loads(ctx.bus_call("GetSnapshot", ())), True
    except ConnectionError:
        pass
    try:
        return json.loads(state_json_path(ctx.env).read_text(encoding="utf-8")), False
    except FileNotFoundError:
        return None, False


def _refresh(args: argparse.Namespace, ctx: _Context) -> int:
    providers = [Provider(args.provider)] if args.provider else list(Provider)
    try:
        for provider in providers:
            accepted, retry_after = ctx.bus_call("Refresh", (provider.value,))
            if accepted:
                print(f"Refreshing {provider.display}…", file=ctx.out)
            else:
                print(f"{provider.display} can't be refreshed yet; try again in {retry_after} s.", file=ctx.out)
    except ConnectionError:
        print(f"Tokenoia isn't running. {NOT_RUNNING_HINT}", file=ctx.err)
        return 1
    except Exception as e:
        print(f"Tokenoia refresh failed: {_one_line(e)}", file=ctx.err)
        return 1
    return 0


def _one_line(e: Exception) -> str:
    return " ".join(f"{type(e).__name__}: {e}".split())


def _session_bus_call(method: str, args: tuple) -> object:
    """Call method of the service on the session bus without starting the service (see main)."""
    from gi.repository import Gio, GLib   # imported here, as loading GLib doubles the start time of other commands

    from tokenoia.dbus_api import BUS_NAME, INTERFACE, INTROSPECTION_XML, OBJECT_PATH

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
        if (Gio.DBusError.get_remote_error(e) in _NO_SERVICE_ERRORS
                or e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT)):
            raise ConnectionError(e.message) from None
        raise
    values = reply.unpack()
    return values[0] if len(values) == 1 else values


def _service(args: argparse.Namespace, ctx: _Context) -> int:
    from tokenoia.service import run_service   # imported here, as loading GLib doubles the start time of other commands

    return run_service(ctx.env)


def _future_time(text: str, now: datetime) -> datetime | None:
    """Parse text as an ISO 8601 time with Z or an offset; None unless it parses and lies after now."""
    try:
        t = parse_iso(text)
    except (ValueError, OverflowError):   # OverflowError: an offset that moves it outside years 1 to 9999
        return None
    return t if t > now else None


def _open_store(env: Mapping[str, str]) -> closing:
    return closing(Store(db_path(env)))


def _machine_id(env: Mapping[str, str]) -> str:
    return machine_id(fallback=state_dir(env) / "machine-id")
