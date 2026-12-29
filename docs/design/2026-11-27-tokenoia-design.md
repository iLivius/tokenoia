# Tokenoia — design

*Claude and Codex usage at a glance on the Linux desktop. It's not paranoia if your tokens really are running out.*

- **Status:** draft for approval, updated 2026-11-28
- **Name:** Tokenoia ("token paranoia"), chosen by the user on 2026-11-28. On that date it was unused on GitHub, PyPI, npm and Ubuntu, and among the 620 projects scanned; tokenoia.app and tokenoia.dev were unregistered, tokenoia.com is taken.
- **Approach:** option C, "build our own", chosen by the user on 2026-11-27
- **Audience:** the user first, then published as open source on GitHub (MIT)
- **Decisions:** every decision made since the first draft is listed in section 11

---

## 1. Why this exists

The user works with Claude Code and OpenAI Codex all day through their VS Code extensions. Several times a day they open the extension panels or the providers' web pages to see how much of the 5-hour window and the weekly allowance is left, and when each resets.

Providers also **grant resets**, and those can be missed:

- OpenAI puts **reset credits** ("banked resets") into the account. Each has an exact expiry (referral credits: 30 days after grant; other offers vary). The Codex UI shows only the date, and users have lost credits that expired earlier than expected.
- Anthropic hands out **free resets** that must be redeemed on claude.ai before a deadline. One example: the free full reset granted on 2026-11-10 expires on 2026-12-10 at 22:00 UTC.
- Both providers announce grants almost only on X. Their status pages and changelogs rarely mention them.

Tokenoia keeps both providers' numbers in view on the Linux desktop. It warns before limits run out and before granted resets expire, and it offers a good-looking dashboard for detail and history. It must work on **Kubuntu (KDE Plasma 6)** and **Ubuntu (GNOME 50)**.

**Why build rather than adopt:** a scan of 620 existing projects (2026-11-27) found none that combines all five of these:

1. a data path that never touches the user's login tokens;
2. both providers;
3. native panel presence on both KDE and GNOME;
4. complete reset-credit handling with expiry reminders;
5. a polished dashboard.

Most existing tools read the CLIs' OAuth tokens, and some even refresh them. That conflicts with Anthropic's terms and has logged users out of Claude Code and Codex.

## 2. Goals

1. **Glance.** Claude and Codex 5-hour and weekly usage (%) are always visible in the panel, on KDE Plasma 6 and Ubuntu GNOME 50.
2. **Never miss a granted reset.**
   - Codex reset credits are listed with their exact expiry.
   - Announced Claude free resets are tracked.
   - Reminders come 72 h, 24 h and 1 h before each expiry.
3. **Timely alerts:** threshold crossings, limit reached, resets (scheduled and early), and limits coming back.
4. **Dashboard:**
   - gauges with an even-pace marker, reset countdowns and a run-out forecast;
   - per-model rows, history charts and a timeline of reset events;
   - a credits panel with guarded redeem for Codex credits.
5. **Safe by design.** Numbers come only from the official Claude Code and Codex programs. Tokenoia never reads, stores, refreshes or sends login tokens. It has no telemetry.
6. **Light and polite.** Negligible CPU and memory when idle, and polling that never pushes the account into rate limiting.

## 3. Non-goals (v1)

- **Other providers** (Gemini, Cursor, Copilot, …). The provider layer is an interface, so they can be added later.
- **Token or cost accounting** from local transcripts.
- **Several accounts per provider.** v1 shows the account each CLI is signed into.
- **Windows and macOS.**
- **Redeeming Claude free resets inside Tokenoia.** There is no sanctioned way; Tokenoia links to claude.ai instead.
- **Automatic redemption** of Codex credits.
- **Store distribution:** no Flatpak, Snap, Flathub or extensions.gnome.org. Releases go out through GitHub.
- **Other distributions:** best effort only. The supported targets are Ubuntu 26.04 (GNOME) and Kubuntu 26.04 (KDE Plasma).
- **Translations:** English only in v1.

## 4. Anti-goals: failure even if it "works"

- Logging the user out of Claude Code or Codex, or racing their token refresh.
- Unsanctioned access to the providers:
  - reading `~/.claude/.credentials.json` or `~/.codex/auth.json`;
  - scraping browser cookies;
  - impersonating Claude Code's User-Agent;
  - calling the providers' private usage endpoints directly.
- Polling that triggers Claude's usage-endpoint lockout (reported at up to about 1 h), or that looks like abuse (hundreds of spawned CLI sessions a day).
- Spending a reset credit by accident.
- Showing stale numbers as fresh, or 0 % when data is missing.
- A notifier noisy enough that the user learns to ignore it.
- Stalling or crashing the Plasma panel.

## 5. Constraints and verified facts (as of 2026-11-27)

### 5.1 Machines

**Primary: Kubuntu 26.04.1**
- KDE Plasma 6.6.7 on Wayland, Qt 6.10.2, Python 3.14.4. System Python has no pip or ensurepip.
- GPU: Intel UHD 620.
- Present: Kirigami 6.24, KQuickCharts, QtQuick.Shapes and the plasmoid QML modules; kpackagetool6, plasmawindowed, python3-gi, python3-dbus, notify-send, gdbus; a systemd user session.
- Not present: PySide6, Node, Rust.

**Second: Ubuntu 26.04 desktop.** GNOME Shell and Mutter 50.1, Wayland only.

**Both at once.** The user often has both machines running at the same time, signed into the same Claude and ChatGPT accounts (see 7.12).

**Claude Code** (the same versions everywhere unless updated)
- CLI 2.1.226 at `~/.local/bin/claude`, from the native installer. Versions live in `~/.local/share/claude/versions/`.
- 2.1.319 is bundled in the VS Code extension at `~/.vscode/extensions/anthropic.claude-code-<ver>-linux-x64/resources/native-binary/claude`.
- Both versions support `--safe-mode`.

**Codex**
- Not on PATH.
- codex-cli 0.164.0-alpha is bundled in the VS Code extension at `~/.vscode/extensions/openai.chatgpt-<ver>-linux-x64/bin/linux-x86_64/codex`.
- That path changes with every extension update, and older version folders linger.

### 5.2 Desktop behaviour

**KDE tray** (StatusNotifierItem, "SNI")
- Square icon, 22 px by default.
- Never shows a text label: KDE closed that request as WONTFIX on 2026-11-06.
- Shows a tooltip title plus an HTML subtitle.
- Supports NeedsAttention, menus, activate/middle-click/scroll, and xdg-activation tokens.
- Text in the KDE panel therefore needs a Plasma widget.

**Ubuntu GNOME tray**
- Ubuntu's AppIndicators extension is preinstalled and enabled. It shows the SNI `XAyatanaLabel` text next to the icon, and never shows tooltips.
- A single left click opens the menu, which the shell draws from dbusmenu. A double click calls Activate and passes an activation token.
- The user can disable the extension, and the plain GNOME session has no tray at all.

**Qt's tray class.** `QSystemTrayIcon` cannot set `XAyatanaLabel`, and GNOME fits its pixmaps into 16 px. Showing the GNOME label needs a custom SNI implementation.

**Wayland, on both desktops.** Apps cannot position their own windows, so there is no popup anchored to the tray icon. GNOME also has no always-on-top and no layer-shell.

