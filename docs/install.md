# Install

This page covers what Tokenoia needs, how to install, check, update and remove its package, how to turn on its GNOME Shell extension, how to install [from source](#from-source) instead, and what to do when the service doesn't start.

## Prerequisites

- **Ubuntu or Kubuntu 26.04.** What Tokenoia needs from Ubuntu comes along with its package; [from source](#from-source), you install it yourself. There is nothing to install with pip.
- **Claude Code 2.1.329 or newer,** as the `claude` command or the Claude Code extension for VS Code (VS Code Insiders, VSCodium and Cursor work too). Tokenoia uses the newest copy it finds and won't start an older one.
- **Codex, if you use it,** as the `codex` command or the copy inside OpenAI's Codex extension for VS Code, signed in with your ChatGPT account. Any version that reports usage limits works; Tokenoia says when it needs an update. Without Codex, switch it off in the [configuration](configuration.md#switching-a-provider-off), or Tokenoia says it can't read Codex usage.
- **A Claude Code sign-in for the command line.** The service starts Claude Code outside your editor, so it needs a sign-in of its own. `tokenoia login claude`, run once after installing, runs Claude Code's own sign-in through the copy Tokenoia found, the one inside an editor extension included.
- **PySide6 for the dashboard,** which on GNOME without a tray is the way in. It comes along with the package too, unless your apt is set to leave out recommended packages. Then, and from source, install it with `sudo apt install python3-pyside6.qtquick qml6-module-qtquick-shapes qml6-module-qtquick-layouts qml6-module-qtquick-window qml6-module-qtquick-controls qt6-wayland`. Only Ubuntu's PySide6 works: the `tokenoia` command runs the system Python in isolated mode, which doesn't see a PySide6 installed with pip in your home folder or a virtual environment. Everything else works without these packages.

!!! warning "Older Claude Code copies"
    Older copies that are still installed can sign you out when several run at once, so Tokenoia warns about them. Update them, or remove the ones you don't use.

Tokenoia looks for `claude` and `codex` on PATH, in the editors' extension folders and in npm's global folders (nvm's included). On PATH, it takes the first copy only. The service uses your session's PATH. If `~/.local/bin` is missing from it, the service puts that folder first. It adds `/usr/local/bin`, `/usr/bin` and `/bin` at the end, when they are missing. If there's no `claude` on PATH, Tokenoia also looks in Claude Code's native install folder. To use another copy, set `binary` under `[claude]` or `[codex]` in the [configuration](configuration.md).

## Install the package

!!! note "Coming from v0.1.0, or from any install from source?"
    Remove that copy first: run `make uninstall-user` in your clone, the `tokenoia` folder that `git clone` made, then go on in a new terminal. Otherwise the copy in your home folder runs instead of the package's, and the package's updates change nothing. Your settings and history stay.

In a terminal:

```sh
sudo add-apt-repository ppa:ilivius/tokenoia    # Tokenoia's own package source; press Enter to add it
sudo apt install tokenoia                       # Tokenoia, and what it needs from Ubuntu
tokenoia login claude                           # sign in to Claude Code, if it isn't yet
systemctl --user enable --now tokenoia.service  # start the service now, and at every login
tokenoia status                                 # a minute later: the limits (again if there's no data yet)
```

The first line adds Tokenoia's [PPA](https://launchpad.net/~ilivius/+archive/ubuntu/tokenoia), a package source of its own. It shows what it adds, and waits until you press Enter. Ubuntu's Launchpad builds the packages there from Tokenoia's source code, but Ubuntu doesn't check them. New versions then come with [your system's updates](#update). To install without the PPA, see [below](#without-the-ppa).

The package holds the `tokenoia` command, the service, the widget for KDE Plasma 6, the extension for GNOME Shell 50, and the dashboard, which is "Tokenoia" in the app grid (on KDE, in the application launcher). It installs them for every account on the computer, but turns nothing on: each account that wants Tokenoia signs in and starts the service for itself, with the last three commands.

Then add the dials to your desktop:

- **KDE Plasma:** right-click the panel, choose "Add Widgets…", then Tokenoia.
- **GNOME:** turn on [the GNOME Shell extension](#the-gnome-shell-extension).

### Without the PPA

If you'd rather not add a package source, run these two lines in place of the first two above:

```sh
wget -O /tmp/tokenoia.deb https://github.com/iLivius/tokenoia/releases/latest/download/tokenoia.deb &&
  sudo apt install /tmp/tokenoia.deb
```

They download the newest release's package into `/tmp`, which a restart empties, and install it. Your system's updates don't include Tokenoia then. To update it, run both lines again. To download the package with your browser, or to get one particular version, go to the [releases page](https://github.com/iLivius/tokenoia/releases).

If you install the package from your home folder, `apt` ends with the notice "Download is performed unsandboxed as root", because its own user can't read the file there. The package is installed all the same.

You can switch to the PPA at any time, with the first two lines above. `apt` keeps the version you have until the PPA brings a newer one.

## The GNOME Shell extension

On GNOME, the extension shows the KDE widget's dials in the top bar, and a click on them opens the dashboard (see [At a glance](glance.md#on-gnome)). It is installed with everything else, but not turned on. GNOME Shell finds a new extension only at login, so log out and back in once after the first install. Then turn it on, and it starts at once:

```sh
gnome-extensions enable tokenoia@ilivius.github.io
```

Before that login, `gnome-extensions enable` answers that the extension does not exist.

GNOME Shell can be set to run only its session's own extensions, such as Ubuntu's dock, and none that you turn on yourself: `gsettings get org.gnome.shell disable-user-extensions` then says `true`. To allow yours, run this; it takes effect at once:

```sh
gsettings set org.gnome.shell disable-user-extensions false
```

The extension is made for GNOME Shell 50, the version in Ubuntu 26.04. GNOME Shell doesn't run an extension made for another version, so a newer GNOME Shell needs a newer Tokenoia. To turn the extension off, run `gnome-extensions disable tokenoia@ilivius.github.io`: the tray item's label comes back at once.

## Check that it works

`systemctl --user status tokenoia` should say `active (running)`. A minute after the service starts, `tokenoia status` shows the limits. Before the first reading it says `Claude: no data yet`, and the same for Codex, so run it again a little later. If it says that Tokenoia isn't running, see [If the service doesn't start](#if-the-service-doesnt-start).

## Update

With the PPA, new versions come with your system's updates: in the Software Updater on Ubuntu, and in Discover on Kubuntu. To get one right away, run this in a terminal:

```sh
sudo apt update && sudo apt install tokenoia
```

If you installed Tokenoia [without the PPA](#without-the-ppa), run the two lines there again instead.

If you have the newest version already, `apt` says so and changes nothing. `tokenoia --version` prints the version you have. An update restarts the service in every account where it runs.

Close an open dashboard and open it again: until then it runs the old version. The Plasma widget and the GNOME Shell extension reload at your next login: log out and back in. To see which version the widget has, right-click it, choose "Configure Tokenoia…", then "About".

## Uninstall

To stop the service without uninstalling, run `systemctl --user disable --now tokenoia.service`: it stops now and no longer starts at login. `systemctl --user enable --now tokenoia.service` starts it again.

To remove the package, first take the dials off your desktop. On KDE Plasma, remove the widget from the panel and the desktop. On GNOME, run `gnome-extensions disable tokenoia@ilivius.github.io`, or the extension's icon stays until you log out. Then:

```sh
systemctl --user disable --now tokenoia.service        # in each account that uses Tokenoia
sudo apt remove tokenoia                               # once, for the whole computer
sudo add-apt-repository --remove ppa:ilivius/tokenoia  # the PPA too, if you added it
```

Your data in `~/.local/state/tokenoia` and your settings in `~/.config/tokenoia` stay. So does the dashboard's cache in `~/.cache/tokenoia`, which Qt makes the first time the dashboard opens. To remove them too, run `rm -rf ~/.local/state/tokenoia ~/.config/tokenoia ~/.cache/tokenoia` after uninstalling. The service's `state.json`, in `$XDG_RUNTIME_DIR/tokenoia`, goes at your next logout.

## From source

To run the newest code, or to change it, install from a clone of the repository instead. This installs Tokenoia into your home folder, for your account alone. Use this or the package, not both: the copy in your home folder runs instead of the package's.

Install Ubuntu's packages first: `sudo apt install git python3 python3-gi gir1.2-glib-2.0 dbus make tzdata`, and the dashboard's, under [Prerequisites](#prerequisites). Then:

```sh
git clone https://github.com/iLivius/tokenoia.git  # the code, in a tokenoia folder
cd tokenoia
make install-user                                  # the tokenoia command, the service unit and a desktop entry
~/.local/bin/tokenoia login claude                 # sign in to Claude Code, if it isn't yet
systemctl --user enable --now tokenoia.service     # start the service now, and at every login
~/.local/bin/tokenoia status                       # a minute later: the limits (again if there's no data yet)
```

`make install-user` copies the code to `~/.local/lib/tokenoia` and puts the `tokenoia` command in `~/.local/bin`. Ubuntu puts that folder on your PATH from the next login once it exists, so until then the commands above name it in full, and `make install-user` says so when it isn't on PATH yet. The unit goes to `~/.config/systemd/user` and the desktop entry to `~/.local/share/applications`. When `kpackagetool6` exists (KDE Plasma 6), it also installs the Plasma widget; without it, the step is skipped with one line of output. When `gnome-shell` exists, it installs Tokenoia's GNOME Shell extension in `~/.local/share/gnome-shell/extensions`, and says how to turn it on; without it, that step is skipped the same way.

- **To update,** run `git pull` and `make install-user` again in your clone, then `systemctl --user restart tokenoia.service`. As [with the package](#update), open the dashboard again, and log out and back in for the widget and the extension.
- **To uninstall,** run `make uninstall-user` in your clone. It stops and disables the service and removes what `make install-user` installed. It turns the GNOME Shell extension off before it removes it, so its dials go at once. What stays is the same as [with the package](#uninstall).

## If the service doesn't start

The service logs to the journal: `journalctl --user -u tokenoia`.

- **An invalid `config.toml`** stops the service at its start. `systemctl --user start` reports the failure, a notification and the journal name the file and the key, and systemd leaves the service stopped rather than restarting it. Fix the file, then run `systemctl --user restart tokenoia`.
- **Any other failure:** systemd restarts the service 30 seconds later. Each further failure in the same session waits longer, up to 10 minutes; restarting the service yourself, or logging in again, starts over at 30 seconds. Find the cause in the journal, fix it, then run `systemctl --user restart tokenoia`. If systemd answers that the start request was repeated too quickly, run `systemctl --user reset-failed tokenoia` first.

More fixes are in [Troubleshooting](troubleshooting.md).
