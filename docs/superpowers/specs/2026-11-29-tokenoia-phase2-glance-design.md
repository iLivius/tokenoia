# Tokenoia Phase 2 ("Glance"): design

2026-11-29. This builds on the main spec, `docs/design/2026-11-27-tokenoia-design.md`: sections 5.2 (desktop behaviour), 7.7.1 (panel widget), 7.7.2 (tray item), 7.7.6 (look and themes) and 8 (phases). Where this document and the main spec disagree, this one wins for Phase 2, and the main spec gets corrected when Phase 2 ends.

## 1. Intent

Phase 2 puts Tokenoia's numbers where the user glances, so they never have to open anything to know how close they are to a limit:

- the **KDE panel widget**, a compact readout in the panel with a popup for the detail. The user looks here most;
- the **tray item**, on KDE and on Ubuntu GNOME, where it is the main glance (GNOME shows its text label in the top bar);
- the **desktop widget**, a Conky-style readout on the KDE desktop. It matters less to the user, so it comes last.

The look was chosen in the design round (spec 7.7.6, mockups in `docs/design/mockups/`): Cockpit by default, Bars selectable, System/Light/Dark/Transparent themes with a transparency slider, and the desktop's native right-click menu.

## 2. Goals

1. The panel widget: the compact view and the popup of spec 7.7.1, in the chosen look.
2. The desktop widget: the popup's content placed on the desktop, on its own background, which can go fully transparent.
3. The tray item of spec 7.7.2, written with Gio inside the service.
4. The tray item and the widgets never disagree: one view of the data, built once by the service, feeds all of them, and Python tests cover its rules.
5. Look, theme and transparency are switchable on each widget, from the native right-click menu, a ⋮ button in the popup, and the widget's settings page.
6. The three follow-ups from the Phase 1 record, done first: split `service.py`, move `SharedItem` to `model.py`, and clear the notifier's id maps when the notification server changes owner.
7. `make test` and `make test-integration` pass. The QML pieces that can run outside Plasma have tests too (section 8).
8. A written check list for the user's Ubuntu GNOME test, which ends Phase 2 (spec 8).

## 3. Non-goals

- The dashboard window, history charts, redeem and the settings window: Phase 3. So Phase 2 menus have no "Open dashboard" and no "Settings" (section 6.4).
- The GNOME Shell extension: Phase 4.
- Storing the widgets' look and theme in the service's config. Each widget keeps its own.
- Translations: English only (spec 7.10).

## 4. Anti-goals: failure even if it works

- The tray and the panel widget showing different numbers or colours for the same window.
- A panel widget that costs noticeable CPU: no animations, charts or per-second timers while the popup is closed.
- Text that can't be read: over a transparent background, in any theme, or in a menu.
- A widget that goes blank when the service is down. It says so plainly, and shows the last saved data.
- Plasma API changes spreading through the QML. The two imports that have no stability promise stay in one file.
- Anything installed on, or shown on, the user's desktop during the build without their OK.

## 5. Constraints and facts

**This machine (2026-11-29):** Ubuntu 26.04.1, Plasma 6.6.7, Qt 6.10.2, Wayland, Python 3.14 with the system PyGObject 3.56.2, no pip packages.

- **QML modules installed:** QtQuick, QtQuick.Controls, QtQuick.Shapes, Kirigami, the Plasma components and extras, `org.kde.plasma.workspace.dbus`, `org.kde.plasma.plasma5support` and kcmutils.
- **Not installed:** `qmltestrunner`, `qml`, `qmllint`, the QtTest QML module and `plasmoidviewer`. The Ubuntu packages `qt6-declarative-dev-tools` and `qml6-module-qttest` are available but not installed. `plasmawindowed` and `kpackagetool6` are installed.

**`org.kde.plasma.workspace.dbus`, read from its qmltypes:**

