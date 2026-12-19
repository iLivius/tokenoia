"""A panel widget's presence over the real D-Bus path on the private bus: a client calls SetWidgetActive on the API,
the service watches its bus name (service._presence_watching), and closing the client's connection ends the claim.

Like test_dbus_api, the test body runs on the GLibEventLoop over the default main context, which dispatches the
handler and Gio's name-vanished callback, and the client's calls are awaited.
"""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path

from gi.events import GLibEventLoop
from gi.repository import Gio, GLib

from tokenoia.config import Config
from tokenoia.dbus_api import INTERFACE, OBJECT_PATH, DBusApi
from tokenoia.notifier import RecordingNotifier
from tokenoia.service import Service, _presence_watching
from tokenoia.store import Store
from tokenoia.timeutil import SystemClock


def connect():
    return Gio.DBusConnection.new_for_address_sync(
        os.environ["DBUS_SESSION_BUS_ADDRESS"],
        Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)


async def until(predicate, timeout=3.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("the condition never held")
        await asyncio.sleep(0.01)


class WidgetPresenceDbusTest(unittest.TestCase):
    def test_presence_follows_the_client_connection(self):
        async def body():
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            watch, unwatch = _presence_watching(bus)
            with tempfile.TemporaryDirectory() as d:
                store = Store(Path(d) / "t.db")
                try:
                    service = Service(Config(claude_enabled=False, codex_enabled=False), store, RecordingNotifier(),
                                      SystemClock(), presence_watch=watch, presence_unwatch=unwatch)
                    api = DBusApi(bus, service)
                    client = connect()
                    try:
                        await client.call(bus.get_unique_name(), OBJECT_PATH, INTERFACE, "SetWidgetActive",
                                          GLib.Variant("(sb)", ("7", True)), None, Gio.DBusCallFlags.NONE, 5000)
                        self.assertTrue(service._presence.active)
                    finally:
                        client.close_sync(None)
                    await until(lambda: not service._presence.active)
                    await asyncio.sleep(0.05)   # the deferred unwatch has run, without a warning
                    api.close()
                finally:
                    await service.close()
                    store.close()
        asyncio.run(body(), loop_factory=lambda: GLibEventLoop(GLib.MainContext.default()))


if __name__ == "__main__":
    unittest.main()
