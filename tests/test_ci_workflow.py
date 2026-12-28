"""Checks on the GitHub Actions workflows, for mistakes that only show once GitHub runs them."""
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORKFLOWS = REPO / ".github" / "workflows"
CI = WORKFLOWS / "ci.yml"
DOCS = WORKFLOWS / "docs.yml"
RELEASE = WORKFLOWS / "release.yml"
DEPENDABOT = REPO / ".github" / "dependabot.yml"


def _top_level(text: str, key: str) -> str:
    """The indented block under a top-level key, such as on: or permissions:."""
    match = re.search(rf"(?ms)^{re.escape(key)}:[ \t]*\n(.*?)(?=^\S|\Z)", text)
    assert match is not None, f"no top-level {key}: block"
    return match.group(1)


def _jobs(text: str) -> dict[str, str]:
    """Each job's block, by the job's id."""
    return dict(re.findall(r"(?ms)^  ([\w-]+):[ \t]*\n(.*?)(?=^  [\w-]+:[ \t]*$|\Z)", _top_level(text, "jobs")))


class WorkflowsTest(unittest.TestCase):
    def test_backslash_line_breaks_sit_in_literal_blocks(self):
        # A trailing backslash continues a command only inside a literal block (`run: |`): in a plain or folded value,
        # YAML turns the line break into a space, so the shell gets an escaped space glued to the next word. That is
        # how apt came to look for " qt6-declarative-dev-tools" on GitHub.
        for path in sorted(WORKFLOWS.glob("*.yml")):
            lines = path.read_text().splitlines()
            for number, line in enumerate(lines, 1):
                if line.rstrip().endswith("\\"):
                    key = next((k for k in reversed(lines[:number]) if re.match(r"\s*(- )?run:", k)), "")
                    self.assertRegex(key, r"run:\s*\|",
                                     f"{path.name} line {number} continues a command outside a `run: |` block")

    def test_packages_come_from_azures_mirror(self):
        # GitHub's runners sit in Azure. From there archive.ubuntu.com sent the packages at about 160 kB/s, and the
        # install took 17 to 25 minutes. Ubuntu's Azure mirror sits next to the runners; apt must know it before it updates.
        for path, names in ((CI, ["test", "package"]), (DOCS, ["build"])):
            jobs = _jobs(path.read_text())
            self.assertEqual([name for name, job in jobs.items() if "apt-get" in job], names)
            for name in names:
                with self.subTest(workflow=path.name, job=name):
                    step = re.search(r"- name: Install system packages\n(.*?)\n\s*- ", jobs[name], re.S).group(1)
                    self.assertIn("azure.archive.ubuntu.com", step)
                    self.assertLess(step.index("azure.archive.ubuntu.com"), step.index("apt-get update"))

    def test_actions_are_githubs_own(self):
        # The repository allows only actions made by GitHub: any other fails the run before its first step.
        for path in sorted(WORKFLOWS.glob("*.yml")):
            for action in re.findall(r"(?m)^\s*(?:- )?uses:\s*(\S+)", path.read_text()):
                with self.subTest(workflow=path.name, action=action):
                    self.assertRegex(action, r"^(actions|github)/[\w.-]+@v\d+$")


