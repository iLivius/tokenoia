"""A stand-in Tokenoia service for the integration tests: io.github.tokenoia on a private bus, answering with
tokenoia's own introspection XML, so a client meets the real interface without the real service.

Not a test_* module, so test discovery skips it; it is still part of the itests package, behind its guard.
"""
import json
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from gi.repository import Gio, GLib

from itests.test_notifier_dbus import connect
from tokenoia.dbus_api import BUS_NAME, INTERFACE, INTROSPECTION_XML, OBJECT_PATH
from tokenoia.model import Offer, Provider
from tokenoia.state_doc import build_state

T0 = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
OFFER = Offer("o1", Provider.CLAUDE, "Free full reset", datetime(2026, 12, 10, 22, 0, tzinfo=UTC), None, False, T0,
              "m1")
REFUSAL = (False, 40)   # Refresh's answer: not now, try again in 40 s


def document(now: datetime, offer_used: bool) -> dict:
    """A state document as the service builds it: Claude waiting for its first reading, and one offer."""
    return build_state({Provider.CLAUDE: None}, [], [replace(OFFER, used=offer_used)], [], "primary", now,
                       providers=(Provider.CLAUDE,), tz=UTC)


class StandIn:
    """io.github.tokenoia on a connection, thread and main context of its own, exporting INTROSPECTION_XML.

    It records every call as (method, *arguments). GetSnapshot answers the current document; Refresh answers
    refresh_answer, REFUSAL unless a test sets it; SetWidgetActive answers nothing; MarkOfferUsed marks the offer used
    and publishes, as the service does: the document changes and SnapshotChanged carries it. emit_snapshot() publishes
    too. Every document it sends lists the calls so far under "stand_in", so a test can wait for one to arrive.

    The first held_snapshots GetSnapshots get no answer when they come in. With release_held, each is answered just
    before the next GetSnapshot is, in order and with the document of its own time, as a slow service would; without
    it, never, neither with a document nor with an error, as for a call lost at Plasma's start.

    With export_after_s, it takes the name first and exports its object that many seconds later, as the service owns
    its name before it exports its API (service.py's _main): calls in between get UnknownMethod from GDBus.
    """

    def __init__(self, address: str, held_snapshots: int = 0, release_held: bool = True, export_after_s: float = 0.0):
        self.calls: list[tuple] = []
        self.refresh_answer = REFUSAL
        self._held_snapshots = held_snapshots
        self._release_held = release_held
        self._export_after_s = export_after_s
        self._held: list[tuple[Gio.DBusMethodInvocation, str]] = []   # each held call, with its document
        self._address = address
        self._doc = document(T0, offer_used=False)
        self._registration: int | None = None
        self._context = GLib.MainContext()
        self._loop = GLib.MainLoop(self._context)
        self._owned = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self):
        """Start the thread, and return once it owns the name: with the object exported, unless export_after_s."""
        self._thread.start()
        if not self._owned.wait(5):
            self.stop()
            raise AssertionError(f"the stand-in could not own {BUS_NAME}")

    def stop(self):
        """Quit the loop and join the thread, which releases the name. A second call does nothing."""
        if self._thread.is_alive():
            self._call_soon(self._loop.quit)
            self._thread.join(5)

    def emit_snapshot(self, doc: dict | None = None):
        """Publish from the stand-in's thread: SnapshotChanged with doc, which becomes the current document, or with
        the current one."""
        def emit():
            if doc is not None:
                self._doc = doc
            self._connection.emit_signal(None, OBJECT_PATH, INTERFACE, "SnapshotChanged",
                                         GLib.Variant("(s)", (self._json(),)))
        self._call_soon(emit)

    def _call_soon(self, function):
        def dispatch(*_):
            function()
            return GLib.SOURCE_REMOVE

        source = GLib.idle_source_new()
        source.set_callback(dispatch)
        source.attach(self._context)

    def _export(self):
        [interface] = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION_XML).interfaces
        self._registration = self._connection.register_object_with_closures2(OBJECT_PATH, interface, self._on_call,
                                                                              None, None)

    def _serve(self):
        self._context.push_thread_default()   # GDBus calls back on the thread-default main context
        try:
            self._connection = connect(self._address)
            if not self._export_after_s:
                self._export()
            owner = Gio.bus_own_name_on_connection(self._connection, BUS_NAME, Gio.BusNameOwnerFlags.NONE,
                                                   lambda *_: self._owned.set(), None)
            if self._export_after_s:
                source = GLib.timeout_source_new(round(self._export_after_s * 1000))
                source.set_callback(lambda *_: self._export() or GLib.SOURCE_REMOVE)
                source.attach(self._context)
            self._loop.run()
            Gio.bus_unown_name(owner)
            if self._registration is not None:
                self._connection.unregister_object(self._registration)
            self._connection.close_sync(None)
        finally:
            self._context.pop_thread_default()

    def _json(self) -> str:
        return json.dumps({**self._doc, "stand_in": {"calls": [list(call) for call in self.calls]}})

    def _get_snapshot(self, invocation: Gio.DBusMethodInvocation) -> None:
        if self.calls.count(("GetSnapshot",)) <= self._held_snapshots:
            self._held.append((invocation, self._json()))
            return
        if self._release_held:
            for held, text in self._held:
                held.return_value(GLib.Variant("(s)", (text,)))
            self._held.clear()
        invocation.return_value(GLib.Variant("(s)", (self._json(),)))

    def _on_call(self, connection, sender, path, interface, method, parameters, invocation):
        # GDBus has checked the method and its argument types against the introspection data.
        self.calls.append((method, *parameters.unpack()))
        match method:
            case "GetSnapshot":
                self._get_snapshot(invocation)
            case "Refresh":
                invocation.return_value(GLib.Variant("(bi)", self.refresh_answer))
            case "SetWidgetActive":
                invocation.return_value(None)
            case "MarkOfferUsed":
                self._doc = document(T0 + timedelta(minutes=5), offer_used=True)
                connection.emit_signal(None, OBJECT_PATH, INTERFACE, "SnapshotChanged",
                                       GLib.Variant("(s)", (self._json(),)))
                invocation.return_value(GLib.Variant("(b)", (True,)))
            case _:
                invocation.return_dbus_error("org.freedesktop.DBus.Error.Failed", "The stand-in doesn't do that.")
