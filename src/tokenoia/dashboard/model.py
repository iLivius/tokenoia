"""The dashboard's state: the document it shows, where that came from, and how the service is doing.

DashboardModel holds no Qt and no Gio, so the tests drive it with fakes. The link (link.ServiceLink) tells it when the
service's name appears and vanishes, and passes on SnapshotChanged and the answers to its calls; the timers
(link.GLibTimers) run its retries, its 60 s poll and its notes; load_saved reads the saved state while the service is
down (saved_state.load_saved_document: built from tokenoia.db, with state.json as the fallback). app.QmlBridge shows its
fields to QML and calls refresh() for the Refresh button.
Once an event has changed doc_json or from_service, on_doc runs; once it has changed any other field, on_status runs:
a status change doesn't make QML parse the document again.

The service is "up" once it has answered since its name last appeared; "starting" while the name has an owner that
hasn't answered yet, or answered that it has no such object (the service owns its name before it exports its API);
"down" while nobody owns the name, and then the saved state stands in. The model never starts the service: the link
calls with NO_AUTO_START. Only the answer to the latest GetSnapshot round counts, and SnapshotChanged starts a round
of its own, so an older answer never replaces a newer document.
"""
import functools
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

log = logging.getLogger(__name__)

GONE = frozenset(f"org.freedesktop.DBus.Error.{n}" for n in ("ServiceUnknown", "NameHasNoOwner", "NoReply"))
STARTING = frozenset(f"org.freedesktop.DBus.Error.{n}" for n in ("UnknownMethod", "UnknownObject",
                                                                  "UnknownInterface"))
RETRY_AFTER_APPEARED_S = (1, 5)      # measured from the appearance
RETRY_AFTER_ERROR_S = 5
POLL_S = 60
NOTE_S = 10
REFRESHING_CAP_S = 30

NOT_RUNNING = "Tokenoia isn't running."
STILL_STARTING = "Tokenoia is still starting."
NO_ANSWER_IN_TIME = "Tokenoia didn't answer in time."
NOT_JSON = "Tokenoia returned something that isn't JSON."
NO_VIEW = "Tokenoia couldn't build its view. Its log says why: journalctl --user -u tokenoia"


@dataclass(frozen=True)
class CallError:
    """Why a call to the service failed: its owner is gone, it hasn't exported its API yet (starting), it didn't
    answer in time, or something else."""
    kind: Literal["gone", "starting", "timeout", "other"]
    name: str                       # the D-Bus error name, or "timeout"


class Link(Protocol):
    """The service, as the model reaches it. Each on_done runs once, later, with the answer or the error."""

    def has_owner(self) -> bool:
        """Whether the service's name has an owner, as far as the link knows."""
        ...

    def get_snapshot(self, on_done: Callable[[str | None, CallError | None], None]) -> None:
        """Call GetSnapshot; on_done gets the document's JSON text, or the error."""
        ...

    def refresh(self, provider: str, on_done: Callable[[tuple[bool, int] | None, CallError | None], None]) -> None:
        """Call Refresh(provider); on_done gets (accepted, retry_after_s), or the error."""
        ...


class Timers(Protocol):
    """One-shot timers by name."""

    def start(self, name: str, seconds: float, callback: Callable[[], None]) -> None:
        """(Re)start the timer name: callback runs once, seconds from now, unless the timer is stopped or restarted."""
        ...

    def stop(self, name: str) -> None:
        ...


def _event(handler: Callable) -> Callable:
    """Make a method an event of the model: once the outermost event running ends, on_doc and on_status run for what
    changed. An event that runs inside another one, as when a link answers at once, reports through the outer one."""
    @functools.wraps(handler)
    def run(self: "DashboardModel", *args) -> None:
        if self._before is not None:
            handler(self, *args)
            return
        self._before = (self._doc_fields(), self._status_fields())
        try:
            handler(self, *args)
        finally:
            (doc, status), self._before = self._before, None
            if doc != self._doc_fields():
                self._on_doc()
            if status != self._status_fields():
                self._on_status()
    return run


