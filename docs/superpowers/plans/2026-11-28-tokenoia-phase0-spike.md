# Tokenoia Phase 0: Spike Checklist

> Throwaway experiments: no tests, no reviews, and the spike code is not kept. The outputs are the Findings table at the end and the sanitized fixtures that Phase 1's parsers are built against.

**Goal:** prove on this machine that Tokenoia can read Claude and Codex usage through the official programs, measure what a long-lived Claude helper costs, check that a Gio tray item exports its label, tooltip, pixmap and menu, and record sanitized sample outputs.

**Spec:** `docs/design/2026-11-27-tokenoia-design.md`: sections 7.3, 7.4, 7.7.2 and Phase 0 in section 8.

**Timing:** Phase 1 doesn't wait for the whole spike. Tasks 1–6 need nothing from it, Tasks 7–9 need only S4 (they can start on synthetic fixtures), and Tasks 10–11 wait for S1–S3.

## Rules

- **Prerequisite:** the Claude Code CLI and the VS Code extension are both updated to 2.1.329 or newer. Check with `claude --version`, and in VS Code under Extensions → Claude Code. Don't start S1–S3 before this. S4 and S5 don't need it.
- **Official binaries only.** Never open `~/.claude/.credentials.json` or `~/.codex/auth.json`.
- **Empty folder for Claude.** Claude probes run from `~/.local/state/tokenoia-spike/claude-probe/`, which must be empty.
- **Budget:** at most 8 Claude usage reads in the whole spike, at least 10 min apart. Each helper spawn counts as a read, and so does each further usage request in the same helper. The steps below use 5, or 6 with the S1 fallback. The usage endpoint is rate-limited, and your own Claude Code sessions draw on the same budget.
- **Stop on a rate limit.** If an error message, stderr or a `result` text mentions a rate limit or 429, stop all Claude steps for 60 min. Save that text, sanitized, as `tests/fixtures/claude/lockout.txt` for Task 11. Field names such as `rate_limits` don't count.
- **Clean exits.** End every child process by closing its stdin. Never `kill -9`. Drivers spawn children with `start_new_session=True`, so Ctrl+C in the terminal doesn't reach them. If an expected response or `result` line hasn't arrived within 90 s, the driver closes stdin.
- **Where to work:** in `spike/` inside the project repository. Before writing any output, create the repository's `.gitignore` with the line `spike/` (Phase 1 Task 1 adds the rest).
- **Sanitize before saving fixtures.** Before copying anything into `tests/fixtures/`:
  - replace emails, names and account/org/user ids with placeholders: `user@example.com`, `acct-123`, `org-123`, `acc-1`. Replace credit ids with `cr-1`, `cr-2`, … and any other UUID (session or message ids) with `id-1`, `id-2`, …;
  - replace home-directory paths with `~`, and credit titles and descriptions with neutral text such as `Reset credit` (a null stays null);
  - keep the numbers and timestamps;
  - run `grep -nEi 'eyJ|sk-|@|[0-9a-f]{8}-[0-9a-f]{4}-|/home/|<your name>'` on the result, with your first name and surname in place of `<your name>` (as `first|last`), and fix every hit except the placeholder email. Task 1's `tests/test_fixtures_sanitized.py` repeats most of these checks in `make test`.

## S1: Claude usage through `/usage`

- [x] Write `spike/drive_claude.py`. It should:
  1. Spawn `claude -p --input-format stream-json --output-format stream-json --verbose --no-session-persistence --safe-mode` with the probe folder as its working directory.
  2. Write `{"type":"control_request","request_id":"init-1","request":{"subtype":"initialize","hooks":null}}`.
  3. Wait for the matching `control_response`.
  4. Send `{"type":"user","message":{"role":"user","content":"/usage"}}`.
  5. Print every output line with a timestamp until a `result` line arrives, then close stdin.
- [x] Run it once and save the raw output to `spike/out/claude_usage_cmd.jsonl`.
- [ ] Record:
  - Did `--safe-mode` work together with `-p`? If it errors, rerun 10 min later with the isolation flags from spec 7.3 and record that.
  - Isolation, for each flag set you run: save the sanitized `system`/`init` line as `tests/fixtures/claude/system_init_<flags>.jsonl` (`safe_mode` or `isolation_fallback`). Record its `mcp_servers`, `plugins` and `skills`/`slash_commands`, any hook message, and when it arrived: after initialize, or only after `/usage`. If no init line arrives, record that. Isolation holds only if `mcp_servers` and `plugins` are empty and no hook message appears; otherwise that flag set fails (spec 7.3).
  - Did a `usage_report` line appear? What is its exact envelope (`type`/`subtype`, and where `limits[]` and `extra_usage` with its currency sit)?
  - Did any `assistant` line appear? That would mean a model turn: note it, and don't send `/usage` again.
  - The shape of the `result` line. Save it sanitized as `tests/fixtures/claude/usage_result.jsonl`.

