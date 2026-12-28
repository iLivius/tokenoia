"""The PySide6 probe behind tests/test_dashboard_smoke.py and itests/test_dashboard_app_bus.py: it runs the real
window (tokenoia.dashboard.app.run_app) in a process of its own and checks it from inside, with Qt's event loop
running.

    python3 -I tests/dashboard_probe.py <src> <tmp>
        The smoke checks, with the fixtures' document coming from a stand-in link and no session bus: the user's
        QT_QUICK_CONTROLS_STYLE, back once the window has loaded; the first frame, saved as <tmp>/dashboard.png; the app
        id; GLib's event dispatcher; the size the window opens at; the cards and their dials; the dark theme; the
        Transparent theme at 60 %, whose background lets the desktop through; the smallest size, which the content's
        width follows; ⋮'s menu there, opaque over it, with an edge that shows and the version at its end; Esc, which
        closes the menu; the menu again, too tall for the window, which menuFits() sees; the transparency popover,
        opaque too, whose slider takes the arrow keys; Esc, which closes the popover; Activate, which leaves a maximized
        window maximized and brings a minimized one back; and Esc, which closes the window. The window's settings go to
        <tmp> too. Exits 0 when every check passes, else 1, with the failures on stdout.

    python3 -I tests/dashboard_probe.py --opening <src> <tmp> [<width> <height>]
        The window opened before the first readings. It prints a line of JSON then and another once they have come: the
        window's size, the height its content asks for and the height of the screen it is on. With a width and a height
        it is resized to them in between, as the user might.

    python3 -I tests/dashboard_probe.py --bus <src> <marker>
        The window on the session bus, started as `tokenoia dashboard` starts it (launch.run). It prints "ready" once
        the window shows; "snapshot" once a SnapshotChanged whose document holds marker has reached the bridge; then
        refreshes, and prints "refreshed" once the service's answer, a refusal, shows as a hold; and "activated
        <token>" when a second `tokenoia dashboard` hands it a token, after which it closes the window. Exits with
        launch.run's status.

Each exits 77 when a part it needs isn't installed (PySide6, a Qt Quick module, or PySide6.QtTest for the smoke
checks); the tests take that as they take PySide6 missing. Not a test_* file, so discovery skips it. It runs with -I,
so it puts <src> first on sys.path itself. To see the window: run the smoke checks with QT_QPA_PLATFORM=offscreen
and look at <tmp>/dashboard.png.
"""
import json
import math
import os
import sys
import time
from pathlib import Path

MISSING = 77   # a part isn't installed: the tests skip, or fail where TOKENOIA_REQUIRE_QT=1
FIXTURES = Path(__file__).resolve().parent / "fixtures"
FRAME_CAP_MS = 10_000   # the first frame comes within this
WATCHDOG_MS = 60_000    # and all the checks within this
GLASS = "#0e1016"       # the Transparent theme's background (palette.js), opaque: the menus' and the popover's there
GLASS_ALPHA = 102       # its alpha at 60 % transparency: 40 % of 255
BIG_FONT_PX = 64        # ⋮'s menu in this font, twelve entries of it, is far taller than the 440 px window


def fixture_document() -> str:
    """The state document of the fixtures, with the sample view: Claude and Codex, and three items."""
    state = json.loads((FIXTURES / "state_doc.json").read_text(encoding="utf-8"))
    view = json.loads((FIXTURES / "view_sample.json").read_text(encoding="utf-8"))
    return json.dumps({**state, "view": view})


class FakeLink:
    """The service, as run_app's link sees it: the fixtures' document at once; a refresh is accepted."""

    def __init__(self, text: str) -> None:
        self._text = text

    def start(self, listener) -> None:
        pass

    def has_owner(self) -> bool:
        return True

    def get_snapshot(self, on_done) -> None:
        on_done(self._text, None)

    def get_snapshot_sync(self, timeout_ms: int):
        return self._text, None

    def refresh(self, provider: str, on_done) -> None:
        on_done((True, 0), None)

    def close(self) -> None:
        pass