- `SessionBus.asyncCall(message)` returns a `DBusPendingReply` with `isFinished`, `isError`, `isValid`, `error`, `value`, `values` and a `finished()` signal. A second form, `asyncCall(message, resolve, reject)`, takes callbacks. A message is `{service, path, iface, member, arguments, signature}`.
- `SignalWatcher {enabled, busType, service, path, iface}` hands each signal it receives to a QML function defined on itself. The function is named `dbus` + the signal name, e.g. `dbusSnapshotChanged`, with each D-Bus argument passed as a separate JS argument (confirmed from plasma-workspace's `dbussignalwatcher.cpp`, 2026-11-29).
- `DBusServiceWatcher {busType, watchedService, registered}` reports whether a name has an owner.

**Plasma applets:**

- `Plasmoid.contextualActions` takes `PlasmaCore.Action` items. These support `checkable`, `checked`, `actionGroup` (an exclusive `PlasmaCore.ActionGroup`), `menu` (a submenu) and `isSeparator`.
- The applet popup supports only the Standard and Solid backgrounds. Plasma draws its frame and the blur behind it.
- On the desktop, an applet may set `Plasmoid.backgroundHints` to `NoBackground`.

**The tray, from the Phase 0 check on the real Plasma tray (2026-11-29, passed):**

- Plasmashell reads every StatusNotifierItem property once at registration and calls `GetLayout(0, 1, [])`. Afterwards it re-reads only after a `New*` signal.
- A left click calls `ProvideXdgActivationToken("kwin-N")`, then `Activate(x, y)`.
- A right-click calls `AboutToShow(0)` and `Event(0, "opened")`. Choosing an item then sends `Event(0, "closed")`, a fresh token, and `Event(id, "clicked", <"">, 0)`. The timestamp is always 0, and `ContextMenu` is never called.
- A 22×22 ARGB32 pixmap with an empty `IconName` is drawn.

**GNOME's AppIndicator extension (spec 5.2):** it shows `XAyatanaLabel` and never shows tooltips. A single left click opens the menu, and a double click calls `Activate`. Pixmaps are fitted into 16 px.

**The service today:**

- `GetSnapshot` builds a fresh state document on every call, and `SnapshotChanged` carries the document at each publish.
- `Refresh(provider)` answers `(accepted, retry_after_s)`.
- `dbus_api.py` uses `register_object_with_closures2`; PyGObject 3.56 deprecates plain `register_object`.
- The existing text helpers are `format_countdown` ("2 d 4 h", "3 h 12 min", "45 min", "<1 min") and `format_local` ("Thu 10 Dec 23:00") in `timeutil.py`.
- Thresholds come from config, `(80, 95)` by default.

**Data facts:**

- The user's Claude plan (Max) reports no 5-hour window (Phase 0 findings), and Codex Go has only a monthly window. So a provider may have one main window or two, and every surface must handle either.
- The parsers flag exactly one window per provider with `is_headline`: the fullest one (Codex: in its main bucket; Claude: across every window, per-model ones included; Claude's `usage_report`: the server's active row). Phase 1 uses it for Codex's activity check (`service.py`, `_codex_interval`). The view doesn't use it to choose meters (section 7.1).
- Codex windows are keyed `<limit id>:<minutes>`. The main bucket's keys start with `codex:`, and other limit ids' windows carry a label prefix.
- A failed read is stored without windows (`_as_stored_unhealthy`), so the state document has `windows: []` for a provider in error. Spec 7.3's rule stands: an old window is never carried into a fresh snapshot.

**The installed service (since 2026-11-29):**

- Tokenoia 0.1.0 runs here as a systemd user service, role primary, with Phase 1's code. Its first readings arrived within a minute.
- Claude (Max) has the windows `weekly_all` and `weekly_scoped:fable` (kind `model-weekly`). Codex (Plus) has `codex:300` and `codex:10080`, plus 3 reset credits.
- The CLI and the service share one database, because neither the shell nor the user manager sets `XDG_*_HOME`.
- The Claude offer `be4bcee3`, "Free full reset", expires 2026-12-10 22:00 UTC.

**Project rules:**
- Never read the credential files.
- Install nothing, and show nothing on the user's desktop, without their OK.
- Commits end with the attribution line.
- Nothing is pushed or merged without the user's say-so.

## 6. Approaches

### 6.1 Where the numbers, colours and labels are worked out (picked: A)

- **A. The service works them out and the widgets only draw (picked).** The service adds a `view` block to the state document: each window's level from the thresholds, its start and reset, the forecast, the expiry badge, the items list and ready-made text lines. The tray reads it in-process; the widgets read it over D-Bus. One implementation, tested in Python by `make test`.
- **B. Each surface works them out itself.** The rules would live twice, in Python for the tray and in JavaScript for the widget, and would drift. The JavaScript can't be tested on this machine. Rejected.

### 6.2 The desktop widget (picked: the same widget)

- **The same Plasma widget, placed on the desktop (picked).** Plasma tells a widget whether it sits in a panel or on the desktop. On the desktop it shows the popup's content directly, on its own background. One package and one set of views. Because the user cares about it less, it's built last.
- **A separate package.** That means more files and duplicated views, for no gain the user asked for. Rejected.

### 6.3 Decided by the user (2026-11-29)

- **Phase 0's tray check runs on the real tray.** It passed; the findings are in section 5 and in the Phase 0 record.
- **The Phase 1 service is installed on this machine now, not after Phase 2.** It was installed and started on 2026-11-29, and the Claude free reset offer was added, so its 7 December reminder can fire (section 5).
- **The user installs the two Qt test packages.** That way the QML pieces that run outside Plasma are built test-first on this machine.

### 6.4 Calls made by Claude (the user can override any of them)

- Approach A, and the desktop widget as the same widget.
- The meters the surfaces show are the main windows (5h, weekly, monthly), plus any other window that reaches the lower threshold (section 7.1). The parsers' `is_headline` marks only the single fullest window, so it can't serve as a stable pair of dials.
- A provider in error shows its last good values greyed out, through a new `last_good` field in the state document (section 7.1), and these never drive colours or attention.
- The tray shows offers as well as Codex credits, because on GNOME it is the main glance.
- No "Open dashboard" or "Settings" until the dashboard exists. Until then the tray item sets `ItemIsMenu = true`, so a left click on KDE opens the menu. The tray keeps the latest activation token for Phase 3.
- The compact view in the panel always follows the panel's own colours (the System theme), because forcing Light or Dark text onto a panel of the other kind would be unreadable. The Theme choice applies to the popup and to the desktop widget.
- In the panel popup, the Transparent theme's dark tint never drops below 45 % opacity, as in the mockup. That keeps white text readable over a light Plasma style. The hands-on check changed this (2026-11-29): in that theme the panel now opens Tokenoia's own frameless popup, which has no floor (section 8.4). Plasma's own popup never opens in that theme, not even from the widget's keyboard shortcut, so the floor is gone.
- The panel widget announces itself to the service (section 7.3), and the tray item then hides on KDE. A config key overrides this.
- The forecast and attention rules in section 7.1.
- The expiry badge is Tokenoia's own amber dot, not Plasma's `badgeText`, so it looks the same in both looks.
- Countdowns use the existing `format_countdown` wording ("3 h 12 min"), not the mockups' "3 h 12 m", to match the notifications.
- On a machine without the Qt test tools, `make test-qml` prints how to install them and exits 0, so `make test` stays usable everywhere.

## 7. Design: the service side

### 7.1 The view block (`src/tokenoia/view.py`, pure)

`build_view(doc, thresholds, now, tz) -> dict` builds the block from the rest of the state document. `build_state` adds it under a top-level `"view"` key, so it reaches `GetSnapshot`, `SnapshotChanged`, `state.json` and `tokenoia status --json`. The key is additive, so the document's `version` stays 1. When the CLI serves `state.json` because the service is down, it rebuilds `view` with the current time and config, so the widget's fallback isn't stale.

Shape, with the providers in a fixed order (Claude, then Codex) and only the enabled ones:

```json
"view": {
  "thresholds": [80, 95],
  "attention": false,
  "badge": {"count": 1, "next_expires_at": "2026-12-02T20:30:00Z", "text": "A Codex reset credit expires in 2 d 9 h"},
  "providers": [
    {"id": "claude", "name": "Claude", "glyph": "C", "plan": "Max",
     "state": "ok", "message": "", "data_as_of": "2026-11-29T10:21:00Z",
     "meters": [
       {"key": "weekly", "label": "Weekly", "short": "weekly", "main": true, "glance": true, "stale": false,
        "used": 48.0, "level": "normal",
        "starts_at": "2026-11-26T18:00:00Z", "resets_at": "2026-12-03T18:00:00Z", "resets_text": "Wed 18:00",
        "forecast_at": null, "forecast_text": null,
        "row_text": "Claude weekly 48% · resets Wed 18:00"}],
     "extra_text": "Extra usage: off"}],
  "items": [
    {"kind": "credit", "provider": "codex", "id": "cr-1", "title": "Codex reset credit",
     "expires_at": "2026-12-02T20:30:00Z", "expires_text": "Wed 02 Dec 20:30", "hot": true}],
  "summary": ["Claude weekly 48% · resets Wed 18:00", "Codex 5h 22% · resets 14:51",
              "Codex: 2 resets, next expires in 2 d 9 h"]
}
```

The rules:

- **Level:** `"critical"` at or above the highest threshold, `"warn"` at or above the lowest, `"normal"` otherwise. With a single threshold, reaching it is critical; with no thresholds, everything is normal.
- **Meters:**
  - **Main meters** (`main: true`) are the provider's windows of kind 5h, weekly or monthly; for Codex, only those in the main bucket (keys starting `codex:`). They come first, ordered 5h, weekly, monthly. Every other window follows (per-model weekly windows, Codex's other limits, kind `other`), in the document's order.
  - **Glance meters** (`glance: true`) are the main meters, plus any other meter at or above the lower threshold. A provider with no main window has its fullest window as a glance meter. They are what the compact view, the popup's dials, the tray label, icon and menu rows, the forecast and attention all watch. So a per-model window that nears its limit joins the glance, while a quiet one stays in the popup's bars.
  - `is_headline` plays no part in this choice, and its Phase 1 uses don't change.
  - `starts_at` is `resets_at` minus `duration_minutes`. It is null when either is unknown, and then no even-pace marker or forecast is drawn.