**Notifications** (`org.freedesktop.Notifications`)
- Both desktops support actions, persistence, body markup and ActivationToken. Both report spec 1.2 while emitting 1.3 signals, so don't gate features on the reported version.
- GNOME:
  - at most 3 buttons, and `expire_timeout` is ignored;
  - LOW urgency shows no banner, while CRITICAL stays on screen and bypasses Do Not Disturb;
  - only `<b>`, `<i>` and `<u>` markup works, and newlines are flattened;
  - action signals go only to the connection that sent the notification, and its notifications can be dropped when that connection goes away.
- Plasma honours timeouts.

**Dock and taskbar badges.** Plasma's task manager and Ubuntu Dock both support the Unity LauncherEntry API (count, progress, urgent). Plasma hides counts under Do Not Disturb.

**App id.** The window app_id must equal the .desktop file name. Icons, notification matching and dock badges all depend on it.

### 5.3 Provider policies

**Anthropic**
- Subscription OAuth is for ordinary use of Claude Code and Anthropic's own apps.
- Third-party developers "may not collect, store, or intermediate Claude.ai credentials or session tokens".
- No sanctioned read-only usage API exists. The public request for one was closed as not planned in September 2026.

**OpenAI**
- `codex app-server` is the documented integration surface, but it is labelled experimental.
- App-server authentication is not permitted in commercial or hosted services.
- Tokenoia therefore stays a local, personal or open-source tool.

### 5.4 Provider data facts

**Claude**
- Limits come from Anthropic's usage endpoint. It is heavily rate-limited, and every running Claude Code session draws on the same budget. Lockouts from a few minutes up to about 1 h have been reported.
- Claude Code's own `/usage` view reuses bars up to 60 minutes old.
- The server sends a `limits[]` array of rows:
  - kind: session, weekly_all or weekly_scoped (e.g. Fable);
  - percent: 0–100;
  - resets_at: ISO 8601, or null;
  - is_active: marks the headline row.
- The response also has the legacy windows five_hour and seven_day, plus extra_usage in currency minor units.
- Edge cases: verified Ultra accounts have had no five_hour window since 2026-10-30; Free accounts return nulls; values above 100 occur.

**Codex**
- Limits come from app-server `account/rateLimits/read`, fetched live on every call. The reset-credit details come in the same call unless they are excluded.
- Windows are fixed-length and start at the first use after the previous window ends.
- The weekly window re-anchors at the first use after any reset, and its resetsAt can drift while usage is 0.
- Plans vary: Pro has no 5h window, and Go has a monthly allowance.
- **Reset credits ("banked resets")**
  - They are free grants. Referral credits expire 30 days after the grant; other offers vary.
  - A redemption restores the plan's covered allowances: 5h + weekly on Plus/Business, weekly on Pro, monthly on Go. It re-anchors the weekly date.
  - It only applies when a covered allowance has less than 80 % remaining (documented for the UI; assumed for the API).
- Credits can change without the user acting: the desktop app's "Allow your assistant to use resets" option can spend them, and paid instant resets and global resets also exist.

## 6. Approaches considered

| | Approach | Trade-offs |
|---|---|---|
| A | Adopt **ai-usagebar** (MIT, Rust, KDE + GNOME front-ends) | Works today on both desktops and is feature-rich (credits, 48 h warnings, notifications). It reads *and refreshes* the CLIs' tokens (logout and policy risk), and its look is utilitarian. |
| B | Fork **AI Session Usage** (GPL-3, KDE widget) | Already uses the safe data path. KDE only and minimal: no alerts, no credits, no history, no background service. GPL-3 binds the result. |
| **C** | **Build Tokenoia** | Safe by design, both desktops, full reset handling, polished dashboard. The most work. |

**Chosen: C.** Tokenoia is a clean-room implementation: it borrows ideas, not code, so it can be MIT-licensed. Ideas borrowed:

- the even-pace marker and the run-out forecast, from limit-rings;
- the two-bar panel meter, reset-credit reminders and early-reset confirmation, from CodexBar;
- expiry chips and quota history with an even-use guide, from token-monitor;
- redeem safeguards, from TokenBar and the GNOME extensions;
- the sanctioned data path, from AI Session Usage and ClaudeBar.

## 7. Design

### 7.1 Overview

```
 claude (official binary) ─┐     ┌──────────────── tokenoia-service (always on) ────────────────┐
   headless /usage         ├────►│ providers → scheduler → SQLite history → reset sentinel     │──► desktop notifications
 codex app-server ─────────┘     │                                                             │
   account/rateLimits/read       │          D-Bus API  ·  state.json  ·  tray item             │
                                 └────────────┬────────────────────────┬───────────────────────┘
                                              │                        │
                              KDE panel widget (QML)       dashboard window (Qt Quick, on demand)
```

Tokenoia runs as three processes:

- the always-on **service**: Python, no Qt. It owns all data and all contact with the providers;
- the on-demand **dashboard**: Qt Quick;
- on KDE, the **panel widget**: QML inside plasmashell.

### 7.2 tokenoia-service

- **Runtime:** Python 3.14 standard library plus GLib/Gio through the system `python3-gi`, with asyncio running on the GLib loop. No pip, no venv.
- **Startup:** a systemd user unit (Type=dbus, with PartOf/After/WantedBy=graphical-session.target). The unit sets PATH explicitly, because user services don't read shell rc files.
- **Responsibilities:**
  - provider helpers (7.3, 7.4) and their scheduler;
  - the SQLite store in `~/.local/state/tokenoia/`;
  - the reset sentinel (7.5) and the notifier (7.6);
  - the tray item (7.7.2) and the D-Bus API (7.8);
  - a JSON snapshot for fallbacks;
  - config in `~/.config/tokenoia/config.toml`.
- **No secrets.** It never handles tokens, sends no telemetry, and makes no network requests of its own except the opt-in announcement feed (7.5).

### 7.3 Claude provider (decided)

**Ask the official binary.** Run this helper in an empty, dedicated working directory under `~/.local/state/tokenoia/claude-probe/`:

`claude -p --input-format stream-json --output-format stream-json --verbose --no-session-persistence --safe-mode`

`--safe-mode` skips CLAUDE.md, plugins, skills, hooks, MCP and the status line while keeping authentication. Phase 0 confirms that it combines with `-p`.

**Protocol**
1. Send the `initialize` control request.
2. Read usage by sending `/usage` as a user message and parsing `usage_report`. On Claude Code 2.1.273 and later this holds the server's `limits[]` verbatim; it is null while the fetch fails, so it is never stale.
3. If that is unavailable, fall back to the experimental `get_usage` control request, with `skip_behaviors: true` on 2.1.261 and later.
4. Also read `subscription_type` and the account block from `initialize`.

**Interpreting rows**
- Classify rows by `kind`, never by label. The headline row is the one with `is_active`.
- Show per-model rows (Fable etc.).
- Clamp the display at 100 % but keep the raw value.
- Hide the 5h gauge only when the server returns five_hour as null.
- Never carry an old window over a fresh null.

**Cadence**
- Every 10 min by default (configurable, minimum 5 min).
- A manual refresh is allowed at most once every 2 min.
- On errors, back off exponentially up to 60 min.
- A read that fails as unavailable while Claude shows no problem is read again once, after the manual-refresh gap (2 min; 15 min with the on-demand helper), before the failure shows or the backoff starts (11).
- When Claude Code reports a lockout ("rate limited until …"), show that time and wait.

