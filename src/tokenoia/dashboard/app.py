"""The dashboard's window: Qt Quick through PySide6, around the model, the link and the prefs.

run_app() is the window's whole life, once launch.run has claimed the dashboard's name (or found no session bus). It
reads the first document before the window shows, so the window opens with data; loads qml/Dashboard.qml with a
QmlBridge, the model and the prefs as QML sees them; shows the window, which is when Qt takes the activation token;
and runs Qt's event loop until the window closes. Gio runs inside that loop: on Linux Qt's event dispatcher is GLib's,
which iterates GLib's default main context, where the link's answers, signals and timers and the instance's Activate
calls are dispatched, between Qt's own events.

Every module the window uses is imported here, at start, and no QML file loads another one later, so an update
installed while the window is open can't mix versions. Logs carry Qt's messages, with the QML folder and the home
folder taken out of their paths, D-Bus error names and exception types: never the document, an activation token or a
path under the home folder.
"""
import json
import logging
import os
import signal
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from gi.repository import Gio, GLib
from PySide6.QtCore import (Property, QAbstractEventDispatcher, QEvent, QObject, Qt, QTimer, QtMsgType, QUrl, Signal,
                            Slot, qInstallMessageHandler)
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow

from tokenoia import APP_ID, __version__, saved_state, settings_file
from tokenoia.dashboard import prefs as prefs_module
from tokenoia.dashboard import requirements
from tokenoia.dashboard.instance import Instance
from tokenoia.dashboard.link import GLibTimers, ServiceLink, read_portal_dark
from tokenoia.dashboard.model import CallError, DashboardModel
from tokenoia.dashboard.prefs import MAX_TRANSPARENCY, Prefs
from tokenoia.dashboard.requirements import MissingQmlModule   # raised here; launch.run catches it
from tokenoia.dashboard.scrub import scrub_home
from tokenoia.paths import config_path

log = logging.getLogger(__name__)
qt_log = logging.getLogger("tokenoia.dashboard.qt")

QML_DIR = Path(__file__).resolve().parent / "qml"
FIRST_READ_MS = 1000   # how long the first GetSnapshot may hold the window back
SAVE_DELAY_MS = 400    # the transparency is saved this long after the slider's last move
PUMP_MS = 50           # the fallback's period, should Qt's event loop not run GLib's main context

# Qt names the QML files in its messages by URL; the log names them from the QML folder on, as view/DashCard.qml:42.
_QML_URL = QUrl.fromLocalFile(str(QML_DIR)).toString() + "/"
_QT_LEVELS = {QtMsgType.QtDebugMsg: logging.DEBUG, QtMsgType.QtInfoMsg: logging.INFO,
              QtMsgType.QtWarningMsg: logging.WARNING, QtMsgType.QtCriticalMsg: logging.CRITICAL,
              QtMsgType.QtFatalMsg: logging.CRITICAL}


def _scrub(text: str) -> str:
    """text without the QML folder's URL before file names, and with the home folder written "~", also where it is
    percent-encoded (scrub.py)."""
    return scrub_home(text.replace(_QML_URL, ""))


def _qt_message(mode: QtMsgType, context: object, message: str) -> None:
    """Qt's message handler: each message goes to the log "tokenoia.dashboard.qt" at its level, with its category,
    scrubbed. It never raises: Qt has no way to take an exception from here."""
    try:
        category = getattr(context, "category", None) or "default"
        qt_log.log(_QT_LEVELS.get(mode, logging.WARNING), "%s: %s", category, _scrub(message))
    except Exception:
        pass


def _qt_launch(uri: str, token: str | None) -> None:
    """settings_file's launch, through Qt: on Wayland Qt asks the compositor for a token on behalf of its focused
    window, so the editor can take focus. token is unused: the dashboard has none of its own to give."""
    if not QDesktopServices.openUrl(QUrl(uri)):
        log.warning("The settings file didn't open")


class _Once(logging.Filter):
    """Lets each message through once, with the home folder written "~". The config's warnings name config.toml by
    its path, and the dashboard reads the config again at each saved read while the service is down."""

    def __init__(self) -> None:
        super().__init__()
        self._seen: set[str] = set()

    def filter(self, record: logging.LogRecord) -> bool:
        text = _scrub(record.getMessage())
        if text in self._seen:
            return False
        self._seen.add(text)
        record.msg, record.args = text, None
        return True


