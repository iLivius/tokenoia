# Install

This page covers what Tokenoia needs, how to install, update and remove it, and what to do when the service doesn't start.

## Prerequisites

- **Ubuntu 26.04 packages:** `sudo apt install git python3 python3-gi gir1.2-glib-2.0 dbus make tzdata`. Tokenoia runs on the system Python with PyGObject; there is nothing to install with pip.
- **Claude Code 2.1.329 or newer,** as the `claude` command or the Claude Code extension for VS Code (VS Code Insiders, VSCodium and Cursor work too). Tokenoia uses the newest copy it finds and won't start an older one.
- **Codex,** as the `codex` command or the copy inside OpenAI's Codex extension for VS Code, signed in with your ChatGPT account. Any version that reports usage limits works; Tokenoia says when it needs an update.
- **A Claude Code sign-in for the command line.** The service starts Claude Code outside your editor, so it needs a sign-in of its own. `tokenoia login claude`, run once after installing, runs Claude Code's own sign-in through the copy Tokenoia found, the one inside an editor extension included.

!!! warning "Older Claude Code copies"
    Older copies that are still installed can sign you out when several run at once, so Tokenoia warns about them. Update them, or remove the ones you don't use.

Tokenoia looks for `claude` and `codex` on PATH (the service's PATH is `~/.local/bin:/usr/local/bin:/usr/bin:/bin`), in the editors' extension folders, and for Claude Code also in its native install folder and in npm's global folders. To use another copy, set `binary` under `[claude]` or `[codex]` in the [configuration](configuration.md).

## Install

Tokenoia installs into your home folder and runs as a systemd user service. Clone the repository, then install from it:

```sh
git clone https://github.com/iLivius/tokenoia.git  # the code, in a tokenoia folder
cd tokenoia
make install-user                                  # the tokenoia command, the service unit and a desktop entry
tokenoia login claude                              # sign in to Claude Code, once
systemctl --user enable --now tokenoia.service     # start the service now, and at every login
tokenoia status                                    # a minute later: the limits
```

`make install-user` copies the package to `~/.local/lib/tokenoia` and puts the `tokenoia` command in `~/.local/bin`, which must be on your PATH (on Ubuntu, it is from the next login once the folder exists). The unit goes to `~/.config/systemd/user` and the desktop entry to `~/.local/share/applications`. When `kpackagetool6` exists (KDE Plasma 6), it also installs the Plasma widget; without it, the step is skipped with one line of output.

## Update

In your clone, run `git pull` and `make install-user` again, then `systemctl --user restart tokenoia.service`. The Plasma widget reloads at your next login: log out and back in.

## Uninstall

`make uninstall-user` stops and disables the service and removes what `make install-user` installed. Your data in `~/.local/state/tokenoia` and your settings in `~/.config/tokenoia` stay.

## If the service doesn't start

The service logs to the journal: `journalctl --user -u tokenoia`.

- **An invalid `config.toml`** stops the service at its start. `systemctl --user start` reports the failure, a notification and the journal name the file and the key, and systemd leaves the service stopped rather than restarting it. Fix the file, then run `systemctl --user restart tokenoia`.
- **Any other failure:** systemd restarts the service 30 seconds later. If it fails to start five times within ten minutes, systemd stops restarting it. Find the cause in the journal, fix it, then run `systemctl --user reset-failed tokenoia` and `systemctl --user start tokenoia`.

More fixes are in [Troubleshooting](troubleshooting.md).