**Process model**
- Preferred: one long-lived helper that receives periodic requests. This avoids hundreds of sessions a day.
- Never SIGKILL it: close stdin and wait. Never run two helpers at once. Restart it hourly and after errors.
- A helper that doesn't exit after stdin closes keeps its lock, and Tokenoia reports Claude as unavailable rather than starting another. Only at service shutdown, 30 s after closing stdin, does Tokenoia send SIGTERM; otherwise systemd would kill it. The unit uses `KillMode=mixed`, so systemd signals only the service, which then closes its children.
- Phase 0 measures its memory. If it is heavy, fall back to spawning on demand, at most every 15 min.

**Choosing the binary**
- Use the newest of the runnable copies listed under **Other installed copies** below. The editors whose extension folders are searched are VS Code, VS Code Insiders, VSCodium and Cursor.
- **Version floor: 2.1.329** (the current release is 2.1.332). Below it, show "Update Claude Code" and don't start the helper. The floor covers:
  - `usage_report` (2.1.273);
  - the sign-out fix for several versions sharing one credential store (2.1.277);
  - the fixes for sign-outs when a short-lived process exits during a token refresh (2.1.301 to 2.1.318);
  - the extension's slow-refresh sign-out fix (2.1.329).
- **Other installed copies.** Find every copy that can actually run, including ones Tokenoia itself never runs: the target of `claude` on PATH (otherwise the newest native version), the newest extension folder per editor that the editor hasn't marked obsolete, and npm installs. Leftovers that nothing runs, such as old native versions or superseded extension folders, are ignored. Show a non-blocking warning when a runnable copy is older than 2.1.329: older copies can sign the user out when several run at once, with or without Tokenoia.
- Honour `CLAUDE_CONFIG_DIR` when it is set in Tokenoia's config.

**Health**
- If `rate_limits_available` is false, the windows are null, or the helper fails, show "unavailable" with the reason and a fix hint. Never show 0 %.
- Classify errors before showing them: a 401 means "Sign in to Claude Code"; a 403 can be a region or network block; a 429 is rate limiting.

**If Phase 0 shows problems (decided; no sign-off needed except for installing the add-on)**
- *`--safe-mode` doesn't combine with `-p`:* isolate the helper instead with `--strict-mcp-config --mcp-config '{"mcpServers":{}}' --settings '{"disableAllHooks":true}'` in the empty working directory. If the user's hooks, plugins or MCP servers would still load, treat the route as failed.
- *`/usage` would run a model turn:* never send it; use `get_usage` only.
- *The data turns out to be cached (bars up to 60 min old):* accept it and show the data's age honestly. Early-reset detection for Claude then becomes best effort, because two genuinely fresh reads can't be guaranteed.
- *Neither `/usage` nor `get_usage` works headlessly:* switch to the **Claude Code add-on**, which the user has approved as a backup. Tokenoia installs it only after an explicit in-app confirmation.
  - The add-on is a small Claude Code mod. It reads `$.session.usage()` and listens for `session.measure` ("a plan limit's percent used changed").
  - It writes the numbers to Tokenoia's state folder, and never touches the login.
  - It updates whenever the user works in Claude Code (terminal or VS Code panel). When its data is older than 30 min, the dashboard shows "as of" and the sentinel treats Claude as stale.
- *If the user declines the add-on:* Claude shows as "unavailable", and Tokenoia still ships with Codex and the reminders.
- *Later option:* the add-on can also become the main Claude source, as a setting with consent, to cut down on checks while both machines run.

**Not used:** `.credentials.json`, the `/api/oauth/usage` endpoint, the undocumented reset inventory (`cedar_ember`), cookies, and statusline wrappers.

### 7.4 Codex provider (decided)

**Connection**
- One long-lived `codex app-server` child over stdio, speaking newline-delimited JSON-RPC without a `"jsonrpc"` member.
- Handshake: send `initialize` with clientInfo `{name: "tokenoia", title: "Tokenoia", version}` and no capabilities, which keeps the session on the stable API. Wait for the result, then send `initialized`.

**Account check.** Call `account/read {refreshToken:false}` at startup and hourly to get the plan type. If the user isn't signed in with ChatGPT, show "Sign in to Codex" and stop polling.

**Polling `account/rateLimits/read`**
- Every 60 s while Codex usage is changing (active), otherwise every 5 min.
- One request in flight; schedule the next one only after the previous completes; 15 s client timeout.
- A read that fails as unavailable while Codex shows no problem is read again once, 2 min later, before the failure shows or the backoff starts (11).
- Routinely pass `excludeResetCreditDetails: true`. If an older server rejects it, retry without params.
- Do a full read with credit details at startup, every 30 min, whenever `availableCount` changes, and when the dashboard's credits panel opens.
- Never set `supportsLunaReserve`.

**What to display**
- Use `rateLimitsByLimitId["codex"]`, falling back to `rateLimits`.
- Label windows by `windowDurationMins`, within ±5 %: about 300 is 5h, about 10080 is weekly, about 43200 is monthly. Anything else gets a generic label.
- Handle missing windows and `usedPercent` above 100. When resetsAt is in the past, show "window ended — the next one starts with your next message".
- Also show the credits balance or unlimited flag, the plan type and `rateLimitReachedType`; `individualLimit` and `spendControlReached` for workspaces; `ordinaryUsageAllowed` when it isn't null; and other limit IDs as secondary rows.

**Reset credits**
- `availableCount` is authoritative.
- List the credits with status `available`, sorted by `expiresAt`. A null `expiresAt` means "never expires".
- A null detail list means "details unknown": keep the stored data and the reminders.
- A credit in `redeeming` status is neither available nor spent.

**Redeem (guarded, manual only)**
- Enabled only when a covered window is at least 20 % used and the account may redeem. For the second condition, Tokenoia follows the official Codex TUI. Since openai/codex PR #28793 (merged 2026-06-22) it offers redemption to every ChatGPT sign-in; the earlier workspace-plan exclusion of PR #28154 is gone, and OpenAI's servers decide what a workspace account may redeem.
- An in-app confirmation (never a notification button) states which allowances will reset, the credit's expiry, that the action can't be undone, and that the weekly date may move.
- Call `account/rateLimitResetCredit/consume {creditId, idempotencyKey}` with a UUID that is persisted per attempt.
- Use a 15 s client timeout (the server gives up at 10 s). On a timeout, retry once with the same key.
- Map the outcomes:
  - `reset`: success;
  - `alreadyRedeemed`: success only if it came back on that retry;
  - `nothingToReset`: "Your usage doesn't need a reset right now"; the credit is kept;
  - `noCredit`: "No resets available".
- Re-read the limits afterwards.

**Method allowlist**
- Allowed: `initialize`, `account/read`, `account/rateLimits/read`, `account/rateLimitResetCredit/consume`, and optionally `account/usage/read`.
- Never call login or logout methods, and never pass `--startup-sign-out` or `--analytics-default-enabled`.
- Ignore unknown notifications. Merge `account/rateLimits/updated` if it ever arrives.

**Lifecycle**
- Restart the child about every 60 min and after auth errors. A running app-server keeps a stale login after a sign-out elsewhere. Those errors arrive as -32600, or as -32603 with HTTP text in the message; sanitize that text before display.
- The child refreshes and rewrites `auth.json` itself, which is official behaviour. Tokenoia never opens that file.
- Drain the child's stderr, and pass it the user's `CODEX_HOME`.
- Binary: `codex` on PATH, otherwise the highest-versioned binary from the extension folders of VS Code, VS Code Insiders, VSCodium and Cursor (compare versions numerically). Re-resolve it after every spawn failure.
- **Coexistence.** Several app-servers sharing one `auth.json` is the normal case: the VS Code extension runs its own. The app-server serialises refreshes with `CODEX_HOME/auth.lock` and re-reads storage before it refreshes, so Tokenoia sets no Codex version floor. Instead it checks at startup that the methods it needs exist, and shows "Update Codex" if they don't.