class QmlBridge(QObject):
    """What Dashboard.qml shows and does: the model's fields, the prefs, and whether the window is on screen.

    docChanged, statusChanged, prefsChanged and exposedChanged notify the properties, so a status change doesn't make
    QML parse the document again and rebuild the cards. QML calls the slots; activate(), setExposed() and flush_prefs()
    are for Python only. window is the window that activate() brings forward, set once it exists.
    """

    docChanged = Signal()
    statusChanged = Signal()
    prefsChanged = Signal()
    exposedChanged = Signal()

    def __init__(self, model: DashboardModel, prefs: Prefs, portal_dark: bool, env: Mapping[str, str]) -> None:
        super().__init__()
        self.window: QQuickWindow | None = None
        self._model = model
        self._prefs = prefs
        self._portal_dark = portal_dark
        self._env = env
        self._exposed = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_DELAY_MS)
        self._save_timer.timeout.connect(self._save)

    # --- properties

    def _doc_json(self) -> str:
        return self._model.doc_json

    def _from_service(self) -> bool:
        return self._model.from_service

    def _service_state(self) -> str:
        return self._model.service_state

    def _service_up(self) -> bool:
        return self._model.service_state == "up"

    def _loading(self) -> bool:
        return self._model.loading

    def _error_text(self) -> str:
        return self._model.error_text

    def _note(self) -> str:
        return self._model.note

    def _holds_json(self) -> str:
        return json.dumps(self._model.holds)

    def _refreshing(self) -> bool:
        return self._model.refreshing

    def _look(self) -> str:
        return self._prefs.look

    def _theme(self) -> str:
        return self._prefs.theme

    def _transparency(self) -> int:
        return self._prefs.transparency

    def _portal_dark_hint(self) -> bool:
        return self._portal_dark

    def _is_exposed(self) -> bool:
        return self._exposed

    docJson = Property(str, _doc_json, notify=docChanged)
    fromService = Property(bool, _from_service, notify=docChanged)
    serviceState = Property(str, _service_state, notify=statusChanged)
    serviceUp = Property(bool, _service_up, notify=statusChanged)
    loading = Property(bool, _loading, notify=statusChanged)
    errorText = Property(str, _error_text, notify=statusChanged)
    note = Property(str, _note, notify=statusChanged)
    holdsJson = Property(str, _holds_json, notify=statusChanged)
    refreshing = Property(bool, _refreshing, notify=statusChanged)
    look = Property(str, _look, notify=prefsChanged)
    theme = Property(str, _theme, notify=prefsChanged)
    transparency = Property(int, _transparency, notify=prefsChanged)
    portalDark = Property(bool, _portal_dark_hint, constant=True)
    exposed = Property(bool, _is_exposed, notify=exposedChanged)

    # --- for QML

    @Slot()
    def refresh(self) -> None:
        """The Refresh button, F5 and the menus' Refresh."""
        self._model.refresh()

    @Slot(str)
    def setLook(self, look: str) -> None:
        """Choose "cockpit" or "bars"; saved at once."""
        if look in prefs_module.LOOKS and look != self._prefs.look:
            self._change(replace(self._prefs, look=look), at_once=True)

    @Slot(str)
    def setTheme(self, theme: str) -> None:
        """Choose "system", "light", "dark" or "transparent"; saved at once."""
        if theme in prefs_module.THEMES and theme != self._prefs.theme:
            self._change(replace(self._prefs, theme=theme), at_once=True)

    @Slot(int)
    def setTransparency(self, transparency: int) -> None:
        """Set the transparency, 0..90 %, which also chooses the Transparent theme, as the widget's slider does. It is
        saved once the slider has rested for a moment."""
        transparency = min(max(int(transparency), 0), MAX_TRANSPARENCY)
        prefs = replace(self._prefs, theme="transparent", transparency=transparency)
        if prefs != self._prefs:
            self._change(prefs, at_once=False)

    @Slot()
    def openSettings(self) -> None:
        """The menus' "Configure Tokenoia…": config.toml in its default app, made from the template if missing."""
        settings_file.open_settings(config_path(self._env), None, launch=_qt_launch)

    # --- for Python

    def activate(self, token: str) -> None:
        """Bring the window forward, for a second `tokenoia dashboard` or the service (the instance's Activate). Qt
        reads XDG_ACTIVATION_TOKEN when it activates the window, so the token goes there for that call only; without
        one, Qt asks the compositor for its own, and GNOME may say the app is ready instead of raising it.

        The window keeps its size: a maximized one stays maximized. The window is shown as long as the app runs, so
        this doesn't call show(), which is showNormal() and would un-maximize it. Only a minimized state goes: on X11
        that maps the window again; xdg-shell never reports one, so on Wayland it changes nothing."""
        if self.window is None:
            return
        if token:
            os.environ["XDG_ACTIVATION_TOKEN"] = token
        try:
            self.window.setWindowStates(self.window.windowStates() & ~Qt.WindowState.WindowMinimized)
            self.window.requestActivate()
        finally:
            os.environ.pop("XDG_ACTIVATION_TOKEN", None)

    def setExposed(self, exposed: bool) -> None:
        """Whether the window is on screen (ExposeFilter): the countdowns tick only then."""
        if exposed != self._exposed:
            self._exposed = exposed
            log.debug("The window is %s", "exposed" if exposed else "not exposed")
            self.exposedChanged.emit()

    def flush_prefs(self) -> None:
        """Save a change still waiting for its moment, as at exit."""
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._save()

    def _change(self, prefs: Prefs, at_once: bool) -> None:
        self._prefs = prefs
        self.prefsChanged.emit()
        if at_once:
            self._save_timer.stop()
            self._save()
        else:
            self._save_timer.start()

    def _save(self) -> None:
        prefs_module.save(self._env, self._prefs)   # it logs a failure itself


