"""The dashboard's state machine, driven by a fake link and fake timers; in two tests with the real saved state, as
app.run_app wires it."""
import json
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tokenoia.dashboard.model import (NO_ANSWER_IN_TIME, NO_VIEW, NOT_JSON, NOT_RUNNING, STILL_STARTING, CallError,
                                      DashboardModel)
from tokenoia.model import HEALTH_OK, Offer, Provider, ProviderSnapshot, Window, WindowKind
from tokenoia.paths import db_path
from tokenoia.saved_state import load_saved_document
from tokenoia.store import Store
from tokenoia.timeutil import to_iso

NOW_MS = 1_800_000_000_000
SAVED = {"version": 1, "view": {"providers": [{"id": "claude", "name": "Claude"}]}, "stale": True}
UNKNOWN_METHOD = CallError("starting", "org.freedesktop.DBus.Error.UnknownMethod")
NO_OWNER = CallError("gone", "org.freedesktop.DBus.Error.NameHasNoOwner")
NO_REPLY = CallError("gone", "org.freedesktop.DBus.Error.NoReply")
TIMEOUT = CallError("timeout", "timeout")
DENIED = CallError("other", "org.freedesktop.DBus.Error.AccessDenied")


def document(n: int, providers=(("claude", "Claude"), ("codex", "Codex"))) -> str:
    """A document's JSON text, told apart by n."""
    return json.dumps({"version": 1, "n": n, "view": {"providers": [{"id": i, "name": name} for i, name in providers]}})


class FakeLink:
    def __init__(self):
        self.owner = False
        self.snapshots = []   # the on_done of each GetSnapshot not answered yet, oldest first
        self.refreshes = []   # (provider, on_done) of each Refresh not answered yet

    def has_owner(self):
        return self.owner

    def get_snapshot(self, on_done):
        self.snapshots.append(on_done)

    def refresh(self, provider, on_done):
        self.refreshes.append((provider, on_done))

    def answer(self, text=None, error=None, index=0):
        self.snapshots.pop(index)(text, error)

    def answer_refresh(self, provider, answer=None, error=None):
        [i] = [i for i, (p, _) in enumerate(self.refreshes) if p == provider]
        self.refreshes.pop(i)[1](answer, error)


class FakeTimers:
    def __init__(self):
        self.armed = {}   # name: (seconds, callback)

    def start(self, name, seconds, callback):
        self.armed[name] = (seconds, callback)

    def stop(self, name):
        self.armed.pop(name, None)

    def seconds(self, name):
        return self.armed[name][0]

    def fire(self, name):
        self.armed.pop(name)[1]()


