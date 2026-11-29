"""Which panel widgets are showing the numbers, so the tray item can step aside.

A widget says SetWidgetActive(instance, active) over D-Bus. Its claim lasts until it withdraws it or its bus name
vanishes (the shell crashed or the widget was removed), so a dead widget never leaves the tray item hidden. The
bus watching is injected: production passes closures over Gio.bus_watch_name_on_connection and Gio.bus_unwatch_name.
"""
from collections.abc import Callable


class WidgetPresence:
    def __init__(self, watch: Callable[[str, Callable[[], None]], int], unwatch: Callable[[int], None],
                 on_change: Callable[[bool], None]) -> None:
        """watch(sender, on_vanished) starts watching a bus name and returns an id for unwatch."""
        self._watch = watch
        self._unwatch = unwatch
        self._on_change = on_change
        self._instances: dict[str, set[str]] = {}   # sender -> its active instances (never empty)
        self._watches: dict[str, int] = {}          # sender -> watch id
        self._active = False

    @property
    def active(self) -> bool:
        """True while any (sender, instance) is active."""
        return self._active

    def set_active(self, sender: str, instance: str, active: bool) -> None:
        if active:
            if sender not in self._instances:
                self._instances[sender] = set()
                self._watches[sender] = self._watch(sender, lambda: self._vanished(sender))
            self._instances[sender].add(instance)
        elif sender in self._instances:
            self._instances[sender].discard(instance)
            if not self._instances[sender]:
                self._drop(sender)
        self._update()

    def _vanished(self, sender: str) -> None:
        if sender in self._instances:
            self._drop(sender)
            self._update()

    def _drop(self, sender: str) -> None:
        del self._instances[sender]
        self._unwatch(self._watches.pop(sender))

    def _update(self) -> None:
        active = bool(self._instances)
        if active != self._active:
            self._active = active
            self._on_change(active)
