# Tokenoia Phase 2: the GNOME check

This is the last step of Phase 2. Run it on the Ubuntu 26.04 GNOME machine. It takes about 20 minutes, most of it waiting for a notification. The design is in `docs/design/2026-11-27-tokenoia-design.md` (7.7.2).

**What to send back if a step differs from "You should see":**
- a short description of what you saw instead;
- a screenshot of the top bar, or of the open menu;
- the output of `journalctl --user -u tokenoia --since "10 min ago"`. Read it for anything private before you send it (offer titles, paths, account names).

**Before you start:**
- The prerequisites in the README are met: `sudo apt install python3 python3-gi gir1.2-glib-2.0 dbus make tzdata`, and Claude Code and Codex installed and signed in.
- Ubuntu AppIndicators is on. Check with `gnome-extensions list --enabled | grep -i appindicator`. You should see `ubuntu-appindicators@ubuntu.com`. If not, switch it on in the Extensions app, then log out and back in.
- You have the repository checked out on this machine, at the branch to test.

## 1. Install and start

From the repository root:

```sh
make install-user
tokenoia login claude                            # only if Claude Code isn't signed in for the command line yet
systemctl --user enable --now tokenoia.service
```

**You should see:**
- `make install-user` ends without an error. It prints "Plasma widget skipped: kpackagetool6 not found", which is right on GNOME.
- `systemctl --user status tokenoia.service` shows `active (running)`.
- If `tokenoia` is not found, `~/.local/bin` is not on your PATH yet. Log out and back in, or run `~/.local/bin/tokenoia`.

## 2. The label in the top bar

Wait up to a minute after the start.

**You should see:** a label in the top bar like `C 34% · X 22%`, with a small icon beside it. `C` is Claude and `X` is Codex. Each number is that provider's fullest window shown at a glance: its main windows (5h, weekly, monthly), and any other window that has reached the lower threshold (80 % by default). A provider that reports no main window shows its fullest window instead. A provider that has not been read yet shows `C –` for a moment.

## 3. The menu, Settings and Refresh

Click the label once.

**You should see, in this order:**
- one row per window shown at a glance, like "Claude 5h 34% · resets 14:05";
- a line like "Codex: 2 resets, next expires in 3 d", if Codex reports reset credits;
- one line per offer you added and have not used;
- "Refresh";
- "Settings…" last.

There is no "Open dashboard" yet: it comes in Phase 3.

Click "Settings…".

**You should see:** your text editor opens `~/.config/tokenoia/config.toml`. The first time, Tokenoia writes it from a commented template. Close the editor without changing anything.

Click the label again, then "Refresh", and wait up to a minute.

**You should see:** the menu closes, and the numbers update within a minute. Tokenoia limits reads: Claude at most every 2 minutes (every 15 with `helper_mode = "on-demand"`), Codex every 2 minutes. While Claude has rate-limited the checks, Tokenoia waits for the time Claude named, and Refresh does nothing for Claude. A Refresh inside those gaps changes nothing. If the numbers are the same, wait 2 minutes and try once more before you report it.

## 4. Double click

Double-click the label.

**You should see:** nothing happens in Phase 2. No window opens and no error notification appears. (A single click opens the menu, so a double click may open and close it.)

## 5. The notifications

**a. The Codex credits heads-up.** Tokenoia sums up your unused Codex reset credits once, the first time it reads them on a machine. If this machine has never run Tokenoia before, you should see "N unused Codex reset credits" (or "1 unused Codex reset credit") within a few minutes of step 1, with the time the next one expires. If Tokenoia ran here before, or Codex has no credits, there is nothing to see: write "skipped, already run here" or "no credits" in your answer.

**b. An offer reminder.** Add an offer that expires in about 55 minutes:

```sh
tokenoia offers add --provider claude --title "GNOME check" --expires "$(date -u -d '+55 min' +%Y-%m-%dT%H:%MZ)"
```

**You should see:**
- the command prints `Added offer` and an id;
- within a minute, a notification "Claude offer expires in 54 min" (the number may be 55 or 54), with the body "GNOME check expires …" and the time. It is the urgent kind, so it may stay on screen until you close it. If you are in quiet hours (`quiet_hours` in `~/.config/tokenoia/config.toml`), an urgent reminder still shows at once;
- the offer's line in the tray menu: "Claude: GNOME check, expires in …".

Then remove the test offer, using the id the add command printed:

```sh
tokenoia offers remove ID
```

**You should see:** `Removed offer ID`, and the line leaves the menu within a minute.

## 6. No tray found

This step checks what happens without the tray. It shows its notification only once per machine, ever, so if you saw "No tray found" on this machine before, write that in your answer and skip to step 7.

1. Switch the extension off: `gnome-extensions disable ubuntu-appindicators@ubuntu.com`. The label leaves the top bar.
2. Restart the session: log out and back in.
3. Wait 90 seconds after the login.

**You should see:** one notification "No tray found", saying that Tokenoia can't show its tray item and to switch on Ubuntu AppIndicators in the Extensions app. It comes about a minute after the service starts. If you set `quiet_hours` in `~/.config/tokenoia/config.toml` and the login falls inside them, the notification waits until they end.

4. Log out and back in once more, and wait 3 minutes.

**You should see:** no "No tray found" notification this time.

5. Switch the extension back on: `gnome-extensions enable ubuntu-appindicators@ubuntu.com`, then log out and back in. The label returns.

## 7. `tokenoia status` matches the label

```sh
tokenoia status
```

**You should see:** each provider's windows with their percentages, and the reset credits and offers. For each provider, the label's number is the highest percentage among the windows shown at a glance, which are exactly the rows in the tray menu (step 3). Compare the label with the highest of those rows, rounded to the whole number. They agree, to within a read that came in between. Do not compare with every window in `tokenoia status`: a window that is not shown at a glance (below 80 %, and not a main one) can be higher than the label. For a second check, `tokenoia status --json` has a `view` key, and in `view.providers[].meters[]` the windows with `"glance": true` are the ones the label draws from.

## What to send back

Send one message with, for every step that differed, its number, what you saw, and the three items listed at the top. For a step that matched, "step N: ok" is enough. Also say which steps you skipped, and why.
