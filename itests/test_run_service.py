"""tokenoia service as a child process, on the private bus of make test-integration.

The child must never call Notify while nobody owns org.freedesktop.Notifications. That bus reads the host's service
files, so such a Notify would start the host's notification daemon (plasma_waitforname on Kubuntu), which outlives the
bus. So the child's config mutes notifications, and the test of an invalid config, whose notification no config can
mute, runs a fake server. The child's folders point into a temporary folder, its home included, and both provider
binaries are /bin/false. Its PATH is a folder there that holds only a stub claude; the service adds ~/.local/bin and
the system folders to it (service.with_service_path). The scan for Claude Code copies takes the first claude on PATH,
the stub, and reads its version from the name of the file it links to. It reads npm's copies from their package.json.
So the child never starts a real claude or codex.
"""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from pathlib import Path

# Imported at module level, during test discovery: PyGObject 3.56 raises DeprecationWarnings of its own while it
# loads GLib, and unittest prints the warnings raised while tests run.
from gi.repository import Gio, GLib

import tokenoia
from itests.test_notifier_dbus import FakeNotificationServer
from tokenoia.shared import SHARED_FILE, read_shared

NAME = "io.github.tokenoia"
BUS = "org.freedesktop.DBus"
BUS_PATH = "/org/freedesktop/DBus"
DO_NOT_QUEUE = 4    # a RequestName flag
PRIMARY_OWNER = 1   # a RequestName reply
RELEASED = 1        # a ReleaseName reply
EXTENSION = "io.github.tokenoia.ShellExtension"   # owned by the GNOME Shell extension while it runs
API = ("/io/github/tokenoia", "io.github.tokenoia.Service1")
CONFIG = """mute_notifications = true
[claude]
binary = "/bin/false"
[codex]
binary = "/bin/false"
"""
INVALID = CONFIG.replace("[claude]\n", '[claude]\ninterval_minutes = "ten"\n')
STUB_VERSION = "2.1.0"   # the stub claude's: below the floor, so a warning names the copy the scan found first


def setUpModule():
    # The fake notification server's GLib.MainLoop.run makes PyGObject 3.56 call asyncio.get_event_loop_policy, which
    # Python 3.14 deprecates.
    unittest.enterModuleContext(warnings.catch_warnings())
    warnings.filterwarnings("ignore", r"'asyncio\.get_event_loop_policy' is deprecated", DeprecationWarning,
                            r"gi\.events")


def connect():
    """Return a new connection to the session bus, so that closing it ends only what the test did on it."""
    return Gio.DBusConnection.new_for_address_sync(
        os.environ["DBUS_SESSION_BUS_ADDRESS"],
        Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)


def call_bus(connection, method, args, reply_type):
    """Call method of the bus itself and return the single value of its reply."""
    reply = connection.call_sync(BUS, BUS_PATH, BUS, method, args, GLib.VariantType(reply_type),
                                 Gio.DBusCallFlags.NONE, 2000, None)
    return reply.unpack()[0]


class RunServiceTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bin_dir, runtime = self.dir / "bin", self.dir / "runtime"
        config = self.dir / "config" / "tokenoia" / "config.toml"
        # The stub links to a file named by its version, as the native Claude Code does, so the scan never runs it.
        stub = self.dir / "versions" / STUB_VERSION
        stub.parent.mkdir()
        stub.write_text("#!/bin/sh\nexit 1\n")
        stub.chmod(0o755)
        bin_dir.mkdir()
        (bin_dir / "claude").symlink_to(stub)
        runtime.mkdir(mode=0o700)
        config.parent.mkdir(parents=True)
        config.write_text(CONFIG)
        self.state = self.dir / "state"
        self.env = {**os.environ, "HOME": str(self.dir), "XDG_CONFIG_HOME": str(self.dir / "config"),
                    "XDG_STATE_HOME": str(self.state), "XDG_RUNTIME_DIR": str(runtime), "PATH": str(bin_dir),
                    "PYTHONPATH": str(Path(tokenoia.__file__).resolve().parents[1])}
        self.bus = connect()
        self.addCleanup(self.bus.close_sync, None)

    def start(self):
        """Start tokenoia service as a child process. Cleanup kills it if it still runs, and then waits for it."""
        child = self.enterContext(subprocess.Popen(
            [sys.executable, "-m", "tokenoia", "service"], env=self.env, text=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE))
        self.addCleanup(child.kill)   # runs before Popen.__exit__ waits; a no-op once the child has exited
        return child

    def wait_for_owner(self, child, timeout):
        """Poll NameHasOwner until the service's name has an owner. Fail if the child exits or timeout seconds pass."""
        deadline = time.monotonic() + timeout
        while not call_bus(self.bus, "NameHasOwner", GLib.Variant("(s)", (NAME,)), "(b)"):
            if child.poll() is not None or time.monotonic() > deadline:
                child.kill()
                self.fail(f"the service never owned {NAME}; its stderr: {child.communicate()[1]!r}")
            time.sleep(0.02)

    def test_invalid_config_exits_before_owning_the_name(self):
        fake = FakeNotificationServer()
        fake.start()
        self.addCleanup(fake.stop)
        owner = connect()   # the name is taken, yet the config error comes first
        self.addCleanup(owner.close_sync, None)
        self.assertEqual(call_bus(owner, "RequestName", GLib.Variant("(su)", (NAME, DO_NOT_QUEUE)), "(u)"),
                         PRIMARY_OWNER)
        config = self.dir / "config" / "tokenoia" / "config.toml"
        config.write_text(INVALID)
        child = self.start()
        out, err = child.communicate(timeout=10)
        error = f"{config}: claude.interval_minutes must be an integer"
        self.assertEqual((child.returncode, out, err), (2, "", error + "\n"))
        self.assertEqual([(call[3], call[4]) for call in fake.calls], [
            ("Tokenoia couldn't start", error + ". Fix it, then run systemctl --user restart tokenoia.")])
        # No desktop-entry hint: GNOME would drop the notification as the service leaves the bus.
        self.assertEqual(fake.calls[0][6], {"urgency": ("y", 1)})
        self.assertFalse(self.state.exists())   # it stopped before it opened the store

    def test_invalid_config_without_a_bus(self):
        config = self.dir / "config" / "tokenoia" / "config.toml"
        config.write_text(INVALID)
        self.env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={self.dir / 'no-bus'}"
        child = self.start()
        out, err = child.communicate(timeout=10)
        error = f"{config}: claude.interval_minutes must be an integer"
        self.assertEqual((child.returncode, out, err), (2, "", error + "\n"))   # the notification skipped silently

    def test_second_instance_exits(self):
        owner = connect()
        self.addCleanup(owner.close_sync, None)
        self.assertEqual(call_bus(owner, "RequestName", GLib.Variant("(su)", (NAME, DO_NOT_QUEUE)), "(u)"),
                         PRIMARY_OWNER)
        child = self.start()
        out, err = child.communicate(timeout=10)
        self.assertEqual((child.returncode, out, err), (1, "", "Tokenoia is already running.\n"))
        self.assertFalse(self.state.exists())   # it stopped before it opened the store

    def test_sigterm_exits_cleanly(self):
        child = self.start()
        self.wait_for_owner(child, 5)
        child.send_signal(signal.SIGTERM)
        out, err = child.communicate(timeout=5)
        self.assertEqual(child.returncode, 0, err)
        # Nothing but the service's own log lines: no warning, traceback or GLib message.
        self.assertEqual([line for line in err.splitlines() if not line.startswith("INFO tokenoia.")], [])

    def test_the_scan_stops_at_the_stub_claude(self):
        # The scan for Claude Code copies looks on the PATH the service has, where a real claude in /usr/local/bin
        # would be found and could be run for its version. The stub on the test's PATH comes first, and the warning
        # about old copies shows that the scan found it.
        child = self.start()
        self.wait_for_owner(child, 5)
        doc = self.get_snapshot(child, lambda d: d["warnings"])
        self.assertEqual(doc["warnings"][0]["copies"][0],
                         {"path": str(self.dir / "bin" / "claude"), "version": STUB_VERSION})
        child.send_signal(signal.SIGTERM)
        out, err = child.communicate(timeout=5)
        self.assertEqual(child.returncode, 0, err)
        self.assertEqual([line for line in err.splitlines() if not line.startswith("INFO tokenoia.")], [])

    def get_snapshot(self, child, until, timeout=10):
        """Call GetSnapshot until the document it returns satisfies until; return that document."""
        deadline = time.monotonic() + timeout
        while True:
            try:
                reply = self.bus.call_sync(NAME, "/io/github/tokenoia", "io.github.tokenoia.Service1", "GetSnapshot",
                                           None, GLib.VariantType("(s)"), Gio.DBusCallFlags.NO_AUTO_START, 2000, None)
                doc = json.loads(reply.unpack()[0])
                if until(doc):
                    return doc
            except GLib.Error as e:   # the API isn't registered yet
                if Gio.DBusError.get_remote_error(e) not in ("org.freedesktop.DBus.Error.UnknownMethod",
                                                             "org.freedesktop.DBus.Error.UnknownObject"):
                    raise
            if child.poll() is not None or time.monotonic() > deadline:
                child.kill()
                self.fail(f"GetSnapshot never returned the document; the service's stderr: {child.communicate()[1]!r}")
            time.sleep(0.05)

    def call_api(self, method, reply_type):
        """Call method of the service's API and return its reply's single value."""
        reply = self.bus.call_sync(NAME, *API, method, None, GLib.VariantType(reply_type),
                                   Gio.DBusCallFlags.NO_AUTO_START, 2000, None)
        return reply.unpack()[0]

    def item(self, child):
        """The tray item's (Status, XAyatanaLabel), read from its own bus name; None while it isn't there yet."""
        values = []
        for name in ("Status", "XAyatanaLabel"):
            try:
                reply = self.bus.call_sync(f"org.kde.StatusNotifierItem-{child.pid}-1", "/StatusNotifierItem",
                                           "org.freedesktop.DBus.Properties", "Get",
                                           GLib.Variant("(ss)", ("org.kde.StatusNotifierItem", name)),
                                           GLib.VariantType("(v)"), Gio.DBusCallFlags.NO_AUTO_START, 2000, None)
            except GLib.Error as e:   # its name isn't owned yet, or its object isn't exported yet
                if Gio.DBusError.get_remote_error(e) not in ("org.freedesktop.DBus.Error.ServiceUnknown",
                                                             "org.freedesktop.DBus.Error.NameHasNoOwner",
                                                             "org.freedesktop.DBus.Error.UnknownObject"):
                    raise
                return None
            values.append(reply.unpack()[0])
        return tuple(values)

    def wait_for_item(self, child, until, timeout=10):
        """Read the tray item until until(status, label) holds. Return every status read meanwhile, that one last."""
        deadline, seen = time.monotonic() + timeout, []
        while True:
            if (item := self.item(child)) is not None:
                seen.append(item[0])
                if until(*item):
                    return seen
            if child.poll() is not None or time.monotonic() > deadline:
                child.kill()
                self.fail(f"the tray item never got there, after {seen[-3:]}; the service's stderr: "
                          f"{child.communicate()[1]!r}")
            time.sleep(0.02)

    def stop(self, child):
        child.send_signal(signal.SIGTERM)
        out, err = child.communicate(timeout=5)
        self.assertEqual(child.returncode, 0, err)
        self.assertEqual([line for line in err.splitlines() if not line.startswith("INFO tokenoia.")], [])

    def test_the_extension_hides_the_tray_item(self):
        # The GNOME Shell extension owns its name while it runs, and the tray item steps aside then, with show "auto".
        child = self.start()
        self.wait_for_owner(child, 5)
        self.wait_for_item(child, lambda status, label: label != "" and status == "Active")
        extension = connect()
        self.addCleanup(extension.close_sync, None)
        self.assertEqual(call_bus(extension, "RequestName", GLib.Variant("(su)", (EXTENSION, DO_NOT_QUEUE)), "(u)"),
                         PRIMARY_OWNER)
        self.wait_for_item(child, lambda status, label: status == "Passive")
        self.assertEqual(call_bus(extension, "ReleaseName", GLib.Variant("(s)", (EXTENSION,)), "(u)"), RELEASED)
        self.wait_for_item(child, lambda status, label: status == "Active")
        self.stop(child)

    def test_an_extension_there_first_never_sees_the_tray_item(self):
        # As at login: the extension runs before the service starts. The item gets its first content only once the
        # service knows that, so it is never Active, not for a moment.
        extension = connect()
        self.addCleanup(extension.close_sync, None)
        self.assertEqual(call_bus(extension, "RequestName", GLib.Variant("(su)", (EXTENSION, DO_NOT_QUEUE)), "(u)"),
                         PRIMARY_OWNER)
        child = self.start()
        seen = self.wait_for_item(child, lambda status, label: label != "")
        self.assertEqual(set(seen), {"Passive"})
        self.stop(child)

    def test_the_extension_gets_the_tray_and_the_settings(self):
        child = self.start()
        self.wait_for_owner(child, 5)
        deadline = time.monotonic() + 10
        while True:   # the API comes a moment after the name, and the document with the first publish
            try:
                doc = json.loads(self.call_api("GetTray", "(s)"))
                if doc["label"]:
                    break
            except GLib.Error as e:
                if Gio.DBusError.get_remote_error(e) not in ("org.freedesktop.DBus.Error.UnknownMethod",
                                                             "org.freedesktop.DBus.Error.UnknownObject"):
                    raise
            if child.poll() is not None or time.monotonic() > deadline:
                child.kill()
                self.fail(f"GetTray never returned a label; the service's stderr: {child.communicate()[1]!r}")
            time.sleep(0.05)
        self.assertEqual(doc["label"], "C – · X –")   # /bin/false reads nothing
        self.assertEqual(doc["providers"], [{"letter": "C", "badge": False, "dials": []},
                                            {"letter": "X", "badge": False, "dials": []}])
        self.assertEqual(doc["refresh"], {"label": "Refresh", "enabled": True})
        self.assertEqual(doc["label"], self.item(child)[1])   # the tray item's label
        config = self.dir / "config" / "tokenoia" / "config.toml"
        self.assertEqual(self.call_api("PrepareSettings", "(s)"), config.as_uri())
        self.assertEqual(config.read_text(), CONFIG)   # there already: left as it was
        self.stop(child)

    def test_switched_off_provider_left_out(self):
        (self.dir / "config" / "tokenoia" / "config.toml").write_text(
            CONFIG.replace("[codex]\n", "[codex]\nenabled = false\n"))
        child = self.start()
        self.wait_for_owner(child, 5)
        # /bin/false reports no version, so the floor turns it down: the helper never starts.
        doc = self.get_snapshot(child, lambda d: d["providers"].get("claude") is not None)
        self.assertEqual(list(doc["providers"]), ["claude"])
        self.assertEqual(doc["providers"]["claude"]["health"]["code"], "update-claude")
        state = json.loads((self.dir / "runtime" / "tokenoia" / "state.json").read_text())
        self.assertEqual(list(state["providers"]), ["claude"])
        child.send_signal(signal.SIGTERM)
        out, err = child.communicate(timeout=5)
        self.assertEqual(child.returncode, 0, err)
        self.assertEqual([line for line in err.splitlines() if not line.startswith("INFO tokenoia.")], [])

    def test_shared_folder_gets_the_file_but_no_muted_heartbeat(self):
        # The child is muted (see the module docstring), so as a primary it writes the file but sends no heartbeat.
        shared = self.dir / "shared"
        shared.mkdir()
        (self.dir / "config" / "tokenoia" / "config.toml").write_text(f'shared_folder = "{shared}"\n' + CONFIG)
        child = self.start()
        self.wait_for_owner(child, 5)
        deadline = time.monotonic() + 5
        while (doc := read_shared(shared / SHARED_FILE)) is None:
            if child.poll() is not None or time.monotonic() > deadline:
                child.kill()
                self.fail(f"the shared file never appeared; the service's stderr: {child.communicate()[1]!r}")
            time.sleep(0.02)
        self.assertEqual(doc.heartbeats, {})
        child.send_signal(signal.SIGTERM)
        out, err = child.communicate(timeout=5)
        self.assertEqual(child.returncode, 0, err)
        self.assertEqual([line for line in err.splitlines() if not line.startswith("INFO tokenoia.")], [])
