"""make install-user and make uninstall-user, run with HOME set to a temporary folder and stand-ins for systemctl,
kpackagetool6, GNOME's tools and dpkg-query. make install, run into a temporary folder too."""
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

import tokenoia
from tests.test_desktop_entry import BARE, NOTHING, TEMPLATE, WARNING, desktop_entry, gio_command_line

REPO = Path(__file__).resolve().parents[1]
UI = REPO / "plasmoid" / "io.github.tokenoia" / "contents" / "ui"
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
# A gnome-extensions stand-in that logs its arguments.
EXTENSIONS_RECORDER = """#!/bin/sh
echo "$*" >> "$HOME/gnome-extensions.log"
"""
# A gsettings stand-in: "get org.gnome.shell KEY" prints what the test wrote in $HOME/gsettings-KEY, or nothing.
GSETTINGS = """#!/bin/sh
[ "$1 $2" = "get org.gnome.shell" ] && cat "$HOME/gsettings-$3" 2>/dev/null
exit 0
"""
# A dpkg-query stand-in: asked for the tokenoia package's status, it prints what the test wrote in $HOME/dpkg-status.
# Like the real one, it fails for a package it doesn't know.
DPKG_QUERY = """#!/bin/sh
[ "$*" = '-W -f=${db:Status-Status} tokenoia' ] && cat "$HOME/dpkg-status" 2>/dev/null
"""
UUID = "tokenoia@ilivius.github.io"
EXTENSION = REPO / "gnome-extension" / UUID
WIDGET = REPO / "plasmoid" / "io.github.tokenoia"


class MakeTestCase(unittest.TestCase):
    """make, run with HOME set to a temporary folder, as the install tests run it."""

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # Without the variables of the make that runs the tests, the nested make runs as if started by hand. make would
        # also take the last three, which set make install, from the environment.
        self.env = {k: v for k, v in os.environ.items()
                    if k not in ("MAKEFLAGS", "MAKELEVEL", "MFLAGS", "PREFIX", "DESTDIR", "COMMIT")}
        self.env["HOME"] = str(self.home)
        self.lib = self.home / ".local" / "lib" / "tokenoia"
        self.launcher = self.home / ".local" / "bin" / "tokenoia"
        self.unit = self.home / ".config" / "systemd" / "user" / "tokenoia.service"
        self.desktop = self.home / ".local" / "share" / "applications" / "io.github.tokenoia.desktop"

    def make(self, target, systemctl="true", kpackagetool="true", tree=REPO, status=0, gnome_shell=None,
             gnome_extensions="true", gsettings="false", dpkg_query="false", umask=0o002, **variables):
        # Always stand-ins for kpackagetool6, GNOME's tools and dpkg-query too: the real ones may be installed on the
        # machine that runs the tests, as may the package, and a real gnome-extensions would turn the extension off in
        # that machine's own GNOME, whatever HOME says. Without gnome_shell, GNOME Shell is absent. The umask is a
        # desktop user's on Ubuntu, under which a file the shell writes is group-writable: the modes the Makefile sets
        # show. variables are make's own, such as PREFIX. make's status is 2 when a recipe fails.
        gnome_shell = gnome_shell or self.home / "absent"
        result = subprocess.run(["make", "--no-print-directory", "-C", str(tree), target, f"SYSTEMCTL={systemctl}",
                                 f"KPACKAGETOOL={kpackagetool}", f"GNOME_SHELL={gnome_shell}",
                                 f"GNOME_EXTENSIONS={gnome_extensions}", f"GSETTINGS={gsettings}",
                                 f"DPKG_QUERY={dpkg_query}", *(f"{name}={value}" for name, value in variables.items())],
                                env=self.env, capture_output=True, text=True, umask=umask)
        self.assertEqual(result.returncode, status, result.stderr)
        return result

    def stand_in(self, name, script):
        path = self.home / name
        path.write_text(script)
        path.chmod(0o755)
        return path


