# At a glance

Tokenoia shows both providers' limits in the panel, on the desktop and in the tray. This page covers the KDE widget, its looks and themes, the tray on KDE and GNOME, and the notifications.

## The widget (KDE Plasma 6)

`make install-user` installs the widget when Plasma 6 is there (see [Install](install.md)).

### In the panel

Right-click the panel, choose "Add Widgets…", then Tokenoia. The widget shows each provider's letter, C for Claude and X for Codex, and a small dial for each of its main windows (5-hour, weekly or monthly), plus any other window once it passes the first threshold. In the Bars look, each gets a short bar with its percentage.

![The panel readout: Claude's and Codex's letters, each with a small dial for the 5-hour and the weekly window](assets/panel.png){ width="210" }

Click it to open the popup: a card per provider, with each window's use, reset time and countdown, then your reset credits and offers.

![The popup in the Cockpit look](assets/popup-cockpit.png){ width="442" }

### On the desktop

The same widget works on the desktop. Right-click the desktop, choose "Add Widgets…", then Tokenoia.

![The desktop widget in the Transparent theme at 60 %, with the wallpaper showing through](assets/desktop.png){ width="640" }

### Look, theme and transparency

- **Look:** Cockpit, with dials, or Bars.
- **Theme:** System, Light, Dark or Transparent.
- **Transparency:** a slider, from 0 to 90 % for the panel's popup and from 0 to 100 % on the desktop.

Change them from the widget's right-click menu, from its ⋮ menu, or under "Configure Tokenoia…".

![The popup in the Bars look](assets/popup-bars.png){ width="442" }

In the Transparent theme, a click on the panel widget opens Tokenoia's own frameless popup, so the slider truly sets how see-through it is; there is no blur behind it. System, Light and Dark use Plasma's popup. From 70 % up, the text on Tokenoia's own background, on the desktop and in that popup, gets a soft shadow, so it stays readable.

### The even-pace mark

A mark on each window shows how much of the window has passed. Past this mark, you'll run out before the reset. Hover it to see how much has passed; in the panel, Plasma shows the widget's own tooltip instead.

## The tray

The service also has a tray item, with the same numbers. Its menu lists a row for each window the panel shows, a line for your Codex reset credits and one per offer you haven't used, then "Refresh" and "Settings…".

### On KDE

The item sits in the tray, and a click opens its menu. It hides among the tray's extra items while a panel widget is in use.

### On GNOME

The label sits in the top bar, like `C 34% · X 22%`: each provider's letter and its fullest window. A single click opens the menu. This needs Ubuntu's AppIndicators extension; without it, Tokenoia sends one "No tray found" notification. The GNOME tray hasn't been tried on a real GNOME desktop yet.

### Settings…

"Settings…" opens `~/.config/tokenoia/config.toml` in your default editor. Tokenoia makes the file from a commented template the first time. Restart Tokenoia to apply a change: `systemctl --user restart tokenoia`.

To choose when the tray item shows, set `show` under `[tray]` (see [Configuration](configuration.md)).

## Notifications

The service sends a desktop notification:

- when a limit reaches 80 % or 95 % (your `thresholds`), and when you reach it;
- when a weekly limit resets, or a limit you had reached comes back;
- when a limit is reset early;
- when Codex grants a new reset credit, and once, the first time Tokenoia reads them, with the count of your unused Codex reset credits;
- 72 h, 24 h and 1 h before an offer you added or a Codex reset credit expires;
- when Tokenoia can't read Claude or Codex: right away when you need to act, such as signing in again, otherwise only if the problem lasts.

During [quiet hours](configuration.md#quiet-hours) they wait for the morning, and with a shared folder only one of [two machines](two-machines.md) sends them.