class ModelTest(unittest.TestCase):
    def setUp(self):
        self.link = FakeLink()
        self.timers = FakeTimers()
        self.saved = (SAVED, None)
        self.saved_reads = 0
        self.now_ms = NOW_MS
        self.events = []
        self.model = self.make(self.link)

    def make(self, link):
        return DashboardModel(link, self.timers, self.load_saved, lambda: self.now_ms,
                              lambda: self.events.append("doc"), lambda: self.events.append("status"))

    def load_saved(self):
        self.saved_reads += 1
        if isinstance(self.saved, Exception):
            raise self.saved
        return self.saved

    def up(self, n=1):
        """Primed with document n from a service that owns its name."""
        self.link.owner = True
        self.model.prime(document(n), None)
        self.assertEqual(self.model.service_state, "up")
        self.events.clear()

    def assert_saved(self):
        self.assertEqual(self.model.doc_json, json.dumps(SAVED))
        self.assertFalse(self.model.from_service)

    def assert_shows(self, n):
        self.assertEqual(self.model.doc_json, document(n))
        self.assertTrue(self.model.from_service)

    # --- prime

    def test_the_fields_before_prime(self):
        m = self.model
        self.assertEqual((m.doc_json, m.from_service, m.service_state, m.loading, m.error_text, m.note, m.holds,
                          m.refreshing), ("", False, "down", True, "", "", [], False))

    def test_prime_with_a_reply_is_up(self):
        self.model.prime(document(1), None)
        self.assert_shows(1)
        self.assertEqual(self.model.service_state, "up")
        self.assertFalse(self.model.loading)
        self.assertEqual(self.model.error_text, "")
        self.assertEqual(self.saved_reads, 0)
        self.assertEqual(self.timers.seconds("poll"), 60)
        self.assertEqual(self.events, ["doc", "status"])

    def test_prime_gone_is_down_with_saved_data(self):
        self.saved = (SAVED, "config.toml: invalid")
        self.model.prime(None, NO_OWNER)
        self.assertEqual(self.model.service_state, "down")
        self.assert_saved()
        self.assertEqual(self.model.error_text, "config.toml: invalid")
        self.assertFalse(self.model.loading)
        self.assertEqual(self.timers.seconds("poll"), 60)

    def test_prime_starting_or_timeout_is_starting_with_saved_data(self):
        for error in (UNKNOWN_METHOD, TIMEOUT):
            with self.subTest(error=error):
                self.setUp()
                self.model.prime(None, error)
                self.assertEqual(self.model.service_state, "starting")
                self.assert_saved()
                self.assertEqual(self.model.error_text, "")
                self.assertFalse(self.model.loading)

    def test_prime_with_another_error_is_down(self):
        self.model.prime(None, DENIED)
        self.assertEqual(self.model.service_state, "down")
        self.assert_saved()

    def test_prime_without_saved_data(self):
        self.saved = (None, None)
        self.model.prime(None, NO_OWNER)
        self.assertEqual(self.model.doc_json, "")
        self.assertFalse(self.model.loading)
        self.assertEqual(self.events, ["status"])   # the document stays ""

    # --- the service's name

    def test_critique_1_the_name_before_the_api(self):
        # The service owns its name before it exports its API: the first answer is UnknownMethod.
        self.model.prime(None, NO_OWNER)
        self.link.owner = True
        self.model.name_appeared()
        self.assertEqual(self.model.service_state, "starting")
        self.assertEqual(self.timers.seconds("retry"), 1)
        self.link.answer(error=UNKNOWN_METHOD)
        self.assertEqual(self.model.service_state, "starting")
        self.assertEqual(self.model.error_text, "")   # no banner while starting
        self.timers.fire("retry")
        self.assertEqual(self.timers.seconds("retry"), 4)   # so that it fires 5 s after the appearance
        self.link.answer(document(1))
        self.assertEqual(self.model.service_state, "up")
        self.assert_shows(1)
        self.assertNotIn("retry", self.timers.armed)

    def test_the_retries_after_the_appearance_stop_at_5_s(self):
        self.link.owner = True
        self.model.prime(None, UNKNOWN_METHOD)
        self.model.name_appeared()
        self.link.answer(error=UNKNOWN_METHOD)
        self.timers.fire("retry")
        self.link.answer(error=UNKNOWN_METHOD)
        self.timers.fire("retry")
        self.assertEqual(len(self.link.snapshots), 1)
        self.assertNotIn("retry", self.timers.armed)   # the poll takes over
        self.link.answer(error=UNKNOWN_METHOD)
        self.assertEqual(self.model.service_state, "starting")

    def test_unknown_method_without_an_owner_is_down(self):
        self.up()
        self.model.poll()
        self.link.owner = False
        self.link.answer(error=UNKNOWN_METHOD)
        self.assertEqual(self.model.service_state, "down")
        self.assert_saved()

    def test_an_appearance_while_up_asks_without_retries(self):
        self.up()
        self.model.name_appeared()
        self.assertEqual(self.model.service_state, "up")
        self.assertEqual(len(self.link.snapshots), 1)
        self.assertNotIn("retry", self.timers.armed)
        self.link.answer(document(2))
        self.assert_shows(2)

    def test_a_vanish_is_down_with_saved_data(self):
        self.up()
        self.model.poll()   # a GetSnapshot in flight
        self.model.refresh()
        self.link.answer_refresh("claude", (True, 0))
        self.timers.start("retry", 5, lambda: self.fail("the retry fired"))
        self.link.owner = False
        self.model.name_vanished()
        self.assertEqual(self.model.service_state, "down")
        self.assertFalse(self.model.refreshing)
        self.assertNotIn("retry", self.timers.armed)
        self.assertNotIn("refreshing", self.timers.armed)
        self.assert_saved()
        self.link.answer(document(2))   # from the owner that left
        self.assertEqual(self.model.service_state, "down")
        self.assert_saved()

    def test_snapshot_changed_while_down_is_up_and_drops_an_older_reply(self):
        self.model.prime(None, NO_OWNER)
        self.link.owner = True
        self.model.name_appeared()   # GetSnapshot in flight
        self.model.snapshot_changed(document(2))
        self.assertEqual(self.model.service_state, "up")
        self.assert_shows(2)
        self.assertNotIn("retry", self.timers.armed)
        self.link.answer(document(1))   # older than the signal
        self.assert_shows(2)

    def test_only_the_latest_round_counts(self):
        self.up()
        self.model.poll()
        self.model.poll()
        self.link.answer(document(3), index=1)
        self.link.answer(document(2))   # the first poll's, answered last
        self.assert_shows(3)

    # --- failed answers

    def test_a_timeout_keeps_the_state_and_sets_the_error(self):
        self.up()
        self.model.poll()
        self.link.answer(error=TIMEOUT)
        self.assertEqual(self.model.service_state, "up")
        self.assertEqual(self.model.error_text, NO_ANSWER_IN_TIME)
        self.assertEqual(NO_ANSWER_IN_TIME, "Tokenoia didn't answer in time.")
        self.assert_shows(1)
        self.assertNotIn("retry", self.timers.armed)

    def test_no_reply_is_down_with_saved_data(self):
        self.up()
        self.model.poll()
        self.link.answer(error=NO_REPLY)
        self.assertEqual(self.model.service_state, "down")
        self.assert_saved()

    def test_not_json_keeps_the_document_and_retries_once(self):
        self.up()
        for text in ("<html>", "[1, 2]", "null", '"text"'):
            with self.subTest(text=text):
                self.model.poll()
                self.link.answer(text)
                self.assertEqual(self.model.error_text, NOT_JSON)
                self.assertEqual(NOT_JSON, "Tokenoia returned something that isn't JSON.")
                self.assertEqual(self.model.service_state, "up")
                self.assert_shows(1)
        self.assertEqual(self.timers.seconds("retry"), 5)
        self.timers.fire("retry")
        self.assertEqual(len(self.link.snapshots), 1)
        self.link.answer("<html>")
        self.assertNotIn("retry", self.timers.armed)   # once, until a good document
        self.model.poll()
        self.link.answer(document(2))
        self.assertEqual(self.model.error_text, "")
        self.model.poll()
        self.link.answer("<html>")
        self.assertEqual(self.timers.seconds("retry"), 5)   # the budget is back

    def test_a_null_view_keeps_the_last_good_document_and_retries_once(self):
        self.model.prime(None, NO_OWNER)
        self.link.owner = True
        self.model.name_appeared()
        self.link.answer(json.dumps({"version": 1, "view": None}))
        self.assertEqual(self.model.error_text, NO_VIEW)
        self.assertEqual(NO_VIEW, "Tokenoia couldn't build its view. Its log says why: journalctl --user -u tokenoia")
        self.assertEqual(self.model.service_state, "up")
        self.assert_saved()
        self.assertEqual(self.timers.seconds("retry"), 5)
        self.timers.fire("retry")
        self.link.answer(json.dumps({"version": 1}))   # no view at all
        self.assertEqual(self.model.error_text, NO_VIEW)
        self.assertNotIn("retry", self.timers.armed)

    def test_another_error_sets_the_error_and_retries_once(self):
        self.up()
        self.model.poll()
        self.link.answer(error=DENIED)
        self.assertEqual(self.model.error_text, "Tokenoia didn't answer: org.freedesktop.DBus.Error.AccessDenied")
        self.assertEqual(self.model.service_state, "up")
        self.assert_shows(1)
        self.assertEqual(self.timers.seconds("retry"), 5)
        self.timers.fire("retry")
        self.link.answer(error=DENIED)
        self.assertNotIn("retry", self.timers.armed)
        self.model.poll()
        self.link.answer(document(2))
        self.assertEqual(self.model.error_text, "")

    def test_the_error_retry_asks_only_with_an_owner(self):
        self.up()
        self.model.poll()
        self.link.answer(error=DENIED)
        self.link.owner = False
        self.timers.fire("retry")
        self.assertEqual(self.link.snapshots, [])

    # --- the poll

    def test_the_poll_asks_with_an_owner(self):
        self.up()
        self.timers.fire("poll")
        self.assertEqual(self.timers.seconds("poll"), 60)
        self.assertEqual(len(self.link.snapshots), 1)
        self.link.answer(document(2))
        self.assert_shows(2)
        self.assertEqual(self.saved_reads, 0)

    def test_the_poll_reads_saved_data_without_an_owner(self):
        self.model.prime(None, NO_OWNER)
        self.saved = ({**SAVED, "n": 2}, None)
        self.timers.fire("poll")
        self.assertEqual(self.timers.seconds("poll"), 60)
        self.assertEqual(self.link.snapshots, [])
        self.assertEqual(self.saved_reads, 2)
        self.assertEqual(json.loads(self.model.doc_json)["n"], 2)

    def down_with_saved_state(self, fill, now):
        """A model wired to the real saved state, as app.run_app does it, of a home whose database fill(store) filled
        and that has no state.json; primed with the service down."""
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        env = {"HOME": str(folder), "XDG_CONFIG_HOME": str(folder / "config"), "XDG_STATE_HOME": str(folder / "state"),
               "XDG_RUNTIME_DIR": str(folder / "run")}
        with closing(Store(db_path(env))) as store:
            fill(store)
        model = DashboardModel(None, self.timers, lambda: load_saved_document(env, now), lambda: self.now_ms,
                               lambda: self.events.append("doc"), lambda: self.events.append("status"))
        model.prime(None, CallError("gone", "no session bus"))
        self.assertEqual((model.service_state, model.from_service, model.error_text), ("down", False, ""))
        return model

    def test_the_saved_state_comes_from_the_database(self):
        # After a reboot, the runtime folder that held state.json is empty; the database in the state folder still has
        # the readings and offers.
        now = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
        read_at = now - timedelta(minutes=25)
        weekly = Window("codex:10080", WindowKind.WEEKLY, "Weekly", 47.0, now + timedelta(days=3), 10080, True)
        def fill(store):
            store.add_snapshot(ProviderSnapshot(Provider.CODEX, read_at, read_at, None, "plus", (weekly,), None, None,
                                                {}, HEALTH_OK, "app-server"))
            store.add_offer(Offer("a1b2c3d4", Provider.CLAUDE, "Free full reset", now + timedelta(days=12), None,
                                  False, now - timedelta(hours=3), "m1"))
        doc = json.loads(self.down_with_saved_state(fill, now).doc_json)
        self.assertEqual((doc["stale"], doc["generated_at"]), (True, to_iso(read_at)))
        self.assertEqual(doc["providers"]["codex"]["windows"][0]["used_percent"], 47.0)
        self.assertEqual([o["title"] for o in doc["offers"]], ["Free full reset"])

    def test_a_database_with_nothing_to_show_is_no_saved_data(self):
        # A fresh install, whose database was made before the service's first read: the view says there is no saved
        # data, rather than "Updated <1 min ago" over two cards waiting for their first reading.
        model = self.down_with_saved_state(lambda store: None, datetime(2026, 11, 28, 10, 0, tzinfo=UTC))
        self.assertEqual((model.doc_json, model.loading), ("", False))

    def test_saved_data_that_cant_be_read_keeps_the_document(self):
        self.up()
        self.saved = PermissionError("/home/someone/.local/state/tokenoia/run/state.json")
        self.link.owner = False
        with self.assertLogs("tokenoia.dashboard.model", "WARNING") as logs:
            self.model.name_vanished()
        self.assertEqual(logs.output, ["WARNING:tokenoia.dashboard.model:The saved state can't be read "
                                       "(PermissionError)"])
        self.assertEqual(self.model.doc_json, document(1))
        self.assertFalse(self.model.from_service)
        self.assertEqual(self.model.service_state, "down")

    # --- refresh

    def test_refresh_asks_for_every_provider(self):
        self.up()
        self.model.refresh()
        self.assertEqual([p for p, _ in self.link.refreshes], ["claude", "codex"])
        self.assertEqual(self.link.snapshots, [])   # no error showing, so no new round

    def test_refresh_replies(self):
        self.up()
        self.model.refresh()
        self.link.answer_refresh("claude", (True, 0))
        self.assertTrue(self.model.refreshing)
        self.assertEqual(self.timers.seconds("refreshing"), 30)
        self.link.answer_refresh("codex", (False, 40))
        self.assertEqual(self.model.holds, [{"provider": "codex", "name": "Codex", "untilMs": NOW_MS + 40_000}])
        self.timers.fire("refreshing")   # the 30 s cap
        self.assertFalse(self.model.refreshing)

    def test_the_next_document_ends_refreshing(self):
        self.up()
        self.model.refresh()
        self.link.answer_refresh("claude", (True, 0))
        self.model.snapshot_changed(document(2))
        self.assertFalse(self.model.refreshing)
        self.assertNotIn("refreshing", self.timers.armed)

    def test_refresh_switched_off_does_nothing(self):
        self.up()
        self.model.refresh()
        self.events.clear()
        self.link.answer_refresh("claude", (False, 0))
        self.assertEqual((self.model.holds, self.model.refreshing, self.events), ([], False, []))
        self.assertNotIn("refreshing", self.timers.armed)

    def test_holds_are_replaced_dropped_and_pruned(self):
        self.up()
        self.model.refresh()
        self.link.answer_refresh("claude", (False, 40))
        self.link.answer_refresh("codex", (False, 600))
        self.now_ms += 10_000
        self.model.refresh()
        self.link.answer_refresh("claude", (False, 30))   # replaces its own hold
        self.assertEqual(self.model.holds, [{"provider": "codex", "name": "Codex", "untilMs": NOW_MS + 600_000},
                                            {"provider": "claude", "name": "Claude", "untilMs": NOW_MS + 40_000}])
        self.link.answer_refresh("codex", (True, 0))   # accepted after all
        self.assertEqual([h["provider"] for h in self.model.holds], ["claude"])
        self.now_ms += 31_000
        self.model.refresh()   # the claude hold has expired
        self.assertEqual(self.model.holds, [])

    def test_refresh_while_down_shows_the_note_and_reads_saved_data(self):
        self.model.prime(None, NO_OWNER)
        self.model.refresh()
        self.assertEqual(self.model.note, NOT_RUNNING)
        self.assertEqual(NOT_RUNNING, "Tokenoia isn't running.")
        self.assertEqual(self.timers.seconds("note"), 10)
        self.assertEqual(self.saved_reads, 2)
        self.assertEqual((self.link.refreshes, self.link.snapshots), ([], []))
        self.timers.fire("note")
        self.assertEqual(self.model.note, "")

    def test_refresh_while_an_error_shows_starts_a_new_round(self):
        self.up()
        self.model.poll()
        self.link.answer(error=TIMEOUT)
        self.model.poll()   # still in flight when Refresh is pressed
        self.model.refresh()
        self.assertEqual(len(self.link.snapshots), 2)
        self.assertEqual(len(self.link.refreshes), 2)
        self.link.answer(document(3), index=1)
        self.assertEqual(self.model.error_text, "")
        self.link.answer(document(2))   # the older round
        self.assert_shows(3)

    def test_refresh_errors(self):
        cases = ((UNKNOWN_METHOD, STILL_STARTING), (TIMEOUT, NO_ANSWER_IN_TIME),
                 (DENIED, "Refresh failed: org.freedesktop.DBus.Error.AccessDenied"))
        for error, note in cases:
            with self.subTest(error=error):
                self.setUp()
                self.up()
                self.model.refresh()
                self.link.answer_refresh("claude", error=error)
                self.assertEqual(self.model.note, note)
                self.assertEqual(self.timers.seconds("note"), 10)
                self.assertEqual(self.model.service_state, "up")
        self.assertEqual(STILL_STARTING, "Tokenoia is still starting.")

    def test_refresh_gone_is_the_note_and_the_vanish(self):
        self.up()
        self.model.refresh()
        self.link.answer_refresh("claude", (True, 0))
        self.link.owner = False
        self.link.answer_refresh("codex", error=NO_OWNER)
        self.assertEqual(self.model.note, NOT_RUNNING)
        self.assertEqual(self.model.service_state, "down")
        self.assertFalse(self.model.refreshing)
        self.assert_saved()
        self.assertEqual(self.saved_reads, 1)

    # --- without a bus

    def test_without_a_link_only_saved_data_shows(self):
        model = self.make(None)
        model.prime(None, None)
        self.assertEqual(model.service_state, "down")
        self.assertEqual(model.doc_json, json.dumps(SAVED))
        model.refresh()
        self.assertEqual(model.note, NOT_RUNNING)
        self.timers.fire("poll")
        self.assertEqual(self.saved_reads, 3)

    # --- what QML hears

    def test_one_notice_per_event_and_only_for_a_change(self):
        self.up()
        self.model.snapshot_changed(document(1))   # the same document
        self.assertEqual(self.events, [])
        self.model.snapshot_changed(document(2))
        self.assertEqual(self.events, ["doc"])
        self.events.clear()
        self.model.refresh()
        self.link.answer_refresh("claude", (False, 40))
        self.assertEqual(self.events, ["status"])   # a status change doesn't touch the document
        self.events.clear()
        self.model.name_vanished()
        self.assertEqual(self.events, ["doc", "status"])

    def test_an_answer_inside_an_event_is_reported_once(self):
        # A link that answers at once, inside the call: the outer event reports both changes, once.
        class EagerLink(FakeLink):
            def get_snapshot(self, on_done):
                on_done(document(5), None)

        link = EagerLink()
        link.owner = True
        model = self.make(link)
        model.prime(None, UNKNOWN_METHOD)
        self.events.clear()
        model.name_appeared()
        self.assertEqual(model.service_state, "up")
        self.assertEqual(model.doc_json, document(5))
        self.assertEqual(self.events, ["doc", "status"])
        self.assertNotIn("retry", self.timers.armed)


if __name__ == "__main__":
    unittest.main()
