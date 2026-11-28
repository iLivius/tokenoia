# Tokenoia

Tokenoia shows how much of your Claude Code and Codex usage is left, and when it resets, on the Linux desktop. It runs as an always-on user service with a `tokenoia` command. It reads the 5-hour and weekly limits through the official `claude` and `codex` programs, and reminds you 72 h, 24 h and 1 h before a granted reset or reset credit expires. It never reads, stores, refreshes or sends your login tokens, and it has no telemetry.

Tokenoia is in early development. The supported targets are Ubuntu 26.04 (GNOME) and Kubuntu 26.04 (KDE Plasma). It is released under the MIT License.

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
