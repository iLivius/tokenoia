"""The service's side of the dashboard: the tray and notification clicks open it, or bring the open one forward.

DashboardOpener first calls the running dashboard's Activate (dashboard/instance.py) with the click's activation
token, so the window that is open takes focus. Only when nobody owns the dashboard's name does it start
`tokenoia dashboard`, and then in a transient systemd scope of its own under app.slice: a child left in
tokenoia.service's cgroup would be killed by a restart of the service (KillMode=mixed). The child gets the token in
XDG_ACTIVATION_TOKEN and DESKTOP_STARTUP_ID, and the service's stderr, the journal.

Without PySide6 nothing starts. A request made for the dashboard itself (the tray) then gets a notice with the apt
line instead, at most one a minute, shared with the dashboard's own (requirements.notice_due); a notification click
gets nothing. Logs never carry a token or a path.
"""
import logging
import math
import secrets
import shutil
import time
from collections.abc import Callable, Mapping

from gi.repository import Gio, GLib

from tokenoia import APP_ID
from tokenoia.dashboard import BUS_NAME, INTERFACE, OBJECT_PATH
from tokenoia.dashboard.requirements import missing_notice, notice_due, pyside_available
from tokenoia.notifier import Notifier

log = logging.getLogger(__name__)

ACTIVATE_TIMEOUT_MS = 25_000   # a dashboard still starting answers once its window shows
SPAWN_GUARD_S = 30             # how long a start keeps the next request from starting another, unless it exits first

_TOKEN_VARIABLES = ("XDG_ACTIVATION_TOKEN", "DESKTOP_STARTUP_ID")
# Activate's errors that mean nobody will answer: no owner, or one that left without answering.
_NOT_RUNNING = frozenset(f"org.freedesktop.DBus.Error.{n}" for n in ("ServiceUnknown", "NameHasNoOwner", "NoReply"))


def scope_argv(launcher: str, suffix: str, systemd_run: str | None) -> list[str]:
    """The command that runs `launcher dashboard`: in a new scope under the user's app.slice, named the way GNOME
    names the scopes of the apps it starts, when systemd_run is known; else the command alone."""
    command = [launcher, "dashboard"]
    if systemd_run is None:
        return command
    return [systemd_run, "--user", "--scope", "--slice=app.slice", f"--unit=app-tokenoia-{APP_ID}-{suffix}.scope",
            "--description=Tokenoia dashboard", "--collect", "--quiet", "--", *command]


def child_env(env: Mapping[str, str], token: str | None) -> dict[str, str]:
    """A copy of env for the dashboard, without the activation variables env may hold, and with both set to token
    when there is one, as GLib sets them for a startup-notified launch."""
    child = {name: value for name, value in env.items() if name not in _TOKEN_VARIABLES}
    if token:
        child.update(dict.fromkeys(_TOKEN_VARIABLES, token))
    return child


