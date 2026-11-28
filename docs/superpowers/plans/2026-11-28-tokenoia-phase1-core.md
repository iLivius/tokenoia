# Tokenoia Phase 1 (Core) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build Tokenoia's always-on service and CLI, useful on its own before any GUI exists:
- reminders for Codex reset credits and Claude offers;
- live Claude and Codex usage, read through the official programs;
- history, reset detection and notifications;
- two-machine roles;
- a D-Bus API.

**Architecture:**
- A Python package (`src/tokenoia`) run by a systemd user unit.
- Pure modules carry the logic and get unit tests: model, parsers, reminders, sentinel, scheduler, shared-folder merge.
- Thin adapters are tested against scripted fake peers and a private session bus: the Gio D-Bus notifier and API, and the child-process clients for `claude` and `codex app-server`.
- asyncio runs on GLib's default main context, so subprocesses, timers and Gio D-Bus share one loop.

**Tech Stack:** Python >= 3.13 and its standard library, PyGObject >= 3.56 (`GLib`, `Gio`) from the system `python3-gi`, `sqlite3`, `tomllib`, `unittest`, `dbus-run-session`, GNU make.

**Spec:** `docs/design/2026-11-27-tokenoia-design.md`.

**Inputs from Phase 0:** the Findings table in `docs/superpowers/plans/2026-11-28-tokenoia-phase0-spike.md`, and the sanitized fixtures it records under `tests/fixtures/claude/` and `tests/fixtures/codex/`.

**Not in this phase:**
- the KDE widget and tray item (Phase 2);
- the dashboard and the wry copy (Phase 3);
- the `.deb`, the announcement feed and the GNOME Shell extension (Phase 4).

**Before you start:**
- Work in the project repository the user chose.
- Tasks 1–6 need nothing from Phase 0: start them now. Task 5 ships the reminder slice. Have it running well before 2026-12-07 22:00 UTC, when the 72 h reminder for the 10 December Claude reset is due.
- Tasks 7–9 need only Phase 0 S4. Use synthetic fixtures until its recording exists, then swap the recording in: its file name and values go into Task 7's `RECORDED` and `REC_*`.
- Tasks 10–11 wait for S1–S3. Tasks 12–16 may run before them; Task 17 waits for Task 11. Until Task 11 exists, Task 15's `test_claude_on_glib_loop` skips itself (a `skipUnless` on the `tokenoia.providers.claude_provider` module).

## Global Constraints

**Runtime and event loop**
- Runtime: the system `/usr/bin/python3` with the standard library and `python3-gi` only. No pip, no venv, no third-party packages. Code targets Python >= 3.13 and PyGObject >= 3.56 (Ubuntu 26.04 ships Python 3.14.4 and PyGObject 3.56.2).
- Event loop: `asyncio.run(main(), loop_factory=lambda: GLibEventLoop(GLib.MainContext.default()))`, with `from gi.events import GLibEventLoop`. Never call `asyncio.set_event_loop_policy`, which is deprecated in 3.14.

**Provider access**
- Never open `~/.claude/.credentials.json` or `~/.codex/auth.json`, read browser cookies, set a fake User-Agent, or make HTTP requests. All provider data comes from the `claude` and `codex` binaries. No telemetry.
- Claude Code floor: `2.1.329`. Codex has no version floor; check the required methods at startup instead.
- Codex method allowlist: `initialize`, `account/read`, `account/rateLimits/read`, `account/rateLimitResetCredit/consume`, `account/usage/read`. Never pass `--startup-sign-out` or `--analytics-default-enabled`, and never set `supportsLunaReserve`.
- Redeem over D-Bus stays disabled unless the config sets `[codex] redeem_enabled = true`. Phase 3 enables it together with the confirmation dialog.

**Child processes and logs**
- Never run two Claude helpers at once.
- Children are never SIGKILLed. During normal operation a helper is stopped only by closing its stdin and waiting. SIGTERM is used only during service shutdown, after closing stdin and waiting (Claude 30 s, Codex 10 s), and by Task 6's `--version` probe after 10 s.
- Never let an asyncio subprocess transport be closed or garbage-collected while its child runs: asyncio would SIGKILL it. Every stop or close awaits `proc.wait()`.
- Children get the service environment minus `RUST_LOG`, `RUST_BACKTRACE`, `DEBUG` and `ANTHROPIC_LOG`.
- Never log raw protocol lines or child stderr. Logs carry only method names, health codes and sanitized messages.

**Cadences**
- Claude: every 10 min (config minimum 5 min, or 15 min in on-demand helper mode). Manual refresh at most once every 2 min (15 min in on-demand mode). On errors, back off by doubling, up to 60 min.
- Codex: every 60 s while active, otherwise every 5 min. A full read with credit details every 30 min, and before a credit reminder when the last full read is more than 5 min old. While Codex needs sign-in, skip rate-limit reads and re-check the account hourly or on Refresh.
- Secondary role: Claude every 30 min, Codex every 5 min.
- Persist the last read attempt per provider, so restarts never cause extra Claude reads.

**Alerts and notifications**
- Thresholds of `80` and `95` % per window, once per window cycle.
- Reminders 72 h, 24 h and 1 h before an expiry. Only the 1 h reminder is CRITICAL.
- Notifications go through `org.freedesktop.Notifications`:
  - app name `Tokenoia`, `desktop-entry` hint `io.github.tokenoia`;
  - a `default` action plus at most 2 buttons;
  - plain text on one line;
  - never a redeem button.

**Names and storage**
- Names:
  - bus name and app id: `io.github.tokenoia`;
  - object path: `/io/github/tokenoia`; interface: `io.github.tokenoia.Service1`;
  - CLI: `tokenoia`;
  - config: `~/.config/tokenoia/config.toml`; state: `~/.local/state/tokenoia/` (`tokenoia.db`);
  - shared file: `tokenoia-shared.json`.
- Storage:
  - no secrets;
  - account identifiers are stored only as `hash_account(raw)` (Task 2), a salted sha256 of a stable account id, never of an email;
  - samples and snapshots are kept 90 days, and thinned to one per hour after 7 days.

**Copy, license, tests**
- Copy: English, facts first (the numbers, the time, what to do). Expiry times (reminders, credit and offer lines) and reset times in event notifications state local time and UTC; status window rows and retry or lockout times may be local only. Day and month names are English regardless of the system locale. Phase 1 copy is plain; the wry voice (spec 7.7.5) arrives with the dashboard.
- License: MIT.
- Tests use `unittest` only. Unit tests never touch real accounts or the real session bus.
- Never name a TestCase helper `run`: it shadows `TestCase.run`, so the class's tests never run.

## Review Focus

These are the failure modes most likely to bite a user, with the tests that cover them:

1. **Laptop suspend/resume, or clock jumps.** After hours asleep, expect one reminder per item (the most urgent), an immediate Codex refresh (Claude only when its cadence is due), and no "early reset" caused by the gap. Tests: Task 3 `test_long_sleep_sends_only_most_urgent`, Task 13 `test_gap_past_resets_at_is_scheduled_not_early`, Task 17 `test_wall_clock_jump_triggers_refresh`.
2. **An editor auto-update deletes a binary folder mid-run.** Expect re-resolution on the next spawn, and no crash. Tests: Task 8 `test_respawn_reresolves_missing_binary`, Task 11 `test_helper_reresolves_missing_binary`.
3. **The CLI and the service write the database at the same time.** Expect no "database is locked" error. Test: Task 2 `test_concurrent_writers_do_not_lock`.
4. **The notification server restarts** (a plasmashell or gnome-shell crash). Expect that send to fail softly, and the same notification to go out on the next tick, recorded once. Tests: Task 4 `test_send_survives_server_error`, Task 5 `test_failed_send_retried_next_tick`.
5. **The shared folder holds a half-synced or corrupt file.** Expect local data to be kept and a retry on the next change. Test: Task 14 `test_corrupt_shared_file_keeps_local`.

---

## File map

| Path | Responsibility |
|---|---|
| `pyproject.toml`, `Makefile`, `LICENSE`, `README.md`, `.gitignore` | Metadata, test and install targets, MIT license, setup notes |
| `src/tokenoia/__init__.py`, `__main__.py` | `__version__ = "0.1.0"`, `APP_ID = "io.github.tokenoia"`; `python3 -m tokenoia` |
| `src/tokenoia/timeutil.py`, `paths.py`, `identity.py` | Clocks and time formatting; XDG paths; hashed machine and account ids |
| `src/tokenoia/model.py` | Dataclasses shared by every module, and snapshot (de)serialisation |
| `src/tokenoia/config.py` | `config.toml`, roles, quiet hours |
| `src/tokenoia/store.py` | SQLite schema, migrations and queries |
| `src/tokenoia/notification.py`, `reminders.py`, `notifier.py` | Notification model; reminder rules; the `org.freedesktop.Notifications` client |
| `src/tokenoia/scheduler.py`, `sentinel.py`, `shared.py` | Cadences and backoff; detection of resets, thresholds, credits and health; shared folder and notification gating |
| `src/tokenoia/state_doc.py`, `dbus_api.py`, `service.py`, `cli.py` | Snapshot document; `io.github.tokenoia.Service1`; wiring and loops; the CLI |
| `src/tokenoia/providers/binaries.py` | Find `claude` and `codex`, read versions, apply the floor |
| `src/tokenoia/providers/codex_parse.py`, `codex_appserver.py`, `codex_provider.py`, `codex_redeem.py` | Codex parsing, JSON-RPC client, reads and health, guarded redeem |
| `src/tokenoia/providers/claude_parse.py`, `claude_helper.py`, `claude_provider.py` | Claude parsing, headless helper process, reads and lockouts |
| `data/tokenoia.service`, `data/io.github.tokenoia.desktop` | systemd user unit, desktop entry |
| `tests/`, `tests/fakes/`, `tests/fixtures/`, `itests/` | Unit tests, scripted fake peers, fixtures, D-Bus integration tests |
| `tests/test_fixtures_sanitized.py` | Fails `make test` when a fixture holds personal data (emails, tokens, real UUIDs, home paths) |
| `itests/test_glib_loop.py` | Runs both providers against their fakes on the GLib event loop |

---

### Task 1: Project skeleton, time utilities and paths

**Files:**
- Create: `pyproject.toml`, `Makefile`, `LICENSE`, `README.md`, `.gitignore`, `.github/workflows/ci.yml`, `src/tokenoia/__init__.py`, `src/tokenoia/__main__.py`, `src/tokenoia/timeutil.py`, `src/tokenoia/paths.py`, `tests/__init__.py`, `itests/__init__.py`
- Test: `tests/test_timeutil.py`, `tests/test_paths.py`, `tests/test_fixtures_sanitized.py`, `itests/test_environment.py`

**Interfaces:**
- Produces, in `timeutil`:
  - `Clock`, a Protocol with `now() -> datetime` (aware, UTC); `SystemClock()`; `FakeClock(start: datetime)` with `advance(delta: timedelta) -> None`;
  - `parse_iso(s: str) -> datetime`, `from_epoch(seconds: float) -> datetime`, `to_iso(dt: datetime) -> str` (UTC, `Z` suffix, whole seconds);
  - `format_local(dt: datetime, tz: tzinfo | None = None) -> str`, `format_utc(dt: datetime) -> str`, `format_countdown(delta: timedelta) -> str`.
- Produces, in `paths`, each taking `env: Mapping[str, str] = os.environ`: `config_dir`, `config_path`, `state_dir`, `runtime_dir`, `db_path`, `state_json_path`, `claude_probe_dir`.

- [ ] **Step 1: Write the failing tests**

```python
class TimeutilTest(unittest.TestCase):
    def test_parse_iso_variants(self):
        self.assertEqual(parse_iso("2026-12-10T22:00Z"), datetime(2026, 12, 10, 22, 0, tzinfo=UTC))
        self.assertEqual(parse_iso("2026-12-10T23:00:00.250000+01:00"), datetime(2026, 12, 10, 22, 0, 0, 250000, tzinfo=UTC))
    def test_epoch_and_iso(self):
        self.assertEqual(from_epoch(1796940000), datetime(2026, 12, 10, 22, 0, tzinfo=UTC))
        self.assertEqual(to_iso(datetime(2026, 12, 10, 22, 0, 0, 999, tzinfo=UTC)), "2026-12-10T22:00:00Z")
    def test_formatting(self):
        dt = datetime(2026, 12, 10, 22, 0, tzinfo=UTC)
        self.assertEqual(format_local(dt, ZoneInfo("Europe/Berlin")), "Thu 10 Dec 23:00")
        self.assertEqual(format_utc(dt), "22:00 UTC")
        for delta, text in [(timedelta(days=3), "3 d"), (timedelta(days=2, hours=4, minutes=5), "2 d 4 h"),
                            (timedelta(days=2, hours=15, minutes=30), "2 d 15 h"), (timedelta(hours=1), "1 h"),
                            (timedelta(hours=3, minutes=12), "3 h 12 min"), (timedelta(hours=1, minutes=59, seconds=59), "1 h 59 min"),
                            (timedelta(minutes=45), "45 min"), (timedelta(seconds=30), "<1 min")]:
            self.assertEqual(format_countdown(delta), text)
    def test_fake_clock(self):
        c = FakeClock(datetime(2026, 11, 28, 10, 0, tzinfo=UTC)); c.advance(timedelta(minutes=5))
        self.assertEqual(c.now(), datetime(2026, 11, 28, 10, 5, tzinfo=UTC))

class PathsTest(unittest.TestCase):
    def test_xdg_and_fallbacks(self):
        env = {"HOME": "/home/u", "XDG_STATE_HOME": "/s"}
        run = {**env, "XDG_RUNTIME_DIR": "/run/user/1000"}
        self.assertEqual(state_dir(env), Path("/s/tokenoia"))
        self.assertEqual(config_path(env), Path("/home/u/.config/tokenoia/config.toml"))
        self.assertEqual(db_path(env), Path("/s/tokenoia/tokenoia.db"))
        self.assertEqual(runtime_dir(env), Path("/s/tokenoia/run"))
        self.assertEqual(state_json_path(run), Path("/run/user/1000/tokenoia/state.json"))
        self.assertEqual(claude_probe_dir(env), Path("/s/tokenoia/claude-probe"))

# tests/test_fixtures_sanitized.py: a guard that needs no code; it skips until tests/fixtures/ holds files
FIXTURES = Path(__file__).parent / "fixtures"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}")
UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
PLACEHOLDER_UUID = re.compile(r"0{8}-0{4}-0{4}-0{4}-\d{12}")   # 00000000-0000-0000-0000-000000000001; acc-1 style ids aren't UUIDs

class FixturesSanitizedTest(unittest.TestCase):
    def test_no_personal_data(self):
        files = sorted(p for p in FIXTURES.rglob("*") if p.is_file())
        if not files: self.skipTest("no fixtures yet")
        for p in files:
            text = p.read_text(errors="replace")
            with self.subTest(fixture=str(p.relative_to(FIXTURES))):
                self.assertEqual(set(EMAIL.findall(text)) - {"user@example.com"}, set())
                self.assertEqual(re.findall(r"eyJ|\bsk-|/home/", text), [])
                self.assertEqual([u for u in UUID.findall(text) if not PLACEHOLDER_UUID.fullmatch(u)], [])
```

`itests/test_environment.py` is a second guard: `unittest` exits 5 when it finds no tests, so `make test-integration` needs one from the start. `test_pygobject_and_private_bus` asserts `gi.version_info >= (3, 56, 0)`, imports `GLibEventLoop` from `gi.events`, and gets the session bus with `Gio.bus_get_sync(Gio.BusType.SESSION, None)`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_timeutil tests.test_paths -v`
Expected: ERROR `ModuleNotFoundError: No module named 'tokenoia'`

- [ ] **Step 3: Implement the skeleton, `timeutil` and `paths`**
  - **`pyproject.toml`:** `name = "tokenoia"`, `version = "0.1.0"`, `requires-python = ">=3.13"`, `license = "MIT"`, script `tokenoia = "tokenoia.cli:main"`, no dependencies.
  - **`Makefile`:** `test` runs `PYTHONPATH=src python3 -m unittest discover -s tests -t . -v`; `test-integration` runs `PYTHONPATH=src dbus-run-session -- python3 -m unittest discover -s itests -t . -v`.
  - **`.gitignore`:** `__pycache__/`, `spike/`, `*.db`. Phase 0 may already have created it with `spike/`; keep that line.
  - **`.github/workflows/ci.yml`:** on every push, one job with `runs-on: ubuntu-latest`, `container: ubuntu:26.04` and `DEBIAN_FRONTEND: noninteractive` in its env (so tzdata doesn't prompt). Steps:
    1. `apt-get update && apt-get install -y python3 python3-gi gir1.2-glib-2.0 dbus make tzdata git`;
    2. `actions/checkout` (after step 1, so it clones with git);
    3. `python3 -m compileall -q src tests itests` (the lint step);
    4. `make test`;
    5. `make test-integration`.
  - **`format_local`:** `tz=None` means the system local zone. Day and month names come from fixed English tables, never `strftime`.
  - **Truncation:** dropped units are truncated (floored), never rounded: the fraction of a second in `to_iso`, seconds in `format_local` and `format_utc`, and every unit below the last one shown in `format_countdown`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `make test && make test-integration`
Expected: `make test` PASS (5 tests in `test_timeutil` and `test_paths`; `test_no_personal_data` skips until `tests/fixtures/` holds files, then passes too). `make test-integration` PASS (1 test).

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: project skeleton, time utilities and XDG paths"
```

### Task 2: Domain model, offers store and `tokenoia offers`

**Files:**
- Create: `src/tokenoia/model.py`, `src/tokenoia/identity.py`, `src/tokenoia/store.py`, `src/tokenoia/cli.py`
- Test: `tests/test_identity.py`, `tests/test_store_offers.py`, `tests/test_cli_offers.py`

**Interfaces:**
- Consumes: the Task 1 time utilities and paths.
- Produces, in `model` (all dataclasses frozen):
  - `Provider(StrEnum)`: `CLAUDE = "claude"`, `CODEX = "codex"`, with a property `display` giving `"Claude"` / `"Codex"`.
  - `WindowKind(StrEnum)`: `FIVE_HOUR = "5h"`, `WEEKLY = "weekly"`, `MONTHLY = "monthly"`, `MODEL_WEEKLY = "model-weekly"`, `OTHER = "other"`.
  - `Window(key: str, kind: WindowKind, label: str, used_percent: float, resets_at: datetime | None, duration_minutes: int | None, is_headline: bool = False)`.
  - `Credit(id: str, title: str | None, description: str | None, granted_at: datetime, expires_at: datetime | None, status: str, reset_type: str)`.
  - `Offer(id: str, provider: Provider, title: str, expires_at: datetime, link: str | None, used: bool, updated_at: datetime, machine_id: str, source: str = "user")`.
  - `Health(ok: bool, code: str, message: str, retry_at: datetime | None = None, since: datetime | None = None)`, and the constant `HEALTH_OK = Health(True, "ok", "")`. `since` is when the current problem began; the Service sets it (Task 17).
  - `ProviderSnapshot(provider: Provider, taken_at: datetime, data_as_of: datetime | None, account: str | None, plan: str | None, windows: tuple[Window, ...], credits: tuple[Credit, ...] | None, credits_available: int | None, extra: dict, health: Health, source: str)`. `account` is a `hash_account` value or None. `source` names the route the data came from: `"usage_report"`, `"get_usage"`, `"app-server"`, `"add-on"` or `"none"`.
  - `Event(kind: str, provider: Provider, window_key: str | None, at: datetime, detail: dict, key: str, notify: bool)`.
  - `RedeemAttempt(attempt_id: str, credit_id: str, idempotency_key: str, state: str, outcome: str | None, created_at: datetime, updated_at: datetime)`.
- Produces, in `identity`:
  - `machine_id(path: Path = Path("/etc/machine-id"), fallback: Path | None = None) -> str`: the first 16 hex characters of `sha256(b"tokenoia:" + contents.strip())`. When `path` is missing or empty, `contents` comes from `fallback` (default `state_dir() / "machine-id"`), which is created with `uuid4().hex` when it doesn't exist;
  - `hash_account(raw: str) -> str`: `sha256(b"tokenoia-account:" + raw.encode()).hexdigest()[:16]`. Apply it only to stable account ids, never to emails.
- Produces, in `store`: `Store(path: Path)`. It creates the parent directory, switches on WAL, sets `busy_timeout=5000`, and applies the `MIGRATIONS` list according to `PRAGMA user_version`. Migration 1 creates `offers`, with a `deleted` tombstone column. Methods:
  - `close()`, `add_offer(o: Offer)`, `get_offer(id: str) -> Offer | None`;
  - `list_offers(include_used: bool = False) -> list[Offer]`: excludes deleted offers, sorted by `expires_at`;
  - `mark_offer_used(id: str, at: datetime, machine_id: str) -> bool`;
  - `remove_offer(id: str, at: datetime, machine_id: str) -> bool`: sets `deleted = 1` and `updated_at`.
- Produces, in `cli`: `main(argv: list[str] | None = None, *, clock: Clock = SystemClock(), env: Mapping[str, str] = os.environ, out=sys.stdout, err=sys.stderr) -> int`.

- [ ] **Step 1: Write the failing tests**

```python
T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC); EXP = datetime(2026, 12, 10, 22, 0, tzinfo=UTC)
OFFER = Offer("a1b2c3d4", Provider.CLAUDE, "Free full reset", EXP, "https://clau.de/reset", False, T0, "m1")

class IdentityTest(unittest.TestCase):             # setUp: self.dir = Path(tmpdir)
    def test_machine_id_hashes_contents(self):
        (self.dir / "machine-id").write_text("0123abcd\n")
        self.assertEqual(machine_id(self.dir / "machine-id"), sha256(b"tokenoia:0123abcd").hexdigest()[:16])
    def test_machine_id_fallback_when_missing_or_empty(self):
        fb = self.dir / "state" / "machine-id"; (self.dir / "empty").write_text("")
        first = machine_id(self.dir / "absent", fallback=fb)
        self.assertRegex(fb.read_text(), r"^[0-9a-f]{32}\n?$")
        self.assertEqual(first, sha256(b"tokenoia:" + fb.read_text().strip().encode()).hexdigest()[:16])
        self.assertEqual(machine_id(self.dir / "empty", fallback=fb), first)
    def test_hash_account_is_salted(self):
        self.assertEqual(hash_account("acct-123"), sha256(b"tokenoia-account:acct-123").hexdigest()[:16])

class StoreOffersTest(unittest.TestCase):          # setUp: self.path = Path(tmpdir) / "t.db"; self.store = Store(self.path); tearDown closes it
    def test_roundtrip(self):
        self.store.add_offer(OFFER); self.assertEqual(self.store.list_offers(), [OFFER])
    def test_used_hidden_by_default(self):
        self.store.add_offer(OFFER); self.assertTrue(self.store.mark_offer_used("a1b2c3d4", T0, "m1"))
        self.assertEqual(self.store.list_offers(), []); self.assertTrue(self.store.list_offers(include_used=True)[0].used)
    def test_remove_is_tombstone(self):
        self.store.add_offer(OFFER); self.assertTrue(self.store.remove_offer("a1b2c3d4", T0, "m1"))
        self.assertEqual(self.store.list_offers(include_used=True), [])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT deleted FROM offers").fetchone()[0], 1)
    def test_unknown_id(self):
        self.assertFalse(self.store.mark_offer_used("deadbeef", T0, "m1"))
    def test_concurrent_writers_do_not_lock(self):   # Review Focus 3
        # 2 threads; each opens its own Store(self.path), adds 50 offers with distinct ids, then closes it
        ...  # join both threads; assert neither raised
        self.assertEqual(len(self.store.list_offers()), 100)

class CliOffersTest(unittest.TestCase):            # cli(*argv, **kw) calls main with FakeClock(T0), env HOME/XDG_STATE_HOME = tmpdir and **kw; returns (code, out, err)
    def test_add_prints_id(self):
        code, out, _ = self.cli("offers", "add", "--provider", "claude", "--title", "Free full reset",
                                "--expires", "2026-12-10T22:00Z", "--link", "https://clau.de/reset")
        self.assertEqual(code, 0); self.assertRegex(out, r"^Added offer [0-9a-f]{8}\n$")
    def test_past_expiry_rejected(self):
        code, _, err = self.cli("offers", "add", "--provider", "claude", "--title", "x", "--expires", "2026-11-01T00:00Z")
        self.assertEqual(code, 2); self.assertIn("The expiry must be a future date and time, e.g. 2026-12-10T22:00Z", err)
    def test_list_shows_local_and_utc(self):
        self.cli("offers", "add", "--provider", "claude", "--title", "Free full reset", "--expires", "2026-12-10T22:00Z")
        code, out, _ = self.cli("offers", "list"); self.assertIn("Claude: Free full reset · expires", out); self.assertIn("(22:00 UTC)", out)
    def test_used_unknown(self):
        code, _, err = self.cli("offers", "used", "deadbeef"); self.assertEqual(code, 1); self.assertIn("No offer with id deadbeef", err)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_identity tests.test_store_offers tests.test_cli_offers -v`
Expected: ERROR `ModuleNotFoundError`

