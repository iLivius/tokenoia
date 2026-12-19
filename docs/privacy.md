# Privacy

This page says what Tokenoia reads, what it stores and where, and what it never touches.

## Your credentials

Tokenoia does nothing with them. It never opens `~/.claude/.credentials.json` or `~/.codex/auth.json`, never reads browser cookies, and makes no HTTP requests of its own. It has no telemetry. All the numbers come from the official programs, which use the sign-ins you already have.

## How each provider is read

- **Claude:** one headless Claude Code session (`claude -p … --safe-mode`), started in a folder of its own under `~/.local/state/tokenoia`, which saves no session and loads none of your plugins, MCP servers or hooks. If Claude Code would load them anyway, Tokenoia stops using it until the next Claude Code update. The session stays up to about an hour, and uses about 200 MB of memory.
- **Codex:** one `codex app-server`, the same program the Codex extension runs, asked only for the account, the rate limits and the reset credits. Like the extension's, it refreshes its own login when it has to.
- **`tokenoia login claude`** runs Claude Code's own `claude auth login` in your terminal; Tokenoia never sees what you type.

## What is stored

Tokenoia stores usage numbers, events, offers, the reset credits' titles and expiry times, and a notification log, in `~/.local/state/tokenoia/tokenoia.db`. An account appears there only as a salted hash of its id.

With a [shared folder](two-machines.md), `tokenoia-shared.json` in the folder you chose holds:

- your offers' titles and links;
- the keys of the reminders and notifications sent (a Codex reset credit's key includes the credit's id);
- snoozes;
- each machine's heartbeat, under a hashed machine id.

## Redeeming reset credits

Redeeming a Codex reset credit is turned off until a later release adds a confirmation dialog.
