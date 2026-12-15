# Troubleshooting

For anyone who sees a message from drive2disk and wants to know what it means. Every message below is quoted from the
code; `…` stands for a part that changes (a name, a time, a reason).

First, on the machine, run:

```text
drive2disk status
```

It asks the service and says what is wrong and what to do. Its lines are explained in
[the status and search output reference](../reference/status-and-search-output.md#drive2disk-status-output).

Contents:

1. [Running the one command](#running-the-one-command)
2. [Pairing](#pairing)
3. [Tokens and codes refused](#tokens-and-codes-refused)
4. [Access ended](#access-ended)
5. [Renewing](#renewing)
6. [Folders not mounted or not readable](#folders-not-mounted-or-not-readable)
7. [Search results you cannot trust yet](#search-results-you-cannot-trust-yet)
8. [Shared spaces](#shared-spaces)
9. [`/me`, the MCP tools and the admin page](#me-the-mcp-tools-and-the-admin-page)

---

## Running the one command

| Message | What it means and what to do |
|---|---|
| `Mounting needs root. Run the command as root (or with sudo).` | Run it as root, or as a user who may use `sudo`. |
| `Install python3 curl, then run the command again.` | The machine has no `apt-get`, `dnf` or `apk`. Install them yourself. |
| `This machine has no FUSE device (/dev/fuse), so the folders cannot be mounted here. …` | Use a machine or container with FUSE. For Docker: `--device /dev/fuse --cap-add SYS_ADMIN`. |
| `Could not mount the folders on this machine: native: …; s3: … If this machine blocks outbound connections, allow HTTPS to the service and to *.archil.com, then run the command again.` | Both ways to mount failed; the reasons are listed. Open HTTPS to the service and to `*.archil.com`. |
| `native: Archil's mount servers are not reachable from here (TCP 8100)` (inside the message above) | Normal in many sandboxes. The program then tries rclone; this line matters only if that failed too. |
| `s3: rclone or FUSE tools could not be installed` | Install `rclone` and `fuse3` yourself, then run the command again. |
| `Could not reach the service (…). Check this machine's internet access, then run the command again.` | No answer from the service. Check the network and proxy settings. |
| `The service is being updated. Run the command again in five minutes; nothing on this machine was changed.` | A deploy is under way. Wait and run it again. |
| `No token was given. Copy the whole command from the admin page.` | Part of the command is missing. Copy all of it. |
| `This token has no folders. Ask the admin for a token with the folders you need.` | The token exists but all its folders were removed. |
| `An earlier version of this command is still mounted or running here. Undo it first, as root, then run the command again:` followed by commands | Run the listed commands (they unmount and stop the old version), then the one command. |
| `NOT mounted: … The background check that tells you when access to a writable space ends could not be started, so the space was not mounted. Run the command again; if this repeats, ask the admin.` | A writable space is mounted only while the guard watches it. Run the command again. |
| `Note: … is mounted with Archil's own client, which keeps files' owners: on this machine only root can save there. Install rclone and FUSE 3 (fusermount3), then run the command again, to save as yourself.` | rclone was not available, so you cannot save into that space as yourself. Do what it says. |
| `This filesystem has no ACLs (…), so other users of this machine can reach the folders mounted in … if they know their names. …` | Root's folder could not be closed to other users. See [Known limits](../explanation/security-model.md#known-limits). |
| `Files an earlier mount had not confirmed as uploaded were NOT uploaded now; they are in …. Compare before copying any back.` | A previous mount of a space left unconfirmed files. Check them against the space. |
| `drive2disk: … is not owned by user …: this program puts links there and will not.` | Your home belongs to someone else. Run as the home's owner. |
| `drive2disk: … can be written by other users: this program puts links there and will not.` | Make your home writable by you only (`chmod go-w ~`). |
| `drive2disk: DRIVE2DISK_… cannot be chosen through sudo …` | Unset that variable; these settings are for root itself (tests). |

---

## Pairing

| Message | What it means and what to do |
|---|---|
| `No drive2disk token reached the service, so this machine asks to be paired.` then `Pairing ID: …` | Expected with no token. Open the `/me?pair=…` link it prints, sign in, check the machine, and approve. An agent can hand you the link but cannot approve. The machine connects by itself once you do (at a terminal the command waits; elsewhere it ends with exit 3 and a waiter stays behind). |
| `This machine is waiting for pairing … to be approved, and connects by itself once it is.` (exit 3) | The command was run again while the waiter waits. Approve the pairing; nothing else to do. |
| `Another run of this command is connecting this machine right now: ...` (exit 3) | Another run on this machine is connecting it (or the waiter is, just after the approval). Wait a few seconds; `drive2disk status` shows the folders once it is done. |
| `Pairing … expired before it was approved. Run the command again on this machine for a new pairing ID.` (in `pairing.log`) | The waiter heard from the service that the pairing expired, and stopped. Run the command again and approve the new ID. |
| `Pairing … was not approved in time. Run the command again on this machine for a new pairing ID.` (in `pairing.log`, or at the terminal) | The 10 minutes passed. Run the command again and approve the new ID. |
| `Pairing … expired before it was approved.` | It waited more than 10 minutes. The run shows a new ID: approve that one. |
| `Pairing … was approved, but this machine did not finish connecting within 15 minutes.` | Approve the new ID it shows, then run the command again sooner. |
| `5 machines on this network are already waiting to be paired.` | Approve their IDs, or wait 10 minutes for them to expire. |
| `Too many machines are waiting to be paired right now.` | Try again in a few minutes. |
| `This machine's access was approved for one session, which its key does not renew.` | A session approved for once has ended. Approve the new pairing ID it shows. |
| `You ended this machine's access on your drive2disk page.` / `The admin ended this machine's access.` then `Pairing ID: …` (exit 3) | A machine shared with you by email was ended. If you want it back, approve the new ID. |
| `… A person must approve a new pairing in their browser: run the one command again on this machine.` | The guard tried to renew a session approved for once; only a person can pair. Run the command yourself and approve the new ID in your browser. |

When approving (MCP tool or `/me`):

| Message | What to do |
|---|---|
| `That is not a pairing ID (it looks like K7QX-2M4P).` | Copy the ID exactly as the machine printed it. |
| `No machine is waiting with pairing ID ….` | Check the ID, or run the command on the machine again for a new one. |
| `Pairing … was already approved.` | Run the command on the machine to finish connecting. |
| `Pairing … expired (pairings wait 10 minutes).` | Run the command on the machine again for a new ID. |
| `Not among this grant's folders: …. Choose from: ….` | Use folder titles from the `status` tool. |
| `More than one set of folders is shared with this account.` | Name the grant (the tool's `grant` argument, or the right section of `/me`). |
| `No folders are shared with this account.` | Ask the admin to make a grant for the email you signed in with. |

---

## Tokens and codes refused

| Message | What to do |
|---|---|
| `No token was sent. Check that you pasted the whole command. …` | Part of the command is missing, or a proxy dropped the header. |
| `This token is not recognised. Check that you pasted the whole command. If it still fails, ask the admin for a new reader token.` | A typo, or a token that no longer exists. If it was the admin token, it has been replaced. |
| `This reader token ("…") was revoked by the admin on …. Ask the admin for a new reader token; this one cannot be turned back on.` | Ask for a new one. |
| `This reader token ("…") ended on …. Ask the admin for a new reader token.` | Its end date has passed. |
| `This environment token ("…") came from a grant the admin revoked.` / `… came from a grant that ended on ….` | The grant behind it is over. Ask the admin. |
| `This one-time code was already used to connect a machine. If that was this machine and the command stopped before it finished, run sudo drive2disk reconnect here. Otherwise ask for a new code.` | A code works once. On the same machine the run usually recovers by itself: `This code was already used here; renewing with this machine's own keys instead.` |
| `This one-time code expired (codes last 15 minutes). Ask for a new code and run its command within the time.` | Get a new one at `/me`. |
| `A one-time code only connects a machine.` | Codes work only in the one command. |
| `The admin token has been replaced. Copy the new admin command from the admin page and run it here.` | For machines connected with the admin token. |

---

## Access ended

`drive2disk status` and `search` print `ACCESS ENDED: …` and exit 4. The reason says what happened:

| Reason | What to do |
|---|---|
| `the admin ended this machine's access (the token itself may still work). If you should still have access, run the one command from the admin page again.` | Ask the admin first if you do not know why. |
| `the person this machine was approved for ended its access on their drive2disk page. …` | Someone pressed End at `/me`. Run the one command again and approve the new pairing. |
| `the token was used on too many machines, so this machine's access ended. Run the one command again to reconnect.` | A token holds 25 machines; the 26th connect ended this oldest one. Running the command here ends another. Ask for a token per person. |
| `a newer run on this machine replaced this session. Run the one command again to reconnect.` | Usually harmless: the command ran twice. |
| `this machine gave this session back. Run the one command again to reconnect.` | The program released it during a later run. |
| `this machine's access was renewed from another place. If that was not you, tell the admin: this machine's key may have been copied.` | Someone used a copy of this machine's key. Tell the admin; the guard reports it to the service once. |
| `a copy of this machine's key was used elsewhere, so this machine's access was ended. Tell the admin.` | As above: the service ended every session of this machine. |
| `This reader token ("…") was revoked …` / `… ended on …` | The token itself is over. |

What you will see on the machine: read-only folders fail with "Permission denied" or "Input/output error"; a writable
space is replaced by a file that starts `Your access to the shared space` (also appended to
`~/drive/ACCESS-ENDED.txt`). See [Shared spaces](#shared-spaces). If `drive2disk status` says access is still active, the error is something else: one
"Input/output error" right after a save to a space was seen once on 15 Dec and the next try worked (`results/factcheck-qa.md`).

---

## Renewing

| Message | What it means and what to do |
|---|---|
| `~/drive/RENEW-SOON.txt` (`This machine's access to the folders here is renewed every 3 days. It runs out at ….`) | Less than 12 hours left. If you write to a space here, save your work, then run `sudo drive2disk reconnect`. Otherwise the machine renews by itself. |
| `EXPIRED: this machine's access ran out (it is renewed every 3 days). Run sudo drive2disk reconnect.` | Do that. |
| `EXPIRED: this machine was approved for one session, which has ended. Run the one command again and approve the new pairing ID.` | Pair again. |
| `Renewing needs root: run sudo drive2disk reconnect.` (exit 2) | Add `sudo`. |
| `This machine was set up by an earlier version. Run the one command from the admin page again.` | Do that once; later renewals then work by key. |
| `Renewing by key did not work: This machine's access expired too long ago to be renewed by its key. …` | More than 30 days since its session started. Run the one command again (a token, a pairing or a code). |
| `Renewing by key did not work: This machine's access was ended (the admin ended it / the person it was approved for ended it on their drive2disk page / it was ended, by the admin or by a newer run of the command), so its key no longer renews it. …` | Do what the message's second sentence says: run the command from the admin page again (reader token), or run the one command and approve the new pairing (shared by email). Ask the admin if you do not know why. |
| `Renewing by key did not work: This machine's access was renewed elsewhere with a copy of its key, so it has been ended everywhere. …` | Tell the admin; then run the one command again. |
| `Renewing by key did not work: This machine was connected for one session by an agent's approval, so its key does not renew it. …` | Pair again. |
| `Renewing by key did not work: This machine's key is not recognised. …` | Run the one command again. |
| `An earlier request from this machine was still being answered. Run sudo drive2disk reconnect again in a minute.` | Wait a minute and run it again. |
| `The service could not renew this machine's access now: …` followed by `This machine keeps its access and tries again by itself every hour (drive2disk status shows it); or run sudo drive2disk reconnect yourself later.` | A passing problem. Nothing is mounted until it works; `drive2disk status` shows `Renewal: the last one failed (…)`. |
| `Renewal: … (automatic renewal: off for now: the guard that renews is not running; run sudo drive2disk status to start it)` | Run `sudo drive2disk status`. |

---

## Folders not mounted or not readable

| Message | What it means and what to do |
|---|---|
| `…: NOT MOUNTED on this machine (it restarted, or the program serving it stopped). Nothing is lost.` | The mount is gone. The rest of the line says whether the guard mounts it again. `sudo drive2disk reconnect` does it now. See [after a restart](connect-a-machine.md#after-a-restart-or-a-crashed-mount). |
| `… Run sudo drive2disk reconnect to mount it again (the guard that would is not running).` | Usual after a reboot: nothing restarts the guard. Run it. |
| `… The guard tries again at … (its last N attempts did not mount it); sudo drive2disk reconnect does it now.` | Mounting again failed; it waits up to 5 minutes between tries. Run `sudo drive2disk reconnect` to see the error. |
| `… It is not mounted again by itself: a space you write to is still mounted here, and mounting again would interrupt saving there; save your work, then run sudo drive2disk reconnect.` | Do that. |
| `Nothing to mount again (the folders are mounted, or a space you write to is in use).` (in `guard.log`) | The guard's run found nothing to do. |
| `…: cannot be read (Permission denied). Run the one command from the admin page again to remount.` | Usually access ended; `drive2disk status` says why. |
| `The folders cannot be read (…) although the token is still valid. Run the one command from the admin page again to remount them.` | The service says access is on, but the mount fails. Run the command again. |
| `The folders cannot be read (…). Could not reach the service to check access (…). Check this machine's network, then run the one command again.` | Neither the mount nor the service answers. Check the network. |
| `…: removed by the admin, no longer available.` | The folder was taken off your token or deleted. |
| `No longer granted (removed by the admin): ….` | As above, listed at the top of `status`. |
| `Nothing is mounted on this machine. Run the one command from the admin page again.` | No folder is mounted; the reason may follow. |
| `No folders are set up on this machine. Run the one command from the admin page first.` (exit 1) | This home was never connected. |
| `This machine is being connected right now (a run started at … UTC); try again in a few seconds.` (exit 3) | The one command, or the guard's own run, is working. Wait. |
| `This machine's key is missing. Run the one command from the admin page again.` | The view key in root's folder is gone. |

---

## Search results you cannot trust yet

| Message | What it means and what to do |
|---|---|
| `ABSENCE NOT ESTABLISHED: nothing found, but … was not completely synced. Exit code 3.` | No match proves nothing yet. Wait until `drive2disk status` says `state: ready` and `INDEXING: up to date`, then search again. |
| `ABSENCE NOT ESTABLISHED: the matches above are real, but … were not completely synced and may hold more. Exit code 3.` | The matches are real; there may be more. |
| `ABSENCE NOT ESTABLISHED: nothing found, but … is not mounted on this machine. Run sudo drive2disk reconnect, then search again. Exit code 3.` | Do that. |
| `This folder's search failed (exit N): nothing here was established.` | The folder's search program crashed; the error is printed above. Try again; if it repeats, tell the admin. |
| `First sync not finished yet: nothing to search here.` | The admin just added the folder. |
| `WARNING: THE LAST SYNC FAILED: …` | Changes in Drive after the time shown are missing. Tell the admin (often: Google must be connected again). |
| `WARNING: not confirmed in sync with Drive for … (expected every … s): the sync service may have stopped` | Tell the admin. |
| `WARNING: auto-sync is off …` | The copy is not kept current. |
| `NEEDS REINDEXING: …` | Some files' text is not final yet; search cannot see what they say now. |
| `Nothing was searched: nothing is mounted on this machine. Run drive2disk status to see why.` (exit 4) | Do that. |
| `No match is not proof of absence for scans, recordings or files with no text. …` | Search saw the folder fully, but some files have little or no text. List them with `python3 drive2disk.py ls --method ocr,mixed,none` in the folder. |

---

## Shared spaces

| What you see | What it means and what to do |
|---|---|
| "Read-only file system" when saving | Your token may not write this space (or it is a Drive folder). `drive2disk status` says `read-only for this token`. |
| A file where the space's link was, starting `Your access to the shared space "…" on this machine ended: …` | The guard took the space away; the reason is in the file. Files saved since then may not have reached the space. |
| `Files whose upload had not been confirmed were copied to …` (in that file) | Look in `~/drive-unsaved/`. Some may have reached the space after all: compare before copying any back. |
| `…: unmounted on this machine because access ended: … Files saved there since then may not have reached the space.` (status) | As above. |
| `Guard for writable spaces: NOT running: if your access ends, you will not be told here. …` | Run `sudo drive2disk status` to start it. |
| A file someone else added is not listed yet | Listings may lag a little. A note was read on another machine 10.1 s after it was written in the demo. |

---

## `/me`, the MCP tools and the admin page

| Message | What it means and what to do |
|---|---|
| `Sign-in failed` / `Cloudflare Access did not complete the sign-in (HTTP …).` | Start again at `/me`. If it repeats, the admin should check the Access app. |
| `Signed out: reload the page to sign in again.` | The 8-hour `/me` sign-in ended. Reload. |
| `Open this page from the service itself.` | The request did not come from the `/me` page. Use the page. |
| "method not allowed" after **Sign out** | A known fault: sign-out works, but the page it sends you to does not exist. Close the tab. |
| `No such environment token of yours.` | Reload the page. |
| `Signed in as …. No folders are shared with this account. …` (MCP tools) | Ask the admin for a grant for that email. |
| `That is not the admin token.` / `Paste the admin token to open this page.` (admin page) | Paste the current admin token. If it was lost, make a new one (see [Deploy](deploy.md#2-make-the-admin-token)). |
| `Drive folders are read-only.` (admin page or API) | Only spaces can be given with write access. |
| `Type the space's name to delete it.` | Type the space's exact name to confirm. |
| Folder card says **Needs attention**: `Google access expired or was removed: connect Google again` | Press **Connect Google**. In a Google project in Testing this happens every 7 days. |

For incidents (a leaked credential, an Archil outage, a stuck sync, a deleted space), use the runbooks in
[`app/worker/RUNBOOKS.md`](../../app/worker/RUNBOOKS.md).