- [ ] **Step 3: Implement the model, identity, store and `offers` subcommands**
  - Subcommands with argparse: `offers add|list [--all]|used ID|remove ID`.
  - New ids are `uuid4().hex[:8]`.
  - List line: `[{id}] {provider.display}: {title} · expires {format_local} ({format_utc})`. With `--all`, append ` · used` to used offers.
  - The CLI gets its machine id from `machine_id(fallback=state_dir(env) / "machine-id")`.
  - Exit codes: 0 for success, 1 for an unknown id, 2 for invalid input.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `make test`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: offers store and tokenoia offers command"
```

### Task 3: Credits store, notification log and reminder rules

**Files:**
- Create: `src/tokenoia/notification.py`, `src/tokenoia/reminders.py`
- Modify: `src/tokenoia/store.py` (migration 2: `credits`, `notify_log` with a `shared` column, and `snoozes` with `updated_at` and a `deleted` tombstone column)
- Test: `tests/test_reminders.py`, `tests/test_store_notify.py`

**Interfaces:**
- Consumes: `Offer`, `Credit` and `Provider` (Task 2); `format_local`, `format_utc` and `format_countdown` (Task 1).
- Produces, in `notification`:
  - `Urgency(IntEnum)`: `LOW = 0`, `NORMAL = 1`, `CRITICAL = 2`;
  - `Notification(key: str, title: str, body: str, urgency: Urgency = Urgency.NORMAL, actions: tuple[tuple[str, str], ...] = ())`, frozen.
- Produces, in `reminders`:
  - `REMINDER_OFFSETS = ((timedelta(hours=72), "72h"), (timedelta(hours=24), "24h"), (timedelta(hours=1), "1h"))`;
  - `Reminder(notification: Notification, keys_to_record: tuple[str, ...])`;
  - `due_reminders(credits: Iterable[Credit], offers: Iterable[Offer], now: datetime, is_sent: Callable[[str], bool], tz: tzinfo | None = None) -> list[Reminder]`.
- Produces, in `store`:
  - `sync_credits(credits: Sequence[Credit] | None, seen_at: datetime, complete: bool = True) -> tuple[list[Credit], list[Credit]]`, returning `(new, gone)`;
  - `credits_count() -> int`: every credit ever stored, gone ones included;
  - `list_credits(status: str | None = "available") -> list[Credit]`: sorted by `expires_at`, nulls last; `None` lists every status;
  - `is_sent(key: str) -> bool`, `record_sent(keys: Iterable[str], at: datetime, shared: bool = True) -> None`;
  - `snooze(key: str, until: datetime) -> None`, `due_snoozes(now: datetime) -> list[str]`, `clear_snooze(key: str, at: datetime) -> None`.

**Store rules (pinned)**
- `sync_credits(None, …)` changes nothing and returns `([], [])`: a null detail list means "details unknown" (spec 7.4).
- Given a list, `sync_credits` inserts or updates each credit, and `new` holds the ones never stored before. Stored `available` credits missing from the list get status `gone` and come back in `gone` with that status. `list_credits()` leaves them out, so they get no reminders.
- With `complete=False` (the backend capped the detail list below `availableCount`, spec 7.4), nothing is marked `gone`: a capped list proves nothing about the credits it leaves out.
- `record_sent(..., shared=False)` marks muted keys. They stay on this machine: Task 14 syncs only shared keys.
- `due_snoozes` returns the keys whose `until <= now`, without tombstones. `clear_snooze` writes a tombstone (`deleted = 1`, `updated_at = at`) instead of deleting the row, so Task 14 can sync the clear. `snooze` on a cleared key revives it.

**Reminder rules (pinned)**
- Applies to each available credit that has an `expires_at`, and to each unused offer.
- "Passed" offsets are those where `expires_at - offset <= now < expires_at`.
- Emit only the smallest passed offset, with key `f"{subject}:{id}:{label}"` (`subject` is `credit` or `offer`), unless `is_sent(key)` is true.
- `keys_to_record` holds that key plus the keys of every larger offset.

**Reminder copy (pinned)**
- Credit:
  - title `f"Codex reset credit expires in {format_countdown(expires_at - now)}"`;
  - body `f"{credit.title or 'A reset credit'} expires {local} ({utc}). Redeem it in Codex before then."`.
- Offer:
  - title `f"{offer.provider.display} offer expires in {countdown}"`;
  - body `f"{offer.title} expires {local} ({utc}). Redeem it at {offer.link}."`, or ending `" Redeem it before then."` when the offer has no link.
- Urgency: CRITICAL for the `1h` offset, NORMAL otherwise.
- Actions: `(("snooze-1h", "Snooze 1 h"),)` for the `72h` and `24h` reminders. The CRITICAL `1h` reminder has no actions (`()`): a 1 h snooze of it would end at or after the expiry, so the button would silently cancel the last warning.

- [ ] **Step 1: Write the failing tests**

```python
EXP = datetime(2026, 12, 10, 22, 0, tzinfo=UTC); BERLIN = ZoneInfo("Europe/Berlin"); T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
# offer(exp, used=False) builds Task 2's OFFER with that expiry and used flag
class RemindersTest(unittest.TestCase):
    def test_72h_due_at_threshold(self):
        [r] = due_reminders([], [offer(EXP)], EXP - timedelta(hours=72), lambda k: False, BERLIN)
        self.assertEqual(r.notification.key, "offer:a1b2c3d4:72h")
        self.assertEqual(r.notification.title, "Claude offer expires in 3 d")
        self.assertEqual(r.notification.body, "Free full reset expires Thu 10 Dec 23:00 (22:00 UTC). Redeem it at https://clau.de/reset.")
        self.assertEqual(r.notification.urgency, Urgency.NORMAL)
        self.assertEqual(r.notification.actions, (("snooze-1h", "Snooze 1 h"),))
    def test_long_sleep_sends_only_most_urgent(self):   # Review Focus 1
        [r] = due_reminders([], [offer(EXP)], EXP - timedelta(hours=10), lambda k: False, BERLIN)
        self.assertEqual(r.notification.key, "offer:a1b2c3d4:24h")
        self.assertEqual(set(r.keys_to_record), {"offer:a1b2c3d4:24h", "offer:a1b2c3d4:72h"})
    def test_1h_is_critical(self):
        [r] = due_reminders([], [offer(EXP)], EXP - timedelta(minutes=59), lambda k: False, BERLIN)
        self.assertEqual((r.notification.key, r.notification.urgency, r.notification.title),
                         ("offer:a1b2c3d4:1h", Urgency.CRITICAL, "Claude offer expires in 59 min"))
        self.assertEqual(r.notification.actions, ())   # no Snooze 1 h on the last reminder
    def test_nothing_after_expiry_or_when_used(self):
        self.assertEqual(due_reminders([], [offer(EXP)], EXP, lambda k: False), [])
        self.assertEqual(due_reminders([], [offer(EXP, used=True)], EXP - timedelta(hours=2), lambda k: False), [])
    def test_already_sent_suppressed(self):
        self.assertEqual(due_reminders([], [offer(EXP)], EXP - timedelta(hours=23), lambda k: k.endswith(":24h")), [])
    def test_credit_without_expiry_never_reminds(self):
        c = Credit("cr-9", None, None, EXP, None, "available", "codexRateLimits")
        self.assertEqual(due_reminders([c], [], EXP, lambda k: False), [])
    def test_credit_copy(self):
        exp = datetime(2026, 12, 2, 20, 30, 53, tzinfo=UTC)
        c = Credit("cr-1", "Referral reset", None, EXP - timedelta(days=30), exp, "available", "codexRateLimits")
        [r] = due_reminders([c], [], exp - timedelta(hours=24), lambda k: False, BERLIN)
        self.assertEqual(r.notification.title, "Codex reset credit expires in 1 d")
        self.assertEqual(r.notification.body, "Referral reset expires Wed 02 Dec 21:30 (20:30 UTC). Redeem it in Codex before then.")

c1, c2, c3 = (Credit(i, None, None, T0, exp, "available", "codexRateLimits")
              for i, exp in (("c1", T0 + timedelta(days=3)), ("c2", T0 + timedelta(days=5)), ("c3", None)))

class StoreNotifyTest(unittest.TestCase):          # setUp: self.path = Path(tmpdir) / "t.db"; self.store = Store(self.path)
    def test_sync_credits_new_and_gone(self):
        self.assertEqual(self.store.sync_credits([c1, c2], T0), ([c1, c2], []))
        self.assertEqual(self.store.sync_credits([c1, c3], T0), ([c3], [replace(c2, status="gone")]))
        self.assertEqual([c.id for c in self.store.list_credits()], ["c1", "c3"])  # c3 has expires_at=None, last
        self.assertEqual(self.store.credits_count(), 3)
    def test_sync_none_changes_nothing(self):
        self.store.sync_credits([c1], T0)
        self.assertEqual(self.store.sync_credits(None, T0), ([], [])); self.assertEqual(self.store.list_credits(), [c1])
    def test_gone_credit_gets_no_reminder(self):
        self.store.sync_credits([c1], T0); self.store.sync_credits([], T0 + timedelta(minutes=30))
        self.assertEqual(self.store.list_credits(), []); self.assertEqual([c.status for c in self.store.list_credits(None)], ["gone"])
        self.assertEqual(due_reminders(self.store.list_credits(None), [], c1.expires_at - timedelta(minutes=30), lambda k: False), [])
    def test_capped_list_marks_nothing_gone(self):
        self.store.sync_credits([c1, c2], T0)
        self.assertEqual(self.store.sync_credits([c1], T0, complete=False), ([], [])); self.assertEqual(self.store.list_credits(), [c1, c2])
    def test_notify_log_and_snooze(self):
        with closing(sqlite3.connect(self.path)) as db:
            self.store.record_sent(["k1", "k2"], T0); self.store.record_sent(["k3"], T0, shared=False)
            self.assertEqual([self.store.is_sent(k) for k in ("k1", "k3", "k4")], [True, True, False])
            self.assertEqual(db.execute("SELECT shared FROM notify_log WHERE key = 'k3'").fetchone(), (0,))
            self.store.snooze("k1", T0 + timedelta(hours=1))
            self.assertEqual(self.store.due_snoozes(T0 + timedelta(minutes=59)), [])
            self.assertEqual(self.store.due_snoozes(T0 + timedelta(minutes=61)), ["k1"])
            self.store.clear_snooze("k1", T0 + timedelta(minutes=61)); self.assertEqual(self.store.due_snoozes(T0 + timedelta(hours=2)), [])
            self.assertEqual(db.execute("SELECT deleted FROM snoozes WHERE key = 'k1'").fetchone(), (1,))   # a tombstone, not a deleted row
            self.store.snooze("k1", T0 + timedelta(hours=3)); self.assertEqual(self.store.due_snoozes(T0 + timedelta(hours=3, minutes=1)), ["k1"])
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_reminders tests.test_store_notify -v`
Expected: ERROR `ModuleNotFoundError: No module named 'tokenoia.reminders'`

- [ ] **Step 3: Implement `notification.py`, `reminders.py` and store migration 2**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `make test`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: reminder rules, credits store and notification log"
```

### Task 4: D-Bus notifier

**Files:**
- Create: `src/tokenoia/notifier.py`
- Test: `tests/test_notifier_args.py`, `itests/test_notifier_dbus.py`

**Interfaces:**
- Consumes: `Notification` and `Urgency` (Task 3).
- Produces:
  - `NotifyArgs(app_name: str, replaces_id: int, app_icon: str, summary: str, body: str, actions: list[str], hints: dict[str, tuple[str, object]], expire_timeout: int)`;
  - `notify_args(n: Notification) -> NotifyArgs`;
  - `Notifier`, a Protocol with `send(n: Notification) -> int | None`;
  - `RecordingNotifier`: `sent: list[Notification]`, and `send` returns increasing ids;
  - `DBusNotifier(connection: Gio.DBusConnection, on_action: Callable[[str, str, str | None], None] | None = None)` with `send(n) -> int | None`.

**Pinned values**
- `app_name = "Tokenoia"`, `replaces_id = 0`, `app_icon = "io.github.tokenoia"`, `expire_timeout = -1`.
- Body: replace `\n` and `\r` with spaces, collapse repeated spaces, and escape `&`, `<`, `>`.
- `actions`: `["default", "Open Tokenoia"]`, followed by the flattened pairs from `n.actions`. More than 2 pairs raises `ValueError`.
- `hints`: `{"desktop-entry": ("s", "io.github.tokenoia"), "urgency": ("y", int(n.urgency))}`.

**`DBusNotifier.send`**
- Calls `Notify` with `call_sync` (5000 ms timeout) and remembers which server id belongs to which `n.key`.
- Subscribes once to `ActionInvoked` and `ActivationToken`. It stores the token per id and passes it to `on_action(key, action_id, token)`.
- On `GLib.Error`, logs a warning and returns `None`.

- [ ] **Step 1: Write the failing tests**

```python
class NotifyArgsTest(unittest.TestCase):
    def test_body_flattened_and_escaped(self):
        self.assertEqual(notify_args(Notification("k", "T", "line one\nline <two> & more")).body, "line one line &lt;two&gt; &amp; more")
    def test_actions_and_hints(self):
        a = notify_args(Notification("k", "T", "B", Urgency.CRITICAL, (("snooze-1h", "Snooze 1 h"),)))
        self.assertEqual(a.actions, ["default", "Open Tokenoia", "snooze-1h", "Snooze 1 h"])
        self.assertEqual(a.hints, {"desktop-entry": ("s", "io.github.tokenoia"), "urgency": ("y", 2)})
        self.assertEqual((a.app_name, a.replaces_id, a.expire_timeout), ("Tokenoia", 0, -1))
    def test_more_than_two_buttons_rejected(self):
        with self.assertRaises(ValueError):
            notify_args(Notification("k", "T", "B", actions=(("a", "A"), ("b", "B"), ("c", "C"))))
```

`itests/test_notifier_dbus.py` runs under `dbus-run-session`.
- **The fake server runs in its own thread.** `send()` blocks in `call_sync`, which doesn't iterate the default main context, so a fake served from that context would never answer. The thread pushes its own `GLib.MainContext`, opens its own connection with `Gio.DBusConnection.new_for_address_sync(os.environ["DBUS_SESSION_BUS_ADDRESS"], Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION)`, owns `org.freedesktop.Notifications`, registers the object and runs a `GLib.MainLoop`. setUp waits until it owns the name; tearDown quits its loop and joins the thread.
- The fake's `Notify` records its arguments and returns 42. The test makes it emit signals by scheduling them on the fake's context.
- `DBusNotifier` uses the session bus connection on the main thread. Signals from the fake reach it through a helper `spin_until(predicate, timeout=2.0)`, which iterates the default main context.
- `test_send_and_route_action`: `send()` returns 42. The fake then emits `ActivationToken(42, "tok")` and `ActionInvoked(42, "snooze-1h")`, after which `on_action` has been called with `("k", "snooze-1h", "tok")`.
- `test_send_survives_server_error` (Review Focus 4): the fake's `Notify` returns a D-Bus error once, so `send()` returns `None`; the next `send()` returns 42.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_notifier_args -v && make test-integration`
Expected: ERROR `ModuleNotFoundError: No module named 'tokenoia.notifier'`

- [ ] **Step 3: Implement `notifier.py`**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `make test && make test-integration`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: desktop notifications over D-Bus"
```

### Task 5: Config, service loop, quiet hours and user install (the reminder slice ships)

**Files:**
- Create: `src/tokenoia/config.py`, `src/tokenoia/service.py`, `data/tokenoia.service`, `data/io.github.tokenoia.desktop`
- Modify: `src/tokenoia/cli.py` (add `service`), `Makefile` (`install-user`, `uninstall-user`), `README.md` (install section)
- Test: `tests/test_config.py`, `tests/test_service_reminders.py`, `itests/test_run_service.py`

**Interfaces:**
- Consumes: the store (Tasks 2–3), `due_reminders` (Task 3), `Notifier` and `DBusNotifier` (Task 4), paths and clocks (Task 1).
- Produces, in `config`:
  - `QuietHours(start: time, end: time)`, with `contains(local: datetime) -> bool` (from `start` up to, not including, `end`; the window may wrap past midnight) and `end_after(local: datetime) -> datetime`;
  - `Config`, frozen, with fields and defaults: `role: str = "primary"`, `shared_folder: Path | None = None`, `mute_notifications: bool = False`, `quiet_hours: QuietHours | None = None`, `thresholds: tuple[int, ...] = (80, 95)`, `claude_interval_minutes: int = 10`, `claude_helper_mode: str = "long-lived"`, `claude_binary: Path | None = None`, `claude_config_dir: Path | None = None`, `codex_binary: Path | None = None`, `codex_home: Path | None = None`, `codex_redeem_enabled: bool = False`;
  - `ConfigError(Exception)`, and `load_config(path: Path) -> Config`.
- Produces, in `service`:
  - `Service(config: Config, store: Store, notifier: Notifier, clock: Clock, tz: tzinfo | None = None)`, with `tick() -> list[Notification]` (the notifications sent in this tick), `on_action(key: str, action_id: str, token: str | None) -> None` and `async close() -> None` (a no-op here; Task 17 makes it close the providers);
  - `run_service(env: Mapping[str, str] = os.environ) -> int`.

**Config file keys (pinned).** A missing file means defaults. `~` is expanded. `interval_minutes` is clamped to at least 5. Invalid values raise `ConfigError` with a message that names the key.
- `helper_mode`: Phase 0 S3 decides the default. Write `"long-lived"` now; if S3 picks `"on-demand"`, change the default and `test_defaults_when_missing` together. Any other test that depends on the helper mode passes it explicitly; only `test_defaults_when_missing` reads the default.
- `redeem_enabled`: while it is false, Task 15 refuses redeem over D-Bus. Phase 3 turns it on together with the confirmation dialog.

```toml
role = "primary"                  # or "secondary"
shared_folder = "~/Sync/tokenoia" # optional
mute_notifications = false
quiet_hours = "22:30-07:30"       # optional, local time
thresholds = [80, 95]
[claude]
interval_minutes = 10             # minimum 5
helper_mode = "long-lived"        # or "on-demand"; the default follows Phase 0 S3
binary = ""                       # optional override
config_dir = ""                   # optional CLAUDE_CONFIG_DIR
[codex]
binary = ""                       # optional override
home = ""                         # optional CODEX_HOME
redeem_enabled = false            # redeem over D-Bus; off until Phase 3
```

**`tick()` (pinned).** It returns the notifications sent in this tick.
1. **Snoozes.** For each key from `due_snoozes(now)`, rebuild that reminder from current data, with the current countdown: `due_reminders(store.list_credits(), store.list_offers(), now, lambda k: k != key, tz)`. Deliver it (step 3) only when the result holds a reminder with that key, and call `clear_snooze(key, now)` once it has been sent or muted. Otherwise call `clear_snooze(key, now)` and skip it: its item is missing from `list_credits()` or `list_offers()`, has expired, or a smaller offset of the same item has passed (the rebuild then returns nothing for the key).
2. **Due reminders:** `due_reminders(store.list_credits(), store.list_offers(), now, store.is_sent, tz)`.
3. **Delivery.**
   - With `mute_notifications` on: `record_sent(keys_to_record, now, shared=False)`, and nothing is sent.
   - During quiet hours: NORMAL notifications are held (step 4). CRITICAL ones go out at once.
   - Otherwise call `send()`, and call `record_sent(keys_to_record, now)` only when it returned an id. A `None` stays unrecorded, so the next tick retries it. The retries stop by themselves once a smaller offset of the same item is due or the item has expired, because `due_reminders` no longer returns that key.
4. **Quiet hours.** Held notifications live in a dict keyed by notification key, so they are never duplicated, and they are not recorded. At the first tick at or after `quiet_hours.end_after(...)` (the first tick outside quiet hours), they are rebuilt from current data and dropped if the item is gone, used or expired, or a smaller offset was sent meanwhile. For reminders, the rebuilt set is simply what that tick's steps 1 and 2 return, which already applies these drops and the current countdown; the dict adds nothing on top, so each key goes out once. Task 17 holds event notifications in the same dict.

Role gating arrives in Task 14, and a fresh inventory read before credit reminders in Task 17.

**Actions:** `on_action(key, "snooze-1h", _)` calls `store.snooze(key, now + 1 h)`. `"default"` does nothing in Phase 1.

**`run_service` (pinned)**
- Runs the async main on `GLibEventLoop(GLib.MainContext.default())`. `main()` first installs SIGTERM and SIGINT handlers with `loop.add_signal_handler`. The handler must be a plain function (coroutines are refused): it starts a task that awaits `service.close()` (when the Service exists yet) and then lets `main()` return, so `run_service` returns 0.
- Only then does it connect to the session bus and own `io.github.tokenoia` with `Gio.BusNameOwnerFlags.DO_NOT_QUEUE`, waiting for the answer. If the name is taken, it prints `Tokenoia is already running.` to stderr and returns 1 before loading anything. The name is the readiness signal for systemd (`Type=dbus`) and for `test_sigterm_exits_cleanly`, so it is never owned before the handlers exist.
- Then it loads the config and the store, creates a `DBusNotifier` wired to `Service.on_action`, and calls `tick()` every 60 s.

**Unit file (pinned)**

```ini
[Unit]
Description=Tokenoia usage monitor
PartOf=graphical-session.target
After=graphical-session.target
StartLimitIntervalSec=600
StartLimitBurst=5
[Service]
Type=dbus
BusName=io.github.tokenoia
ExecStart=%h/.local/bin/tokenoia service
Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
Restart=on-failure
RestartSec=30
KillMode=mixed
TimeoutStopSec=90
[Install]
WantedBy=graphical-session.target
```

`KillMode=mixed` sends the stop SIGTERM to the service alone, so it can stop its children itself; systemd SIGKILLs whatever is left once the service has exited, so `close()` must wait for the children. `TimeoutStopSec=90` covers the 30 s Claude and 10 s Codex waits. `RestartSec=30` and the start limit keep a crash loop from causing a Claude read on every start.

**Desktop entry:** `Name=Tokenoia`, `Exec=tokenoia status`, `NoDisplay=true`, `Icon=io.github.tokenoia`. Phase 3 replaces `Exec` with the dashboard.

**`make install-user`**
- Copies `src/tokenoia` to `~/.local/lib/tokenoia/tokenoia`.
- Writes the `~/.local/bin/tokenoia` launcher: shebang `#!/usr/bin/python3 -I`; it inserts the absolute path of `~/.local/lib/tokenoia` into `sys.path`, then calls `tokenoia.cli.main`.
- Installs the unit into `~/.config/systemd/user/` and the desktop entry into `~/.local/share/applications/`.
- Runs `systemctl --user daemon-reload`.

**`make uninstall-user`** reverses all of that and keeps `~/.local/state/tokenoia`.

- [ ] **Step 1: Write the failing tests**