class CiWorkflowTest(unittest.TestCase):
    def test_runs_on_pull_requests_and_main(self):
        # main takes only a pull request whose test check passed. A fork's pull request gets that check only from a
        # pull_request run, since the fork's own push runs report to the fork; and with pushes run on main alone, a
        # pull request from a branch here runs once, not twice.
        on = _top_level(CI.read_text(), "on")
        self.assertRegex(on, r"(?m)^  pull_request:[ \t]*$")
        self.assertRegex(on, r"(?m)^  push:[ \t]*\n    branches: \[main\][ \t]*$")

    def test_its_first_job_is_the_check_main_requires(self):
        # Renaming the job renames its check, and main's branch protection waits for one named test.
        self.assertEqual(list(_jobs(CI.read_text())), ["test", "package"])

    def test_lint_fails_on_warnings(self):
        # A SyntaxWarning (an invalid escape such as "\d" in a plain string) compiles; -W error makes it fail. -f
        # compiles every file again, even one with a fresh cache.
        self.assertIn("run: python3 -W error -m compileall -q -f src tests itests tools\n", CI.read_text())

    def test_a_stuck_run_ends(self):
        # GitHub's own limit is six hours; a run takes about ten minutes.
        for name, job in _jobs(CI.read_text()).items():
            with self.subTest(job=name):
                self.assertRegex(job, r"(?m)^    timeout-minutes: 30[ \t]*$")

    def test_its_token_only_reads(self):
        # The repository's default token is read-only already. Saying so here keeps it that way if the default
        # changes: CI runs other people's pull requests, and needs to read the code, nothing more.
        self.assertEqual(_top_level(CI.read_text(), "permissions").split(), ["contents:", "read"])

    def test_the_extension_parse_check_runs(self):
        # Without gjs, tests/test_gnome_extension.py skips its check that GNOME Shell could parse the extension.
        step = re.search(r"- name: Install system packages\n(.*?)\n\s*- ", CI.read_text(), re.S).group(1)
        command = re.search(r"apt-get install -y ((?:[^\n]*\\\n)*[^\n]*)", step).group(1)
        self.assertIn("gjs", command.replace("\\\n", " ").split())
        self.assertIn("gir1.2-pango-1.0", command.replace("\\\n", " ").split())   # and its drawing tests need this

    def test_the_qt_tests_fail_rather_than_skip(self):
        # Without PySide6 or one of its Qt Quick modules, the dashboard's Qt tests skip, unless TOKENOIA_REQUIRE_QT is
        # 1: then they fail, so a packaging break can't pass CI unseen. The job's env sets it for every step, and the
        # steps that run make test and make test-integration don't set it again.
        job = _jobs(CI.read_text())["test"]
        env = re.search(r"(?ms)^    env:[ \t]*\n(.*?)(?=^    \S|\Z)", job)
        self.assertIsNotNone(env, "the test job has no env")
        self.assertRegex(env.group(1), r'(?m)^      TOKENOIA_REQUIRE_QT:[ \t]*"1"[ \t]*$')
        steps = re.split(r"(?m)^      - ", job)[1:]
        for command in ("make test", "make test-integration"):
            with self.subTest(command=command):
                runs = [step for step in steps if re.search(rf"(?m)^[ \t]*run: {command}[ \t]*$", step)]
                self.assertEqual(len(runs), 1, f"no single step runs {command}")
                self.assertNotIn("TOKENOIA_REQUIRE_QT", runs[0])

    def test_the_package_brings_what_it_needs(self):
        # The build needs some of the packages that Tokenoia itself needs. They go before the package is installed, or
        # one that it forgets to ask for would be there anyway.
        job = _jobs(CI.read_text())["package"]
        self.assertIn("run: apt-get build-dep -y --mark-auto ./\n", job)   # so that autoremove takes them
        self.assertLess(job.index("apt-get autoremove -y --purge\n"), job.index("tools/check_deb.py"))

    def test_the_package_builds_without_git(self):
        # Ubuntu's build servers have no git, and the unit tests run there too, as part of the build.
        self.assertNotRegex(_jobs(CI.read_text())["package"], r"apt-get install -y [^\n]*\bgit\b")


class DocsWorkflowTest(unittest.TestCase):
    def test_publishes_from_main_only(self):
        on = _top_level(DOCS.read_text(), "on")
        self.assertRegex(on, r"(?m)^  push:[ \t]*\n    branches: \[main\][ \t]*$")
        self.assertNotIn("pull_request", on)

    def test_builds_the_site_ci_checks(self):
        # Ubuntu's MkDocs packages and a strict build, as make docs-check runs in CI: the site published is the one
        # CI passed.
        build = _jobs(DOCS.read_text())["build"]
        self.assertIn("container: ubuntu:26.04\n", build)
        self.assertRegex(build, r"apt-get install -y [^\n]*\bmkdocs mkdocs-material\b")
        self.assertIn("run: mkdocs build --strict --site-dir site\n", build)
        self.assertRegex(build, r"uses: actions/upload-pages-artifact@v\d+\n\s+with:\n\s+path: site\n")

    def test_only_the_deploy_job_writes_to_pages(self):
        text = DOCS.read_text()
        self.assertEqual(_top_level(text, "permissions").split(), ["contents:", "read"])
        jobs = _jobs(text)
        self.assertEqual(list(jobs), ["build", "deploy"])
        self.assertNotIn("write", jobs["build"])
        for permission in ("pages: write", "id-token: write"):
            self.assertIn(permission, jobs["deploy"])
        self.assertIn("uses: actions/deploy-pages@v", jobs["deploy"])