- **Even pace:** (now − starts_at) / (resets_at − starts_at) × 100, clamped to 0–100. The widget computes it live from the two times. Python computes it for the forecast and for attention.
- **Forecast:** for glance meters only, and only once enough of the window has passed (at least 15 min and 5 % of the window). The average rate is used ÷ elapsed time. If 100 % would come before the reset at that rate, `forecast_at` is that moment and `forecast_text` reads "Limit around 11:55 at this pace". At 100 % or more, the text is "Limit reached". Otherwise both are null.
- **Attention:** true when a glance meter is critical, when a forecast falls before its reset, or when a credit or offer expires within 24 h. Stale meters (below) never count. It drives the tray's `NeedsAttention`.
- **Badge:** present when a credit or offer expires within 72 h (spec 7.7.1). It gives the count and the soonest expiry; null otherwise.
- **Items:**
  - Available Codex credits and unused, unexpired offers, sorted by expiry.
  - A credit's title is "Codex reset credit", or its description when it has one. An offer's title is "<Provider>: <its title>".
  - `hot` means the item expires within 72 h.
- **Texts:**
  - `resets_text` is "14:05" for today, "Wed 18:00" within six days, and `format_local` beyond that.
  - `row_text` follows spec 7.7.2.
  - The credits line reads "Codex: N resets, next expires in <format_countdown>". Each unused offer gets a line too, such as "Claude: Free full reset, expires in 11 d". Both kinds go into `summary`.
  - A provider in error carries its health message, in plain words. These texts are rebuilt on every call, and since the tray refreshes each minute and the widget every 60 s, a countdown inside them is at most about a minute old.
