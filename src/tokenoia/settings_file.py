"""The tray's "Settings…": open config.toml in the default editor, making it from a commented template first.

Until Phase 3's settings window exists, this is how a user changes a setting. The template lists every key with its
default, commented out, so a line only takes effect once the user uncomments it. The table headers stay live: a key
uncommented under "[codex]" belongs to that table, and an empty table changes nothing. Tokenoia's GNOME Shell
extension opens the file itself: the service only makes it (ensure_settings, through PrepareSettings).
"""
import logging
import os
from collections.abc import Callable
from pathlib import Path

from gi.repository import Gio, GLib

log = logging.getLogger(__name__)

HEADER = "# Tokenoia settings. Uncomment a line to change it, then restart Tokenoia: systemctl --user restart tokenoia"

# The same text as "The whole file" in docs/configuration.md. redeem_enabled is left out on purpose: it stays off
# until Phase 3.
TEMPLATE = HEADER + """

# mute_notifications = false    # true records notifications as sent without showing them
# quiet_hours = "22:30-07:30"   # local time; notifications wait for the end. Off by default
# thresholds = [80, 95]         # percent of a limit
# role = "primary"              # or "secondary" (two machines)
# shared_folder = ""            # a folder you already sync (two machines)

[tray]
# show = "auto"                 # "always", or "never" for no tray item

[claude]
# enabled = true                # false switches Claude off
# interval_minutes = 10         # at least 5
# helper_mode = "long-lived"    # or "on-demand": a Claude Code session per read, at most every 15 min
# binary = ""                   # a Claude Code copy to use instead of the one found
# config_dir = ""               # CLAUDE_CONFIG_DIR, when you use one

[codex]
# enabled = true                # false switches Codex off
# binary = ""                   # a Codex copy to use instead of the one found
# home = ""                     # CODEX_HOME, when you use one
"""


def launch_default(uri: str, token: str | None) -> None:
    """Open uri in its default app; the token, when known, lets the app take focus on Wayland."""
    context = Gio.AppLaunchContext()
    if token:
        context.setenv("XDG_ACTIVATION_TOKEN", token)
    Gio.AppInfo.launch_default_for_uri(uri, context)


def ensure_settings(path: Path) -> str:
    """Create path from the template if it is missing, and return its file URI. A failure raises."""
    if not path.exists():
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            # O_EXCL never overwrites a file that appeared meanwhile.
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(TEMPLATE)
    return GLib.filename_to_uri(str(path))


def open_settings(path: Path, token: str | None, launch: Callable[[str, str | None], None] = launch_default) -> None:
    """Create path from the template if it is missing, then open it. Failures are logged, never raised."""
    try:
        launch(ensure_settings(path), token)
    except Exception as e:   # the path is under the user's home, so only the type is logged
        log.warning("can't open the settings file (%s)", type(e).__name__)
