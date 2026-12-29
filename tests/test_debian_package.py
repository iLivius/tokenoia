"""debian/, which the .deb package is built from: what it repeats from the code, what its scripts ask of systemd, and
the source package that make ppa-source makes for the PPA.

CI's package job builds the package and installs it for real (tools/check_deb.py); these tests need no build tools.
"""
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

import tokenoia
from tokenoia.cli import main
from tokenoia.dashboard.requirements import APT_LINE

REPO = Path(__file__).resolve().parents[1]
DEBIAN = REPO / "debian"

# Two accounts are logged in. Each stand-in writes down its call and leaves the rest to the test.
SYSTEMCTL = """#!/bin/sh
echo "systemctl $*" >> "{calls}"
case "$*" in
    *list-units*) echo "user@1000.service loaded active running User Manager for UID 1000"
                  echo "user@1001.service loaded active running User Manager for UID 1001";;
    *1000@*) exit 1;;
esac
"""
HELPER = """#!/bin/sh
echo "deb-systemd-invoke $*" >> "{calls}"
exit 1
"""
POLICY = """#!/bin/sh
echo "policy-rc.d $*" >> "{calls}"
exit {status}
"""
# dpkg-buildpackage's: it notes its options and what it finds to pack, and leaves the file that an upload starts from.
BUILDPACKAGE = """#!/bin/sh
{{ echo "$*"; head -n 1 debian/changelog; cat code; ls; }} > "{calls}"
: > ../tokenoia_source.changes
"""
RELOAD = "deb-systemd-invoke --user daemon-reload"
STOP = "deb-systemd-invoke --user stop tokenoia.service"
RESTART = ["systemctl --no-legend --plain list-units user@*.service",
           "systemctl --user --machine=1000@ try-restart tokenoia.service",
           "systemctl --user --machine=1001@ try-restart tokenoia.service"]


def control_field(paragraph: str, name: str) -> list[str]:
    """The entries of a comma-separated field in debian/control, in the Source or the Package paragraph."""
    text = next(p for p in (DEBIAN / "control").read_text().split("\n\n") if re.search(rf"(?m)^{paragraph}:", p))
    value = re.search(rf"(?ms)^{name}:(.*?)(?=^\S|\Z)", text).group(1)
    return [entry.strip() for entry in value.split(",")]


class MetadataTest(unittest.TestCase):
    def test_the_changelog_repeats_the_version(self):
        # The top entry's version is the package's. A PPA's is longer, as in 0.2.0~ubuntu26.04.1, and its build server
        # runs this test too.
        self.assertRegex((DEBIAN / "changelog").read_text(),
                         rf"\Atokenoia \({re.escape(tokenoia.__version__)}(~[a-z0-9.]+)?\) ")

    def test_python_is_the_one_tokenoia_needs(self):
        floor = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]["requires-python"]
        needed = f"python3 ({floor.replace('>=', '>= ')})"
        self.assertIn(needed, control_field("Package", "Depends"))
        self.assertIn(needed, control_field("Source", "Build-Depends"))

    def test_it_recommends_what_the_dashboard_needs(self):
        self.assertEqual(sorted(control_field("Package", "Recommends")),
                         sorted(APT_LINE.removeprefix("sudo apt install ").split()))

    def test_the_man_page_has_every_command(self):
        page = (DEBIAN / "tokenoia.1").read_text()
        listed = re.search(r"(?ms)^\.SH COMMANDS$(.*?)^\.SH ", page).group(1)
        entries = re.findall(r"\w+", " ".join(re.findall(r"(?m)^\.TP\n\.BR? (.*)$", listed)))
        for command in ([], ["offers"]):
            out = io.StringIO()
            main([*command, "--help"], out=out)
            names = re.findall(r"(?m)^    (\w+) ", out.getvalue())   # the column of names in argparse's help
            with self.subTest(command=command):
                self.assertGreater(len(names), 3, out.getvalue())
                self.assertLessEqual(set(names), set(entries))

    def test_the_command_stays_in_isolated_mode(self):
        # Without --no-shebang-rewrite, dh_python3 drops the -I from the first line of the tokenoia command.
        self.assertIn("\tdh_python3 --no-shebang-rewrite\n", (DEBIAN / "rules").read_text())

    def test_the_service_stays_off(self):
        # Without --no-enable, debhelper turns the service on for every account on the computer.
        self.assertIn("\tdh_installsystemduser --no-enable\n", (DEBIAN / "rules").read_text())

    @unittest.skipUnless((REPO / ".gitignore").exists(), "a source package has no .gitignore")
    def test_ignored_files_stay_out_of_the_source_package(self):
        # They can be private, such as recorded readings, and Ubuntu publishes the source package of a PPA.
        options = (DEBIAN / "source" / "options").read_text().splitlines()
        self.assertIn("tar-ignore", options)   # dpkg-source's own list, with .git in it
        for line in (REPO / ".gitignore").read_text().split():
            with self.subTest(ignored=line):
                self.assertIn(f'tar-ignore = "{line.rstrip("/")}"', options)


