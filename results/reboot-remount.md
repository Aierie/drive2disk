# After a restart: lost mounts are reported, and the guard mounts them again

Branch `drivesearch-e2e`, commit 4ca13de. Worker `archil-spike-d` version 88eba2f6.

## The bug

This sandbox's container restarted at 15:09 UTC. Its FUSE mounts and rclone processes were gone. Nothing on the
machine noticed:

- `drive2disk status` still said "Access: active";
- Reports read "First sync not finished yet: nothing to search here";
- team-notes read "0 files";
- the links under `/root/drive` led to empty folders, so a search would have read as "no match".

The state file still listed both folders as mounted, and nothing checked the mount table against it.

## The fix (reader only; the service is unchanged)

- **A lost folder** is one the state lists as mounted (not cut) whose mount point is not in `/proc/self/mounts`.
- **`drive2disk status`** prints `NOT MOUNTED on this machine (it restarted, or the program serving it stopped).
  Nothing is lost.` and how to remount it, then exits 4.
- **`drive2disk search`** does not search a lost folder. If nothing is found elsewhere it says
  `ABSENCE NOT ESTABLISHED: … is not mounted on this machine`, exit 3.
- **The guard** runs the one command's program with the keys this machine holds (as `sudo drive2disk reconnect`
  does). It does this only while access lasts (the service answered, and the session is neither ended nor over),
  and at most once every 5 minutes. That limit has its own mark file, so it never holds up the hourly renewal.
- **An agent-approved session** (pairing via MCP, which does not renew) is re-keyed by its key while it lasts. Only
  once it is over does a run ask for a new pairing. Before this change, any run on such a session started a pairing.

## Evidence

- [tested] Reader suite: 53/53 (`npm run -s lint:reader`). The new case "reboot: …" checks:
  - status: NOT MOUNTED, exit 4;
  - search: ABSENCE NOT ESTABLISHED, exit 3;
  - the guard returns `remount` while access lasts, and not when over, unreachable, or cut;
  - a second remount within 5 minutes is refused, and a renewal is not held up by it.
- [tested] Plant: with the guard's remount removed, the reboot case fails. Restored; the diff is clean.
- [tested] Pairing case rewritten:
  - a once-approved session that is over pairs when the run is attended (exit 3);
  - the guard's unattended run does not pair (exit 1);
  - with two hours left, the run goes to `/r/connect` by key and never to `/r/pair`.
- [tested] `tsc --noEmit` clean. The served `/r/connect.py` and `/r/drive2disk-cli.py` match the commit byte for byte.
  The installed copy differs only in its first line (the interpreter).
- [tested] **Reconnect here.** I reran the one command with no token (root's held keys):
  - Reports and team-notes mounted again over rclone/S3 (session 189fc3cf);
  - Reports has 12 entries, indexed 20 of 20;
  - a synthetic file written to team-notes, read back and deleted: writable;
  - status exit 0;
  - nothing was waiting in the rclone cache, and `~/drive-unsaved` is empty;
  - the run's output names the token but has no secret in it.
- [tested] **Guard remount, live.** I unmounted the read-only Reports with `fusermount3 -u` at 16:17:36:
  - status said NOT MOUNTED, exit 4;
  - `drive2disk search invoice` said ABSENCE NOT ESTABLISHED, exit 3;
  - the guard logged `mounts gone (Reports): mounting them again` at 16:17:46;
  - both folders were mounted again by 16:17:50 (session 3848118f), Reports has 12 entries, and status exit 0.

## Limits and what was not tested

- [untested] **Nothing starts the guard after a restart.** This container has no systemd and no boot hook. The guard
  starts again at the next `drive2disk status` or `search`, or at the one command. Until one of those runs, a lost
  folder sits unnoticed. On a machine with systemd, a unit running the guard at boot would close this. It was not
  built.
- [untested] **A program that dies but leaves its mount** (killed rclone, "Transport endpoint is not connected"). The
  mount is still in the table, so it is not "lost". Status reports it as "cannot be read", and the guard does not
  remount it. Not tried live.
- [untested] Remounting over the native route (Archil client): this sandbox mounted over S3.
- [untested] Live: the guard not remounting once access is over. That is covered only by the reader case. Ending this
  session live would have taken the sandbox's own folders.
- A remount reconnects everything. One lost folder also unmounts and remounts the others, including a writable
  space; teardown first copies its unconfirmed files to `~/drive-unsaved`. A renewable session gets a new session ID
  each time.
- A failed route attempt leaves an empty session folder under the store's `mnt/` until the next run removes it (seen
  here as one empty folder after the live remount). This predates this change.