class ReleaseWorkflowTest(unittest.TestCase):
    def test_only_a_version_tag_starts_it(self):
        self.assertEqual(_top_level(RELEASE.read_text(), "on").split(), ["push:", "tags:", '["v*"]'])

    def test_it_alone_can_change_the_repository(self):
        # The permission that makes a release covers the code too. So no other workflow has it, and this one runs
        # neither an action nor the project's code, which it doesn't even fetch.
        self.assertEqual([path.name for path in sorted(WORKFLOWS.glob("*.yml"))
                          if re.search(r"contents:[ \t]*write|write-all", path.read_text())], ["release.yml"])
        self.assertNotRegex(RELEASE.read_text(), r"(?m)^\s*(- )?uses:|git (clone|fetch)|gh repo clone")

    def test_it_waits_longer_than_ci_can_take(self):
        limits = [int(minutes) for minutes in re.findall(r"timeout-minutes: (\d+)", CI.read_text())]
        self.assertGreater(int(re.search(r"timeout-minutes: (\d+)", RELEASE.read_text()).group(1)), max(limits))

    def test_ci_keeps_the_package_it_looks_for(self):
        # The file itself rather than a zip of it, under a name with this end.
        self.assertRegex(_jobs(CI.read_text())["package"], r"path: tokenoia_\*_all\.deb\n +archive: false\n")
        self.assertIn('select(.name | endswith("_all.deb"))', RELEASE.read_text())


@unittest.skipUnless(shutil.which("dpkg-deb"), "needs dpkg-deb")
class DraftReleaseTest(unittest.TestCase):
    """The release workflow's own steps, run as GitHub runs them, with a stand-in for gh."""

    # What a test wants from GitHub lies in files: ci has the run's states, one a line, the last one its result.
    GH = """\
        #!/bin/sh
        echo "$*" >> calls
        case "$*" in
            "run list "*"--branch main "*"--commit c0ffee "*) test ! -e ci || echo 7;;
            "run view 7 --json status "*) head -n 1 ci; test "$(wc -l < ci)" = 1 || sed -i 1d ci;;
            "run view 7 --json conclusion "*) cat conclusion;;
            "api repos/o/r/actions/runs/7/artifacts "*) echo "https://package sha256:$(cat checksum)";;
            "api https://package") cat package.deb;;
            "api repos/o/r/contents/debian/changelog?ref=c0ffee "*) cat debian-changelog;;
            "release view v0.2.1 "*) cat release;;
            "release create "*|"release upload "*) ;;
            *) echo "unexpected: gh $*" >&2; exit 97;;
        esac
        """

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for name, text in (("gh", textwrap.dedent(self.GH)), ("sleep", "#!/bin/sh\necho sleep >> calls\n")):
            program = self.folder / "bin" / name
            program.parent.mkdir(exist_ok=True)
            program.write_text(text)
            program.chmod(0o755)
        control = self.folder / "package" / "DEBIAN" / "control"
        control.parent.mkdir(parents=True, mode=0o755)
        control.write_text("Package: tokenoia\nVersion: 0.2.1\nArchitecture: all\n"
                           "Maintainer: Nobody <nobody@example.org>\nDescription: a stand-in\n")
        subprocess.run(["dpkg-deb", "--build", "package", "package.deb"], cwd=self.folder, check=True,
                       capture_output=True)
        self.write("checksum", hashlib.sha256((self.folder / "package.deb").read_bytes()).hexdigest())
        self.write("ci", "completed\n")
        self.write("conclusion", "success\n")
        self.write("debian-changelog", textwrap.dedent("""\
            tokenoia (0.2.1) resolute; urgency=medium

              * The first point, which goes on
                in a second line.
              * The second point.

             -- Nobody <nobody@example.org>  Mon, 28 Dec 2026 18:37:04 +0100

            tokenoia (0.2.0) resolute; urgency=medium

              * An older point.

             -- Nobody <nobody@example.org>  Mon, 28 Dec 2026 02:30:00 +0100
            """))

    def write(self, name, text):
        (self.folder / name).write_text(text)

    def release(self, tag="v0.2.1"):
        """Runs the steps for a tag. Returns whether all of them passed, their output, and what they did to releases."""
        env = {"PATH": f"{self.folder}/bin:{os.environ['PATH']}", "LC_ALL": "C.UTF-8", "GH_REPO": "o/r", "TAG": tag,
               "GITHUB_SHA": "c0ffee", "GITHUB_ENV": str(self.folder / "env")}
        steps = re.findall(r"(?ms)^      - name: [^\n]+\n        run: \|\n((?:          [^\n]*\n)+)",
                           _jobs(RELEASE.read_text())["draft"])
        self.assertEqual(len(steps), 4)
        passed, output = True, ""
        for step in steps:
            result = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", textwrap.dedent(step)],
                                    cwd=self.folder, env=env, text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            output += result.stdout
            passed = result.returncode == 0
            if not passed:
                break
            if (self.folder / "env").exists():
                env.update(line.split("=", 1) for line in (self.folder / "env").read_text().splitlines())
        self.calls = (self.folder / "calls").read_text().splitlines()
        return passed, output, [call for call in self.calls if call.startswith(("release create", "release upload"))]

    def test_a_tag_makes_a_draft_with_cis_package(self):
        self.write("ci", "queued\nin_progress\ncompleted\n")   # the tag came right after the merge
        passed, output, changes = self.release()
        self.assertTrue(passed, output)
        self.assertIn("run list --workflow ci.yml --branch main --event push --commit c0ffee ", self.calls[0])
        self.assertEqual(self.calls.count("sleep"), 2)
        self.assertEqual(changes, ["release create v0.2.1 tokenoia.deb --draft --verify-tag --title Tokenoia v0.2.1 "
                                   "--notes-file notes.md"])
        self.assertEqual((self.folder / "tokenoia.deb").read_bytes(), (self.folder / "package.deb").read_bytes())
        self.assertRegex((self.folder / "notes.md").read_text(),
                         r"\A- The first point, which goes on in a second line\.\n- The second point\.\n\n"
                         r"[^\n]+\(https://ilivius\.github\.io/tokenoia/install/\)\.\n\Z")
        # The name that the install page's download link ends with.
        self.assertIn("/releases/latest/download/tokenoia.deb ", (REPO / "docs" / "install.md").read_text())

    def test_no_release_without_a_passed_ci_run_on_main(self):
        self.write("conclusion", "failure\n")
        passed, output, changes = self.release()
        self.assertEqual((passed, changes), (False, []))
        self.assertIn("::error::CI didn't pass on main", output)
        (self.folder / "ci").unlink()
        passed, output, changes = self.release()
        self.assertEqual((passed, changes), (False, []))
        self.assertIn("::error::CI hasn't run on main", output)

    def test_no_release_of_another_version_or_a_damaged_package(self):
        passed, output, changes = self.release("v0.2.2")
        self.assertEqual((passed, changes), (False, []))
        self.assertIn("::error::The tag is v0.2.2, but the package is version 0.2.1.", output)
        self.write("checksum", "0" * 64)
        passed, output, changes = self.release()
        self.assertEqual((passed, changes), (False, []))
        self.assertIn("tokenoia.deb: FAILED", output)

    def test_a_published_release_gets_the_package_only_if_it_has_none(self):
        for release, changes in (("false\n", ["release upload v0.2.1 tokenoia.deb --clobber"]),
                                 ("false\nnotes.txt\ntokenoia.deb\n", [])):
            with self.subTest(release=release):
                self.write("release", release)
                self.write("calls", "")
                self.assertEqual(self.release(), (True, "tokenoia.deb: OK\n", changes))

    def test_a_draft_gets_the_package_of_the_newest_tag(self):
        self.write("release", "true\ntokenoia.deb\n")
        self.assertEqual(self.release(), (True, "tokenoia.deb: OK\n", ["release upload v0.2.1 tokenoia.deb --clobber"]))