class DashboardOpener:
    """Opens the dashboard on the service's connection: Activate first, a start only when nobody owns its name.

    Activate's answer comes on the main context that was the thread default at open(), the service's loop. A start
    runs spawn(argv, env, cwd) with scope_argv(), child_env() and HOME. Until the new process has had SPAWN_GUARD_S to
    take the name, or has exited, further requests start nothing. The default spawn is a Gio.Subprocess with stdin on
    /dev/null and the service's stdout and stderr; an exit other than 0 is logged. The other arguments are for the
    tests.
    """

    def __init__(self, connection: Gio.DBusConnection, env: Mapping[str, str], notifier: Notifier, *,
                 available: Callable[[], bool] = pyside_available,
                 spawn: Callable[[list[str], dict[str, str], str], None] | None = None,
                 which: Callable[..., str | None] = shutil.which,
                 monotonic: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time,
                 suffix: Callable[[], str] = lambda: secrets.token_hex(4)) -> None:
        self._connection = connection
        self._env = env
        self._notifier = notifier
        self._available = available
        self._start_process = spawn or self._spawn_child
        self._which = which
        self._monotonic = monotonic
        self._wall = wall
        self._suffix = suffix
        self._spawned_until = -math.inf   # the end of the latest start's guard
        self._children = 0                # the default spawn's children so far: only the latest one's exit counts

    def open(self, token: str | None, *, explicit: bool) -> None:
        """Bring the dashboard forward, or start it, with token (None or "" for none).

        explicit marks a request for the dashboard itself, the tray's: without PySide6 it gets the notice. A click on
        a notification opens the dashboard too, but says nothing when it can't.
        """
        if not self._available():   # asked each time, so an install counts without a restart
            log.info("The dashboard can't open: PySide6 isn't installed")
            if explicit and notice_due(self._env, self._wall()):
                self._notifier.send(missing_notice())
            return
        self._connection.call(BUS_NAME, OBJECT_PATH, INTERFACE, "Activate", GLib.Variant("(s)", (token or "",)), None,
                              Gio.DBusCallFlags.NO_AUTO_START, ACTIVATE_TIMEOUT_MS, None,
                              lambda connection, result: self._answered(connection, result, token))

    def _answered(self, connection: Gio.DBusConnection, result: Gio.AsyncResult, token: str | None) -> None:
        try:
            connection.call_finish(result)
        except GLib.Error as e:
            if Gio.DBusError.get_remote_error(e) in _NOT_RUNNING:
                self._spawn(token)
            elif e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT):
                log.warning("The dashboard didn't answer")
            else:
                log.warning("The dashboard's Activate failed: %s", _error_name(e))
        else:
            log.debug("The running dashboard took the request")

    def _spawn(self, token: str | None) -> None:
        if self._monotonic() < self._spawned_until:
            log.info("The dashboard is already starting")
            return
        path = self._env.get("PATH")
        launcher = self._which("tokenoia", path=path)
        if launcher is None:
            log.warning("The tokenoia command isn't on the service's PATH")
            return
        systemd_run = self._which("systemd-run", path=path)
        if systemd_run is None:
            log.warning("systemd-run isn't on the service's PATH, so the dashboard stays in the service's cgroup")
        log.info("Starting the dashboard")
        try:
            self._start_process(scope_argv(launcher, self._suffix(), systemd_run), child_env(self._env, token),
                                self._env["HOME"])
        except Exception as e:   # a GLib.Error's message names the command's path, under HOME
            log.warning("Starting the dashboard failed (%s)",
                        f"{e.domain}:{e.code}" if isinstance(e, GLib.Error) else type(e).__name__)
            return
        self._spawned_until = self._monotonic() + SPAWN_GUARD_S

    def _spawn_child(self, argv: list[str], env: dict[str, str], cwd: str) -> None:
        launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.NONE)   # stdin /dev/null; stdout, stderr inherited
        launcher.set_environ([f"{name}={value}" for name, value in env.items()])
        launcher.set_cwd(cwd)
        child = launcher.spawnv(argv)
        self._children += 1
        number = self._children
        child.wait_async(None, lambda source, result: self._exited(source, result, number))

    def _exited(self, child: Gio.Subprocess, result: Gio.AsyncResult, number: int) -> None:
        try:
            child.wait_finish(result)
        except GLib.Error as e:
            log.warning("Waiting for the dashboard failed (%s:%d)", e.domain, e.code)
        else:
            if child.get_if_exited() and child.get_exit_status() != 0:
                log.warning("The dashboard exited with status %d", child.get_exit_status())
            elif child.get_if_signaled():
                log.warning("The dashboard was ended by signal %d", child.get_term_sig())
        if number == self._children:   # the latest start is over: the next request may start again
            self._spawned_until = -math.inf


def _error_name(e: GLib.Error) -> str:
    return Gio.DBusError.get_remote_error(e) or f"{e.domain}:{e.code}"
