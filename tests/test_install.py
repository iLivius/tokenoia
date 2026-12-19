"""make install-user and make uninstall-user, run with HOME set to a temporary folder and a stand-in for systemctl."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
# A systemctl stand-in that logs each call, noting whether the unit file is installed at the time. Like a systemctl
# that finds no such unit, it fails to disable it.
RECORDER = """#!/bin/sh
if [ -e "$HOME/.config/systemd/user/tokenoia.service" ]; then unit=present; else unit=absent; fi
echo "$* (unit $unit)" >> "$HOME/systemctl.log"
[ "$2" != disable ]
"""
# A kpackagetool6 stand-in that logs its arguments. Like the real one on a first install, it fails to upgrade.
WIDGET_RECORDER = """#!/bin/sh
echo "$*" >> "$HOME/kpackagetool.log"
[ "$3" != -u ]
"""


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # Without the variables of the make that runs the tests, the nested make runs as if started by hand.
        self.env = {k: v for k, v in os.environ.items() if k not in ("MAKEFLAGS", "MAKELEVEL", "MFLAGS")}
        self.env["HOME"] = str(self.home)
        self.lib = self.home / ".local" / "lib" / "tokenoia"
        self.launcher = self.home / ".local" / "bin" / "tokenoia"
        self.unit = self.home / ".config" / "systemd" / "user" / "tokenoia.service"
        self.desktop = self.home / ".local" / "share" / "applications" / "io.github.tokenoia.desktop"

    def make(self, target, systemctl="true", kpackagetool="true"):
        # Always a stand-in for kpackagetool6 too: the real one may be installed on the machine that runs the tests.
        result = subprocess.run(["make", "--no-print-directory", "-C", str(REPO), target, f"SYSTEMCTL={systemctl}",
                                 f"KPACKAGETOOL={kpackagetool}"], env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_install_and_uninstall(self):
        stale = self.lib / "tokenoia" / "stale.py"   # left by an earlier install
        stale.parent.mkdir(parents=True)
        stale.write_text("")
        self.make("install-user")
        package = self.lib / "tokenoia"
        self.assertFalse(stale.exists())   # replaced, not merged into
        self.assertEqual(sorted(p.relative_to(package) for p in package.rglob("*")),
                         sorted(p.relative_to(REPO / "src" / "tokenoia") for p in (REPO / "src" / "tokenoia").rglob("*")
                                if "__pycache__" not in p.parts))
        self.assertTrue(os.access(self.launcher, os.X_OK))
        self.assertTrue(self.launcher.read_text().startswith("#!/usr/bin/python3 -I\n"))
        # -I ignores PYTHONPATH, so the launcher finds the package only through the path it inserts.
        result = subprocess.run([str(self.launcher), "--help"], env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("usage: tokenoia", result.stdout)
        self.assertEqual(self.unit.read_bytes(), (REPO / "data" / "tokenoia.service").read_bytes())
        # An invalid config exits 2, and systemd doesn't restart the service for it: the restart would fail the same.
        self.assertIn("\nRestart=on-failure\nRestartPreventExitStatus=2\n", self.unit.read_text())
        self.assertEqual(self.desktop.read_bytes(), (REPO / "data" / "io.github.tokenoia.desktop").read_bytes())

        db = self.home / ".local" / "state" / "tokenoia" / "tokenoia.db"
        db.parent.mkdir(parents=True)
        db.write_text("")
        self.make("uninstall-user")
        self.assertEqual([p for p in (self.lib, self.launcher, self.unit, self.desktop) if p.exists()], [])
        self.assertTrue(db.exists())   # the data stays

    def test_systemctl_calls(self):
        recorder, log = self.home / "systemctl", self.home / "systemctl.log"
        recorder.write_text(RECORDER)
        recorder.chmod(0o755)
        self.make("install-user", recorder)
        self.assertEqual(log.read_text().splitlines(), ["--user daemon-reload (unit present)"])
        log.unlink()
        self.make("uninstall-user", recorder)   # the failed disable doesn't stop the uninstall
        self.assertEqual(log.read_text().splitlines(), ["--user disable --now tokenoia.service (unit present)",
                                                        "--user daemon-reload (unit absent)"])
        self.assertFalse(self.launcher.exists())

    def test_widget_install_and_removal(self):
        tool, log = self.home / "kpackagetool", self.home / "kpackagetool.log"
        tool.write_text(WIDGET_RECORDER)
        tool.chmod(0o755)
        self.make("install-user", kpackagetool=tool)
        # The upgrade fails on a first install, so the install follows.
        self.assertEqual(log.read_text().splitlines(), ["-t Plasma/Applet -u plasmoid/io.github.tokenoia",
                                                        "-t Plasma/Applet -i plasmoid/io.github.tokenoia"])
        log.unlink()
        self.make("uninstall-user", kpackagetool=tool)
        self.assertEqual(log.read_text().splitlines(), ["-t Plasma/Applet -r io.github.tokenoia"])

    def test_widget_skipped_without_kpackagetool(self):
        out = self.make("install-user", kpackagetool=self.home / "absent")
        self.assertIn("\nPlasma widget skipped:", out)
        self.assertTrue(self.launcher.exists())


class UnitTest(unittest.TestCase):
    def test_service_stops_before_the_session_bus(self):
        # When the user manager exits, at logout or shutdown, it stops units in parallel unless they are ordered. The
        # session bus then went a second into Tokenoia's own stop, and closed its connection halfway. Ordered after
        # dbus.service, like the desktop portals and WirePlumber, the service is stopped before the bus is.
        unit = (REPO / "data" / "tokenoia.service").read_text()
        after = [word for line in unit.splitlines() if line.startswith("After=") for word in line[len("After="):].split()]
        self.assertIn("dbus.service", after)