```python
# EXP, BERLIN and offer() as in Task 3. FlakyNotifier: a test-local RecordingNotifier whose first send() returns None and records nothing.
class ConfigTest(unittest.TestCase):              # self.write(text) saves text as self.tmp / "config.toml" and returns that path
    def test_defaults_when_missing(self):
        c = load_config(self.tmp / "none.toml")
        self.assertEqual((c.role, c.thresholds, c.claude_interval_minutes, c.claude_helper_mode, c.codex_redeem_enabled),
                         ("primary", (80, 95), 10, "long-lived", False))   # helper mode: the Phase 0 S3 decision
    def test_interval_clamped(self):
        self.assertEqual(load_config(self.write("[claude]\ninterval_minutes = 2\n")).claude_interval_minutes, 5)
    def test_bad_role(self):
        with self.assertRaisesRegex(ConfigError, 'role must be "primary" or "secondary"'): load_config(self.write('role = "boss"\n'))
    def test_quiet_hours(self):
        q = load_config(self.write('quiet_hours = "22:30-07:30"\n')).quiet_hours
        self.assertTrue(q.contains(datetime(2026, 12, 1, 23, 0, tzinfo=BERLIN))); self.assertFalse(q.contains(datetime(2026, 12, 1, 12, 0, tzinfo=BERLIN)))
        self.assertFalse(q.contains(datetime(2026, 12, 2, 7, 30, tzinfo=BERLIN)))
        self.assertEqual(q.end_after(datetime(2026, 12, 1, 23, 0, tzinfo=BERLIN)), datetime(2026, 12, 2, 7, 30, tzinfo=BERLIN))
    def test_redeem_flag(self):
        self.assertTrue(load_config(self.write("[codex]\nredeem_enabled = true\n")).codex_redeem_enabled)

class ServiceRemindersTest(unittest.TestCase):
    # setUp: self.store = Store(self.path) holding offer(EXP); self.notifier = RecordingNotifier(); self.clock = FakeClock(EXP - timedelta(hours=72)),
    # which is 23:00 Berlin; then self.make(). make(**config) sets self.svc = Service(Config(**config), self.store, self.notifier, self.clock, BERLIN).
    def test_tick_sends_due_reminder_once(self):
        self.assertEqual([n.title for n in self.svc.tick()], ["Claude offer expires in 3 d"]); self.assertEqual(self.svc.tick(), [])
    def test_snooze_resends_after_an_hour(self):
        [n] = self.svc.tick(); self.svc.on_action(n.key, "snooze-1h", None)
        self.clock.advance(timedelta(minutes=59)); self.assertEqual(self.svc.tick(), [])
        self.clock.advance(timedelta(minutes=2)); self.assertEqual([x.title for x in self.svc.tick()], ["Claude offer expires in 2 d 22 h"])
        self.clock.advance(timedelta(minutes=1)); self.assertEqual(self.svc.tick(), [])   # the snooze was cleared
    def test_snooze_superseded_by_smaller_offset(self):
        self.clock.advance(timedelta(hours=48)); [n] = self.svc.tick(); self.assertEqual(n.key, "offer:a1b2c3d4:24h")   # EXP - 24 h
        self.svc.on_action(n.key, "snooze-1h", None); self.clock.advance(timedelta(hours=23, minutes=10))   # EXP - 50 min: the snooze is due, and the 1 h offset has passed
        self.assertEqual([(x.key, x.urgency) for x in self.svc.tick()], [("offer:a1b2c3d4:1h", Urgency.CRITICAL)])   # one reminder, not two
        self.assertEqual(self.store.due_snoozes(self.clock.now()), [])   # the snooze was cleared
    def test_failed_send_retried_next_tick(self):
        self.notifier = FlakyNotifier(); self.make()
        self.assertEqual(self.svc.tick(), []); self.assertFalse(self.store.is_sent("offer:a1b2c3d4:72h"))
        self.clock.advance(timedelta(minutes=1))
        self.assertEqual([n.key for n in self.svc.tick()], ["offer:a1b2c3d4:72h"]); self.assertEqual(self.svc.tick(), [])
        self.assertEqual(len(self.notifier.sent), 1)
    def test_quiet_hours_hold_until_end(self):
        self.make(quiet_hours=QuietHours(time(22, 30), time(7, 30))); sent = []
        for minute in range(512):                                    # every minute from 23:00 to 07:31 Berlin
            sent += [(minute, n.title) for n in self.svc.tick()]; self.clock.advance(timedelta(minutes=1))
        self.assertEqual(sent, [(510, "Claude offer expires in 2 d 15 h")])   # one notification, from the 07:30 tick, with the countdown at 07:30
    def test_quiet_hours_send_critical_at_once(self):
        self.store.add_offer(replace(offer(EXP - timedelta(hours=71, minutes=1)), id="b2"))   # expires 23:59 Berlin
        self.make(quiet_hours=QuietHours(time(22, 30), time(7, 30)))
        self.assertEqual([(n.title, n.urgency) for n in self.svc.tick()], [("Claude offer expires in 59 min", Urgency.CRITICAL)])
    def test_mute_records_without_sending(self):
        self.make(mute_notifications=True)
        self.assertEqual((self.svc.tick(), self.notifier.sent), ([], [])); self.assertTrue(self.store.is_sent("offer:a1b2c3d4:72h"))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT shared FROM notify_log WHERE key = 'offer:a1b2c3d4:72h'").fetchone(), (0,))
```