class DependabotTest(unittest.TestCase):
    def test_watches_what_the_repository_depends_on(self):
        # Tokenoia has no pip dependencies, so the actions the workflows use are all there is to watch. A dependency
        # added to pyproject.toml needs a pip entry here too.
        self.assertRegex((REPO / "pyproject.toml").read_text(), r"(?m)^dependencies = \[\][ \t]*$")
        text = DEPENDABOT.read_text()
        self.assertRegex(text, r"(?m)^version: 2[ \t]*$")
        updates = _top_level(text, "updates")
        self.assertEqual(re.findall(r'(?m)^  - package-ecosystem:[ \t]*"?([\w-]+)"?', updates), ["github-actions"])
        self.assertRegex(updates, r'(?m)^    directory:[ \t]*"/"[ \t]*$')

    def test_one_pull_request_a_month(self):
        # All the actions' new versions come together, in one pull request that runs CI like any other.
        updates = _top_level(DEPENDABOT.read_text(), "updates")
        self.assertRegex(updates, r'(?m)^      interval:[ \t]*"?monthly"?[ \t]*$')
        self.assertRegex(updates, r'(?m)^        patterns:[ \t]*\[[ \t]*"\*"[ \t]*\][ \t]*$')


if __name__ == "__main__":
    unittest.main()