class DashboardModel:
    """What the dashboard shows, kept up to date from the service and, while it is down, from the saved state.

    doc_json is the state document's JSON, as GetSnapshot gave it, or the saved one re-serialized; "" for none.
    from_service is false for saved data. service_state is "up", "starting" or "down". loading is true only until
    prime(). error_text is one line, or "". note is the 10 s note in the footer, or "". holds are the providers that
    refused a refresh, as {"provider", "name", "untilMs"} (milliseconds since the epoch, from now_ms). refreshing is
    true from an accepted refresh until the next document, or for 30 s at most.

    The timers it uses are "retry", "poll", "note" and "refreshing". link is None without a session bus: then the
    service counts as down and only the saved state shows.
    """

    def __init__(self, link: Link | None, timers: Timers, load_saved: Callable[[], tuple[dict | None, str | None]],
                 now_ms: Callable[[], int], on_doc: Callable[[], None], on_status: Callable[[], None]) -> None:
        self._link = link
        self._timers = timers
        self._load_saved = load_saved
        self._now_ms = now_ms
        self._on_doc = on_doc
        self._on_status = on_status
        self.doc_json = ""
        self.from_service = False
        self.service_state = "down"
        self.loading = True
        self.error_text = ""
        self.note = ""
        self.holds: list[dict] = []
        self.refreshing = False
        self._doc: dict | None = None   # doc_json, parsed
        self._round = 0                 # the latest GetSnapshot round; SnapshotChanged takes one too
        self._retried = False           # the one retry after a failed answer is used, until a good document comes
        self._before: tuple | None = None   # the fields when the outermost event began

    # --- events

    @_event
    def prime(self, text: str | None, error: CallError | None) -> None:
        """Take the outcome of the first GetSnapshot, made before the window shows: the document, or the error, and
        then the saved state stands in. Starts the 60 s poll."""
        if text is not None:
            self._take(text)
        else:
            kind = error.kind if error is not None else "other"
            self.service_state = "starting" if kind in ("starting", "timeout") else "down"
            self._read_saved()
        self.loading = False
        self._timers.start("poll", POLL_S, self.poll)

    @_event
    def name_appeared(self) -> None:
        """The service's name has an owner: ask it for the document now, and again 1 s and 5 s after the appearance
        while it hasn't answered (it owns the name before it exports its API)."""
        self._retried = False
        if self.service_state != "up":
            self.service_state = "starting"
            self._timers.start("retry", RETRY_AFTER_APPEARED_S[0], lambda: self._retry_after_appeared(1))
        self._ask()

    @_event
    def name_vanished(self) -> None:
        """Nobody owns the service's name any more: down, and the saved state stands in."""
        self._vanish()

    @_event
    def snapshot_changed(self, text: str) -> None:
        """The service published a new document."""
        self._round += 1   # so an older GetSnapshot answer still in flight is dropped
        self._take(text)

    @_event
    def poll(self) -> None:
        """Every 60 s: a fresh document (GetSnapshot rebuilds it, countdowns included), or the saved state again."""
        self._timers.start("poll", POLL_S, self.poll)
        if self._has_owner():
            self._ask()
        else:
            self._read_saved()

    @_event
    def refresh(self) -> None:
        """The Refresh button. Ask the service to read every provider of the document now, as the widget does; while
        an error shows, ask for a new document too, so Refresh doubles as Retry. While the service is down, say so for
        10 s and read the saved state again. Expired holds go first."""
        now = self._now_ms()
        self.holds = [h for h in self.holds if h["untilMs"] > now]
        if self.service_state == "down" or self._link is None:
            self._show_note(NOT_RUNNING)
            self._read_saved()
            return
        if self.error_text:
            self._ask()
        for provider, name in self._providers():
            self._link.refresh(provider, lambda answer, error, provider=provider, name=name:
                               self._refreshed(provider, name, answer, error))

    # --- answers and timers

    @_event
    def _answered(self, round_: int, text: str | None, error: CallError | None) -> None:
        if round_ != self._round:
            return   # a newer round, or SnapshotChanged, came since
        if error is None:
            self._take(text)
        elif error.kind == "starting" and self._has_owner():
            self.service_state = "starting"   # no banner: it answers once its API is exported
        elif error.kind in ("starting", "gone"):
            self._gone()
        elif error.kind == "timeout":
            self.error_text = NO_ANSWER_IN_TIME   # the state stays
        else:
            self.error_text = f"Tokenoia didn't answer: {error.name}"
            self._retry_once()

    @_event
    def _refreshed(self, provider: str, name: str, answer: tuple[bool, int] | None, error: CallError | None) -> None:
        if error is not None:
            if error.kind == "gone":
                self._show_note(NOT_RUNNING)
                if self.service_state != "down":   # not again for the second provider
                    self._vanish()
            elif error.kind == "starting":
                self._show_note(STILL_STARTING)
            elif error.kind == "timeout":
                self._show_note(NO_ANSWER_IN_TIME)
            else:
                self._show_note(f"Refresh failed: {error.name}")
            return
        accepted, retry_after_s = answer
        holds = [h for h in self.holds if h["provider"] != provider]
        if accepted:
            self.refreshing = True
            self._timers.start("refreshing", REFRESHING_CAP_S, self._refreshing_over)
        elif retry_after_s > 0:   # (False, 0): switched off, so nothing shows
            holds.append({"provider": provider, "name": name, "untilMs": self._now_ms() + retry_after_s * 1000})
        self.holds = holds

    @_event
    def _retry_after_appeared(self, i: int) -> None:
        """The retry RETRY_AFTER_APPEARED_S[i - 1] s after the appearance. The next one is armed before the call, so
        a call that fails at once can't skip it."""
        if self.service_state == "up":
            return
        if i < len(RETRY_AFTER_APPEARED_S):
            self._timers.start("retry", RETRY_AFTER_APPEARED_S[i] - RETRY_AFTER_APPEARED_S[i - 1],
                               lambda: self._retry_after_appeared(i + 1))
        self._ask()

    @_event
    def _retry_after_error(self) -> None:
        if self._has_owner():
            self._ask()

    @_event
    def _clear_note(self) -> None:
        self.note = ""

    @_event
    def _refreshing_over(self) -> None:
        self.refreshing = False

    # --- helpers, run inside an event

    def _ask(self) -> None:
        """GetSnapshot in a new round."""
        if self._link is None:
            return
        self._round += 1
        round_ = self._round
        self._link.get_snapshot(lambda text, error: self._answered(round_, text, error))

    def _take(self, text: str | None) -> None:
        """An answer of the latest round, or SnapshotChanged: the service is up, whatever it sent. Text that isn't a
        JSON object, or a document without a view, leaves the last good document showing, with an error line."""
        self.service_state = "up"
        try:
            doc = json.loads(text)
        except (TypeError, ValueError, RecursionError):
            doc = None
        if not isinstance(doc, dict):
            self.error_text = NOT_JSON
            self._retry_once()
        elif not isinstance(doc.get("view"), dict):   # the service logged why (state_doc.build_view_or_none)
            self.error_text = NO_VIEW
            self._retry_once()
        else:
            self._doc, self.doc_json, self.from_service = doc, text, True
            self.error_text = ""
            self.loading = False
            self.refreshing = False
            self._retried = False
            self._timers.stop("retry")
            self._timers.stop("refreshing")

    def _vanish(self) -> None:
        """As the name vanishing: an answer still in flight comes from the owner that left, so it is dropped."""
        self._round += 1
        self._retried = False
        self._gone()

    def _gone(self) -> None:
        """Nobody serves the API: down, and the saved state stands in."""
        self.service_state = "down"
        self.refreshing = False
        self._timers.stop("retry")
        self._timers.stop("refreshing")
        self._read_saved()

    def _read_saved(self) -> None:
        """Show the saved document, its view built for now, with the config's problem as the error line, if any. When
        it can't be read, the document showing stays, though no longer counted as the service's."""
        self.from_service = False
        try:
            doc, problem = self._load_saved()
        except Exception as e:
            # Mostly OSError, ValueError and sqlite3.Error, whose text may name paths in the user's home: the type only.
            log.warning("The saved state can't be read (%s)", type(e).__name__)
            return
        self._doc = doc
        self.doc_json = "" if doc is None else json.dumps(doc)
        self.error_text = problem or ""

    def _retry_once(self) -> None:
        """Ask again in 5 s, once until a good document comes: a service that keeps failing waits for the poll."""
        if not self._retried:
            self._retried = True
            self._timers.start("retry", RETRY_AFTER_ERROR_S, self._retry_after_error)

    def _show_note(self, text: str) -> None:
        self.note = text
        self._timers.start("note", NOTE_S, self._clear_note)

    def _has_owner(self) -> bool:
        return self._link is not None and self._link.has_owner()

    def _providers(self) -> list[tuple[str, str]]:
        """The id and name of each provider in the document's view."""
        view = self._doc.get("view") if self._doc is not None else None
        providers = view.get("providers") if isinstance(view, dict) else None
        found = []
        for p in providers if isinstance(providers, list) else ():
            if isinstance(p, dict) and isinstance(p.get("id"), str):
                found.append((p["id"], p["name"] if isinstance(p.get("name"), str) else p["id"]))
        return found

    def _doc_fields(self) -> tuple:
        return self.doc_json, self.from_service

    def _status_fields(self) -> tuple:
        return (self.service_state, self.loading, self.error_text, self.note, [dict(h) for h in self.holds],
                self.refreshing)
