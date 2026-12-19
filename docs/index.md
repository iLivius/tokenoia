# Tokenoia

![Tokenoia: Claude and Codex usage limits on the Linux desktop](assets/banner.svg)

Tokenoia shows how much of your Claude Code and Codex usage is left, and when it resets, on the Linux desktop. Running into a limit halfway through a task, or letting a free reset expire unused, costs you work; Tokenoia keeps both in view. It runs as an always-on user service, reads the 5-hour and weekly limits through the official `claude` and `codex` programs, and puts them in your panel and tray. It notifies you at 80 % and 95 % of a limit, when you reach one, and when a weekly limit resets or a limit is reset early, and it reminds you 72 h, 24 h and 1 h before a granted reset or a Codex reset credit expires. It never touches your login tokens and has no telemetry.

![The popup in the Cockpit look: a dial per window for Claude and Codex, their reset times, and the reset credits and offers](assets/popup-cockpit.png){ width="442" }

Tokenoia is in early development, for Ubuntu 26.04 (GNOME) and Kubuntu 26.04 (KDE Plasma). It is in daily use on KDE Plasma but hasn't been tried on GNOME yet. It is released under the MIT License and is not affiliated with Anthropic or OpenAI.

## Where to next

- [Install](install.md): what Tokenoia needs, and four commands.
- [At a glance](glance.md): the panel widget, the desktop widget and the tray.
- [Privacy](privacy.md): what Tokenoia reads, what it stores, and what it never touches.
