"""DBusApi on the private bus of dbus-run-session.

The API is exported on the session bus connection (Gio.bus_get_sync), whose calls are dispatched on the default main
context. Each test body runs on the service's event loop, a GLibEventLoop over that context, and calls the API from a
connection of its own with awaited async Gio calls, never call_sync, which would block the context that has to
dispatch the handler. Clients address the API by the session connection's unique name: the test never owns
io.github.tokenoia, which test_run_service needs free.
"""
import asyncio
import json
import os
import unittest
from datetime import UTC, datetime

# Imported at module level, during test discovery: PyGObject 3.56 raises DeprecationWarnings of its own while it
# loads GLib and gi.events, and unittest prints the warnings raised while tests run.
from gi.events import GLibEventLoop
from gi.repository import Gio, GLib

from tokenoia.dbus_api import INTERFACE, INTROSPECTION_XML, OBJECT_PATH, DBusApi

HISTORY_AT = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
SINCE_EPOCH = 1795860000   # HISTORY_AT
DOC = {"version": 1, "generated_at": "2026-11-28T10:00:00Z", "role": "primary",
       "providers": {"claude": None, "codex": None}, "offers": [], "warnings": []}
RESET = {"outcome": "reset", "message": "Reset done. Your Codex limits are back."}
DIAL = {"used": 34, "pace": None, "level": "normal", "stale": False}
TRAY = {"label": "C 34%", "providers": [{"letter": "C", "badge": True, "dials": [DIAL]}],
        "rows": ["Claude 5h 34 %", "Free_reset: 3 h left"], "refresh": {"label": "Refresh in 2 min", "enabled": False}}
SETTINGS_URI = "file:///home/someone/.config/tokenoia/config.toml"
INVALID_ARGS = "org.freedesktop.DBus.Error.InvalidArgs"
FAILED = "org.freedesktop.DBus.Error.Failed"


def connect():
    """Return a new connection to the session bus, so that closing it ends only what the test did on it."""
    return Gio.DBusConnection.new_for_address_sync(
        os.environ["DBUS_SESSION_BUS_ADDRESS"],
        Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)


def on_glib_loop(coro):
    return asyncio.run(coro, loop_factory=lambda: GLibEventLoop(GLib.MainContext.default()))


def remote_error(e: GLib.Error) -> str | None:
    return Gio.DBusError.get_remote_error(e)


class StubHandlers:
    """ApiHandlers that record their calls. Each answer can be swapped per test."""

    def __init__(self):
        self.calls = []
        self.doc = DOC
        self.refresh_answer = (False, 75)
        self.redeem_error: BaseException | None = None
        self.confirm_entered = asyncio.Event()
        self.confirm_forever = False
        self.snapshot_error: BaseException | None = None
        self.settings_error: BaseException | None = None

    def get_snapshot(self):
        self.calls.append(("get_snapshot",))
        if self.snapshot_error is not None:
            raise self.snapshot_error
        return self.doc

    def get_history(self, provider, window_key, since):
        self.calls.append(("get_history", provider, window_key, since))
        return [(HISTORY_AT, 47.0)]

    def refresh(self, provider):
        self.calls.append(("refresh", provider))
        return self.refresh_answer

    async def request_redeem(self, credit_id):
        self.calls.append(("request_redeem", credit_id))
        if self.redeem_error is not None:
            raise self.redeem_error
        return {"eligible": False, "reason": "No reset credit is available."}

    async def confirm_redeem(self, attempt_id):
        self.calls.append(("confirm_redeem", attempt_id))
        self.confirm_entered.set()
        if self.redeem_error is not None:
            raise self.redeem_error
        if self.confirm_forever:
            await asyncio.Event().wait()
        await asyncio.sleep(0.1)
        return RESET

    def mark_offer_used(self, offer_id):
        self.calls.append(("mark_offer_used", offer_id))
        return offer_id == "a1b2c3d4"

    def set_widget_active(self, sender, instance, active):
        self.calls.append(("set_widget_active", sender, instance, active))

    def get_tray(self):
        self.calls.append(("get_tray",))
        return TRAY

    def refresh_all(self):
        self.calls.append(("refresh_all",))

    def prepare_settings(self):
        self.calls.append(("prepare_settings",))
        if self.settings_error is not None:
            raise self.settings_error
        return SETTINGS_URI


