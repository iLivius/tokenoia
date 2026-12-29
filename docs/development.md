# Development

This page covers the tests, the docs, the package and CI, and how Tokenoia fits together.

## Requirements

Tokenoia runs on the system Python (3.13 or later; Ubuntu 26.04 ships 3.14) and PyGObject from `python3-gi`, with the packages listed under [From source](install.md#from-source). That section also says how to run your changes on your own desktop. The dashboard also needs PySide6, from its line under [Prerequisites](install.md#prerequisites), and its Qt tests need `python3-pyside6.qttest` as well. Everything comes from Ubuntu's packages: there is no pip and no virtual environment.

## Tests

From the repository root:

```sh
make test               # unit tests
make test-integration   # integration tests, on a private D-Bus session bus (dbus-run-session); they run no other way
make test-qml           # the widget's and the dashboard's QML tests, offscreen
```

`make test-qml` needs `sudo apt install qt6-declarative-dev-tools qml6-module-qttest qml6-module-qtquick qml6-module-qtquick-shapes`. Without them it prints that hint and skips; `make test-qml QML_STRICT=1`, as CI runs it, fails instead. `make test-integration` also runs the widget's bridge against a stand-in service on a private bus; that test needs the same packages and a Plasma 6 desktop's QML modules, and skips without them.

The GNOME Shell extension runs only inside GNOME Shell, so `make test` reads it rather than runs it. With `gjs`, which Ubuntu's GNOME desktop installs, it also checks that the code parses, and has it draw the dials, which need nothing of GNOME Shell's. Elsewhere, `sudo apt install gjs gir1.2-pango-1.0` adds what these tests need; without them, they skip.

The dashboard's window is tested with PySide6, offscreen: `make test` opens it with the sample data, and `make test-integration` runs it against the same stand-in service. Without PySide6 or the Qt Quick modules they need, these two tests skip; with `TOKENOIA_REQUIRE_QT=1`, as in CI, they fail instead.

To run one module, unit or integration:

```sh
PYTHONPATH=src python3 -m unittest tests.test_view -v
PYTHONPATH=src dbus-run-session -- env TOKENOIA_ITEST_BUS=1 python3 -m unittest itests.test_tray_dbus -v
```

## Docs

The site is built with MkDocs and Material for MkDocs, from Ubuntu's packages: `sudo apt install mkdocs mkdocs-material`.

```sh
make docs               # serve the site at http://127.0.0.1:8000/tokenoia/ while you edit
make docs-check         # build it strictly, so a broken link or a missing page fails
make docs-images        # render the widget pictures from the sample view
```

Without MkDocs, `make docs-check` prints the hint and passes; with `DOCS_STRICT=1`, as in CI, it fails. `make docs-images` needs the Qt packages above. It doesn't make `docs/assets/gnome.png` and `gnome-light.png`, which are screenshots of GNOME Shell with the same sample numbers.

A picture in the widget's colours comes twice: `NAME.png` for dark pages and `NAME-light.png` for light ones. A page has both, one under the other, each with a mark that the site and GitHub understand, so readers see the one that fits:

```md
![The panel readout](assets/panel.png#gh-dark-mode-only){ width="210" }
![The panel readout](assets/panel-light.png#gh-light-mode-only){ width="210" }
```

Each push to `main` publishes the site to [ilivius.github.io/tokenoia](https://ilivius.github.io/tokenoia/), built the same way: strictly, with Ubuntu's MkDocs packages (`.github/workflows/docs.yml`).

## The package

`debian/` makes the `.deb` package with Debian's usual tools, from the files that `make install` puts in place. To build it, from the repository root:

```sh
sudo apt build-dep ./                                    # what the build needs, once
dpkg-buildpackage --build=binary --no-sign --post-clean  # the package, in the folder above; it runs the unit tests too
```

The package never turns the service on, and an update restarts it only in accounts where it runs (`debian/tokenoia.postinst`). `make install` is for packages: it takes `PREFIX` and `DESTDIR`, and nothing uninstalls what it installs.

The version is written in `src/tokenoia/__init__.py`, and again in `pyproject.toml`, the `metadata.json` of the widget and of the GNOME Shell extension, and the top entry of `debian/changelog`. The unit tests fail when one of them differs.

## Releases

1. Change the version in the files above, and say in the new entry of `debian/changelog` what changes for users. Merge the pull request.
2. Tag the merge on `main`, and push only the tag:

    ```sh
    git switch main && git pull
    git tag -a v1.2.3 -m "Tokenoia v1.2.3"
    git push origin v1.2.3
    ```

3. GitHub waits until CI has passed on `main`, then makes a draft release: the package that CI built and tested, with the changelog's entry as its notes (`.github/workflows/release.yml`).
4. Read the draft on the [releases page](https://github.com/iLivius/tokenoia/releases), edit its notes and press "Publish release". Only people who can change the repository see the draft. Until it is published, the install page's download link gives the version before.
5. Upload the release to [the PPA](#the-ppa). Until then, everyone who installed Tokenoia from there keeps the version before.

If there is no draft after CI has passed, the run on the repository's Actions tab says why: the tag may be on another commit, or name another version than the package has. To tag again, first remove the tag with `git push --delete origin v1.2.3` and `git tag -d v1.2.3`. A draft that exists by then gets the new package; a published release keeps the one it has.

The package is attached as `tokenoia.deb`, without the version in the file's name. The install page downloads it through GitHub's link to the newest release, which only works while the file has the same name in each one. A release made on GitHub's site instead, with a new tag, gets the package a little later if it has none.

### The PPA

Ubuntu's Launchpad builds the package for [Tokenoia's PPA](https://launchpad.net/~ilivius/+archive/ubuntu/tokenoia) itself, from a signed source package. After a release:

```sh
make ppa-source    # the release's source package, from its tag, in a temporary folder
```

It ends with the command that uploads the package, which needs `sudo apt install dput`. The key that signs it is the one for the address in `debian/changelog`, and Launchpad has to know it. The version gets `~ubuntu26.04.1` at the end, so `apt` ranks it just below the same release from GitHub. Launchpad takes each version only once: `make ppa-source PPA_TRY=2` makes the next one for the same release.

Launchpad answers by mail whether it takes the upload, and builds the package at once or a little later. The PPA's page shows when it is ready.

## CI

GitHub Actions runs two jobs on every pull request, forks' included, and on every push to `main`, each in an Ubuntu 26.04 container:

- **`test`** runs a byte-compile check, the unit tests, the QML tests and the docs build (both strict), and the integration tests. `main` only takes a pull request whose `test` check passed.
- **`package`** builds the package from its source package, as Ubuntu's build servers do, and checks it with `lintian`. Then it installs, runs, updates, removes and purges it (`tools/check_deb.py`, which refuses to run on a computer in use). The run's page on GitHub keeps the package for 90 days, to download and try.

A branch pushed without a pull request runs nothing.

Dependabot looks at the workflows' actions once a month and opens one pull request for their new versions (`.github/dependabot.yml`). GitHub's secret scanning, which also stops a push that adds a key or a token, and CodeQL code scanning watch the repository; what they find goes to its Security tab.

## How it fits together

- **The service** (`src/tokenoia/service.py`) is always on: Python and GLib, no Qt. It owns all data and all contact with the providers.
- **The providers** read Claude through one headless Claude Code session, and Codex through `codex app-server`.
- **The store** is SQLite in `~/.local/state/tokenoia/tokenoia.db`: snapshots, events, offers, credits and the notification log.
- **The reset sentinel and the notifier** send the limit, reset and reminder notifications, keep quiet hours, and hand over between [two machines](two-machines.md).
- **The D-Bus API** is `io.github.tokenoia` at `/io/github/tokenoia`, interface `io.github.tokenoia.Service1`. The dashboard uses `GetSnapshot`, `Refresh` and `SnapshotChanged`, and has a name of its own, `io.github.tokenoia.Dashboard` at `/io/github/tokenoia/Dashboard`, with one method: `io.github.tokenoia.Dashboard1.Activate`, which takes an activation token. Documents travel as JSON text. `Service1` has these methods and signals:
    - `GetSnapshot` returns the state document.
    - `GetHistory` returns one window's usage history since a given time, oldest first.
    - `Refresh` asks for a read of one provider now; when it can't start one yet, it says how many seconds to wait.
    - `RequestRedeem` checks that a Codex reset credit can be redeemed, and starts an attempt. Redeeming is turned off for now, so it answers `io.github.tokenoia.Error.NotSupported`.
    - `ConfirmRedeem` redeems the credit of an attempt, then reads Codex again. It is turned off too.
    - `MarkOfferUsed` marks an offer used, and says whether there was such an offer.
    - `SetWidgetActive` lets a panel widget say that it shows the numbers, or that it stopped, so the tray item can step aside.
    - `GetTray` returns the tray document: the numbers of the panel widget's dials, and the tray item's label, menu rows and Refresh item.
    - `RefreshAll` asks for a read of both providers, as the menu's Refresh does.
    - `PrepareSettings` creates the settings file from its template when there is none, and returns its URI.
    - `SnapshotChanged`, a signal, carries the state document after a read, and when something else in it changes, such as an offer.
    - `EventRaised`, a signal, carries each event Tokenoia detects, such as a crossed threshold, a reset or a new reset credit.
    - `TrayChanged`, a signal, carries the tray document when it changes.
- **The state document** is the JSON that `GetSnapshot` returns. The service also writes it to `$XDG_RUNTIME_DIR/tokenoia/state.json`. While the service is down, `tokenoia status` and the dashboard build it from the store instead, since every logout and reboot empties the runtime folder. That copy is marked stale and dated by its newest reading (`src/tokenoia/saved_state.py`); `state.json` stands in only when the database is missing, can't be read or holds no reading or offer yet.
- **The tray item** is a StatusNotifierItem with a dbusmenu, written with Gio.
- **The GNOME Shell extension** (`gnome-extension/`) is a button in GNOME Shell's top bar, in JavaScript, which only shows what the service computes: it reads the tray document with `GetTray` and `TrayChanged`, and calls `RefreshAll` and `PrepareSettings` from its menu. While it runs, it owns `io.github.tokenoia.ShellExtension`, and the tray item steps aside, as it does for a panel widget. A click opens the dashboard through GNOME Shell, by its desktop entry. Its `panelView.js` draws the widget's panel view (`CompactView.qml`) with cairo, at the same sizes and in the same colours.
- **The widget** is pure QML for Plasma 6. One bridge file talks to the service: it polls every 60 s and listens for `SnapshotChanged`, and falls back to `tokenoia status --json`.
- **The dashboard** (`src/tokenoia/dashboard/`) is a Qt Quick window through PySide6, in a process of its own that exits when the window closes. It talks to the service with Gio, inside Qt's event loop, and draws with the widget's own QML parts, which `qml/shared/` links file by file (an install copies them as files).
- **Opening the dashboard:** one runs at a time, as the owner of its D-Bus name. A second `tokenoia dashboard`, the tray and the notifications call its `Activate` first, so the open window comes forward. Only when none runs does the service start one, in a scope of its own (`systemd-run --user --scope`, in `app.slice`), so a restart of the service doesn't close it.

The full design is in [the design notes](https://github.com/iLivius/tokenoia/blob/main/docs/design/2026-11-27-tokenoia-design.md), with each phase's specs and plans under [docs/superpowers](https://github.com/iLivius/tokenoia/tree/main/docs/superpowers).
