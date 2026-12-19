# Tokenoia Phase 2 ("Glance") Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Put Tokenoia's numbers in the KDE panel (a Plasma widget with a popup), in the tray on KDE and GNOME, and on the KDE desktop, all fed by one view that the service builds.

**Architecture:**
- The service builds a `view` block (`view.py`) inside the state document it already publishes.
- A Gio StatusNotifierItem with a dbusmenu (`tray.py`) draws the tray from that block in-process.
- A pure-QML Plasma 6 widget reads the same block over D-Bus (`Bridge.qml`) and draws it in the Cockpit or Bars look. Placed on the desktop, the same widget becomes the desktop widget.
- Three Phase 1 follow-ups land first.

**Tech Stack:** Python 3.14 with the system PyGObject (GLib/Gio), unittest; QML (Qt 6.10, Plasma 6.6) with QtQuick.Shapes; qmltestrunner; kpackagetool6.

**Spec:** `docs/superpowers/specs/2026-11-29-tokenoia-phase2-glance-design.md`, which builds on `docs/design/2026-11-27-tokenoia-design.md` (sections 5.2, 7.7, 8). Visual reference: `docs/design/mockups/` (the `DIAL`, `BAR` and palette code in `panel-widget.html`).

## Global Constraints

- **Python:** the system `python3` with `gi` (GLib, Gio) only. No pip packages and no new Python dependencies.
- **D-Bus objects:** export them with `Gio.DBusConnection.register_object_with_closures2`. Never use the deprecated `register_object`.
- **Credential files:** never open `~/.claude/.credentials.json` or `~/.codex/auth.json`.
- **The user's desktop is off limits to tasks.** No task runs `make install-user`, `kpackagetool6 -i`, `systemctl --user`, or anything on the real session bus, and none pushes. Integration tests run only under `make test-integration`, on its private bus. The controller does any hands-on step, with the user's OK.
- **Copy:**
  - English only, facts first: numbers, times and what to do, in plain words.
  - Countdowns use `timeutil.format_countdown` ("<1 min", "45 min", "3 h 12 min", "2 d 4 h"), and `format.js` `countdown()` must return the same text.
- **Thresholds and levels:** thresholds are `config.thresholds` (default `(80, 95)`). The levels are `"normal"`, `"warn"` and `"critical"`.
- **Timings and limits pinned by the spec:**
  - expiry badge: 72 h; attention expiry: 24 h;
  - the forecast needs at least 15 min and 5 % of the window elapsed;
  - "no tray" grace: 60 s;
  - widget: at most one view update per 30 s, polling every 60 s;
  - countdowns: a 1 s timer only while the popup is open, and every 30 s on the desktop widget;
  - transparency: 0–90 in the panel popup, 0–100 on the desktop. The popup's transparent tint never drops below 45 % opacity, and desktop text gets a shadow at 70 % and up.
- **QML imports:** pure components (Dial, Bar, Glyph, ProviderCard, ItemsList, Legend, palette.js, format.js) import only `QtQuick` and `QtQuick.Shapes`. `org.kde.plasma.workspace.dbus` and `org.kde.plasma.plasma5support` are imported only in `Bridge.qml`.
- **Palette** (from the mockups; QML colours as `#RRGGBB` or `#AARRGGBB`):
  - **light:**
    - surfaces and text: bg `#ffffff`, bg2 `#f2f3f5`, tx `#1c1f24`, mu `#5d6570`, tr `#e1e4e8`, bd `#d6dae0`;
    - level colours: ok `#1f6feb`, wa `#b45f00`, waf `#f0a020`, cr `#cf2e2e`, crf `#e5484d`;
    - dial parts: pace `#1c1f24`, face `#fafaf7`, bez `#c9ced6`, tick `#4a5059`, hot `#fff1dc`, inset `#f1f2f4`.
  - **dark:**
    - surfaces and text: bg `#16181d`, bg2 `#262a31`, tx `#eef0f3`, mu `#9ba4b0`, tr `#2d323a`, bd `#30353e`;
    - level colours: ok `#4cc2ff`, wa = waf `#ffb224`, cr = crf `#ff5d52`;
    - dial parts: pace `#ffffff`, face `#0b0d11`, bez `#2f343c`, tick `#bfc6cf`, hot `#3a2c12`, inset `#101216`.
  - **glass:**
    - surfaces and text: bg = rgb(14,16,22) at opacity 1 − transparency/100, bg2 `#1affffff`, tx `#ffffff`, mu `#c7ffffff`, tr `#3dffffff`, bd `#33ffffff`;
    - level colours: ok `#7fd6ff`, wa = waf `#ffc75a`, cr = crf `#ff8178`;
    - dial parts: pace `#ffffff`, face `#40000000`, bez `#4dffffff`, tick `#d9ffffff`, hot `#33ffc75a`, inset `#38000000`.
  - **glyphs and badge:** Claude "C" on `#c4673f`, Codex "X" on `#2f8a73`, expiry badge `#ffb224`.
  - **tray fills:** normal `#3daee9`, warn `#f0a020`, critical `#e5484d`, on a track of rgba(128,128,128,0.5).
- **Before every commit:** `make test` passes. Tasks that touch `itests/` also pass `make test-integration`, and QML tasks pass `make test-qml`.
- **Commits** end with the line `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Use `git commit -m "<subject>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`.

## Review Focus

1. **A window whose reset time has passed, before a fresh read arrives** (after a suspend or a clock jump): even pace is pinned at 100, there is no forecast, the countdown reads "<1 min", and nothing goes negative. Covered by Task 5 `test_reset_time_passed` and the fixture's −5 s case in Task 11.
2. **Markup characters in an offer title the user typed** (`<`, `&`, `_`): they show literally in the tray's HTML tooltip and its dbusmenu labels. Covered by Task 7 `test_tooltip_escapes_markup` and `test_menu_label_keeps_underscores`.
3. **Usage above 100 %, which providers do report:** the number is shown as reported, the drawing is clamped to a full arc or bar, and the level is critical. Covered by Task 5 `test_used_over_100`, Task 7 `test_label_over_100`, and Task 12 `test_value_angle` (120 → 390°).
4. **plasmashell or the tray watcher restarting while the service runs:** the tray item registers again, and a widget's presence entry goes when its sender vanishes. Covered by Task 8 `test_reregisters_after_watcher_restart` and Task 9 `test_sender_vanishing_drops_entries`.
5. **The service starting before the desktop at login:** no "no tray" notice within 60 s and none at all on KDE, and the tray item appears once a watcher shows up. Covered by Task 10 `test_no_tray_notice_waits_for_grace` and `test_no_tray_notice_not_on_kde`, and Task 8 `test_registers_when_watcher_appears_late`.

---

### Task 1: Move `SharedItem` to `model.py`

**Files:**
- Modify: `src/tokenoia/model.py`, `src/tokenoia/shared.py:44` (the class moves out), `src/tokenoia/store.py:21` (the import)
- Test: `tests/test_shared.py` (add one test)

**Interfaces:**
- Produces: `tokenoia.model.SharedItem`, the same frozen dataclass and fields as today. `tokenoia.shared` imports it from `model`, and `store.py` no longer imports `tokenoia.shared`.

- [ ] **Step 1: Write the failing test** in `tests/test_shared.py`

```python
def test_shared_item_lives_in_model(self):
    import ast
    from pathlib import Path
    from tokenoia import model, shared
    self.assertIs(shared.SharedItem, model.SharedItem)
    tree = ast.parse((Path(model.__file__).parent / "store.py").read_text())
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    self.assertNotIn("tokenoia.shared", imported)
```

- [ ] **Step 2: Run it and see it fail.** Run `PYTHONPATH=src python3 -m unittest tests.test_shared -v`. Expected: FAIL (`model` has no `SharedItem`).
- [ ] **Step 3: Move the class.** Move `SharedItem` (with its docstring) into `model.py`, import it from there in `shared.py` and `store.py`, and update any test that imports it from `tokenoia.shared`.
- [ ] **Step 4: Run the suite.** Run `make test`. Expected: all tests pass.
- [ ] **Step 5: Commit** with the subject `refactor: SharedItem lives in model.py, so the store no longer imports the sync module`.

### Task 2: The notifier forgets open notifications when the server changes owner

