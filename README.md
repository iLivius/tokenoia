# Tokenoia

Tokenoia shows how much of your Claude Code and Codex usage is left, and when it resets, on the Linux desktop. It runs as an always-on user service with a `tokenoia` command. It reads the 5-hour and weekly limits through the official `claude` and `codex` programs, and reminds you 72 h, 24 h and 1 h before a granted reset or reset credit expires. It never reads, stores, refreshes or sends your login tokens, and it has no telemetry.

Tokenoia is in early development. The supported targets are Ubuntu 26.04 (GNOME) and Kubuntu 26.04 (KDE Plasma). It is released under the MIT License.

## Install

Tokenoia installs into your home folder and runs as a systemd user service. It needs the packages listed under Development. From the repository root:

```sh
make install-user                                # the tokenoia command, the service unit and a desktop entry
systemctl --user enable --now tokenoia.service   # start the service now, and at every login
```

`make install-user` copies the package to `~/.local/lib/tokenoia` and puts the `tokenoia` command in `~/.local/bin`, which must be on your PATH (on Ubuntu, it is from the next login once the folder exists). The unit goes to `~/.config/systemd/user` and the desktop entry to `~/.local/share/applications`. To update, run `make install-user` again, then `systemctl --user restart tokenoia.service`. The service logs to the journal: `journalctl --user -u tokenoia`.

To get reminders before an offer expires, such as a free Claude reset, add it:

```sh
tokenoia offers add --provider claude --title "Free full reset" --expires 2026-12-10T22:00Z --link https://clau.de/reset
```

The service reads `~/.config/tokenoia/config.toml` when it starts, so restart it after a change. Every key is optional:

```toml
mute_notifications = false    # true records reminders as sent without showing them
quiet_hours = "22:30-07:30"   # local time; reminders wait for the end, except those due within the hour
```

`make uninstall-user` stops and disables the service and removes what `make install-user` installed. Your data in `~/.local/state/tokenoia` and your settings in `~/.config/tokenoia` stay.

## Development

Tokenoia runs on the system Python (3.13 or later; Ubuntu 26.04 ships 3.14) and PyGObject from `python3-gi`. There is no pip, no virtual environment and no third-party package. On Ubuntu 26.04, install:

```sh
sudo apt install python3 python3-gi gir1.2-glib-2.0 dbus make tzdata
```

Then, from the repository root:

```sh
make test               # unit tests
make test-integration   # integration tests, on a private D-Bus session bus (dbus-run-session)
```