def smoke(tmp: Path) -> int:
    try:
        from PySide6.QtCore import (Q_ARG, Q_RETURN_ARG, QAbstractEventDispatcher, QMetaObject, QObject, QPointF, Qt,
                                    QTimer)
        from PySide6.QtGui import QFont, QGuiApplication
        from PySide6.QtTest import QTest

        from tokenoia import __version__
        from tokenoia.dashboard import app
    except ImportError as e:
        if not (e.name or "").startswith(("PySide6", "shiboken6")):
            raise
        print(f"missing: {e.name}")
        return MISSING

    def call(obj: QObject, name: str, *args):
        """obj's QML function name, called with args, and its result."""
        return QMetaObject.invokeMethod(obj, name, Q_RETURN_ARG("QVariant"), *(Q_ARG("QVariant", a) for a in args))

    class Checks:
        """The checks, as steps that Qt's event loop runs one after the other, once the window has drawn."""

        def __init__(self) -> None:
            self.failures: list[str] = []
            self.framed = False
            self.finished = False
            # The user's, noted before run_app: the window's QML gets Fusion, and the programs it starts get this back.
            self.style = os.environ.get("QT_QUICK_CONTROLS_STYLE")

        def check(self, ok: bool, failure: str) -> None:
            if not ok:
                self.failures.append(failure)

        def later(self, ms: int, step) -> None:
            QTimer.singleShot(ms, lambda: self.run(step))

        def run(self, step) -> None:
            """Run step; an exception in it is a failure, and ends the checks."""
            if self.finished:
                return
            try:
                step()
            except Exception as e:
                self.failures.append(f"{step.__name__}: {type(e).__name__}: {e}")
                self.finish()

        def finish(self) -> None:
            self.finished = True
            if self.window.isVisible():
                self.window.close()   # the last window: Qt's loop ends, and run_app returns

        def start(self, window, bridge) -> None:
            """run_app's on_ready. The window has loaded, so the user's Qt Quick Controls style is back."""
            self.window, self.bridge = window, bridge
            style = os.environ.get("QT_QUICK_CONTROLS_STYLE")
            self.check(style == self.style, f"QT_QUICK_CONTROLS_STYLE is {style!r} once the window has loaded, "
                                            f"not the user's {self.style!r}")
            window.frameSwapped.connect(self.on_frame)
            window.update()   # one frame more, should the first have gone by
            self.later(FRAME_CAP_MS, self.no_frame)
            QTimer.singleShot(WATCHDOG_MS, self.give_up)

        def on_frame(self) -> None:
            if not self.framed:
                self.framed = True
                self.later(0, self.first_frame)

        def no_frame(self) -> None:
            if not self.framed:
                self.failures.append(f"no frame within {FRAME_CAP_MS} ms")
                self.finish()

        def give_up(self) -> None:
            if not self.finished:
                self.failures.append(f"the checks didn't end within {WATCHDOG_MS} ms")
                self.finished = True
                QGuiApplication.instance().exit(1)

        def first_frame(self) -> None:
            image = self.window.grabWindow()
            self.check(image.save(str(tmp / "dashboard.png")), "the window's picture couldn't be saved")
            ratio = self.window.devicePixelRatio()
            size = (round(self.window.width() * ratio), round(self.window.height() * ratio))
            self.check((image.width(), image.height()) == size,
                       f"the picture is {image.width()} × {image.height()}, the window {size[0]} × {size[1]}")
            colours = {image.pixel(x, y) for x in range(0, image.width(), 3) for y in range(0, image.height(), 3)}
            self.check(len(colours) > 10, f"the picture has {len(colours)} colours")
            self.check(QGuiApplication.desktopFileName() == "io.github.tokenoia",
                       f"the desktop file name is {QGuiApplication.desktopFileName()!r}")
            dispatcher = QAbstractEventDispatcher.instance().metaObject().className()
            self.check("Glib" in dispatcher, f"Qt's event dispatcher is {dispatcher}, not GLib's")
            self.check(self.bridge.exposed is True, "the bridge doesn't know the window is on screen")
            self.check_opening_size()
            self.check_cards()
            self.light = image.pixelColor(3, 3)
            self.bridge.setTheme("dark")
            self.later(200, self.dark_theme)

        def check_opening_size(self) -> None:
            """The window opens 480 px wide, one card wide, and as tall as the view laid out at that width: at least its
            440 px minimum and at most 90 % of the screen's free height, as Dashboard.qml rounds it."""
            view = self.window.findChild(QObject, "view")
            if view is None:
                return   # check_cards says so
            free = self.window.screen().availableGeometry().height()
            want = (480, max(440, min(math.ceil(view.property("implicitHeight")), math.floor(free * 0.9 + 0.5))))
            got = (self.window.width(), self.window.height())
            self.check(got == want, f"the window opened at {got[0]} × {got[1]}, not {want[0]} × {want[1]}")

        def check_cards(self) -> None:
            """The fixture's two providers have their cards, each with 132 px dials (the Cockpit look)."""
            view = self.window.findChild(QObject, "view")
            if view is None:
                self.failures.append("no DashboardView")
                return
            for i, name in enumerate(("card-claude", "card-codex")):
                card = call(view, "cardAt", i)
                if card is None or card.objectName() != name:
                    self.failures.append(f"card {i} isn't {name}")
                    continue
                dial = call(card, "dialAt", 0)
                size = dial.property("size") if dial is not None else None
                self.check(size == 132, f"{name}'s first dial is {size} px, not 132")

        def dark_theme(self) -> None:
            dark = self.window.grabWindow().pixelColor(3, 3)
            self.check(dark.name() != self.light.name(), f"the background stayed {dark.name()} in the dark theme")
            self.bridge.setTransparency(60)   # which chooses the Transparent theme too, as the popover's slider does
            self.later(200, self.transparent_theme)

        def transparent_theme(self) -> None:
            """At 60 % the window's background lets the desktop through: its alpha is 40 % of 255."""
            self.check(self.bridge.theme == "transparent", f"the theme is {self.bridge.theme}, not transparent")
            alpha = self.window.grabWindow().pixelColor(3, 3).alpha()
            self.check(alpha < 255, "the background is opaque in the Transparent theme at 60 %")
            self.check(abs(alpha - GLASS_ALPHA) <= 1, f"the background's alpha is {alpha} at 60 %, not {GLASS_ALPHA}")
            self.window.resize(360, 440)
            self.later(300, self.smallest)

        def smallest(self) -> None:
            self.check((self.window.width(), self.window.height()) == (360, 440),
                       f"the window is {self.window.width()} × {self.window.height()}, not 360 × 440")
            view = self.window.findChild(QObject, "view")
            self.check(view is not None and view.property("width") == 360,
                       f"the content is {view.property('width') if view else None} px wide in a 360 px window")
            call(self.window, "openMenu")
            self.later(200, self.menu_open)

        def scene_rect(self, popup: QObject) -> tuple[float, float, float, float]:
            """Where popup (a menu or the popover) lies in the window: x, y, width and height, from its background,
            which covers it. Not from the popup's own x and y, which are its parent's coordinates, or the window's
            for a popup centred in the window."""
            background = popup.property("background")
            corner = background.mapToScene(QPointF(0, 0))
            return corner.x(), corner.y(), background.width(), background.height()

        def opaque_glass(self, popup: QObject, name: str) -> None:
            """popup has the window's palette (R17): its background is the Transparent theme's, opaque, not Fusion's
            own white. That it is opaque also shows it was drawn, as the window behind it lets the desktop through."""
            x, y, _, _ = self.scene_rect(popup)
            ratio = self.window.devicePixelRatio()
            colour = self.window.grabWindow().pixelColor(round((x + 4) * ratio), round((y + 4) * ratio))
            self.check(colour.name() == GLASS and colour.alpha() == 255,
                       f"{name}'s background is {colour.name()} at alpha {colour.alpha()}, not {GLASS} at 255")

        def version_shown(self, menu: QObject) -> None:
            """The menu ends with the version this window runs, as text only: a disabled entry."""
            line = menu.findChild(QObject, "versionItem")
            self.check(line is not None, "the menu has no version")
            if line is None:
                return
            self.check(line.property("text") == f"Tokenoia {__version__}",
                       f"the menu's version line says {line.property('text')!r}, not 'Tokenoia {__version__}'")
            self.check(line.property("enabled") is False, "the menu's version line can be chosen")
            bottom = line.mapToScene(QPointF(0, line.property("height"))).y()
            _, y, _, height = self.scene_rect(menu)
            self.check(0 <= y + height - bottom <= 10, "the menu doesn't end with the version")

        def menu_open(self) -> None:
            menu = self.window.findChild(QObject, "buttonMenu")
            self.check(menu is not None and menu.property("opened") is True, "openMenu() didn't open ⋮'s menu")
            self.check(call(self.window, "menuFits") is True, "⋮'s menu doesn't fit in the window at 360 × 440")
            if menu is not None:
                self.version_shown(menu)
                self.opaque_glass(menu, "the menu")
                x, y, _, height = self.scene_rect(menu)
                ratio = self.window.devicePixelRatio()
                shot = self.window.grabWindow()
                edge = shot.pixelColor(round(x * ratio), round((y + height / 2) * ratio))
                fill = shot.pixelColor(round((x + 4) * ratio), round((y + 4) * ratio))
                self.check(edge.lightness() >= fill.lightness() + 10,
                           f"the menu's edge, {edge.name()}, can't be told from its dark background")
            QTest.keyClick(self.window, Qt.Key.Key_Escape)
            self.later(100, self.menu_closed)

        def menu_closed(self) -> None:
            menu = self.window.findChild(QObject, "buttonMenu")
            self.check(menu is not None and menu.property("opened") is False, "Esc didn't close the menu")
            self.check(self.window.isVisible(), "Esc closed the window, not the menu")
            if menu is None:
                self.open_popover()
                return
            # The menu again, in a font too large for the window: its entries take the menu's font, and Qt moves the
            # menu up and shrinks it to keep it inside the window, which menuFits() must see.
            self.menu_font = menu.property("font")
            big = QFont(self.menu_font)
            big.setPixelSize(BIG_FONT_PX)
            menu.setProperty("font", big)
            call(self.window, "openMenu")
            self.later(200, self.tall_menu)

        def tall_menu(self) -> None:
            menu = self.window.findChild(QObject, "buttonMenu")
            self.check(menu.property("opened") is True, "openMenu() didn't open ⋮'s menu again")
            self.check(call(self.window, "menuFits") is False, "menuFits() is true for a menu taller than the window")
            QMetaObject.invokeMethod(menu, "close")
            menu.setProperty("font", self.menu_font)
            self.later(100, self.open_popover)

        def open_popover(self) -> None:
            popover = self.window.findChild(QObject, "transparencyPopup")
            if popover is None:
                self.failures.append("no transparency popover")
                self.last_esc()
                return
            QMetaObject.invokeMethod(popover, "open")   # as the menus' "Transparency…" does, once the menu has gone
            self.later(200, self.popover_open)

        def popover_open(self) -> None:
            """The popover, in the middle of the window at 360 × 440 and opaque over it. Its slider has the keys: Right
            moves it a step, 5 %, and the bridge takes the value."""
            popover = self.window.findChild(QObject, "transparencyPopup")
            self.check(popover.property("opened") is True, "the transparency popover didn't open")
            x, y, width, height = self.scene_rect(popover)
            self.check(x >= -0.5 and y >= -0.5 and x + width <= self.window.width() + 0.5
                       and y + height <= self.window.height() + 0.5,
                       "the transparency popover doesn't fit in the window at 360 × 440")
            middle = (x + width / 2, y + height / 2)
            self.check(abs(middle[0] - self.window.width() / 2) <= 1 and abs(middle[1] - self.window.height() / 2) <= 1,
                       f"the transparency popover's middle is at {middle[0]:g}, {middle[1]:g}, not the window's")
            self.opaque_glass(popover, "the popover")
            QTest.keyClick(self.window, Qt.Key.Key_Right)
            self.check(self.bridge.transparency == 65,
                       f"Right on the popover's slider left the transparency at {self.bridge.transparency} %, not 65 %")
            QTest.keyClick(self.window, Qt.Key.Key_Escape)
            self.later(100, self.popover_closed)

        def popover_closed(self) -> None:
            popover = self.window.findChild(QObject, "transparencyPopup")
            self.check(popover.property("opened") is False, "Esc didn't close the transparency popover")
            self.check(self.window.isVisible(), "Esc closed the window, not the popover")
            self.window.showMaximized()
            self.later(300, self.maximized)

        def maximized(self) -> None:
            """Activate (a second `tokenoia dashboard`, the tray's "Open dashboard") brings the window forward as it
            is: a maximized window stays maximized. The token is in the environment for that call only."""
            self.check(bool(self.window.windowStates() & Qt.WindowState.WindowMaximized),
                       "showMaximized() didn't maximize the window")
            self.bridge.activate("tok-probe")
            self.check("XDG_ACTIVATION_TOKEN" not in os.environ, "activate() left XDG_ACTIVATION_TOKEN set")
            self.later(300, self.activated_maximized)

        def activated_maximized(self) -> None:
            self.check(bool(self.window.windowStates() & Qt.WindowState.WindowMaximized),
                       f"activate() un-maximized the window: its states are {self.window.windowStates()}")
            self.window.showMinimized()
            self.later(300, self.minimized)

        def minimized(self) -> None:
            """A minimized window comes back."""
            self.check(bool(self.window.windowStates() & Qt.WindowState.WindowMinimized),
                       "showMinimized() didn't minimize the window")
            self.bridge.activate("")
            self.later(300, self.activated_minimized)

        def activated_minimized(self) -> None:
            self.check(not self.window.windowStates() & Qt.WindowState.WindowMinimized,
                       "activate() left the window minimized")
            self.check(self.window.isVisible(), "activate() hid the window")
            self.last_esc()

        def last_esc(self) -> None:
            """With nothing open over it, Esc closes the window, which ends Qt's loop."""
            self.finished = True
            QTest.keyClick(self.window, Qt.Key.Key_Escape)
            self.check(not self.window.isVisible(), "Esc didn't close the window")
            self.finish()

    checks = Checks()
    env = {**os.environ, "XDG_CONFIG_HOME": str(tmp / "config"), "XDG_STATE_HOME": str(tmp / "state")}
    try:
        code = app.run_app(env, None, None, time.monotonic(), link=FakeLink(fixture_document()),
                           on_ready=checks.start)
    except app.MissingQmlModule as e:
        print(f"missing: the QML module {e.module}")
        return MISSING
    if code != 0:
        checks.failures.append(f"run_app returned {code}")
    for failure in checks.failures:
        print(f"FAIL: {failure}")
    return 1 if checks.failures else 0


