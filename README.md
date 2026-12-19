# Tokenoia

Tokenoia shows how much of your Claude Code and Codex usage is left, and when it resets, on the Linux desktop. It runs as an always-on user service with a `tokenoia` command. It reads the 5-hour and weekly limits through the official `claude` and `codex` programs. It notifies you at 80 % and 95 % of a limit, when you reach one, and when a weekly limit resets or a limit is reset early, and it reminds you 72 h, 24 h and 1 h before a granted reset or a Codex reset credit expires. It never reads, stores, refreshes or sends your login tokens, and it has no telemetry.

Tokenoia is in early development. The supported targets are Ubuntu 26.04 (GNOME) and Kubuntu 26.04 (KDE Plasma). It is released under the MIT License. It is not affiliated with Anthropic or OpenAI.

## Prerequisites

- **Ubuntu 26.04 packages:** `sudo apt install python3 python3-gi gir1.2-glib-2.0 dbus make tzdata`. Tokenoia runs on the system Python with PyGObject; there is nothing to install with pip.
- **Claude Code 2.1.329 or newer,** as the `claude` command or the Claude Code extension for VS Code (VS Code Insiders, VSCodium and Cursor work too). Tokenoia uses the newest copy it finds and won't start an older one. Older copies that are still installed can sign you out when several run at once, so Tokenoia warns about them; update them, or remove the ones you don't use.
- **Codex,** as the `codex` command or the copy inside OpenAI's Codex extension for VS Code, signed in with your ChatGPT account. Any version that reports usage limits works; Tokenoia says when it needs an update.
- **A Claude Code sign-in for the command line.** The service starts Claude Code outside your editor, so it needs a sign-in of its own. Run `tokenoia login claude` once (after installing, below): it runs Claude Code's own sign-in through the copy Tokenoia found, the one inside an editor extension included.

