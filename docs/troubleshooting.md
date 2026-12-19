# Troubleshooting

This page lists the problems you're most likely to meet, and what to do about each.

## Reading the log

The service logs to the journal:

```sh
journalctl --user -u tokenoia                     # everything
journalctl --user -u tokenoia --since "10 min ago"  # the last ten minutes
```

## The service doesn't start

- **An invalid `config.toml`:** a notification and the journal name the file and the key, and systemd leaves the service stopped. Fix the file (see [Configuration](configuration.md)), then run `systemctl --user restart tokenoia`.
- **Five failed starts within ten minutes:** systemd stops restarting the service. Find the cause in the journal, fix it, then run `systemctl --user reset-failed tokenoia` and `systemctl --user start tokenoia`.

## `tokenoia` isn't found

`~/.local/bin` isn't on your PATH yet. On Ubuntu it is from the next login once the folder exists: log out and back in, or run `~/.local/bin/tokenoia` meanwhile.

## The widget says "Tokenoia isn't running"

The service is stopped. Start it with `systemctl --user start tokenoia`, and check the journal if it stops again.

## Signed out of Claude Code

Run `tokenoia login claude`. Older Claude Code copies that run at the same time can sign you out: Tokenoia warns about them, so update them, or remove the ones you don't use.

## "No tray found" on GNOME

The top bar needs Ubuntu's AppIndicators extension. Check that it's on:

```sh
gnome-extensions list --enabled | grep -i appindicator
```

You should see `ubuntu-appindicators@ubuntu.com`. If not, switch it on in the Extensions app, then log out and back in. If you don't want a tray item, set `show = "never"` under `[tray]`.

## The widget didn't change after an update

Plasma reloads the widget at your next login: log out and back in.

## "Refresh possible in …"

Tokenoia limits reads: Claude at most every 2 minutes (every 15 with `helper_mode = "on-demand"`), Codex every 2 minutes, and Claude not at all while it has rate-limited the checks. The message says when the next read can happen; see [Use](use.md).
