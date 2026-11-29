import json
import math
import os
import stat
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tokenoia.model import HEALTH_OK, Credit, Health, Offer, Provider, ProviderSnapshot, Window, WindowKind
from tokenoia.state_doc import build_state, write_state_json
from tokenoia.timeutil import parse_iso
from tokenoia.view import build_view

T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
EXP = datetime(2026, 12, 10, 22, 0, tzinfo=UTC)
S_CLAUDE = ProviderSnapshot(
    Provider.CLAUDE, T0 - timedelta(minutes=2), T0 - timedelta(minutes=3), "acct-hash", "max",
    (Window("session", WindowKind.FIVE_HOUR, "5-hour", 34.0, T0 + timedelta(hours=2), 300, True),),
    None, None, {}, HEALTH_OK, "usage_report")
CR1 = Credit("cr-1", "Reset", None, T0 - timedelta(days=1), T0 + timedelta(days=5), "available", "rate_limit")
CR2 = Credit("cr-2", None, "Granted for an outage", T0, None, "available", "rate_limit")
S_CODEX = ProviderSnapshot(
    Provider.CODEX, T0 - timedelta(minutes=1), T0 - timedelta(minutes=1), "acct-hash", "plus",
    (Window("codex:10080", WindowKind.WEEKLY, "Weekly", 47.0, T0 + timedelta(days=3), 10080, True),),
    (CR1,), 1, {"x": 1}, HEALTH_OK, "app-server")
OFFER = Offer("a1b2c3d4", Provider.CLAUDE, "Free full reset", EXP, "https://clau.de/reset", False, T0, "m1")
WARNING = {"code": "old-claude-copy", "message": "An old copy of Claude Code is first on PATH."}


class StateDocTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "state.json"

    def test_doc_shape(self):
        doc = build_state({Provider.CLAUDE: S_CLAUDE, Provider.CODEX: None}, [], [OFFER], [], "primary", T0)
        self.assertEqual((doc["version"], doc["providers"]["codex"]), (1, None))
        self.assertEqual(set(doc["providers"]["claude"]["windows"][0]), {"key", "kind", "label", "used_percent", "resets_at", "duration_minutes", "is_headline"})
        self.assertNotIn("account", json.dumps(doc))

    def test_stored_credits_listed(self):
        doc = build_state({Provider.CLAUDE: None, Provider.CODEX: replace(S_CODEX, credits=None, credits_available=2)}, [CR1, CR2], [], [], "primary", T0)
        codex = doc["providers"]["codex"]
        self.assertEqual(([c["id"] for c in codex["credits"]], codex["credits_available"]), (["cr-1", "cr-2"], 2))

    def test_whole_document(self):
        doc = build_state({Provider.CLAUDE: S_CLAUDE, Provider.CODEX: S_CODEX}, [CR2], [OFFER], [WARNING], "secondary",
                          T0)
        doc.pop("view")   # build_view has its own tests
        self.assertEqual(doc, {
            "version": 1, "generated_at": "2026-11-28T10:00:00Z", "role": "secondary",
            "providers": {
                "claude": {"health": {"ok": True, "code": "ok", "message": "", "retry_at": None, "since": None},
                           "plan": "max", "source": "usage_report", "taken_at": "2026-11-28T09:58:00Z",
                           "data_as_of": "2026-11-28T09:57:00Z",
                           "windows": [{"key": "session", "kind": "5h", "label": "5-hour", "used_percent": 34.0,
                                        "resets_at": "2026-11-28T12:00:00Z", "duration_minutes": 300,
                                        "is_headline": True}],
                           "credits_available": None, "credits": None, "extra": {}, "last_good": None},
                "codex": {"health": {"ok": True, "code": "ok", "message": "", "retry_at": None, "since": None},
                          "plan": "plus", "source": "app-server", "taken_at": "2026-11-28T09:59:00Z",
                          "data_as_of": "2026-11-28T09:59:00Z",
                          "windows": [{"key": "codex:10080", "kind": "weekly", "label": "Weekly",
                                       "used_percent": 47.0, "resets_at": "2026-12-01T10:00:00Z",
                                       "duration_minutes": 10080, "is_headline": True}],
                          "credits_available": 1,
                          # The stored list, not the snapshot's own (CR1).
                          "credits": [{"id": "cr-2", "title": None, "description": "Granted for an outage",
                                       "granted_at": "2026-11-28T10:00:00Z", "expires_at": None,
                                       "status": "available", "reset_type": "rate_limit"}],
                          "extra": {"x": 1}, "last_good": None}},
            "offers": [{"id": "a1b2c3d4", "provider": "claude", "title": "Free full reset",
                        "expires_at": "2026-12-10T22:00:00Z", "link": "https://clau.de/reset", "used": False}],
            "warnings": [WARNING]})
        json.dumps(doc)   # JSON-ready throughout

    def test_last_good_only_for_errored_provider(self):
        bad = replace(S_CLAUDE, windows=(), health=Health(False, "http-error", "Claude is unreachable"))
        doc = build_state({Provider.CLAUDE: bad, Provider.CODEX: S_CODEX}, [], [], [], "primary", T0,
                          last_good={Provider.CLAUDE: S_CLAUDE, Provider.CODEX: S_CODEX})
        last = doc["providers"]["claude"]["last_good"]
        self.assertEqual(last["windows"][0]["key"], "session")
        self.assertEqual(set(last), {"taken_at", "data_as_of", "windows"})
        self.assertEqual(last["taken_at"], "2026-11-28T09:58:00Z")
        self.assertIsNone(doc["providers"]["codex"]["last_good"])   # healthy: none, even when one is passed
        doc = build_state({Provider.CLAUDE: bad}, [], [], [], "primary", T0, last_good={Provider.CLAUDE: None})
        self.assertIsNone(doc["providers"]["claude"]["last_good"])

    def test_view_included(self):
        doc = build_state({Provider.CLAUDE: S_CLAUDE, Provider.CODEX: S_CODEX}, [], [], [], "primary", T0)
        self.assertEqual(doc["view"]["providers"][0]["id"], "claude")

    def test_view_sample_fixture_is_current(self):
        fixtures = Path(__file__).parent / "fixtures"
        doc = json.loads((fixtures / "state_doc.json").read_text(encoding="utf-8"))
        sample = json.loads((fixtures / "view_sample.json").read_text(encoding="utf-8"))
        self.assertEqual(build_view(doc, (80, 95), parse_iso(doc["generated_at"]), UTC), sample)

    def test_view_failure_leaves_view_null(self):
        # Python's json reads NaN and Infinity, which the view can't round: the document still goes out, viewless.
        for value, error in ((math.nan, "ValueError"), (math.inf, "OverflowError")):
            with self.subTest(value=value):
                odd = replace(S_CLAUDE, windows=(replace(S_CLAUDE.windows[0], used_percent=value),))
                with self.assertLogs("tokenoia.state_doc", "WARNING") as logs:
                    doc = build_state({Provider.CLAUDE: odd, Provider.CODEX: S_CODEX}, [], [OFFER], [], "primary", T0)
                self.assertIsNone(doc["view"])
                self.assertEqual(doc["providers"]["codex"]["windows"][0]["used_percent"], 47.0)
                self.assertEqual(doc["offers"][0]["id"], "a1b2c3d4")
                self.assertEqual(logs.output, [f"WARNING:tokenoia.state_doc:The view can't be built ({error})"])

    def test_missing_provider_is_null(self):
        doc = build_state({}, [CR1], [], [], "primary", T0)
        self.assertEqual(doc["providers"], {"claude": None, "codex": None})

    def test_switched_off_provider_left_out(self):
        doc = build_state({Provider.CLAUDE: S_CLAUDE, Provider.CODEX: S_CODEX}, [CR1], [], [], "primary", T0,
                          providers=[Provider.CLAUDE])
        self.assertEqual(list(doc["providers"]), ["claude"])
        doc = build_state({}, [], [], [], "primary", T0, providers=[Provider.CODEX])
        self.assertEqual(doc["providers"], {"codex": None})
        self.assertEqual(build_state({}, [], [], [], "primary", T0, providers=())["providers"], {})

    def test_write_state_json_atomic(self):
        write_state_json(self.path, {"version": 1}); self.assertEqual(json.loads(self.path.read_text()), {"version": 1})
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])

    def test_write_state_json_private_and_replaces(self):
        write_state_json(self.path, {"version": 1})
        write_state_json(self.path, {"version": 1, "role": "primary"})
        self.assertEqual(json.loads(self.path.read_text()), {"version": 1, "role": "primary"})
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertEqual(os.listdir(self.path.parent), ["state.json"])

    def test_write_state_json_creates_its_folder(self):
        path = self.path.parent / "run" / "tokenoia" / "state.json"
        write_state_json(path, {"version": 1})
        self.assertEqual(json.loads(path.read_text()), {"version": 1})
        self.assertEqual(stat.S_IMODE(os.stat(path.parent).st_mode), 0o700)

    def test_failed_write_leaves_no_temporary_file(self):
        with self.assertRaises(TypeError):
            write_state_json(self.path, {"version": object()})
        self.assertEqual(os.listdir(self.path.parent), [])
