"""The dashboard's window on a private bus, against the stand-in service (tests/dashboard_probe.py --bus): the
stand-in's SnapshotChanged reaches the window's bridge within 2 s, which shows Gio running inside Qt's event loop; a
Refresh reaches the service and its answer comes back; and a second `tokenoia dashboard` hands its activation token to
the running window and exits 0.

The probe starts the window as `tokenoia dashboard` does, offscreen, with a temporary HOME and XDG folders, on a bus of
the test's own, which can start no service. Without PySide6 the test skips, as it does when the probe finds a Qt Quick
module missing (status 77), unless TOKENOIA_REQUIRE_QT=1, as in CI: there it fails instead.
"""
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import warnings
from pathlib import Path

# Imported at module level, during test discovery: PyGObject 3.56 raises DeprecationWarnings of its own while it
# loads GLib and gi.events, and unittest prints the warnings raised while tests run.
import gi.events  # noqa: F401

from itests.standin import T0, StandIn, document
from itests.test_dashboard_instance import private_bus
from tests.test_dashboard_smoke import PROBE, REPO, qt_env, require_parts, require_qt

MARKER = "probe-marker-5b1e"   # in the document the stand-in publishes, so the probe knows it from earlier ones
TOKEN = "tok-1"


def setUpModule():
    # GLib.MainLoop.run makes PyGObject 3.56 call asyncio.get_event_loop_policy, which Python 3.14 deprecates.
    unittest.enterModuleContext(warnings.catch_warnings())
    warnings.filterwarnings("ignore", r"'asyncio\.get_event_loop_policy' is deprecated", DeprecationWarning,
                            r"gi\.events")


class AppBusTest(unittest.TestCase):
    def test_the_window_on_the_bus(self):
        require_qt(self)
        address = private_bus(self)
        stand_in = StandIn(address)
        stand_in.start()
        self.addCleanup(stand_in.stop)
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = qt_env(tmp, address)
        self.log = tmp / "probe.log"
        with open(self.log, "w") as log:
            self.probe = subprocess.Popen([sys.executable, "-I", str(PROBE), "--bus", str(REPO / "src"), MARKER],
                                          env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                          stderr=log, text=True)
        self.lines: queue.Queue[str | None] = queue.Queue()
        self.printed: list[str] = []
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()
        self.addCleanup(self.stop_probe)

        self.expect("ready", 45)
        stand_in.emit_snapshot({**document(T0, offer_used=False), "probe_marker": MARKER})
        self.expect("snapshot", 2)
        self.expect("refreshed", 10)
        self.assertIn(("Refresh", "claude"), stand_in.calls)

        second = subprocess.run([sys.executable, "-m", "tokenoia", "dashboard"], cwd=REPO,
                                env={**self.env, "XDG_ACTIVATION_TOKEN": TOKEN, "PYTHONPATH": str(REPO / "src")},
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.expect(f"activated {TOKEN}", 5)
        self.assertEqual(self.probe.wait(15), 0, self.log.read_text())

    def read(self):
        """The probe's stdout, line by line, into self.lines; None once it ends."""
        for line in self.probe.stdout:
            self.lines.put(line.rstrip("\n"))
        self.lines.put(None)

    def expect(self, wanted: str, timeout: float):
        """Wait for the probe to print wanted, for timeout seconds at most."""
        deadline = time.monotonic() + timeout
        while True:
            try:
                line = self.lines.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                self.fail(f"the probe didn't print {wanted!r} within {timeout} s; it printed {self.printed}\n"
                          + self.log.read_text())
            if line is None:
                status = self.probe.wait(15)
                require_parts(self, status, "\n".join(self.printed))
                self.fail(f"the probe ended ({status}) before printing {wanted!r}; it printed {self.printed}\n"
                          + self.log.read_text())
            self.printed.append(line)
            if line == wanted:
                return

    def stop_probe(self):
        if self.probe.poll() is None:
            self.probe.kill()
        self.probe.wait(15)
        self.reader.join(5)   # it ends at the end of the probe's stdout
        self.probe.stdout.close()


if __name__ == "__main__":
    unittest.main()
