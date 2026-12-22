"""What the dashboard needs that Tokenoia doesn't install: PySide6's Qt Quick and the QML modules, from apt.

`tokenoia dashboard` and the service (when the tray asks for the dashboard) check with pyside_available(), and say
what to install with missing_message() on stderr or missing_notice() on the desktop, at most one notice a minute
across processes (notice_due). This module imports neither gi nor PySide6: pyside_available() finds PySide6 without
importing it, so the service can ask at every request and an install counts without a restart.
"""
import importlib.util
import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path

from tokenoia.notification import Notification
from tokenoia.paths import runtime_dir

# Only apt's PySide6 counts: the installed launcher runs /usr/bin/python3 -I, which ignores the user's site-packages.
APT_LINE = ("sudo apt install python3-pyside6.qtquick qml6-module-qtquick-shapes qml6-module-qtquick-layouts "
            "qml6-module-qtquick-window qml6-module-qtquick-controls qt6-wayland")
NOTICE_EVERY_S = 60

_NOT_INSTALLED = re.compile(r'module "([\w.]+)" is not installed')


class MissingQmlModule(Exception):
    """The window's QML imports a module that isn't installed; module names it, such as "QtQuick.Controls".

    app.run_app raises it and launch.run catches it. It lives here rather than in app.py, so that both happen, and the
    tests raise it, without PySide6.
    """

    def __init__(self, module: str) -> None:
        super().__init__(module)
        self.module = module


def pyside_available() -> bool:
    """Whether PySide6 and its Qt Quick module are installed. Nothing is imported and Qt isn't loaded."""
    try:
        spec = importlib.util.find_spec("PySide6")   # a top-level name, so finding it imports nothing
    except (ImportError, ValueError):   # ValueError: a module of that name was loaded without a spec
        return False
    if spec is None or not spec.submodule_search_locations:
        return False
    return any(any(Path(folder).glob("QtQuick.*.so")) for folder in spec.submodule_search_locations)


def missing_message(module: str | None = None) -> str:
    """The two lines that say what to install: for PySide6, or for the Qt Quick module named."""
    needs = "PySide6" if module is None else f"the Qt Quick module {module}"
    return f"Tokenoia's dashboard needs {needs}, which isn't installed. Install it with:\n  {APT_LINE}"


def missing_notice(module: str | None = None) -> Notification:
    """The desktop notification that says what to install, for a start without a terminal."""
    title = "The dashboard needs PySide6" if module is None else "The dashboard needs Qt Quick modules"
    return Notification("dashboard-missing", title, "Install it with: " + APT_LINE)


def notice_due(env: Mapping[str, str], now: float) -> bool:
    """Whether the missing-parts notice may show at now (seconds since the epoch); if so, take the turn.

    A stamp file in the runtime folder, shared by the service and every dashboard process, keeps the notice to one
    every NOTICE_EVERY_S: it is due when the stamp is missing or set NOTICE_EVERY_S or more before now. A due call
    sets the stamp to now, making its folder (mode 0700) when needed. A stamp more than NOTICE_EVERY_S after now means
    the clock went back, and counts as due too. Any OSError counts as due: better a second notice than none.
    """
    stamp = runtime_dir(env) / "dashboard-notice"
    try:
        try:
            set_at = stamp.stat().st_mtime
        except FileNotFoundError:
            pass
        else:
            if now - NOTICE_EVERY_S < set_at <= now + NOTICE_EVERY_S:
                return False
        stamp.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.close(os.open(stamp, os.O_WRONLY | os.O_CREAT, 0o600))
        os.utime(stamp, (now, now))
    except OSError:
        pass
    return True


def missing_qml_module(messages: Iterable[str]) -> str | None:
    """The first QML module that the QML engine's messages say isn't installed, or None."""
    for message in messages:
        if found := _NOT_INSTALLED.search(message):
            return found.group(1)
    return None
