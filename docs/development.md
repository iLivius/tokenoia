# Development

This page covers the tests, the docs and CI, and how Tokenoia fits together.

## Requirements

Tokenoia runs on the system Python (3.13 or later; Ubuntu 26.04 ships 3.14) and PyGObject from `python3-gi`, with the packages listed under [Install](install.md). There is no pip, no virtual environment and no third-party package.

## Tests

From the repository root:

```sh
make test               # unit tests
make test-integration   # integration tests, on a private D-Bus session bus (dbus-run-session); they run no other way
make test-qml           # the widget's QML tests, offscreen
```

`make test-qml` needs `sudo apt install qt6-declarative-dev-tools qml6-module-qttest qml6-module-qtquick qml6-module-qtquick-shapes`. Without them it prints that hint and skips; `make test-qml QML_STRICT=1`, as CI runs it, fails instead. `make test-integration` also runs the widget's bridge against a stand-in service on a private bus; that test needs the same packages and a Plasma 6 desktop's QML modules, and skips without them.

## Docs

The site is built with MkDocs and Material for MkDocs, from Ubuntu's packages: `sudo apt install mkdocs mkdocs-material`.

```sh
make docs               # serve the site at http://127.0.0.1:8000/tokenoia/ while you edit
make docs-check         # build it strictly, so a broken link or a missing page fails
make docs-images        # render the widget pictures from the sample view
```

Without MkDocs, `make docs-check` prints the hint and passes; with `DOCS_STRICT=1`, as in CI, it fails. `make docs-images` needs the Qt packages above.

Each push to `main` publishes the site to [ilivius.github.io/tokenoia](https://ilivius.github.io/tokenoia/), built the same way: strictly, with Ubuntu's MkDocs packages (`.github/workflows/docs.yml`).

## CI

GitHub Actions runs on every pull request, forks' included, and on every push to `main`, in an Ubuntu 26.04 container: a byte-compile check, the unit tests, the QML tests and the docs build (both strict), and the integration tests. `main` only takes a pull request whose `test` check passed; a branch pushed without a pull request runs nothing.

Dependabot looks at the workflows' actions once a month and opens one pull request for their new versions (`.github/dependabot.yml`). GitHub's secret scanning, which also stops a push that adds a key or a token, and CodeQL code scanning watch the repository; what they find goes to its Security tab.

## How it fits together

- **The service** (`src/tokenoia/service.py`) is always on: Python and GLib, no Qt. It owns all data and all contact with the providers.
- **The providers** read Claude through one headless Claude Code session, and Codex through `codex app-server`.
- **The store** is SQLite in `~/.local/state/tokenoia/tokenoia.db`: snapshots, events, offers, credits and the notification log.
- **The reset sentinel and the notifier** send the limit, reset and reminder notifications, keep quiet hours, and hand over between [two machines](two-machines.md).
- **The D-Bus API** is `io.github.tokenoia` at `/io/github/tokenoia`, interface `io.github.tokenoia.Service1`: `GetSnapshot`, `Refresh`, `SetWidgetActive` and the `SnapshotChanged` signal.
- **The state document** is the JSON that `GetSnapshot` returns. The service also writes it to `$XDG_RUNTIME_DIR/tokenoia/state.json`, which `tokenoia status` reads while the service is down.
- **The tray item** is a StatusNotifierItem with a dbusmenu, written with Gio.
- **The widget** is pure QML for Plasma 6. One bridge file talks to the service: it polls every 60 s and listens for `SnapshotChanged`, and falls back to `tokenoia status --json`.

The full design is in [the design notes](https://github.com/iLivius/tokenoia/blob/main/docs/design/2026-11-27-tokenoia-design.md), with each phase's specs and plans under [docs/superpowers](https://github.com/iLivius/tokenoia/tree/main/docs/superpowers).
