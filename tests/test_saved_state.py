import copy
import io
import json
import math
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tokenoia.cli import main
from tokenoia.config import Config, ConfigError, load_config
from tokenoia.model import Health, Offer, Provider, ProviderSnapshot, snapshot_from_dict
from tokenoia.notifier import RecordingNotifier
from tokenoia.paths import config_path, db_path, state_json_path
from tokenoia.saved_state import build_saved, load_saved_document, rebuild_saved
from tokenoia.service import Service
from tokenoia.state_doc import write_state_json
from tokenoia.store import Store
from tokenoia.timeutil import FakeClock, parse_iso, to_iso
from tokenoia.view import build_view

DOC = json.loads((Path(__file__).parent / "fixtures" / "state_doc.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 11, 28, 10, 9, tzinfo=UTC)   # 5 min after DOC's generated_at
SAVED = {**DOC, "view": {"saved": True}}          # a view the rebuild replaces
# The readings in the database (fill_db): Claude's, Codex's, then a failed Claude read, the newest.
CLAUDE_AT, CODEX_AT, NEWEST = NOW - timedelta(minutes=40), NOW - timedelta(minutes=30), NOW - timedelta(minutes=20)
RATE_LIMITED = Health(False, "rate-limited", "Claude limits can't be read until Sat 28 Nov 11:00.",
                      NOW + timedelta(minutes=51), NEWEST)


def raise_connection_error(method, args):
    raise ConnectionError("no service")


def reading(provider: str, taken_at: datetime, **changes) -> ProviderSnapshot:
    """DOC's reading of provider, taken, and its data current, at taken_at, as the store keeps it."""
    snapshot = snapshot_from_dict({**DOC["providers"][provider], "provider": provider})
    return replace(snapshot, **{"taken_at": taken_at, "data_as_of": taken_at, **changes})


def offer(offer_id: str, title: str, updated_at: datetime, used: bool = False) -> Offer:
    return Offer(offer_id, Provider.CLAUDE, title, parse_iso("2026-12-10T22:00:00Z"), None, used, updated_at, "m1")


class SavedStateTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {"HOME": str(self.dir), "XDG_STATE_HOME": str(self.dir), "XDG_CONFIG_HOME": str(self.dir),
                    "XDG_RUNTIME_DIR": str(self.dir)}

    def write_config(self, text):
        path = config_path(self.env)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def write_state(self, text):
        path = state_json_path(self.env)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def config_error(self):
        with self.assertRaises(ConfigError) as caught:
            load_config(config_path(self.env))
        return str(caught.exception)

    def fill_db(self):
        """Fill the database as the service and the CLI would have: the readings above, the credits of the Codex read,
        an offer, a used one and a removed one."""
        with closing(Store(db_path(self.env))) as store:
            store.add_snapshot(reading("claude", CLAUDE_AT))
            codex = reading("codex", CODEX_AT)
            store.add_snapshot(codex)
            store.sync_credits(codex.credits, CODEX_AT)
            # A failed read is stored without windows, and with the data_as_of of the last healthy one.
            store.add_snapshot(reading("claude", NEWEST, data_as_of=CLAUDE_AT, windows=(), health=RATE_LIMITED))
            store.add_offer(offer("a1b2c3d4", "Free full reset", NOW - timedelta(hours=3)))
            store.add_offer(offer("b2c3d4e5", "Used", NOW - timedelta(hours=3), used=True))
            store.add_offer(offer("c3d4e5f6", "Removed", NOW - timedelta(hours=3)))
            store.remove_offer("c3d4e5f6", NOW - timedelta(hours=2), "m1")

    def test_missing_file(self):
        self.assertEqual(load_saved_document(self.env, NOW), (None, None))
        self.assertFalse(state_json_path(self.env).parent.exists())   # nothing made on the way

    def test_view_rebuilt_and_marked_stale(self):
        write_state_json(state_json_path(self.env), SAVED)
        doc, problem = load_saved_document(self.env, NOW)
        self.assertIsNone(problem)
        self.assertEqual(doc["view"], build_view(DOC, (80, 95), NOW))   # the defaults, without a config file
        self.assertEqual({k: v for k, v in doc.items() if k != "view"}, {**DOC, "stale": True})
        self.assertEqual(list(doc), [*SAVED, "stale"])   # the saved order, as status --json prints it
        self.assertFalse(db_path(self.env).exists())   # state.json stood in, and no database was made to read nothing

    def test_built_from_the_database_as_the_service_builds_its_document(self):
        # The service's own document, from the same store at the same time, but saved: stale, and dated by the newest
        # reading it shows, the failed Claude read.
        self.write_config('role = "secondary"\nthresholds = [50, 70]\n')
        self.fill_db()
        with closing(Store(db_path(self.env))) as store:
            service = Service(load_config(config_path(self.env)), store, RecordingNotifier(), FakeClock(NOW))
            live = service.get_snapshot()
        doc, problem = load_saved_document(self.env, NOW)
        self.assertIsNone(problem)
        self.assertEqual(doc, {**live, "generated_at": to_iso(NEWEST), "stale": True})
        self.assertEqual(list(doc), [*live, "stale"])   # the service's order, as status --json prints it
        # Neither side is empty: the store's readings, credits and offers, with the config's role and thresholds.
        self.assertEqual((doc["role"], doc["view"]["thresholds"], doc["warnings"]), ("secondary", [50, 70], []))
        claude = doc["providers"]["claude"]
        self.assertEqual((claude["health"]["code"], claude["last_good"]["taken_at"]),
                         ("rate-limited", to_iso(CLAUDE_AT)))
        self.assertEqual(doc["providers"]["codex"]["credits"], DOC["providers"]["codex"]["credits"])
        self.assertEqual([o["id"] for o in doc["offers"]], ["a1b2c3d4"])

    def test_the_database_wins_over_state_json(self):
        write_state_json(state_json_path(self.env), SAVED)
        self.fill_db()
        with closing(Store(db_path(self.env))) as store:
            expected = build_saved(store, Config(), NOW)
        self.assertEqual(load_saved_document(self.env, NOW), (expected, None))
        self.assertEqual(expected["generated_at"], to_iso(NEWEST))

    def test_a_switched_off_provider_is_left_out_and_dates_nothing(self):
        self.write_config("[claude]\nenabled = false\n")
        self.fill_db()
        doc, _ = load_saved_document(self.env, NOW)
        self.assertEqual(list(doc["providers"]), ["codex"])
        self.assertEqual(doc["generated_at"], to_iso(CODEX_AT))   # not the newer Claude read, which it doesn't show

    def test_without_a_reading_the_newest_offer_dates_it(self):
        with closing(Store(db_path(self.env))) as store:
            store.add_offer(offer("a1b2c3d4", "Free full reset", NOW - timedelta(hours=3)))
            store.add_offer(offer("b2c3d4e5", "Later", NOW - timedelta(hours=1)))
        doc, problem = load_saved_document(self.env, NOW)
        self.assertEqual((doc["providers"], [o["id"] for o in doc["offers"]], doc["stale"], problem),
                         ({"claude": None, "codex": None}, ["a1b2c3d4", "b2c3d4e5"], True, None))
        self.assertEqual(doc["generated_at"], to_iso(NOW - timedelta(hours=1)))

    def test_a_database_with_nothing_to_show_is_no_saved_data(self):
        # As `tokenoia offers list` leaves it before the service's first read: nothing in it could date a document.
        Store(db_path(self.env)).close()
        with closing(Store(db_path(self.env))) as store:
            self.assertIsNone(build_saved(store, Config(), NOW))
        self.assertEqual(load_saved_document(self.env, NOW), (None, None))
        # Nor do used and removed offers, or the readings of a provider switched off, give it anything to show.
        self.write_config("[claude]\nenabled = false\n")
        with closing(Store(db_path(self.env))) as store:
            store.add_snapshot(reading("claude", CLAUDE_AT))
            store.add_offer(offer("b2c3d4e5", "Used", NOW - timedelta(hours=3), used=True))
            store.add_offer(offer("c3d4e5f6", "Removed", NOW - timedelta(hours=3)))
            store.remove_offer("c3d4e5f6", NOW - timedelta(hours=2), "m1")
        self.assertEqual(load_saved_document(self.env, NOW), (None, None))
        # state.json stands in for such a database, as for a missing one.
        write_state_json(state_json_path(self.env), SAVED)
        self.assertEqual(load_saved_document(self.env, NOW), rebuild_saved(SAVED, self.env, NOW))

    def test_an_invalid_config_gives_way_to_the_defaults(self):
        self.write_config('role = "boss"\n[codex]\nenabled = false\n')
        self.fill_db()
        doc, problem = load_saved_document(self.env, NOW)
        self.assertEqual(problem, self.config_error())
        self.assertEqual((doc["role"], list(doc["providers"]), doc["view"]["thresholds"], doc["stale"]),
                         ("primary", ["claude", "codex"], [80, 95], True))
        self.assertEqual(doc["generated_at"], to_iso(NEWEST))

    def test_a_database_that_cant_be_read(self):
        db = db_path(self.env)
        db.parent.mkdir(parents=True)
        garbage = b"not a database\n" * 100
        db.write_bytes(garbage)
        with self.assertRaises(sqlite3.DatabaseError):   # saved data that can't be read isn't "no saved data"
            load_saved_document(self.env, NOW)
        write_state_json(state_json_path(self.env), SAVED)   # but state.json stands in for it
        self.assertEqual(load_saved_document(self.env, NOW), rebuild_saved(SAVED, self.env, NOW))
        self.assertEqual(db.read_bytes(), garbage)   # left as it was
        db.unlink()
        db.mkdir()   # an OSError this time
        self.assertEqual(load_saved_document(self.env, NOW), rebuild_saved(SAVED, self.env, NOW))
        state_json_path(self.env).unlink()
        with self.assertRaises(IsADirectoryError):
            load_saved_document(self.env, NOW)

    def test_view_rebuilt_with_the_configs_thresholds(self):
        self.write_config("thresholds = [50, 70]\n")
        doc, problem = rebuild_saved(SAVED, self.env, NOW)
        self.assertEqual((doc["view"], problem), (build_view(DOC, (50, 70), NOW), None))
        self.assertEqual(doc["view"]["providers"][0]["meters"][1]["level"], "warn")   # Claude weekly at 61 %

    def test_invalid_config_keeps_the_saved_view(self):
        for text in ("[[[ not toml", 'role = "boss"\n'):
            with self.subTest(config=text):
                self.write_config(text)
                saved = copy.deepcopy(SAVED)
                doc, problem = rebuild_saved(saved, self.env, NOW)
                self.assertEqual(doc, {**SAVED, "stale": True})
                self.assertEqual(problem, self.config_error())
                self.assertTrue(problem.startswith(str(config_path(self.env))))
                self.assertEqual(saved, SAVED)   # a copy: the caller's document is left alone

    def test_stale_even_when_saved_otherwise(self):
        doc, _ = rebuild_saved({**DOC, "stale": False}, self.env, NOW)
        self.assertIs(doc["stale"], True)

    def test_a_view_that_cannot_be_rebuilt_is_null(self):
        broken = copy.deepcopy(SAVED)
        broken["providers"]["claude"]["windows"][0]["used_percent"] = math.inf
        write_state_json(state_json_path(self.env), broken)
        with self.assertLogs("tokenoia.state_doc", "WARNING") as logs:
            doc, problem = load_saved_document(self.env, NOW)
        self.assertEqual((doc["view"], doc["stale"], problem), (None, True, None))
        self.assertEqual(logs.output, ["WARNING:tokenoia.state_doc:The view can't be built (OverflowError)"])

    def test_unreadable_or_malformed_file_is_the_callers(self):
        for text in ("", "{", "[1, 2]", '"text"', "null"):
            with self.subTest(text=text):
                self.write_state(text)
                with self.assertRaises(ValueError):
                    load_saved_document(self.env, NOW)
        state_json_path(self.env).write_bytes(b'{"version": 1, "role": "\xff"}')
        with self.assertRaises(ValueError):   # UnicodeDecodeError
            load_saved_document(self.env, NOW)
        state_json_path(self.env).unlink()
        state_json_path(self.env).mkdir()
        with self.assertRaises(OSError):
            load_saved_document(self.env, NOW)

    def test_same_as_status_json(self):
        write_state_json(state_json_path(self.env), SAVED)
        self.assert_same_as_status_json()

    def test_same_as_status_json_from_the_database(self):
        self.fill_db()
        self.assert_same_as_status_json()

    def assert_same_as_status_json(self):
        """The dashboard's saved data is what `tokenoia status --json` prints with the service down, byte for byte."""
        for config in ("", "thresholds = [90]\n", "[[[ not toml"):
            with self.subTest(config=config):
                self.write_config(config)
                out, err = io.StringIO(), io.StringIO()
                code = main(["status", "--json"], clock=FakeClock(NOW), env=self.env, out=out, err=err,
                            bus_call=raise_connection_error)
                doc, problem = load_saved_document(self.env, NOW)
                self.assertEqual((code, out.getvalue()), (0, json.dumps(doc, ensure_ascii=False) + "\n"))
                self.assertEqual(err.getvalue(), f"{problem}\n" if problem else "")


if __name__ == "__main__":
    unittest.main()
