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
- **It keeps failing:** systemd restarts it 30 seconds after a failure. Each further failure in the same session waits longer, up to 10 minutes; restarting it yourself, or logging in again, starts over at 30 seconds. Find the cause in the journal, fix it, then run `systemctl --user restart tokenoia`.
- **"Start request repeated too quickly":** systemd refuses a sixth start within ten seconds. Run `systemctl --user reset-failed tokenoia`, then start it again.

## `tokenoia` isn't found

`~/.local/bin` isn't on your PATH yet. On Ubuntu it is from the next login once the folder exists: log out and back in, or run `~/.local/bin/tokenoia` meanwhile.

## The widget says "Tokenoia isn't running"

The service is stopped. Start it with `systemctl --user start tokenoia`, and check the journal if it stops again.

## Signed out of Claude Code

Run `tokenoia login claude`. Older Claude Code copies that run at the same time can sign you out: Tokenoia warns about them, so update them, or remove the ones you don't use.

## No label in the top bar on GNOME

With Tokenoia's GNOME Shell extension on, dials take the label's place: if neither shows, see [The GNOME Shell extension doesn't load](#the-gnome-shell-extension-doesnt-load). Without it, the label needs Ubuntu's AppIndicators extension, `ubuntu-appindicators@ubuntu.com`. Check that it's on with:

```sh
gnome-extensions info ubuntu-appindicators@ubuntu.com
```

It should say `Enabled: Yes`. If not, turn it on with `gnome-extensions enable ubuntu-appindicators@ubuntu.com`, then log out and back in. The Extensions app does the same, but Ubuntu doesn't install it by default: `sudo apt install gnome-shell-extension-prefs` adds it. Without the extension, Tokenoia sends a "No tray found" notification a minute after the service starts, only once on each machine. Either way, "Tokenoia" in the app grid opens the [dashboard](glance.md#the-dashboard).

The label shows only while the service runs, and not when `show` under `[tray]` is `"never"`.

## The GNOME Shell extension doesn't load

If the top bar still shows a label such as `C 34% · X 22%`, and a click on it opens the menu, Tokenoia's GNOME Shell extension isn't running. Check it with:

```sh
gnome-extensions info tokenoia@ilivius.github.io
```

- **It says the extension doesn't exist,** as `gnome-extensions enable` does: GNOME Shell finds a new extension only at login, and hasn't looked since it was installed. Log out and back in, then turn it on. If it still doesn't exist, run `make install-user` again: without `gnome-shell` it skips the extension.
- **`Enabled: No`:** turn it on with `gnome-extensions enable tokenoia@ilivius.github.io`, and it starts at once. If it still says `Enabled: No`, GNOME Shell runs no extension that you install yourself, and `gsettings get org.gnome.shell disable-user-extensions` says `true`: see [The GNOME Shell extension](install.md#the-gnome-shell-extension).
- **`State: OUT OF DATE`:** the extension is made for another version of GNOME Shell than yours, which `gnome-shell --version` shows. Update Tokenoia.
- **`State: ERROR`:** GNOME Shell's log says why: `journalctl -b /usr/bin/gnome-shell | grep -i tokenoia`.

While the service is stopped, the extension shows a plain icon with no numbers, and its menu says "Tokenoia isn't running."

## The dashboard doesn't open

Run `tokenoia dashboard` in a terminal to see why. When the tray or a notification opens the dashboard, it runs in a systemd scope of its own, so the journal files its messages under that scope, not under the service: `journalctl --user -t tokenoia` shows them along with the service's.

If it says it needs PySide6, or names a Qt Quick module that isn't installed, install the dashboard's packages, then open it again:

```sh
sudo apt install python3-pyside6.qtquick qml6-module-qtquick-shapes qml6-module-qtquick-layouts qml6-module-qtquick-window qml6-module-qtquick-controls qt6-wayland
```

From the tray or the app grid, a notification says the same, at most once a minute. A PySide6 installed with pip, in your home folder or a virtual environment, doesn't count: the `tokenoia` command runs the system Python in isolated mode, which doesn't see it.

On GNOME, Qt draws the dashboard's title bar itself, and `qt6-wayland`, from the line above, gives it GNOME's look. If there is no title bar at all, check that `QT_WAYLAND_DISABLE_WINDOWDECORATION` isn't set, and run `tokenoia dashboard` in a terminal: Qt says "No decoration plugins available" or "Could not create decoration from factory" when it can't draw one.

## The widget didn't change after an update

Plasma reloads the widget at your next login: log out and back in.

## "Refresh possible in …"

Tokenoia limits reads: Claude at most every 2 minutes (every 15 with `helper_mode = "on-demand"`), Codex every 2 minutes, and Claude not at all while it has rate-limited the checks. The message says when the next read can happen; see [Use](use.md).