- **States:**
  - `"ok"`;
  - `"error"`, when the latest health isn't ok. The message is shown in plain words;
  - `"waiting"`, when the provider is enabled but has no snapshot yet.
- **Last good values:**
  - **Source:** while a provider is in error, its section of the state document gains `last_good: {"taken_at", "data_as_of", "windows"}`, built from the store's latest healthy snapshot (`latest_snapshot(p, healthy_only=True)`). The field is null otherwise. It is additive, and it lives beside the fresh, empty `windows`, never inside them, so spec 7.3's rule holds.
  - **In the view:** an errored provider's meters come from `last_good`. Each is marked `stale: true`, and the provider gets a `stale_as_of` time.
  - **Effect:** stale meters are for display only. They are drawn grey with "as of 10:21", set no level colour, forecast or attention, and never join the glance by level.
  - **Tray:** it shows "C –" for that provider, with the error message as the provider's menu row and summary line.

### 7.2 The tray item (`src/tokenoia/tray.py`, `src/tokenoia/tray_view.py`)

**`tray_view.py` (pure)** turns the view into the tray's content:

- **Label:** "C 82% · X 22%". Each provider shows its fullest glance meter as a rounded whole number; a provider in error or waiting shows "C –". With one provider enabled, only that provider is shown.
- **Pixmaps:** two vertical bars, Claude on the left and Codex on the right. Each bar is filled to the same value as the label. The fill is coloured by level (`#3daee9`, `#f0a020`, `#e5484d`) on a track of `rgba(128,128,128,.5)`, readable on light and dark panels. Rendered at 16, 22, 32, 44 and 64 px, in ARGB32, network byte order. One provider means one centred, wider bar. The same pixmaps serve as `AttentionIconPixmap`.
- **Tooltip:** the title is always "Tokenoia". The subtitle is HTML: the `summary` lines, escaped, joined with `<br>`.
- **Menu:**
  - one row per glance meter (`row_text`), as disabled informational items, or the error message for a provider in error;
  - the credits line and one line per unused offer;
  - a separator, then "Refresh".

  "Open dashboard" (first) and "Settings" come in Phase 3.
