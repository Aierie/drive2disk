# Admin page reference

What the admin page at `https://drive2disk.example.workers.dev/admin` shows, and what each state means. The tasks
done on it are in the how-to guides: [add folders and spaces](../how-to/add-folders-and-spaces.md),
[give access](../how-to/give-access.md), [end access](../how-to/end-access.md),
[set up alerts](../how-to/set-up-alerts.md).

The page refreshes itself every 3 seconds. It keeps the admin token only in that browser tab.

## Folder cards

While a folder syncs, its card says which step it is on: "Checking the folder", "Listing files", "Copying from Drive",
"Reading file text" (with "N of M files, K to go" and the time left), then "Publishing".

- **Ready**: the first copy is done, the text of every file has been read, and the result has been published to the
  folder's own disk, which machines mount. Before that, a machine that connects gets an empty folder and is told
  "first sync not finished yet: empty for now".
- **Ready · updating**: ready, and a change in Drive is being copied now. Machines keep the last finished copy until
  the new one is published.
- **Needs attention**: the last sync failed. The card says why. "Google access expired or was removed: connect Google
  again" means the Google consent ended: press **Connect Google**.
- **Synced … ago** on the card, and **in sync with Drive as of &lt;time&gt;** in every search and status on a machine:
  every change made in Drive before that time is in the copy. The service reads Drive's change feed about once a
  minute for all folders, and copies only the folders a change touched.

The card also lists: who the folder is shared with, how many files, how many were **skipped** (open "Skipped files and
why": for example Google Forms, which Drive cannot export), whether everything is **indexed**, and how many files have
**no text**.

## Tokens and grants

What a reader token or grant carries:

| | Drive folder | Space, not ticked "can write" | Space, ticked "can write" |
|---|---|---|---|
| Read | yes | yes | yes |
| Write | never | no ("Read-only file system") | yes |

Rules worth knowing:

- **One token per person.** A token holds at most 25 machines. The 26th connect ends the oldest machine's access, and
  that machine is told "the token was used on too many machines".
- **Running the command again on the same machine** replaces that machine's earlier session. It does not use up
  another of the 25.
- **The token stays in the machine's shell history**, inside the pasted command. The program itself keeps no copy.
  An end date bounds how long a leaked history line is useful.
- **Removing a folder later** takes it from every token at once.

## Machines

Under **People & access**, each token or grant has one row: **Name** (and when it expires), **Can use** (with "(can
write)" next to writable spaces), **Machines**, **Last used**, and **Revoke**. Under it, one line per machine:

```text
Machine 2e901d56 (agent-sandbox) · connected 13/12/2026, 17:00:23 · seen 12 s ago · Reports, team-notes (can write: team-notes)    [End]
```

- `2e901d56` is the machine's **session**: `drive2disk status` on that machine prints the same 8 characters.
- `(agent-sandbox)` is the machine's host name, as it reported it.
- **seen** is when the machine's guard last asked the service about it. A healthy machine checks every 15 s.
- A machine whose 3 days ran out but which can still renew with its key shows "access ran out …, can renew until …".
  It is still listed so you can End it.

Revoked and expired tokens move to **Revoked and expired access (N) →**, kept for the record.