`itests/test_run_service.py` runs `[sys.executable, "-m", "tokenoia", "service"]` as a child process. The child's env is `os.environ` with `HOME`, `XDG_CONFIG_HOME`, `XDG_STATE_HOME` and `XDG_RUNTIME_DIR` pointing into a temp dir, and `PATH` set to an empty folder in that temp dir, so the child's binary scan (Task 17) finds nothing through PATH; both configured binaries are absolute paths and replace discovery (the scan still reads npm prefixes such as `/usr/local`, which is harmless: mute keeps any old-copy notification from calling `Notify`). Its `config.toml` sets `mute_notifications = true`, and `[claude] binary` and `[codex] binary` to `/bin/false`, so the test never starts a real CLI once Task 17 adds the providers and never calls `Notify`. (On Kubuntu, a `Notify` on the private bus D-Bus-activates `plasma_waitforname` and would block the loop for up to 5 s, past the SIGTERM budget.)
- `test_second_instance_exits`: the test first owns `io.github.tokenoia` on a private connection (closed in tearDown). The child exits 1 within 10 s and prints `Tokenoia is already running.` to stderr.
- `test_sigterm_exits_cleanly`: once `io.github.tokenoia` has an owner (polled with `NameHasOwner` for up to 5 s), the test sends SIGTERM. The child exits 0 within 5 s.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_config tests.test_service_reminders -v; make test-integration`
Expected: ERROR `ModuleNotFoundError: No module named 'tokenoia.config'`, and both `test_run_service` tests FAIL (`service` is not a subcommand yet).

- [ ] **Step 3: Implement `config.py`, `service.py`, the `service` subcommand, the data files and the install targets**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `make test && make test-integration`
Expected: PASS

- [ ] **Step 5: Verify the reminder slice on the real desktop**

```bash
make install-user && systemctl --user enable --now tokenoia.service
tokenoia offers add --provider claude --title "Test reminder" --expires "$(date -u -d '+61 min' +%Y-%m-%dT%H:%M:%SZ)"
```

Expected:
- within 60 s, a normal notification "Claude offer expires in 1 h";
- 1–2 min after adding the offer, a critical one "Claude offer expires in 59 min".

Then remove the test offer with `tokenoia offers remove <id>`. Ask the user whether the 10 December Claude reset is still unredeemed. If it is, add it:

```bash
tokenoia offers add --provider claude --title "Free full reset (granted 10 Nov)" --expires 2026-12-10T22:00Z --link https://clau.de/reset
```

- [ ] **Step 6: Commit**

```bash
git add -A && git commit -m "feat: service loop with reminders, quiet hours and user install"
```

### Task 6: Binary discovery and version floors

**Files:**
- Create: `src/tokenoia/providers/__init__.py`, `src/tokenoia/providers/binaries.py`
- Test: `tests/test_binaries.py`

**Interfaces:**
- Produces:
  - `CLAUDE_FLOOR = (2, 1, 329)`;
  - `FoundBinary(path: Path, version: tuple[int, ...] | None, source: str)`;
  - `parse_version(text: str) -> tuple[int, ...] | None`: the first `\d+\.\d+\.\d+` match;
  - `child_env(env: Mapping[str, str]) -> dict[str, str]`: a copy without `RUST_LOG`, `RUST_BACKTRACE`, `DEBUG` and `ANTHROPIC_LOG`. Every child process gets this env, including the helpers in Tasks 8 and 11;
  - `run_version(path: Path) -> str | None`: runs `[path, "--version"]` with `child_env(os.environ)` and stdin closed, and returns the stripped stdout, or None on a spawn error or a non-zero exit. After 10 s it sends SIGTERM and returns None. It never sends SIGKILL, so it can't use `subprocess.run(timeout=…)`;
  - `cached_run_version(path: Path) -> str | None`: `run_version` results cached by `(path, st_mtime)`; None when the file is gone;
  - `npm_prefixes(home: Path, env: Mapping[str, str]) -> list[Path]`;
  - `find_claude_binaries(home: Path, path_env: str, run_version: Callable[[Path], str | None] = cached_run_version, prefixes: Sequence[Path] | None = None) -> list[FoundBinary]`. `prefixes=None` means `npm_prefixes(home, os.environ)`. An empty list means no copy exists (Task 11 reports `no-binary`); copies without a pick mean `update-claude`;
  - `pick_claude(found: list[FoundBinary], floor: tuple[int, ...] = CLAUDE_FLOOR) -> FoundBinary | None`: the newest at or above the floor;
  - `older_claude_copies(found: list[FoundBinary], floor: tuple[int, ...] = CLAUDE_FLOOR) -> list[FoundBinary]`;
  - `find_codex_binary(home: Path, path_env: str) -> FoundBinary | None`.

**Search rules (pinned)**
- Only copies that can run count. Leftovers that nothing runs (old native versions, superseded or uninstalled extension folders) are skipped, because updating can't clear them. Design 7.3 states the same rule (decisions log, 2026-11-28).
- Claude, de-duplicated by resolved path (the first found wins):
  1. `shutil.which("claude", path=path_env)`, source `"path"`. Take the version from the resolved target's file name when it parses; otherwise use `run_version`.
  2. Only when PATH has no `claude`: the newest executable file in `home/.local/share/claude/versions/`, by the version in its name, source `"native"`.
  3. Per editor folder: the newest `home/<dir>/extensions/anthropic.claude-code-<ver>-linux-x64` folder that holds an executable `resources/native-binary/claude` and whose name is not a key in `home/<dir>/extensions/.obsolete` (a JSON object; a missing or unreadable file counts as empty). The version comes from the folder name. The folders are `(".vscode", "vscode")`, `(".vscode-insiders", "vscode-insiders")`, `(".vscode-oss", "vscodium")` and `(".cursor", "cursor")`.
  4. Per npm prefix: `<prefix>/lib/node_modules/@anthropic-ai/claude-code/`, when `<prefix>/bin/claude` is executable and resolves into that folder. The path is `<prefix>/bin/claude`, the version comes from the folder's `package.json`, and the source is `"npm"`.
- `npm_prefixes` returns `$NPM_CONFIG_PREFIX` (when set), `home/.npm-global`, `home/.local`, `/usr/local`, `/usr`, then each `home/.nvm/versions/node/*` in sorted order.
- A copy whose version is unknown is neither picked nor listed as older.
- Codex: `codex` on PATH first. Otherwise, the highest extension version among `home/<dir>/extensions/openai.chatgpt-<ver>-linux-x64/bin/linux-x86_64/codex`, comparing versions as numeric tuples and skipping folders listed in that editor's `.obsolete`.

- [ ] **Step 1: Write the failing tests**

```python
class BinariesTest(unittest.TestCase):
    # under a temp HOME: mk(rel) creates an executable file and returns its path, link(rel, target) a symlink, write(rel, text) a file,
    # script(rel, body) an executable "#!/bin/sh" script; self.find(path_env="") calls find_claude_binaries(self.home, path_env,
    # run_version=self.fail_if_called, prefixes=[self.home / ".npm-global"]), so the real /usr prefixes are never scanned
    def test_parse_version(self):
        self.assertEqual(parse_version("2.1.226 (Claude Code)"), (2, 1, 226))
        self.assertEqual(parse_version("codex-cli 0.164.0-alpha.11.1"), (0, 164, 0)); self.assertIsNone(parse_version("nope"))
    def test_child_env(self):
        env = {"PATH": "/bin", "RUST_LOG": "trace", "RUST_BACKTRACE": "1", "DEBUG": "1", "ANTHROPIC_LOG": "debug"}
        self.assertEqual(child_env(env), {"PATH": "/bin"})
    def test_pick_newest_meeting_floor(self):
        mk(".local/share/claude/versions/2.1.226")
        mk(".vscode/extensions/anthropic.claude-code-2.1.319-linux-x64/resources/native-binary/claude")
        mk(".cursor/extensions/anthropic.claude-code-2.1.330-linux-x64/resources/native-binary/claude")
        found = self.find()
        self.assertEqual((pick_claude(found).version, pick_claude(found).source), ((2, 1, 330), "cursor"))
        self.assertEqual(sorted(b.version for b in older_claude_copies(found)), [(2, 1, 226), (2, 1, 319)])
    def test_none_meets_floor(self):
        mk(".local/share/claude/versions/2.1.226"); self.assertIsNone(pick_claude(self.find()))
    def test_native_versions_and_path_link_are_one_copy(self):
        mk(".local/share/claude/versions/2.1.126"); mk(".local/share/claude/versions/2.1.212")
        link(".local/bin/claude", mk(".local/share/claude/versions/2.1.332"))
        found = self.find(str(self.home / ".local/bin"))
        self.assertEqual([(b.version, b.source) for b in found], [((2, 1, 332), "path")]); self.assertEqual(older_claude_copies(found), [])
    def test_obsolete_and_superseded_editor_folders_skipped(self):
        mk(".vscode/extensions/anthropic.claude-code-2.1.295-linux-x64/resources/native-binary/claude")
        mk(".vscode/extensions/anthropic.claude-code-2.1.331-linux-x64/resources/native-binary/claude")
        mk(".cursor/extensions/anthropic.claude-code-2.1.333-linux-x64/resources/native-binary/claude")
        write(".cursor/extensions/.obsolete", '{"anthropic.claude-code-2.1.333-linux-x64": true}')
        self.assertEqual([(b.version, b.source) for b in self.find()], [((2, 1, 331), "vscode")])
    def test_npm_copy_listed_as_older(self):
        pkg = ".npm-global/lib/node_modules/@anthropic-ai/claude-code"
        write(f"{pkg}/package.json", '{"version": "2.1.300"}'); link(".npm-global/bin/claude", mk(f"{pkg}/bin/claude"))
        mk(".cursor/extensions/anthropic.claude-code-2.1.330-linux-x64/resources/native-binary/claude")
        found = self.find(); self.assertEqual(pick_claude(found).source, "cursor")
        self.assertEqual([(b.version, b.source) for b in older_claude_copies(found)], [((2, 1, 300), "npm")])
    def test_npm_prefixes(self):
        self.assertEqual(npm_prefixes(Path("/h"), {"NPM_CONFIG_PREFIX": "/opt/npm"}),
                         [Path("/opt/npm"), Path("/h/.npm-global"), Path("/h/.local"), Path("/usr/local"), Path("/usr")])
    def test_run_version_cached_by_mtime(self):
        p = script("bin/claude", 'echo x >> "$0.count"; echo "2.1.340 (Claude Code)"')
        self.assertEqual([cached_run_version(p), cached_run_version(p)], ["2.1.340 (Claude Code)"] * 2)
        os.utime(p, (1, 1)); cached_run_version(p); self.assertEqual(len(Path(f"{p}.count").read_text().splitlines()), 2)
    def test_codex_numeric_extension_order(self):
        mk(".vscode/extensions/openai.chatgpt-26.9.1-linux-x64/bin/linux-x86_64/codex")
        mk(".vscode/extensions/openai.chatgpt-26.51021.22027-linux-x64/bin/linux-x86_64/codex")
        mk(".vscode/extensions/openai.chatgpt-26.60000.1-linux-x64/bin/linux-x86_64/codex")
        write(".vscode/extensions/.obsolete", '{"openai.chatgpt-26.60000.1-linux-x64": true}')
        self.assertIn("26.51021.22027", str(find_codex_binary(self.home, "").path))
        mk("bin/codex"); self.assertEqual(find_codex_binary(self.home, str(self.home / "bin")).source, "path")
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_binaries -v`
Expected: ERROR `ModuleNotFoundError`

- [ ] **Step 3: Implement `binaries.py`**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `make test`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: find claude and codex binaries with a version floor"
```

### Task 7: Codex response parsing

**Files:**
- Create: `src/tokenoia/providers/codex_parse.py`
- Create synthetic fixtures in `tests/fixtures/codex/`, shaped like the Phase 0 S4 recording (like the block below until the recording exists):
  - `ratelimits_plus.json`: the values of the block below;
  - `ratelimits_free.json`: plan `free`, a weekly window in `primary`, `secondary` null and `rateLimitResetCredits` null;
  - `ratelimits_pro_no_5h.json`, `ratelimits_go_monthly.json`, `ratelimits_business.json` (with `usedPercent` 104, `spendControlReached: true` and an `individualLimit`), `ratelimits_details_null.json` and `ratelimits_by_limit_id.json`.
- Keep the S4 recordings as `ratelimits_<plan>_recorded.json` and `account_read_<plan>_recorded.json`. The `_recorded` suffix applies on every plan, so a recording never replaces a synthetic fixture; the synthetic files keep the names above.
- Test: `tests/test_codex_parse.py`

```json
{"accountId": "acct-123", "ordinaryUsageAllowed": null,
 "rateLimits": {"limitId": "codex", "planType": "plus",
   "primary": {"usedPercent": 22, "windowDurationMins": 300, "resetsAt": 1796299200},
   "secondary": {"usedPercent": 47, "windowDurationMins": 10080, "resetsAt": 1796670000},
   "credits": {"hasCredits": false, "unlimited": false, "balance": null}},
 "rateLimitResetCredits": {"availableCount": 2, "credits": [
   {"id": "cr-2", "title": "Referral reset", "description": null, "grantedAt": 1795000000, "expiresAt": 1796940000, "resetType": "codexRateLimits", "status": "available"},
   {"id": "cr-1", "title": null, "description": null, "grantedAt": 1794000000, "expiresAt": 1796243453, "resetType": "codexRateLimits", "status": "available"}]}}
```

**Interfaces:**
- Consumes: the model types and `hash_account` (Task 2); `from_epoch` (Task 1).
- Produces:
  - `label_window(duration_minutes: int | None) -> tuple[WindowKind, str]`;
  - `main_bucket(resp: dict) -> dict`: `resp["rateLimitsByLimitId"]["codex"]` when present, otherwise `resp["rateLimits"]`;
  - `parse_rate_limits(resp: dict, taken_at: datetime) -> ProviderSnapshot`.

**Mapping (pinned).** Field names and nesting follow the Phase 0 recording; the block above is illustrative. Per the app-server schema, each bucket holds `planType`, `primary`, `secondary`, `credits`, `rateLimitReachedType`, `spendControlReached`, `individualLimit`, `limitId`, `limitName` and `normalModelSlug`. The top level holds `accountId`, `ordinaryUsageAllowed`, `rateLimitResetCredits`, `rateLimitsByLimitId` and `rateLimits`.
- **Main windows:** from the `primary` and `secondary` of `main_bucket(resp)`, keyed `f"codex:{duration}"`, whichever slot holds them.
- **Other limit ids:** every other `rateLimitsByLimitId` entry (not `"codex"` and not the main bucket's `limitId`) becomes windows keyed `f"{limitId}:{duration}"`, labelled `f"{limitName or normalModelSlug or limitId} · {base label}"`.
- **`label_window`**, matching within ±5 %:
  - 300 → `(FIVE_HOUR, "5-hour")`;
  - 10080 → `(WEEKLY, "Weekly")`;
  - 43200 → `(MONTHLY, "Monthly")`;
  - any other `n` → `(OTHER, f"{round(n/60)} h window")`;
  - None → `(OTHER, "Window")`.
- **Headline:** the main-bucket window with the highest `used_percent`.
- **Credits:** `credits_available = availableCount`; `credits = None` when the details list is null; both are None when `rateLimitResetCredits` is null. Every listed row is kept with its `status`, sorted by `expires_at` with nulls last. The list may be shorter than `availableCount`, because the backend can cap it.
- **Other fields:** `plan = bucket["planType"]`; `account = hash_account(accountId)`, or None; `data_as_of = taken_at`; `health = HEALTH_OK`; `source = "app-server"`.
- **`extra`:** only keys that are present and not null: `credits_balance`, `credits_unlimited` and `has_credits` from the bucket's `credits`; `rate_limit_reached_type`, `spend_control_reached` and `individual_limit` from the bucket; `ordinary_usage_allowed` from the top level.

- [ ] **Step 1: Write the failing tests**

```python
class CodexParseTest(unittest.TestCase):          # parse(name) loads tests/fixtures/codex/<name> with taken_at=T0
    def test_label_window(self):
        for mins, want in {300: (WindowKind.FIVE_HOUR, "5-hour"), 290: (WindowKind.FIVE_HOUR, "5-hour"),
                           10080: (WindowKind.WEEKLY, "Weekly"), 43200: (WindowKind.MONTHLY, "Monthly"),
                           60: (WindowKind.OTHER, "1 h window"), None: (WindowKind.OTHER, "Window")}.items():
            self.assertEqual(label_window(mins), want)
    def test_plus(self):
        s = parse("ratelimits_plus.json")
        self.assertEqual([(w.key, w.used_percent) for w in s.windows], [("codex:300", 22.0), ("codex:10080", 47.0)])
        self.assertEqual(s.windows[1].resets_at, datetime(2026, 12, 7, 19, 0, tzinfo=UTC)); self.assertTrue(s.windows[1].is_headline)
        self.assertEqual((s.plan, s.credits_available, [c.id for c in s.credits], s.source), ("plus", 2, ["cr-1", "cr-2"], "app-server"))
        self.assertEqual(s.account, hash_account("acct-123"))
    def test_free_weekly_in_primary(self):
        s = parse("ratelimits_free.json")
        self.assertEqual(([(w.key, w.kind) for w in s.windows], s.plan, s.credits_available, s.credits),
                         ([("codex:10080", WindowKind.WEEKLY)], "free", None, None))
    def test_pro_without_5h(self): self.assertEqual([w.key for w in parse("ratelimits_pro_no_5h.json").windows], ["codex:10080"])
    def test_go_monthly(self): self.assertEqual(parse("ratelimits_go_monthly.json").windows[0].kind, WindowKind.MONTHLY)
    def test_over_100_kept(self): self.assertIn(104.0, [w.used_percent for w in parse("ratelimits_business.json").windows])
    def test_details_null(self):
        s = parse("ratelimits_details_null.json"); self.assertIsNone(s.credits); self.assertEqual(s.credits_available, 3)
    def test_by_limit_id(self):
        s = parse("ratelimits_by_limit_id.json")
        self.assertEqual([w.key for w in s.windows], ["codex:300", "codex:10080", "gpt-5.3-codex-spark:300", "gpt-5.3-codex-spark:10080"])
        self.assertEqual(s.windows[2].label, "GPT-5.3-Codex-Spark · 5-hour")
    def test_business_extra(self):
        self.assertIs(parse("ratelimits_business.json").extra["spend_control_reached"], True)
        self.assertIn("individual_limit", parse("ratelimits_business.json").extra)
        self.assertNotIn("ordinary_usage_allowed", parse("ratelimits_plus.json").extra)
    @unittest.skipUnless(Path("tests/fixtures/codex", RECORDED).exists(), "waiting for the Phase 0 S4 recording")
    def test_recorded_fixture(self):   # RECORDED and REC_* are read off the S4 recording and the Phase 0 Findings
        s = parse(RECORDED)            # "ratelimits_<plan>_recorded.json"
        self.assertEqual((s.plan, [w.key for w in s.windows], s.credits_available), (REC_PLAN, REC_KEYS, REC_AVAILABLE))
```

Until the S4 recording exists, `RECORDED` and `REC_*` hold placeholders and `test_recorded_fixture` skips. Once it exists, `RECORDED` is its file name and `REC_*` its values, and the test runs with no decorator to remove.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_codex_parse -v`
Expected: ERROR `ModuleNotFoundError`

- [ ] **Step 3: Implement `codex_parse.py` and write the fixtures**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `make test`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: parse Codex rate limits and reset credits"
```

### Task 8: Codex app-server client and provider

**Files:**
- Create: `src/tokenoia/providers/codex_appserver.py`, `src/tokenoia/providers/codex_provider.py`, `tests/fakes/__init__.py`, `tests/fakes/fake_codex_appserver.py`
- Test: `tests/test_codex_appserver.py`

**Interfaces:**
- Consumes: `parse_rate_limits` and `main_bucket` (Task 7), `FoundBinary` and `child_env` (Task 6), `Clock` (Task 1), `Health` and `ProviderSnapshot` (Task 2).
- Produces, in `codex_appserver`:
  - `ALLOWED_METHODS`, a frozenset of the five allowed methods;
  - `RpcError(code: int, message: str)`, whose message is already sanitized;
  - `sanitize_error_text(text: str) -> str`;
  - `AppServerClient(argv: list[str], env: Mapping[str, str], client_version: str)` with `async start() -> dict`, `async call(method: str, params: dict | None = None, timeout: float = 15.0) -> dict`, `async stop() -> None`, `async close() -> None`, `on_notification: Callable[[str, dict], None] | None`, `started_at: datetime | None`, and a `returncode: int | None` property.
- Produces, in `codex_provider`:
  - `CodexProvider(resolve_binary: Callable[[], FoundBinary | None], clock: Clock, codex_home: Path | None, client_version: str, rpc_timeout: float = 15.0, env: Mapping[str, str] = os.environ)` with `async read(with_credit_details: bool) -> ProviderSnapshot`, `async check_account() -> Health`, `async maybe_restart() -> None` and `async close() -> None`;
  - its attributes `last_account: dict | None` (set by `check_account`), `last_bucket: dict | None` (set by `read`), `last_full_read: datetime | None`, and `on_notification: Callable[[str, dict], None] | None`, which it passes to every client it starts;
  - `classify_codex_error(err: RpcError) -> Health`.

**Process and protocol (pinned)**
- argv is `[binary, "app-server"]`, spawned with `start_new_session=True` so a Ctrl+C in a terminal running `tokenoia service` doesn't reach the child. The env is `child_env(env)`, plus `CODEX_HOME` when `codex_home` is set.
- stderr is drained into a 200-line ring buffer.
- stdout lines are parsed as JSON, and lines that don't parse are ignored.
- A line is a response only when it has an `id`, a `result` or an `error`, and no `method`. Responses are matched by `id` (integers counting from 0). Late responses for ids that already timed out are dropped.
- A line with an `id` and a `method` is a server request. Answer it with `{"id": <its id>, "error": {"code": -32601, "message": "Method not found"}}`. Lines with a `method` and no `id` go to `on_notification`.
- Only one request is in flight at a time (`asyncio.Lock`).
- Request lines are `{"id": n, "method": m, "params": p}`, omitting `params` when None, and never carrying a `"jsonrpc"` key.
- `initialize` params are exactly `{"clientInfo": {"name": "tokenoia", "title": "Tokenoia", "version": client_version}}`; after its result, send `{"method": "initialized"}`.
- `call` with a method outside `ALLOWED_METHODS` raises `ValueError` before writing anything.
- `stop()` closes stdin and awaits the exit for up to 10 s; if the child still runs, `returncode` stays None. `close()` is for service shutdown only: it runs `stop()`, sends SIGTERM if the child still runs, and awaits the exit. Never SIGKILL.

**Reads and account check (pinned)**
- `read` sends `{"excludeResetCreditDetails": True}` unless `with_credit_details` is set. If that fails with an `RpcError` of code -32600 or -32602 whose message mentions `excludeResetCreditDetails`, retry once without params, and stop sending the flag from then on.
- A successful read sets `last_bucket = main_bucket(result)`. A successful read sent without the flag also sets `last_full_read = clock.now()`, even when the server returned no credit details.
- An unhealthy snapshot carries only `provider`, `taken_at` and `health`: `windows=()`, `extra={}`, `source="none"`, and every other field None. The service keeps the last good `data_as_of` (Task 17).
- `check_account` calls `account/read {"refreshToken": False}` and sets `last_account` to the result's `account` object (None when it is null). A null `account`, or `type != "chatgpt"`, gives `Health(False, "sign-in-codex", "Sign in to Codex with your ChatGPT account.")`.
- While the latest `check_account()` returned `sign-in-codex`, `read()` returns at once a snapshot with that health and `source="none"`, with no restart and no `account/rateLimits/read`. The service re-runs `check_account()` hourly and on Refresh (Task 17).

**Restarts and failures (pinned)**
- The provider sets `client.started_at = clock.now()` right after `start()`.
- `maybe_restart()` runs `stop()` and `start()` when the child is older than 60 minutes, or the last call on it ended in a `sign-in-codex` health, a timeout or a child exit. `read()` calls it first, after the signed-out check above.
- `check_account()` always starts a fresh child when the previous check returned `sign-in-codex`, because a running app-server keeps a stale login. Otherwise it calls `maybe_restart()` first.
- A call timeout, or a child exit during a call, gives `Health(False, "unavailable", "Codex didn't answer. Tokenoia will keep retrying; run tokenoia status for details.")`.
- If the old child still runs after `stop()`, the provider keeps that client, reports the same health and starts no new child until it has exited.
- A spawn failure (`FileNotFoundError` or `PermissionError`) calls `resolve_binary()` again and retries once. If it still fails, or there is no binary at all: `Health(False, "no-binary", "Codex isn't installed, or Tokenoia can't find it.")`.

**`classify_codex_error` (pinned)**
- -32601 (method not found): `Health(False, "update-codex", "Update Codex: this version doesn't report usage limits.")`.
- -32600 whose text mentions "authentication required", "not signed in" or "chatgpt": the sign-in health above.
- -32603 whose text contains `" 401"`: `Health(False, "sign-in-codex", "Sign in to Codex again (HTTP 401).")`.
- Anything else: `Health(False, "unavailable", f"Codex usage is unavailable ({sanitize_error_text(text)}). Tokenoia will keep retrying; run tokenoia status for details.")`.

**`sanitize_error_text`:** returns `"HTTP <status>"` when a `failed: <status>` part is present. Otherwise it removes URLs and everything from `body=` onwards, replaces each email, UUID, token starting with `eyJ` or `sk-` (at a word start) and run of 20 or more hex digits with `[redacted]`, and returns the first 80 characters.

**Fake peer:** `tests/fakes/fake_codex_appserver.py`, an executable script with a `#!/usr/bin/env python3` shebang.
- Log (`$FAKE_LOG`): at each spawn, a `START` line and an `ARGV <json of sys.argv[1:]>` line; every received line verbatim; and for each request (a line with an `id` and a `method`), `RECV <id> <time.monotonic()>` on arrival and `SENT <id> <time.monotonic()>` when its answer is written.
- Delayed answers (`slow`, and Task 9's consume scenarios) are written from a timer thread while the main loop keeps reading.
- `$FAKE_SCENARIO` selects the behaviour:
  - `ok`: the initialize result is `{"codexHome": "/tmp/codex", "platformFamily": "unix", "platformOs": "linux", "userAgent": "codex/0.164.0"}`; account/read returns `{"account": {"type": "chatgpt", "email": "user@example.com", "planType": "plus"}, "requiresOpenaiAuth": true}`, shaped like the S4 `account_read_<plan>_recorded.json` recording; rateLimits/read returns the JSON in `$FAKE_FIXTURE`;
  - `reject-exclude`: like `ok`, but a rateLimits/read carrying `excludeResetCreditDetails` gets -32602 with a message naming that field;
  - `garbage-then-silent`: answers initialize normally, then writes one non-JSON line per later request and never answers it;
  - `auth-401`: rateLimits/read gets -32603 with the text `GET https://chatgpt.com/backend-api/wham/usage failed: 401; content-type=text/html; body=<html>secret</html>`;
  - `not-signed-in`: account/read returns `{"account": null, "requiresOpenaiAuth": true}`; rateLimits/read gets -32600 `codex account authentication required to read rate limits`;
  - `no-method`: answers -32601 to every request after initialize;
  - `server-request`: before answering an account/read, sends `{"id": <that request's id>, "method": "account/chatgptAuthTokens/refresh", "params": {}}` and waits for the reply;
  - `slow`: delays every answer by 0.2 s.
- It exits on EOF.

- [ ] **Step 1: Write the failing tests** (`unittest.IsolatedAsyncioTestCase`)

```python
class CodexAppServerTest(unittest.IsolatedAsyncioTestCase):
    # env = os.environ plus FAKE_SCENARIO, FAKE_LOG and FAKE_FIXTURE (ratelimits_plus.json); self.clock = FakeClock(T0)
    # self.client(scenario) = AppServerClient([FAKE, "app-server"], env, "0.1.0"); self.provider(scenario, first_binary=None) = CodexProvider
    #   whose resolve_binary counts calls in self.resolve_calls and, when first_binary is given, returns FoundBinary(first_binary, None, "path") on its first call (FoundBinary(FAKE, None, "path") otherwise); asyncTearDown closes both
    # log_lines() = received JSON lines only; starts() = START count; argv() = latest ARGV list; times() = {("RECV" | "SENT", id): t}
    async def test_handshake_lines(self):
        c = self.client("ok"); await c.start(); await c.stop(); lines = self.log_lines()   # stop() returns once the fake has read every line and exited on EOF
        self.assertEqual(json.loads(lines[0]), {"id": 0, "method": "initialize", "params": {"clientInfo": {"name": "tokenoia", "title": "Tokenoia", "version": "0.1.0"}}})
        self.assertEqual(json.loads(lines[1]), {"method": "initialized"}); self.assertNotIn("jsonrpc", lines[0])
    async def test_argv_exact(self):
        await self.provider("ok").read(False); self.assertEqual(self.argv(), ["app-server"])
    async def test_disallowed_method(self):
        c = self.client("ok"); await c.start()
        with self.assertRaises(ValueError): await c.call("account/logout")
        self.assertNotIn("account/logout", "".join(self.log_lines()))
    async def test_server_request_is_not_a_response(self):
        c = self.client("server-request"); await c.start()
        self.assertEqual((await c.call("account/read", {"refreshToken": False}))["account"]["type"], "chatgpt")
        self.assertIn({"id": 1, "error": {"code": -32601, "message": "Method not found"}}, [json.loads(l) for l in self.log_lines()])
    async def test_read_falls_back_without_exclude(self):
        p = self.provider("reject-exclude"); s = await p.read(False); await p.read(False)
        reads = [json.loads(l) for l in self.log_lines() if "rateLimits/read" in l]
        self.assertEqual([("params" in r) for r in reads], [True, False, False]); self.assertTrue(s.health.ok)
    async def test_garbage_ignored_and_timeout(self):
        c = self.client("garbage-then-silent"); await c.start()
        with self.assertRaises(TimeoutError): await c.call("account/rateLimits/read", timeout=0.3)
    async def test_auth_401_sanitized(self):
        s = await self.provider("auth-401").read(False)
        self.assertEqual(s.health, Health(False, "sign-in-codex", "Sign in to Codex again (HTTP 401).")); self.assertNotIn("secret", repr(s))
        self.assertEqual((s.windows, s.source), ((), "none"))
    def test_sanitize_redacts_identifiers(self):
        for secret in ("user@example.com", "123e4567-e89b-12d3-a456-426614174000", "eyJhbGciOiJIUzI1NiJ9.e30.sig", "sk-proj-abc123", "0123456789abcdef0123"):
            self.assertEqual(sanitize_error_text(f"bad token {secret} here"), "bad token [redacted] here")
        self.assertEqual(sanitize_error_text("disk-full in task-runner"), "disk-full in task-runner")
    async def test_method_missing_means_update(self):
        self.assertEqual((await self.provider("no-method").read(False)).health.code, "update-codex")
    async def test_not_signed_in_stops_reads(self):
        p = self.provider("not-signed-in"); self.assertEqual((await p.check_account()).code, "sign-in-codex")
        s = await p.read(False); self.assertEqual((s.health.code, s.source), ("sign-in-codex", "none"))
        self.assertFalse(any("rateLimits/read" in l for l in self.log_lines()))
        await p.check_account(); self.assertEqual(self.starts(), 2)
    async def test_last_account_bucket_and_full_read(self):
        p = self.provider("ok"); await p.check_account(); await p.read(False)
        self.assertEqual((p.last_account["planType"], p.last_bucket["planType"], p.last_full_read), ("plus", "plus", None))
        await p.read(True); self.assertEqual(p.last_full_read, T0)
    async def test_one_request_in_flight(self):
        c = self.client("slow"); await c.start()
        await asyncio.gather(c.call("account/read", {"refreshToken": False}), c.call("account/read", {"refreshToken": False}))
        t = self.times(); self.assertGreaterEqual(t["RECV", 2], t["SENT", 1])   # id 0 is initialize
    async def test_restart_after_60_minutes(self):
        p = self.provider("ok"); await p.read(False); self.clock.advance(timedelta(minutes=61)); await p.maybe_restart(); await p.read(False)
        self.assertEqual(self.starts(), 2)
    async def test_respawn_reresolves_missing_binary(self):   # Review Focus 2
        p = self.provider("ok", first_binary=self.tmp / "gone/codex"); s = await p.read(False)
        self.assertTrue(s.health.ok); self.assertEqual(self.resolve_calls, 2)
    async def test_stop_closes_stdin(self):
        c = self.client("ok"); await c.start(); await c.stop(); self.assertEqual(c.returncode, 0)
    async def test_logs_carry_no_account_data(self):   # modules log through logging.getLogger(__name__)
        with self.assertLogs("tokenoia", "DEBUG") as logs:
            logging.getLogger("tokenoia").debug("marker"); p = self.provider("ok"); await p.check_account(); await p.read(True)
        self.assertNotIn("@", "\n".join(logs.output)); self.assertNotIn("acct-123", "\n".join(logs.output))
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_codex_appserver -v`
Expected: ERROR `ModuleNotFoundError`

- [ ] **Step 3: Implement the client, the provider and the fake peer**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `make test`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: codex app-server client and provider"
```

### Task 9: Guarded Codex redeem

**Files:**
- Create: `src/tokenoia/providers/codex_redeem.py`
- Modify: `src/tokenoia/providers/codex_provider.py` (add `consume`), `src/tokenoia/store.py` (migration 3: `redeem_attempts`), `tests/fakes/fake_codex_appserver.py` (consume scenarios)
- Test: `tests/test_codex_redeem.py`

**Interfaces:**
- Consumes: `CodexProvider` with `read`, `check_account`, `last_account` and `last_bucket`, and `RpcError` (Task 8); `ProviderSnapshot`, `Credit`, `RedeemAttempt` and `WindowKind` (Task 2); `Store.list_credits` (Task 3); `Clock`, `format_local` and `format_utc` (Task 1).
- Produces:
  - `CodexProvider.consume(credit_id: str, idempotency_key: str, timeout: float = 15.0) -> str`: async. It sends `account/rateLimitResetCredit/consume {"creditId", "idempotencyKey"}` and returns `result["outcome"]`. A timeout raises `TimeoutError`; an error answer raises `RpcError`. `consume()` starts a child when none runs but never calls `maybe_restart()`, so the retry after a timeout reaches the same child, and `resume_pending()` can run before any read. `CodexProvider` runs `read`, `check_account`, `maybe_restart` and `consume` one at a time under one `asyncio.Lock`, because the Redeemer calls it outside `Service.read_now`'s lock. Only these public entry points take the provider lock (`asyncio.Lock` is not reentrant). The restart steps that `read()` and `check_account()` run internally use the unlocked path: their `maybe_restart` call and `check_account`'s fresh child after `sign-in-codex`; so does `consume`'s start when no child runs. The Service's own `maybe_restart()` before each read and its hourly `check_account()` take the lock.
  - `COVERED_KINDS: dict[str, frozenset[WindowKind]]`;
  - `is_workspace_managed(account: dict, bucket: dict) -> bool`;
  - `redeem_eligibility(snapshot: ProviderSnapshot, workspace_managed: bool) -> tuple[bool, str]`;
  - `RedeemSummary(attempt_id: str, credit_title: str, expires_text: str, resets_text: str)`;
  - `ATTEMPT_TTL = timedelta(seconds=120)` and `OUTCOME_MESSAGES`;
  - `Redeemer(store: Store, provider: CodexProvider, clock: Clock, tz: tzinfo | None = None, consume_timeout: float = 15.0)` with `async request(credit_id: str) -> RedeemSummary` (raises `ValueError(reason)`), `async confirm(attempt_id: str) -> tuple[str, str]` (outcome, message; raises `KeyError` for an unknown id or an expired attempt) and `async resume_pending() -> None`;
  - in the store: `save_redeem_attempt(a: RedeemAttempt) -> None`, `get_redeem_attempt(attempt_id: str) -> RedeemAttempt | None` and `list_redeem_attempts(state: str) -> list[RedeemAttempt]`.

**Coverage and eligibility (pinned)**
- `COVERED_KINDS`:
  - `plus`, `team`, `business`, `self_serve_business_prolite`, `self_serve_business_usage_based` → {FIVE_HOUR, WEEKLY};
  - `pro`, `prolite`, `promax` → {WEEKLY};
  - `go` → {MONTHLY};
  - any other plan → every kind present in the main bucket.
- Eligible when the account isn't workspace-managed, and some main-bucket window of a covered kind has `used_percent >= 20`.
- `redeem_eligibility` reasons when not eligible:
  - `"Your usage doesn't need a reset yet: every covered limit is under 20 % used."`;
  - `"Redeeming isn't available for workspace-managed accounts."`.

**Workspace-managed accounts (pinned; clean-room, from openai/codex PR #28154)**
> Superseded 2026-11-28 by the user's decision (spec 7.4 and decisions log): Tokenoia follows openai/codex PR #28793, so a workspace plan no longer blocks a redeem; is_workspace_managed stays as a helper but doesn't gate eligibility. The follow-up commit changes the code and tests.

- The Codex TUI offers a redeem only to a ChatGPT sign-in whose plan type isn't a workspace plan. No rate-limit field takes part.
- Workspace plans are the team, self-serve business, business, enterprise, education and science plan types. `test_workspace_plans_are_managed` lists them.
- `is_workspace_managed` reads `account["planType"]`, where `account` is the account object from `account/read`, or `bucket["planType"]` when the account has none. A missing or `"unknown"` plan type counts as not managed.
- A missing ChatGPT sign-in shows up as the read's `sign-in-codex` health (Task 8), which `request` reports.
- This reading dates from 2026-11-28. It stops Business plans from redeeming by plan type, which design 7.4 did not expect.

**Request (pinned)**
- `request` reads with `provider.read(with_credit_details=True)`, then checks in this order. The first failure raises `ValueError`:
  1. an unhealthy read: its health message;
  2. `provider.last_account` is None: `"Tokenoia hasn't checked your Codex account yet."`;
  3. the credit, looked up in the snapshot's `credits`, or in `store.list_credits()` when those are None. If it is missing or not `available`, or `credits_available` is 0: `"That reset credit isn't available any more."`;
  4. `redeem_eligibility(snapshot, is_workspace_managed(provider.last_account, provider.last_bucket or {}))`.
- It then stores a `RedeemAttempt` with `idempotency_key = str(uuid4())` and `state = "requested"`.
- `resets_text` per plan: `"your 5-hour and weekly limits"`, `"your weekly limit"`, `"your monthly limit"`, or `"your usage limits"`.
- The Redeemer writes only redeem attempts. The service's next read stores the new limits and credits.

**Confirm (pinned)**
- `confirm` and `resume_pending` run one at a time (one `asyncio.Lock`).
- States go `requested → confirming → done | unknown`. Save `confirming` before the first consume is sent, and save `done` or `unknown` with its outcome before the re-read.
- An attempt already `done` or `unknown` returns its stored outcome and message, and sends nothing.
- A `requested` attempt older than `ATTEMPT_TTL` (from `created_at`) is expired.
- Before consuming, repeat the request checks against a fresh full read. A failure returns `("not-eligible", reason)`, sends nothing and leaves the attempt to expire.
- On a timeout, retry once with the same key; `alreadyRedeemed` on that retry counts as `reset`. A second timeout, an `RpcError` or a failed send (neither is retried), or an outcome outside the schema's four gives `unknown`.
- After any consume, re-read with `provider.read(with_credit_details=True)`.
- `resume_pending()` handles attempts that a crash left in `confirming`. It sends consume once with the same key. A known outcome sets `done` (`alreadyRedeemed` counts as `reset`); anything else sets `unknown`.

**Consume response (pinned):** `{"outcome": "reset" | "nothingToReset" | "noCredit" | "alreadyRedeemed"}`, the `ConsumeAccountRateLimitResetCreditResponse` type of the app-server schema (`codex app-server generate-json-schema --out <dir>`). The fake answers in the same shape.

**`OUTCOME_MESSAGES` (pinned)**
- `"reset"`: `"Reset done. Your Codex limits are back."`;
- `"alreadyRedeemed"`: `"This reset credit was already used."`;
- `"nothingToReset"`: `"Your usage doesn't need a reset right now. The credit is kept."`;
- `"noCredit"`: `"No resets available."`;
- `"unknown"`: `"Tokenoia couldn't confirm whether the reset worked. Check Codex before trying again."`.

**Fake changes:** the fake re-reads `$FAKE_FIXTURE` on every `rateLimits/read`. The new scenarios answer every other method like `ok`:
- `consume-reset`, `consume-nothing` and `consume-already` answer `reset`, `nothingToReset` and `alreadyRedeemed`;
- `consume-silent` never answers a consume;
- `consume-odd` answers `{"outcome": "partial"}`;
- `slow-first-consume` answers the first consume with `reset` from a 1 s timer thread while it keeps reading, and answers the retry at once with `alreadyRedeemed`.

- [ ] **Step 1: Write the failing tests**

```python
T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC); KEY = "0b7c2a1e-5d4f-4a3b-9c8d-7e6f5a4b3c2d"
class RedeemTest(unittest.IsolatedAsyncioTestCase):
    # snap(plan, [(kind, used)]) builds a ProviderSnapshot. await self.redeemer(scenario, checked=True, **kw) copies Task 7's ratelimits_plus.json
    # (5h 22 %, weekly 47 %, credits cr-1 and cr-2) to $FAKE_FIXTURE, sets self.provider to a CodexProvider over the fake with self.clock = FakeClock(T0),
    # runs check_account() when checked, and returns Redeemer(self.store, self.provider, self.clock, BERLIN, **kw). set_fixture(**changes) rewrites $FAKE_FIXTURE
    # from that file (available= sets availableCount, credits= the details list). consumes() lists the params of each consume the fake received;
    # log_after(text) lists the received lines after the first one that contains text. CR1 is the cr-1 Credit of that fixture.
    def test_eligibility_by_plan(self):
        self.assertEqual(redeem_eligibility(snap("plus", [("5h", 25), ("weekly", 10)]), False), (True, ""))
        self.assertEqual(redeem_eligibility(snap("plus", [("5h", 10), ("weekly", 15)]), False),
                         (False, "Your usage doesn't need a reset yet: every covered limit is under 20 % used."))
        self.assertTrue(redeem_eligibility(snap("pro", [("weekly", 30)]), False)[0])
        self.assertTrue(redeem_eligibility(snap("go", [("monthly", 50)]), False)[0])
        self.assertTrue(redeem_eligibility(snap("free", [("weekly", 30)]), False)[0])
        self.assertEqual(redeem_eligibility(snap("plus", [("5h", 90)]), True), (False, "Redeeming isn't available for workspace-managed accounts."))
    def test_workspace_plans_are_managed(self):
        for plan in ("team", "self_serve_business_prolite", "self_serve_business_usage_based", "business", "ent26", "enterprise_cbp_automation",
                     "enterprise_cbp_usage_based", "enterprise", "edu", "edu_plus", "edu_pro", "sci", "sci_plus"):
            self.assertTrue(is_workspace_managed({"type": "chatgpt", "planType": plan}, {}), plan)
        for plan in ("free", "go", "plus", "pro", "prolite", "promax"):
            self.assertFalse(is_workspace_managed({"type": "chatgpt", "planType": plan}, {}), plan)
    def test_unknown_plan_is_not_managed(self):
        self.assertFalse(is_workspace_managed({"type": "chatgpt", "planType": "unknown"}, {})); self.assertFalse(is_workspace_managed({}, {}))
    def test_plan_falls_back_to_bucket(self):
        self.assertTrue(is_workspace_managed({"type": "chatgpt"}, {"planType": "business"}))
    async def test_request_needs_chatgpt_sign_in(self):
        r = await self.redeemer("not-signed-in")
        with self.assertRaisesRegex(ValueError, "^Sign in to Codex with your ChatGPT account.$"): await r.request("cr-1")
    async def test_request_needs_account_check(self):
        r = await self.redeemer("consume-reset", checked=False)
        with self.assertRaisesRegex(ValueError, "^Tokenoia hasn't checked your Codex account yet.$"): await r.request("cr-1")
    async def test_request_refuses_missing_credit(self):
        r = await self.redeemer("consume-reset")
        with self.assertRaisesRegex(ValueError, "^That reset credit isn't available any more.$"): await r.request("cr-9")
    async def test_request_refuses_workspace_account(self):
        r = await self.redeemer("consume-reset"); self.provider.last_account = {"type": "chatgpt", "planType": "business"}
        with self.assertRaisesRegex(ValueError, "^Redeeming isn't available for workspace-managed accounts.$"): await r.request("cr-1")
    async def test_request_falls_back_to_store_unless_count_is_zero(self):
        r = await self.redeemer("consume-reset"); self.store.sync_credits([CR1], T0); self.set_fixture(credits=None)
        await r.request("cr-1")   # details null: cr-1 comes from the store
        self.set_fixture(credits=None, available=0)
        with self.assertRaisesRegex(ValueError, "^That reset credit isn't available any more.$"): await r.request("cr-1")
    async def test_request_persists_uuid_key(self):
        r = await self.redeemer("consume-reset"); s = await r.request("cr-1"); a = self.store.get_redeem_attempt(s.attempt_id)
        self.assertRegex(a.idempotency_key, r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
        self.assertEqual((a.state, s.resets_text), ("requested", "your 5-hour and weekly limits"))
    async def test_confirm_reset_rereads(self):
        r = await self.redeemer("consume-reset"); s = await r.request("cr-1")
        self.assertEqual(await r.confirm(s.attempt_id), ("reset", "Reset done. Your Codex limits are back."))
        a = self.store.get_redeem_attempt(s.attempt_id); self.assertEqual((a.state, a.outcome), ("done", "reset"))
        self.assertEqual(self.consumes(), [{"creditId": "cr-1", "idempotencyKey": a.idempotency_key}])
        self.assertTrue(any("rateLimits/read" in l and "params" not in l for l in self.log_after("consume")))
    async def test_second_confirm_sends_nothing(self):
        r = await self.redeemer("consume-reset"); s = await r.request("cr-1"); first = await r.confirm(s.attempt_id)
        self.assertEqual(await r.confirm(s.attempt_id), first); self.assertEqual(len(self.consumes()), 1)
    async def test_timeout_retry_same_key(self):
        r = await self.redeemer("slow-first-consume", consume_timeout=0.2); s = await r.request("cr-1")
        self.assertEqual((await r.confirm(s.attempt_id))[0], "reset")
        keys = [c["idempotencyKey"] for c in self.consumes()]; self.assertEqual(len(keys), 2); self.assertEqual(keys[0], keys[1])
    async def test_two_timeouts_give_unknown(self):
        r = await self.redeemer("consume-silent", consume_timeout=0.2); s = await r.request("cr-1")
        self.assertEqual(await r.confirm(s.attempt_id), ("unknown", "Tokenoia couldn't confirm whether the reset worked. Check Codex before trying again."))
        self.assertEqual((len(self.consumes()), self.store.get_redeem_attempt(s.attempt_id).state), (2, "unknown"))
    async def test_unrecognised_outcome_is_unknown(self):
        r = await self.redeemer("consume-odd"); s = await r.request("cr-1"); self.assertEqual((await r.confirm(s.attempt_id))[0], "unknown")
    async def test_already_redeemed_first_try(self):
        r = await self.redeemer("consume-already"); s = await r.request("cr-1")
        self.assertEqual(await r.confirm(s.attempt_id), ("alreadyRedeemed", "This reset credit was already used."))
    async def test_nothing_to_reset_keeps_credit(self):
        r = await self.redeemer("consume-nothing"); s = await r.request("cr-1")
        self.assertEqual(await r.confirm(s.attempt_id), ("nothingToReset", "Your usage doesn't need a reset right now. The credit is kept."))
    async def test_expired_attempt(self):
        r = await self.redeemer("consume-reset"); s = await r.request("cr-1"); self.clock.advance(timedelta(seconds=121))
        with self.assertRaises(KeyError): await r.confirm(s.attempt_id)
        self.assertEqual(self.consumes(), [])
    async def test_confirm_rechecks_credit(self):
        r = await self.redeemer("consume-reset"); s = await r.request("cr-1"); self.set_fixture(credits=[], available=0)
        self.assertEqual(await r.confirm(s.attempt_id), ("not-eligible", "That reset credit isn't available any more.")); self.assertEqual(self.consumes(), [])
    async def test_resume_pending_resends_same_key(self):
        r = await self.redeemer("consume-already"); self.store.save_redeem_attempt(RedeemAttempt("at-1", "cr-1", KEY, "confirming", None, T0, T0))
        await r.resume_pending(); a = self.store.get_redeem_attempt("at-1")
        self.assertEqual(self.consumes(), [{"creditId": "cr-1", "idempotencyKey": KEY}]); self.assertEqual((a.state, a.outcome), ("done", "reset"))
    async def test_unknown_attempt(self):
        r = await self.redeemer("consume-reset")
        with self.assertRaises(KeyError): await r.confirm("nope")
    async def test_check_account_after_read_does_not_deadlock(self):
        await self.redeemer("ok", checked=False); await self.provider.read(False); self.clock.advance(timedelta(minutes=61))
        self.assertTrue((await asyncio.wait_for(self.provider.check_account(), 5)).ok)   # its inner maybe_restart() restarts the child on the unlocked path
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_codex_redeem -v`
Expected: ERROR `ModuleNotFoundError`

- [ ] **Step 3: Check the workspace rule against openai/codex PR #28154, then implement**
  - Read the PR and the plan-type helper it reuses, and compare them with the rule above. If they differ, fix the rule and the tests in this task, and tell the user.
  - Write the rule's conditions as prose in a code comment that cites the PR. Implement from that prose without copying code (design 6).
  - Tell the user that under this rule Business accounts can't redeem, which design 7.4 did not expect.
  - Implement `codex_redeem.py`, `consume`, migration 3 and the fake changes.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `make test`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: guarded two-step Codex reset redemption"
```

### Task 10: Claude response parsing

**Files:**
- Create: `src/tokenoia/providers/claude_parse.py`
- Fixtures in `tests/fixtures/claude/`:
  - sanitized Phase 0 recordings: `initialize_response.json`, `usage_report_max.jsonl` and `get_usage_max.json` (the tests assume Max; use the recorded names if your plan differs);
  - synthetic copies of those with one change each: `usage_report_ultra_no_5h.jsonl` (no session row), `usage_report_over_100.jsonl` (a row at 104), `usage_report_unknown_kind.jsonl` (an extra first row with `kind: "monthly_beta"`), `usage_report_extra.jsonl` (`extra_usage` at 1234 used of a 5000 limit, in minor units), `usage_report_null.jsonl` (the report is null), `get_usage_unavailable.json` (`rate_limits_available: false`), `get_usage_free_nulls.json` (limits available, every window null);
  - synthetic plan shapes, unless one is your recording: `usage_report_pro.jsonl` (session and weekly_all rows) and `usage_report_team.jsonl` (session, weekly_all and a weekly_scoped row for `"Fable"`);
  - synthetic files use only the Phase 0 placeholders (`user@example.com`, `acct-123`, `org-123`, `acc-1`), so `tests/test_fixtures_sanitized.py` passes.
- Test: `tests/test_claude_parse.py`

**Interfaces:**
- Consumes: the model types and `hash_account` (Task 2); `parse_iso` (Task 1).
- Produces:
  - `parse_usage_report(report: dict | None, account: str | None, plan: str | None, taken_at: datetime) -> ProviderSnapshot`, with `source = "usage_report"`;
  - `parse_get_usage(resp: dict, account: str | None, taken_at: datetime) -> ProviderSnapshot`, with `source = "get_usage"`;
  - `account_from_initialize(resp: dict) -> tuple[str | None, str | None]`: the hashed account key and the plan.

**Mapping (pinned).** Field paths follow the Phase 0 recordings. Where a recording differs from a name below, follow the recording and note the difference in the test.

`usage_report`:
- Rows come from `rate_limits.limits[]`:
  - `kind == "session"` → key `session`, `(FIVE_HOUR, "5-hour")`;
  - `weekly_all` → key `weekly_all`, `(WEEKLY, "Weekly")`;
  - `weekly_scoped` → key `f"weekly_scoped:{display_name.lower()}"`, `(MODEL_WEEKLY, f"Weekly · {display_name}")`, with the name from `scope.model.display_name`;
  - any other kind → key = kind, `(OTHER, kind)`.
- `percent` → `used_percent`, as a float, kept raw even above 100.
- `resets_at` goes through `parse_iso`, or is None.
- `is_active` → `is_headline`.

`get_usage`:
- `five_hour` and `seven_day` (each `{utilization, resets_at}`, or null) → `session` and `weekly_all`.
- `seven_day_opus` and `seven_day_sonnet` → `weekly_scoped:opus` and `weekly_scoped:sonnet`, with the display names `Opus` and `Sonnet`.
- `model_scoped[]` → `f"weekly_scoped:{display_name.lower()}"`, with the display name field from the recording.
- Every window gets the same key, kind and label as in `usage_report`.
- The headline is the highest `used_percent`; `plan = subscription_type`.

Both sources:
- Window order: `session`, `weekly_all`, the `weekly_scoped:*` windows by name, then the rest in the order received.
- A null or missing window is left out.
- `extra_usage` → `extra["extra_usage"] = {"enabled": bool, "used_minor": int, "limit_minor": int | None, "currency": str | None}`, with the currency from the recording's field (None if it has none). Amounts stay in minor units; only display code formats them.
- Health, first match wins:
  - a null `usage_report`, `rate_limits` or `limits` → `windows = ()` and `Health(False, "unavailable", "Claude Code couldn't fetch your usage right now.")`;
  - `rate_limits_available == False` (get_usage) → `windows = ()` and `Health(False, "unavailable", "Plan limits aren't available for this sign-in (API key or cloud provider).")`;
  - no window left → `Health(False, "no-limits", "Claude reports no usage limits for this plan.")`, never `HEALTH_OK`.
- `data_as_of` follows the Phase 0 Findings row "freshness of usage_report / get_usage": `taken_at` for a route proven fresh, the recorded fetched-at field (through `parse_iso`) if the response carries one, or None for a route that can be cached. Cite the row in a comment.
- `account_from_initialize` hashes the account's own stable id from the account block with `hash_account`, never the email. Without such an id the key is None. The plan is the block's subscription type.

- [ ] **Step 1: Write the failing tests.** In `test_data_as_of_follows_phase0`, expect `T0` for a route the Findings row proves fresh, the recorded fetched-at value if the route has one, or None for a cacheable route. The code below assumes both routes are fresh.

```python
class ClaudeParseTest(unittest.TestCase):
    # load(name) reads a fixture; load_report(name) returns the report of its usage_report line (None when null); keys(s) and window(s, key) read windows;
    # get_usage_with(field, used) and report_with_scoped(display_name, used) add one window to the recorded fixtures; without_ids(d) drops every id or uuid field
    def test_rows_by_kind(self):
        s = parse_usage_report(load_report("usage_report_max.jsonl"), "acc", "max", T0)
        self.assertEqual([(w.key, w.label) for w in s.windows][:2], [("session", "5-hour"), ("weekly_all", "Weekly")])
        self.assertEqual((sum(w.is_headline for w in s.windows), s.source), (1, "usage_report"))
    def test_window_order(self):
        k = keys(parse_usage_report(load_report("usage_report_unknown_kind.jsonl"), None, None, T0))
        self.assertEqual((k[:2], k[-1]), (["session", "weekly_all"], "monthly_beta"))
    def test_unknown_kind_kept(self):
        w = window(parse_usage_report(load_report("usage_report_unknown_kind.jsonl"), None, None, T0), "monthly_beta")
        self.assertEqual((w.kind, w.label), (WindowKind.OTHER, "monthly_beta"))
    def test_ultra_no_5h(self):
        self.assertNotIn("session", keys(parse_usage_report(load_report("usage_report_ultra_no_5h.jsonl"), None, None, T0)))
    def test_over_100_raw(self):
        self.assertIn(104.0, [w.used_percent for w in parse_usage_report(load_report("usage_report_over_100.jsonl"), None, None, T0).windows])
    def test_plan_shapes(self):
        self.assertEqual(keys(parse_usage_report(load_report("usage_report_pro.jsonl"), None, "pro", T0)), ["session", "weekly_all"])
        self.assertEqual(keys(parse_usage_report(load_report("usage_report_team.jsonl"), None, "team", T0)), ["session", "weekly_all", "weekly_scoped:fable"])
    def test_scoped_keys_match_across_sources(self):
        g = window(parse_get_usage(get_usage_with("seven_day_opus", 12.0), None, T0), "weekly_scoped:opus")
        u = window(parse_usage_report(report_with_scoped("Opus", 12.0), None, None, T0), "weekly_scoped:opus")
        self.assertEqual((g.kind, g.label), (WindowKind.MODEL_WEEKLY, "Weekly · Opus")); self.assertEqual((u.kind, u.label), (g.kind, g.label))
    def test_extra_usage_minor_units(self):
        e = parse_usage_report(load_report("usage_report_extra.jsonl"), None, None, T0).extra["extra_usage"]
        self.assertEqual((set(e), e["used_minor"], e["limit_minor"]), ({"enabled", "used_minor", "limit_minor", "currency"}, 1234, 5000))
    def test_get_usage_windows(self):
        s = parse_get_usage(load("get_usage_max.json"), "acc", T0)
        self.assertLessEqual({"session", "weekly_all"}, set(keys(s))); self.assertEqual(s.source, "get_usage")
    def test_unavailable(self):
        s = parse_get_usage(load("get_usage_unavailable.json"), None, T0); self.assertEqual((s.health.code, s.windows), ("unavailable", ()))
    def test_null_report_is_unavailable(self):
        s = parse_usage_report(load_report("usage_report_null.jsonl"), None, None, T0)
        self.assertEqual((s.windows, s.health), ((), Health(False, "unavailable", "Claude Code couldn't fetch your usage right now.")))
    def test_free_nulls_are_no_limits(self):
        s = parse_get_usage(load("get_usage_free_nulls.json"), None, T0)
        self.assertEqual((s.windows, s.health), ((), Health(False, "no-limits", "Claude reports no usage limits for this plan.")))
    def test_data_as_of_follows_phase0(self):
        self.assertEqual(parse_usage_report(load_report("usage_report_max.jsonl"), None, None, T0).data_as_of, T0)
        self.assertEqual(parse_get_usage(load("get_usage_max.json"), None, T0).data_as_of, T0)
    def test_account_hashed(self):
        acct, plan = account_from_initialize(load("initialize_response.json")); self.assertRegex(acct, r"^[0-9a-f]{16}$")
    def test_account_never_from_email(self):
        self.assertIsNone(account_from_initialize(without_ids(load("initialize_response.json")))[0])
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_claude_parse -v`
Expected: ERROR `ModuleNotFoundError`

- [ ] **Step 3: Implement `claude_parse.py` and the synthetic fixtures**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `make test`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: parse Claude usage reports"
```

### Task 11: Claude helper and provider

**Files:**
- Create: `src/tokenoia/providers/claude_helper.py`, `src/tokenoia/providers/claude_provider.py`, `tests/fakes/fake_claude.py`
- Test: `tests/test_claude_helper.py`

**Interfaces:**
- Consumes: `parse_usage_report`, `parse_get_usage` and `account_from_initialize` (Task 10); `FoundBinary`, `CLAUDE_FLOOR` and `child_env` (Task 6); `Clock`, `format_local` and `paths.claude_probe_dir` (Task 1); `Health` and `ProviderSnapshot` (Task 2).
- Produces, in `claude_helper`:
  - `CLAUDE_FLAGS = ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--no-session-persistence", "--safe-mode"]`;
  - `ISOLATION_FALLBACK_FLAGS`: the same flags without `"--safe-mode"`, followed by `["--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--settings", '{"disableAllHooks":true}']`;
  - `STOP_TIMEOUT = 30.0` and `DEFAULT_CAPABILITIES = {"usage_command": True}`;
  - `HelperBusy(Exception)`;
  - `parse_lockout(text: str, now: datetime, tz: tzinfo | None = None) -> datetime | None`;
  - `classify_claude_error(text: str, now: datetime, tz: tzinfo | None = None) -> Health`;
  - `ClaudeHelper(binary: Path, state: Path, env: Mapping[str, str], clock: Clock, tz: tzinfo | None = None, usage_timeout: float = 60.0)` with `async start() -> tuple[str | None, str | None]` (account key, plan), `async read_usage() -> ProviderSnapshot` (starts the child when needed), `async stop(timeout: float | None = None) -> bool` (None means `STOP_TIMEOUT`, read at call time; True once the child has exited), `async terminate() -> None`, and a `returncode: int | None` property. Its working directory is `paths.claude_probe_dir(env)` (Task 1); it also uses `state/"claude-helper.lock"` and `state/"claude-capabilities.json"`.
- Produces, in `claude_provider`: `ClaudeProvider(resolve_binary: Callable[[], FoundBinary | None], clock: Clock, mode: str, state: Path, env: Mapping[str, str], tz: tzinfo | None = None, helper_factory=ClaudeHelper)` with `async read() -> ProviderSnapshot` and `async close() -> None`. It calls `helper_factory` with the keywords `binary`, `state`, `env`, `clock` and `tz`.

**Protocol (pinned).** These are the expected forms; follow the Phase 0 recordings (the init lines and `usage_result.jsonl`) where they differ.
- Initialize: `{"type":"control_request","request_id":"init-<n>","request":{"subtype":"initialize","hooks":null}}`. The reply is a `control_response` whose `response.request_id` matches.
- Usage through the command, while the capabilities allow it: `{"type":"user","message":{"role":"user","content":"/usage"}}`. The turn ends at its `result` line.
  - A `usage_report` line with a report: `parse_usage_report`.
  - A `usage_report` line with a null report, or an error result (`is_error` true, or text that `classify_claude_error` recognises by any rule but the last): return `classify_claude_error(result text)`, and send no `get_usage` for this read.
  - A normal result with no `usage_report` line at all: the command is unsupported, so send `get_usage`.
- Fallback: `{"type":"control_request","request_id":"usage-<n>","request":{"subtype":"get_usage","skip_behaviors":true}}`. An error response goes through `classify_claude_error`.
- No answer within `usage_timeout`, to `/usage` or to `get_usage`: `Health(False, "unavailable", "Claude Code didn't answer the usage check. Tokenoia will keep retrying; run tokenoia status for details.")`, and the helper counts as failed.
- If an `assistant` line appears after `/usage`, write `{"usage_command": false}` to the capabilities file and use `get_usage` from then on.
- The capabilities file holds `usage_command` and `isolation_ok`, merged on every write. A missing key means `DEFAULT_CAPABILITIES["usage_command"]`, or `isolation_ok` true. If Phase 0 S1 saw an assistant line after `/usage`, ship `DEFAULT_CAPABILITIES = {"usage_command": False}`.

**Isolation (pinned).** Check the first `system`/`init` line whenever it arrives (Phase 0 records when that is). If it lists any MCP server or plugin, or any `system` line with a subtype starting with `hook` appears, stop the helper, write `{"isolation_ok": false}`, and return `Health(False, "unavailable", "Claude Code loaded your plugins or MCP servers for the background check, so Tokenoia stopped using it.")`. While the file says `isolation_ok` false, `ClaudeProvider.read()` returns that health and spawns nothing.

**Lifecycle (pinned)**
- The process is spawned with `start_new_session=True` (as in Task 8), so a Ctrl+C in a terminal running `tokenoia service` doesn't signal it. Its working directory is the probe folder, created empty.
- The env is `child_env(env)`; it keeps `CLAUDE_CONFIG_DIR`, which `run_service` adds when it is configured (Task 17).
- stderr is drained into a 200-line ring buffer, which only the safe-mode check reads.
- Logging: DEBUG lines name spawns, request kinds and health codes only (Global Constraints).
- If the process exits at startup with stderr mentioning both `unknown option` and `--safe-mode`, respawn once with `ISOLATION_FALLBACK_FLAGS`.
- The helper holds `fcntl.flock(lock, LOCK_EX | LOCK_NB)` from spawn until the child has exited: a task awaits `proc.wait()`, then releases it. If the lock is taken, `start()` raises `HelperBusy`.
- `stop()` closes stdin and waits up to the timeout. It never signals the child.
- `terminate()` sends SIGTERM, then awaits the exit. Only `ClaudeProvider.close()` calls it. Never SIGKILL.

**`classify_claude_error` (pinned).** First match wins:
- Text matching `rate limited until (\d{1,2}):(\d{2})\s*([ap]m)?` (case-insensitive) → `Health(False, "rate-limited", f"Claude limits can't be read until {format_local(t, tz)}.", t)`, with `t = parse_lockout(text, now, tz)`.
- Text containing `429`, `rate limit` or `too many requests` (case-insensitive) → `Health(False, "rate-limited", f"Claude is limiting usage checks. Tokenoia will try again at {format_local(r, tz)}.", r)`, with `r = now + 60 min`.
- Text containing `401` or `/login` → `Health(False, "sign-in-claude", "Sign in to Claude Code: run claude, then /login.")`.
- Text containing `403` → `Health(False, "unavailable", "Claude blocked the request (HTTP 403: region or network).")`.
- Anything else → `Health(False, "unavailable", "Claude usage is unavailable right now. Tokenoia will keep retrying; run tokenoia status for details.")`.

**`parse_lockout`:** the next occurrence of that local time after `now`. When that is more than 2 h away, it returns `now + 60 min` instead. If Phase 0 saved `tests/fixtures/claude/lockout.txt`, the pattern must match its wording.

**Provider (pinned)**
- `read()` runs one at a time (an `asyncio.Lock`).
- `resolve_binary` runs at every helper start and restart, off the event loop: `found = await asyncio.to_thread(self.resolve_binary)`, because a scan or a `claude --version` probe can take up to 10 s. It stays a plain sync callable, so the tests' lambdas need no change. It returns the newest Claude Code copy whatever its version, or None when none exists. Neither case below spawns anything:
  - None: `Health(False, "no-binary", "Claude Code isn't installed, or Tokenoia can't find it.")`;
  - a version below `CLAUDE_FLOOR`, or unknown: `Health(False, "update-claude", "Update Claude Code to 2.1.329 or newer.")`.
- A spawn failure calls `resolve_binary()` again, through `asyncio.to_thread` as above, and retries once; a second failure gives the `no-binary` health.
- `long-lived` mode keeps one helper and restarts it after 60 minutes or after any error. `on-demand` mode starts and stops a helper for each read.
- While a `rate-limited` health's `retry_at` is in the future, `read()` returns that health and spawns nothing.
- Unhealthy snapshots carry `windows = ()`. Those not built by a parser carry `data_as_of = None` and `source = "none"`; Task 17 keeps the last good `data_as_of`.
- When a read needs a new helper while an earlier child still runs (its `stop()` returned False), or `start()` raises `HelperBusy`, it returns `Health(False, "unavailable", "Another Claude Code check is still running. Tokenoia will keep retrying; run tokenoia status for details.")` and spawns nothing. The lock stays held until that child exits.
- `close()` runs only at service shutdown: `stop()`, then `terminate()` if the child is still running.

**Fake peer:** `tests/fakes/fake_claude.py`, an executable script like Task 8's fake. It writes to `$FAKE_LOG`: a `START` line per spawn; then `ARGV <json of sys.argv>` (the whole list, script path first, unlike Task 8's fake, so `argvs()[-1][1:]` is the flags), `CWD <path>` and `ENV <json>` (which of `RUST_LOG`, `RUST_BACKTRACE`, `DEBUG`, `ANTHROPIC_LOG` and `CLAUDE_CONFIG_DIR` it sees); every received line verbatim; and `SIGTERM` when it gets one. It emits a clean `system`/`init` line (the sanitized Phase 0 one), by default right after the initialize reply. Unless a scenario says otherwise, results are normal (`usage_result.jsonl` when Phase 0 saved it) and `get_usage` answers with `get_usage_max.json`. Scenarios:
- `ok`: the init line replays the `tests/fixtures/claude/system_init_<flags>.jsonl` recorded for the flags Task 11 ships (Phase 0 S1); initialize answers with `initialize_response.json`; `/usage` gets the `usage_report_max.jsonl` line, then a result;
- `no-usage-report`: `/usage` gets only a result;
- `model-turn`: `/usage` gets an `assistant` line, then a result;
- `null-report`: `/usage` gets a `usage_report` line whose report is null, then a result whose text is `API Error: 429 Too Many Requests`;
- `lockout`: `/usage` gets an error result whose text is `lockout.txt` when Phase 0 saved one, otherwise `Claude usage rate limited until 3:14am`;
- `silent`: answers initialize, then nothing;
- `leaky-init`: the recorded init line with one MCP server added;
- `no-safe-mode`: when that flag is present, exits 1 with `error: unknown option '--safe-mode'` on stderr;
- `slow-exit`: on EOF, sleeps 1 s, then exits 0;
- `stubborn`: like `ok`, but ignores EOF; on SIGTERM it logs `SIGTERM` and exits 0.

- [ ] **Step 1: Write the failing tests**

```python
BERLIN = ZoneInfo("Europe/Berlin"); T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC); LOCKOUT_TXT = Path("tests/fixtures/claude/lockout.txt")
class ClaudeHelperTest(unittest.IsolatedAsyncioTestCase):
    # setUp writes {"usage_command": true} to claude-capabilities.json, so the /usage tests don't depend on the shipped default.
    # The helpers' env is os.environ plus the FAKE_* variables and XDG_STATE_HOME=self.tmp, with any env= merged in; self.state = state_dir(that env),
    # so claude_probe_dir(env) is self.state / "claude-probe" and no test touches the real state folder.
    # self.helper(scenario, env=None, **kw) and self.provider(scenario, mode="long-lived", resolve=None, first_binary=None) wire the fake with FakeClock(T0)
    # and BERLIN; the default resolver returns FoundBinary(FAKE_CLAUDE, (2, 1, 332), "path") and counts self.resolve_calls (with first_binary given, its first call returns FoundBinary(first_binary, (2, 1, 332), "path") instead). log_lines() (received JSON
    # lines), starts(), argvs(), cwd(), env_names(), log_text(), capabilities() and fixture_ids(name) read the fake log, the state folder and a fixture.
    async def test_spawn_flags_and_cwd(self):
        await self.helper("ok").read_usage()
        self.assertEqual(self.argvs()[-1][1:], CLAUDE_FLAGS); self.assertEqual(self.cwd(), str(self.state / "claude-probe"))
    async def test_child_env_scrubbed(self):
        await self.helper("ok", env={"RUST_LOG": "trace", "DEBUG": "1", "CLAUDE_CONFIG_DIR": "/cfg"}).read_usage()
        self.assertEqual(self.env_names(), ["CLAUDE_CONFIG_DIR"])
    async def test_safe_mode_fallback(self):
        s = await self.helper("no-safe-mode").read_usage()
        self.assertEqual(self.argvs()[-1][1:], ISOLATION_FALLBACK_FLAGS); self.assertTrue(s.health.ok)
    async def test_usage_report_path(self):
        await self.helper("ok").read_usage(); self.assertIn("/usage", self.log_text()); self.assertNotIn("get_usage", self.log_text())
    async def test_get_usage_fallback(self):
        s = await self.helper("no-usage-report", usage_timeout=0.5).read_usage()
        reqs = [json.loads(l)["request"] for l in self.log_lines() if '"control_request"' in l]
        self.assertIn({"subtype": "get_usage", "skip_behaviors": True}, reqs); self.assertTrue(s.health.ok)
    async def test_null_report_classified_without_get_usage(self):
        s = await self.helper("null-report").read_usage()
        self.assertEqual(s.health.code, "rate-limited"); self.assertNotIn("get_usage", self.log_text())
    async def test_usage_timeout_is_unavailable(self):
        s = await self.helper("silent", usage_timeout=0.3).read_usage()
        self.assertEqual(s.health.code, "unavailable"); self.assertNotIn("get_usage", self.log_text())
    async def test_model_turn_disables_command(self):
        h = self.helper("model-turn", usage_timeout=0.5); await h.read_usage(); await h.read_usage()
        self.assertIs(self.capabilities()["usage_command"], False); self.assertEqual(self.log_text().count("/usage"), 1)
    async def test_leaky_init_stops_helper(self):
        p = self.provider("leaky-init"); s = await p.read()
        self.assertEqual(s.health, Health(False, "unavailable", "Claude Code loaded your plugins or MCP servers for the background check, so Tokenoia stopped using it."))
        self.assertIs(self.capabilities()["isolation_ok"], False); await p.read(); self.assertEqual(self.starts(), 1)
    def test_parse_lockout(self):
        self.assertEqual(parse_lockout("rate limited until 3:14am", datetime(2026, 11, 28, 1, 30, tzinfo=BERLIN), BERLIN), datetime(2026, 11, 28, 3, 14, tzinfo=BERLIN))
        self.assertEqual(parse_lockout("until 15:14", datetime(2026, 11, 28, 16, 0, tzinfo=BERLIN), BERLIN), None)
        self.assertEqual(parse_lockout("rate limited until 15:14", datetime(2026, 11, 28, 16, 0, tzinfo=BERLIN), BERLIN), datetime(2026, 11, 28, 17, 0, tzinfo=BERLIN))
    @unittest.skipUnless(LOCKOUT_TXT.exists(), "Phase 0 recorded no lockout")
    def test_recorded_lockout_text(self):
        self.assertEqual(classify_claude_error(LOCKOUT_TXT.read_text(), T0, BERLIN).code, "rate-limited")
    async def test_lockout_respected(self):
        p = self.provider("lockout"); s = await p.read(); self.assertEqual(s.health.code, "rate-limited")
        self.assertEqual((await p.read()).windows, ()); self.assertEqual(self.starts(), 1)
    async def test_stop_never_sigkill(self):
        h = self.helper("slow-exit"); await h.start(); self.assertTrue(await h.stop()); self.assertEqual(h.returncode, 0)
    async def test_stubborn_child_is_never_killed(self):
        with patch("tokenoia.providers.claude_helper.STOP_TIMEOUT", 0.2):
            p = self.provider("stubborn", mode="on-demand"); await p.read()
            s = await p.read(); self.assertEqual((s.health.code, self.starts()), ("unavailable", 1))
            with self.assertRaises(HelperBusy): await self.helper("ok").start()
            await p.close(); self.assertIn("SIGTERM", self.log_text())
        await self.helper("ok").start()   # succeeds: the lock was released when the child exited
    async def test_single_instance(self):
        a, b = self.helper("ok"), self.helper("ok"); await a.start()
        with self.assertRaises(HelperBusy): await b.start()
    async def test_concurrent_reads_are_serialized(self):
        p = self.provider("ok"); a, b = await asyncio.gather(p.read(), p.read())
        self.assertTrue(a.health.ok and b.health.ok); self.assertEqual(self.starts(), 1)
    async def test_on_demand_spawns_per_read(self):
        p = self.provider("ok", mode="on-demand"); await p.read(); await p.read(); self.assertEqual(self.starts(), 2)
    async def test_no_binary(self):
        s = await self.provider("ok", resolve=lambda: None).read()
        self.assertEqual(s.health, Health(False, "no-binary", "Claude Code isn't installed, or Tokenoia can't find it."))
    async def test_below_floor(self):
        s = await self.provider("ok", resolve=lambda: FoundBinary(FAKE_CLAUDE, (2, 1, 300), "npm")).read()
        self.assertEqual(s.health, Health(False, "update-claude", "Update Claude Code to 2.1.329 or newer.")); self.assertEqual(self.starts(), 0)
    async def test_helper_reresolves_missing_binary(self):   # Review Focus 2
        s = await self.provider("ok", first_binary=self.tmp / "gone/claude").read(); self.assertTrue(s.health.ok); self.assertEqual(self.resolve_calls, 2)
    async def test_logs_carry_no_account_data(self):
        with self.assertLogs("tokenoia", "DEBUG") as cm: await self.provider("ok").read()
        text = "\n".join(cm.output); self.assertNotIn("@", text)
        self.assertEqual([v for v in self.fixture_ids("initialize_response.json") if v in text], [])
    def test_classify_errors(self):
        now = datetime(2026, 11, 28, 1, 0, tzinfo=BERLIN)
        self.assertEqual(classify_claude_error("HTTP 401 unauthorized", now, BERLIN).code, "sign-in-claude")
        self.assertEqual(classify_claude_error("403 forbidden", now, BERLIN).message, "Claude blocked the request (HTTP 403: region or network).")
        self.assertEqual(classify_claude_error("API Error: 429 Too Many Requests", now, BERLIN),
                         Health(False, "rate-limited", "Claude is limiting usage checks. Tokenoia will try again at Sat 28 Nov 02:00.", datetime(2026, 11, 28, 2, 0, tzinfo=BERLIN)))
        self.assertEqual(classify_claude_error("boom", now, BERLIN).message,
                         "Claude usage is unavailable right now. Tokenoia will keep retrying; run tokenoia status for details.")
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_claude_helper -v`
Expected: ERROR `ModuleNotFoundError`

- [ ] **Step 3: Implement the helper, the provider and the fake peer**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `make test && make test-integration`
Expected: PASS (once Task 15 exists, this runs its `test_claude_on_glib_loop`, which skips only while this task's `claude_provider` module is missing)

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: headless Claude Code helper and provider"
```

### Task 12: Snapshot history and cadences

**Files:**
- Create: `src/tokenoia/scheduler.py`
- Modify: `src/tokenoia/model.py` (snapshot serialisation), `src/tokenoia/store.py` (migration 4: `snapshots`, `samples`, `meta`)
- Test: `tests/test_scheduler.py`, `tests/test_store_snapshots.py`

**Interfaces:**
- Consumes: `Config` (Task 5: `role`, `claude_interval_minutes`, `claude_helper_mode`); the model and the store.
- Produces, in `scheduler`:
  - `Cadence(claude: timedelta, codex_active: timedelta, codex_idle: timedelta, codex_details: timedelta)`;
  - `cadence_for(config: Config) -> Cadence`;
  - `manual_refresh_gap(config: Config) -> timedelta`;
  - `Backoff(base: timedelta, cap: timedelta = timedelta(minutes=60), initial: timedelta | None = None)` with `failure() -> timedelta` and `reset() -> None`;
  - `codex_is_active(samples: Sequence[tuple[datetime, float]], now: datetime) -> bool`.
- Produces, in `model`: `snapshot_to_dict(s: ProviderSnapshot, include_account: bool = True) -> dict` and `snapshot_from_dict(d: dict) -> ProviderSnapshot`. Datetimes go through `to_iso`; enums are stored as their values. Every field round-trips (datetimes to whole seconds), including `source`, `Health.retry_at` and `Health.since`.
- Produces, in `store`:
  - `add_snapshot(s: ProviderSnapshot) -> None`: always stores the snapshot JSON, and one sample row per window only when `s.health.ok`;
  - `latest_snapshot(provider: Provider, healthy_only: bool = False) -> ProviderSnapshot | None`: the newest snapshot, or the newest healthy one, ordered by `taken_at` and then insertion (`ORDER BY taken_at DESC, id DESC`), so the later of two snapshots with the same `taken_at` wins;
  - `history(provider: Provider, window_key: str, since: datetime) -> list[tuple[datetime, float]]`;
  - `get_meta(key: str) -> str | None` and `set_meta(key: str, value: str) -> None`;
  - `prune(now: datetime) -> None`.

**Cadences (pinned)**
- Primary: claude `max(5 min, claude_interval_minutes)` in `long-lived` mode and `max(15 min, claude_interval_minutes)` in `on-demand` mode; codex_active 60 s, codex_idle 5 min, codex_details 30 min.
- Secondary, in either mode: claude 30 min, codex_active = codex_idle = 5 min, codex_details 30 min.
- `manual_refresh_gap`: 2 min in `long-lived` mode, 15 min in `on-demand` mode (where every Claude read spawns a helper).

**Other rules (pinned)**
- `Backoff.failure()` doubles the delay, starting from `base` and capped at `cap`. With `initial` (the delay of the last failure before a restart, which Task 17 reads off the stored snapshot), the delay starts from `initial` instead, so the first `failure()` returns `min(2 * initial, cap)`. `reset()` goes back to `base`.
- Active: the latest change between two consecutive samples happened within the last 10 minutes.
- Meta keys: `last_read_started:claude`, `last_read_started:codex` and `last_full_read:codex`, each holding a `to_iso` value. Task 17 writes them.
- `prune(now)`:
  - deletes samples and snapshots older than 90 days;
  - for samples between 7 and 90 days old, keeps the last sample of each provider, window and UTC hour;
  - for snapshots older than 7 days, keeps the last one of each provider and UTC hour;
  - never deletes a provider's latest snapshot.

- [ ] **Step 1: Write the failing tests.** Fixtures: `S1`, `S2` and `S3` are healthy Codex snapshots with `codex:10080` at 47, 48 and 50 %, taken at `T0`, `T0 + 1 min` and `T0 + 2 min` (whole seconds). `BAD = replace(S3, taken_at=T0 + timedelta(minutes=3), health=Health(False, "unavailable", "Codex usage is unavailable (HTTP 503).", T0 + timedelta(hours=1), T0 + timedelta(minutes=3)))` keeps its windows.

```python
class SchedulerTest(unittest.TestCase):
    def test_primary(self):
        self.assertEqual(cadence_for(Config(claude_helper_mode="long-lived")), Cadence(timedelta(minutes=10), timedelta(seconds=60), timedelta(minutes=5), timedelta(minutes=30)))
    def test_clamp(self): self.assertEqual(cadence_for(Config(claude_interval_minutes=2, claude_helper_mode="long-lived")).claude, timedelta(minutes=5))
    def test_on_demand(self):
        self.assertEqual(cadence_for(Config(claude_helper_mode="on-demand")).claude, timedelta(minutes=15))
        self.assertEqual(cadence_for(Config(claude_helper_mode="on-demand", claude_interval_minutes=20)).claude, timedelta(minutes=20))
    def test_secondary(self):
        for mode in ("long-lived", "on-demand"):
            self.assertEqual(cadence_for(Config(role="secondary", claude_helper_mode=mode)), Cadence(timedelta(minutes=30), timedelta(minutes=5), timedelta(minutes=5), timedelta(minutes=30)))
    def test_manual_refresh_gap(self):
        self.assertEqual(manual_refresh_gap(Config(claude_helper_mode="long-lived")), timedelta(minutes=2))
        self.assertEqual(manual_refresh_gap(Config(claude_helper_mode="on-demand")), timedelta(minutes=15))
    def test_backoff(self):
        b = Backoff(timedelta(minutes=10))
        self.assertEqual([b.failure() for _ in range(4)], [timedelta(minutes=m) for m in (20, 40, 60, 60)])
        b.reset(); self.assertEqual(b.failure(), timedelta(minutes=20))
    def test_backoff_seeded_after_restart(self):
        b = Backoff(timedelta(minutes=10), initial=timedelta(minutes=20))   # the delay of the last failure before the restart
        self.assertEqual([b.failure(), b.failure()], [timedelta(minutes=40), timedelta(minutes=60)])
        b.reset(); self.assertEqual(b.failure(), timedelta(minutes=20))
    def test_codex_active(self):
        now = T0
        self.assertTrue(codex_is_active([(now - timedelta(minutes=11), 40.0), (now - timedelta(minutes=1), 41.0)], now))
        self.assertFalse(codex_is_active([(now - timedelta(minutes=20), 40.0), (now - timedelta(minutes=15), 41.0), (now - timedelta(minutes=1), 41.0)], now))

class StoreSnapshotsTest(unittest.TestCase):
    def test_roundtrip(self):
        self.store.add_snapshot(S1); self.store.add_snapshot(BAD)
        self.assertEqual(self.store.latest_snapshot(Provider.CODEX), BAD)
        self.assertEqual(self.store.latest_snapshot(Provider.CODEX, healthy_only=True), S1)
        self.assertIsNone(self.store.latest_snapshot(Provider.CLAUDE))
    def test_history(self):
        for s in (S1, S2, S3, BAD): self.store.add_snapshot(s)   # BAD adds no sample
        self.assertEqual(self.store.history(Provider.CODEX, "codex:10080", T0 - timedelta(days=1)), [(S1.taken_at, 47.0), (S2.taken_at, 48.0), (S3.taken_at, 50.0)])
    def test_meta(self):
        self.assertIsNone(self.store.get_meta("last_read_started:claude"))
        self.store.set_meta("last_read_started:claude", "2026-11-28T10:00:00Z"); self.store.set_meta("last_read_started:claude", "2026-11-28T10:10:00Z")
        self.assertEqual(self.store.get_meta("last_read_started:claude"), "2026-11-28T10:10:00Z")
    def test_prune(self):
        # NOW = T0. Codex snapshots, each with its sample: one at NOW - 100 d, every 10 min from NOW - 10 d to NOW - 10 d + 1 h 50 min,
        # and every 10 min from NOW - 1 d to NOW - 1 d + 50 min. Claude: one snapshot at NOW - 100 d.
        # After prune(NOW): the Codex samples and snapshots left are NOW - 10 d + 50 min, NOW - 10 d + 1 h 50 min and the 6 from NOW - 1 d;
        # the Claude snapshot is kept (its provider's latest) and its sample is gone.
        ...
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_scheduler tests.test_store_snapshots -v`
Expected: ERROR `ModuleNotFoundError: No module named 'tokenoia.scheduler'`

- [ ] **Step 3: Implement `scheduler.py`, the serialisation helpers and migration 4**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `make test`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: snapshot history and polling cadences"
```

### Task 13: Reset sentinel and event notifications

**Files:**
- Create: `src/tokenoia/sentinel.py`
- Modify: `src/tokenoia/store.py` (migration 5: `events`)
- Test: `tests/test_sentinel.py`

**Interfaces:**
- Consumes: the model types, including `Health.since` (Task 2); `format_local`, `format_utc` and `to_iso` (Task 1); `Notification` (Task 3).
- Produces:
  - `cycle(w: Window) -> str`;
  - `Sentinel(thresholds: tuple[int, ...] = (80, 95))`, with `observe(prev: ProviderSnapshot | None, cur: ProviderSnapshot, new_credits: Sequence[Credit] = (), prev_ok: ProviderSnapshot | None = None, first_inventory: bool = False) -> list[Event]`. `prev` is the provider's latest stored snapshot and `prev_ok` its latest healthy one; Task 17 loads both before the read. The sentinel keeps only pending early-reset candidates in memory.
  - `event_notification(event: Event, tz: tzinfo | None = None) -> Notification | None`: `Notification(event.key, title, body)`, or None when `event.notify` is False.
  - In the store: `add_event(e: Event) -> None` and `list_events(since: datetime) -> list[Event]` (oldest first).

**Rules (pinned).** A window's identity is its provider, account, plan and window key. Window rules compare `prev_ok` with `cur` and run only when `cur.health.ok`; in them, `prev` is `prev_ok`'s window with the same identity. Health rules compare `prev.health` with `cur.health`, and a None `prev` counts as ok. "Credits fell" means both `credits_available` values are known and the later one is lower.
- **Cycle:** `cycle(w)` is `to_iso` of `w.resets_at` rounded to the nearest hour (half past rounds up), or `"none"`.
- **Thresholds and limit reached:** the levels are the thresholds, plus 100 for `limit-reached`. A level `t` fires when, in the same cycle, `prev.used < t <= cur.used`, or, with no `prev` in this cycle, `cur.used >= t`. When one observation crosses several levels, each gets an event and only the highest has notify True.
- **Scheduled reset:** `prev.resets_at` is set, `cur.taken_at >= prev.resets_at` and `cur.used < prev.used`. It notifies for WEEKLY windows, and for any window whose ended cycle reached its limit (`prev.used >= 100`, or `prev_ok.extra` has `rate_limit_reached_type`). Otherwise notify is False.
- **Codex drift:** when `used <= 1` in both readings, a change of `resets_at` is not an event.
- **Drops** (limit change and early reset) are ignored when the account or plan changed, or when `cur.data_as_of` is None or older than `prev_ok.data_as_of`.
- **Limit change:** at least 2 windows present in both snapshots, every one dropped and still above 1 %, their cur/prev ratios between 0.1 and 0.9 and within 0.10 of each other, and credits did not fall. That emits one `limit-change` (notify False) and no candidate. A drop to 1 % or less is never a limit change.
- **Early-reset candidate:** otherwise, the windows with `prev.resets_at` set and `cur.taken_at < prev.resets_at - 2 min` that fell by 10 points or more, or to `<= 1` from `>= 3` (Codex) or `>= 2` (Claude), form one candidate for this snapshot. A provider has at most one pending candidate: observations while it is pending, and the one that settles it, start no new one.
- **Confirmation:** a later healthy observation where a dropped window is missing, or above its candidate value + 2, is a rebound and emits one `early-reset-glitch` (notify False). Otherwise the first healthy observation at least 60 s after the candidate emits one `early-reset` (notify True). It is labelled with the dropped WEEKLY window, or else the window with the largest drop, and `detail = {"classification": ..., "label": <label of the labelled window>, "windows": [{"key", "label", "from", "to"}, ...]}` lists every dropped window. A change of account or plan discards the candidate without an event.
- **Classification:** `redeemed` when credits fell between the snapshot before the drop and the confirming one; `partial` when the dropped windows are all FIVE_HOUR, or all MODEL_WEEKLY; otherwise `global`.
- **Credits:** each new credit whose status is `available` emits `new-credit`, with notify True, or False when `first_inventory` is set (the credits table was empty before this read). On the first inventory, when at least one new credit is available, the sentinel also emits one `credit-inventory` event (notify True) with `detail = {"count": <number of available new credits>, "next_expires_at": <to_iso of the earliest expires_at among them, or None>}`.
- **Health:** before it stores an unhealthy snapshot, the Service sets `health.since` to `prev.health.since` when `prev` has the same code, otherwise to `cur.taken_at` (Task 17).
  - `source-problem` (notify True) fires once per episode `(code, since)`: at the episode's first read for `no-binary` and codes starting with `sign-in-` or `update-`; for other codes, at the first read where the same code has persisted for 2 consecutive reads or 15 min.
  - `source-recovered` (notify False) fires when `cur.health.ok` and `prev.health` was not. It uses `prev.health`'s code and since.

**Keys (pinned).** `p` is the provider value, `key` the window key, `cycle` the cycle of `cur`'s window and `prev_cycle` that of `prev`.
- threshold `f"threshold:{p}:{key}:{cycle}:{t}"`; limit-reached `f"limit-reached:{p}:{key}:{cycle}"`; scheduled-reset `f"scheduled-reset:{p}:{key}:{prev_cycle}"`.
- early-reset `f"early-reset:{p}:{to_iso(candidate.taken_at)}"`; early-reset-glitch `f"early-reset-glitch:{p}:{to_iso(candidate.taken_at)}"`; limit-change `f"limit-change:{p}:{to_iso(cur.taken_at)}"`.
- new-credit `f"new-credit:{credit.id}"`; credit-inventory `f"credit-inventory:{p}"`; source-problem and source-recovered `f"{kind}:{p}:{code}:{to_iso(health.since)}"`.

**Copy (pinned).** `P` is the provider's display name and `label` the window label. Every event's detail carries what `event_notification` needs: label, used, resets_at, and the credit's title and expiry.
- threshold: title `f"{P} {label.lower()} limit at {round(used)} %"`, body `f"It resets {local} ({utc})."`. When `resets_at` is None, the body is `"No reset time reported."`.
- limit-reached: title `f"{P} {label.lower()} limit reached"`, with the same body.
- early-reset: title `f"{P} {label.lower()} limit was reset early"`, body `f"Usage went from {round(prev)} % to {round(cur)} % ({why})."`, from the value before the drop to the confirming value. `why` is:
  - redeemed: `"a reset credit was used"`; partial: `"a partial reset"`;
  - global: `"no credit was used, so this looks like a reset by Codex"` for Codex, and `"this looks like a reset by Claude, or a free reset you redeemed"` for Claude.
- scheduled reset: title `f"{P} {label.lower()} limit is back"` when the ended cycle reached its limit, otherwise `f"{P} weekly limit has reset"`; body `f"You're at {round(cur)} % again."`.
- new-credit: title `"New Codex reset credit"`, body `f"{title or 'A reset credit'} expires {local} ({utc})."`, or `"It doesn't expire."`.
- credit-inventory: title `f"{count} unused Codex reset credits"` (`"1 unused Codex reset credit"` when count is 1); body `f"The next expires {local} ({utc})."` from next_expires_at (`f"It expires {local} ({utc})."` when count is 1), or `"None of them expire."` (`"It doesn't expire."` when count is 1) when next_expires_at is None.
- source-problem: title `f"Tokenoia can't read {P} usage"`, body `health.message`.

- [ ] **Step 1: Write the failing tests.** Helpers: `snap(provider, windows=[(key, kind, used, resets_at)], at, account="a", plan="plus", credits_available=None)`, healthy, with `data_as_of=at`; `bad(code, at, since=None)`, an unhealthy Codex snapshot with `windows=()` and `Health(False, code, "Codex usage is unavailable (HTTP 503).", since=since or at)`; `R = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)`; `WEEK = timedelta(days=7)`; `ok(at) = snap(CODEX, [], at)`; `T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)`. In the comments, `a → b → c` are readings 10 min apart from `T0`, weekly windows reset at `R` and 5-hour windows at `T0 + 3 h`, unless the comment gives other values; each step calls `observe(previous, current, prev_ok=<latest healthy reading so far>)`.

```python
class SentinelTest(unittest.TestCase):
    def test_thresholds_once_per_cycle(self): ...   # weekly 70 → 81 → 83 → 96: thresholds 80 (key "threshold:codex:codex:10080:2026-12-03T12:00:00Z:80") and 95, once each; then 85 % at R + 5 min with resets_at R + WEEK: threshold 80 again, beside a scheduled-reset
    def test_jump_notifies_highest_only(self):
        a = snap(CODEX, [("codex:10080", WEEKLY, 70, R)], T0); b = snap(CODEX, [("codex:10080", WEEKLY, 96, R)], T0 + timedelta(minutes=10))
        events = self.s.observe(a, b, prev_ok=a)
        self.assertEqual(sorted((e.key, e.notify) for e in events), [("threshold:codex:codex:10080:2026-12-03T12:00:00Z:80", False), ("threshold:codex:codex:10080:2026-12-03T12:00:00Z:95", True)])
        self.assertEqual([event_notification(e, BERLIN).title for e in events if e.notify], ["Codex weekly limit at 96 %"])
    def test_limit_reached_once(self): ...          # 96 → 100 → 104: one limit-reached, notify True, key "limit-reached:codex:codex:10080:2026-12-03T12:00:00Z"; a first reading (prev and prev_ok None) at 101 %: thresholds 80 and 95 with notify False, limit-reached with notify True
    def test_resets_at_jitter_keeps_cycle(self):
        a = snap(CODEX, [("codex:10080", WEEKLY, 85, R + timedelta(seconds=59))], T0); b = snap(CODEX, [("codex:10080", WEEKLY, 86, R + timedelta(minutes=1))], T0 + timedelta(minutes=10))
        self.assertEqual(self.s.observe(a, b, prev_ok=a), []); self.assertEqual(cycle(b.windows[0]), "2026-12-03T12:00:00Z")
    def test_scheduled_weekly_reset_notifies(self):
        prev = snap(CODEX, [("codex:10080", WEEKLY, 90, R)], R - timedelta(hours=1)); cur = snap(CODEX, [("codex:10080", WEEKLY, 0, R + WEEK)], R + timedelta(minutes=5))
        [e] = self.s.observe(prev, cur, prev_ok=prev)
        self.assertEqual((e.kind, e.key, e.notify), ("scheduled-reset", "scheduled-reset:codex:codex:10080:2026-12-03T12:00:00Z", True))
    def test_two_weekly_resets_both_notify(self): ...   # 90 % (resets_at R) at R - 1 h → 0 % (resets_at R + WEEK) at R + 5 min → 90 % (resets_at R + WEEK) at R + WEEK - 1 h → 0 % (resets_at R + 2 * WEEK) at R + WEEK + 5 min: two scheduled-reset events, both notify True, keys ending ":2026-12-03T12:00:00Z" and ":2026-12-10T12:00:00Z"
    def test_limit_is_back(self): ...               # 5h at 100 % at T0 → 0 % at T0 + 3 h 5 min: scheduled-reset, notify True, title "Codex 5-hour limit is back", body "You're at 0 % again."; the same from 60 %: notify False
    def test_early_reset_confirmed(self):
        a = snap(CODEX, [("codex:10080", WEEKLY, 68, R)], T0); b = snap(CODEX, [("codex:10080", WEEKLY, 0, R)], T0 + timedelta(minutes=10))
        c = snap(CODEX, [("codex:10080", WEEKLY, 1, R)], T0 + timedelta(minutes=20))
        self.assertEqual(self.s.observe(a, b, prev_ok=a), []); [e] = self.s.observe(b, c, prev_ok=b)
        self.assertEqual((e.kind, e.key, e.detail["classification"]), ("early-reset", "early-reset:codex:2026-11-28T10:10:00Z", "global"))
        n = event_notification(e, BERLIN)
        self.assertEqual((n.title, n.body), ("Codex weekly limit was reset early", "Usage went from 68 % to 1 % (no credit was used, so this looks like a reset by Codex)."))
    def test_rebound_is_glitch(self): ...           # 68 → 0 → 66: exactly one event, early-reset-glitch with notify False, key "early-reset-glitch:codex:2026-11-28T10:10:00Z"
    def test_redeemed(self): ...                    # Plus, 5h 70 → 0 → 0 and weekly 47 → 0 → 0, credits_available 2 → 1 → 1: one early-reset, "redeemed", window_key "codex:10080", detail windows codex:300 and codex:10080, body "Usage went from 47 % to 0 % (a reset credit was used)."
    def test_full_reset_is_global(self): ...        # the same with credits_available 2 → 2 → 2: "global"; Claude session 70 → 0 → 0 and weekly_all 47 → 0 → 0: body ends "(this looks like a reset by Claude, or a free reset you redeemed)."
    def test_pro_single_weekly_is_global(self): ... # plan "pro", weekly 60 → 0 → 0: one early-reset, "global"
    def test_partial_5h_only(self): ...             # 5h 70 → 0 → 0, weekly 47 throughout: "partial"
    def test_limit_change(self): ...                # 5h 60 → 30 → 30 and weekly 40 → 20 → 20: one limit-change, notify False, key "limit-change:codex:2026-11-28T10:10:00Z", and no early-reset
    def test_error_between_reads_still_confirms(self): ...   # weekly 68 → bad("unavailable") → 0 → 1: the last step gives one early-reset
    def test_account_change_ignored(self): ...      # account "a" → "b" with a drop: no events
    def test_codex_drift_ignored(self): ...         # used 0 → 0 while resets_at moves: no events
    def test_missing_window_no_carry(self): ...     # window absent in cur: no events for it
    def test_gap_past_resets_at_is_scheduled_not_early(self):   # Review Focus 1
        prev = snap(CODEX, [("codex:300", FIVE_HOUR, 80, T0 + timedelta(hours=2))], T0); cur = snap(CODEX, [("codex:300", FIVE_HOUR, 2, T0 + timedelta(hours=12))], T0 + timedelta(hours=10))
        self.assertEqual([e.kind for e in self.s.observe(prev, cur, prev_ok=prev)], ["scheduled-reset"])
    def test_new_credit(self): ...                  # new_credits=[cr-1] (Task 3's credit, expiring 2026-12-02 20:30:53 UTC): one new-credit, notify True, key "new-credit:cr-1", body contains "(20:30 UTC)", and no credit-inventory event. With first_inventory=True and new_credits=[cr-1, cr-2 (available, expiring later)]: both new-credit events have notify False, plus one credit-inventory event, notify True, key "credit-inventory:codex", whose event_notification(e, BERLIN) has title "2 unused Codex reset credits" and body "The next expires Wed 02 Dec 21:30 (20:30 UTC)."
    def test_health_events(self): ...               # ok(T0) → bad("sign-in-codex", T0 + 1 min) → bad("sign-in-codex", T0 + 2 min, since=T0 + 1 min) → ok(T0 + 3 min): source-problem (notify True, key "source-problem:codex:sign-in-codex:2026-11-28T10:01:00Z"), then source-recovered (notify False)
    def test_flapping_problem_is_silent(self): ...  # ok(T0) → bad("unavailable", T0 + 2 min) → ok(T0 + 4 min) → bad("unavailable", T0 + 6 min): no event with notify True
    def test_problem_episodes(self): ...            # bad("unavailable", T0) → bad("unavailable", T0 + 10 min, since=T0): one source-problem, key "source-problem:codex:unavailable:2026-11-28T10:00:00Z"; a new Sentinel given that reading and bad("unavailable", T0 + 20 min, since=T0) returns []; the same two readings a day later: one more, key "source-problem:codex:unavailable:2026-11-29T10:00:00Z"

class StoreEventsTest(unittest.TestCase):          # setUp: self.store = Store(Path(tmpdir) / "t.db"); tearDown closes it
    def test_add_and_list_events(self):
        before = Event("new-credit", CODEX, None, T0 - timedelta(minutes=1), {"title": None, "expires_at": None}, "new-credit:cr-0", False)
        e1 = Event("threshold", CODEX, "codex:10080", T0 + timedelta(minutes=1), {"label": "Weekly", "used": 81.0, "resets_at": "2026-12-03T12:00:00Z"},
                   "threshold:codex:codex:10080:2026-12-03T12:00:00Z:80", True)
        e2 = Event("new-credit", CODEX, None, T0 + timedelta(minutes=2), {"title": "Referral reset", "expires_at": "2026-12-02T20:30:53Z"}, "new-credit:cr-1", False)
        for e in (e2, before, e1): self.store.add_event(e)
        self.assertEqual(self.store.list_events(T0), [e1, e2])   # oldest first, every field equal (detail and notify included); the event before T0 is left out
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_sentinel -v`
Expected: ERROR `ModuleNotFoundError: No module named 'tokenoia.sentinel'`

- [ ] **Step 3: Implement `sentinel.py` and migration 5**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `make test`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: reset sentinel with confirmed early-reset detection"
```

### Task 14: Two machines: roles and the shared folder

**Files:**
- Create: `src/tokenoia/shared.py`
- Modify: `src/tokenoia/store.py` (`export_sync_items`, `apply_sync_item`), `src/tokenoia/service.py` (gating, startup hold, heartbeat, sync)
- Test: `tests/test_shared.py`

**Interfaces:**
- Consumes: `Config` and `Service` (Task 5); the store: offers (Task 2), and from Task 3 `record_sent(keys, at, shared)`, `snooze(key, until)` and the `clear_snooze(key, at)` tombstone.
- Produces:
  - `SHARED_FILE = "tokenoia-shared.json"`, `HEARTBEAT_EVERY = timedelta(minutes=5)`, `HEARTBEAT_STALE = timedelta(minutes=15)`, `STARTUP_HOLD = timedelta(minutes=2)`, `SENT_KEEP = timedelta(days=30)`;
  - `SharedItem(kind: str, id: str, data: dict, updated_at: datetime, machine_id: str, deleted: bool = False)`, where `kind` is one of `offer`, `sent`, `snooze`;
  - `SharedDoc(items: dict[tuple[str, str], SharedItem], heartbeats: dict[str, tuple[str, datetime]])`;
  - `merge(a: SharedDoc, b: SharedDoc) -> SharedDoc`;
  - `read_shared(path: Path) -> SharedDoc | None`: None when the file is missing or doesn't parse;
  - `write_shared(path: Path, doc: SharedDoc, machine_id: str) -> None`;
  - `should_notify(config: Config, doc: SharedDoc | None, now: datetime) -> bool`;
  - `SharedSync(folder: Path, store: Store, machine_id: str, role: str, clock: Clock)` with `pull() -> int` (local items changed), `push() -> None` and `beat() -> None`, and a read-only `doc: SharedDoc | None`: the last merged document (the file plus conflict copies plus this machine's heartbeat), updated by `pull()`, `push()` and `beat()`, and None until a file has been read or built;
  - in the store: `export_sync_items() -> list[SharedItem]` (offers and snoozes, each with their tombstones, plus the sent keys recorded with `shared=True`) and `apply_sync_item(item: SharedItem) -> bool` (applies only when newer, and honours tombstones);
  - in the service: `Service.__init__` gains a keyword-only `shared: SharedSync | None = None`.

**File format (pinned)**

```json
{"version": 1,
 "items": [{"kind": "offer", "id": "a1b2c3d4", "data": {"provider": "claude", "title": "…", "expires_at": "…Z", "link": "…", "used": false, "source": "user"},
            "updated_at": "…Z", "machine_id": "…", "deleted": false},
           {"kind": "sent", "id": "offer:a1b2c3d4:72h", "data": {"at": "…Z"}, "updated_at": "…Z", "machine_id": "…", "deleted": false},
           {"kind": "snooze", "id": "credit:cr-1:24h", "data": {"until": "…Z"}, "updated_at": "…Z", "machine_id": "…", "deleted": false}],
 "heartbeats": {"<machine_id>": {"role": "primary", "at": "…Z"}}}
```

**Rules (pinned)**
- **Merge:** last writer wins per `(kind, id)`, by `updated_at`; on a tie, the larger `machine_id` wins. For heartbeats, keep the newest per machine.
- **Item times:** an offer uses its own `updated_at`, a sent key its `at`, a snooze `until - 1 h` (when the 1 h snooze was set), and a snooze tombstone the `at` given to `clear_snooze`. The store exports Task 3 rows with an empty `machine_id`, and `SharedSync` fills in its own.
- **`write_shared`:** write to `path.with_name(f".{SHARED_FILE}.{machine_id}.tmp")`, `fsync`, then `os.replace`.
- **`pull()`:** merge the file with every conflict copy in the folder: `tokenoia-shared.sync-conflict-*.json` and `tokenoia-shared (*conflicted copy*).json`. Copies that don't parse are skipped, and none is deleted. Apply each item, then `push()`.
- **`push()`:** build `merge(read_shared(file) or an empty doc, the local export plus this machine's last heartbeat)`, drop `sent` items older than 30 days, and write the result only when it differs from the file.
- **`beat()`:** set this machine's heartbeat to `(role, now)`, then `push()`.
- **`should_notify`:**
  - `mute_notifications` → False;
  - primary → True;
  - secondary without a shared folder → True;
  - secondary with a shared folder → True only when there is no primary heartbeat, or the newest one is more than 15 minutes old.
- **Gating, for every notification:**
  - with `mute_notifications`, send nothing and record the keys with `shared=False`, so they never reach the file;
  - otherwise, when `should_notify(config, shared.doc if shared else None, now)` is False (another machine is primary), send nothing, record nothing and push nothing. Each later tick evaluates the notification again, so the secondary takes over once the primary's heartbeat is stale.
- The Service runs every shared-folder step through `shared` and builds nothing itself. `run_service` builds `SharedSync(config.shared_folder, store, machine_id, config.role, clock)` when `shared_folder` is set. `ServiceSharedTest` passes `shared=SharedSync(self.dir, self.store, "m1", role, self.clock)` together with `Config(role=role, shared_folder=self.dir)`, and `test_primary_holds_after_startup` calls that object's `pull()`.
- **Service, when `shared_folder` is set:**
  - at construction, `pull()`. A primary then holds notifications until 2 min after construction, gated as above. Task 17 repeats both steps after a detected resume;
  - `pull()` on `Gio.FileMonitor` changes in the folder to the file or a conflict copy, debounced by 2 s;
  - `push()` at the end of every tick;
  - `beat()` every 5 minutes (checked at each tick), primary only.

- [ ] **Step 1: Write the failing tests**

```python
class SharedTest(unittest.TestCase):     # self.path = self.dir / SHARED_FILE; self.sync = SharedSync(self.dir, self.store, "m1", "primary", self.clock)
    def test_lww_per_item(self): ...                   # local used=False @10:00 (m1), remote used=True @10:05 (m2) → merged used True
    def test_tie_breaks_on_machine_id(self): ...       # same updated_at: m2 beats m1
    def test_tombstone_newer_wins(self): ...           # remote deleted @10:06 → merged deleted
    def test_atomic_write(self):
        write_shared(self.path, DOC, "m1"); write_shared(self.path, DOC, "m1")
        self.assertIsNotNone(read_shared(self.path)); self.assertEqual(list(self.path.parent.glob("*.tmp")), [])
    def test_corrupt_shared_file_keeps_local(self):   # Review Focus 5
        self.path.write_text("{not json"); before = self.store.export_sync_items()
        self.assertIsNone(read_shared(self.path)); self.assertEqual(self.sync.pull(), 0); self.assertEqual(self.store.export_sync_items(), before)
    def test_should_notify(self):
        self.assertTrue(should_notify(Config(), None, T0))
        self.assertTrue(should_notify(Config(role="secondary"), None, T0))
        self.assertFalse(should_notify(Config(role="secondary", shared_folder=self.dir), doc_with_primary(T0 - timedelta(minutes=10)), T0))
        self.assertTrue(should_notify(Config(role="secondary", shared_folder=self.dir), doc_with_primary(T0 - timedelta(minutes=16)), T0))
        self.assertFalse(should_notify(Config(mute_notifications=True), None, T0))
    def test_pull_imports_and_push_exports(self): ...  # remote offer X → pull() == 1 and the store has X; local offer Y → push() → the file contains Y
    def test_sent_keys_shared(self): ...               # remote "sent" item for offer:a1b2c3d4:72h → after pull, store.is_sent(...) is True
    def test_muted_keys_stay_local(self):
        self.store.record_sent(["offer:a1b2c3d4:72h"], T0, shared=False); self.store.record_sent(["offer:a1b2c3d4:24h"], T0); self.sync.push()
        items = read_shared(self.path).items
        self.assertIn(("sent", "offer:a1b2c3d4:24h"), items); self.assertNotIn(("sent", "offer:a1b2c3d4:72h"), items)
    def test_snooze_tombstone_wins(self): ...
        # B snoozes credit:cr-1:24h until T0 + 1 h and pushes; A pulls, then clears it at T0 + 61 min; B pushes again without pulling;
        # A pulls → A's due_snoozes(T0 + 2 h) == []
    def test_lost_write_restored(self): ...
        # A pushes offer X; the file is then replaced by a doc holding only offer Y (B's copy won a sync conflict); after A's next pull() the file holds X and Y
    def test_conflict_copies_merged(self): ...
        # offer X only in "tokenoia-shared.sync-conflict-20261128-120000-ABCDEFG.json", offer Y only in "tokenoia-shared (m2's conflicted copy 2026-11-28).json"
        # → pull() == 2, both copies still exist, and the file holds X and Y
    def test_old_sent_items_pruned(self): ...          # local sent keys at T0 - 31 d and T0 - 29 d → after push() the file holds only the second

class ServiceSharedTest(unittest.TestCase):          # Service over offer(EXP) with FakeClock(EXP - 72 h), RecordingNotifier and shared_folder=self.dir
    def test_gated_secondary_records_nothing(self): ...
        # secondary; the file holds m2's primary heartbeat at now - 5 min → tick() == [], is_sent("offer:a1b2c3d4:72h") is False,
        # and the file has no sent item and no heartbeat from this machine; 11 min later (heartbeat 16 min old) tick() returns the 72 h reminder
    def test_primary_holds_after_startup(self): ...
        # primary: tick() right after construction == []; the file then gains m2's sent item for offer:a1b2c3d4:72h and pull() runs;
        # tick() 2 min later == [] (without m2's item, that tick returns the 72 h reminder)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_shared -v`
Expected: ERROR `ModuleNotFoundError`

- [ ] **Step 3: Implement `shared.py`, the store sync methods and the service wiring**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `make test`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: shared folder sync and primary/secondary notification hand-off"
```

### Task 15: State document and D-Bus API

**Files:**
- Create: `src/tokenoia/state_doc.py`, `src/tokenoia/dbus_api.py`
- Test: `tests/test_state_doc.py`, `itests/test_dbus_api.py`, `itests/test_glib_loop.py`

**Interfaces:**
- Consumes: `snapshot_to_dict` (Task 12); `Offer` and `Credit` (Task 2); for `test_glib_loop`, `CodexProvider` and `AppServerClient` (Task 8), `ClaudeProvider` and `ClaudeHelper` (Task 11), and their fake peers.
- Produces, in `state_doc`:
  - `build_state(snapshots: Mapping[Provider, ProviderSnapshot | None], credits: Sequence[Credit], offers: Sequence[Offer], warnings: Sequence[dict], role: str, now: datetime) -> dict`. The caller passes `store.list_credits()`. The Codex section's `credits` is that list, serialised like snapshot credits; its `credits_available` comes from the snapshot;
  - `write_state_json(path: Path, doc: dict) -> None`: atomic.
- Produces, in `dbus_api`:
  - `BUS_NAME = "io.github.tokenoia"`, `OBJECT_PATH = "/io/github/tokenoia"`, `INTERFACE = "io.github.tokenoia.Service1"`, `INTROSPECTION_XML`;
  - `ApiHandlers`, a Protocol with `get_snapshot() -> dict`, `get_history(provider: str, window_key: str, since: datetime) -> list[tuple[datetime, float]]`, `refresh(provider: str) -> tuple[bool, int]`, `async request_redeem(credit_id: str) -> dict`, `async confirm_redeem(attempt_id: str) -> dict` and `mark_offer_used(offer_id: str) -> bool`;
  - `DBusApi(connection: Gio.DBusConnection, handlers: ApiHandlers)` with `emit_snapshot_changed(doc: dict) -> None` and `emit_event(event: dict) -> None`.

**D-Bus methods and signals (pinned)**
- `GetSnapshot() → s`.
- `GetHistory(s provider, s window_key, x since_epoch) → s`: JSON `[[iso, used], ...]`.
- `Refresh(s provider) → (b accepted, i retry_after_s)`.
- `RequestRedeem(s credit_id) → s`: JSON `{"eligible": true, "attempt_id", "credit_title", "expires_text", "resets_text"}`, or `{"eligible": false, "reason"}`.
- `ConfirmRedeem(s attempt_id) → s`: JSON `{"outcome", "message"}`.
- Both redeem methods run their coroutine with `asyncio.get_running_loop().create_task` and answer through `invocation.return_value` when it finishes. Callers must use a timeout of at least 150 s (worst case: a restart before the fresh read, two consume timeouts, a restart before the re-read, and Task 17's full read).
- Handler errors map to D-Bus errors:
  - `KeyError` (an unknown or expired attempt) → `io.github.tokenoia.Error.UnknownAttempt`;
  - `NotImplementedError` (redeem is off: `[codex] redeem_enabled` is false, the Phase 1 default) → `io.github.tokenoia.Error.NotSupported`.
- `MarkOfferUsed(s offer_id) → b`.
- Signals: `SnapshotChanged(s json)` and `EventRaised(s json)`.
- Provider strings are `claude` and `codex`; anything else returns `org.freedesktop.DBus.Error.InvalidArgs`.

**State document (pinned).** A provider with no snapshot yet is `null`. The document never contains `account`.

```json
{"version": 1, "generated_at": "2026-11-28T10:00:00Z", "role": "primary",
 "providers": {"claude": {"health": {"ok": true, "code": "ok", "message": "", "retry_at": null, "since": null},
                          "plan": "max", "source": "usage_report", "taken_at": "…Z", "data_as_of": "…Z",
                          "windows": [{"key": "session", "kind": "5h", "label": "5-hour", "used_percent": 34.0,
                                       "resets_at": "…Z", "duration_minutes": 300, "is_headline": true}],
                          "credits_available": null, "credits": null, "extra": {}},
               "codex": null},
 "offers": [{"id": "a1b2c3d4", "provider": "claude", "title": "…", "expires_at": "…Z", "link": "…", "used": false}],
 "warnings": [{"code": "old-claude-copy", "message": "…"}]}
```

- [ ] **Step 1: Write the failing tests**

```python
class StateDocTest(unittest.TestCase):
    def test_doc_shape(self):
        doc = build_state({Provider.CLAUDE: S_CLAUDE, Provider.CODEX: None}, [], [OFFER], [], "primary", T0)
        self.assertEqual((doc["version"], doc["providers"]["codex"]), (1, None))
        self.assertEqual(set(doc["providers"]["claude"]["windows"][0]), {"key", "kind", "label", "used_percent", "resets_at", "duration_minutes", "is_headline"})
        self.assertNotIn("account", json.dumps(doc))
    def test_stored_credits_listed(self):
        doc = build_state({Provider.CLAUDE: None, Provider.CODEX: replace(S_CODEX, credits=None, credits_available=2)}, [CR1, CR2], [], [], "primary", T0)
        codex = doc["providers"]["codex"]
        self.assertEqual(([c["id"] for c in codex["credits"]], codex["credits_available"]), (["cr-1", "cr-2"], 2))
    def test_write_state_json_atomic(self):
        write_state_json(self.path, {"version": 1}); self.assertEqual(json.loads(self.path.read_text()), {"version": 1})
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])
```

`itests/test_dbus_api.py` runs under `dbus-run-session`. The `DBusApi` is exported on the default main context, with stub handlers that record calls. Test clients call from a dedicated thread with its own `GLib.MainContext` and connection (as Task 4's fake does), or with async Gio calls. Never use `call_sync` on the default context: the handler would not be dispatched. The redeem tests run their body inside `asyncio.run(..., loop_factory=lambda: GLibEventLoop(GLib.MainContext.default()))`. Clients address the API by the session connection's unique name (`Gio.bus_get_sync(Gio.BusType.SESSION, None).get_unique_name()`). The test never owns `io.github.tokenoia`, which `test_run_service` needs free later in the same `dbus-run-session`.
- `test_get_snapshot`: `GetSnapshot` returns the stub's document.
- `test_refresh_returns_tuple`: the stub returns `(False, 75)`, and so does the call.
- `test_invalid_provider`: `Refresh("gemini")` returns `InvalidArgs`.
- `test_get_history`: the stub's `get_history` returns `[(datetime(2026, 11, 28, 10, 0, tzinfo=UTC), 47.0)]`. `GetHistory("codex", "codex:10080", 1795860000)` returns the JSON `[["2026-11-28T10:00:00Z", 47.0]]`, and the stub received `("codex", "codex:10080", datetime(2026, 11, 28, 10, 0, tzinfo=UTC))`: `since` is an aware datetime. `GetHistory("gemini", "codex:10080", 1795860000)` returns `InvalidArgs`.
- `test_mark_offer_used`: the stub's `mark_offer_used` returns True for `"a1b2c3d4"` and False for any other id; `MarkOfferUsed("a1b2c3d4")` returns True and `MarkOfferUsed("deadbeef")` returns False.
- `test_signals`: after `emit_snapshot_changed(doc)`, a subscriber receives `SnapshotChanged` carrying that JSON; after `emit_event(event)`, it receives `EventRaised` carrying that event as JSON.
- `test_redeem_not_supported`: the stub's redeem handlers raise `NotImplementedError`; `RequestRedeem` and `ConfirmRedeem` both fail with `io.github.tokenoia.Error.NotSupported`.
- `test_confirm_redeem_async`: the stub's `confirm_redeem` sleeps 0.1 s, then returns `{"outcome": "reset", "message": "Reset done. Your Codex limits are back."}`; the call, with a 60 s timeout, returns that JSON.
- `test_confirm_unknown_attempt_error`: the stub raises `KeyError`; the caller gets a `GLib.Error` naming `io.github.tokenoia.Error.UnknownAttempt`.

`itests/test_glib_loop.py` runs each body under `asyncio.run(..., loop_factory=lambda: GLibEventLoop(GLib.MainContext.default()))`, the production loop:
- `test_codex_on_glib_loop`: `CodexProvider` over the fake app-server (scenario `ok`, `ratelimits_plus.json`) returns a healthy `read(True)` with plan `plus`, then closes. An `AppServerClient` started and stopped on the same loop has `returncode == 0`.
- `test_claude_on_glib_loop`: `ClaudeProvider` (long-lived) over the fake claude (scenario `ok`) returns a healthy `read()`, then closes. A `ClaudeHelper` started and stopped on the same loop has `returncode == 0`. It carries `@unittest.skipUnless(importlib.util.find_spec("tokenoia.providers.claude_provider"), "needs Task 11")` and imports `ClaudeProvider` and `ClaudeHelper` inside the test, so the file loads before Task 11 exists and the test runs once it does. Like Task 11's tests, its env is `os.environ` plus the `FAKE_*` variables and `XDG_STATE_HOME` set to a temp dir, and it passes `state=state_dir(that env)`, so the helper's probe folder stays out of the real state folder.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_state_doc -v && make test-integration`
Expected: ERROR `ModuleNotFoundError` (`test_glib_loop` may already pass: it checks Tasks 8 and 11 on the production loop)

- [ ] **Step 3: Implement `state_doc.py` and `dbus_api.py`**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `make test && make test-integration`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: state document and D-Bus API"
```

### Task 16: `tokenoia status` and `tokenoia refresh`

**Files:**
- Modify: `src/tokenoia/cli.py`
- Create: `tests/fixtures/state_doc.json` (Task 15's shape)
- Test: `tests/test_cli_status.py`

**Interfaces:**
- Consumes: the state document shape and the D-Bus names (Task 15); `state_json_path` (Task 1).
- Produces:
  - `format_status(doc: dict, now: datetime, tz: tzinfo | None = None) -> str`;
  - the subcommands `status [--json]` and `refresh [claude|codex]`;
  - a new keyword on `main`, `bus_call: Callable[[str, tuple], object] | None = None`. It calls a method on `io.github.tokenoia.Service1` and raises `ConnectionError` when the service isn't on the bus or hasn't registered its API yet: for the D-Bus errors `ServiceUnknown` and `NameHasNoOwner`, and also `UnknownMethod`, `UnknownObject` and `UnknownInterface` (all `org.freedesktop.DBus.Error.*`). Tests inject a stub. It returns the reply unpacked like the stubs: the single value for one-value replies (`GetSnapshot` → `str`) and the tuple otherwise (`Refresh` → `(bool, int)`). It builds the argument Variant from the method's input signature in `INTROSPECTION_XML`.

**Output (pinned).** Built from `tests/fixtures/state_doc.json` with `now = 2026-11-28T10:05Z` and `tz = Europe/Berlin`:

```
Claude (max) · as of 3 min ago
  5-hour        34 %   resets Sat 28 Nov 14:05
  Weekly        61 %   resets Thu 03 Dec 19:00
Codex (plus) · as of 1 min ago
  5-hour        22 %   resets Thu 03 Dec 13:00
  Weekly        47 %   resets Mon 07 Dec 20:00
  Reset credits: 2 available, next expires Wed 02 Dec 21:30 (20:30 UTC)
Offers
  [a1b2c3d4] Claude: Free full reset · expires Thu 10 Dec 23:00 (22:00 UTC)
```

**Formatting rules (pinned)**
- A provider header is `f"{P} ({plan}) · as of {format_countdown(now - data_as_of)} ago"`. A `null` `data_as_of` gives `f"{P} ({plan}) · age unknown (may be up to 60 min old)"`. A `null` plan drops ` ({plan})` from both forms.
- The label column is padded to 12 characters. The percentage is `round(min(used, 100))`, right-aligned in 3: values above 100 display as 100, while the raw value stays in the document.
- A window whose `resets_at` is in the past prints `"window ended; the next one starts with your next message"` in place of `"resets …"`. A window whose `resets_at` is `null` prints `"no reset time reported"` in place of `"resets …"`, and never counts as ended.
- An unhealthy provider prints `f"{P}: {health.message}"`; a `null` provider prints `f"{P}: no data yet"`.
- Warnings print last, as `f"Note: {message}"`.
- When `bus_call` raises `ConnectionError` (the service isn't on the bus, or hasn't registered its API yet), `status` and `status --json` fall back to `state.json`. `status` then prints `f"(Tokenoia isn't running; showing data saved {format_countdown(now - generated_at)} ago)"` first.
- `status --json` prints only the document: the one from D-Bus, or `state.json` with `"stale": true` added. It never prints the line above.
- When neither is available, both forms exit 1 with `"Tokenoia isn't running and has no saved data. Start it with: systemctl --user start tokenoia"`.
- `refresh claude|codex` prints `f"Refreshing {P}…"` when accepted, otherwise `f"{P} can't be refreshed yet; try again in {n} s."`. The service refuses during the manual-refresh gap, a lockout or a backoff. `refresh` with no argument does Claude, then Codex, one line each.

- [ ] **Step 1: Write the failing tests**

```python
class CliStatusTest(unittest.TestCase):   # cli(*argv, **kw) calls main with FakeClock(NOW) and env HOME/XDG_* = tmpdir, and returns (code, out, err)
    def test_format_status_fixture(self):
        self.assertEqual(format_status(load("state_doc.json"), NOW, BERLIN), EXPECTED)   # EXPECTED is the block above plus a trailing newline
    def test_unhealthy_and_missing(self):
        out = format_status(doc_with(codex=None, claude_health={"ok": False, "code": "rate-limited", "message": "Claude limits can't be read until Sat 28 Nov 03:14.", "retry_at": "2026-11-28T02:14:00Z"}), NOW, BERLIN)
        self.assertIn("Codex: no data yet", out); self.assertIn("Claude: Claude limits can't be read until Sat 28 Nov 03:14.", out)
    def test_clamp_and_window_ended(self):
        out = format_status(doc_with(codex_windows=[{"key": "codex:300", "kind": "5h", "label": "5-hour", "used_percent": 104.0,
                                                     "resets_at": "2026-11-28T09:00:00Z", "duration_minutes": 300, "is_headline": True}]), NOW, BERLIN)
        self.assertIn("  5-hour       100 %   window ended; the next one starts with your next message", out)
    def test_age_unknown(self):
        out = format_status(doc_with(claude_data_as_of=None), NOW, BERLIN)
        self.assertEqual(out.splitlines()[0], "Claude (max) · age unknown (may be up to 60 min old)")
    def test_null_resets_at(self):
        out = format_status(doc_with(codex_windows=[{"key": "codex:300", "kind": "5h", "label": "5-hour", "used_percent": 22.0,
                                                     "resets_at": None, "duration_minutes": 300, "is_headline": True}]), NOW, BERLIN)
        self.assertIn("  5-hour        22 %   no reset time reported", out); self.assertNotIn("window ended", out)
    def test_null_plan(self):
        self.assertEqual(format_status(doc_with(claude_plan=None), NOW, BERLIN).splitlines()[0], "Claude · as of 3 min ago")
        self.assertEqual(format_status(doc_with(claude_plan=None, claude_data_as_of=None), NOW, BERLIN).splitlines()[0],
                         "Claude · age unknown (may be up to 60 min old)")
    def test_json_mode(self):
        code, out, _ = self.cli("status", "--json", bus_call=lambda m, a: json.dumps(DOC)); self.assertEqual(json.loads(out), DOC)
    def test_json_fallback_is_stale(self):
        write_state_json(self.state_json, DOC); code, out, _ = self.cli("status", "--json", bus_call=raise_connection_error)
        self.assertEqual((code, json.loads(out)), (0, {**DOC, "stale": True}))
    def test_fallback_to_state_json(self):
        write_state_json(self.state_json, {**DOC, "generated_at": "2026-11-28T10:00:00Z"})
        code, out, _ = self.cli("status", bus_call=raise_connection_error)
        self.assertEqual(out.splitlines()[0], "(Tokenoia isn't running; showing data saved 5 min ago)")
    def test_nothing_available(self):
        code, _, err = self.cli("status", bus_call=raise_connection_error)
        self.assertEqual(code, 1); self.assertIn("systemctl --user start tokenoia", err)
    def test_refresh_messages(self):
        self.assertIn("Refreshing Claude…", self.cli("refresh", "claude", bus_call=lambda m, a: (True, 0))[1])
        self.assertIn("Claude can't be refreshed yet; try again in 75 s.", self.cli("refresh", "claude", bus_call=lambda m, a: (False, 75))[1])
    def test_refresh_both(self):
        calls = []; answers = {("claude",): (True, 0), ("codex",): (False, 40)}
        code, out, _ = self.cli("refresh", bus_call=lambda m, a: calls.append((m, a)) or answers[a])
        self.assertEqual(calls, [("Refresh", ("claude",)), ("Refresh", ("codex",))])
        self.assertEqual(out, "Refreshing Claude…\nCodex can't be refreshed yet; try again in 40 s.\n")
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_cli_status -v`
Expected: ERROR `ImportError: cannot import name 'format_status' from 'tokenoia.cli'`

- [ ] **Step 3: Implement `format_status`, `status`, `refresh` and the fixture document**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `make test`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: tokenoia status and refresh"
```

### Task 17: Service wiring and end-to-end run

> **Added 2026-11-28 (user decisions; spec decisions log):**
> - `[claude] enabled` and `[codex] enabled` (bool, default true; Config fields `claude_enabled`, `codex_enabled`). A switched-off provider is never built, read, checked or notified about; the state document leaves its key out of `providers`, and `tokenoia status` skips it.
> - `tokenoia login claude`: runs `<claude> auth login` attached to the user's terminal, with child_env, using pick_claude's copy, or else the newest copy found (any copy can sign in). With no copy at all it exits 1 with a hint naming where Claude Code can come from.

**Files:**
- Modify: `src/tokenoia/service.py`, `README.md` (prerequisites, install, two-machine setup, and what Tokenoia does with credentials)
- Test: `tests/test_service_flow.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `Service.__init__` gains keyword-only `claude: ClaudeProvider | None = None`, `codex: CodexProvider | None = None`, `redeemer: Redeemer | None = None`, `api: DBusApi | None = None`, `monotonic: Callable[[], float] = time.monotonic` and `binaries: Callable[[], list[FoundBinary]] | None = None`. None means no scan; `run_service` passes `lambda: find_claude_binaries(Path.home(), env["PATH"])`;
  - `Service.__init__` also gains keyword-only `state_json: Path | None = None` (None writes no file; the tests pass `self.state_json`) and `machine_id: str = ""` (used by `mark_offer_used`);
  - `run_service` (Task 5) now also builds, in order: `ClaudeProvider(..., state=state_dir(env), env=env | {"CLAUDE_CONFIG_DIR": str(config.claude_config_dir)})` when that is set (plain `env` otherwise), `CodexProvider(..., codex_home=config.codex_home, client_version=__version__)`, the `Redeemer`, and with a shared folder the `SharedSync`. It passes `state_json=state_json_path(env)` and `machine_id=machine_id(fallback=state_dir(env) / "machine-id")`, registers `DBusApi(connection, service)`, assigns `service.api`, then awaits `service.start()` before the 60 s tick loop;
  - `async Service.start() -> None`: runs `store.prune(now)` and `redeemer.resume_pending()`, then starts the read loops;
  - `async Service.close() -> None` (a no-op since Task 5): stops the loops, then awaits `claude.close()` and `codex.close()` together;
  - `async Service.read_now(provider: Provider, with_credit_details: bool = False) -> ProviderSnapshot`;
  - `Service.warnings() -> list[dict]`;
  - `Service` implements `ApiHandlers` (Task 15).

**Flow per read (pinned)**
1. `read_now` holds a per-provider `asyncio.Lock`. A call that finds a read in flight awaits it. It returns that snapshot when the in-flight read was a full read or the call doesn't need credit details; otherwise it then runs its own full read.
2. Before reading: `prev = store.latest_snapshot(p)`, `prev_ok = store.latest_snapshot(p, healthy_only=True)`, and `set_meta(f"last_read_started:{p}", to_iso(now))`.
3. Read from the provider. An unhealthy result is stored with `windows=()` and the `data_as_of` of `prev_ok` (None without one). Its `health.since` is `prev.health.since` when `prev` has the same code, otherwise its own `taken_at`. A failed Claude read whose health has no `retry_at` of its own is stored with `health.retry_at = now + d`, where `d` is the delay this failure's `Backoff.failure()` returns (Scheduling, below), so the backoff deadline survives a restart. Then `store.add_snapshot(snap)`.
4. Codex, only when `snap.credits is not None`: `first_inventory = store.credits_count() == 0`, then `new, _ = store.sync_credits(snap.credits, now, complete=snap.credits_available is None or sum(c.status == "available" for c in snap.credits) >= snap.credits_available)`. Otherwise `new = ()` and `first_inventory = False`. After every healthy read made with `with_credit_details=True`, set `last_full_read:codex` to `to_iso(now)`, even when `snap.credits` is None.
5. `events = sentinel.observe(prev, snap, new, prev_ok, first_inventory)`, and `store.add_event` for each.
6. Each event's `event_notification`, when not None, passes the delivery gate below.
7. `write_state_json` with `build_state({p: store.latest_snapshot(p) for p in Provider}, store.list_credits(), store.list_offers(), self.warnings(), config.role, now)`, then `api.emit_snapshot_changed(doc)` and `api.emit_event` for each event.

**Delivery gate (pinned).** Reminders and event notifications pass the same gate:
- a key already sent is dropped, except a due snooze that Task 5's tick step 1 re-delivers; that re-delivery still passes mute, `should_notify`, the startup hold and quiet hours, and its snooze is cleared once it has been sent or muted;
- mute, `should_notify(config, shared.doc if shared else None, now)` and the startup hold work as in Task 14, and quiet hours as in Task 5;
- otherwise `notifier.send(n)`. The keys are recorded only when it returned an id; after a None, the next tick retries.
- An event notification that wasn't sent waits in Task 5's held dict, keyed by notification key, and is retried at each tick. It is dropped once its key is sent (here, or on the other machine through the shared folder), or when it expires: 6 h after the event, or at its window's `resets_at` in the snapshot that raised it, whichever comes first.

**Credit reminders (pinned)**
- None while the latest Codex `credits_available` is 0.
- They need a fresh inventory: a healthy full read in the last 5 min (`last_full_read:codex`), and `credits_available` known and not lower than the number of stored available credits. If the Phase 0 Findings say excluded reads carry no `availableCount`, every Codex read is sent with credit details.
- Without one, the tick sends no credit reminder and starts `read_now(CODEX, with_credit_details=True)`, unless that read is in flight. If such a read already ended in the last 5 min without making the inventory fresh, the tick sends from stored data instead: a missed expiry is worse than a stale reminder.
- A credit reminder goes out only while its credit is in `list_credits()`.
- Without a Codex provider (Task 5's tests), stored data is used.

**Scheduling (pinned)**
- Each read loop sleeps until its next read is due on the wall clock, or until `tick()` wakes it, and then checks again. The next read is due one interval after the end of the latest read, manual or scheduled.
- Claude:
  - the first read is due at `max(now, last_read_started:claude + cadence.claude, the latest stored Claude snapshot's health.retry_at)`;
  - then every `cadence.claude`, never before a `retry_at`, with `Backoff(cadence.claude)` on errors. At startup, when the latest stored Claude snapshot has a `health.retry_at`, that backoff is seeded from it: `Backoff(cadence.claude, initial=retry_at - taken_at)` (Task 12).
- Codex:
  - `check_account()` at startup and hourly. While it returns `sign-in-codex`, no `account/rateLimits/read` is made. The account is checked again hourly (the provider restarts its child first), or at once on `Refresh("codex")`;
  - a full read (with credit details) at startup, when `last_full_read:codex` is 30 min old, at once when a routine read's `credits_available` and that of `prev_ok` are both known and differ, before credit reminders (above), and on `Refresh("codex")`;
  - interval: `cadence.codex_active` when `codex_is_active(store.history(CODEX, headline_key, now - 15 min), now)`, otherwise `cadence.codex_idle`. `Backoff(cadence.codex_idle)` on errors; `maybe_restart()` before each read;
  - `account/rateLimits/updated`: when it carries a parsable rate-limits object, its windows replace those of the latest snapshot, and that result runs through the flow above in place of a provider read. Otherwise a read is scheduled no sooner than 60 s after the previous one.
- `store.prune(now)` at startup, then whenever 24 h have passed since the last prune (checked at each tick).

**Binaries (pinned)**
- The Service scans with `binaries` at the first tick, then hourly, and caches the list. Scans run in `asyncio.to_thread`, because `cached_run_version` may run `claude --version` for up to 10 s. Otherwise `tick()` only reads the cache. While a scan is in flight, `tick()` starts no other. The old-copy notification goes out, through the delivery gate, at the first tick after the scan result is cached.
- The providers resolve their binary at every helper or app-server start. A configured `claude_binary` or `codex_binary` replaces discovery; the Claude floor still applies, with the version from `cached_run_version`. Otherwise Claude's resolver returns `pick_claude(cached)`, or, when that is None, the newest remaining copy in the cached list (unknown versions count as oldest), or None when the list is empty, so Task 11 reports `update-claude` rather than `no-binary` when only old copies exist. Codex calls `find_codex_binary`.
- A Claude resolve scans first when no scan has run yet, or when the file the resolver last returned is missing or not executable (the rescan after a spawn failure). The tick's scan and any resolver-triggered scan share one `threading.Lock` (the resolver runs in a worker thread, Task 11): a resolver that finds a scan in flight waits for it and uses its list instead of starting another.

**Refresh handler (pinned)**
- `refresh("claude")` returns `(False, seconds_left)` while a Claude `retry_at` or backoff is in the future, or within `manual_refresh_gap(config)` of the last Claude read start. `refresh("codex")` returns it within 2 min of the last Codex read start. `seconds_left` is the longest of these waits, rounded up to whole seconds.
- Otherwise it returns `(True, 0)` and starts `read_now`. For Codex that is a full read, which also checks the account again while it is `sign-in-codex`.

**Redeem handlers (pinned)**
- While `codex_redeem_enabled` is False, `request_redeem` and `confirm_redeem` raise `NotImplementedError`, which the API reports as `NotSupported`.
- `request_redeem` awaits `redeemer.request(credit_id)` and maps a `ValueError` to `{"eligible": false, "reason"}`.
- `confirm_redeem` awaits `redeemer.confirm(attempt_id)`, then `read_now(CODEX, with_credit_details=True)`, so the store, the sentinel and `state.json` see the result. A `KeyError` propagates (`UnknownAttempt`).

**Wall-clock jumps:** each tick first compares wall time with `monotonic()`. When wall time advanced more than monotonic time plus 2 minutes since the last tick, it is a resume:
- `read_now(CODEX)` starts at once, and `read_now(CLAUDE)` only if a Claude read is due;
- with a shared folder, `pull()` runs again and a primary holds notifications for 2 min (Task 14).

**Old Claude copies:** `older_claude_copies` on the cached list produces one `old-claude-copy` warning that lists each path and version. Send one notification per distinct set of copies (key = their sorted versions):
- title `"Older Claude Code copies found"`;
- body `f"Update {n} older Claude Code install(s) to 2.1.329 or newer: they can sign you out when several run at once."`.

- [ ] **Step 1: Write the failing tests.** Helpers:
  - fake providers whose `read()` returns queued snapshots (`queue(*snaps, delay=0)`; an empty queue repeats the last one, or a healthy default) and counts `reads`, plus `detail_reads` for Codex. `close()` sets `closed`, and the Codex fake also answers `check_account()` and `maybe_restart()`;
  - a test-local `RecordingNotifier` subclass in `tests/test_service_flow.py` with `fail_next: int` (that many sends return None and record nothing; `notifier.py` is untouched), `FakeClock`, a fake `monotonic` with `advance(seconds)`, and a stub API;
  - setUp builds `self.svc` from these with `claude_helper_mode="long-lived"` set explicitly in its `Config` (Task 5: only `test_defaults_when_missing` reads the default);
  - `self.make(...)` builds a second Service from config fields and keywords (`shared_primary_age` writes a primary heartbeat that old into a shared folder);
  - `wait_until(predicate, timeout=2.0)` polls every 10 ms; `asyncTearDown` awaits `svc.close()`.

```python
class ServiceFlowTest(unittest.IsolatedAsyncioTestCase):
    async def test_codex_threshold_flow(self):
        self.codex.queue(snap_weekly(70), snap_weekly(81)); await self.svc.read_now(CODEX); await self.svc.read_now(CODEX)
        self.assertEqual([n.title for n in self.notifier.sent], ["Codex weekly limit at 81 %"])
        self.assertEqual(json.loads(self.state_json.read_text())["providers"]["codex"]["windows"][0]["used_percent"], 81.0)
        self.assertEqual(len(self.api.snapshot_changed), 2)
    async def test_claude_problem_notifies_once(self):
        self.claude.queue(unhealthy("update-claude"), unhealthy("update-claude")); await self.svc.read_now(CLAUDE); await self.svc.read_now(CLAUDE)
        self.assertEqual([n.title for n in self.notifier.sent], ["Tokenoia can't read Claude usage"])
    async def test_provider_credits_drive_reminders(self):
        self.codex.queue(snap_with_credit(expires=self.clock.now() + timedelta(hours=23), available=1))
        await self.svc.read_now(CODEX, with_credit_details=True); self.svc.tick()
        titles = [n.title for n in self.notifier.sent]
        self.assertIn("Codex reset credit expires in 23 h", titles); self.assertNotIn("New Codex reset credit", titles)   # first inventory
        self.assertIn("1 unused Codex reset credit", titles)   # the first-inventory summary
    async def test_no_credit_reminder_while_count_is_zero(self): ...
        # the store holds cr-1 expiring in 23 h; the latest Codex snapshot has credits_available 0 and credits None → tick() sends no credit reminder
    async def test_spent_credit_dropped_before_reminder(self): ...
        # a full read lists cr-1 expiring in 24 h 5 min; 10 min later tick() sends nothing and starts a full read, which returns credits () and count 0;
        # once it ends (detail_reads == 2), the next tick sends nothing and list_credits() == []
    async def test_secondary_with_fresh_primary_is_quiet(self):
        svc = self.make(role="secondary", shared_primary_age=timedelta(minutes=5)); self.codex.queue(snap_weekly(70), snap_weekly(81))
        await svc.read_now(CODEX); await svc.read_now(CODEX)
        self.assertEqual(self.notifier.sent, []); self.assertEqual([e.kind for e in self.store.list_events(T0 - timedelta(days=1))], ["threshold"])
    async def test_reset_across_unhealthy_read(self): ...
        # reads, with the clock set to each: weekly 90 % resetting at R, at R - 1 h; unhealthy("unavailable") at R - 30 min; weekly 0 % resetting at R + WEEK, at R + 5 min.
        # After the second read, latest_snapshot(CODEX) has windows (), data_as_of R - 1 h and health.since R - 30 min. sorted(e.kind for e in list_events(R)) == ["scheduled-reset", "source-recovered"]: one scheduled reset and no early reset, plus the source-recovered that ends the unhealthy read.
    async def test_concurrent_reads_share_one(self):
        self.claude.queue(snap_claude(30), delay=0.1)
        a, b = await asyncio.gather(self.svc.read_now(CLAUDE), self.svc.read_now(CLAUDE)); self.assertEqual((self.claude.reads, a), (1, b))
    async def test_restart_respects_claude_cadence(self):
        self.store.set_meta("last_read_started:claude", to_iso(self.clock.now() - timedelta(minutes=3)))
        await self.svc.start(); self.svc.tick(); await asyncio.sleep(0.1); self.assertEqual(self.claude.reads, 0)
        self.clock.advance(timedelta(minutes=7)); self.svc.tick(); await wait_until(lambda: self.claude.reads == 1)
    async def test_failed_event_send_retried_next_tick(self):
        self.notifier.fail_next = 1; self.codex.queue(snap_weekly(70), snap_weekly(81))
        with mock.patch.object(self.store, "record_sent", wraps=self.store.record_sent) as record:
            await self.svc.read_now(CODEX); await self.svc.read_now(CODEX); self.assertEqual(self.notifier.sent, [])
            self.clock.advance(timedelta(minutes=1)); self.assertEqual([n.title for n in self.svc.tick()], ["Codex weekly limit at 81 %"])
            self.clock.advance(timedelta(minutes=1)); self.assertEqual(self.svc.tick(), [])
        [e] = self.store.list_events(T0 - timedelta(days=1))
        self.assertEqual([list(c.args[0]) for c in record.call_args_list], [[e.key]])   # the key is recorded once, after the send that worked
    async def test_held_event_expires_with_its_window(self): ...
        # quiet hours 22:30-07:30, tz Berlin, clock at 02:00: two reads take 5h 70 → 81 % (resets 03:00) and weekly 70 → 85 % (resets in 5 d);
        # ticking every minute until 07:31 sends exactly one notification, "Codex weekly limit at 85 %"
    async def test_refresh_refused_with_seconds_left(self): ...
        # 1 min after a Claude read → (False, 60); 2 min after → (True, 0); in on-demand mode, 5 min after a read → (False, 600);
        # right after a read that returned a rate-limited health with retry_at 30 min ahead → (False, 1800)
    async def test_prune_at_startup_and_daily(self):
        with mock.patch.object(self.store, "prune") as prune:
            await self.svc.start(); self.clock.advance(timedelta(hours=24)); self.svc.tick()
        self.assertEqual(prune.call_count, 2)
    async def test_close_closes_providers(self):
        await self.svc.start(); await self.svc.close(); self.assertEqual((self.claude.closed, self.codex.closed), (True, True))
    async def test_wall_clock_jump_triggers_refresh(self):    # Review Focus 1
        self.svc.tick(); self.clock.advance(timedelta(hours=3)); self.monotonic.advance(60); self.svc.tick()
        await wait_until(lambda: (self.codex.reads, self.claude.reads) == (1, 1))
    async def test_old_copy_warning_once(self):
        scans = []; svc = self.make(binaries=lambda: scans.append(1) or [FoundBinary(Path("/x/claude"), (2, 1, 226), "native")])
        svc.tick(); await wait_until(lambda: svc.warnings() != []); svc.tick(); svc.tick(); self.assertEqual(len(scans), 1)   # the scan runs in asyncio.to_thread; later ticks neither rescan nor resend
        self.assertEqual([w["code"] for w in svc.warnings()], ["old-claude-copy"])
        self.assertEqual([n.title for n in self.notifier.sent].count("Older Claude Code copies found"), 1)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src python3 -m unittest tests.test_service_flow -v`
Expected: ERROR in setUp: `TypeError: Service.__init__() got an unexpected keyword argument` (one of the new keywords)

- [ ] **Step 3: Implement the wiring in `service.py` and the README sections**

- [ ] **Step 4: Run the whole suite to verify it passes**

Run: `make test && make test-integration`
Expected: PASS

- [ ] **Step 5: End-to-end check on the real desktop.** Do this only after the user has updated Claude Code to 2.1.329 or newer.

```bash
make install-user && systemctl --user restart tokenoia && sleep 90 && tokenoia status
```

Expected:
- the Claude and Codex sections show windows matching the VS Code panels within a few percent;
- `pgrep -P "$(systemctl --user show -p MainPID --value tokenoia)" -fc -- --no-session-persistence` prints at most 1, counting only the service's own children;
- exactly one `codex app-server` is a child of the service: `pgrep -P "$(systemctl --user show -p MainPID --value tokenoia)" -fa codex` prints one line;
- `journalctl --user -u tokenoia --since -10min` shows no tracebacks.

Then record `providers.claude.taken_at` from `tokenoia status --json` (`tokenoia status --json | python3 -c 'import json, sys; print(json.load(sys.stdin)["providers"]["claude"]["taken_at"])'`), run `systemctl --user restart tokenoia` once more and wait 30 s:
- `journalctl --user -u tokenoia --since -2min | grep -c SIGKILL` prints 0;
- `providers.claude.taken_at` from `tokenoia status --json` is unchanged: the restart made no extra Claude read.

After an hour, `tokenoia status` shows no `rate-limited` health.

- [ ] **Step 6: Commit**

```bash
git add -A && git commit -m "feat: wire providers, sentinel and notifications into the service"
```
