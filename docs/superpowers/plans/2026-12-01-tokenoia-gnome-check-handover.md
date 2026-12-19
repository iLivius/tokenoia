# Tokenoia: running the Phase 2 GNOME check with Claude Code (handover)

Date: 2026-12-01. For a Claude Code session, in VS Code or a terminal, on an **Ubuntu 26.04 GNOME** desktop, with the user at the machine. From the session that built Phase 2 on the user's Kubuntu machine.

## What this is

Tokenoia shows how much of the user's Claude Code and Codex usage is left, on the Linux desktop. It is a user service with a `tokenoia` command, notifications, and a tray item. Phase 2 is merged into `main` (https://github.com/iLivius/tokenoia/pull/1). It was checked by hand on KDE Plasma. The last step is the GNOME check, in `docs/superpowers/plans/2026-11-29-tokenoia-phase2-gnome-check.md` in the repository.

Your job has three parts:
- go through the check with the user;
- back up what they see with what you can read yourself;
- send one report back.

## Stop at once if

- `grep VERSION_ID /etc/os-release` doesn't say `26.04`. Tokenoia needs Python 3.13 or newer, which 22.04 (3.10) and 24.04 (3.12) don't have, and the check is for 26.04's GNOME.
- `echo "$XDG_CURRENT_DESKTOP"` doesn't contain `GNOME`.

Tell the user why, and stop.

## The user's rules

- **Changes:** ask before anything that changes the machine, and wait for a yes. That covers installing packages, `make install-user`, enabling the service, switching the extension, adding the test offer, and logging out.
- **sudo:** give the user the command to run in their own terminal. Never ask for or type a password.
- **Sign-ins:** `gh auth login`, `tokenoia login claude` and Codex's sign-in run in the user's own terminal or browser. Never handle a one-time code or a token.
- **Credentials:** never read the contents of `~/.claude/.credentials.json` or `~/.codex/auth.json`. Existence checks only.
- **Screenshots:** only with the user's OK. Read each one, then delete it.
- **The repository is read-only for you.** Make no commits, branches or pushes. The report goes back as one comment on the PR, posted only after the user has read and approved its text.
- **Privacy:** before anything leaves the machine, take out:
  - account names and email addresses;
  - offer titles other than "GNOME check";
  - home paths (write `~` instead).

## 0. Prepare

1. **Tools:** run `command -v git gh make python3`. Ask the user to install what's missing, together with Tokenoia's prerequisites:
   ```sh
   sudo apt install git gh python3 python3-gi gir1.2-glib-2.0 dbus make tzdata
   ```
2. **GitHub:** run `gh auth status`. The repository is public, so cloning needs no sign-in, but posting the report does: if gh isn't signed in, the user runs `gh auth login` (GitHub.com, HTTPS, a web browser).
3. **Clone:** run `gh repo clone iLivius/tokenoia ~/tokenoia`. If `~/tokenoia` is an earlier clone, update it instead: `git -C ~/tokenoia switch main && git -C ~/tokenoia pull`. Note `git -C ~/tokenoia log --oneline -1` for the report. Make `~/tokenoia-gnome-check` for your notes.
4. **Claude Code and Codex:** Tokenoia reads the limits through the official programs. Check what's there with `command -v claude codex` and `ls ~/.vscode/extensions | grep -i -E 'claude|openai'`.
   - Claude Code must be 2.1.329 or newer.
   - Codex must be signed in with the user's ChatGPT account.
   - If Codex isn't installed, write that in the report and carry on. Its parts of steps 2, 3, 5a and 7 become "no Codex".
5. **AppIndicators:** `gnome-extensions list --enabled | grep -i appindicator` should print `ubuntu-appindicators@ubuntu.com`. If it doesn't, the user switches it on in the Extensions app, then logs out and back in (see "Logging out" below).
6. **Tests,** from `~/tokenoia`, before installing anything. Note both totals for the report.
   - `make test`: all OK, 1 skipped.
   - `make test-integration`: OK. Its 7 widget-bridge tests skip without Plasma.

