"""The home folder in the dashboard's log, written "~" (app._scrub).

Qt's messages name it as it is, or inside a file:// URL, percent-encoded: Qt logs a failed launch with the URL of
config.toml in its encoded form (qtbase's qdesktopunixservices.cpp), where a space or a non-ASCII character in the home
folder's path is escaped. Encoders differ on which characters they escape and on the hex digits' case, so each
character counts as itself or as its bytes percent-encoded, in either case. This module imports neither gi nor
PySide6, so the tests run it without Qt.
"""
import os
import re


def scrub_home(text: str, home: str | None = None) -> str:
    """text with the home folder, by default os.path.expanduser("~"), written "~", wherever it appears as it is or
    percent-encoded, in whole or in part. A home folder of "", "/" or "~" leaves text as it is."""
    if home is None:
        home = os.path.expanduser("~")
    if home in ("", "/", "~"):
        return text
    return re.sub(_pattern(home), "~", text)


def _pattern(home: str) -> str:
    """Each character of home as its bytes on the file system (UTF-8) percent-encoded, with hex digits in either
    case, or as itself. The encoded form is tried first, so a "%" in home takes all of "%25", not just its "%"."""
    parts = []
    for char in home:
        encoded = "".join(f"%{byte:02X}" for byte in os.fsencode(char))
        parts.append(f"(?:(?i:{encoded})|{re.escape(char)})")
    return "".join(parts)
