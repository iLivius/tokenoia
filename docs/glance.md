# At a glance

Tokenoia shows both providers' limits in the panel, on the desktop and in the tray. This page covers the KDE widget, its looks and themes, and the tray on KDE and GNOME.

## The widget (KDE Plasma 6)

`make install-user` installs the widget when Plasma 6 is there (see [Install](install.md)).

### In the panel

Right-click the panel, choose "Add Widgets…", then Tokenoia. The widget shows each provider's letter, C for Claude and X for Codex, and a small dial per window:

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

The service also has a tray item, with the same numbers. Its menu lists a row per window, your reset credits and the offers you haven't used, then "Refresh" and "Settings…".

### On KDE

The item sits in the tray, and a click opens its menu. It hides among the tray's extra items while a panel widget is in use.

### On GNOME

The label sits in the top bar, like `C 34% · X 22%`: each provider's letter and its fullest window. A single click opens the menu. This needs Ubuntu's AppIndicators extension; without it, Tokenoia sends one "No tray found" notification.

### Settings…

"Settings…" opens `~/.config/tokenoia/config.toml` in your default editor. Tokenoia makes the file from a commented template the first time. Restart Tokenoia to apply a change: `systemctl --user restart tokenoia`.

To choose when the tray item shows, set `show` under `[tray]` (see [Configuration](configuration.md)).