## 1 to 7. The check

Read the check list once. Then go through its steps in order with the user. For each step:
- tell the user what to do and what they should see;
- run the commands yourself where the step allows, asking first for changes;
- back up what the user sees with the readings below.

**The service:**
```sh
systemctl --user status tokenoia.service --no-pager
journalctl --user -u tokenoia --since "10 min ago" --no-pager
```

**The tray item.** Tokenoia owns `io.github.tokenoia` on the session bus. If a call below can't reach that name, use the bus name the first call lists.
- Is it registered with the extension?
  ```sh
  gdbus call --session --dest org.kde.StatusNotifierWatcher --object-path /StatusNotifierWatcher --method org.freedesktop.DBus.Properties.Get org.kde.StatusNotifierWatcher RegisteredStatusNotifierItems
  ```
- Its label and status (look at `XAyatanaLabel`, `Status` and `ToolTip`):
  ```sh
  gdbus call --session --dest io.github.tokenoia --object-path /StatusNotifierItem --method org.freedesktop.DBus.Properties.GetAll org.kde.StatusNotifierItem
  ```
- Its menu: the rows, then "Refresh", then "Settings…". The `--` matters: without it, gdbus reads `-1` as an option.
  ```sh
  gdbus call --session --dest io.github.tokenoia --object-path /MenuBar --method com.canonical.dbusmenu.GetLayout -- 0 -1 "@as []"
  ```

**Notifications** (steps 5 and 6). Tokenoia logs a notification only when sending it fails, so watch the bus instead. Before the step, start this in the background:
```sh
timeout 20m dbus-monitor --session "type='method_call',interface='org.freedesktop.Notifications',member='Notify'" > ~/tokenoia-gnome-check/notify.log
```
Read the log after the step: each `Notify` call shows the title and body Tokenoia sent.

**What's drawn on screen:** only the user can see the label in the top bar and the open menu. Ask them to describe it. With their OK, they can instead take a screenshot (Print Screen saves it in `~/Pictures/Screenshots`). Read it, then delete it.

**Logging out** (step 6, and step 0.5 if needed) ends this session, VS Code included.
- Before the user logs out, write where you are to `~/tokenoia-gnome-check/notes.md`: the step, what's done, what comes next, and the readings so far.
- After the login, the user starts a new Claude Code session and tells it to read this handover and the notes, then carry on.
- "No tray found" comes about a minute after the login. Ask the user to watch for it, since the new session may start too late to catch it on the bus.

## The report

Write `~/tokenoia-gnome-check/report.md` in this form:

```markdown
## GNOME check on Ubuntu 26.04

- Machine: Ubuntu <VERSION_ID>, <gnome-shell --version>, <$XDG_SESSION_TYPE>, AppIndicators <version from gnome-extensions info ubuntu-appindicators@ubuntu.com>, <a real machine, or a VM and which>
- Tested: main at <commit>
- Tests: make test <N OK, M skipped>; make test-integration <N OK, M skipped>
- Claude Code <version>; Codex <version, or "not installed">

Step 1: ok
Step 2: ...
Skipped: <step, and why>
```

- **A step that matched:** "Step N: ok" is enough.
- **A step that differed:** say what the user saw instead and what the readings showed. Add the journal lines from around that moment, after the privacy check. Describe screenshots in words; don't attach them.

Show the report to the user. With their OK, post it:
```sh
gh pr comment 1 --repo iLivius/tokenoia --body-file ~/tokenoia-gnome-check/report.md
```
Then ask the user to tell the session on their Kubuntu machine "GNOME report posted". That session reads the comment there; if the check passed, it takes the "hasn't been tried on GNOME" notes out of README.md, docs/index.md and docs/glance.md.

## Afterwards

Ask the user whether to keep Tokenoia on this machine.
- **To remove it:** `make -C ~/tokenoia uninstall-user` stops and disables the service. It keeps `~/.config/tokenoia` and `~/.local/state/tokenoia`, which the user can delete too.
- **Your notes:** delete `~/tokenoia-gnome-check` once the report is posted.
