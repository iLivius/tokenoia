# Install

This page covers what Tokenoia needs, how to install, check, update and remove it, how to turn on its GNOME Shell extension, and what to do when the service doesn't start.

## Prerequisites

- **Ubuntu 26.04 packages:** `sudo apt install git python3 python3-gi gir1.2-glib-2.0 dbus make tzdata`. Tokenoia runs on the system Python with PyGObject; there is nothing to install with pip.
- **For the dashboard** (on GNOME without a tray, it is the way in): `sudo apt install python3-pyside6.qtquick qml6-module-qtquick-shapes qml6-module-qtquick-layouts qml6-module-qtquick-window qml6-module-qtquick-controls qt6-wayland`. Only Ubuntu's PySide6 works: the `tokenoia` command runs the system Python in isolated mode, which doesn't see a PySide6 installed with pip in your home folder or a virtual environment. Everything else works without these packages.
- **Claude Code 2.1.329 or newer,** as the `claude` command or the Claude Code extension for VS Code (VS Code Insiders, VSCodium and Cursor work too). Tokenoia uses the newest copy it finds and won't start an older one.
- **Codex, if you use it,** as the `codex` command or the copy inside OpenAI's Codex extension for VS Code, signed in with your ChatGPT account. Any version that reports usage limits works; Tokenoia says when it needs an update. Without Codex, switch it off in the [configuration](configuration.md#switching-a-provider-off), or Tokenoia says it can't read Codex usage.
- **A Claude Code sign-in for the command line.** The service starts Claude Code outside your editor, so it needs a sign-in of its own. `tokenoia login claude`, run once after installing, runs Claude Code's own sign-in through the copy Tokenoia found, the one inside an editor extension included.

!!! warning "Older Claude Code copies"
    Older copies that are still installed can sign you out when several run at once, so Tokenoia warns about them. Update them, or remove the ones you don't use.

Tokenoia looks for `claude` and `codex` on PATH, in the editors' extension folders and in npm's global folders (nvm's included). On PATH, it takes the first copy only. The service uses your session's PATH. If `~/.local/bin` is missing from it, the service puts that folder first. It adds `/usr/local/bin`, `/usr/bin` and `/bin` at the end, when they are missing. If there's no `claude` on PATH, Tokenoia also looks in Claude Code's native install folder. To use another copy, set `binary` under `[claude]` or `[codex]` in the [configuration](configuration.md).

## Install

Tokenoia installs into your home folder and runs as a systemd user service. Clone the repository, then install from it:

```sh
git clone https://github.com/iLivius/tokenoia.git  # the code, in a tokenoia folder
cd tokenoia
make install-user                                  # the tokenoia command, the service unit and a desktop entry
~/.local/bin/tokenoia login claude                 # sign in to Claude Code, if it isn't yet
systemctl --user enable --now tokenoia.service     # start the service now, and at every login
~/.local/bin/tokenoia status                       # a minute later: the limits (again if there's no data yet)
```

`make install-user` copies the package to `~/.local/lib/tokenoia` and puts the `tokenoia` command in `~/.local/bin`. Ubuntu puts that folder on your PATH from the next login once it exists, so until then the commands above name it in full, and `make install-user` says so when it isn't on PATH yet. The unit goes to `~/.config/systemd/user` and the desktop entry to `~/.local/share/applications`, so "Tokenoia" shows in the app grid (on KDE, in the application launcher) and opens the dashboard. When `kpackagetool6` exists (KDE Plasma 6), it also installs the Plasma widget; without it, the step is skipped with one line of output. When `gnome-shell` exists, it installs Tokenoia's GNOME Shell extension in `~/.local/share/gnome-shell/extensions`, and says how to turn it on; without it, that step is skipped the same way.

## The GNOME Shell extension

On GNOME, the extension shows the KDE widget's dials in the top bar, and a click on them opens the dashboard (see [At a glance](glance.md#on-gnome)). `make install-user` installs it but doesn't turn it on. GNOME Shell finds a new extension only at login, so log out and back in once after the first install. Then turn it on, and it starts at once:

```sh
gnome-extensions enable tokenoia@ilivius.github.io
```

Before that login, `gnome-extensions enable` answers that the extension does not exist.

GNOME Shell can be set to run only the extensions that come with the system, such as Ubuntu's own, and none that you install yourself. `make install-user` says so when it is. To allow yours, run this; it takes effect at once:

```sh
gsettings set org.gnome.shell disable-user-extensions false
```

The extension is made for GNOME Shell 50, the version in Ubuntu 26.04. GNOME Shell doesn't run an extension made for another version, so a newer GNOME Shell needs a newer Tokenoia. To turn the extension off, run `gnome-extensions disable tokenoia@ilivius.github.io`: the tray item's label comes back at once.

## Check that it works

`systemctl --user status tokenoia` should say `active (running)`. A minute after the service starts, `~/.local/bin/tokenoia status` shows the limits. Before the first reading it says `Claude: no data yet`, and the same for Codex, so run it again a little later. If it says that Tokenoia isn't running, see [If the service doesn't start](#if-the-service-doesnt-start).

## Update

In your clone, run `git pull` and `make install-user` again, then `systemctl --user restart tokenoia.service`. Close an open dashboard and open it again: until then it runs the old version. The Plasma widget and the GNOME Shell extension reload at your next login: log out and back in.

## Uninstall

To stop the service without uninstalling, run `systemctl --user disable --now tokenoia.service`: it stops now and no longer starts at login. `systemctl --user enable --now tokenoia.service` starts it again.

`make uninstall-user` stops and disables the service and removes what `make install-user` installed. It turns the GNOME Shell extension off before it removes it, so its dials go at once. Your data in `~/.local/state/tokenoia` and your settings in `~/.config/tokenoia` stay. So does the dashboard's cache in `~/.cache/tokenoia`, which Qt makes the first time the dashboard opens. To remove them too, run `rm -rf ~/.local/state/tokenoia ~/.config/tokenoia ~/.cache/tokenoia` after uninstalling. The service's `state.json`, in `$XDG_RUNTIME_DIR/tokenoia`, goes at your next logout.

## If the service doesn't start

The service logs to the journal: `journalctl --user -u tokenoia`.

- **An invalid `config.toml`** stops the service at its start. `systemctl --user start` reports the failure, a notification and the journal name the file and the key, and systemd leaves the service stopped rather than restarting it. Fix the file, then run `systemctl --user restart tokenoia`.
- **Any other failure:** systemd restarts the service 30 seconds later. Each further failure in the same session waits longer, up to 10 minutes; restarting the service yourself, or logging in again, starts over at 30 seconds. Find the cause in the journal, fix it, then run `systemctl --user restart tokenoia`. If systemd answers that the start request was repeated too quickly, run `systemctl --user reset-failed tokenoia` first.

More fixes are in [Troubleshooting](troubleshooting.md).