- **Status:**
  - `NeedsAttention` when `view.attention` is set;
  - otherwise `Passive` while a panel widget is active and `[tray] show = "auto"`;
  - otherwise `Active`.

**`tray.py`** holds the Gio objects:

- It owns `org.kde.StatusNotifierItem-<pid>-1` and exports `/StatusNotifierItem` and `/MenuBar` (`com.canonical.dbusmenu`, version 3) with `register_object_with_closures2`. The Phase 0 check showed what plasmashell expects (section 5). The plan carries the code it needs from that throwaway script: the property set, the `Event` and `EventGroup` handling, `AboutToShow` and the layout variants.
- It registers with `org.kde.StatusNotifierWatcher` and watches that name, so it registers again whenever the watcher appears or restarts.
- `update(view, widget_active)` recomputes everything, and signals only what changed: `NewIcon`, `NewToolTip`, `XAyatanaNewLabel`, `NewStatus` and `LayoutUpdated` (with `ItemsPropertiesUpdated` when only labels changed).
- "Refresh" calls the service's `refresh` for each enabled provider. `Activate` and `SecondaryActivate` are logged and do nothing in Phase 2. `ProvideXdgActivationToken` stores the token.
- **No tray:** if no watcher exists, or no host is registered, 60 s after the service starts, and the session is GNOME (`XDG_CURRENT_DESKTOP` contains GNOME), the service sends one notification, recorded on this machine only. It says no tray was found and how to switch on Ubuntu's AppIndicators extension. The tray item keeps waiting, and appears if a watcher shows up later.

**Wiring in the service:**
- `_publish` passes the new document's view to `tray.update`;
- the minute tick calls `tray.update` with a fresh view, so time-based changes (badge, attention, countdowns) reach the tray without a publish;
- `run_service` creates the tray item unless `[tray] show = "never"`, and removes it at shutdown.

### 7.3 D-Bus and config changes

- **New method `SetWidgetActive(instance s, active b)`.** Only a widget in a panel calls it, so a desktop widget doesn't hide the tray:
  - the panel widget calls it with `true` once it finds the service, whenever the service reappears, and again after every `GetSnapshot` answer (once a minute), which renews its claim;
  - it calls it with `false` when it is removed.

  The service keys each widget by (sender, instance) and watches each sender's name; when a sender vanishes, as when plasmashell restarts, its entries go. An entry not renewed for 5 minutes lapses too, so a widget removed while the service was restarting, whose `false` never arrived, doesn't hide the tray for good. Any active entry means "a panel widget is active".
- **New config key `[tray] show`:** `"auto"` (the default), `"always"` or `"never"`. With `"always"`, the item is never Passive because of a widget, though `NeedsAttention` still applies. With `"never"`, there is no tray item.
- The introspection XML, `dbus_api.py`'s handlers and their tests follow.

