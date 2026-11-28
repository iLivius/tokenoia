"""Checks the integration environment: PyGObject's GLib event loop and a private session bus.

`make test-integration` runs this module under dbus-run-session. unittest exits with status 5 when it
finds no tests, so this module also keeps the target passing before any other integration test exists.
"""
import asyncio
import unittest

# Imported at module level, during test discovery: PyGObject 3.56 raises two DeprecationWarnings of its
# own while it loads GLib and gi.events, and unittest prints the warnings raised while tests run.
import gi
from gi.events import GLibEventLoop
from gi.repository import Gio


class EnvironmentTest(unittest.TestCase):
    def test_pygobject_and_private_bus(self):
        self.assertGreaterEqual(gi.version_info, (3, 56, 0))
        self.assertTrue(issubclass(GLibEventLoop, asyncio.AbstractEventLoop))
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)  # raises GLib.Error when there is no session bus
        self.assertFalse(bus.is_closed())
