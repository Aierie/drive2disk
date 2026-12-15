# End access

Take access back from one machine, one person, one folder, or everything. Every way is one change of rows in the
service, followed by deleting the Archil credentials the rows no longer justify; the machine's guard then takes away
each writable space it lost ([How it works](../explanation/how-it-works.md#taking-access-back)). How fast each one
acts is in the [security model](../explanation/security-model.md#ending-access-and-how-fast).

## End one machine

Press **End** on the machine's line. The page asks:

> End machine 2e901d56 of "Maya"? It loses access within about a minute. Other machines keep working, and this one
> can reconnect by running the command again.

The machine's Archil credentials are deleted before the page answers; a writable space on it is replaced by a
notice within about 10 s (9.5–10.5 s on production, `results/tear.md` P12). The order of events and every measured
step are in [How it works](../explanation/how-it-works.md#taking-access-back).

On the machine, `drive2disk status` then says:

```text
ACCESS ENDED: the admin ended this machine's access (the token itself may still work). If you should still have access, run the one command from the admin page again.
```

and its key can no longer renew it. **End is not a ban:** whoever still has the token can run the command again and
connect. To stop a person, revoke their token.

## Revoke a token or grant

Press **Revoke**. The page asks:

> Revoke "Maya"? Every machine using it loses access within about a minute. This cannot be undone.

- The token can never connect again, and every machine of it loses access.
- Measured: the row showed Revoked 0.7 s after the click; on an open mount the first failed read came 0.1 s after the
  revoke, and reads stopped between 0.1 s and 44 s after (R5, quoted in [`RUNBOOKS.md`](../../app/worker/RUNBOOKS.md)).
- **Writes:** with Archil's own client, saves fail within about a second. With the rclone route, saves made in the
  first seconds after a revoke may still reach the space (two runs, opposite results; `RUNBOOKS.md`). Assume a revoked
  writer can still change a space for several seconds.

## Remove a folder

Open the folder card's menu and choose **Remove folder…**. The page asks:

> Remove "Reports"? Its copy is deleted and everyone loses access to it. Drive is not touched.

- Every token loses the folder at once. Machines are told "removed by the admin, no longer available", and a writable
  space is replaced by a notice. Their other folders keep working.
- Adding the same Drive link again builds a new copy, **with no readers**: tick it again in the tokens that should
  have it. Measured on a small folder: removed in 3 s, Ready again 44 s after it was added back (A8 and A1 in
  `RUNBOOKS.md`).
- Deleting a space works the same way, but its files are gone for good.

## Disconnect Google

**Disconnect** next to "Google" deletes every Drive folder copy. The page asks:

> Disconnect Google? Every Drive folder copy is deleted, and access that covered only Drive folders stops working.
> Spaces are kept. Drive itself is not touched.

Google then ends **every** grant this OAuth client holds for that Google account, not only this one (gap 46 in
`results/gaps.md`). Never press it to fix one folder: remove and add that folder instead. Disconnect has not been run
on the deployed service; its order (Google first, then the disks) is checked in the model only.

## A laptop was lost or stolen

What is on the laptop: the session's Archil credentials (root's), the machine's keys, and the folders' mounts. Not the
Google grant. A reader token only if the person pasted one: it is then in the shell history.

1. **End the machine.** On the admin page, find it under the person's token or grant by its host name, its session
   (the person may have it from `drive2disk status`) or **seen**. Press **End**. Its credentials are deleted at once
   and its keys can never renew it again.
2. **If it was connected with a reader token, revoke that token** and give the person a new one. The token in the
   laptop's shell history could connect it again: End does not stop that. If it was connected by pairing, a one-time
   code or an environment token injected by a proxy, there is no reusable token on it, and End is enough.
3. **If the person used an MCP client on that laptop**, it may still be signed in as them, and could approve a new
   pairing for their grants. The service has no control to sign an MCP client out (see the
   [security model](../explanation/security-model.md#known-limits)). Revoking the person's grants stops it from approving anything;
   make new grants afterwards.
4. **If it could write a space**, look at the space from a machine you trust (your admin command mounts every space).
   Restore what you can from people's own copies: nothing else holds them.
5. If you do nothing, the laptop's access still ends by itself: every Archil credential expires 3 days after its
   session started, on Archil's own clock. A copy of its keys can renew only within 30 days of its session's start, and
   only until the laptop itself or an End catches it ([`RUNBOOKS.md`](../../app/worker/RUNBOOKS.md), "A machine's keys
   were copied").

## Every way a machine loses access

There is **no `drive2disk disconnect` command**. All the ways to take a machine off:

1. **The admin presses End** on the machine's line on the admin page. Its credentials are deleted at once and its key
   can never renew it again. A writable space on it is replaced by a notice within about 10 s (9.5–10.5 s on
   production, `results/tear.md` P12).
2. **The person presses End** on the machine's line at `/me`, for machines of their own grants and environment
   tokens. The machine is told `the person this machine was approved for ended its access`.
3. **Revoke the token that connected it**: the admin for a reader token or grant, or the person at `/me` for an
   environment token. Every machine of that token loses access.
4. **Let it run out.** A session that is not renewed ends after 3 days; one approved for once (keep unticked),
   after at most 24 hours. A machine with no writable space renews itself, so this only works if it is switched off or the guard is stopped.

## What the machine is left with

When access to a writable space ends, the guard unmounts it and leaves, in its place, a file that starts `Your access to
the shared space` and says why; it also appends the reason to `~/drive/ACCESS-ENDED.txt`. Files whose upload was not
confirmed are copied to `~/drive-unsaved/` first: some may have reached the space after all, so compare before copying
any back. Read-only folders stay mounted but fail with "Permission denied" or "Input/output error".

To remove the mounts by hand afterwards (as root): `drive2disk store` shows the store folder; the mount points are under
its `mnt/`. Unmount each with `fusermount3 -u <mount point>` (or `umount -l <mount point>`), then delete the links under
`~/drive`. The program's own teardown uses the same commands. A later run of the one command starts again from scratch.
