# Configuration

Tokenoia reads its settings from `~/.config/tokenoia/config.toml` when the service starts, so restart it after a change: `systemctl --user restart tokenoia`. Every key is optional. The tray menu's "Settings…" and the dashboard's "Configure Tokenoia…" open the file, and make it from a commented template the first time.

!!! warning "A wrong value stops the service"
    A wrong value stops the service at its start, and so does a file that isn't valid TOML: a notification and the journal say what is wrong, so fix it and restart the service. A key Tokenoia doesn't know, such as a typo, is ignored, with a line in the journal.

## The keys

### Top level

These keys go at the top of the file, above the first table line, such as `[tray]`. A key below a table line belongs to that table, so Tokenoia ignores it there.

| Key | Default | What it does |
|---|---|---|
| `mute_notifications` | `false` | `true` records notifications as sent without showing them |
| `quiet_hours` | off | local times like `"22:30-07:30"`; notifications wait for the end (see below) |
| `thresholds` | `[80, 95]` | the percentages of a limit that send a notification |
| `role` | `"primary"` | or `"secondary"`: see [Two machines](two-machines.md) |
| `shared_folder` | none | a folder you already sync: see [Two machines](two-machines.md) |

### `[tray]`

| Key | Default | What it does |
|---|---|---|
| `show` | `"auto"` | `"always"`, or `"never"` for no tray item. With `"auto"`, the item hides while a KDE panel widget is in use, and while Tokenoia's GNOME Shell extension shows its dials |

### `[claude]`

| Key | Default | What it does |
|---|---|---|
| `enabled` | `true` | `false` switches Claude off |
| `interval_minutes` | `10` | how often Claude is read: at least 5, or 15 with `helper_mode = "on-demand"`, and at most a day. A value outside that is moved to the nearest end, and the log says so. A secondary machine reads Claude every 30 minutes, whatever this says |
| `helper_mode` | `"long-lived"` | or `"on-demand"`: a Claude Code session per read, at most every 15 minutes |
| `binary` | the copy found | a Claude Code copy to use instead |
| `config_dir` | none | `CLAUDE_CONFIG_DIR`, when you use one |

### `[codex]`

| Key | Default | What it does |
|---|---|---|
| `enabled` | `true` | `false` switches Codex off |
| `binary` | the copy found | a Codex copy to use instead |
| `home` | none | `CODEX_HOME`, when you use one |

## The whole file

This is the file that the tray's "Settings…" and the dashboard's "Configure Tokenoia…" make. A line takes effect once you remove its `#`; leave the `[tray]`, `[claude]` and `[codex]` lines as they are, so each key stays in its table.

```toml
# mute_notifications = false    # true records notifications as sent without showing them
# quiet_hours = "22:30-07:30"   # local time; notifications wait for the end. Off by default
# thresholds = [80, 95]         # percent of a limit
# role = "primary"              # or "secondary" (two machines)
# shared_folder = ""            # a folder you already sync (two machines)

[tray]
# show = "auto"                 # "always", or "never" for no tray item

[claude]
# enabled = true                # false switches Claude off
# interval_minutes = 10         # at least 5
# helper_mode = "long-lived"    # or "on-demand": a Claude Code session per read, at most every 15 min
# binary = ""                   # a Claude Code copy to use instead of the one found
# config_dir = ""               # CLAUDE_CONFIG_DIR, when you use one

[codex]
# enabled = true                # false switches Codex off
# binary = ""                   # a Codex copy to use instead of the one found
# home = ""                     # CODEX_HOME, when you use one
```

## Quiet hours

During quiet hours, reminders wait for the morning and then show the time left at that point; one due within the hour, the critical kind, goes out at once. Other notifications (limits crossed, resets, new credits) wait too, but each is dropped 6 h after it happened, or when the limit it is about resets, whichever comes first, so the morning brings no stale news. For a reset on schedule, those 6 h run from the reset itself, not from when Tokenoia finds it, which can be much later if the computer was off or asleep. A "can't read usage" notification waits as long as the problem lasts, and is dropped if Tokenoia can read the provider again before the morning.

The notices about the machine itself, "No tray found" and "Older Claude Code copies found", wait for the morning too, and go out then if they still apply. "Tokenoia couldn't start" comes at once.

## Switching a provider off

A provider you don't use can be switched off with `enabled = false` in its table. The file that the tray's "Settings…" or the dashboard's "Configure Tokenoia…" makes has the tables already: under `[codex]`, remove the `#` from `# enabled = true` and change `true` to `false`. Don't add a second `[codex]` line: the file would no longer be valid TOML, and the service wouldn't start. A new file needs only these two lines:

```toml
[codex]
enabled = false
```

Tokenoia then never starts, reads or checks it, sends no notification about it, not even about a missing install, and leaves it out of `tokenoia status` and `tokenoia refresh`. Offers you added yourself still get their reminders.
