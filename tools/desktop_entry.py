"""Write the installed desktop entry: data/io.github.tokenoia.desktop with the launcher's full path in Exec.

    python3 tools/desktop_entry.py TEMPLATE LAUNCHER > TARGET

make install-user runs it. GLib doesn't load an entry whose program it can't find, and ~/.local/bin joins PATH only from
the next login once the folder exists: with the bare name, GNOME would have no app for the app grid, the window or the
notifications until then. Exec names the launcher between double quotes, which the desktop entry spec allows for any
argument, so a space is fine. A path that can't be written there keeps the bare name, and the warning goes to stderr.
"""
import sys
from pathlib import Path

BARE_EXEC = "Exec=tokenoia dashboard"
# Between double quotes, `"`, backtick, `$` and `\` would need escaping. `%` would have to be written `%%`, which GLib
# expands only at launch, not when it checks for the program at load. The spec bars `=` from the program's path, and
# control characters from a string value.
UNSAFE = set('"`$\\%=') | {chr(c) for c in range(32)} | {"\x7f"}
WARNING = "The launcher's path can't be written in a desktop entry; the app-grid entry needs ~/.local/bin on PATH."
USAGE = "usage: python3 tools/desktop_entry.py TEMPLATE LAUNCHER > TARGET"


def render(template: str, launcher: str) -> tuple[str, str | None]:
    """The entry with Exec="<launcher>" dashboard, and None; or, when launcher can't be written there, the template as
    it is and the warning. No other line changes. ValueError when the template has no bare Exec line to replace."""
    lines = template.split("\n")
    if BARE_EXEC not in lines:
        raise ValueError(f"the template has no {BARE_EXEC!r} line")
    if not _writable(launcher):
        return template, WARNING
    exec_line = f'Exec="{launcher}" dashboard'
    return "\n".join(exec_line if line == BARE_EXEC else line for line in lines), None


def _writable(launcher: str) -> bool:
    """Whether launcher can go between Exec's double quotes: UTF-8, which GLib requires of a value, with no UNSAFE
    character. A path that isn't UTF-8 reaches Python with surrogates in it, which don't encode."""
    try:
        launcher.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return UNSAFE.isdisjoint(launcher)


def main(argv: list[str]) -> int:
    """Write the entry for argv's TEMPLATE and LAUNCHER to stdout, and the warning, if there is one, to stderr. The
    output keeps the template's bytes, whatever the locale. Returns 0, or 2 for a usage error."""
    if len(argv) != 2:
        print(USAGE, file=sys.stderr)
        return 2
    entry, warning = render(Path(argv[0]).read_bytes().decode("utf-8"), argv[1])
    if warning is not None:
        print(warning, file=sys.stderr)
    sys.stdout.buffer.write(entry.encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