class PpaSourceTest(unittest.TestCase):
    """make ppa-source, in a small repository that went on after its release."""

    def setUp(self):
        if shutil.which("git") is None:   # as on a package build server
            self.skipTest("git not found: sudo apt install git")
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo, self.calls, self.tmp = self.dir / "repo", self.dir / "calls", self.dir / "tmp"
        (self.repo / "debian").mkdir(parents=True)
        self.tmp.mkdir()
        self.tool = self.dir / "dpkg-buildpackage"
        self.tool.write_text(BUILDPACKAGE.format(calls=self.calls))
        self.tool.chmod(0o755)
        # Without the variables of the make that runs the tests, and with no one's git settings.
        self.env = {k: v for k, v in os.environ.items() if k not in ("MAKEFLAGS", "MAKELEVEL", "MFLAGS")}
        self.env.update(TMPDIR=str(self.tmp), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        GIT_AUTHOR_NAME="Tester", GIT_AUTHOR_EMAIL="tester@example.org",
                        GIT_COMMITTER_NAME="Tester", GIT_COMMITTER_EMAIL="tester@example.org")
        shutil.copy(REPO / "Makefile", self.repo)
        (self.repo / "debian" / "changelog").write_text("tokenoia (1.2.3) resolute; urgency=medium\n")
        self.git("init", "-q")
        self.commit("released\n")
        self.git("tag", "-a", "v1.2.3", "-m", "Tokenoia v1.2.3")
        self.commit("newer\n")
        (self.repo / "private").write_text("in the folder, but never added\n")

    def git(self, *arguments):
        subprocess.run(["git", "-C", self.repo, *arguments], env=self.env, check=True, capture_output=True)

    def commit(self, code):
        (self.repo / "code").write_text(code)
        self.git("add", "Makefile", "code", "debian")
        self.git("commit", "-q", "-m", "A change")

    def make(self, *variables):
        return subprocess.run(["make", "--no-print-directory", "-C", self.repo, "ppa-source",
                               f"DPKG_BUILDPACKAGE={self.tool}", *variables],
                              env=self.env, capture_output=True, text=True)

    def test_it_packs_the_release_as_it_was_tagged(self):
        done = self.make()
        self.assertEqual(done.returncode, 0, done.stderr)
        options, changelog, code, *files = self.calls.read_text().splitlines()
        self.assertIn("--build=source", options.split())
        self.assertEqual(changelog, "tokenoia (1.2.3~ubuntu26.04.1) resolute; urgency=medium")
        self.assertEqual((code, files), ("released", ["Makefile", "code", "debian"]))
        # It uploads nothing. Its last line is the command that does.
        changes, = self.tmp.glob("*/tokenoia_source.changes")
        self.assertEqual(done.stdout.splitlines()[-1].strip(), f"dput ppa:ilivius/tokenoia {changes}")

    def test_another_try_and_another_commit(self):
        # Launchpad takes each version only once, and a commit can be tried before its release.
        self.assertEqual(self.make("PPA_TRY=2", "PPA_REF=HEAD").returncode, 0)
        _, changelog, code, *_ = self.calls.read_text().splitlines()
        self.assertEqual((changelog, code), ("tokenoia (1.2.3~ubuntu26.04.2) resolute; urgency=medium", "newer"))

    def test_it_stops_without_the_release(self):
        self.assertNotEqual(self.make("PPA_REF=v9.9.9").returncode, 0)
        self.assertFalse(self.calls.exists())


