<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner.svg"><img src="docs/assets/banner-light.svg" alt="Tokenoia: Claude and Codex usage limits on the Linux desktop" width="100%"></picture></p>

<p align="center">
  <a href="https://github.com/iLivius/tokenoia/actions/workflows/ci.yml"><img src="https://github.com/iLivius/tokenoia/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://ilivius.github.io/tokenoia/"><img src="https://img.shields.io/badge/docs-ilivius.github.io%2Ftokenoia-4cc2ff?labelColor=16181d" alt="Documentation: ilivius.github.io/tokenoia"></a>
  <a href="https://github.com/iLivius/tokenoia/releases"><img src="https://img.shields.io/github/v/release/iLivius/tokenoia?label=release&color=4cc2ff&labelColor=16181d" alt="Latest release"></a>
  <img src="https://img.shields.io/badge/license-MIT-4cc2ff?labelColor=16181d" alt="License: MIT">
  <img src="https://img.shields.io/badge/KDE_Plasma-6-4cc2ff?labelColor=16181d" alt="KDE Plasma 6">
  <img src="https://img.shields.io/badge/GNOME-50-4cc2ff?labelColor=16181d" alt="GNOME 50">
</p>

Tokenoia shows how much of your Claude Code and Codex usage limits you've used, and when they reset, on the Linux desktop. It runs as an always-on user service and reads the limits through the official `claude` and `codex` programs, so you see a limit coming instead of running into it, and use a free reset before it expires.

## What you get

- **A KDE Plasma widget:** dials or bars for each provider's main windows in the panel, and every window in its popup and on the desktop.
- **Dials in GNOME's top bar,** the same as the widget's in the panel, from Tokenoia's own GNOME Shell extension. A click on them opens the dashboard.
- **A dashboard window** with the same numbers and more room, from GNOME's dials, the tray's menu, the app grid or `tokenoia dashboard`.
- **A tray readout** on KDE and GNOME, with the same numbers and a menu.
- **Notifications** at 80 % and 95 % of a limit, when you reach one, and when a weekly limit resets or a limit is reset early.
- **Reminders** 72 h, 24 h and 1 h before a Codex reset credit or an offer expires. Tokenoia finds the reset credits by itself; a free Claude reset or any other offer needs [`tokenoia offers add`](docs/use.md#offers).

| KDE Plasma: the widget's popup | GNOME: the dials, and the dashboard they open |
|:---:|:---:|
| <picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/popup-cockpit.png"><img src="docs/assets/popup-cockpit-light.png" alt="The popup in the Cockpit look: a dial per window for Claude and Codex, their reset times, and the reset credits and offers" width="407"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/gnome.png"><img src="docs/assets/gnome-light.png" alt="GNOME's top bar with a letter and two small dials each for Claude and Codex, and the dashboard open under them with the same numbers" width="334"></picture> |

## Quick start

On Ubuntu or Kubuntu 26.04, with Claude Code installed, and Codex if you use it ([what Tokenoia needs](docs/install.md#prerequisites)):

```sh
sudo add-apt-repository ppa:ilivius/tokenoia    # Tokenoia's own package source; press Enter to add it
sudo apt install tokenoia                       # Tokenoia, and what it needs from Ubuntu
tokenoia login claude                           # sign in to Claude Code, if it isn't yet
systemctl --user enable --now tokenoia.service  # start the service now, and at every login
tokenoia status                                 # a minute later: the limits (again if there's no data yet)
```

The first two lines add Tokenoia's [PPA](https://launchpad.net/~ilivius/+archive/ubuntu/tokenoia), a package source on Ubuntu's Launchpad, and install Tokenoia from it. New versions then come with your system's updates. If you'd rather not add a PPA, [download the package](docs/install.md#without-the-ppa) instead.

Coming from v0.1.0, or from any install from source? First run `make uninstall-user` in your clone, or the old copy runs instead of the package's ([more](docs/install.md#install-the-package)). To install from source instead, see [From source](docs/install.md#from-source).

No Codex? Switch it off: set `enabled = false` under `[codex]` in `~/.config/tokenoia/config.toml`, then run `systemctl --user restart tokenoia`. A new file needs only these two lines:

```toml
[codex]
enabled = false
```

A file that Tokenoia made, from the tray's "Settings…" or the dashboard's "Configure Tokenoia…", has the `[codex]` line already. There, remove the `#` from `# enabled = true` and change `true` to `false`; don't add a second `[codex]` line.

Then add the dials to your desktop:

- **KDE Plasma:** right-click the panel, choose "Add Widgets…", then Tokenoia.
- **GNOME:** log out and back in once, then run `gnome-extensions enable tokenoia@ilivius.github.io` ([more on the extension](docs/install.md#the-gnome-shell-extension)). Without it, the top bar shows a label with Tokenoia's menu, through Ubuntu's AppIndicators extension.

## Privacy

Tokenoia never reads, stores or sends your login tokens, makes no network requests of its own, and has no telemetry. Every number comes from the official programs, through the sign-ins you already have.

## Documentation

The documentation site is at [ilivius.github.io/tokenoia](https://ilivius.github.io/tokenoia/). Its main pages are also here:

- [Home](docs/index.md): what Tokenoia is, and why
- [Install](docs/install.md): prerequisites, the package, an install from source, updates, uninstalling, and a service that doesn't start
- [At a glance](docs/glance.md): the widget's looks and themes, GNOME's top bar, the tray and the dashboard
- [Configuration](docs/configuration.md): every setting in `config.toml`
- [Privacy](docs/privacy.md): what is read, what is stored, what is never touched
- [Troubleshooting](docs/troubleshooting.md): the usual problems, and their fixes

The site also has Use, Two machines and Development, and `make docs` serves it locally ([how](docs/development.md#docs)).

## Status

Tokenoia is in early development, for Ubuntu 26.04 (GNOME) and Kubuntu 26.04 (KDE Plasma). It is in daily use on KDE Plasma, and works on GNOME too, where it is newer. The [releases page](https://github.com/iLivius/tokenoia/releases) lists what each version brings. It is not affiliated with Anthropic or OpenAI. It is released under the [MIT License](LICENSE).
