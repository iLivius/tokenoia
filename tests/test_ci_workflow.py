"""Checks on the GitHub Actions workflows, for mistakes that only show once GitHub runs them."""
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORKFLOWS = REPO / ".github" / "workflows"
CI = WORKFLOWS / "ci.yml"
DOCS = WORKFLOWS / "docs.yml"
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