class ExposeFilter(QObject):
    """Tells the bridge whether the window is on screen, from the window's Expose and Hide events.

    Not from the window's visibility: xdg-shell never reports a window minimized. Qt marks a window unexposed when it
    is hidden, and on Wayland when the compositor suspends it, and sends an Expose event whenever that changes, after
    it has updated isExposed(). The filter belongs to the window.
    """

    def __init__(self, window: QQuickWindow, bridge: QmlBridge) -> None:
        super().__init__(window)
        self._window = window
        self._bridge = bridge

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Expose, QEvent.Type.Hide):
            self._bridge.setExposed(self._window.isExposed())
        return False


def run_app(env: Mapping[str, str], bus: Gio.DBusConnection | None, instance: Instance | None, t0: float, *,
            link: ServiceLink | None = None,
            on_ready: Callable[[QQuickWindow, QmlBridge], None] | None = None) -> int:
    """Show the dashboard's window and return the exit status once it has closed: 0, or 1 when its QML can't load.

    bus is the session bus, and instance the dashboard's claim on its name there; both are None without a session bus,
    and then the window shows the saved state. t0 is when the command started (time.monotonic()), for the log's start
    times. link is the service, a ServiceLink on bus unless given; on_ready(window, bridge) runs just before Qt's event
    loop. Both are for the tests (tests/dashboard_probe.py). Raises MissingQmlModule when the QML imports a module that
    isn't installed.
    """
    user_style = os.environ.get("QT_QUICK_CONTROLS_STYLE")   # given back once the QML has loaded (engine.load)
    os.environ["QT_QUICK_CONTROLS_STYLE"] = "Fusion"   # the window's palette (Dashboard.qml) is made for Fusion
    QGuiApplication.setDesktopFileName(APP_ID)   # the Wayland app_id: the shell finds the desktop entry by it
    QGuiApplication.setApplicationName("tokenoia")
    QGuiApplication.setApplicationDisplayName("Tokenoia")
    QGuiApplication.setApplicationVersion(__version__)
    # Windows with an alpha channel, for the Transparent theme: a window's surface keeps the format it was made with,
    # so this comes before the first window, and the window's own colour is clear (Dashboard.qml).
    QQuickWindow.setDefaultAlphaBuffer(True)
    qInstallMessageHandler(_qt_message)
    signal.signal(signal.SIGINT, signal.SIG_DFL)   # Ctrl+C in a terminal: Qt's loop never gives Python's handler a turn
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("tokenoia.config").addFilter(_Once())

    app = QGuiApplication(["tokenoia"])
    log.info("Qt platform: %s", QGuiApplication.platformName())
    pump = _glib_check(app)
    portal_dark = read_portal_dark(bus)
    prefs = prefs_module.load(env)
    timers = GLibTimers()
    if link is None and bus is not None:
        link = ServiceLink(bus)
    bridge: QmlBridge | None = None
    live = False

    def on_doc() -> None:
        nonlocal live
        if bridge is not None:
            bridge.docChanged.emit()
        if model.from_service and not live:
            live = True
            log.info("Live data after %d ms", _ms_since(t0))

    def on_status() -> None:
        if bridge is not None:
            bridge.statusChanged.emit()

    model = DashboardModel(link, timers, lambda: saved_state.load_saved_document(env, datetime.now(UTC)),
                           lambda: int(time.time() * 1000), on_doc, on_status)
    # The first document before the window shows, so it opens with data. GetSnapshot never makes the service read a
    # provider; anything but an answer reads the saved state.
    if link is not None:
        model.prime(*link.get_snapshot_sync(FIRST_READ_MS))
        link.start(model)
    else:
        model.prime(None, CallError("gone", "no session bus"))
    bridge = QmlBridge(model, prefs, portal_dark, env)

    engine = QQmlApplicationEngine()
    collected: list[str] = []

    def collect(errors: list) -> None:
        collected.extend(error.toString() for error in errors)

    engine.warnings.connect(collect)   # the engine also sends each one through _qt_message
    engine.setInitialProperties({"bridge": bridge})
    # Qt Quick Controls choose their style once, at the QML's first import of them, during load, and don't read the
    # variable again; the programs the window starts, as the editor of "Configure Tokenoia…", get the user's own.
    try:
        engine.load(QUrl.fromLocalFile(str(QML_DIR / "Dashboard.qml")))
    finally:
        if user_style is None:
            os.environ.pop("QT_QUICK_CONTROLS_STYLE", None)
        else:
            os.environ["QT_QUICK_CONTROLS_STYLE"] = user_style
    engine.warnings.disconnect(collect)
    if not engine.rootObjects():
        _close(link, timers, instance, pump)
        if (module := requirements.missing_qml_module(collected)) is not None:
            raise MissingQmlModule(module)
        log.error("The dashboard's window didn't load; Qt's messages above say why")
        return 1

    window = engine.rootObjects()[0]
    bridge.window = window
    window.installEventFilter(ExposeFilter(window, bridge))
    framed = False

    def on_frame() -> None:
        nonlocal framed
        if not framed:
            framed = True
            log.info("First frame after %d ms, VmRSS %s MB", _ms_since(t0), _vm_rss_mb())

    window.frameSwapped.connect(on_frame)
    window.show()   # Qt takes XDG_ACTIVATION_TOKEN here, at the first show
    # Qt unsets the variable in C only, so Python's copy goes too, with the X11 one: a child process must not reuse it.
    os.environ.pop("XDG_ACTIVATION_TOKEN", None)
    os.environ.pop("DESKTOP_STARTUP_ID", None)
    if instance is not None:
        instance.on_activate = bridge.activate
    try:
        if on_ready is not None:
            on_ready(window, bridge)
        code = app.exec()
    finally:
        bridge.flush_prefs()
        _close(link, timers, instance, pump)
    del engine   # the window goes now, before the bridge its bindings read
    return code