## S2: Claude usage through `get_usage`

- [x] Add a mode to the driver that sends `{"type":"control_request","request_id":"usage-1","request":{"subtype":"get_usage","skip_behaviors":true}}` after initialize, then the same request with `"request_id":"usage-2"` at least 10 min later from the same helper, as the long-lived helper would.
- [x] Run it once and save `spike/out/claude_get_usage.jsonl`. Between the two requests, use Claude Code in another session until claude.ai's usage page shows a higher figure than usage-1 did.
- [ ] Record:
  - the response envelope and the field names under `rate_limits`: `five_hour`, `seven_day`, `model_scoped`, `extra_usage` (with its currency field), `subscription_type`, `rate_limits_available`;
  - any fetched-at, age or cache field, here or in S1's `usage_report`;
  - freshness: usage-2 is fresh if it shows that higher figure. If it repeats usage-1's figures, record "can be cached".

## S3: Cost of a long-lived helper

- [x] Start the helper, send initialize and read usage once: with `/usage` if S1 produced a `usage_report` without a model turn, otherwise with `get_usage`. Leave it idle for 10 minutes while you use Claude Code in another session, as in S2. Then read usage once more from the same helper.
- [ ] Record:
  - RSS and CPU time of the helper and its children (`ps -o pid=,rss=,time= -p <pid> --ppid <pid>`, RSS summed): at start, right after the first read, and after the 10 idle minutes, before the second read. Idle CPU is the CPU time added over those 10 minutes; 1 % is 6 s.
  - the time from spawn to the initialize response;
  - whether the second read is fresh, judged as in S2. With `/usage`, this is the freshness of `usage_report`.
- [ ] Decide the default `helper_mode`:
  - `long-lived` if the RSS stays at or under 150 MB and idle CPU at or under 1 %;
  - otherwise show the user these numbers first, and choose `long-lived` only if they agree. Above 250 MB, choose `on-demand`.

  The decision becomes Phase 1 Task 5's `claude_helper_mode` default and the value its test asserts.

## S4: Codex app-server

- [x] Write `spike/drive_codex.py`. It spawns the bundled `codex app-server`; the path is the newest folder from `ls -d ~/.vscode/extensions/openai.chatgpt-*-linux-x64 | sort -V | tail -1`, plus `/bin/linux-x86_64/codex`. Then it sends these lines one at a time. After each request it waits for the line with the same `id` and a `result` or `error`. `initialized` is a notification: nothing answers it, so the driver doesn't wait after it.
  1. `{"id":0,"method":"initialize","params":{"clientInfo":{"name":"tokenoia","title":"Tokenoia","version":"0.0.0-spike"}}}`
  2. `{"method":"initialized"}`
  3. `{"id":1,"method":"account/read","params":{"refreshToken":false}}`
  4. `{"id":2,"method":"account/rateLimits/read","params":{"excludeResetCreditDetails":true}}`
  5. `{"id":3,"method":"account/rateLimits/read"}`

  It prints every line it receives with its timing, then closes stdin.
- [x] Save `spike/out/codex.jsonl`.
- [x] Record:
  - whether the handshake works without `"jsonrpc"`;
  - whether `excludeResetCreditDetails` is accepted;
  - whether request id 2's result still has `rateLimitResetCredits.availableCount`, and whether its `credits` is null or missing;
  - your plan type;
  - the reset credits listed (count and expiries);
  - call latency;
  - any notifications received.

## S5: Tray item export (KDE)