class InstallTest(MakeTestCase):
    def test_install_and_uninstall(self):
        stale = self.lib / "tokenoia" / "stale.py"   # left by an earlier install
        stale.parent.mkdir(parents=True)
        stale.write_text("")
        self.make("install-user")
        package = self.lib / "tokenoia"
        self.assertFalse(stale.exists())   # replaced, not merged into
        # The source's files, and the commit when git can tell it (test_the_commit_is_written).
        self.assertEqual(sorted(p.relative_to(package) for p in package.rglob("*") if p.name != "_build.py"),
                         sorted(p.relative_to(REPO / "src" / "tokenoia") for p in (REPO / "src" / "tokenoia").rglob("*")
                                if "__pycache__" not in p.parts))
        # The dashboard's shared QML is relative links to the widget's files (tests/test_shared_qml.py), which wouldn't
        # reach them from here: the copy holds the files themselves.
        links = sorted((REPO / "src" / "tokenoia" / "dashboard" / "qml" / "shared").iterdir())
        self.assertTrue(links)
        for link in links:
            with self.subTest(shared=link.name):
                copy = package / "dashboard" / "qml" / "shared" / link.name
                self.assertFalse(copy.is_symlink())
                self.assertEqual(copy.read_bytes(), (UI / link.name).read_bytes())
        self.assertEqual([p for p in package.rglob("*") if p.is_symlink()], [])
        self.assertTrue(os.access(self.launcher, os.X_OK))
        self.assertTrue(self.launcher.read_text().startswith("#!/usr/bin/python3 -I\n"))
        # -I ignores PYTHONPATH, so the launcher finds the package only through the path it inserts.
        result = subprocess.run([str(self.launcher), "--help"], env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("usage: tokenoia", result.stdout)
        self.assertEqual(self.unit.read_bytes(), (REPO / "data" / "tokenoia.service").read_bytes())
        # An invalid config exits 2, and systemd doesn't restart the service for it: the restart would fail the same.
        self.assertIn("\nRestart=on-failure\nRestartPreventExitStatus=2\n", self.unit.read_text())
        # A crash loop backs off from 30 s to 10 min, with no start limit: a limit counted restarts made by hand too.
        self.assertIn("\nRestartSec=30\nRestartSteps=5\nRestartMaxDelaySec=10min\n", self.unit.read_text())
        self.assertNotIn("StartLimit", self.unit.read_text())
        # The entry names the launcher by its path, so GLib, and GNOME with it, loads the entry before ~/.local/bin is
        # on PATH, which it is only from the next login.
        entry, warning = desktop_entry.render(TEMPLATE.read_text(encoding="utf-8"), str(self.launcher))
        self.assertIsNone(warning, "the temporary folder's path can't be written in a desktop entry")
        self.assertEqual(self.desktop.read_bytes(), entry.encode())
        self.assertEqual(stat.S_IMODE(self.desktop.stat().st_mode), 0o644)
        self.assertEqual(gio_command_line(self.desktop, NOTHING), f'"{self.launcher}" dashboard')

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
        out = self.make("install-user", kpackagetool=self.home / "absent").stdout
        self.assertIn("\nPlasma widget skipped:", out)
        self.assertTrue(self.launcher.exists())

    def test_a_home_with_a_space(self):
        # Exec quotes the launcher's path, as the Makefile quotes every path: GLib loads the entry with nothing on PATH.
        home = self.home / "a home"
        home.mkdir()
        self.env["HOME"] = str(home)
        self.make("install-user", gnome_shell="true")
        desktop = home / ".local" / "share" / "applications" / "io.github.tokenoia.desktop"
        self.assertEqual(gio_command_line(desktop, NOTHING), f'"{home}/.local/bin/tokenoia" dashboard')
        extension = home / ".local" / "share" / "gnome-shell" / "extensions" / UUID
        self.assertTrue((extension / "extension.js").exists())
        self.make("uninstall-user", gnome_shell="true")
        self.assertFalse(extension.exists())

    def test_a_home_with_a_percent_keeps_the_bare_name(self):
        # A % can't be written in Exec: the install goes on with the bare name, which needs ~/.local/bin on PATH, and
        # make says so.
        home = self.home / "100%"
        home.mkdir()
        self.env["HOME"] = str(home)
        result = self.make("install-user")
        self.assertIn(WARNING + "\n", result.stderr)
        desktop = home / ".local" / "share" / "applications" / "io.github.tokenoia.desktop"
        self.assertEqual(desktop.read_bytes(), TEMPLATE.read_bytes())
        self.assertEqual(gio_command_line(desktop, str(home / ".local" / "bin")), "tokenoia dashboard")

    def test_the_python3_first_on_path_isnt_used(self):
        # The system Python renders the entry, in isolated mode, as the launcher runs it: a python3 first on PATH, such
        # as a pyenv or conda shim, may be too old for the tool, or broken.
        shims = self.home / "shims"
        shims.mkdir()
        (shims / "python3").write_text("#!/bin/sh\nexit 1\n")
        (shims / "python3").chmod(0o755)
        self.env["PATH"] = f"{shims}{os.pathsep}{self.env['PATH']}"
        self.make("install-user")
        self.assertEqual(gio_command_line(self.desktop, NOTHING), f'"{self.launcher}" dashboard')
        self.assertEqual([p.name for p in self.desktop.parent.iterdir()], [self.desktop.name])

    def test_a_failed_render_keeps_the_earlier_entry(self):
        # The new entry is written beside the old one and takes its place only once complete. Here the render fails on
        # a template without the bare Exec line: make stops, the earlier entry stays as it was, and nothing is left
        # beside it. The tree is the repository's, through links, but for the template.
        tree = self.home / "tree"
        for name in ("Makefile", "src/tokenoia", "data/tokenoia.service", "tools/desktop_entry.py"):
            (tree / name).parent.mkdir(parents=True, exist_ok=True)
            (tree / name).symlink_to(REPO / name)
        broken = TEMPLATE.read_text(encoding="utf-8").replace(BARE, "Exec=tokenoia status")
        (tree / "data" / TEMPLATE.name).write_text(broken, encoding="utf-8")
        self.desktop.parent.mkdir(parents=True)
        self.desktop.write_bytes(TEMPLATE.read_bytes())   # an earlier install's entry
        result = self.make("install-user", tree=tree, status=2)
        self.assertIn("ValueError: the template has no", result.stderr)
        self.assertEqual(self.desktop.read_bytes(), TEMPLATE.read_bytes())
        self.assertEqual([p.name for p in self.desktop.parent.iterdir()], [self.desktop.name])

    def test_uninstall_without_kpackagetool_is_quiet(self):
        self.make("install-user", kpackagetool=self.home / "absent")
        result = subprocess.run(["make", "--no-print-directory", "-C", str(REPO), "uninstall-user", "SYSTEMCTL=true",
                                 f"KPACKAGETOOL={self.home / 'absent'}", f"GNOME_SHELL={self.home / 'absent'}",
                                 "GNOME_EXTENSIONS=true", "GSETTINGS=false"],
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Error", result.stderr)
        self.assertNotIn("absent", result.stdout + result.stderr)

    def test_the_commit_is_written(self):
        if shutil.which("git") is None:   # as on a package build server
            self.skipTest("git not found: sudo apt install git")
        self.make("install-user")
        build = self.lib / "tokenoia" / "_build.py"
        git = subprocess.run(["git", "-C", str(REPO), "describe", "--always", "--dirty"], env=self.env,
                             capture_output=True, text=True)
        if git.returncode != 0:   # not a clone, or one that git won't read: the install goes on without
            self.assertFalse(build.exists())
            return
        commit = re.sub(r"[^A-Za-z0-9._+-]", "", git.stdout)
        self.assertEqual(build.read_text(), f'COMMIT = "{commit}"\n')

    def test_path_hint(self):
        bin_dir = self.home / ".local" / "bin"
        self.env["PATH"] = "/usr/bin:/bin"   # as in a session that started before the folder existed
        self.assertIn(f"{bin_dir} isn't on your PATH yet", self.make("install-user").stdout)
        self.env["PATH"] = f"{bin_dir}:/usr/bin:/bin"
        self.assertNotIn("PATH", self.make("install-user").stdout)

    def test_the_package_is_installed_too(self):
        # Everything in the home folder goes before what the package installs, so its updates would seem to do nothing.
        # A package that was removed but not purged is still known, as "config-files".
        dpkg_query, status = self.stand_in("dpkg-query", DPKG_QUERY), self.home / "dpkg-status"
        warning = ("\nThe tokenoia package is installed too. This copy in your home folder runs instead of it, and the "
                   "package's updates don't change it. To go back to the package, run make uninstall-user, then "
                   "systemctl --user enable --now tokenoia.service\n")
        self.assertNotIn("package is installed", self.make("install-user", dpkg_query=dpkg_query).stdout)
        status.write_text("config-files")
        self.assertNotIn("package is installed", self.make("install-user", dpkg_query=dpkg_query).stdout)
        status.write_text("installed")
        self.assertIn(warning, self.make("install-user", dpkg_query=dpkg_query).stdout)
        self.assertTrue(self.launcher.exists())   # a warning, not a refusal
        self.assertNotIn("package is installed",
                         self.make("install-user", dpkg_query=self.home / "absent").stdout)   # not a Debian system


class GnomeExtensionInstallTest(MakeTestCase):
    """The GNOME Shell extension in make install-user and make uninstall-user, with stand-ins for gnome-shell,
    gnome-extensions and gsettings: the real ones would read and change the GNOME of the machine that runs the
    tests."""

    def setUp(self):
        super().setUp()
        self.extension = self.home / ".local" / "share" / "gnome-shell" / "extensions" / UUID
        self.gsettings = self.stand_in("gsettings", GSETTINGS)
        self.recorder = self.stand_in("gnome-extensions", EXTENSIONS_RECORDER)
        self.log = self.home / "gnome-extensions.log"

    def install(self, **settings):
        """make install-user where GNOME Shell's settings hold settings (key: printed value). Return its output."""
        for key, value in settings.items():
            (self.home / f"gsettings-{key.replace('_', '-')}").write_text(value + "\n")
        return self.make("install-user", gnome_shell="true", gnome_extensions=self.recorder,
                         gsettings=self.gsettings).stdout

    def test_install_and_removal(self):
        stale = self.extension / "stale.js"   # left by an earlier install
        stale.parent.mkdir(parents=True)
        stale.write_text("")
        out = self.install(enabled_extensions="['ubuntu-appindicators@ubuntu.com']", disable_user_extensions="false")
        self.assertFalse(stale.exists())   # replaced, not merged into
        self.assertEqual(stat.S_IMODE(self.extension.stat().st_mode), 0o755)
        self.assertEqual(sorted(p.name for p in self.extension.iterdir()), ["extension.js", "metadata.json", "panelView.js"])
        for name in ("extension.js", "metadata.json", "panelView.js"):
            self.assertEqual((self.extension / name).read_bytes(), (EXTENSION / name).read_bytes())
            self.assertEqual(stat.S_IMODE((self.extension / name).stat().st_mode), 0o644)
        # GNOME Shell finds a new extension only at login, and until then gnome-extensions enable says it doesn't exist.
        self.assertIn("\nGNOME Shell extension installed. GNOME Shell finds it at your next login: log out and back in, "
                      f"then turn it on with gnome-extensions enable {UUID}\n", out)
        self.assertNotIn("disable-user-extensions", out)
        self.assertFalse(self.log.exists())   # the install never turns it on, nor off
        self.make("uninstall-user", gnome_shell="true", gnome_extensions=self.recorder, gsettings=self.gsettings)
        self.assertEqual(self.log.read_text().splitlines(), [f"disable {UUID}"])
        self.assertFalse(self.extension.exists())

    def test_an_update_of_an_extension_that_is_on(self):
        out = self.install(enabled_extensions=f"['ubuntu-dock@ubuntu.com', '{UUID}']")
        self.assertIn("\nGNOME Shell extension updated: the new version runs from your next login.\n", out)
        self.assertNotIn("gnome-extensions enable", out)

    def test_user_extensions_switched_off(self):
        # As on a machine where GNOME Shell runs only the system's extensions: turning this one on isn't enough.
        out = self.install(enabled_extensions="@as []", disable_user_extensions="true")
        self.assertIn("gnome-extensions enable", out)
        self.assertIn("\nGNOME Shell runs no extension you install yourself until you allow it: gsettings set "
                      "org.gnome.shell disable-user-extensions false\n", out)

    def test_no_settings_to_read(self):
        out = self.install()   # gsettings prints nothing
        self.assertIn("gnome-extensions enable", out)
        self.assertNotIn("disable-user-extensions", out)

    def test_skipped_without_gnome_shell(self):
        out = self.make("install-user", gnome_extensions=self.recorder, gsettings=self.gsettings).stdout
        self.assertIn(f"\nGNOME Shell extension skipped: {self.home / 'absent'} not found\n", out)
        self.assertFalse(self.extension.exists())
        self.make("uninstall-user", gnome_extensions=self.recorder, gsettings=self.gsettings)
        self.assertFalse(self.log.exists())   # nothing installed, so nothing to turn off

    def test_uninstall_without_gnome_extensions(self):
        self.install()
        self.make("uninstall-user", gnome_shell="true", gnome_extensions=self.home / "absent")
        self.assertFalse(self.extension.exists())


class SystemInstallTest(MakeTestCase):
    """make install, which puts all of Tokenoia under PREFIX for every account. DESTDIR, or PREFIX itself, is always a
    temporary folder: the tests never write to the system folders of the machine that runs them."""

    def setUp(self):
        super().setUp()
        self.staging = self.home / "a staging folder"

    def assert_installed(self, root, prefix, commit):
        """root holds what an install for prefix writes, and nothing else, with modes that let every account read it."""
        expected = {}
        for source, folder in ((REPO / "src" / "tokenoia", "share/tokenoia/tokenoia"),
                               (WIDGET, "share/plasma/plasmoids/io.github.tokenoia"),
                               (EXTENSION, f"share/gnome-shell/extensions/{UUID}")):
            for path in source.rglob("*"):
                if path.is_file() and "__pycache__" not in path.parts:
                    expected[f"{folder}/{path.relative_to(source)}"] = path.read_bytes()   # a link's file, not the link
        expected["share/tokenoia/tokenoia/_build.py"] = f'COMMIT = "{commit}"\n'.encode()
        expected["bin/tokenoia"] = "\n".join(["#!/usr/bin/python3 -I", "import sys",
                                              f'sys.path.insert(0, "{prefix}/share/tokenoia")',
                                              "from tokenoia.cli import main", "raise SystemExit(main())", ""]).encode()
        # The unit is the home folder's but for the launcher's path.
        unit = (REPO / "data" / "tokenoia.service").read_text()
        self.assertIn("\nExecStart=%h/.local/bin/tokenoia service\n", unit)
        self.assertEqual(unit.count("%h"), 1)
        expected["lib/systemd/user/tokenoia.service"] = unit.replace("%h/.local", str(prefix)).encode()
        entry, warning = desktop_entry.render(TEMPLATE.read_text(encoding="utf-8"), f"{prefix}/bin/tokenoia")
        self.assertIsNone(warning)
        expected[f"share/applications/{TEMPLATE.name}"] = entry.encode()

        files = {str(p.relative_to(root)): p for p in root.rglob("*") if p.is_symlink() or not p.is_dir()}
        self.assertEqual(sorted(files), sorted(expected))
        for name, path in files.items():
            with self.subTest(file=name):
                self.assertFalse(path.is_symlink())
                self.assertEqual(path.read_bytes(), expected[name])
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o755 if name == "bin/tokenoia" else 0o644)
        folders = [root, *(p for p in root.rglob("*") if p.is_dir())]
        self.assertEqual({stat.S_IMODE(p.stat().st_mode) for p in folders}, {0o755})

    def test_a_package_build(self):
        # As the .deb package's build runs it. No file names the folder the package is packed from.
        self.make("install", PREFIX="/usr", DESTDIR=self.staging, COMMIT="deb")
        self.assertEqual([p.name for p in self.staging.iterdir()], ["usr"])
        self.assert_installed(self.staging / "usr", "/usr", "deb")

    def test_modes_dont_follow_the_umask_or_the_clone(self):
        # root's umask may keep other accounts out, and so may the modes of a clone made under one.
        tree = self.home / "tree"
        for name in ("Makefile", "data", "gnome-extension", "plasmoid", "src", "tools"):
            source, copy = REPO / name, tree / name
            copy.parent.mkdir(exist_ok=True)
            if source.is_dir():
                shutil.copytree(source, copy, symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy(source, copy)
        for path in tree.rglob("*"):
            if not path.is_symlink():
                path.chmod(0o700 if path.is_dir() else 0o600)
        self.make("install", tree=tree, umask=0o077, PREFIX="/usr", DESTDIR=self.staging, COMMIT="deb")
        self.assert_installed(self.staging / "usr", "/usr", "deb")

    def test_a_shared_folder_keeps_its_mode(self):
        # PREFIX/bin and the like are not Tokenoia's own: Debian makes /usr/local's writable for a group, for one.
        shared = self.staging / "usr" / "local" / "bin"
        shared.mkdir(parents=True)
        shared.chmod(0o2775)
        self.make("install", DESTDIR=self.staging)
        self.assertEqual(stat.S_IMODE(shared.stat().st_mode), 0o2775)

    def test_the_default_prefix(self):
        self.make("install", DESTDIR=self.staging, COMMIT="deb")
        self.assert_installed(self.staging / "usr" / "local", "/usr/local", "deb")

    def test_it_runs_from_its_prefix(self):
        # Installed for real, though in the temporary folder: the command, the unit and the desktop entry find it. No
        # program that acts on the caller's account runs, and nothing goes into the caller's home folder.
        prefix = self.home / "prefix"
        self.make("install", self.stand_in("systemctl", RECORDER), self.stand_in("kpackagetool", WIDGET_RECORDER),
                  gnome_shell="true", gnome_extensions=self.stand_in("gnome-extensions", EXTENSIONS_RECORDER),
                  PREFIX=prefix, COMMIT="deb")
        self.assert_installed(prefix, prefix, "deb")
        launcher = prefix / "bin" / "tokenoia"
        result = subprocess.run([str(launcher), "--version"], env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"tokenoia {tokenoia.__version__} (deb)\n")
        self.assertEqual(gio_command_line(prefix / "share" / "applications" / TEMPLATE.name, NOTHING),
                         f'"{launcher}" dashboard')
        self.assertEqual(sorted(p.name for p in self.home.iterdir()),
                         ["gnome-extensions", "kpackagetool", "prefix", "systemctl"])

    def test_without_a_commit_git_tells_it(self):
        # As for the user install, which takes no COMMIT (InstallTest.test_the_commit_is_written).
        self.make("install-user", COMMIT="deb")
        self.make("install", DESTDIR=self.staging)
        folders = (self.lib, self.staging / "usr" / "local" / "share" / "tokenoia")
        builds = [folder / "tokenoia" / "_build.py" for folder in folders]
        user, system = (build.read_text() if build.exists() else None for build in builds)   # None: git can't tell
        self.assertEqual(system, user)
        self.assertNotEqual(user, 'COMMIT = "deb"\n')

    def test_an_update_replaces_what_was_there(self):
        self.make("install", PREFIX="/usr", DESTDIR=self.staging)
        share = self.staging / "usr" / "share"
        for folder in ("tokenoia/tokenoia", "plasma/plasmoids/io.github.tokenoia/contents/ui",
                       f"gnome-shell/extensions/{UUID}"):
            (share / folder / "stale.js").write_text("")   # a file that the new version no longer has
        self.make("install", PREFIX="/usr", DESTDIR=self.staging, COMMIT="deb")
        self.assert_installed(self.staging / "usr", "/usr", "deb")

    def test_a_prefix_that_would_need_quoting_is_refused(self):
        # The launcher, the unit and the desktop entry each quote in their own way. A relative path names no place.
        for prefix in ("", "usr", "/opt/my apps", "/opt/100%", "/opt/a|b", "/opt/a&b"):
            with self.subTest(prefix=prefix):
                result = self.make("install", status=2, PREFIX=prefix, DESTDIR=self.staging)
                self.assertIn(f"PREFIX must be a full path with only letters, digits and ._+- in it, not '{prefix}'\n",
                              result.stderr)
                self.assertFalse(self.staging.exists())


class UnitTest(unittest.TestCase):
    def test_the_session_path_is_kept(self):
        # The service gets the session's PATH, nvm's folder and the like included; it adds the folders it needs itself
        # (service.with_service_path).
        unit = (REPO / "data" / "tokenoia.service").read_text()
        self.assertNotIn("Environment=PATH", unit)

    def test_stop_timeout(self):
        # The service stops its helpers within 3.5 s (claude_helper.SHUTDOWN_STOP_TIMEOUT + TERM_TIMEOUT); 15 s leaves
        # room for a read in progress to be cancelled, where 90 s held up a systemctl stop for a minute and a half.
        unit = (REPO / "data" / "tokenoia.service").read_text()
        self.assertIn("\nTimeoutStopSec=15\n", unit)

    def test_service_stops_before_the_session_bus(self):
        # When the user manager exits, at logout or shutdown, it stops units in parallel unless they are ordered. The
        # session bus then went a second into Tokenoia's own stop, and closed its connection halfway. Ordered after
        # dbus.service, like the desktop portals and WirePlumber, the service is stopped before the bus is.
        unit = (REPO / "data" / "tokenoia.service").read_text()
        after = [word for line in unit.splitlines() if line.startswith("After=") for word in line[len("After="):].split()]
        self.assertIn("dbus.service", after)