### 7.5 Reset sentinel (decided)

**Snapshot keys.** Snapshots are keyed by provider, account, plan, limit ID and window duration, never by primary/secondary position.

**Scheduled reset.** resetsAt has passed and usage dropped. This raises an event; weekly windows notify by default, 5h windows don't.

**Early reset**
- Trigger: before the previous resetsAt minus 2 min, usage falls by 10 points or more, or to 1 % or less.
- Confirm it with a second read at least 60 s later that shows no rebound.
- Reject it when the plan or account changed, when every window dropped in proportion (a limit change), when the read was stale or cached, or when a window became null.
- Classify it as one of:
  - *redeemed*: the Codex `availableCount` fell;
  - *partial*: only the 5h window, or the Fable share of the weekly window;
  - *global or unannounced*;
  - *limit change*;
  - *glitch*.
- Provider specifics: Claude's seven_day resetsAt normally stays fixed. Codex's weekly resetsAt re-anchors and drifts while usage is 0, and that drift is not a reset.

**Codex credits**
- Notify when a new credit appears.
- Remind 72 h, 24 h and 1 h before `expiresAt`, showing the exact local time and UTC. The 1 h reminder is critical.
- Re-read the inventory before each reminder, and drop reminders for credits already spent.

**Claude grants**
- No sanctioned inventory exists.
- Tokenoia keeps a list of known Claude offers (title, expiry, and a link to `https://clau.de/reset`). The user fills it, and optionally so does the announcement feed.
- The user marks an offer as used.
- A live item, not just a test fixture: the free full reset that expires on 2026-12-10 at 22:00 UTC. Phase 1 starts with the reminder slice partly so Tokenoia can remind the user about it; the 72 h reminder falls on 2026-12-07 at 22:00 UTC.

**Announcement feed (opt-in, off by default)**
- Sources: status.claude.com's incidents JSON, status.openai.com's history Atom feed, and community trackers (whenreset.fyi, claude-reset.com JSON).
- Polled every 15–30 min, with conditional GETs where supported.
- The trackers aren't independent of each other and are sometimes wrong. Use them only to suggest offers, and to poll usage more often for 24–48 h after an announcement.

### 7.6 Notifications (decided)

**Delivery**
- The service sends them over `org.freedesktop.Notifications`, and stays on the bus so action buttons keep working.
- The desktop-entry hint is the app id.
- A `default` action opens the dashboard, plus at most two buttons: "Open dashboard" and "Snooze 1 h".
- Never redeem from a notification.

**Events**
- a threshold crossed: 80 % and 95 % per window, once per window cycle;
- a limit reached;
- an early reset, or a scheduled weekly reset;
- a new credit. The first time Tokenoia reads the credits, one summary replaces the per-credit notices: how many are unused and when the next one expires;
- a credit expiring, or a Claude offer expiring: 72 h, 24 h and 1 h before;
- a data-source problem: once per problem, with a fix hint.

**Style**
- NORMAL urgency, except "credit or offer expires within 1 h", which is CRITICAL.
- Plain text only.
- A quiet-hours setting.
- No repeated banners through replaces_id updates.

### 7.7 User interface (structure and look decided)

#### 7.7.1 KDE panel widget

A pure QML Plasma 6 widget (PlasmoidItem). The same widget runs in the panel and on the desktop.

- **Windows shown:**
  - on every surface, each provider's main windows: 5h, weekly and monthly, and for Codex only its main bucket;
  - any other window appears once it reaches the lower threshold;
  - a provider with no main window shows its fullest window.
- **Compact view:**
  - a provider glyph with a mini meter and its % for each window shown at a glance, colored by threshold, drawn in the chosen look (7.7.6);
  - a small badge when a credit or offer expires within 72 h.
- **Popup:** provider summary rows, countdowns, credits and offers with their expiry, and a Refresh button. "Open dashboard" joins them in Phase 3, when the dashboard exists.
- **A provider in error:** it keeps its last healthy windows, shown greyed with "as of HH:MM". Those windows never drive the colors or the alerts (7.8, `last_good`).
- **Performance:**
  - no charts in the compact view;
  - views update at most once per 30 s;
  - countdowns tick every second only while the popup is open, and every 30 s on the desktop.
- **Data:**
  - one bridge file talks to the service through plasma-workspace's QML D-Bus module (`org.kde.plasma.workspace.dbus`, SignalWatcher and asyncCall): `GetSnapshot` at start and every 60 s, and the `SnapshotChanged` signal in between;
  - fallback: running `tokenoia status --json` through Plasma5Support;
  - the bridge stays in one file, because these APIs have no stability promise.
- **Tray:** while a panel widget is active it tells the service with `SetWidgetActive` (7.8), and the tray item goes Passive (7.7.2).
- **Menus:**
  - the right-click menu is flat: a "Look" heading over its choices and a "Theme" heading over its choices, then Refresh. Plasma's QML actions can't build submenus;
  - the ⋮ menu has the same entries and ends with "Configure Tokenoia…";
  - "Transparency…" opens the popover (7.7.6).
- **Text shadow:** on the desktop, and in the panel widget's own popup (7.7.6), the Transparent theme's text gets a soft shadow from 70 % transparency up, on every label.

#### 7.7.2 Tray item (both desktops; the primary glance on GNOME)

A custom StatusNotifierItem plus dbusmenu, implemented in the service with Gio. Qt's tray class can't set the GNOME label.

- **Label** (`XAyatanaLabel`, shown by GNOME): each provider's glyph and its fullest window shown at a glance (7.7.1), for example `C 34% · X 22%`. A provider with no fresh data shows `C –`.
- **Icon** (IconPixmap, for KDE): a two-bar meter, Claude left and Codex right. At 22 px it keeps the Phase 0 geometry (bars 7 px wide, 4 px apart); 16, 32, 44 and 64 px are scaled from it.
- **Tooltip** (for KDE): a title plus an HTML subtitle with the breakdown. Always set the title.
- **Menu** (GNOME shows it on a single click; `ItemIsMenu` is true, so a left click on KDE opens it too):
  - the glance rows, like "Claude 5h 34% · resets 14:05";
  - the credits line, like "Codex: 2 resets, next expires in 3 d";
  - one line per unused offer;
  - Refresh.
  - "Settings…", which until Phase 3 opens `config.toml` in the default editor (made from a commented template if missing; the activation token is passed so the editor gets focus). There is no Quit item: the service runs on so reminders and alerts keep working.
  - Until the dashboard exists (Phase 3) there is no "Open dashboard" or settings window, and Activate does nothing. Both come in Phase 3, with Activate opening the dashboard and passing the activation token.
- **Status:**
  - NeedsAttention near a limit or an imminent expiry;
  - Passive while a panel widget is active, except for NeedsAttention. KDE hides a Passive item among the tray's extra items;
  - otherwise Active.
