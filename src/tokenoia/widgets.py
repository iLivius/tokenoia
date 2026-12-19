"""Which panel widgets are showing the numbers, so the tray item can step aside.

A widget says SetWidgetActive(instance, active) over D-Bus. Its claim lasts until it withdraws it, its bus name
vanishes (the shell crashed or the widget was removed), or it goes LEASE_SECONDS without renewing it, so a dead
widget never leaves the tray item hidden: a widget removed while the service was restarting never gets its false
through, but it stops renewing. The panel widget renews its claim with every GetSnapshot answer, once a minute.

The bus watching is injected: production passes closures over Gio.bus_watch_name_on_connection and
Gio.bus_unwatch_name. So is the time: callers pass `now`, monotonic seconds, and call expire(now) to let claims lapse.
"""
from collections.abc import Callable

LEASE_SECONDS = 300   # a claim not renewed for longer than this lapses


class WidgetPresence:
    def __init__(self, watch: Callable[[str, Callable[[], None]], int], unwatch: Callable[[int], None],
                 on_change: Callable[[bool], None]) -> None:
        """watch(sender, on_vanished) starts watching a bus name and returns an id for unwatch."""
        self._watch = watch
        self._unwatch = unwatch
        self._on_change = on_change
        self._claims: dict[str, dict[str, float]] = {}   # sender -> {instance: when it was last claimed} (never empty)
        self._watches: dict[str, int] = {}               # sender -> watch id
        self._active = False

    @property
    def active(self) -> bool:
        """True while any (sender, instance) is active."""
        return self._active

    def set_active(self, sender: str, instance: str, active: bool, now: float) -> None:
        """Record a claim (renewing it when held already) or its withdrawal, at monotonic time now."""
        if active:
            if sender not in self._claims:
                self._claims[sender] = {}
                self._watches[sender] = self._watch(sender, lambda: self._vanished(sender))
            self._claims[sender][instance] = now
        elif sender in self._claims:
            self._claims[sender].pop(instance, None)
            if not self._claims[sender]:
                self._drop(sender)
        self._update()

    def expire(self, now: float) -> None:
        """Drop the claims last made more than LEASE_SECONDS before now."""
        for sender, claims in list(self._claims.items()):
            for instance, claimed_at in list(claims.items()):
                if now - claimed_at > LEASE_SECONDS:
                    del claims[instance]
            if not claims:
                self._drop(sender)
        self._update()

    def _vanished(self, sender: str) -> None:
        if sender in self._claims:
            self._drop(sender)
            self._update()

    def _drop(self, sender: str) -> None:
        del self._claims[sender]
        self._unwatch(self._watches.pop(sender))

    def _update(self) -> None:
        active = bool(self._claims)
        if active != self._active:
            self._active = active
            self._on_change(active)
