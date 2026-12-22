import io
import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from tokenoia.cli import main
from tokenoia.identity import machine_id
from tokenoia.model import Offer, Provider
from tokenoia.paths import db_path, state_dir
from tokenoia.store import Store
from tokenoia.timeutil import FakeClock

T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
EXP = datetime(2026, 12, 10, 22, 0, tzinfo=UTC)
ADD = ("offers", "add", "--provider", "claude", "--title", "Free full reset", "--expires", "2026-12-10T22:00Z")
EXAMPLE = "2026-12-05T22:00Z"   # a week after T0, so never in the past
UNREADABLE = f"The expiry must be a date and time, e.g. {EXAMPLE}"
NO_ZONE = f"The expiry needs a time zone: Z for UTC, or an offset such as +01:00, e.g. {EXAMPLE}"


class CliOffersTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.env = {"HOME": str(self.dir), "XDG_STATE_HOME": str(self.dir)}

    def cli(self, *argv, **kw):
        out, err = io.StringIO(), io.StringIO()
        code = main(list(argv), **{"clock": FakeClock(T0), "env": self.env, "out": out, "err": err, **kw})
        return code, out.getvalue(), err.getvalue()

    def add(self):
        """Adds the free full reset offer and returns its id."""
        code, out, _ = self.cli(*ADD)
        self.assertEqual(code, 0)
        return out.split()[-1]

    def use_zone(self, zone):
        """Sets the system zone that format_local reads, until the test ends."""
        old = os.environ.get("TZ")

        def restore():
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            time.tzset()

        self.addCleanup(restore)
        os.environ["TZ"] = zone

    def test_a_locked_database_gives_a_message(self):
        self.add()
        holder = sqlite3.connect(db_path(self.env), isolation_level=None)
        self.addCleanup(holder.close)
        holder.execute("BEGIN IMMEDIATE")   # the write lock, as the service's prune holds it
        with mock.patch("tokenoia.store._BUSY_TIMEOUT_MS", 50):
            code, out, err = self.cli(*ADD)
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(err, "tokenoia: the saved data is busy (database is locked). Try again in a moment.\n")

    def test_a_lasting_database_problem_isnt_called_busy(self):
        # Waiting doesn't fix a full disk or a folder that can't be written, so the message doesn't say to try again.
        self.add()   # the database, in WAL mode: its -wal and -shm files go when it closes
        # One raised by hand, as Store raises its own, has no SQLite code.
        with mock.patch.object(Store, "add_offer", side_effect=sqlite3.OperationalError("database or disk is full")):
            self.assertEqual(self.cli(*ADD),
                             (1, "", "tokenoia: the saved data can't be used (database or disk is full)\n"))
        if os.geteuid() == 0:
            self.skipTest("root writes to a read-only folder")
        folder = db_path(self.env).parent
        folder.chmod(0o500)   # so the -wal and -shm files can't come back
        self.addCleanup(folder.chmod, 0o700)
        code, out, err = self.cli(*ADD)
        self.assertEqual((code, out), (1, ""))
        self.assertTrue(err.startswith("tokenoia: the saved data can't be used ("), err)
        self.assertNotIn("busy", err)
        self.assertNotIn("Try again", err)

    def test_add_prints_id(self):
        code, out, _ = self.cli("offers", "add", "--provider", "claude", "--title", "Free full reset",
                                "--expires", "2026-12-10T22:00Z", "--link", "https://clau.de/reset")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"^Added offer [0-9a-f]{8}\n$")

    def test_past_expiry_rejected(self):
        self.use_zone("Europe/Berlin")
        code, _, err = self.cli("offers", "add", "--provider", "claude", "--title", "x",
                                "--expires", "2026-11-01T00:00Z")
        self.assertEqual((code, err), (2, f"The expiry is in the past: Sun 01 Nov 2026 01:00 (00:00 UTC). Give a "
                                          f"future time, e.g. {EXAMPLE}\n"))

    def test_past_expiry_names_the_year(self):
        # Just before New Year, an offer for 5 January typed with this year's number lies in the past. "Mon 05 Jan"
        # alone would look two weeks ahead; the year shows the slip.
        self.use_zone("Europe/Berlin")
        code, out, err = self.cli("offers", "add", "--provider", "claude", "--title", "x",
                                  "--expires", "2026-01-05T22:00Z", clock=FakeClock(datetime(2026, 12, 22, tzinfo=UTC)))
        self.assertEqual((code, out, err), (2, "", "The expiry is in the past: Mon 05 Jan 2026 23:00 (22:00 UTC). "
                                                   "Give a future time, e.g. 2026-12-29T22:00Z\n"))

    def test_list_shows_local_and_utc(self):
        self.cli("offers", "add", "--provider", "claude", "--title", "Free full reset",
                 "--expires", "2026-12-10T22:00Z")
        code, out, _ = self.cli("offers", "list")
        self.assertIn("Claude: Free full reset · expires", out)
        self.assertIn("(22:00 UTC)", out)

    def test_used_unknown(self):
        code, _, err = self.cli("offers", "used", "deadbeef")
        self.assertEqual(code, 1)
        self.assertIn("No offer with id deadbeef", err)

    def test_add_stores_offer(self):
        _, out, _ = self.cli(*ADD, "--link", "https://clau.de/reset")
        mid = machine_id(fallback=state_dir(self.env) / "machine-id")
        with closing(Store(db_path(self.env))) as store:
            self.assertEqual(store.list_offers(),
                             [Offer(out.split()[-1], Provider.CLAUDE, "Free full reset", EXP, "https://clau.de/reset",
                                    False, T0, mid)])

    def test_machine_id_fallback_in_state_dir(self):
        # Without /etc/machine-id, the id comes from the given env's state directory, never the real one.
        with mock.patch("tokenoia.cli.machine_id", wraps=machine_id) as mid:
            self.cli(*ADD)
        mid.assert_called_once_with(fallback=state_dir(self.env) / "machine-id")

    def test_invalid_expiry_rejected(self):
        # A time without Z or an offset is refused instead of having its zone guessed; the last one overflows.
        for expires, error in (("2026-12-10T22:00", NO_ZONE), ("next week", UNREADABLE),
                               ("9999-12-31T23:30-01:00", UNREADABLE)):
            with self.subTest(expires=expires):
                code, out, err = self.cli("offers", "add", "--provider", "claude", "--title", "x", "--expires", expires)
                self.assertEqual((code, out, err), (2, "", error + "\n"))

    def test_help_example_is_in_the_future(self):
        code, out, _ = self.cli("offers", "add", "--help")
        self.assertEqual(code, 0)
        self.assertIn(f"e.g. {EXAMPLE}", " ".join(out.split()))

    def test_empty_list_says_so(self):
        self.assertEqual(self.cli("offers", "list"), (0, "No offers\n", ""))
        oid = self.add()
        self.cli("offers", "used", oid)
        self.assertEqual(self.cli("offers", "list"), (0, "No offers (tokenoia offers list --all shows the used ones)\n",
                                                      ""))

    def test_blank_title_rejected(self):
        code, out, err = self.cli("offers", "add", "--provider", "claude", "--title", " ",
                                  "--expires", "2026-12-10T22:00Z")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("The title must not be empty", err)

    def test_list_lines(self):
        self.use_zone("Europe/Berlin")
        oid = self.add()
        line = f"[{oid}] Claude: Free full reset · expires Thu 10 Dec 23:00 (22:00 UTC)"
        self.assertEqual(self.cli("offers", "list"), (0, line + "\n", ""))
        self.cli("offers", "used", oid)
        self.assertEqual(self.cli("offers", "list"),
                         (0, "No offers (tokenoia offers list --all shows the used ones)\n", ""))
        self.assertEqual(self.cli("offers", "list", "--all"), (0, line + " · used\n", ""))

    def test_used_and_remove(self):
        oid = self.add()
        self.assertEqual(self.cli("offers", "used", oid), (0, f"Marked offer {oid} as used\n", ""))
        self.assertEqual(self.cli("offers", "remove", oid), (0, f"Removed offer {oid}\n", ""))
        self.assertEqual(self.cli("offers", "list", "--all"), (0, "No offers\n", ""))
        code, _, err = self.cli("offers", "remove", oid)
        self.assertEqual(code, 1)
        self.assertIn(f"No offer with id {oid}", err)

    def test_usage_errors_return_2_on_err(self):
        # argparse writes to sys.stdout and sys.stderr and exits; main() must use out and err and return instead.
        real_out, real_err = io.StringIO(), io.StringIO()
        with redirect_stdout(real_out), redirect_stderr(real_err):
            for argv in ((), ("offers",), ("offers", "used"),
                         ("offers", "add", "--provider", "gemini", "--title", "x", "--expires", "2026-12-10T22:00Z")):
                with self.subTest(argv=argv):
                    code, out, err = self.cli(*argv)
                    self.assertEqual((code, out), (2, ""))
                    self.assertNotEqual(err, "")
            code, out, err = self.cli("offers", "--help")
            self.assertEqual((code, err), (0, ""))
            self.assertIn("remove", out)
        self.assertEqual((real_out.getvalue(), real_err.getvalue()), ("", ""))