- **`[tray] show`:** `"auto"` (the default) behaves as above; `"always"` keeps the item Active even with a panel widget; `"never"` exports no tray item.
- **Widget announcements:** panel widgets announce themselves with `SetWidgetActive` (7.8) and renew the claim once a minute. The service keeps each claim until the widget withdraws it, its D-Bus name leaves the bus, or 5 minutes pass without a renewal, so a widget that crashed, or was removed while the service restarted, never leaves the item hidden.
- **No tray available** (no StatusNotifierWatcher: the GNOME extension is disabled, or plain GNOME): the service sends one "No tray found" notification, 60 s after it starts, with the way to switch on Ubuntu AppIndicators. It is recorded on this machine only, so it never goes out again, and the other machine is unaffected. Until the dashboard exists the user has `tokenoia status`; from Phase 3 the dashboard is the main view. An optional GNOME Shell extension (Phase 4) can add a top-bar readout for those sessions.
- **Failures:** a tray failure is logged and never breaks a read, the start or a tick.

#### 7.7.3 Dashboard window

- **Technology:** Qt Quick (QML) through PySide6 from the Ubuntu archive. It is launched on demand from the tray, the widget, a notification or the app launcher, and talks to the service over D-Bus.
- **Content:**
  - per-provider cards: 5h and weekly gauges with an even-pace marker, reset countdowns, a run-out forecast, per-model rows, extra usage or credits balance, and the data's age;
  - a credits and offers panel with expiry chips and guarded redeem;
  - a history chart (24 h / 7 d / 30 d) with an even-pace guide;
  - a timeline of reset events;
  - settings: thresholds, intervals, notifications, quiet hours, the feed opt-in, binary paths, and the Claude config directory.
- **Behaviour:** follows the system light/dark theme unless the user picks another theme (7.7.6). Its app_id equals the .desktop file name. It shares design tokens with the panel widget.
- **Visual direction:** chosen in the design round, 2026-11-29 (7.7.6).

#### 7.7.4 CLI

- `tokenoia status [--json]` and `tokenoia refresh [claude|codex]`: for scripts, and as the widget's fallback.
- `tokenoia offers add --provider claude --title "…" --expires 2026-12-10T22:00Z [--link URL]`, `tokenoia offers list`, `tokenoia offers used <id>`, `tokenoia offers remove <id>`: available from Phase 1, before the dashboard exists.

#### 7.7.5 Voice and copy (proposal)

The name is a joke about checking your usage obsessively, and the copy can carry the same wink. The tone gets confirmed in the Phase 3 mockup round.

- **Tagline:** "It's not paranoia if your tokens really are running out."
- **Voice:** wry and lightly conspiratorial, for example "Suspicious activity: your burn rate is up 40 %" or "All quiet. Your weekly limit is fine."
- **Facts first:** a joke never replaces the information. Every notification and label still states the numbers, the times and what to do, in plain words. Errors and the redeem confirmation stay strictly plain.
- **Release codenames (optional fun):** King Crimson song titles, starting with v1.0 "21st Century Schizoid Man", then "Discipline", "Red", "Starless". These are codenames only; the app's name and UI stay free of clinical terms.

#### 7.7.6 Look and themes (decided 2026-11-29)

The user chose from live mockups of the panel widget, the tray item, the dashboard and the desktop widget.

- **Looks**, the "masks" (selectable on each surface):
  - **Cockpit**, the default: an instrument cluster. Each window is a 240° dial with a colored arc, ticks every 10 %, and an amber and a red band just outside the ring at the thresholds. The popup's dials and the dashboard's larger ones sit on a dial face, with no needle, so nothing crosses the number. In the compact view, each provider shows its glyph and a mini dial with the % inside for each window shown at a glance (7.7.1).
  - **Bars:** the same facts as rounded horizontal bars, with the % beside each bar.
