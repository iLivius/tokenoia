"""The tokenoia command.

Exit codes: 0 for success; 1 for an unknown offer id, or when the service is already running; 2 for invalid input
(argparse's usage errors and an invalid config file included).
"""
import argparse
import os
import sys
from collections.abc import Mapping
from contextlib import closing, redirect_stderr, redirect_stdout
from dataclasses import dataclass
from datetime import datetime
from typing import TextIO
from uuid import uuid4

from tokenoia.identity import machine_id
from tokenoia.model import Offer, Provider
from tokenoia.paths import db_path, state_dir
from tokenoia.store import Store
from tokenoia.timeutil import Clock, SystemClock, format_local, format_utc, parse_iso

EXPIRY_ERROR = "The expiry must be a future date and time, e.g. 2026-12-10T22:00Z"
TITLE_ERROR = "The title must not be empty"


@dataclass(frozen=True)
class _Context:
    clock: Clock
    env: Mapping[str, str]
    out: TextIO
    err: TextIO


def main(argv: list[str] | None = None, *, clock: Clock = SystemClock(), env: Mapping[str, str] = os.environ,
         out=sys.stdout, err=sys.stderr) -> int:
    """Run the command in argv (sys.argv[1:] by default) and return its exit status. All output goes to out and err."""
    # argparse writes to sys.stdout and sys.stderr, then calls sys.exit(): send its output to out and err, and
    # return its exit status (0 after --help, 2 for a usage error).
    with redirect_stdout(out), redirect_stderr(err):
        try:
            args = _parser().parse_args(argv)
        except SystemExit as e:
            return int(e.code or 0)
    return args.handler(args, _Context(clock, env, out, err))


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
