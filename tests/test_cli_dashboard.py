"""`tokenoia dashboard`: the subcommand hands env and stderr to launch.run and exits with its status."""
import io
import unittest
from unittest import mock

import tokenoia.dashboard.launch  # noqa: F401  (loaded before the patch, as cli.py loads it when the command runs)
from tokenoia.cli import main


class CliDashboardTest(unittest.TestCase):
    def test_runs_launch_with_env_and_err(self):
        env = {"HOME": "/nonexistent", "XDG_ACTIVATION_TOKEN": "tok"}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("tokenoia.dashboard.launch.run", return_value=7) as run:
            self.assertEqual(main(["dashboard"], env=env, out=out, err=err), 7)
        run.assert_called_once_with(env, err)
        self.assertEqual(out.getvalue(), "")

    def test_takes_no_arguments(self):
        err = io.StringIO()
        with mock.patch("tokenoia.dashboard.launch.run") as run:
            self.assertEqual(main(["dashboard", "--now"], out=io.StringIO(), err=err), 2)
        run.assert_not_called()
        self.assertIn("unrecognized arguments: --now", err.getvalue())

    def test_help_lists_it(self):
        out = io.StringIO()
        self.assertEqual(main(["--help"], out=out, err=io.StringIO()), 0)
        self.assertRegex(out.getvalue(), r"\n    dashboard +open the dashboard window \(needs PySide6\)\n")


if __name__ == "__main__":
    unittest.main()
