import copy
import io
import json
import math
import os
import tempfile
import time
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from tokenoia.cli import format_status, main
from tokenoia.model import Offer, Provider, snapshot_from_dict
from tokenoia.paths import config_path, db_path, state_json_path
from tokenoia.state_doc import write_state_json
from tokenoia.store import Store
from tokenoia.timeutil import FakeClock, parse_iso

NOW = datetime(2026, 11, 28, 10, 5, tzinfo=UTC)
BERLIN = ZoneInfo("Europe/Berlin")
DOC = json.loads((Path(__file__).parent / "fixtures" / "state_doc.json").read_text())
EXPECTED = """\
Claude (max) · as of 3 min ago
  5-hour        34 %   resets Sat 28 Nov 14:05
  Weekly        61 %   resets Thu 03 Dec 19:00
Codex (plus) · as of 1 min ago
  5-hour        22 %   resets Thu 03 Dec 13:00
  Weekly        47 %   resets Mon 07 Dec 20:00
  Reset credits: 2 available, next expires Wed 02 Dec 21:30 (20:30 UTC)
Offers
  [a1b2c3d4] Claude: Free full reset · expires Thu 10 Dec 23:00 (22:00 UTC)
"""


def doc_with(codex="keep", claude_health=None, codex_windows=None, claude_data_as_of="keep", claude_plan="keep",
             offers=None, warnings=None, credits=None):
    doc = copy.deepcopy(DOC)
    if codex is None:
        doc["providers"]["codex"] = None
    if claude_health is not None:
        doc["providers"]["claude"]["health"] = claude_health
    if codex_windows is not None:
        doc["providers"]["codex"]["windows"] = codex_windows
    if claude_data_as_of != "keep":
        doc["providers"]["claude"]["data_as_of"] = claude_data_as_of
    if claude_plan != "keep":
        doc["providers"]["claude"]["plan"] = claude_plan
    if offers is not None:
        doc["offers"] = offers
    if warnings is not None:
        doc["warnings"] = warnings
    if credits is not None:
        doc["providers"]["codex"]["credits"] = credits
    return doc


def raise_connection_error(method, args):
    raise ConnectionError("no service")


class CliStatusTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {"HOME": str(self.dir), "XDG_STATE_HOME": str(self.dir), "XDG_CONFIG_HOME": str(self.dir),
                    "XDG_RUNTIME_DIR": str(self.dir)}
        self.state_json = state_json_path(self.env)

    def cli(self, *argv, **kw):
        out, err = io.StringIO(), io.StringIO()
        code = main(list(argv), **{"clock": FakeClock(NOW), "env": self.env, "out": out, "err": err, **kw})
        return code, out.getvalue(), err.getvalue()

    def fill_db(self):
        """Store DOC's readings, with the Codex read's credits, and its offer, as the service keeps them in the
        database: a service that read both providers, then stopped."""
        with closing(Store(db_path(self.env))) as store:
            for name, section in DOC["providers"].items():
                snapshot = snapshot_from_dict({**section, "provider": name})
                store.add_snapshot(snapshot)
                if snapshot.credits is not None:
                    store.sync_credits(snapshot.credits, snapshot.taken_at)
            for o in DOC["offers"]:
                store.add_offer(Offer(o["id"], Provider(o["provider"]), o["title"], parse_iso(o["expires_at"]),
                                      o["link"], o["used"], NOW, "m1"))

    def test_format_status_fixture(self):
        self.assertEqual(format_status(DOC, NOW, BERLIN), EXPECTED)

    def test_switched_off_provider_skipped(self):
        doc = doc_with()
        del doc["providers"]["codex"]
        self.assertEqual(format_status(doc, NOW, BERLIN), EXPECTED.replace(
            "Codex (plus) · as of 1 min ago\n"
            "  5-hour        22 %   resets Thu 03 Dec 13:00\n"
            "  Weekly        47 %   resets Mon 07 Dec 20:00\n"
            "  Reset credits: 2 available, next expires Wed 02 Dec 21:30 (20:30 UTC)\n", ""))
        doc["providers"] = {}
        self.assertEqual(format_status(doc, NOW, BERLIN),
                         "Offers\n  [a1b2c3d4] Claude: Free full reset · expires Thu 10 Dec 23:00 (22:00 UTC)\n")

    def test_unhealthy_and_missing(self):
        out = format_status(doc_with(codex=None, claude_health={
            "ok": False, "code": "rate-limited", "message": "Claude limits can't be read until Sat 28 Nov 03:14.",
            "retry_at": "2026-11-28T02:14:00Z"}), NOW, BERLIN)
        self.assertIn("Codex: no data yet", out)
        self.assertIn("Claude: Claude limits can't be read until Sat 28 Nov 03:14.", out)

    def test_clamp_and_window_ended(self):
        out = format_status(doc_with(codex_windows=[{
            "key": "codex:300", "kind": "5h", "label": "5-hour", "used_percent": 104.0,
            "resets_at": "2026-11-28T09:00:00Z", "duration_minutes": 300, "is_headline": True}]), NOW, BERLIN)
        self.assertIn("  5-hour       100 %   window ended; the next one starts with your next message", out)

    def test_long_labels_keep_the_columns(self):
        # A label longer than 12 characters, such as one Codex gives a model's own limit, pushes the column for all.
        windows = [{"key": "codex:300", "kind": "5h", "label": "5-hour", "used_percent": 22.0,
                    "resets_at": "2026-12-03T12:00:00Z", "duration_minutes": 300, "is_headline": True},
                   {"key": "gpt-5.3-codex-spark:10080", "kind": "weekly", "label": "GPT-5.3-Codex-Spark · Weekly",
                    "used_percent": 3.0, "resets_at": "2026-12-07T19:00:00Z", "duration_minutes": 10080,
                    "is_headline": False}]
        out = format_status(doc_with(codex_windows=windows), NOW, BERLIN)
        self.assertIn("  5-hour                         22 %   resets Thu 03 Dec 13:00\n"
                      "  GPT-5.3-Codex-Spark · Weekly    3 %   resets Mon 07 Dec 20:00\n", out)
        self.assertIn("  5-hour        34 %   resets Sat 28 Nov 14:05\n", out)   # each provider has its own

    def test_age_unknown(self):
        out = format_status(doc_with(claude_data_as_of=None), NOW, BERLIN)
        self.assertEqual(out.splitlines()[0], "Claude (max) · age unknown (may be up to 60 min old)")

    def test_null_resets_at(self):
        out = format_status(doc_with(codex_windows=[{
            "key": "codex:300", "kind": "5h", "label": "5-hour", "used_percent": 22.0,
            "resets_at": None, "duration_minutes": 300, "is_headline": True}]), NOW, BERLIN)
        self.assertIn("  5-hour        22 %   no reset time reported", out)
        self.assertNotIn("window ended", out)

    def test_null_plan(self):
        self.assertEqual(format_status(doc_with(claude_plan=None), NOW, BERLIN).splitlines()[0],
                         "Claude · as of 3 min ago")
        self.assertEqual(format_status(doc_with(claude_plan=None, claude_data_as_of=None), NOW, BERLIN).splitlines()[0],
                         "Claude · age unknown (may be up to 60 min old)")

    def test_warnings_print_last(self):
        out = format_status(doc_with(warnings=[{"code": "w", "message": "An old copy is first on PATH."}]), NOW, BERLIN)
        self.assertEqual(out.splitlines()[-1], "Note: An old copy is first on PATH.")

    def test_offers_filtered_and_ordered(self):
        def offer(i, title, expires, used=False):
            return {"id": i, "provider": "codex", "title": title, "expires_at": expires, "link": None, "used": used}
        out = format_status(doc_with(offers=[
            offer("bbbbbbbb", "Later", "2026-12-12T22:00:00Z"), offer("cccccccc", "Used", "2026-12-11T22:00:00Z", True),
            offer("dddddddd", "Gone", "2026-11-27T22:00:00Z"), offer("aaaaaaaa", "Sooner", "2026-12-11T22:00:00Z")]),
            NOW, BERLIN)
        lines = out.splitlines()
        self.assertEqual([l.split("]")[0] for l in lines if l.startswith("  [")], ["  [aaaaaaaa", "  [bbbbbbbb"])
        self.assertNotIn("Offers", format_status(doc_with(offers=[]), NOW, BERLIN))

    def test_credits_line_variants(self):
        no_expiry = [{"id": "cr-1", "title": None, "description": None, "granted_at": "2026-11-27T10:00:00Z",
                      "expires_at": None, "status": "available", "reset_type": "rate_limit"}]
        self.assertIn("  Reset credits: 2 available\n", format_status(doc_with(credits=no_expiry), NOW, BERLIN))
        doc = doc_with()
        doc["providers"]["codex"]["credits_available"] = 0
        self.assertNotIn("Reset credits", format_status(doc, NOW, BERLIN))

    def test_an_expired_credit_is_never_the_next(self):
        # A saved document can be weeks old. A credit whose expiry has passed is left out, as the view (the dashboard)
        # leaves it out; the count stays the service's own. DOC's credits expire on 2 and 20 Dec.
        between = datetime(2026, 12, 5, tzinfo=UTC)
        self.assertIn("  Reset credits: 2 available, next expires Sun 20 Dec 21:30 (20:30 UTC)\n",
                      format_status(DOC, between, BERLIN))
        after = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
        self.assertIn("  Reset credits: 2 available\n", format_status(DOC, after, BERLIN))
        # The service stopped on 28 Nov, and status reads the database three weeks later.
        self.fill_db()
        code, out, _ = self.cli("status", bus_call=raise_connection_error, clock=FakeClock(after))
        self.assertEqual(code, 0)
        self.assertIn("  Reset credits: 2 available\n", out)

    def test_json_mode(self):
        code, out, _ = self.cli("status", "--json", bus_call=lambda m, a: json.dumps(DOC))
        self.assertEqual(json.loads(out), DOC)

    def test_json_fallback_is_stale(self):
        write_state_json(self.state_json, DOC)
        code, out, _ = self.cli("status", "--json", bus_call=raise_connection_error)
        got = json.loads(out)
        self.assertIn("view", got)   # rebuilt
        self.assertEqual((code, {k: v for k, v in got.items() if k != "view"}), (0, {**DOC, "stale": True}))

    def test_status_json_rebuilds_view_from_saved_state(self):
        # view_sample.json is made with tz=UTC and the CLI rebuilds with the system zone, so pin the zone.
        old = os.environ.get("TZ")
        def restore():
            os.environ.pop("TZ", None) if old is None else os.environ.__setitem__("TZ", old)
            time.tzset()
        self.addCleanup(restore)
        os.environ["TZ"] = "UTC"
        time.tzset()
        write_state_json(self.state_json, {**DOC, "view": {}})
        clock = FakeClock(parse_iso(DOC["generated_at"]))
        code, out, _ = self.cli("status", "--json", bus_call=raise_connection_error, clock=clock)
        sample = json.loads((Path(__file__).parent / "fixtures" / "view_sample.json").read_text(encoding="utf-8"))
        got = json.loads(out)
        self.assertEqual((code, got["stale"], got["view"]), (0, True, sample))

    def test_status_json_keeps_saved_view_when_config_is_invalid(self):
        config_path(self.env).parent.mkdir(parents=True, exist_ok=True)
        config_path(self.env).write_text("[[[ not toml", encoding="utf-8")
        write_state_json(self.state_json, {**DOC, "view": {"saved": True}})
        code, out, err = self.cli("status", "--json", bus_call=raise_connection_error)
        self.assertEqual((code, json.loads(out)["view"]), (0, {"saved": True}))
        self.assertTrue(err)
        json.loads(out)

    def test_status_json_saved_view_that_cannot_be_rebuilt(self):
        doc = copy.deepcopy(DOC)
        doc["providers"]["claude"]["windows"][0]["used_percent"] = math.inf
        write_state_json(self.state_json, doc)
        with self.assertLogs("tokenoia.state_doc", "WARNING") as logs:
            code, out, err = self.cli("status", "--json", bus_call=raise_connection_error)
        got = json.loads(out)
        self.assertEqual((code, got["stale"], got["view"]), (0, True, None))
        self.assertEqual(got["providers"]["claude"]["windows"][0]["used_percent"], math.inf)
        self.assertEqual(logs.output, ["WARNING:tokenoia.state_doc:The view can't be built (OverflowError)"])

    def test_fallback_to_state_json(self):
        write_state_json(self.state_json, {**DOC, "generated_at": "2026-11-28T10:00:00Z"})
        code, out, _ = self.cli("status", bus_call=raise_connection_error)
        self.assertEqual(out.splitlines()[0], "(Tokenoia isn't running; showing data saved 5 min ago)")

    def test_status_from_the_database_after_a_reboot(self):
        # A reboot emptied the runtime folder, and state.json with it; the database keeps the readings.
        self.fill_db()
        later = FakeClock(NOW + timedelta(hours=2))
        code, out, err = self.cli("status", bus_call=raise_connection_error, clock=later)
        self.assertEqual((code, err), (0, ""))
        # N counts from the newest reading: Codex's, at 10:04.
        first, rest = out.split("\n", 1)
        self.assertEqual(first, "(Tokenoia isn't running; showing data saved 2 h 1 min ago)")
        self.assertIn("Claude (max) · as of 2 h 3 min ago\n", rest)
        self.assertIn("  [a1b2c3d4] Claude: Free full reset · expires", rest)
        _, out, _ = self.cli("status", "--json", bus_call=raise_connection_error, clock=later)
        self.assertEqual(rest, format_status(json.loads(out), later.now()))   # the two forms show the same document

    def test_json_from_the_database_is_stale(self):
        self.fill_db()
        code, out, err = self.cli("status", "--json", bus_call=raise_connection_error)
        got = json.loads(out)
        self.assertEqual((code, err, got["stale"], got["generated_at"]), (0, "", True, "2026-11-28T10:04:00Z"))
        self.assertEqual(got["providers"], {name: {**section, "last_good": None}
                                            for name, section in DOC["providers"].items()})
        self.assertEqual((got["offers"], got["warnings"]), (DOC["offers"], []))
        self.assertIsInstance(got["view"], dict)

    def test_the_database_wins_over_state_json(self):
        # The service wrote state.json and stopped. An offer added with the CLI since then is in the database alone.
        write_state_json(self.state_json, DOC)
        self.fill_db()
        code, _, _ = self.cli("offers", "add", "--provider", "codex", "--title", "Later offer",
                              "--expires", "2026-12-12T22:00Z")
        self.assertEqual(code, 0)
        code, out, _ = self.cli("status", bus_call=raise_connection_error)
        self.assertEqual(code, 0)
        self.assertIn("] Codex: Later offer · expires", out)
        code, out, _ = self.cli("status", "--json", bus_call=raise_connection_error)
        self.assertEqual([o["title"] for o in json.loads(out)["offers"]], ["Free full reset", "Later offer"])

    def test_status_from_the_database_with_an_invalid_config(self):
        path = self.write_config('role = "boss"\n')
        self.fill_db()
        for argv in (("status",), ("status", "--json")):
            with self.subTest(argv=argv):
                code, out, err = self.cli(*argv, bus_call=raise_connection_error)
                self.assertEqual((code, err), (0, f'{path}: role must be "primary" or "secondary"\n'))
                self.assertIn("Free full reset", out)   # read with the defaults, the data still shows

    def test_nothing_available(self):
        for argv in (("status",), ("status", "--json")):
            with self.subTest(argv=argv):
                code, out, err = self.cli(*argv, bus_call=raise_connection_error)
                self.assertEqual((code, out), (1, ""))
                self.assertIn("Tokenoia isn't running and has no saved data. Start it with: "
                              "systemctl --user start tokenoia", err)
                self.assertFalse(db_path(self.env).parent.exists())   # no database, nor its folder, made on the way

    def test_an_empty_database_is_no_saved_data(self):
        # A fresh install: `tokenoia offers list` made the database before the service ever ran. Nothing in it is
        # saved data, nor could date the "saved N ago" line, so status says so, with the hint, as without a database.
        self.assertEqual(self.cli("offers", "list")[:2], (0, "No offers\n"))
        self.assertTrue(db_path(self.env).exists())
        later = FakeClock(NOW + timedelta(days=3))
        for argv in (("status",), ("status", "--json")):
            with self.subTest(argv=argv):
                code, out, err = self.cli(*argv, bus_call=raise_connection_error, clock=later)
                self.assertEqual((code, out, err), (1, "", "Tokenoia isn't running and has no saved data. Start it "
                                                         "with: systemctl --user start tokenoia\n"))

    def test_state_json_stands_in_for_an_empty_database(self):
        # The service wrote state.json and stopped; the database was deleted since, and made again empty.
        write_state_json(self.state_json, {**DOC, "generated_at": "2026-11-28T10:00:00Z"})
        self.assertEqual(self.cli("offers", "list")[:2], (0, "No offers\n"))
        code, out, _ = self.cli("status", bus_call=raise_connection_error)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[:2], ["(Tokenoia isn't running; showing data saved 5 min ago)",
                                                "Claude (max) · as of 3 min ago"])
        code, out, _ = self.cli("status", "--json", bus_call=raise_connection_error)
        got = json.loads(out)
        self.assertEqual((code, got["generated_at"], got["providers"]), (0, "2026-11-28T10:00:00Z", DOC["providers"]))

    def test_unexpected_errors_are_one_line(self):
        def boom(method, args):
            raise RuntimeError("boom")
        code, out, err = self.cli("status", bus_call=boom)
        self.assertEqual((code, out, len(err.splitlines())), (1, "", 1))
        code, out, err = self.cli("status", bus_call=lambda m, a: json.dumps({"version": 1}))
        self.assertEqual((code, out, len(err.splitlines())), (1, "", 1))

    def test_refresh_messages(self):
        self.assertIn("Refreshing Claude…", self.cli("refresh", "claude", bus_call=lambda m, a: (True, 0))[1])
        self.assertIn("Claude can't be refreshed yet; try again in 75 s.",
                      self.cli("refresh", "claude", bus_call=lambda m, a: (False, 75))[1])

    def test_refresh_both(self):
        calls = []
        answers = {("claude",): (True, 0), ("codex",): (False, 40)}
        code, out, _ = self.cli("refresh", bus_call=lambda m, a: calls.append((m, a)) or answers[a])
        # A refusal also reads the document, for a problem the wait won't fix (there is none here).
        self.assertEqual(calls, [("Refresh", ("claude",)), ("Refresh", ("codex",)), ("GetSnapshot", ())])
        self.assertEqual(out, "Refreshing Claude…\nCodex can't be refreshed yet; try again in 40 s.\n")

    def test_refresh_says_what_a_wait_wont_fix(self):
        # Codex isn't installed: waiting for the next refresh changes nothing, so the problem is what's printed.
        message = ("No Codex found; if you don't use it, set enabled = false (no #) under [codex]. If you do, point "
                   "binary (no #) under [codex] in config.toml at your copy.")
        doc = doc_with()
        doc["providers"]["codex"]["health"] = {"ok": False, "code": "no-binary", "message": message, "retry_at": None}
        answers = {"Refresh": (False, 40), "GetSnapshot": json.dumps(doc)}
        code, out, _ = self.cli("refresh", "codex", bus_call=lambda m, a: answers[m])
        self.assertEqual((code, out), (0, f"Codex: {message}\n"))
        # Any other problem, or none, keeps the wait.
        doc["providers"]["codex"]["health"]["code"] = "unavailable"
        answers["GetSnapshot"] = json.dumps(doc)
        self.assertEqual(self.cli("refresh", "codex", bus_call=lambda m, a: answers[m])[1],
                         "Codex can't be refreshed yet; try again in 40 s.\n")

    def test_refresh_without_service(self):
        code, out, err = self.cli("refresh", bus_call=raise_connection_error)
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(err, "Tokenoia isn't running. Start it with: systemctl --user start tokenoia\n")
        self.assertFalse(self.state_json.exists())

    def write_config(self, text):
        path = config_path(self.env)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def test_refresh_skips_a_switched_off_provider(self):
        self.write_config("[codex]\nenabled = false\n")
        calls = []
        code, out, _ = self.cli("refresh", bus_call=lambda m, a: calls.append(a) or (True, 0))
        self.assertEqual((code, out, calls), (0, "Refreshing Claude…\n", [("claude",)]))
        code, out, _ = self.cli("refresh", "codex", bus_call=lambda m, a: calls.append(a) or (True, 0))
        self.assertEqual((code, out, calls), (0, "Codex is switched off in Tokenoia's config.\n", [("claude",)]))

    def test_refresh_with_an_invalid_config(self):
        path = self.write_config('role = "boss"\n')
        code, out, err = self.cli("refresh", bus_call=lambda m, a: self.fail("the service was called"))
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, f'{path}: role must be "primary" or "secondary"\n')


if __name__ == "__main__":
    unittest.main()