- **Even-pace marker:** shows how much of the window's time has passed. On a dial it is a small triangle just outside the ring, pointing in (a notch across the ring on mini dials); on a bar, a thin tick across it. It is drawn in the text color. Each marker has the tooltip "Even pace: N % of this window has passed". The popup and the dashboard carry the legend "Even pace: how much of the window has passed. Past this mark, you'll run out before the reset."
- **Colors:** blue below the lower threshold, amber from it, red from the upper one (the service's thresholds, 80 and 95 % by default). The amber and red fills are brighter than the amber and red text, so light themes don't turn muddy. Provider glyphs are neutral letters on a color: "C" for Claude, "X" for Codex.
- **Themes:** Light, Dark and Transparent on every surface, plus System, the default, which follows the desktop's light or dark theme. A Transparency slider (0–90 %, or 0–100 % on the desktop widget) sets how see-through the Transparent theme is, and moving it switches to that theme. Transparent text is white; on the desktop widget and in the panel widget's own popup it gets a soft shadow from 70 % up.
- **Menu:** a right-click on any surface, or its ⋮ button, opens the desktop's native menu: Look (Cockpit, Bars), Theme (System, Light, Dark, Transparent), Transparency…, then the surface's own actions (Refresh, Configure Tokenoia…, and Open dashboard from Phase 3). On the panel widget the menu is flat, with Look and Theme as headings over their choices (7.7.1). Native menus stay legible over any background and close on a click outside, on Esc and after a choice. They can't hold a slider, so Transparency… opens a small popover with the slider and Done. Each surface's settings page shows the same choices.
- **Limits set by the desktop:**
  - Plasma draws its panel popup's frame and the blur behind it, so nothing painted inside that popup gets clearer than the Plasma style. In the Transparent theme the panel widget therefore opens a frameless popup of its own, which the Transparency slider truly makes see-through: nothing is blurred behind it, and its text gets the soft shadow from 70 % up. System, Light and Dark keep Plasma's popup.
  - The desktop widget draws its own background, so it can go fully clear.
  - The dashboard gets no blur, so a transparent dashboard is hard to read over busy windows. It starts in the System theme.
  - The desktop draws the tray's menu and tooltip in its own style. The tray icon is the two-bar meter in both looks (Claude left, Codex right, each showing its fullest glance window), because dials don't read at 22 px.
- **Priorities:** the panel widget with its popup and the dashboard get the most polish; the desktop widget comes after them.
- **Design tokens:** one palette (light, dark and transparent, taken from the mockups) shared by every QML surface.

### 7.8 D-Bus API (shape decided; names left to the builder)

A session-bus service with:

- **Methods:** `GetSnapshot() → JSON`, `GetHistory(provider, window, since) → JSON`, `Refresh(provider)`, `RequestRedeem(creditId) → attemptId`, `ConfirmRedeem(attemptId)`, `MarkOfferUsed(id)`, `SetWidgetActive(instance s, active b)`. Redeem takes two steps so that a stray call can't spend a credit. `SetWidgetActive` is how a panel widget says it is in use, so the tray item can go Passive (7.7.2).
- **Redeem stays off until Phase 3.** Until the dashboard's confirmation dialog exists, `RequestRedeem` and `ConfirmRedeem` answer "not supported" unless `[codex] redeem_enabled = true`. An attempt expires 120 s after it is requested, can be confirmed once, and is checked again against a fresh read before anything is spent.
- **Signals:** `SnapshotChanged` and `EventRaised`.

Read-only clients need nothing beyond `GetSnapshot` and `GetHistory`.

**The state document** (`GetSnapshot`, `state.json`, and the stale copy built from the store while the service is down) carries two keys besides the providers, credits and offers:

- **`view`:** what every surface draws, so no surface repeats the logic:
  - the level of each window (`normal`, `warn`, `critical`, from the thresholds) and the glance meters (7.7.1);
  - the inputs of the even-pace marker;
  - the run-out forecast, which needs at least 15 min and 5 % of the window elapsed;
  - the 72 h expiry badge;
  - the items (credits and offers) and the summary lines the tray uses.
- **`last_good`:** for a provider in error, its last healthy windows, shown greyed with "as of HH:MM". They never drive colors or alerts.

With the service down, `tokenoia status --json` builds the document from the store, marked stale, with `view` built for the current time. It serves `state.json` only when the database is missing, can't be read or holds no reading or offer yet, and then rebuilds `view`, so its countdowns and levels are current, not as old as the file.

### 7.9 Storage

SQLite at `~/.local/state/tokenoia/tokenoia.db`, with these tables:

- **snapshots:** time, provider, account, plan, limit id, window, used %, resets_at, source, age;
- **events;**
- **credits and offers;**
- **redeem attempts:** including their idempotency keys;
- **notification log:** for deduplication.

Snapshots are kept for 90 days and downsampled after 7 days. No secrets are stored.

### 7.10 Packaging, install and publishing

- **Repository:** public on GitHub, MIT license. CI runs lint and the tests on every pull request and every push to main, and main only takes a pull request whose CI passed. The docs site is published to GitHub Pages from main. Secret scanning with push protection, Dependabot and CodeQL code scanning are on; private vulnerability reporting is off.
- **During development:** a user-level install from the source tree into `~/.local` (`make install-user`). No sudo, except installing the PySide6 packages once for the dashboard.
- **Releases:** one `.deb` for Ubuntu 26.04 that covers both desktops, attached to GitHub Releases, and built for a PPA, `ppa:ilivius/tokenoia`, by Ubuntu's Launchpad. A version tag makes a draft release, and a person publishes it. The package installs the service unit, the .desktop file, icons, the widget (in the system plasmoid path) and the optional GNOME Shell extension. The service stays off until each user turns it on. An AppImage is optional.
- **No Flatpak or Snap:** their sandboxes block reading the CLIs' configuration and running the CLIs.
- **Store listings:** the GNOME extension ships only inside the .deb, because extensions.gnome.org rejects AI-generated extensions and adds a review cycle. A KDE Store listing for the widget is optional later; it would need the service installed separately.
- **README and docs** must explain:
  - what Tokenoia does with credentials (nothing) and how it gets the numbers;
  - that it is not affiliated with Anthropic or OpenAI;
  - the Claude Code and Codex versions it needs;
  - how to enable the GNOME tray extension;
  - how to set up two machines (7.12).
- **Branding:** use neutral provider marks (initials and colours), not the providers' logos, unless their brand guidelines allow it.

### 7.11 Testing

- **Unit tests** with sanitized, recorded fixtures cover:
  - parsing Claude's `usage_report` and `get_usage`, and Codex's rateLimits;
  - Codex window labelling;
  - sentinel classification: scheduled, early, drift, limit change, partial, glitch;
  - reminder timing;
  - the redeem state machine and its idempotency;
  - every plan shape: Claude Pro, Max, Ultra (no 5h window), Team and Free; Codex Free, Go (monthly), Plus, Pro (no 5h window) and Business;
  - the two-machine rules: roles, the shared-folder merge, and the notification hand-off.
- **Integration tests** use fake helpers: scripted stream-json and app-server peers. No test touches a real account.
- **Manual test matrix:**
  - Kubuntu Plasma, on Wayland and in the X11 session;
  - Ubuntu GNOME on Wayland, with the tray extension on and off;
  - a fresh user account with neither Claude Code nor Codex installed;
  - both machines running at once.

### 7.12 Two machines at once (decided)

The user often runs Tokenoia on both machines at once, with the same accounts. Every Claude check draws on one shared, rate-limited budget, and duplicate alerts on two screens are noise.

- **Roles.** Each copy has a role: `primary` (the default) or `secondary`. The user marks one machine secondary.
  - The secondary checks Claude every 30 min instead of 10, and Codex every 5 min with no 60 s active mode.
  - Both copies show live numbers.
- **Shared folder (optional).** The user can point both copies at a folder they already sync (Syncthing, Nextcloud, Dropbox and so on). It holds `tokenoia-shared.json`, which contains:
  - user-entered state: Claude offers, "used" marks, snoozes and dismissed reminders;
  - the primary's heartbeat.

  Each item carries `updated_at` and a machine id. Writes are atomic (temp file plus rename), and conflicts merge last-writer-wins per item. Changes are picked up with a file watch. Tokenoia itself still makes no network requests: syncing is the user's existing tool.
- **Notifications.**
  - With a shared folder, only the primary sends notifications. The secondary takes over when the primary's heartbeat is older than 15 min.
  - Without a shared folder, both copies notify, and the user can mute the secondary.
- **Codex credits** need no syncing: both copies read the same inventory from OpenAI, so a credit redeemed on either machine disappears on both.

## 8. Delivery phases

0. **Spike (throwaway).** Starts after the user has updated Claude Code (section 9). On this machine, prove:
   - the Claude helper: `/usage`, `get_usage`, `--safe-mode` together with `-p`, and the memory use of a long-lived helper. Apply the fallback rules in 7.3; if the headless route fails, spike the add-on instead, after the user confirms its installation;
   - the Codex app-server reads, including credit details;
   - that a Gio SNI exports its label, tooltip, pixmap and menu correctly, checked with D-Bus introspection on KDE. KDE never shows the label; GNOME is checked in Phase 2.

   Then adjust this design with the results.
1. **Core.**
   - It starts with the reminder slice, which needs neither provider: the service skeleton, the offers and credits store, the reminder scheduler, the notifier, the systemd unit and the `tokenoia offers` CLI. This should be ready well before 2026-12-07.
   - Then both providers, the SQLite history, the sentinel, two-machine roles (7.12) and the rest of the CLI.
   - This phase is useful on its own: credit and offer reminders, and threshold alerts.
2. **Glance:** the KDE panel widget and the tray item. Ends with a first test on the Ubuntu GNOME machine: the label, the single-click menu, notifications, and the fallback when there is no tray.
3. **Dashboard:** a mockup round, then the dashboard with history, the credits panel, guarded redeem and settings.
4. **Ship:**
   - the GitHub release: .deb, README and docs, CI;
   - testing on setups unlike the user's: GNOME without AppIndicators, the Plasma X11 session, a fresh user account;
   - extras: the announcement feed, the GNOME Shell extension, the dock progress badge.

## 9. Prerequisites (user actions)

- **Update Claude Code before Phase 0.** Update both the CLI (2.1.226 today) and the VS Code extension (2.1.319 today) to at least 2.1.329; the current release is 2.1.332. Several sign-out fixes landed after both installed versions.
- **Optional:** install the standalone Codex CLI, for a path that doesn't change.
- **Before Phase 3:** a one-time `sudo apt install` of the PySide6 Qt Quick packages on each machine.
- **On Ubuntu GNOME:** keep the Ubuntu AppIndicators extension enabled.
- **Before the first public release (optional):** register tokenoia.app or tokenoia.dev while they're free (tokenoia.com is taken), and run a quick trademark search on the name.

## 10. Left to the builder (defaults given)

- Package and D-Bus names (default `io.github.tokenoia`), module layout, and config format (TOML).
- Default thresholds (80 / 95 %) and intervals (Claude 10 min; Codex 60 s while active, 5 min idle).
- How the tray icon is rendered (pure-Python ARGB or cairo).
- Whether to try `/usage` or `get_usage` first, and whether the Claude helper is long-lived or spawned on demand: both decided from the spike results.
- History downsampling details, and the charting approach inside Qt Quick (QtGraphs or QtCharts from the archive, or hand-drawn Shapes).
- The exact format of `tokenoia-shared.json` and its merge details, within the rules in 7.12.

## 11. Decisions log

**By the user, 2026-11-27**
- Approach C: build Tokenoia, rather than adopt or fork an existing tool.
- If the headless Claude route fails, a Claude Code add-on (mod) may be installed as a backup, with confirmation.
- Both machines often run at once, with the same accounts.
- Tokenoia will be published on GitHub.
- The name: Tokenoia (2026-11-28).

**By Claude, from the reviewers' questions (the user can override any of these)**
- Fallback rules for the Claude spike (7.3).
- Version floor 2.1.329 for the Claude Code that Tokenoia runs, plus a warning about older installed copies. No Codex version floor; Tokenoia checks for the methods it needs instead (7.3, 7.4).
- Phase 1 starts with a reminder slice and the `tokenoia offers` CLI, so reminders work early (7.7.4, 8).
- Roles, the optional shared folder and the notification hand-off for two machines (7.12).
- Redeem eligibility follows the official Codex TUI's rule for workspace-managed accounts (7.4).
- The GNOME Shell extension stays an optional Phase 4 extra. Without a tray, the dashboard is the main view (7.7.2).
- GNOME behaviour is first tested in Phase 2 on the user's Ubuntu machine; Phase 0 only checks the D-Bus export (8).
- Publishing: MIT license, GitHub Releases with a .deb, a README with the policy notes, neutral provider marks, English only (3, 7.10).
- Voice, tagline and release codenames, as a proposal to confirm in the Phase 3 mockup round (7.7.5).

**By Claude, from the build-plan review, 2026-11-28 (the user can override any of these)**
- A Claude helper is never signalled during normal operation. It gets SIGTERM only at service shutdown, 30 s after its stdin closed, and the unit uses `KillMode=mixed` (7.3).
- The older-copy warning counts only copies that can actually run. Leftovers that nothing runs are ignored (7.3).
- The helper's binary is the newest of those runnable copies, so a leftover that nothing runs is never picked either (7.3).
- Redeem eligibility follows the official Codex TUI's workspace-plan rule from PR #28154, replacing the earlier "not excluded by name alone" call (7.4).
- Redeem over D-Bus stays off until the Phase 3 confirmation dialog exists. Attempts expire after 120 s and are re-checked against a fresh read before anything is spent (7.8).

**From the user, 2026-11-28**
- Tokenoia gives the kind of heads-up the Phase 0 Codex read gave: on its first credit read it sums up the unused credits (how many, and when the next one expires) in one notification, instead of staying silent until a credit nears expiry (7.6).
- For the Phase 3 mockup round: selectable "masks" (themes or layouts, to confirm), transparency, bars, and gauges in a cruise-control style (7.7).
- Redeem eligibility follows today's official Codex TUI (PR #28793): any ChatGPT sign-in may redeem, with the 20 % rule and the confirmation unchanged. This replaces the workspace-plan rule from PR #28154 (7.4).
- Each provider can be switched off in the config (`enabled = false` under `[claude]` or `[codex]`): a switched-off provider is never started, read or reported, not even with a one-time notice.
- `tokenoia login claude` runs the Claude sign-in through the copy Tokenoia found, including the one bundled in an editor extension, so machines with only VS Code need no terminal step beyond that command (a dashboard button in Phase 3).
- Claude helper mode: long-lived (the user accepted about 200 MB of memory for fresher readings).
- After the first sketch: the Cockpit and Bars looks are the favourites; the even-pace marker gets a visible label; a Conky-style desktop widget comes in Phases 2–3, KDE first (GNOME later through the optional extension).
- The design round starts now, alongside the rest of Phase 1, instead of waiting for Phase 3.
- The .deb starts Tokenoia at login for every user by default, with a one-command opt-out (7.10).
- The LICENSE copyright holder is the user's own name, as in their git settings.

**From the user, design round, 2026-11-29**
- Cockpit is the starting look, with Bars selectable on every surface (7.7.6).
- Every surface comes in light, dark and transparent, and the user can set how transparent (7.7.6).
- Look, theme and transparency are chosen from a right-click (or ⋮) menu that the settings mirror (7.7.6).
- Menus stay legible in every theme, including over transparent backgrounds, and close on a click outside, on Esc and after a choice (7.7.6).
- The panel widget with its popup and the dashboard matter most; the desktop widget less (7.7.6).
- "Masks" are the Look and Theme choices (7.7.6).
- The Phase 0 tray check runs on the user's real Plasma tray; it passed (the Phase 0 record's Findings).