class DBusApiTest(unittest.TestCase):
    def setUp(self):
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)   # held: GIO keeps only a weak reference to it
        self.handlers = StubHandlers()
        self.api = DBusApi(self.bus, self.handlers)
        self.addCleanup(self.api.close)
        self.client = connect()
        self.addCleanup(self.client.close_sync, None)

    async def call(self, method, signature=None, args=(), reply_type=None, timeout_ms=5000):
        """Call method of the API from the client connection and return its unpacked reply."""
        parameters = GLib.Variant(signature, args) if signature else None
        reply = await self.client.call(self.bus.get_unique_name(), OBJECT_PATH, INTERFACE, method, parameters,
                                       GLib.VariantType(reply_type) if reply_type else None, Gio.DBusCallFlags.NONE,
                                       timeout_ms)
        return reply.unpack()

    async def call_error(self, method, signature=None, args=(), timeout_ms=5000):
        """Call method and return the D-Bus error name and message it fails with."""
        with self.assertRaises(GLib.Error) as caught:
            await self.call(method, signature, args, timeout_ms=timeout_ms)
        return remote_error(caught.exception), caught.exception.message

    def test_introspection_declares_the_interface(self):
        [interface] = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION_XML).interfaces
        self.assertEqual(interface.name, "io.github.tokenoia.Service1")
        signatures = {m.name: ("".join(a.signature for a in m.in_args), "".join(a.signature for a in m.out_args))
                      for m in interface.methods}
        self.assertEqual(signatures, {"GetSnapshot": ("", "s"), "GetHistory": ("ssx", "s"), "Refresh": ("s", "bi"),
                                      "RequestRedeem": ("s", "s"), "ConfirmRedeem": ("s", "s"),
                                      "MarkOfferUsed": ("s", "b"), "SetWidgetActive": ("sb", ""),
                                      "GetTray": ("", "s"), "RefreshAll": ("", ""), "PrepareSettings": ("", "s")})
        self.assertEqual({s.name: "".join(a.signature for a in s.args) for s in interface.signals},
                         {"SnapshotChanged": "s", "EventRaised": "s", "TrayChanged": "s"})

    def test_get_snapshot(self):
        async def body():
            (text,) = await self.call("GetSnapshot", reply_type="(s)")
            self.assertEqual(json.loads(text), DOC)
        on_glib_loop(body())

    def test_refresh_returns_tuple(self):
        async def body():
            self.assertEqual(await self.call("Refresh", "(s)", ("codex",), "(bi)"), (False, 75))
            self.assertEqual(self.handlers.calls, [("refresh", "codex")])
        on_glib_loop(body())

    def test_invalid_provider(self):
        async def body():
            name, _ = await self.call_error("Refresh", "(s)", ("gemini",))
            self.assertEqual(name, INVALID_ARGS)
            self.assertEqual(self.handlers.calls, [])   # checked before any handler runs
        on_glib_loop(body())

    def test_get_history(self):
        async def body():
            (text,) = await self.call("GetHistory", "(ssx)", ("codex", "codex:10080", SINCE_EPOCH), "(s)")
            self.assertEqual(json.loads(text), [["2026-11-28T10:00:00Z", 47.0]])
            self.assertEqual(self.handlers.calls, [("get_history", "codex", "codex:10080", HISTORY_AT)])
            self.assertIs(self.handlers.calls[0][3].tzinfo, UTC)   # since is aware
            name, _ = await self.call_error("GetHistory", "(ssx)", ("gemini", "codex:10080", SINCE_EPOCH))
            self.assertEqual(name, INVALID_ARGS)
            name, _ = await self.call_error("GetHistory", "(ssx)", ("codex", "codex:10080", 2 ** 62))
            self.assertEqual(name, INVALID_ARGS)
            self.assertEqual(len(self.handlers.calls), 1)
        on_glib_loop(body())

    def test_mark_offer_used(self):
        async def body():
            self.assertEqual(await self.call("MarkOfferUsed", "(s)", ("a1b2c3d4",), "(b)"), (True,))
            self.assertEqual(await self.call("MarkOfferUsed", "(s)", ("deadbeef",), "(b)"), (False,))
        on_glib_loop(body())

    def test_set_widget_active_passes_sender(self):
        async def body():
            self.assertEqual(await self.call("SetWidgetActive", "(sb)", ("7", True), "()"), ())
            self.assertEqual(self.handlers.calls, [("set_widget_active", self.client.get_unique_name(), "7", True)])
        on_glib_loop(body())

    def test_get_tray(self):
        async def body():
            (text,) = await self.call("GetTray", reply_type="(s)")
            self.assertEqual(json.loads(text), TRAY)
            self.assertEqual(self.handlers.calls, [("get_tray",)])
        on_glib_loop(body())

    def test_refresh_all(self):
        async def body():
            self.assertEqual(await self.call("RefreshAll", reply_type="()"), ())
            self.assertEqual(self.handlers.calls, [("refresh_all",)])
        on_glib_loop(body())

    def test_prepare_settings(self):
        async def body():
            self.assertEqual(await self.call("PrepareSettings", reply_type="(s)"), (SETTINGS_URI,))
        on_glib_loop(body())

    def test_prepare_settings_failure_is_failed_and_logged_by_type(self):
        # The path is under the user's home: neither the reply nor the log names it.
        self.handlers.settings_error = PermissionError(13, "Permission denied", "/home/someone/.config/tokenoia")

        async def body():
            with self.assertLogs("tokenoia.dbus_api", "WARNING") as logs:
                name, message = await self.call_error("PrepareSettings")
            self.assertEqual(name, FAILED)
            self.assertNotIn("someone", message)
            self.assertEqual(logs.output, ["WARNING:tokenoia.dbus_api:PrepareSettings failed (PermissionError)"])
        on_glib_loop(body())

    def test_signals(self):
        async def body():
            loop = asyncio.get_running_loop()
            received = {"SnapshotChanged": loop.create_future(), "EventRaised": loop.create_future(),
                        "TrayChanged": loop.create_future()}

            def on_signal(connection, sender, path, interface, signal, parameters):
                received[signal].set_result(parameters.unpack())

            subscription = self.client.signal_subscribe(self.bus.get_unique_name(), INTERFACE, None, OBJECT_PATH,
                                                        None, Gio.DBusSignalFlags.NONE, on_signal)
            try:
                # Once the bus answers, it has the subscription's match rule, sent before the call.
                await self.client.call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                                       "GetId", None, None, Gio.DBusCallFlags.NONE, 5000)
                event = {"kind": "reset", "provider": "codex", "window_key": "codex:10080"}
                self.api.emit_snapshot_changed(DOC)
                self.api.emit_event(event)
                self.api.emit_tray_changed(TRAY)
                (doc_text,) = await asyncio.wait_for(received["SnapshotChanged"], 5)
                (event_text,) = await asyncio.wait_for(received["EventRaised"], 5)
                (tray_text,) = await asyncio.wait_for(received["TrayChanged"], 5)
                self.assertEqual((json.loads(doc_text), json.loads(event_text)), (DOC, event))
                self.assertEqual(json.loads(tray_text), TRAY)   # the "·" and the "_" as they are
            finally:
                self.client.signal_unsubscribe(subscription)
        on_glib_loop(body())

    def test_redeem_not_supported(self):
        self.handlers.redeem_error = NotImplementedError()

        async def body():
            for method in ("RequestRedeem", "ConfirmRedeem"):
                name, _ = await self.call_error(method, "(s)", ("x",))
                self.assertEqual(name, "io.github.tokenoia.Error.NotSupported")
        on_glib_loop(body())

    def test_request_redeem_returns_the_answer(self):
        async def body():
            (text,) = await self.call("RequestRedeem", "(s)", ("cr-1",), "(s)", timeout_ms=60000)
            self.assertEqual(json.loads(text), {"eligible": False, "reason": "No reset credit is available."})
            self.assertEqual(self.handlers.calls, [("request_redeem", "cr-1")])
        on_glib_loop(body())

    def test_confirm_redeem_async(self):
        async def body():
            (text,) = await self.call("ConfirmRedeem", "(s)", ("att-1",), "(s)", timeout_ms=60000)
            self.assertEqual(json.loads(text), RESET)
            self.assertEqual(self.handlers.calls, [("confirm_redeem", "att-1")])
        on_glib_loop(body())

    def test_confirm_unknown_attempt_error(self):
        self.handlers.redeem_error = KeyError("att-1")

        async def body():
            name, _ = await self.call_error("ConfirmRedeem", "(s)", ("att-1",))
            self.assertEqual(name, "io.github.tokenoia.Error.UnknownAttempt")
        on_glib_loop(body())

    def test_cancel_pending_answers_shutting_down(self):
        self.handlers.confirm_forever = True

        async def body():
            call = asyncio.ensure_future(self.call_error("ConfirmRedeem", "(s)", ("att-1",), timeout_ms=60000))
            await asyncio.wait_for(self.handlers.confirm_entered.wait(), 5)
            await self.api.cancel_pending()
            self.assertEqual(await asyncio.wait_for(call, 5),
                             (FAILED, f"GDBus.Error:{FAILED}: Tokenoia is shutting down."))
        on_glib_loop(body())

    def test_handler_error_is_failed_and_logged_by_type(self):
        self.handlers.snapshot_error = RuntimeError("a title that must not reach the log")

        async def body():
            with self.assertLogs("tokenoia.dbus_api", "WARNING") as logs:
                name, _ = await self.call_error("GetSnapshot")
            self.assertEqual(name, FAILED)
            self.assertEqual(logs.output, ["WARNING:tokenoia.dbus_api:GetSnapshot failed (RuntimeError)"])
        on_glib_loop(body())