def opening(tmp: Path, resized: tuple[int, int] | None) -> int:
    try:
        from PySide6.QtCore import QObject, QTimer

        from tokenoia.dashboard import app
    except ImportError as e:
        if not (e.name or "").startswith(("PySide6", "shiboken6")):
            raise
        print(f"missing: {e.name}")
        return MISSING
    full = json.loads(fixture_document())
    waiting = json.loads(fixture_document())
    said = {"text": "Waiting for the first reading", "detail": "", "level": "normal"}
    waiting["view"].update(items=[], headline=said)
    for provider in waiting["view"]["providers"]:
        provider.update(state="waiting", message="Waiting for the first reading", plan=None, data_as_of=None,
                        stale_as_of=None, meters=[], extra_text=None)

    class Link(FakeLink):
        def start(self, listener) -> None:
            self.listener = listener

    link = Link(json.dumps(waiting))

    def ready(window, bridge) -> None:
        def show(when: str) -> None:
            view = window.findChild(QObject, "view")
            print(json.dumps({"when": when, "size": [window.width(), window.height()],
                              "content": math.ceil(view.property("implicitHeight")),
                              "screen": window.screen().availableGeometry().height()}))

        def before() -> None:
            show("waiting")
            if resized is not None:
                window.resize(*resized)
            QTimer.singleShot(200, read)

        def read() -> None:
            link.listener.snapshot_changed(json.dumps(full))
            QTimer.singleShot(500, after)

        def after() -> None:
            show("read")
            window.close()

        QTimer.singleShot(500, before)

    env = {**os.environ, "XDG_CONFIG_HOME": str(tmp / "config"), "XDG_STATE_HOME": str(tmp / "state")}
    try:
        return app.run_app(env, None, None, time.monotonic(), link=link, on_ready=ready)
    except app.MissingQmlModule as e:
        print(f"missing: the QML module {e.module}")
        return MISSING