class CheckTest(unittest.TestCase):
    def test_it_refuses_a_system_in_use(self):
        # It installs and removes packages, and only TOKENOIA_THROWAWAY_SYSTEM=1 says that nobody needs the system. The
        # package named here doesn't exist, so not even a broken guard lets the check change anything.
        env = {k: v for k, v in os.environ.items() if k != "TOKENOIA_THROWAWAY_SYSTEM"}
        done = subprocess.run([sys.executable, REPO / "tools" / "check_deb.py", "/nonexistent.deb"], env=env,
                              capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        self.assertIn("on a system that nobody needs", done.stderr)


class ScriptsTest(unittest.TestCase):
    """The package's scripts, run as dpkg runs them, on a computer with systemd and two accounts logged in.

    They run with stand-ins for systemctl and for Ubuntu's deb-systemd-invoke, which fail, as either can in real life,
    and with a folder of the test's in place of the one that a running systemd makes.
    """

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.calls = self.dir / "calls"
        (self.dir / "systemd").mkdir()
        (self.dir / "bin").mkdir()
        self.write("bin/systemctl", SYSTEMCTL)
        self.write("bin/deb-systemd-invoke", HELPER)

    def write(self, name, text, **values):
        path = self.dir / name
        path.write_text(text.format(calls=self.calls, **values))
        path.chmod(0o755)

    def run_script(self, name, *arguments, **env):
        """Run debian/tokenoia.<name> with dpkg's arguments, and return the calls it made."""
        text = (DEBIAN / f"tokenoia.{name}").read_text()
        (self.dir / name).write_text(text.replace("/run/systemd/system", str(self.dir / "systemd")))
        self.calls.write_text("")
        done = subprocess.run(["sh", self.dir / name, *arguments], capture_output=True, text=True,
                              env={"PATH": f"{self.dir / 'bin'}:/usr/bin:/bin", **env})
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
        return self.calls.read_text().splitlines()

    def test_an_install_starts_nothing(self):
        self.assertEqual(self.run_script("postinst", "configure", ""), [RELOAD])

    def test_an_update_restarts_the_service_where_it_runs(self):
        # try-restart does nothing for a service that isn't running. The account whose restart fails doesn't keep the
        # next one from its own, and doesn't fail the update.
        self.assertEqual(self.run_script("postinst", "configure", "0.1.0"), [RELOAD, *RESTART])

    def test_an_administrator_can_forbid_the_restart(self):
        self.write("bin/policy-rc.d", POLICY, status=101)
        asked = "policy-rc.d tokenoia.service restart"
        self.assertEqual(self.run_script("postinst", "configure", "0.1.0"), [RELOAD, asked])
        for status in (0, 104, 1):   # yes, yes, and an error, which Ubuntu's helper takes for a yes too
            with self.subTest(status=status):
                self.write("bin/policy-rc.d", POLICY, status=status)
                self.assertEqual(self.run_script("postinst", "configure", "0.1.0"), [RELOAD, asked, *RESTART])

    def test_only_a_removal_stops_the_service(self):
        self.assertEqual(self.run_script("prerm", "remove"), [STOP])
        self.assertEqual(self.run_script("postrm", "remove"), [RELOAD])
        for name, action in (("prerm", "upgrade"), ("postrm", "upgrade"), ("postrm", "purge")):
            with self.subTest(script=name, action=action):
                self.assertEqual(self.run_script(name, action, "0.2.0"), [])

    def test_nothing_is_asked_without_a_running_systemd(self):
        # In a container, or when dpkg works on a system in a folder of its own (DPKG_ROOT).
        steps = (("postinst", "configure", "0.1.0"), ("prerm", "remove"), ("postrm", "remove"))
        for step in steps:
            with self.subTest(step=step):
                self.assertEqual(self.run_script(*step, DPKG_ROOT="/target"), [])
        (self.dir / "systemd").rmdir()
        for step in steps:
            with self.subTest(step=step, systemd=False):
                self.assertEqual(self.run_script(*step), [])


if __name__ == "__main__":
    unittest.main()
