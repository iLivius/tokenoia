# Two machines

Tokenoia can run on two machines with the same accounts. Every Claude check draws on one rate-limited budget, and the same alert on two screens is noise, so give one machine a lighter part:

1. On one machine, set `role = "secondary"`. It checks Claude every 30 minutes instead of 10, and Codex every 5 minutes. Both machines still show live numbers.
2. Optionally, point both machines at a folder you already sync (Syncthing, Nextcloud, Dropbox and the like) with `shared_folder = "~/Sync/tokenoia"`. Tokenoia keeps `tokenoia-shared.json` there: your offers and their used marks, snoozes, and which notifications went out. Then only the primary notifies, and the secondary takes over when the primary has been silent for 15 minutes; a muted primary counts as silent. Tokenoia itself makes no network request; the syncing is your tool's.
3. Without a shared folder, both machines notify. To keep one quiet, set `mute_notifications = true` there.

!!! note "Switch a provider off on the secondary"
    With a shared folder, switch a provider off on the secondary rather than on the primary: the primary notifies for both machines, so a primary with Codex switched off would leave Codex without notifications.

The shared file's contents are listed under [Privacy](privacy.md).