### 7.4 Phase 1 follow-ups (first, behaviour unchanged)

1. **Split `service.py`:**
   - The Claude Code copy cache moves to a class of its own: the scan state, `_scan_if_due`, `_scan_off_the_loop`, `_scan`, `_older_copies`, `_old_copy_notification`, the scan half of `resolve_claude_binary`, and `warnings`.
   - The delivery gate moves to another class: `_deliver`, `_gates`, `_quiet_until`, `_hold`, the held dict, the startup hold, `_retry_held_events`, `_deliver_event`, `_rebuild_snoozed` and the delivery loop of `_deliver_due`.
   - `_reminder_credits` starts reads, so it may stay in `Service` and hand its result to the gate.

   Every existing test passes, with only its imports changed. The exact class boundaries are the builder's.
2. **Move `SharedItem`** from `shared.py` to `model.py`, and update the imports in `store.py` and `shared.py`.
3. **Clear the notifier's maps:** when `org.freedesktop.Notifications` changes owner, `Notifier` clears `_keys` and `_tokens`, because a restarted server reuses ids. Add a test for it.

## 8. Design: the Plasma widget

### 8.1 Package

The package lives in `plasmoid/io.github.tokenoia/`:

```
metadata.json            KPlugin Id io.github.tokenoia, Name Tokenoia, Category "System Information",
                         License MIT, Authors as in LICENSE (no email), X-Plasma-API-Minimum-Version 6.0,
                         KPackageStructure Plasma/Applet
contents/config/main.xml look (cockpit|bars, default cockpit), theme (system|light|dark|transparent,
                         default system), transparency (0-100, default 40)
contents/config/config.qml   one "Appearance" page
contents/ui/main.qml         PlasmoidItem: representations, form factor, context menu, timers
contents/ui/Bridge.qml       the only file importing org.kde.plasma.workspace.dbus and plasma5support
contents/ui/CompactView.qml, FullView.qml, ConfigAppearance.qml, TransparencyPopover.qml
contents/ui/Dial.qml, Bar.qml, Glyph.qml, ProviderCard.qml, ItemsList.qml, Legend.qml
contents/ui/palette.js, format.js   (.pragma library)
```

The pure pieces import only QtQuick and QtQuick.Shapes, and take their colours as properties: `Dial`, `Bar`, `Glyph`, `ProviderCard`, `ItemsList`, `Legend`, `palette.js` and `format.js`. That way `qmltestrunner` can load them without Plasma. The glue files (`main.qml`, `Bridge.qml`, `CompactView.qml`, `FullView.qml` and the config page) use the Plasma, Kirigami and kcmutils imports, and are checked by hand.

### 8.2 The bridge (`Bridge.qml`)

- **It exposes:** `doc` (the parsed state document), `serviceUp`, `errorText`, `refresh()` and `setWidgetActive(bool)`.
- **While the service answers:**
  - it calls `GetSnapshot` at start and every 60 s;
  - a `SignalWatcher` takes `SnapshotChanged`;
  - updates reach the views at most once every 30 s, always keeping the latest document.
- **While it doesn't:** it runs `tokenoia status --json` through Plasma5Support's executable engine every 60 s. If the command is missing, it says the service isn't installed.
- **`refresh()`** calls `Refresh` for each provider in the view and reports a refusal's wait ("Refresh possible in 40 s").

Changed by the hands-on check (2026-11-30): after a Plasma restart, the panel widget that Plasma restored sent no call at all for minutes and lived on `SnapshotChanged` alone, while the same widget created later polled as it should. So polling no longer waits on the `DBusServiceWatcher`. Every 60 s, and once more 5 s after the start, the bridge calls `GetSnapshot`; when the call fails, or goes 10 s without an answer, it runs the fallback for that round. An answer that comes after those 10 s still counts, unless a newer call has gone out since; answers to older calls are dropped. `serviceUp` now means the service answered the last `GetSnapshot`, and the banner and `refresh()` go by it. The watcher is only a hint: the name appearing asks at once, and its going switches to the fallback at once.

### 8.3 The views

