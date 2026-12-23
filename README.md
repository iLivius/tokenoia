<p align="center"><img src="docs/assets/banner.svg" alt="Tokenoia: Claude and Codex usage limits on the Linux desktop" width="100%"></p>

<p align="center">
  <a href="https://github.com/iLivius/tokenoia/actions/workflows/ci.yml"><img src="https://github.com/iLivius/tokenoia/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://ilivius.github.io/tokenoia/"><img src="https://img.shields.io/badge/docs-ilivius.github.io%2Ftokenoia-4cc2ff?labelColor=16181d" alt="Documentation: ilivius.github.io/tokenoia"></a>
  <img src="https://img.shields.io/badge/license-MIT-4cc2ff?labelColor=16181d" alt="License: MIT">
  <img src="https://img.shields.io/badge/KDE_Plasma-6-4cc2ff?labelColor=16181d" alt="KDE Plasma 6">
  <img src="https://img.shields.io/badge/GNOME-tray-4cc2ff?labelColor=16181d" alt="GNOME tray">
</p>

Tokenoia shows how much of your Claude Code and Codex usage limits you've used, and when they reset, on the Linux desktop. It runs as an always-on user service and reads the limits through the official `claude` and `codex` programs, so you see a limit coming instead of running into it, and use a free reset before it expires.

## What you get

- **A KDE Plasma widget:** dials or bars for each provider's main windows in the panel, and every window in its popup and on the desktop.
- **A tray readout** on KDE and GNOME, with the same numbers and a menu.
- **A dashboard window** with the same numbers and more room, from the tray's menu, the app grid or `tokenoia dashboard`.
- **Notifications** at 80 % and 95 % of a limit, when you reach one, and when a weekly limit resets or a limit is reset early.
- **Reminders** 72 h, 24 h and 1 h before a Codex reset credit or an offer expires. Tokenoia finds the reset credits by itself; a free Claude reset or any other offer needs [`tokenoia offers add`](docs/use.md#offers).

<p align="center"><img src="docs/assets/popup-cockpit.png" alt="The popup in the Cockpit look: a dial per window for Claude and Codex, their reset times, and the reset credits and offers" width="442"></p>

## Quick start

On Ubuntu or Kubuntu 26.04, with git, make and Claude Code installed, and Codex if you use it ([what Tokenoia needs](docs/install.md#prerequisites)):

```sh
git clone https://github.com/iLivius/tokenoia.git  # the code, in a tokenoia folder
cd tokenoia
make install-user                                  # the tokenoia command, the service unit and a desktop entry
~/.local/bin/tokenoia login claude                 # sign in to Claude Code, if it isn't yet
systemctl --user enable --now tokenoia.service     # start the service now, and at every login
~/.local/bin/tokenoia status                       # a minute later: the limits (again if there's no data yet)
```

No Codex? Switch it off: set `enabled = false` under `[codex]` in `~/.config/tokenoia/config.toml`, then run `systemctl --user restart tokenoia`. A new file needs only these two lines:

```toml
[codex]
enabled = false
```

A file that Tokenoia made, from the tray's "Settings…" or the dashboard's "Configure Tokenoia…", has the `[codex]` line already. There, remove the `#` from `# enabled = true` and change `true` to `false`; don't add a second `[codex]` line.

From your next login, `tokenoia` alone works too. On KDE, add the widget from the panel's "Add Widgets…". On GNOME, a label appears in the top bar, with Ubuntu's AppIndicators extension. Turn on [Tokenoia's own GNOME Shell extension](docs/install.md#the-gnome-shell-extension) to get the widget's dials there instead: a click on them opens the dashboard.

## Privacy

Tokenoia never reads, stores or sends your login tokens, makes no network requests of its own, and has no telemetry. Every number comes from the official programs, through the sign-ins you already have.

## Documentation

The documentation site is at [ilivius.github.io/tokenoia](https://ilivius.github.io/tokenoia/). Its main pages are also here:

- [Home](docs/index.md): what Tokenoia is, and why
- [Install](docs/install.md): prerequisites, checking that it works, updates, uninstalling, and a service that doesn't start
- [At a glance](docs/glance.md): the widget's looks and themes, and the tray on KDE and GNOME
- [Configuration](docs/configuration.md): every setting in `config.toml`
- [Privacy](docs/privacy.md): what is read, what is stored, what is never touched
- [Troubleshooting](docs/troubleshooting.md): the usual problems, and their fixes

The site also has Use, Two machines and Development, and `make docs` serves it locally ([how](docs/development.md#docs)).

## Status

Tokenoia is in early development, for Ubuntu 26.04 (GNOME) and Kubuntu 26.04 (KDE Plasma). It is in daily use on KDE Plasma, and works on GNOME too, where it is newer. It is not affiliated with Anthropic or OpenAI. It is released under the [MIT License](LICENSE).