**Files:**
- Modify: `src/tokenoia/notifier.py:92-140`
- Test: `itests/test_notifier_dbus.py` (add a test that reuses that file's fake notification server)

**Interfaces:**
- Produces: `DBusNotifier` subscribes to `org.freedesktop.DBus` `NameOwnerChanged` with `arg0 = "org.freedesktop.Notifications"`. On any owner change it clears `_keys` and `_tokens`, logging at info level how many it forgot (a count, no text).

- [ ] **Step 1: Write the failing test.** `test_owner_change_forgets_open_notifications` does this:
  - fake server A sends a notification through the `DBusNotifier` and gets back id 1;
  - A releases the name, and fake server B takes it;
  - B emits `ActionInvoked(1, "default")`;
  - the test asserts that `on_action` was never called;
  - B then shows a notification of its own through the notifier, gets id 1, emits `ActionInvoked(1, "default")`, and the test asserts that `on_action` was called once with that notification's key.
- [ ] **Step 2: Run it and see it fail.** Run `PYTHONPATH=src dbus-run-session -- env TOKENOIA_ITEST_BUS=1 python3 -m unittest itests.test_notifier_dbus -v`. Expected: FAIL (the stale id 1 fires the old key).
- [ ] **Step 3: Implement it.** Add the subscription in `__init__` and an `_on_owner_changed(self, connection, sender, path, interface, signal, parameters) -> None` handler that clears both maps.
- [ ] **Step 4: Run both suites.** Run `make test-integration`, then `make test`. Expected: all tests pass.
- [ ] **Step 5: Commit** with the subject `fix: the notifier forgets open notifications when the notification server changes owner`.

### Task 3: Split `service.py`: the Claude Code copy cache and the delivery gate

**Files:**
- Create: `src/tokenoia/claude_copies.py`, `src/tokenoia/gate.py`
- Modify: `src/tokenoia/service.py`. These parts move out: lines 590–778 (delivery), 779–825 (copies), 223–257 (`warnings`, `resolve_claude_binary`), and the `_Delivery` and `_Held` types.

**Interfaces:**
- Produces:
  - **`tokenoia.claude_copies.ClaudeCopies`** owns the scan state, the hourly scan in a worker thread, the scan lock, the resolver's cache, `older()`, `warnings() -> list[dict]` and `old_copy_notification() -> Notification | None`. `Service.resolve_claude_binary()` and `Service.warnings()` keep their names and delegate to it.
  - **`tokenoia.gate.DeliveryGate`** owns `deliver`, the gates, quiet hours, the held dict, the startup hold and the held-event retry, plus the `Delivery` enum and the `Held` dataclass (renamed from `_Delivery` and `_Held`).
  - **`Service._local_notifications(self, now: datetime) -> list[Notification]`:** the notifications about this machine alone, which `_deliver_due` sends through the gate with `shared=False`, as the old-copy notification is today. For now it returns `[old_copy_notification]` when there is one. Task 10 adds the "no tray" notice.
- The method signatures are the implementer's call. `_reminder_credits` starts reads, so it may stay in `Service`. The class docstring's paragraphs move with the code they describe.

- [ ] **Step 1: Record the baseline.** Run `make test` and `make test-integration`, and note the test counts. Expected: all tests pass.
- [ ] **Step 2: Move the copy cache** into `ClaudeCopies`, and run `make test`. Expected: the same count, all passing, with no test file changed.
- [ ] **Step 3: Move the gate** into `DeliveryGate`, add `_local_notifications`, and run `make test` and `make test-integration`. Expected: the same counts, all passing, with no test file changed.
- [ ] **Step 4: Check the size.** Run `wc -l src/tokenoia/service.py`. Expected: under 900 lines.
- [ ] **Step 5: Commit** with the subject `refactor: the Claude Code copy cache and the delivery gate leave service.py`.

### Task 4: Short local times, and countdown cases both languages share

**Files:**
- Modify: `src/tokenoia/timeutil.py`
- Create: `tests/fixtures/countdown_cases.json`
- Test: `tests/test_timeutil.py`

**Interfaces:**
- Produces:
  - **`format_short_local(dt: datetime, now: datetime, tz: tzinfo | None = None) -> str`:**
    - "14:05" when `dt` falls on `now`'s local date;
    - "Wed 18:00" when its local date is 1 to 6 days after `now`'s;
    - otherwise `format_local(dt, tz)`, as in "Sun 06 Dec 18:00".

    It calls `time.tzset()` when `tz` is None, as `format_local` does.
  - **`tests/fixtures/countdown_cases.json`:** `[[seconds, text], ...]`, read by Task 11's QML test as well.

- [ ] **Step 1: Write the fixture and the failing tests.** The fixture holds exactly these cases:

```json
[[-5, "<1 min"], [0, "<1 min"], [59, "<1 min"], [60, "1 min"], [61, "1 min"], [2700, "45 min"],
 [3599, "59 min"], [3600, "1 h"], [3660, "1 h 1 min"], [11520, "3 h 12 min"], [86399, "23 h 59 min"],
 [86400, "1 d"], [90000, "1 d 1 h"], [187200, "2 d 4 h"], [810360, "9 d 9 h"]]
```

```python
NOW = datetime(2026, 11, 29, 10, 24, tzinfo=UTC)   # a Sunday

def test_countdown_cases_fixture(self):
    cases = json.loads((Path(__file__).parent / "fixtures" / "countdown_cases.json").read_text())
    for seconds, text in cases:
        self.assertEqual(format_countdown(timedelta(seconds=seconds)), text, seconds)

def test_format_short_local(self):
    at = lambda s: datetime.fromisoformat(s + "+00:00")
    self.assertEqual(format_short_local(at("2026-11-29T13:05:00"), NOW, UTC), "13:05")
    self.assertEqual(format_short_local(at("2026-11-29T08:00:00"), NOW, UTC), "08:00")
    self.assertEqual(format_short_local(at("2026-12-03T18:00:00"), NOW, UTC), "Thu 18:00")
    self.assertEqual(format_short_local(at("2026-12-05T19:00:00"), NOW, UTC), "Sat 19:00")
    self.assertEqual(format_short_local(at("2026-12-06T18:00:00"), NOW, UTC), "Sun 06 Dec 18:00")
    self.assertEqual(format_short_local(at("2026-11-28T18:00:00"), NOW, UTC), "Sat 28 Nov 18:00")
```

- [ ] **Step 2: Run them and see them fail.** Run `PYTHONPATH=src python3 -m unittest tests.test_timeutil -v`. Expected: FAIL (`format_short_local` doesn't exist yet).
- [ ] **Step 3: Implement `format_short_local`.**
- [ ] **Step 4: Run the suite.** Run `make test`. Expected: all tests pass.
- [ ] **Step 5: Commit** with the subject `feat: short local times, and countdown cases shared with the QML`.

### Task 5: The view block (`view.py`)

**Files:**
- Create: `src/tokenoia/view.py`
- Test: `tests/test_view.py`

**Interfaces:**
- Consumes: the state-document shape (`state_doc.build_state`), plus Task 4's `format_short_local` and `timeutil.format_local`, `format_countdown`, `parse_iso` and `to_iso`. A provider section may carry `last_good: {"taken_at", "data_as_of", "windows"} | None` (Task 6 adds it to documents).
- Produces:
  - `build_view(doc: dict, thresholds: Sequence[int], now: datetime, tz: tzinfo | None = None) -> dict`
  - `level(used: float, thresholds: Sequence[int]) -> str`
  - `pace(starts_at: datetime, resets_at: datetime, now: datetime) -> float` (0–100)
  - the constants `BADGE_WITHIN = timedelta(hours=72)`, `ATTENTION_EXPIRY_WITHIN = timedelta(hours=24)`, `FORECAST_MIN_ELAPSED = timedelta(minutes=15)` and `FORECAST_MIN_FRACTION = 0.05`.
- **The block's shape.** Task 6's fixture, Task 7 and Tasks 13–15 rely on these exact keys:
  - **view:** `{thresholds, attention, badge, providers, items, summary}`
  - **provider:** `{id, name, glyph, plan, state, message, data_as_of, stale_as_of, meters, extra_text}`
  - **meter:** `{key, label, short, main, glance, stale, used, level, starts_at, resets_at, resets_text, forecast_at, forecast_text, row_text}`
  - **item:** `{kind, provider, id, title, expires_at, expires_text, hot}`
  - **badge:** `{count, next_expires_at, text}` or null.
- **The rules not pinned by the design** (the rest are design section 7.1):
  - **Names:** `name` is `Provider.display` and `glyph` is "C" or "X". `plan` is capitalised ("max" → "Max"), or null.
  - **Short labels:** `short` is "5h", "weekly" or "monthly" for main meters; for other meters it is the label with its first letter lowercased ("weekly · Fable").
  - **Row text:** `row_text` is `f"{name} {short} {round(used)}% · resets {resets_text}"`, or `… · no reset time reported` when `resets_at` is null.
  - **Extra usage:** `extra_text` is "Extra usage: on" or "Extra usage: off" from `extra.extra_usage.enabled`, or null.
  - **Messages:** a waiting provider's message is "Waiting for the first reading". An errored provider's message is its `health.message`.
  - **Summary:** each provider's glance `row_text` lines (or `f"{name}: {message}"` when it isn't ok), then `"Codex: {n} reset(s), next expires in {countdown}"`, then `"{Provider}: {title}, expires in {countdown}"` for each unused offer.
  - **Badge text:** with one hot item, `"{title} expires in {countdown}"`; otherwise `"{count} credits and offers expire within 3 days; the next in {countdown}"`.
  - **Over 100 %:** `used` above 100 stays as reported.

- [ ] **Step 1: Write the failing tests.** Use helpers `_section(windows, *, ok=True, message="", plan="plus", credits=None, credits_available=None, last_good=None, extra=None)`, `_win(key, kind, used, resets_at, minutes, label=None)` and `_doc(claude=..., codex=..., offers=())`. Pass `tz=UTC`, with `NOW = 2026-11-29T10:24:00Z` and thresholds `(80, 95)`. Each test asserts exactly this:

```python
def test_levels(self):
    self.assertEqual([level(u, (80, 95)) for u in (79.9, 80, 94.9, 95, 104)], ["normal", "warn", "warn", "critical", "critical"])
    self.assertEqual(level(90, (90,)), "critical")
    self.assertEqual(level(60, (50, 80, 95)), "warn")
    self.assertEqual(level(99, ()), "normal")

def test_main_meters_first_in_kind_order(self):
    # codex:10080 weekly 9, codex:300 5h 0, gpt-x:300 5h 50 (label "GPT-X · 5-hour"), in that document order
    # -> keys ["codex:300", "codex:10080", "gpt-x:300"]; main [True, True, False]; glance [True, True, False]

def test_other_window_joins_glance_at_lower_threshold(self):
    # claude weekly_all 12 + weekly_scoped:fable 80 (kind "model-weekly") -> fable glance True, level "warn", short "weekly · Fable"

def test_monthly_only_provider(self):        # codex:43200 monthly 30 -> main True, glance True, short "monthly"
def test_no_main_window_falls_back_to_fullest(self):  # only model-weekly 10 and 20 -> only the 20 is glance

def test_pace(self):
    s, r = datetime(2026, 11, 29, 8, 5, tzinfo=UTC), datetime(2026, 11, 29, 13, 5, tzinfo=UTC)
    self.assertAlmostEqual(pace(s, r, NOW), 46.333, places=2)
    self.assertEqual(pace(s, r, r + timedelta(minutes=5)), 100.0)
    self.assertEqual(pace(s, r, s - timedelta(minutes=5)), 0.0)

def test_forecast_before_reset(self):
    # codex:300 5h used 82, resets 13:05 (starts 08:05)
    # -> forecast_at "2026-11-29T10:54:30Z", forecast_text "Limit around 10:54 at this pace", view attention True
def test_no_forecast_early_in_window(self):  # resets 15:14 (10 min elapsed), used 20 -> forecast_at None
def test_no_forecast_when_pace_holds(self):  # used 30 at 46 % elapsed -> None
def test_limit_reached(self):                # used 100 -> forecast_text "Limit reached", forecast_at None
def test_reset_time_passed(self):            # resets 10:00 (< NOW), used 40 -> forecast None; starts_at/resets_at kept
def test_used_over_100(self):                # used 104 -> used 104.0, level "critical", row_text "Codex 5h 104% · resets …"

def test_attention_expiry_within_24h(self):  # a credit expiring NOW+23h -> attention True
def test_no_attention_for_quiet_data(self):  # everything normal, no expiry within 24 h -> attention False

def test_badge_72h_edge(self):
    # offer expiring at NOW+72h -> hot True, badge["count"] == 1, badge["text"] == "Claude: Free full reset expires in 3 d"
    # offer expiring at NOW+72h+1min -> hot False, badge None

def test_items_sorted_and_titled(self):
    # credits cr-1 (description None, expires 2026-12-02T20:30Z), cr-2 ("Granted for an outage", 2026-12-20T20:30Z);
    # offers: Free full reset (claude, 2026-12-10T22:00Z), a used one, an expired one
    # -> titles ["Codex reset credit", "Claude: Free full reset", "Granted for an outage"]
    # -> items[0]["expires_text"] == "Wed 02 Dec 20:30"; the used and expired offers are absent

def test_row_texts(self):
    # codex:300 22 resets 2026-11-29T13:05Z -> resets_text "13:05", row_text "Codex 5h 22% · resets 13:05"
    # codex:10080 9 resets 2026-12-05T19:00Z -> "Sat 19:00"; with resets_at None -> "Codex weekly 9% · no reset time reported"

def test_summary_lines(self):
    # claude weekly_all 48 resets 2026-12-03T18:00Z; codex 5h 22 (13:05), weekly 9 (2026-12-05T19:00Z),
    # credits_available 2 with the two credits above; the Free full reset offer
    self.assertEqual(view["summary"], [
        "Claude weekly 48% · resets Thu 18:00", "Codex 5h 22% · resets 13:05", "Codex weekly 9% · resets Sat 19:00",
        "Codex: 2 resets, next expires in 3 d 10 h", "Claude: Free full reset, expires in 11 d 11 h"])

def test_waiting_and_error_states(self):
    # claude None -> state "waiting", meters [], message "Waiting for the first reading"
    # claude unhealthy, message "Signed out of Claude Code. Run: tokenoia login claude", windows [],
    #   last_good {"taken_at": …, "data_as_of": "2026-11-29T09:00:00Z", "windows": [weekly_all 99]}
    # -> state "error", meters[0]["stale"] True, stale_as_of "2026-11-29T09:00:00Z", attention False,
    #    summary[0] == "Claude: Signed out of Claude Code. Run: tokenoia login claude"

def test_switched_off_provider_absent(self):  # doc with only "codex" -> [p["id"] for p in view["providers"]] == ["codex"]
def test_extra_text(self):                    # extra {"extra_usage": {"enabled": False, …}} -> "Extra usage: off"; {} -> None
```

- [ ] **Step 2: Run them and see them fail.** Run `PYTHONPATH=src python3 -m unittest tests.test_view -v`. Expected: FAIL (there is no module `tokenoia.view` yet).
- [ ] **Step 3: Implement `view.py`.**
  - **Main meters:** a window is main when its kind is "5h", "weekly" or "monthly", and, for Codex, its key starts with `codex:`.
  - **The forecast:**
    - if `used >= 100`: "Limit reached";
    - otherwise, when `now < resets_at`, `elapsed >= max(15 min, 5 % of the window)` and `used > 0`: `t100 = now + (100 - used) * elapsed / used`. If `t100 < resets_at`, `forecast_at = to_iso(t100)` and the text is `f"Limit around {format_short_local(t100, now, tz)} at this pace"`.
- [ ] **Step 4: Run the suite.** Run `make test`. Expected: all tests pass.
- [ ] **Step 5: Commit** with the subject `feat: the view block: levels, glance meters, forecast, badge, items and texts`.

### Task 6: The state document carries `last_good` and `view`; the CLI rebuilds a stale view

**Files:**
- Modify: `src/tokenoia/state_doc.py`, `src/tokenoia/service.py` (`_state_doc`), `src/tokenoia/cli.py` (`_status`)
- Create: `tests/fixtures/make_view_sample.py`, `tests/fixtures/view_sample.json`
- Test: `tests/test_state_doc.py`, `tests/test_cli_status.py`

**Interfaces:**
- Consumes: Task 5's `build_view`.
- Produces:
  - **`build_state(...)`** gains three keyword-only parameters: `last_good: Mapping[Provider, ProviderSnapshot | None] = {}`, `thresholds: Sequence[int] = (80, 95)` and `tz: tzinfo | None = None`.
    - Every provider section gets `"last_good"`. It is `{"taken_at", "data_as_of", "windows"}`, built from `last_good[p]` with `snapshot_to_dict`'s window format, when that section's health isn't ok and `last_good[p]` is a snapshot; null otherwise.
    - The document gets `"view": build_view(doc, thresholds, now, tz)`.
  - **`Service._state_doc`** passes `last_good={p: store.latest_snapshot(p, healthy_only=True)}` for the providers whose latest snapshot is unhealthy, along with `thresholds=self._config.thresholds` and `tz=self._tz`.
  - **`tokenoia status --json`** rebuilds `view` with the current clock and config when it serves `state.json` because the service is down. If the config is invalid, it keeps the saved view.
  - **`tests/fixtures/view_sample.json`** is `build_view` of `tests/fixtures/state_doc.json`, at that document's `generated_at`, with thresholds `(80, 95)` and `tz=UTC`. It is written by `PYTHONPATH=src python3 tests/fixtures/make_view_sample.py`, and Task 13's QML tests load it.

- [ ] **Step 1: Write the failing tests.**
  - `test_whole_document`: add `"last_good": None` to both sections, and `doc.pop("view")` before comparing.
  - `test_last_good_only_for_errored_provider`: an unhealthy Claude snapshot with `last_good={CLAUDE: S_CLAUDE}` gives `section["last_good"]["windows"][0]["key"] == "session"`. A healthy section has `None`.
  - `test_view_included`: `doc["view"]["providers"][0]["id"] == "claude"`.
  - `test_view_sample_fixture_is_current`: `build_view(fixture, (80, 95), parse_iso(fixture["generated_at"]), UTC) == json.load(view_sample.json)`.
  - In `test_cli_status.py`, `test_status_json_rebuilds_view_from_saved_state`: with the service down, a saved `state.json` whose `view` is `{}`, and the clock at the fixture's `generated_at`, the `--json` output has `"stale": True` and a `view` equal to `view_sample.json`'s.
- [ ] **Step 2: Run them and see them fail.** Run `PYTHONPATH=src python3 -m unittest tests.test_state_doc tests.test_cli_status -v`. Expected: FAIL.
- [ ] **Step 3: Implement it**, then write the fixture with the script.
- [ ] **Step 4: Run the suite.** Run `make test`. Expected: all tests pass, `test_fixtures_sanitized` included.
- [ ] **Step 5: Commit** with the subject `feat: the state document carries last_good and the view, and status --json rebuilds a stale view`.

### Task 7: The tray's content (`tray_view.py`)

**Files:**
- Create: `src/tokenoia/tray_view.py`
- Test: `tests/test_tray_view.py`

**Interfaces:**
- Consumes: a view dict (Task 5).
- Produces:
  - `SIZES = (16, 22, 32, 44, 64)`, the colour constants from Global Constraints, and `REFRESH_ID = 101`.
  - `@dataclass(frozen=True) class TrayContent` with the fields `label: str`, `tooltip_title: str`, `tooltip_html: str`, `rows: tuple[str, ...]`, `status: str` and `pixmaps: tuple[tuple[int, int, bytes], ...]`.
  - `tray_content(view: dict, widget_active: bool, show: str) -> TrayContent`
  - `label(view: dict) -> str`
  - `status(view: dict, widget_active: bool, show: str) -> str`
  - `pixmap(size: int, bars: Sequence[tuple[float, str]]) -> bytes`: ARGB32, bytes A, R, G, B per pixel. One bar is centred and wider; two bars are Claude's on the left and Codex's on the right, filled from the bottom.
  - `menu_label(text: str) -> str`, which doubles each "_" so dbusmenu shows it literally.
- **Rules:**
  - Each provider shows its fullest non-stale glance meter.
  - `rows` are `view["summary"]`, and `tooltip_title` is "Tokenoia".
  - `tooltip_html` is the summary lines, `html.escape`d and joined by `<br>`.
  - A bar for an errored or waiting provider is the track only.

- [ ] **Step 1: Write the failing tests.** Build the views with Task 5's `build_view`, or as small dicts.

```python
def test_label_two_providers(self):        # claude 82 (5h), codex 22 -> "C 82% · X 22%"
def test_label_error_and_one_provider(self):  # claude error -> "C – · X 22%"; codex only -> "X 22%"
def test_label_uses_fullest_glance(self):  # claude weekly 12 + fable 85 -> "C 85%"
def test_label_over_100(self):             # codex 5h 104 -> "X 104%"
def test_status_selection(self):
    self.assertEqual(status(attention_view, False, "auto"), "NeedsAttention")
    self.assertEqual(status(quiet_view, True, "auto"), "Passive")
    self.assertEqual(status(quiet_view, True, "always"), "Active")
    self.assertEqual(status(quiet_view, False, "auto"), "Active")
def test_tooltip_escapes_markup(self):     # offer title "<b>R&D</b>" -> "&lt;b&gt;R&amp;D&lt;/b&gt;" in tooltip_html
def test_menu_label_keeps_underscores(self):  # menu_label("max_tokens") == "max__tokens"
def test_pixmap_bytes(self):
    data = pixmap(22, [(34.0, "normal"), (22.0, "normal")])
    self.assertEqual(len(data), 22 * 22 * 4)
    self.assertEqual(data[0:4], bytes(4))                     # top-left: transparent
    # the bottom row of the left bar is the normal fill: alpha 0xff, then 0x3d 0xae 0xe9
def test_pixmaps_at_every_size(self):      # [p[:2] for p in content.pixmaps] == [(s, s) for s in SIZES]
```

- [ ] **Step 2: Run them and see them fail.** Run `PYTHONPATH=src python3 -m unittest tests.test_tray_view -v`. Expected: FAIL.
- [ ] **Step 3: Implement `tray_view.py`.**
- [ ] **Step 4: Run the suite.** Run `make test`. Expected: all tests pass.
- [ ] **Step 5: Commit** with the subject `feat: the tray's label, tooltip, rows, status and pixmaps from the view`.

### Task 8: The tray item on D-Bus (`tray.py`)

**Files:**
- Create: `src/tokenoia/tray.py`
- Test: `itests/test_tray_dbus.py`, with a fake `org.kde.StatusNotifierWatcher` in the test that records registrations and answers `IsStatusNotifierHostRegistered = true`

**Interfaces:**
- Consumes: Task 7's `TrayContent`, `menu_label` and `REFRESH_ID`.
- Produces: `class TrayItem` with:
  - **`__init__(self, connection, on_refresh: Callable[[], None], pid: int | None = None)`:** it exports `/StatusNotifierItem` (`org.kde.StatusNotifierItem`) and `/MenuBar` (`com.canonical.dbusmenu`, Version 3), owns `org.kde.StatusNotifierItem-{pid}-1`, and watches `org.kde.StatusNotifierWatcher`. It calls `RegisterStatusNotifierItem(name)` each time the watcher appears, but only once it has content, after the first `update()`, so no empty icon ever shows.
  - **`update(self, content: TrayContent) -> None`:** it emits `NewIcon` when the pixmaps change, `NewToolTip` when the tooltip changes, `XAyatanaNewLabel(label, label)` when the label changes, `NewStatus(status)` when the status changes, and `LayoutUpdated(revision, 0)` when the rows change. Each signal goes out only when its part changed.
  - **`host_available(self) -> bool`:** the watcher is present and reports a registered host.
  - **`activation_token: str | None`:** the last token from `ProvideXdgActivationToken`.
  - **`close(self) -> None`.**
- **Properties:**
  - **Identity:** Category "ApplicationStatus", Id "tokenoia", Title "Tokenoia", Status from the content, WindowId 0.
  - **Icons:** IconName "", IconPixmap and AttentionIconPixmap set to the content's pixmaps, the overlay and attention names "", AttentionMovieName "".
  - **ToolTip:** `("", [], title, html)`.
  - **Menu:** ItemIsMenu true, Menu "/MenuBar", IconThemePath "".
  - **Label:** XAyatanaLabel and XAyatanaLabelGuide set to the label, XAyatanaOrderingIndex 0.
- **The menu tree:**
  - root 0, with `children-display "submenu"`;
  - the rows as ids 1..n, with `enabled false` and `menu_label(row)`;
  - separator 100, with `type "separator"`;
  - "Refresh" as id `REFRESH_ID`.
- **The menu calls** behave as in the Phase 0 check (spec section 5):
  - `Event(REFRESH_ID, "clicked", …)` calls `on_refresh()`, and other events are ignored;
  - `EventGroup` answers `[]`, `AboutToShow` answers false, and `AboutToShowGroup` answers `([], [])`;
  - `GetGroupProperties` with an empty id list answers for every item.
- **The other calls:** `Activate`, `SecondaryActivate`, `ContextMenu` and `Scroll` are logged at debug level and do nothing.

- [ ] **Step 1: Write the failing tests.**
  - `test_registers_and_exports`: the watcher got the item's name, and the properties read back as listed (`ItemIsMenu` true, ToolTip title "Tokenoia", five pixmap sizes).
  - `test_get_layout_rows_and_refresh`: `GetLayout(0, -1, [])` lists the rows' labels, then a separator, then "Refresh". `Event(101, "clicked", <"">, 0)` calls `on_refresh` once.
  - `test_update_emits_only_changes`: changing only the label emits `XAyatanaNewLabel` and no `NewIcon`.
  - `test_reregisters_after_watcher_restart`: the watcher releases and retakes its name, and gets two registrations.
  - `test_registers_when_watcher_appears_late`: the item starts first; then the watcher starts and gets one registration.
  - `test_token_kept`: `ProvideXdgActivationToken("kwin-5")` sets `activation_token == "kwin-5"`.
- [ ] **Step 2: Run them and see them fail.** Run `PYTHONPATH=src dbus-run-session -- env TOKENOIA_ITEST_BUS=1 python3 -m unittest itests.test_tray_dbus -v`. Expected: FAIL.
- [ ] **Step 3: Implement `tray.py`** (own the name and watch the watcher with `Gio.bus_own_name_on_connection` and `Gio.bus_watch_name_on_connection`).
- [ ] **Step 4: Run both suites.** Run `make test-integration` and `make test`. Expected: all tests pass.
- [ ] **Step 5: Commit** with the subject `feat: the tray item, a StatusNotifierItem with a dbusmenu, written with Gio`.

### Task 9: Widget presence, `SetWidgetActive`, and `[tray] show`

**Files:**
- Create: `src/tokenoia/widgets.py`
- Modify: `src/tokenoia/config.py` (a field and a key), `src/tokenoia/dbus_api.py` (the XML, the `ApiHandlers` protocol and `_on_call`)
- Test: `tests/test_widgets.py`, `tests/test_config.py`, `itests/test_dbus_api.py`

**Interfaces:**
- Produces:
  - **Config:** `Config.tray_show: str = "auto"`, `TRAY_SHOWS = ("auto", "always", "never")`, and the key `("tray", "show", "tray_show", partial(_choice, choices=TRAY_SHOWS))`.
  - **`class WidgetPresence(watch: Callable[[str, Callable[[], None]], int], unwatch: Callable[[int], None], on_change: Callable[[bool], None])`:**
    - `set_active(sender: str, instance: str, active: bool) -> None`;
    - `active: bool`, true while any (sender, instance) is active;
    - the first entry from a sender starts watching that sender, the last one stops it, and the sender vanishing drops all its entries;
    - `on_change(active)` runs only when `active` flips.
  - **D-Bus:** a new method `<method name="SetWidgetActive"><arg name="instance" type="s" direction="in"/><arg name="active" type="b" direction="in"/></method>`, answered empty. `ApiHandlers.set_widget_active(self, sender: str, instance: str, active: bool) -> None` receives the caller's unique name.

- [ ] **Step 1: Write the failing tests.**
  - `test_active_until_sender_vanishes`: set A/1 true, and `active` is true. Fire A's vanished callback, and `active` is false, with `on_change` called with `[True, False]`.
  - `test_sender_vanishing_drops_entries`: A/1 and A/2 are active, B/1 is active. A vanishes, so the result is still active (B), and A is unwatched exactly once.
  - `test_explicit_false`: set A/1 true, then false: inactive, and unwatched.
  - `test_tray_show_key`: `[tray] show = "never"` gives `tray_show == "never"`, and `show = "sometimes"` raises `ConfigError` naming `tray.show`.
  - In the itest `test_set_widget_active_passes_sender`, a client calls `SetWidgetActive("7", true)`, and the handler gets `(client's unique name, "7", True)`.
- [ ] **Step 2: Run them and see them fail.** Run `PYTHONPATH=src python3 -m unittest tests.test_widgets tests.test_config -v`, then `make test-integration`. Expected: FAIL.
- [ ] **Step 3: Implement it.**
- [ ] **Step 4: Run both suites.** Run `make test` and `make test-integration`. Expected: all tests pass.
- [ ] **Step 5: Commit** with the subject `feat: panel widgets announce themselves with SetWidgetActive; [tray] show`.

### Task 10: Wire the tray into the service, with the "no tray" notice

**Files:**
- Modify: `src/tokenoia/service.py` (`Service`, `_publish`, `tick`, `_local_notifications` and `run_service`)
- Test: `tests/test_service_tray.py`, using `FakeTray`, a test double with `update(content)` recorded in a list and a settable `host_available()`

**Interfaces:**
- Consumes: Task 3's `_local_notifications`, Task 6's `_state_doc` (with `view`), Task 7's `tray_content`, Task 8's `TrayItem`, and Task 9's `WidgetPresence`, `Config.tray_show` and `ApiHandlers.set_widget_active`.
- Produces:
  - **`Service.tray`:** an attribute that `run_service` assigns, as it does `api`. It is None when `config.tray_show == "never"`.
  - **New keyword parameters on `Service.__init__`:**
    - `desktop: str = ""`: `run_service` passes `env.get("XDG_CURRENT_DESKTOP", "")`;
    - `presence_watch: Callable[[str, Callable[[], None]], int] | None = None` and `presence_unwatch: Callable[[int], None] | None = None`: `run_service` passes closures over `Gio.bus_watch_name_on_connection` and `Gio.bus_unwatch_name`. When they are None, senders aren't watched, and entries last until an explicit `false`.
  - **`Service._started_at`** is set to `self._clock.now()` in `start()`.
  - **`Service.set_widget_active(sender, instance, active)`** forwards to the `WidgetPresence` that the Service builds from those callables, with `on_change` calling `_refresh_tray`.
  - **`Service._refresh_tray(now)`:** `tray.update(tray_content(self._state_doc(now)["view"], presence.active, config.tray_show))`. It is called from `_publish`, from every `tick`, and when presence changes.
  - **The tray's Refresh** calls `self.refresh(p)` for each enabled provider.
  - **The "no tray" notice:** `Notification("no-tray", "No tray found", "Tokenoia can't show its tray item. To see it in the top bar, switch on Ubuntu AppIndicators in the Extensions app, then log out and back in.")`. It goes in `_local_notifications(now)` when all of these hold:
    - `tray` is set;
    - `not tray.host_available()`;
    - `now - started_at >= timedelta(seconds=60)`;
    - `"GNOME" in desktop.split(":")`.

    Its key is recorded on this machine only, so it is sent once.

- [ ] **Step 1: Write the failing tests.**
  - `test_publish_updates_tray`: after a read with the fake providers, `fake_tray.contents[-1].label` shows both providers' numbers.
  - `test_tick_updates_tray`: each tick adds one update.
  - `test_widget_active_turns_passive`: `set_widget_active(":1.9", "7", True)` makes the last status "Passive".
  - `test_tray_refresh_reads`: the Refresh callback starts a read of each enabled provider.
  - `test_no_tray_notice_waits_for_grace`: with desktop "ubuntu:GNOME" and no host, a tick at +30 s sends nothing. A tick at +61 s sends key "no-tray" once, and the next tick doesn't send it again.
  - `test_no_tray_notice_not_on_kde`: with desktop "KDE" and no host, nothing is sent after 10 min.
- [ ] **Step 2: Run them and see them fail.** Run `PYTHONPATH=src python3 -m unittest tests.test_service_tray -v`. Expected: FAIL.
- [ ] **Step 3: Implement it**, including `run_service` creating the `TrayItem` after `DBusApi` and closing it in the `finally`.
- [ ] **Step 4: Run both suites.** Run `make test` and `make test-integration`. Expected: all tests pass, `itests/test_run_service.py` included. That test now runs with no watcher on the private bus, so the tray item must not get in its way.
- [ ] **Step 5: Commit** with the subject `feat: the service drives the tray item and tells GNOME users when no tray is there`.

### Task 11: The widget package's skeleton, `palette.js`, `format.js` and `make test-qml`

**Files:**
- Create:
  - `plasmoid/io.github.tokenoia/metadata.json`
  - `plasmoid/io.github.tokenoia/contents/config/main.xml`
  - `plasmoid/io.github.tokenoia/contents/ui/palette.js`
  - `plasmoid/io.github.tokenoia/contents/ui/format.js`
  - `tests/qml/tst_format.qml`, `tests/qml/tst_palette.qml`
  - `tests/test_plasmoid_package.py`
- Modify: `Makefile` (a `test-qml` target, added to `.PHONY`)

**Interfaces:**
- Consumes: Task 4's `tests/fixtures/countdown_cases.json`.
- Produces:
  - **`metadata.json`:**
    - `KPlugin.Id` "io.github.tokenoia", `Name` "Tokenoia", `Description` "Claude and Codex usage limits at a glance";
    - `Icon` "utilities-system-monitor", `Category` "System Information", `License` "MIT";
    - `Version` equal to `tokenoia.__version__`, and `Authors` `[{"Name": the copyright holder named in LICENSE}]`, with no email;
    - `KPackageStructure` "Plasma/Applet", `X-Plasma-API-Minimum-Version` "6.0".
  - **`main.xml`** (KConfigXT, group `General`): `look` String "cockpit", `theme` String "system", `transparency` Int 40 (min 0, max 100).
  - **`format.js`** (`.pragma library`):
    - `countdown(ms)`, the same text as `format_countdown`;
    - `pace(startsAtMs, resetsAtMs, nowMs)`, a number from 0 to 100, or null when either time is null;
    - `ago(ms)`: "40 s ago" under a minute, "3 min ago" under an hour, "2 h ago" otherwise;
    - `parseIso(s)`, epoch ms or null.
  - **`palette.js`** (`.pragma library`):
    - `PALETTES` holds `light`, `dark` and `glass`, with the keys and values from Global Constraints;
    - `resolve(theme, systemIsDark, transparency)` returns a palette object. "system" picks light or dark, and "transparent" is glass with `bg` at opacity 1 − transparency/100;
    - `fill(level, pal)` (ok, waf or crf), `text(level, pal)` (tx for normal, wa or cr otherwise), and `popupTint(transparency)`, `#AARRGGBB` of rgb(22,24,32) at opacity max(0.45, 1 − transparency/100).
  - **`make test-qml`:**
    - it finds `qmltestrunner6`, `qmltestrunner` or `/usr/lib/qt6/bin/qmltestrunner`, and runs it with `QT_QPA_PLATFORM=offscreen QML_XHR_ALLOW_FILE_READ=1 <runner> -input tests/qml`;
    - without a runner, it prints `qmltestrunner not found: sudo apt install qt6-declarative-dev-tools qml6-module-qttest` and exits 0;
    - QML tests import the package with `import "../../plasmoid/io.github.tokenoia/contents/ui"` and its JS with `import "../../plasmoid/io.github.tokenoia/contents/ui/format.js" as Format`.

- [ ] **Step 1: Check that the tools are installed.** Run `make test-qml`, once the target exists, or `ls /usr/lib/qt6/bin/qmltestrunner`. If the runner is missing, stop and report NEEDS_CONTEXT, because the user said they would install it.
- [ ] **Step 2: Write the failing tests.**
  - `tst_format.qml`, `test_countdown_cases`: it reads `tests/fixtures/countdown_cases.json` with `XMLHttpRequest` and compares each case.
  - `test_pace`: (0, 300 min, 139 min) gives about 46.33; after the reset it gives 100; before the start, 0; with a null time, null.
  - `test_ago`: 40 000 ms gives "40 s ago", 180 000 gives "3 min ago", and 7 200 000 gives "2 h ago".
  - `tst_palette.qml`:
    - `resolve("system", true, 0).bg` is `#16181d`;
    - `resolve("light", true, 0).bg` is `#ffffff`;
    - `resolve("transparent", false, 75).bg` is `#40` + `0e1016` (opacity 0.25);
    - `fill("warn", light)` is `#f0a020`, and `text("warn", light)` is `#b45f00`;
    - `popupTint(90)` has alpha `0x73` (0.45).
  - In `test_plasmoid_package.py`, `test_metadata` checks the keys and values above, the version included, and that `Authors` has no `Email`. `test_config_defaults` parses `main.xml` and checks the three defaults.
- [ ] **Step 3: Run them and see them fail.** Run `make test-qml` and `make test`. Expected: FAIL.
- [ ] **Step 4: Implement the files and the target.**
- [ ] **Step 5: Run the suites.** Run `make test-qml` and `make test`. Expected: all tests pass.
- [ ] **Step 6: Commit** with the subject `feat: the Plasma widget's package, palette and formatting, with QML tests`.

### Task 12: `Dial`, `Bar` and `Glyph`

**Files:**
- Create: `contents/ui/Dial.qml`, `contents/ui/Bar.qml`, `contents/ui/Glyph.qml` (under `plasmoid/io.github.tokenoia/`)
- Test: `tests/qml/tst_dial.qml`, `tests/qml/tst_bar.qml`

**Interfaces:**
- Consumes: Task 11's `palette.js`.
- Produces:
  - **`Dial`:** the properties `real size: 104`, `real used`, `var pace` (number or null), `string level: "normal"`, `var thresholds: [80, 95]`, `var pal`, `bool mini`, `bool face`, `bool ticks`, `bool needle`, `string label` and `string accessibleName`.
    - It exposes read-only `real valueAngle` (150 + 2.4 × clamp(used, 0, 100)), `var paceAngle` (null, or 150 + 2.4 × pace), and `color fillColor` (`palette.fill(level, pal)`).
    - It draws with `Shape` / `PathAngleArc` following the mockups' `DIAL`: the track, the value arc, ticks every 10 % (longer at 0, 50 and 100) when `ticks` is set, threshold bands outside the ring from `thresholds` (`waf` up to the upper threshold, `crf` from it to 100), and the digits ("82%") in `text(level, pal)` at warn and above.
    - The even-pace mark is a triangle outside the ring pointing in, or a notch across the ring when `mini`. It has a tooltip area reading "Even pace: N % of this window has passed".
  - **`Bar`:** the properties `real used`, `var pace`, `string level`, `var pal`, `real barHeight: 8` and `string accessibleName`. It exposes read-only `real fillFraction` (clamp(used, 0, 100) / 100) and `real paceX` (−1 when pace is null). It follows the mockups' `BAR`, with the 2 px pace tick and the same tooltip.
  - **`Glyph`:** the properties `string letter`, `color tint`, `real size: 18` and `bool badge`. It shows the letter on its tint, and when `badge` is set, an amber dot (`#ffb224`) at the top right.

- [ ] **Step 1: Write the failing tests.**
  - `test_value_angle`: used 0, 50, 100 and 120 give 150, 270, 390 and 390.
  - `test_pace_angle`: a null pace gives null, and 46 gives 260.4.
  - `test_fill_color`: normal, warn and critical on light give `#1f6feb`, `#f0a020` and `#e5484d`.
  - `test_bar_geometry`: at width 200, used 34 and pace 46 give fillFraction 0.34 and paceX 92.
  - `test_accessible_name`: the property is bound to `Accessible.name`.
- [ ] **Step 2: Run them and see them fail.** Run `make test-qml`. Expected: FAIL.
- [ ] **Step 3: Implement the three components.**
- [ ] **Step 4: Run the suites.** Run `make test-qml` and `make test`. Expected: all tests pass.
- [ ] **Step 5: Commit** with the subject `feat: Dial, Bar and Glyph drawn from the mockups' geometry`.

### Task 13: `ProviderCard`, `ItemsList` and `Legend`

**Files:**
- Create: `contents/ui/ProviderCard.qml`, `contents/ui/ItemsList.qml`, `contents/ui/Legend.qml`
- Test: `tests/qml/tst_card.qml`, which loads `tests/fixtures/view_sample.json`

**Interfaces:**
- Consumes: Task 6's `view_sample.json` shape, Task 11's `format.js` and `palette.js`, and Task 12's components.
- Produces:
  - **`ProviderCard`:** the properties `var provider` (a view provider), `string look: "cockpit"`, `var pal`, `var thresholds` and `real nowMs`.
    - **Header:** Glyph, name, plan, and "read {ago}" (or "as of HH:MM", greyed, when the provider is stale).
    - **Cockpit:** an inset panel (`pal.inset`) with one 104 px `Dial` (face, ticks, label) per glance meter, with "resets {resets_text}" and "in {countdown}" under each, then `Bar`s for the other meters, then `forecast_text` in the level's text colour.
    - **Bars:** a labelled 8 px `Bar` per meter, with "resets … · in …" beneath.
    - **Errors and waiting:** the message in plain text.
    - **Read-only, for tests:** `int dialCount` and `int barCount`.
    - **Accessible names:** each Dial and Bar gets `"{name} {short}, {round(used)} percent used, even pace {round(pace)} percent, resets {resets_text}"`, without the pace part when pace is null.
  - **`ItemsList`:** the properties `var items`, `var pal` and `real nowMs`. Under the header "Reset credits and offers", each item shows its title and a chip "{expires_text} · in {countdown}", amber (`pal.hot` and `pal.wa`) when `hot`.
  - **`Legend`:** the properties `string look` and `var pal`. It shows the even-pace mark for the look, then the exact text "Even pace: how much of the window has passed. Past this mark, you'll run out before the reset."

- [ ] **Step 1: Write the failing tests.** Each uses a card for the sample view's Claude provider, unless it says otherwise.
  - `test_cockpit_counts`: in Cockpit, `dialCount` equals that provider's glance meter count and `barCount` the rest.
  - `test_bars_counts`: in Bars, `dialCount` is 0 and `barCount` is every meter.
  - `test_countdown_text`: with `nowMs` set to the sample's `generated_at`, the card contains the text `"in " + Format.countdown(resetsAt - nowMs)`.
  - `test_error_message`: an error provider dict shows its message, and its meters are drawn with `pal.mu`.
  - `test_items_hot_chip`: a hot item's chip uses `pal.hot`.
  - `test_legend_text`: the exact sentence.
- [ ] **Step 2: Run them and see them fail.** Run `make test-qml`. Expected: FAIL.
- [ ] **Step 3: Implement the three components.**
- [ ] **Step 4: Run the suites.** Run `make test-qml` and `make test`. Expected: all tests pass.
- [ ] **Step 5: Commit** with the subject `feat: provider cards in both looks, the credits and offers list, and the even-pace legend`.

### Task 14: The D-Bus bridge (`Bridge.qml`)

**Files:**
- Create: `contents/ui/Bridge.qml`
- Test: the static checks in Step 2. It imports Plasma modules, so `qmltestrunner` can't load it.

**Interfaces:**
- Produces: a `Bridge` item with:
  - **properties:** `var doc: null`, `bool serviceUp`, `bool fromService`, `string errorText`, `string refreshNote`, `string instanceId` and `bool announce` (true in a panel);
  - **functions:** `refresh()` and `setWidgetActive(active: bool)`;
  - **timing:** the views see `doc` change at most once per 30 s, always ending on the latest document.
- **Behaviour:**
  - **While up:** a `DBusServiceWatcher` watches `io.github.tokenoia`. While it is registered, the bridge calls `GetSnapshot` at once and every 60 s through `SessionBus.asyncCall({service: "io.github.tokenoia", path: "/io/github/tokenoia", iface: "io.github.tokenoia.Service1", member: "GetSnapshot", arguments: [], signature: ""})`, and a `SignalWatcher` on the same service, path and interface takes `SnapshotChanged`.
  - **Signal naming** (confirmed from plasma-workspace's `components/dbus/dbussignalwatcher.cpp`, 2026-11-29): the watcher calls the function named `"dbus" + member` on itself, so the handler is `function dbusSnapshotChanged(json)`. Each D-Bus argument arrives as a separate JS argument. The watcher connects only once `service`, `path` and `iface` are all non-empty, and it ignores signals from other interfaces. Note this rule in a comment beside the handler.
  - **Announcing:** when `announce` is set and the service registers, or re-registers, the bridge calls `SetWidgetActive(instanceId, true)` (signature `"sb"`). On `Component.onDestruction` it calls `SetWidgetActive(instanceId, false)`.
  - **While down:** a `Plasma5Support.DataSource` on the `executable` engine runs `sh -c 'command -v tokenoia >/dev/null && exec tokenoia status --json || exec "$HOME/.local/bin/tokenoia" status --json'` every 60 s. It parses stdout into `doc`, with `fromService` false. If the command fails, `errorText` is "Tokenoia isn't installed or can't run: {stderr's first line}".
  - **`refresh()`** calls `Refresh(p)` for each provider in `doc.view.providers`. A refusal sets `refreshNote` to "Refresh possible in {countdown}" for that wait.

- [ ] **Step 1: Check the D-Bus module's API.** Read `/usr/lib/x86_64-linux-gnu/qt6/qml/org/kde/plasma/workspace/dbus/dbusplugin.qmltypes`, and confirm the names used above: `SessionBus`, `asyncCall`, `DBusPendingReply`, `SignalWatcher` and `DBusServiceWatcher`.
- [ ] **Step 2: Implement `Bridge.qml`**, and lint it with `qmllint -I /usr/lib/x86_64-linux-gnu/qt6/qml plasmoid/io.github.tokenoia/contents/ui/Bridge.qml` (from `qt6-declarative-dev-tools`). Expected: no errors. Warnings about Plasma types qmllint can't resolve are acceptable; list them in the report.
- [ ] **Step 3: Extend the package test.** Add `test_unstable_imports_only_in_bridge` to `test_plasmoid_package.py`: no file under `contents/ui` except `Bridge.qml` contains `org.kde.plasma.workspace.dbus` or `org.kde.plasma.plasma5support`. Run `make test`. Expected: all tests pass.
- [ ] **Step 4: Commit** with the subject `feat: the widget's bridge to the service, with the status --json fallback`.

### Task 15: The widget itself: `main.qml`, the compact view, the popup and the desktop form

**Files:**
- Create: `contents/ui/main.qml`, `contents/ui/CompactView.qml`, `contents/ui/FullView.qml`
- Test: `test_plasmoid_package.py` (extend it), qmllint

**Interfaces:**
- Consumes: Task 14's `Bridge`, Task 13's components, and Task 11's palette and format.
- Produces:
  - **`main.qml`:** a `PlasmoidItem` with one `Bridge`. Its `announce` is true when `Plasmoid.formFactor` is Horizontal or Vertical, and its `instanceId` is `String(Plasmoid.id)`.
  - **Placement:** in a panel, `compactRepresentation: CompactView` and `fullRepresentation: FullView`. On the desktop (Planar), `preferredRepresentation: fullRepresentation` and `Plasmoid.backgroundHints: PlasmaCore.Types.NoBackground`.
  - **Tooltip:** `toolTipMainText` "Tokenoia" and `toolTipSubText` set to `view.summary` joined by newlines.
  - **Timers:** a 1 s `nowMs` timer runs only while `expanded`, and a 30 s timer runs on the desktop. There is no timer in the compact view.
  - **`CompactView`:**
    - per provider, a Glyph (with the badge when an item for that provider is hot), then mini Dials (30 px) for glance meters in Cockpit, or 34 px Bars with "NN%" beside them in Bars;
    - a 12 px gap between providers, and a column layout in a vertical panel;
    - colours from `palette.resolve("system", Kirigami.Theme.backgroundColor is dark, 0)`, whatever the theme setting;
    - stale meters grey, and a waiting provider "–".
  - **`FullView`:**
    - about 386 px wide;
    - a header with "Tokenoia", a Refresh button (`bridge.refresh()`) and a ⋮ button (wired in Task 16);
    - a `ProviderCard` per provider, the `ItemsList`, the `Legend`, and "Updated {ago}";
    - a plain banner when `!bridge.fromService`: "Tokenoia isn't running. Start it with: systemctl --user start tokenoia" (above the saved data);
    - `bridge.errorText` and `bridge.refreshNote` when set.
  - **`FullView` background:**
    - in the panel popup, `palette.resolve(theme, …, transparency)`, with the Transparent theme tinted by `popupTint(transparency)`;
    - on the desktop, its own rounded rectangle in `pal.bg`. At a transparency of 70 % or more, the text gets a soft shadow through the text style (`style: Text.Raised`, `styleColor: "#99000000"`), with no graphical-effects import.

- [ ] **Step 1: Extend the package test.** Add `test_views_exist_and_main_wires_them` to `test_plasmoid_package.py`: `main.qml`, `CompactView.qml` and `FullView.qml` exist; `main.qml` mentions `compactRepresentation`, `fullRepresentation` and `NoBackground`; and no QML file under `contents/ui` imports a file that doesn't exist (check the quoted imports). Run `make test`. Expected: FAIL.
- [ ] **Step 2: Implement the three files**, and lint them with `qmllint -I /usr/lib/x86_64-linux-gnu/qt6/qml` on each. Expected: no errors.
- [ ] **Step 3: Run the suites.** Run `make test` and `make test-qml`. Expected: all tests pass.
- [ ] **Step 4: Commit** with the subject `feat: the panel widget, its popup, and the same widget on the desktop`.

### Task 16: Look, theme and transparency: the context menu, the ⋮ menu, the popover and the settings page

**Files:**
- Create: `contents/ui/TransparencyPopover.qml`, `contents/ui/ConfigAppearance.qml`, `contents/config/config.qml`
- Modify: `contents/ui/main.qml`, `contents/ui/FullView.qml`
- Test: `test_plasmoid_package.py` (extend it), qmllint

**Interfaces:**
- Consumes: the config keys `look`, `theme` and `transparency` (Task 11).
- Produces:
  - **The context menu:** `Plasmoid.contextualActions` holds:
    - a "Look" `PlasmaCore.Action` whose `menu` has "Cockpit" and "Bars", checkable, in an exclusive `PlasmaCore.ActionGroup`, bound to `Plasmoid.configuration.look`;
    - a "Theme" action whose menu has "System", "Light", "Dark" and "Transparent", bound to `theme`;
    - "Transparency…" (it opens the popover);
    - a separator, then "Refresh".
  - **The ⋮ button** in `FullView` opens a `PlasmaComponents.Menu` with the same entries, bound to the same keys.
  - **`TransparencyPopover`:**
    - a slider (0–90 in the panel, 0–100 on the desktop), its value as "NN %", the line "Switches to the transparent theme", and a Done button;
    - moving the slider sets `transparency` and sets `theme` to "transparent";
    - in the panel it is a `PlasmaCore.Dialog` with `visualParent` set to the widget; on the desktop it is a popup inside the widget;
    - it closes on Done, on Esc and on a click outside.
  - **The settings page:** `config.qml` declares one `ConfigCategory`, "Appearance" (icon `preferences-desktop-color`), with source `ConfigAppearance.qml`. That page binds `cfg_look`, `cfg_theme` and `cfg_transparency` to radio buttons and a slider.

- [ ] **Step 1: Extend the package test.** Add `test_menu_and_settings_wired` to `test_plasmoid_package.py`: `main.qml` mentions `contextualActions` and `ActionGroup`; `config.qml` names `ConfigAppearance.qml`; and `ConfigAppearance.qml` has `cfg_look`, `cfg_theme` and `cfg_transparency`. Run `make test`. Expected: FAIL.
- [ ] **Step 2: Implement the pieces**, and lint them with qmllint as in Task 15. Expected: no errors.
- [ ] **Step 3: Run the suites.** Run `make test` and `make test-qml`. Expected: all tests pass.
- [ ] **Step 4: Commit** with the subject `feat: switch look, theme and transparency from the native menu, the ⋮ menu or the settings page`.

### Task 17: Install targets, CI and the README

**Files:**
- Modify: `Makefile` (`install-user` and `uninstall-user`, with `KPACKAGETOOL ?= kpackagetool6`), `tests/test_install.py`, `.github/workflows/ci.yml`, `README.md`

**Interfaces:**
- Produces:
  - **`install-user`:** when `$(KPACKAGETOOL)` exists, it runs `$(KPACKAGETOOL) -t Plasma/Applet -u plasmoid/io.github.tokenoia || $(KPACKAGETOOL) -t Plasma/Applet -i plasmoid/io.github.tokenoia`. Without it, it prints one line saying the widget was skipped.
  - **`uninstall-user`:** it runs `-$(KPACKAGETOOL) -t Plasma/Applet -r io.github.tokenoia`.
  - **CI:**
    - it installs `qt6-declarative-dev-tools qml6-module-qttest qml6-module-qtquick qml6-module-qtquick-shapes` too;
    - it runs `make test-qml` after the unit tests;
    - the lint step compiles `tests/fixtures/make_view_sample.py` as part of `tests`.
  - **README,** a new section "At a glance":
    - adding the panel widget (right-click the panel, "Add Widgets…", Tokenoia) and the desktop widget;
    - Look, Theme and Transparency from the right-click menu;
    - the tray item on KDE (hidden while the panel widget is in use) and on GNOME (the label in the top bar, a single click for the menu);
    - `[tray] show` in the Configuration block;
    - `make test-qml` and its packages under Development.

- [ ] **Step 1: Write the failing test.** In `tests/test_install.py`, `test_widget_install_and_removal` uses a stand-in `KPACKAGETOOL` script that logs its arguments. `install-user` logs `-t Plasma/Applet -u plasmoid/io.github.tokenoia`, and when `-u` fails, the `-i` call too. `uninstall-user` logs `-t Plasma/Applet -r io.github.tokenoia`. Run `make test`. Expected: FAIL.
- [ ] **Step 2: Implement the targets**, then update the CI and the README.
- [ ] **Step 3: Run the suites.** Run `make test` and `python3 -m compileall -q src tests itests`. Expected: all tests pass and no output.
- [ ] **Step 4: Commit** with the subject `feat: make install-user installs the Plasma widget; CI runs the QML tests; README covers the glance`.

### Task 18: The GNOME check list, and the main spec brought up to date

**Files:**
- Create: `docs/superpowers/plans/2026-11-29-tokenoia-phase2-gnome-check.md`
- Modify: `docs/design/2026-11-27-tokenoia-design.md` (7.7.1, 7.7.2, 7.8 and 11)

**Interfaces:**
- Produces:
  - **The check list:** numbered steps the user runs on the Ubuntu GNOME machine, each with what they should see:
    1. Install: `make install-user`, then `systemctl --user enable --now tokenoia.service`.
    2. With Ubuntu AppIndicators on, the label "C nn% · X nn%" shows in the top bar.
    3. A single click opens the menu with the rows and Refresh, and Refresh updates within a minute.
    4. A double click does nothing in Phase 2.
    5. The notifications: the Codex credits heads-up, and the reminder for an offer added with an expiry about 1 h away.
    6. With the extension switched off and the session restarted, there is one "No tray found" notification about a minute after login, and none at later logins.
    7. `tokenoia status` matches the label.

    The list also says what to send back if something differs.
  - **The main spec, corrected:**
    - 7.7.1 and 7.7.2: no "Open dashboard" or "Settings" before Phase 3; `ItemIsMenu` until then; the glance meters; `[tray] show`; `SetWidgetActive`;
    - 7.8: the `view` and `last_good` keys and the new method;
    - 11: a "From the Phase 2 build" entry for each ruling the build made.

- [ ] **Step 1: Write both documents.** Check every command in the check list against the README and the Makefile.
- [ ] **Step 2: Commit** with the subject `docs: the GNOME check for the end of Phase 2, and the spec brought up to date`.

### After the tasks (the controller, with the user's OK at each step)

- [ ] **Run the whole suite.** `make test`, `make test-integration` and `make test-qml`, all passing. Then the whole-branch review from subagent-driven-development.
- [ ] **The hands-on KDE check.** Ask before each part:
  - reinstall the service (`make install-user`, then `systemctl --user restart tokenoia.service`);
  - the widget is installed by the same target;
  - add it to the panel and the desktop;
  - check both looks, the three themes, the transparency popover, the menus' legibility, Refresh, the popup's countdown, and the tray turning Passive while the panel widget is in use.

  Fix what it finds as tasks in this plan.
- [ ] **Hand over the GNOME check** to the user, using the list from Task 18.