- **Compact view:**
  - **Per provider:** its glyph (18 px) with a mini dial (30 px, the % inside) for each glance meter in Cockpit, or a 34 px bar with the % beside it in Bars. There is a 12 px gap between providers. In a vertical panel the providers stack.
  - **Expiry badge:** an amber dot (`#ffb224`) on the glyph of the provider whose item expires within 72 h.
  - **Colours:** the panel's own, through Kirigami.
  - **Tooltip:** "Tokenoia" and the `summary` lines.
  - It has no timers of its own.
- **Popup (`FullView`):**
  - **About 386 px wide**, as in the mockup.
  - **Header:** "Tokenoia", a Refresh button and a ⋮ button. The ⋮ button opens a Plasma `Menu` with the same choices as the context menu.
  - **Per provider, a `ProviderCard` in the chosen look:**
    - Cockpit: an inset panel with the header (glyph, name, plan, "read N min ago"), one 104 px dial per glance meter (with a face, ticks, the label, and the reset time and countdown under it), bars for the other meters, and the forecast line;
    - Bars: a labelled 8 px bar per meter, with the reset time and countdown beneath.
  - **Then:** "Reset credits and offers" (`ItemsList`, with amber chips for hot items), the even-pace legend, and a footer reading "Updated N s ago".
  - **Errors:** a stopped service shows a plain banner with the start command, above the last saved data. A provider in error shows its message on its card.
  - **Countdowns:** recomputed by a 1 s timer that runs only while the popup is open.
- **Desktop widget:**
  - **Placement:** when `Plasmoid.formFactor` is Planar, the widget shows `FullView` directly, with `backgroundHints: NoBackground`. It draws its own rounded background from the theme, which can go fully transparent.
  - **Text:** in the Transparent theme it is white, with a soft shadow from 70 % transparency up.
  - **Countdowns:** recomputed every 30 s.
  - **Settings:** it has its own look and theme, like every widget instance.
- **Dial and Bar drawing:** both follow the mockups' geometry (`docs/design/mockups/panel-widget.html`, functions `DIAL` and `BAR`).
  - The dial is a 240° arc, from 150° to 390°.
  - Ticks every 10 %, longer at 0, 50 and 100.
  - Amber and red bands sit just outside the ring, from the thresholds in `view.thresholds`.
  - The even-pace triangle sits outside the ring, pointing in. On mini dials it is a notch, and on bars a 2 px tick.
  - Each marker has the tooltip "Even pace: N % of this window has passed".
  - The legend's text is in spec 7.7.6. Fills use the bright amber and red; text uses the darker ones.
- **Accessibility:** each meter gets an accessible name, for example "Claude weekly, 48 percent used, even pace 53 percent, resets Wednesday 18:00".

### 8.4 Look, theme and transparency

- **The context menu** (right-click) is `Plasmoid.contextualActions`:
  - Look ▸ Cockpit, Bars (an exclusive group);
  - Theme ▸ System, Light, Dark, Transparent (an exclusive group);
  - "Transparency…";
  - a separator, then "Refresh".

  Plasma adds "Configure Tokenoia…" itself.
- **"Transparency…"** opens `TransparencyPopover`: a slider (0–90 in the panel popup, 0–100 on the desktop), its value, the line "Switches to the transparent theme" and a Done button. Moving the slider switches the theme to Transparent. In the panel, the popover is a `PlasmaCore.Dialog` next to the widget; on the desktop, it is a popup inside the widget.
- **The panel popup in the Transparent theme** (changed by the hands-on check, 2026-11-29). Plasma draws its popup's frame and blur behind anything painted inside, so the tint there never cleared. In the Transparent theme, a click on the panel view now opens Tokenoia's own popup instead: a `PlasmaCore.Dialog` with `NoBackground` beside the widget, which exists only while that theme is on. It holds the same `FullView` on its own background, with no 45 % floor, a 1 px edge and the text shadow from 70 %, so the slider sets how see-through it really is; nothing is blurred behind it. Like the popover, it stays on top and is activated when shown, and it closes on Esc, on a click outside and on a second click on the widget. Whatever else would open Plasma's popup in that theme, such as the widget's keyboard shortcut, opens or closes Tokenoia's instead, so the two never show together. System, Light and Dark keep Plasma's popup. A theme change that switches between the two kinds closes the open popup, and the next click opens the other.
- **`palette.js`** holds the mockups' three palettes (light, dark and glass) and `resolve(theme, systemIsDark, transparency)`. The System theme picks light or dark from Kirigami's background colour.
- **The settings page** shows the same three choices.

