# At a glance

Tokenoia shows both providers' limits in the panel, on the desktop, in the tray and in its dashboard. This page covers the KDE widget, its looks and themes, the tray on KDE and GNOME, the dashboard, and the notifications.

## The widget (KDE Plasma 6)

The widget comes with Tokenoia's package (see [Install](install.md)). From source, `make install-user` installs it when Plasma 6 is there.

### In the panel

Right-click the panel, choose "Add Widgets…", then Tokenoia. The widget shows each provider's letter, C for Claude and X for Codex, and a small dial for each of its main windows (5-hour, weekly or monthly), plus any other window once it passes the first threshold. In the Bars look, each gets a short bar with its percentage.

![The panel readout: Claude's and Codex's letters, each with a small dial for the 5-hour and the weekly window](assets/panel.png#gh-dark-mode-only){ width="210" }
![The panel readout: Claude's and Codex's letters, each with a small dial for the 5-hour and the weekly window](assets/panel-light.png#gh-light-mode-only){ width="210" }

Click it to open the popup: a card per provider, with each window's use, reset time and countdown, then your reset credits and offers.

![The popup in the Cockpit look](assets/popup-cockpit.png#gh-dark-mode-only){ width="442" }
![The popup in the Cockpit look](assets/popup-cockpit-light.png#gh-light-mode-only){ width="442" }

### On the desktop

The same widget works on the desktop. Right-click the desktop, choose "Add Widgets…", then Tokenoia.

![The desktop widget in the Transparent theme at 60 %, with the wallpaper showing through](assets/desktop.png){ width="640" }

### Look, theme and transparency

- **Look:** Cockpit, with dials, or Bars.
- **Theme:** System, Light, Dark or Transparent.
- **Transparency:** a slider, from 0 to 90 % for the panel's popup and from 0 to 100 % on the desktop.

Change them from the widget's right-click menu, from its ⋮ menu, or under "Configure Tokenoia…".

![The popup in the Bars look](assets/popup-bars.png#gh-dark-mode-only){ width="442" }
![The popup in the Bars look](assets/popup-bars-light.png#gh-light-mode-only){ width="442" }

In the Transparent theme, a click on the panel widget opens Tokenoia's own frameless popup, so the slider truly sets how see-through it is; there is no blur behind it. System, Light and Dark use Plasma's popup. From 70 % up, the text on Tokenoia's own background, on the desktop and in that popup, gets a soft shadow, so it stays readable.

### The even-pace mark

A mark on each window shows how much of the window has passed. Past this mark, you'll run out before the reset. Hover it to see how much has passed; in the panel, Plasma shows the widget's own tooltip instead.

## The tray

The service also has a tray item, with the same numbers. Its menu starts with "Open dashboard", then lists a row for each window the panel shows, a line for your Codex reset credits and one per offer you haven't used, and ends with "Refresh" and "Settings…". When Tokenoia can't read Claude or Codex again yet, "Refresh" is greyed out and says how long to wait, like "Refresh in 2 min".

### On KDE

The item sits in the tray. A click opens its menu, and a middle click opens the [dashboard](#the-dashboard). It hides among the tray's extra items while a panel widget is in use.

### On GNOME

With Tokenoia's own GNOME Shell extension turned on (see [Install](install.md#the-gnome-shell-extension)), the top bar shows what the KDE widget shows [in the panel](#in-the-panel): each provider's letter, and a small dial for each of its main windows, plus any other window once it passes the first threshold. When Tokenoia can't read a provider, its dials turn grey and keep the last numbers; a `–` in their place means there are none to show. A click on the dials opens the [dashboard](#the-dashboard), or brings it to the front, and a right click opens the menu. A touch opens the menu too, and so do Space and Return when the top bar has the keyboard focus. Meanwhile the tray item steps aside, so the top bar shows Tokenoia once. While Tokenoia isn't running, a plain icon takes the dials' place.

![GNOME's top bar with a letter and two small dials each for Claude and Codex, and the dashboard open under them with the same numbers](assets/gnome.png#gh-dark-mode-only){ width="514" }
![GNOME's top bar with a letter and two small dials each for Claude and Codex, and the dashboard open under them with the same numbers](assets/gnome-light.png#gh-light-mode-only){ width="514" }

Without it, the top bar shows a label, like `C 34% · X 22%`: each provider's letter and the fullest of its windows in the menu. Here 34 % of Claude's fullest window is used, and 22 % of Codex's. A `–` in place of a number means there is no fresh number for that provider: Tokenoia is waiting for its first reading, or can't read it now. The label comes from Ubuntu's AppIndicators extension, which decides what a click does: a single click opens the menu, as it does for every app, and a double click or a middle click opens the dashboard, as "Open dashboard" does. Without either extension, Tokenoia sends one "No tray found" notification, and you open the dashboard from the app grid instead.

A provider you switch off isn't shown, in the dials or the label.

### Settings…

"Settings…" opens `~/.config/tokenoia/config.toml` in your default editor. Tokenoia makes the file from a commented template the first time. Restart Tokenoia to apply a change: `systemctl --user restart tokenoia`.

To choose when the tray item shows, set `show` under `[tray]` (see [Configuration](configuration.md)).

## The dashboard

The dashboard is a window with the same numbers and more room. It needs PySide6, which comes along with Tokenoia's package (see [Install](install.md#prerequisites)).

Open it with "Open dashboard" in the tray's menu, "Tokenoia" in the app grid or launcher, a click on a notification, or `tokenoia dashboard`. A middle click on the tray item opens it too, and on GNOME a click on the extension's dials, or a double click on the label. Only one runs at a time: opening it again shows the one that is open. Closing it ends it, and the service runs on.

### What it shows

- **A headline:** the one thing to know now, such as a limit you've reached or one you'll reach at this pace, with a line of detail under it.
- **A card per provider,** one under the other as in the widget's popup, or side by side in a wide window. Each main window, and any other once it passes the first threshold, gets a large dial, or a large bar in the Bars look, with the reset time and the countdown under it. The other windows, such as a single model's, get a thin bar each. The card ends with Claude's extra usage, or your Codex reset credits, then a warning for each window on a large dial that you'll run out of before its reset at this pace. In the Bars look a large bar has that warning under it instead, or "Lasts until the reset".
- **Your reset credits and offers,** with when each expires.

At the bottom, the dashboard says how old the data is. Opening it doesn't make Tokenoia read Claude or Codex: it shows what the service has, and each change as it comes. "Refresh" asks for a fresh read; when Tokenoia limits reads, the dashboard says when the next one can happen.

### While the service is stopped

The dashboard shows the data the service saved last, greyed, with its age, under "Tokenoia isn't running. Start it with: systemctl --user start tokenoia". Once the service starts again, it says "Tokenoia is starting…" until the service answers, then shows live data.

### Look, theme and transparency

The ⋮ button and a right click open the same menu: Look (Cockpit or Bars), Theme (System, Light, Dark or Transparent), "Transparency…", "Refresh", and "Configure Tokenoia…", which opens `config.toml` as the tray's "Settings…" does. The menu's last line is the version of Tokenoia that the dashboard runs.

"Transparency…" opens a slider from 0 to 90 %, and moving it switches to the Transparent theme. From 70 % up, the text gets a soft shadow. Nothing is blurred behind the dashboard, and its title bar stays opaque.

The look, the theme and the transparency apply at once, unlike the settings in `config.toml`. The dashboard keeps them in `~/.config/tokenoia/dashboard.json`; the widget keeps its own.

### Keys

- **Esc** closes an open menu or the slider, else the dashboard. **Ctrl+W** and **Ctrl+Q** close the dashboard.
- **F5** and **Ctrl+R** refresh.
- **Shift+F10** and the **Menu** key open the ⋮ menu.
- **Tab** moves between the buttons; **Space**, **Return** or **Enter** presses the one in focus.

## Notifications

The service sends a desktop notification:

- when a limit reaches 80 % or 95 % (your `thresholds`), and when you reach it;
- when a weekly limit resets, or a limit you had reached comes back;
- when a limit is reset early;
- when Codex grants a new reset credit, and once, the first time Tokenoia reads them, with the count of your unused Codex reset credits;
- 72 h, 24 h and 1 h before an offer you added or a Codex reset credit expires, the first two with a "Snooze 1 h" button that brings the reminder back an hour later;
- when Tokenoia can't read Claude or Codex: right away when you need to act, such as signing in again, otherwise only if the problem lasts;
- when GNOME has no tray to show the tray item, a minute or more after the service starts: "No tray found", once (see [Troubleshooting](troubleshooting.md#no-label-in-the-top-bar-on-gnome));
- when Tokenoia finds Claude Code copies older than 2.1.329, which can sign you out when several run at once: "Older Claude Code copies found";
- when an invalid `config.toml` stops the service at its start: "Tokenoia couldn't start", with what is wrong.

During [quiet hours](configuration.md#quiet-hours) they wait for the morning, all but the 1 h reminders and "Tokenoia couldn't start". With a shared folder, only one of [two machines](two-machines.md) sends them; the last three are about the machine itself, so each sends its own.

A click on a notification opens the [dashboard](#the-dashboard) while the service runs.