- [x] Write `spike/sni.py` with Gio, about 150 lines (run 2026-11-29 from the session's scratch folder instead, to keep `spike/` untouched). It:
  - owns `org.kde.StatusNotifierItem-<pid>-1`;
  - exports `/StatusNotifierItem` with `Category=ApplicationStatus`, `Id=tokenoia`, `Title=Tokenoia`, `Status=Active`, `IconName=""` (so the tray has to draw the pixmap), `XAyatanaLabel="C 34% · X 22%"`, `ToolTip=("", [], "Tokenoia", "Claude 5h 34 %<br>Codex weekly 47 %")` and `Menu=/MenuBar`;
  - sets `IconPixmap` to one 22x22 ARGB32 image in network byte order (bytes A, R, G, B per pixel) showing two bars, filled to 34 % and 22 %;
  - exports a minimal `com.canonical.dbusmenu` at `/MenuBar`: `GetLayout` returns a root with the items "Open dashboard" and "Refresh", and `Event` prints the item it receives;
  - registers itself through `org.kde.StatusNotifierWatcher.RegisterStatusNotifierItem`.
- [x] Check:
  - the icon appears in the Plasma tray as the two-bar pixmap, with the tooltip;
  - right-clicking it opens the menu with both items, and choosing one prints its `Event`;
  - `gdbus introspect --session --dest org.kde.StatusNotifierItem-<pid>-1 --object-path /StatusNotifierItem` lists `XAyatanaLabel`, `ToolTip`, `IconPixmap` and `Menu`;
  - `gdbus call --session --dest org.kde.StatusNotifierItem-<pid>-1 --object-path /MenuBar --method com.canonical.dbusmenu.GetLayout -- 0 -1 '[]'` returns both items. Without the `--`, gdbus reads `-1` as an option.

## S6: Claude Code add-on (only if S1 and S2 both fail and the user confirms)

- [ ] Write a minimal add-on that reads `$.session.usage()` and, on each `session.measure`, writes the numbers to `~/.local/state/tokenoia-spike/addon-usage.json`. Use Claude Code normally for a few minutes.
- [ ] Record the shape of `$.session.usage()` and when `session.measure` fires. Save a sanitized sample as `tests/fixtures/claude/addon_usage.json`, add a Findings row, and plan the add-on route for Tasks 10–11 before they start.

## Fixtures to hand over to Phase 1

- [ ] Claude, in `tests/fixtures/claude/`, all sanitized: `initialize_response.json`, `system_init_<flags>.jsonl`, `usage_report_max.jsonl` (the `usage_report` line), `usage_result.jsonl` (the `result` line after `/usage`) and `get_usage_max.json`. Add `lockout.txt` only if a rate limit appeared. Use your real plan name in the file names if it isn't Max. If S1 produced no `usage_report` line but S2 works, write `usage_report_max.jsonl` by hand in the documented `limits[]` shape (`kind`, `percent`, `resets_at`, `is_active`, and `scope.model.display_name` for `weekly_scoped`) from the `get_usage_max.json` numbers, and mark it synthetic in the Findings. If only the isolation fallback worked, Task 11's fake replays `system_init_isolation_fallback.jsonl`.
- [ ] Codex, in `tests/fixtures/codex/`, sanitized: `ratelimits_<plan>_recorded.json`, the full `result` of request id 3, and `account_read_<plan>_recorded.json`, the `result` of request id 1. The `_recorded` suffix applies on every plan, because Phase 1 Task 7 owns synthetic fixtures under the plain names (such as `ratelimits_plus.json`, `ratelimits_free.json` and `ratelimits_business.json`).

## Findings (fill in)

| Check | Result | Phase 1 consequence |
|---|---|---|
| `--safe-mode` together with `-p` | Works on 2.1.332, signed in or not: initialize succeeds, exit 0 when stdin closes, empty stderr | Task 11 flags: ship `--safe-mode`; keep the fallback for builds that reject it |
| Isolation confirmed (init line: no MCP servers, plugins or hook messages) | By what loaded, yes: `mcp_servers` empty, no hook lines, no plugin-namespaced skills, commands or agents. But `plugins` always lists 17–18 entries that don't load, and the init line arrives only with the first user message | Task 11 isolation check (ruling 2026-11-28): judge what loaded, from the initialize reply's commands and agents; the `plugins` list alone doesn't fail it |
| `/usage` → `usage_report`, and its envelope | Yes, signed in: a `usage_report` key on the synthetic assistant line, `usage_report.rate_limits.limits[]` (kind, group, percent, resets_at, scope, severity, is_active) and `extra_usage` with `currency`; about 1 s per read. Not signed in, /usage prints only session-cost text | Tasks 10–11: take the report from the assistant line whose `local_command_run.command` is "usage" |
| Any model turn on `/usage`? | No: the assistant line's model is `<synthetic>` with zero tokens; `num_turns` 0 | Task 11: get_usage first, /usage as the fallback (`usage_command` false; ruling 2026-11-28); a model turn means a real model name or non-zero tokens |
| `get_usage` envelope and field names | `response.response{session, subscription_type, rate_limits_available, rate_limits, behaviors}`; under `rate_limits`: `five_hour`, `seven_day{utilization, resets_at, …}`, `seven_day_opus`, `seven_day_sonnet`, `model_scoped[{display_name, utilization, resets_at}]`, `extra_usage{…, currency, decimal_places}`, `limits[]`, `spend`, `seven_day_breakdown{as_of, …}` and ~30 null codename fields. This Ultra account (subscription_type "max") has no 5-hour window | Task 10: the pinned paths hold; plan from `subscription_type` |
| Freshness of `usage_report` / `get_usage`: fresh, a fetched-at field, or "can be cached" | Both fetch from the server on every read (resets_at recomputed, sub-second jitter); get_usage carries `rate_limits.seven_day_breakdown.as_of`, equal to the request time | Task 10 `data_as_of`: get_usage → `as_of` (else taken_at); usage_report → taken_at |
| Helper RSS and CPU time at start / after the read / after 10 min | 203 / 229 / 192 MiB (237 MiB after a /usage read), one process; idle CPU 0.54 %; spawn to initialize 0.8–1.5 s | Task 5 default stays `long-lived`: between 150 and 250 MB, and the user chose it (2026-11-28) |
| Codex handshake, and the exclude flag | Works without `"jsonrpc"`. `excludeResetCreditDetails` is accepted and honoured: `credits` is null on the excluded read and listed on the full one. Extension 26.51021.22027, `codex-cli 0.164.0-alpha.11.1`; calls take 0.46–1.55 s | Task 8: keep the pinned protocol and send the flag on routine reads. Accept notifications that arrive before `initialized` (`remoteControl/status/changed`), ignore the top-level `emittedAtMs`, and tolerate `workspaceRouting` in `account/read` |
| `availableCount` in excluded reads (request id 2) | Present (4); `credits` is present as null, not missing | Task 7: an excluded read parses to credits None with credits_available kept. Task 17 keeps routine reads excluded; a change in credits_available triggers the full read |
| Codex reset credits listed | 4 on a Plus plan, all available, each expiring 30 days after its grant (integer epoch seconds); the list is not capped | Tasks 7, 9: the field names match the pinned mapping, and sync_credits gets complete=True. Fixtures: `ratelimits_plus_recorded.json`, `account_read_plus_recorded.json`. An idle 5 h window reports `resetsAt` = now + 300 min on every read, and an anchored `resetsAt` jitters by ±1 s (Task 13) |
| SNI label and tooltip exported | Yes (run 2026-11-29 on Plasma 6, Wayland, from the session's scratch folder rather than `spike/`): introspection lists `XAyatanaLabel` and `ToolTip`; plasmashell reads every property once at registration, and the tooltip showed on hover (seen by the user). KDE never shows the label | Phase 2: emit `NewToolTip` and `XAyatanaNewLabel` on change, since the host only re-reads after a signal |
| SNI pixmap drawn | Yes: one 22x22 ARGB32 image in network byte order, with `IconName` empty, was drawn as the two-bar icon (seen by the user) | Phase 2: the pixmap path works; ship several sizes for scaled screens, and emit `NewIcon` on change |
| SNI menu (`GetLayout`, `Event`) | Yes: `GetLayout -- 0 -1 '[]'` returns both items. Plasmashell calls `GetLayout(0, 1, [])` at registration; each right-click sends `AboutToShow(0)` and `Event(0, "opened")`, then `Event(0, "closed")` and `Event(id, "clicked", <"">, 0)` (timestamp always 0); `ContextMenu` is never called. Every left click calls `ProvideXdgActivationToken("kwin-N")` just before `Activate(x, y)`, and a fresh token also precedes each menu click | Phase 2: keep the last token from `ProvideXdgActivationToken` and pass it on for Activate and "Open dashboard"; don't rely on Event timestamps |

**Exit:**
- If S1 or S2 works with isolation confirmed, Phase 1 proceeds as written. If S1 showed an `assistant` line, ship Task 11 with `usage_command` false as the default.
- If S1 and S2 both fail, ask the user to confirm installing the add-on, then spike it (S6) before Phase 1's Tasks 10–11. If they decline, Claude shows as "unavailable", and Tokenoia still ships with Codex and the reminders (spec 7.3). Tasks 1–9 and 12–16 don't wait for this; until Task 11 exists, Task 15's `test_claude_on_glib_loop` skips itself.