## 9. Testing

- **Python, `make test`:**
  - `view.py`: levels with one, two, three and no thresholds; one or two main meters, a monthly-only provider, a per-model meter joining the glance at the lower threshold, the fallback when there is no main window; meter order; `last_good` and stale meters (grey, no attention); even pace; the forecast's start rule and both outcomes; attention; the badge's 72 h edge; the items' order and titles; texts; the states; switched-off providers; the CLI rebuilding the view from `state.json`.
  - `tray_view.py`: the label in every state, tooltip escaping, menu rows, the status for each mix of attention, widget and config, and the pixmap bytes for known inputs at each size.
  - The config key, and `SetWidgetActive` bookkeeping, sender loss and the 5-minute lapse included.
  - The service split, which must pass unchanged, and the notifier's map clearing.
- **Integration, `make test-integration`** (private bus): a fake StatusNotifierWatcher and host in the test.
  - The service's tray item registers.
  - The properties and `GetLayout` read back right.
  - `Event(id, "clicked")` on Refresh starts reads.
  - A change emits the matching `New*` signals.
  - The item registers again when the watcher restarts.
  - `SetWidgetActive` turns it Passive, and the caller vanishing turns it Active again.
- **QML, the new `make test-qml`:** it runs `qmltestrunner -input tests/qml` against `contents/ui`, with `QT_QPA_PLATFORM=offscreen`.
  - `format.js` cases come from a JSON fixture that the Python tests of `format_countdown` read too, so the two can't drift.
  - Dial and Bar geometry for given values (angles and marker positions, exposed as read-only properties).
  - `ProviderCard` texts from a sample view.
  - `palette.resolve` for each theme.

  When `qmltestrunner` is missing, the target prints how to install it and exits 0, or fails with `QML_STRICT=1`. CI installs `qt6-declarative-dev-tools`, `qml6-module-qttest`, `qml6-module-qtquick` and `qml6-module-qtquick-shapes` and runs it with `QML_STRICT=1`.
- **The bridge on a private bus, in `make test-integration`:** qmltestrunner runs the real `Bridge.qml` against a stand-in service built from the introspection XML (GetSnapshot, Refresh and its refusal, SetWidgetActive and its renewal, SnapshotChanged, the fallback with the service down), and `FullView`'s banner. It skips without the Plasma QML modules, as in CI.
- **A package check in `make test`:** `metadata.json` has the required keys, and every QML file named in it, or imported by a sibling, exists.
- **By hand, on KDE, only with the user's OK.** The service already runs here, but each reinstall with Phase 2's code needs the user's OK at that time, and so does installing the widget. The steps:
  - install the widget into the user's own Plasma folder (`kpackagetool6 -t Plasma/Applet -i plasmoid/io.github.tokenoia`);
  - open it in a window (`plasmawindowed io.github.tokenoia`);
  - add it to the panel and to the desktop, and check the menu and both looks;
  - check the tray item hides while the panel widget is active.
- **The user's GNOME check,** written as `docs/superpowers/plans/2026-11-29-tokenoia-phase2-gnome-check.md`:
  - the label in the top bar;
  - the single-click menu and Refresh;
  - the double click (nothing happens in Phase 2);
  - the notifications;
  - with the AppIndicators extension switched off, the one "no tray" notification.

## 10. Install

- `make install-user` also installs or upgrades the widget with `kpackagetool6 -t Plasma/Applet -i` (or `-u`) when `kpackagetool6` exists, and `make uninstall-user` removes it.
- The tray item needs nothing installed, because it lives in the service.
- The .deb (Phase 4) puts the widget under `/usr/share/plasma/plasmoids`.

## 11. Left to the builder

- Layout metrics beyond those given here and in the mockups.
- The class boundaries of the service split, within "behaviour unchanged".
- The exact pixmap colours and corner rounding.
- How the CLI gets the config and time zone to rebuild the view.
- The wording of plain messages not quoted here, following spec 7.7.5's "facts first".
