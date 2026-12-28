# Tokenoia

![Tokenoia: Claude and Codex usage limits on the Linux desktop](assets/banner.svg#gh-dark-mode-only)
![Tokenoia: Claude and Codex usage limits on the Linux desktop](assets/banner-light.svg#gh-light-mode-only)

Tokenoia shows how much of your Claude Code and Codex usage limits you've used, and when they reset, on the Linux desktop. Running into a limit halfway through a task, or letting a free reset expire unused, costs you work; Tokenoia keeps both in view. It runs as an always-on user service, reads the 5-hour and weekly limits through the official `claude` and `codex` programs, and puts them in KDE's panel, GNOME's top bar and the tray. It notifies you at 80 % and 95 % of a limit, when you reach one, and when a weekly limit resets or a limit is reset early, and it reminds you 72 h, 24 h and 1 h before a Codex reset credit or an offer expires. It finds the reset credits by itself; you add a free Claude reset or any other offer with [`tokenoia offers add`](use.md#offers). It never touches your login tokens and has no telemetry.

On KDE Plasma, a click on the panel widget opens its popup:

![The popup in the Cockpit look: a dial per window for Claude and Codex, their reset times, and the reset credits and offers](assets/popup-cockpit.png#gh-dark-mode-only){ width="442" }
![The popup in the Cockpit look: a dial per window for Claude and Codex, their reset times, and the reset credits and offers](assets/popup-cockpit-light.png#gh-light-mode-only){ width="442" }

On GNOME, the same dials sit in the top bar, and a click on them opens the dashboard:

![GNOME's top bar with a letter and two small dials each for Claude and Codex, and the dashboard open under them with the same numbers](assets/gnome.png#gh-dark-mode-only){ width="514" }
![GNOME's top bar with a letter and two small dials each for Claude and Codex, and the dashboard open under them with the same numbers](assets/gnome-light.png#gh-light-mode-only){ width="514" }

Tokenoia is in early development, for Ubuntu 26.04 (GNOME) and Kubuntu 26.04 (KDE Plasma). It is in daily use on KDE Plasma, and works on GNOME too, where it is newer. It is released under the MIT License and is not affiliated with Anthropic or OpenAI.

## Where to next

- [Install](install.md): what Tokenoia needs, its package, and the five commands that set it up.
- [At a glance](glance.md): the panel widget, the desktop widget, GNOME's top bar, the tray and the dashboard.
- [Privacy](privacy.md): what Tokenoia reads, what it stores, and what it never touches.