**By Claude, from the design round, 2026-11-29 (the user can override any of these)**
- Look and Theme are set on each surface separately (7.7.6).
- A fourth theme, System, is the default and follows the desktop's light or dark theme (7.7.6).
- The menus are the desktop's native ones, and Transparency… opens a popover, because native menus can't hold a slider (7.7.6).
- The panel popup keeps Plasma's frame and blur, so its transparency is capped by the Plasma style; the dashboard starts in the System theme (7.7.6).
- The tray icon is the two-bar meter in both looks (7.7.6).
- The UI colors follow the service's thresholds rather than fixed numbers (7.7.6).

**By Claude, from the Phase 2 build, 2026-11-29 (the user can override any of these)**
- The surfaces show each provider's main windows (5h, weekly, monthly; for Codex only its main bucket), plus any other window once it reaches the lower threshold; a provider with no main window shows its fullest window (7.7.1, 7.7.2).
- The state document gains `view` (levels, glance meters, even-pace inputs, forecast, the 72 h expiry badge, items, summary lines) and `last_good` (a provider in error keeps its last healthy windows, greyed with "as of HH:MM", never driving colors or alerts); `tokenoia status --json` rebuilds the view when it serves `state.json` (7.8).
- A new D-Bus method, `SetWidgetActive(instance s, active b)`: panel widgets announce themselves, and the tray item turns Passive (hidden among the tray's extra items on KDE) while one is active. A new config key, `[tray] show = "auto" | "always" | "never"` (7.7.2, 7.8).
- Until the dashboard exists (Phase 3) the tray menu has no "Open dashboard" or "Settings"; `ItemIsMenu` is true, so a left click on KDE opens the menu. The menu lists the glance rows, the credits line and one line per unused offer, then Refresh (7.7.2).
- On GNOME with no tray host, one "No tray found" notification goes out 60 s after the service starts, recorded on this machine only (7.7.2).
- A tray failure is logged and never breaks a read, the start or a tick (7.7.2).
- The tray icon at 22 px keeps the Phase 0 geometry (bars 7 px wide, 4 px apart), with 16, 32, 44 and 64 px scaled from it (7.7.2).
- The widget's right-click menu is flat, with "Look" and "Theme" headings over their choices, because Plasma's QML actions can't build submenus; the ⋮ menu has the same entries and ends with "Configure Tokenoia…" (7.7.1).
- On the desktop, the Transparent theme's text gets a soft shadow from 70 % transparency up, on every label (7.7.1).
- The widget talks to the service through one bridge file using Plasma's QML D-Bus module (`GetSnapshot` at start and every 60 s, the `SnapshotChanged` signal, views updated at most once per 30 s), falling back to `tokenoia status --json` (7.7.1).
- Internal: `service.py` was split (the Claude Code copy cache and the delivery gate are separate classes), `SharedItem` moved to `model.py`, and the notifier forgets open notification ids when the notification server restarts.

**From the user, hands-on check, 2026-11-29**
- In the Transparent theme the panel popup is Tokenoia's own frameless window, so the transparency slider truly sets how see-through it is (no blur behind); System, Light and Dark keep Plasma's popup (7.7.6).
- The tray menu gets "Settings…", which opens config.toml in the default editor until Phase 3's settings window; no Quit item, so reminders keep running (7.7.2).

**From the user, docs, 2026-11-30**
- A shorter README and MkDocs documentation, in the Cockpit palette: the widget's own Dark colours. Design in docs/superpowers/specs/2026-11-30-tokenoia-docs-design.md.

**From the user, daily use, 2026-12-19**
- A read that fails as "unavailable" while its provider shows no problem is read again once, after the manual-refresh gap, before the failure shows, starts the backoff or counts toward a notification. Failed reads that come before that second read is due are held back too; a resume, or fresh limits from a rate-limits update, starts over (7.3, 7.4). Why, and what was weighed: the Phase 2 record, "Found in daily use".

**From the user, publishing, 2026-12-20**
- The repository goes public before the GNOME check. Until the check passes, the README and the docs say Tokenoia hasn't been tried on GNOME yet. main only takes a pull request whose CI passed, administrators included (7.10).
- The README and the install page start with the clone, CI also runs on pull requests, forks' included, and the docs site is published to GitHub Pages from main (7.10).
- The docs site comes in light and dark, in the widget's Light and Dark colours. It follows the reader's system setting until they use the toggle in the header. A badge at the top of the README and the repository's About box link the site.
- Secret scanning with push protection, Dependabot (alerts, security fixes, and a monthly pull request for the workflows' actions) and CodeQL code scanning are on. Private vulnerability reporting stays off (7.10).

**By Claude, from the dashboard build, 2026-12-21 (the user can override any of these)**
- The dashboard's menus are Qt Quick menus drawn inside its window, in the Fusion style with the theme's colours and opaque in every theme, not the desktop's native ones: Qt 6.10 has no native menus for Qt Quick on GNOME. They close on a click outside, on Esc, after a choice and when the window loses focus, and "Transparency…" opens its popover inside the window too (7.7.6).
- The dashboard isn't resident: its process exits when its window closes, and the service runs on. Opening it asks the service for what it has and never makes it read a provider. If the first frame with data takes more than 1.5 s, staying resident is reconsidered (7.7.3).
- One dashboard at a time: its process owns `io.github.tokenoia.Dashboard` and serves `io.github.tokenoia.Dashboard1.Activate`, which carries the caller's activation token. A second start, the tray ("Open dashboard", a double or a middle click) and a click on a notification call Activate first, so the open window comes forward. Only when none runs does the service start one, through `systemd-run --user --scope` in app.slice, so a restart of the service leaves it open (7.7.2, 7.8).
- No D-Bus activation for the dashboard in v1: no D-Bus service file and no systemd unit. Full systemd activation is a question for v1.1 (7.7.3).
- The dashboard keeps its Look, Theme and Transparency in `~/.config/tokenoia/dashboard.json`, not in `config.toml`, which is edited by hand from a commented template. They apply at once (7.7.6).
- The view gains `lasts` on each meter (at this pace, the limit holds until the reset) and `headline` (`{text, detail, level}`): the most pressing fact, from fixed rules and in plain words; the voice comes later. Codex's `extra_text` carries its reset credits (7.7.5, 7.8).

**From the user, docs, 2026-12-22**
- Every page of the docs site links the repository in the header's top right, as the author's other documentation sites do. Unlike theirs, the link shows no version, stars or forks: Material fetches those from GitHub's API in the reader's browser, and the site's pages load nothing from other sites.

**From the user, the dashboard on GNOME, 2026-12-22 (the user asked that it look as good as the widget's popup and open with one click; how is Claude's, and the user can override it)**
- In the Cockpit look the dashboard follows the popup: dials without a needle, the reset and the countdown under each, the warnings at the end of the card, and one column of cards, or two equally tall ones from 880 px wide (7.7.6).
- The window opens 480 px wide and as tall as its content, up to 90 % of the screen it is on. Opened before the first readings, it grows once they come, unless the user has changed its height (7.7.3).
- One click can't open it from the tray item: Ubuntu's AppIndicators extension opens the menu on a single click, for every app, and passes on only a double and a middle click, which both open the dashboard. One click needs a GNOME Shell extension of Tokenoia's own (7.7.2).
- A window whose reset has passed says "window ended 13:05", without a countdown, on the cards and in the rows, until the next read (7.4).
- The headline says what is wrong with a provider and leaves the remedy to its card, just below. It says that everything lasts only when both providers have been read and each window is on course to last, those off the glance too, which carry no forecast of their own; of these, an unused one counts as lasting (7.8).
- On a dial, a per-model window's label takes two lines, and "100%" is drawn smaller, so both stay clear of the ring and its ticks, in the popup too (7.7.6).

**From the user, GNOME, 2026-12-22**
- Tokenoia has been tried on Ubuntu 26.04's GNOME and works well so far, so the README and the docs no longer call the tray and the dashboard untried. This replaces the rule of 2026-12-20: the step-by-step GNOME check hasn't been run as a whole.

**From the user, the .deb package, 2026-12-23**
- The .deb leaves the service off until each user turns it on, with `systemctl --user enable --now tokenoia.service`: it needs that user's own Claude Code or Codex sign-in. This replaces the decision of 2026-11-28 that the .deb starts Tokenoia at login for every user (7.10).

**By Claude, from the .deb package, 2026-12-23 (the user can override it)**
- An update restarts the service only for the users it runs for. The package asks each logged-in user's systemd itself, not through Ubuntu's `deb-systemd-invoke --user restart`: with several users logged in, that also starts the service for one who never turned it on (init-system-helpers 1.69) (7.10).

**From the user, the version and the docs' pictures, 2026-12-28 (the user asked for both; how is Claude's, and the user can override it)**
- The dashboard's menu ends with the version it runs, "Tokenoia 0.2.0", in grey; one left open over an update still shows the old version, which it runs. There is no About window, and no version in `config.toml`, which holds the user's settings. The smallest window is 440 px high instead of 400, so the whole menu still fits (7.7.6).
- On the docs site and in the README, a picture in the widget's colours comes in its Dark and its Light theme, and readers see the one that fits their page. The desktop widget's picture is the same in both: it shows the Transparent theme over a wallpaper.

**From the user, a PPA, 2026-12-28 (the user chose it; how is Claude's, and the user can override it)**
- The package also goes to a PPA, so that a new version comes with the system's updates. The maintainer uploads a signed source package from their own computer (`make ppa-source`, then `dput`) and Launchpad builds it, so the key never goes to GitHub (7.10).
- The PPA starts with 0.2.1, as `0.2.1~ubuntu26.04.1`: apt ranks `0.2.0~ubuntu26.04.1` below the 0.2.0 from GitHub, so a computer that has that one would get nothing from the PPA.

**From the user, the PPA in the docs, 2026-12-28 (the user asked for it; how is Claude's, and the user can override it)**
- The README and the install page install Tokenoia from the PPA, so that new versions come with the system's updates. The package from the releases page is the second way, on the install page, for those who'd rather not add a package source (7.10).

**From the user, draft releases, 2026-12-28 (the user chose it; how is Claude's, and the user can override it)**
- A version tag makes a draft release on GitHub, with the package that CI built and tested on main and the changelog's entry as its notes; a person publishes it. GitHub has no permission for releases alone, so the workflow that does this is the only one that can change the repository: no pull request starts it, and it runs neither an action nor the project's code (7.10).