Tokenoia looks for `claude` and `codex` on PATH (the service's PATH is `~/.local/bin:/usr/local/bin:/usr/bin:/bin`), in the editors' extension folders, and for Claude Code also in its native install folder and in npm's global folders. To use another copy, set `binary` under `[claude]` or `[codex]` in the config.

## Install

Tokenoia installs into your home folder and runs as a systemd user service. From the repository root:

```sh
make install-user                                # the tokenoia command, the service unit and a desktop entry
tokenoia login claude                            # sign in to Claude Code, once
systemctl --user enable --now tokenoia.service   # start the service now, and at every login
tokenoia status                                  # a minute later: the limits
```

`make install-user` copies the package to `~/.local/lib/tokenoia` and puts the `tokenoia` command in `~/.local/bin`, which must be on your PATH (on Ubuntu, it is from the next login once the folder exists). The unit goes to `~/.config/systemd/user` and the desktop entry to `~/.local/share/applications`. To update, run `make install-user` again, then `systemctl --user restart tokenoia.service`. The service logs to the journal: `journalctl --user -u tokenoia`.

An invalid `config.toml` stops the service at its start: `systemctl --user start` reports the failure, a notification and the journal name the file and the key, and systemd leaves the service stopped rather than restarting it. Fix the file, then run `systemctl --user restart tokenoia`.

After other failures, systemd restarts the service 30 seconds later. If it fails to start five times within ten minutes, systemd stops restarting it. Find the cause in `journalctl --user -u tokenoia`, fix it, then run `systemctl --user reset-failed tokenoia` and `systemctl --user start tokenoia`.

When `kpackagetool6` exists (KDE Plasma 6), `make install-user` also installs the Plasma widget; without it, the step is skipped with one line of output. After an update, the widget reloads at your next login: log out and back in.

`make uninstall-user` stops and disables the service and removes what `make install-user` installed. Your data in `~/.local/state/tokenoia` and your settings in `~/.config/tokenoia` stay.

## Use

```sh
tokenoia status            # each provider's windows, reset credits, offers and warnings; --json for scripts
tokenoia refresh [claude|codex]   # read now, within the limits below
tokenoia login claude      # sign in to Claude Code again, for example after signing out
```

Claude is read every 10 minutes and Codex every minute while you use it, otherwise every 5 minutes. When the service is stopped, `tokenoia status` shows the data it saved last.

`tokenoia refresh` reads Claude at most once every 2 minutes, or every 15 minutes with `helper_mode = "on-demand"`, and not at all while Claude has rate-limited the checks (Tokenoia waits for the time Claude named). Codex can be refreshed every 2 minutes. After a sign-in that works, `tokenoia login claude` asks the running service to read Claude at once.

Claude's free resets and similar offers have no official list, so you add them yourself, and Tokenoia reminds you before they expire:

```sh
tokenoia offers add --provider claude --title "Free full reset" --expires 2026-12-10T22:00Z --link https://clau.de/reset
tokenoia offers list                # and: tokenoia offers used ID, tokenoia offers remove ID
```

## At a glance

On KDE Plasma 6, Tokenoia has a widget that shows both providers' limits as dials or bars. Install it with `make install-user` (see Install).

- **Panel:** right-click the panel, choose "Add Widgets…", then Tokenoia. Click the widget to open the popup.
- **Desktop:** the same widget works on the desktop. Right-click the desktop, choose "Add Widgets…", then Tokenoia.
- **Look, Theme, Transparency:** Look is Cockpit or Bars. Theme is System, Light, Dark or Transparent. Transparency is a slider. Change them from the widget's right-click menu or its ⋮ menu, or under "Configure Tokenoia…".
- **Even-pace marker:** a mark on each window shows how much of the window has passed. Past this mark you'll run out before the reset.

The service also has a tray item, with the same numbers. Its menu has "Refresh" and "Settings…", which opens `config.toml` in your default editor (Tokenoia makes it from a commented template the first time); restart Tokenoia to apply a change.

- **KDE:** the item sits in the tray. It is hidden in the tray's extra items while a panel widget is in use.
- **GNOME:** the label is in the top bar. A single click opens the menu. This needs Ubuntu's AppIndicators extension; without it, Tokenoia sends one "No tray found" notification.

Set `show` under `[tray]` to change this (see Configuration).

## Configuration

The service reads `~/.config/tokenoia/config.toml` when it starts, so restart it after a change. Every key is optional:

```toml
mute_notifications = false    # true records notifications as sent without showing them
quiet_hours = "22:30-07:30"   # local time; notifications wait for the end (see below)
thresholds = [80, 95]         # percent of a limit
role = "primary"              # or "secondary": see Two machines
shared_folder = ""            # see Two machines

[tray]
show = "auto"                 # "always", or "never" for no tray item

[claude]
enabled = true                # false switches Claude off
interval_minutes = 10         # at least 5
helper_mode = "long-lived"    # or "on-demand": a Claude Code session per read, at most every 15 min
binary = ""                   # a Claude Code copy to use instead of the one found
config_dir = ""               # CLAUDE_CONFIG_DIR, when you use one

[codex]
enabled = true                # false switches Codex off
binary = ""                   # a Codex copy to use instead of the one found
home = ""                     # CODEX_HOME, when you use one
```

During quiet hours, reminders wait for the morning and then show the time left at that point; one due within the hour, the critical kind, goes out at once. Other notifications (limits crossed, resets, new credits) wait too, but each is dropped 6 h after it happened, or when the limit it is about resets, whichever comes first, so the morning brings no stale news.

A provider you don't use can be switched off with `enabled = false`. Tokenoia then never starts, reads or checks it, sends no notification about it, not even about a missing install, and leaves it out of `tokenoia status` and `tokenoia refresh`. Offers you added yourself still get their reminders.

## Two machines

Tokenoia can run on two machines with the same accounts. Every Claude check draws on one rate-limited budget, and the same alert on two screens is noise, so give one machine a lighter part:

1. On one machine, set `role = "secondary"`. It checks Claude every 30 minutes instead of 10, and Codex every 5 minutes. Both machines still show live numbers.
2. Optionally, point both machines at a folder you already sync (Syncthing, Nextcloud, Dropbox and the like) with `shared_folder = "~/Sync/tokenoia"`. Tokenoia keeps `tokenoia-shared.json` there: your offers and their used marks, snoozes, and which notifications went out. Then only the primary notifies, and the secondary takes over when the primary has been silent for 15 minutes; a muted primary counts as silent. Tokenoia itself makes no network request; the syncing is your tool's.
3. Without a shared folder, both machines notify. To keep one quiet, set `mute_notifications = true` there.

With a shared folder, switch a provider off on the secondary rather than on the primary: the primary notifies for both machines, so a primary with Codex switched off would leave Codex without notifications.

## What Tokenoia does with your credentials

Nothing. It never opens `~/.claude/.credentials.json` or `~/.codex/auth.json`, never reads browser cookies, and makes no HTTP requests of its own. All the numbers come from the official programs, which use the sign-ins you already have:

- **Claude:** one headless Claude Code session (`claude -p … --safe-mode`), started in a folder of its own under `~/.local/state/tokenoia`, which saves no session and loads none of your plugins, MCP servers or hooks. If Claude Code would load them anyway, Tokenoia stops using it until the next Claude Code update. The session stays up to about an hour, and uses about 200 MB of memory.
- **Codex:** one `codex app-server`, the same program the Codex extension runs, asked only for the account, the rate limits and the reset credits. Like the extension's, it refreshes its own login when it has to.
- **`tokenoia login claude`** runs Claude Code's own `claude auth login` in your terminal; Tokenoia never sees what you type.

Tokenoia stores usage numbers, events, offers, the reset credits' titles and expiry times, and a notification log, in `~/.local/state/tokenoia/tokenoia.db`. An account appears there only as a salted hash of its id. With a shared folder, `tokenoia-shared.json` in the folder you chose holds your offers' titles and links, the keys of the reminders and notifications sent (a Codex reset credit's key includes the credit's id), snoozes, and each machine's heartbeat under a hashed machine id. Redeeming a Codex reset credit is turned off until a later release adds a confirmation dialog.

## Development

Tokenoia runs on the system Python (3.13 or later; Ubuntu 26.04 ships 3.14) and PyGObject from `python3-gi`, with the packages listed under Prerequisites. There is no pip, no virtual environment and no third-party package. From the repository root:

```sh
make test               # unit tests
make test-integration   # integration tests, on a private D-Bus session bus (dbus-run-session); they run no other way
make test-qml           # the widget's QML tests, offscreen
```

`make test-qml` needs `sudo apt install qt6-declarative-dev-tools qml6-module-qttest qml6-module-qtquick qml6-module-qtquick-shapes`. Without them it prints that hint and skips; `make test-qml QML_STRICT=1`, as CI runs it, fails instead. `make test-integration` also runs the widget's bridge against a stand-in service on a private bus; that test needs the same packages and a Plasma 6 desktop's QML modules, and skips without them.
