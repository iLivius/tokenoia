# Use

The `tokenoia` command shows the limits, opens the dashboard, asks for a fresh read, signs you in to Claude Code, and keeps track of offers.

## Show the limits

```sh
tokenoia status            # each provider's windows, reset credits, offers and warnings
tokenoia status --json     # the same, for scripts
tokenoia dashboard         # the limits in a window
```

When the service is stopped, `tokenoia status` and the dashboard show the data it saved last, also after a reboot, with any offer you added or changed since. `tokenoia dashboard` needs PySide6 (see [Install](install.md#prerequisites)); when the [dashboard](glance.md#the-dashboard) is open already, it shows that one.

## Read now

```sh
tokenoia refresh [claude|codex]
```

`tokenoia refresh` reads Claude at most once every 2 minutes, or every 15 minutes with `helper_mode = "on-demand"`, and not at all while Claude has rate-limited the checks: Tokenoia waits for the time Claude named. Codex can be refreshed every 2 minutes.

## Sign in to Claude Code

```sh
tokenoia login claude
```

Use it to sign in again, for example after signing out. When Claude Code is signed in already, it says so instead of signing in again; `tokenoia login claude --force` signs in again, for example with another account. After a sign-in that works, or when Claude Code was signed in already, it asks the running service to read Claude at once.

## Offers

Claude's free resets and similar offers have no official list, so you add them yourself, and Tokenoia reminds you before they expire:

```sh
tokenoia offers add --provider claude --title "Free full reset" --expires 2027-01-31T22:00Z --link https://clau.de/reset
tokenoia offers list          # the offers not used yet, with their IDs
tokenoia offers used ID       # mark one used
tokenoia offers remove ID     # remove one
```

`--expires` takes a date and time with its zone: `Z` for UTC, as above, or an offset such as `2027-01-31T23:00+01:00`.

## How often Tokenoia reads

Claude is read every 10 minutes. Codex is read every minute while you use it, otherwise every 5 minutes. A [secondary machine](two-machines.md) reads Claude every 30 minutes and Codex every 5.

When a window resets between two reads, Tokenoia says "window ended" and keeps showing the last reading until the next read.

When a read fails, Tokenoia reads again 2 minutes later (15 for Claude with `helper_mode = "on-demand"`) before it shows anything, since most failures are one-offs. If that read fails too, the provider's last readings stay on screen, greyed, with the time they're from, and Tokenoia tries again less and less often, at most an hour apart. Problems a second read can't fix, such as an expired sign-in, show at once.