def _close(link: ServiceLink | None, timers: GLibTimers, instance: Instance | None, pump: QTimer | None) -> None:
    """Stop the link's calls and watch, the timers and the fallback pump, and give the name back."""
    if link is not None:
        link.close()
    timers.close()
    if pump is not None:
        pump.stop()
    if instance is not None:
        instance.close()


def _glib_check(app: QGuiApplication) -> QTimer | None:
    """The startup check: Gio's callbacks run only while GLib's default main context runs, which Qt's GLib event
    dispatcher does. Should Qt run another dispatcher (QT_NO_GLIB), a 50 ms timer runs that context instead."""
    name = QAbstractEventDispatcher.instance().metaObject().className()
    if "Glib" in name:
        return None
    log.warning("Qt's event loop doesn't run GLib's main context (%s), so a %d ms timer does", name, PUMP_MS)
    pump = QTimer(app)
    pump.timeout.connect(_pump_glib)
    pump.start(PUMP_MS)
    return pump


def _pump_glib() -> None:
    context = GLib.MainContext.default()
    for _ in range(100):   # whatever is ready, without waiting; bounded, so a busy source can't hold Qt's loop
        if not context.iteration(False):
            break


def _ms_since(t0: float) -> int:
    return round((time.monotonic() - t0) * 1000)


def _vm_rss_mb() -> str:
    """The process's resident memory in MB, from /proc/self/status, or "?"."""
    try:
        with open("/proc/self/status", encoding="ascii") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return str(round(int(line.split()[1]) / 1024))   # the kernel counts in kB
    except (OSError, ValueError, IndexError):
        pass
    return "?"
