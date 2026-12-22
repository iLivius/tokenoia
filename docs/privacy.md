# Privacy

This page says what Tokenoia reads, what it stores and where, and what it never touches.

## Your credentials

Tokenoia does nothing with them. It never opens `~/.claude/.credentials.json` or `~/.codex/auth.json`, never reads browser cookies, and makes no HTTP requests of its own. It has no telemetry. All the numbers come from the official programs, which use the sign-ins you already have.

## How each provider is read

- **Claude:** one headless Claude Code session (`claude -p … --safe-mode`), started in a folder of its own under `~/.local/state/tokenoia`, which saves no session and loads none of your plugins, MCP servers or hooks. If Claude Code would load them anyway, Tokenoia stops using it until the next Claude Code update. The session stays up to about an hour, and uses about 200 MB of memory.
- **Codex:** one `codex app-server`, the same program the Codex extension runs, asked only for the account, the rate limits and the reset credits. Like the extension's, it refreshes its own login when it has to.
- **`tokenoia login claude`** runs Claude Code's own `claude auth login` in your terminal; Tokenoia never sees what you type.

## What is stored

`~/.local/state/tokenoia/tokenoia.db` holds:

- the readings: each window's usage and reset time, and your plan's name, as Claude Code and Codex report it;
- whether Claude's extra usage is on, what you have spent on it and its monthly limit, and Codex's credits balance;
- events, such as a crossed threshold or a reset, and a notification log;
- your offers, and the reset credits' titles and expiry times.

Readings are kept for 90 days, and once they are a week old, only the last of each hour stays; each provider's latest reading always stays. Everything else, removed offers included, stays until you delete the database (see [Uninstall](install.md#uninstall)). An account appears there only as a hash of its id: its SHA-256 with a fixed prefix, not salted, cut to 16 hex digits.

The service also writes its current state, with the latest readings, offers and reset credits, to `$XDG_RUNTIME_DIR/tokenoia/state.json`, which only you can read. It holds no account, not even its hash, and goes at every logout and reboot, which empty that folder.

With a [shared folder](two-machines.md), `tokenoia-shared.json` in the folder you chose holds:

- your offers' titles and links;
- the keys of the reminders and notifications sent (a Codex reset credit's key includes the credit's id);
- snoozes;
- each machine's heartbeat, under a hashed machine id.

The keys of the notifications sent are kept for 30 days, and the rest stays, removed offers included. If you delete the file, each machine writes it again from its database.

## Redeeming reset credits

Redeeming a Codex reset credit is turned off until a later release adds a confirmation dialog.