def on_bus(marker: str) -> int:
    try:
        from PySide6.QtCore import QTimer

        from tokenoia.dashboard import app, launch
    except ImportError as e:
        if not (e.name or "").startswith(("PySide6", "shiboken6")):
            raise
        print(f"missing: {e.name}", flush=True)
        return MISSING

    def start(env, bus, instance, t0) -> int:
        def ready(window, bridge) -> None:
            seen = {"snapshot": False, "refreshed": False}

            def on_doc() -> None:
                if not seen["snapshot"] and marker in bridge.docJson:
                    seen["snapshot"] = True
                    print("snapshot", flush=True)
                    QTimer.singleShot(0, bridge.refresh)   # after the model's event has ended

            def on_status() -> None:
                holds = json.loads(bridge.holdsJson)
                if seen["snapshot"] and not seen["refreshed"] and any(h["provider"] == "claude" for h in holds):
                    seen["refreshed"] = True
                    print("refreshed", flush=True)

            bridge.docChanged.connect(on_doc)
            bridge.statusChanged.connect(on_status)
            if instance is not None:
                activate = instance.on_activate   # the bridge's, as run_app has set it

                def activated(token: str) -> None:
                    print(f"activated {token}", flush=True)
                    activate(token)
                    QTimer.singleShot(0, window.close)

                instance.on_activate = activated
            print("ready", flush=True)

        try:
            return app.run_app(env, bus, instance, t0, on_ready=ready)
        except app.MissingQmlModule as e:
            print(f"missing: the QML module {e.module}", flush=True)
            return MISSING

    return launch.run(dict(os.environ), sys.stderr, start_app=start)


def main(argv: list[str]) -> int:
    if argv[:1] == ["--bus"] and len(argv) == 3:
        sys.path.insert(0, argv[1])
        return on_bus(argv[2])
    if argv[:1] == ["--opening"] and len(argv) in (3, 5):
        sys.path.insert(0, argv[1])
        return opening(Path(argv[2]), (int(argv[3]), int(argv[4])) if len(argv) == 5 else None)
    if len(argv) == 2:
        sys.path.insert(0, argv[0])
        return smoke(Path(argv[1]))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
