# One-use tokens and live credential swap on Archil (spike, 13 Dec 2026)

Question: can a machine that stays connected renew its Archil credential **in place** (no remount, so a writable space
stays usable), and can Archil itself refuse a copied credential? Three runs against the real Archil API, each on a
scratch disk `spike-oneuse-<hex>` (aws-us-east-1, synthetic data) with two Archil sandboxes A and B. Every disk, user
and sandbox the runs made was deleted afterwards (DELETE 200, then GET 404 for each disk).

Versions: Archil client `v1.0.0-1796426303`; rclone 1.60.1 (Ubuntu apt, run 1) and 1.76.1 (rclone.org, run 2).
Write check during each swap: every 0.5 s `echo > f && sync f && cat f && ls`, each step killed after 10 s.
Scripts and raw logs stayed in the session's scratch folder (not committed); secrets and disk IDs were redacted.

## Results

| # | Question | Result |
|---|---|---|
| 1 | One-use read-write token mounted on A; the same token on B while A is mounted | **PASS.** A mounted (140 ms); B refused in 28 ms (`Authentication failed`). The user showed `status=consumed` with `consumedAt` right after A's mount. `in_use` never appeared. |
| 2 | Native live swap: `archil update-token <mnt>`, then DELETE the old user | **PASS for continuity.** `update-token` rc=0 in 39 ms; 95/95 writes (run 1) and 196/196 (run 2) across the swap, largest gap 529 ms. The old token was then refused on B in 21 ms. |
| 2b | Can a copy of the new token be used in the window after `update-token`? | **FAIL: a hole.** `update-token` does not consume the new token: it stayed `active` about 60 s, until the client's next auth check. B mounted with a copy (41 ms) and wrote; once the old user was deleted, A got `Permission denied` from 0.5 s while B kept working. Whoever mounts the token first keeps it. Deleting the old user right after `update-token` forces A to reconnect at once, which consumed the new token in run 1 (`connectedAt` = `consumedAt`). |
| 3 | DELETE of the user a live native mount uses | **Clean, but 0.5 s to about 60 s.** With A the only client (holding the whole-disk delegation), writes kept succeeding and reaching the server for **58.2 s**, then `Input/output error`, `Read-only file system`, `Permission denied`. With two clients: `Permission denied` after 0.5 s. Fits a client auth re-check about every 60 s. |
| 4 | Mount again with the same one-use token after `archil unmount`, or after `kill -9` | **Refused both times** (22 ms, 24 ms). A remount after a restart needs a new token. |
| 5 | S3 live swap: `rclone rc backend/command command=set fs=… -o access_key_id=… -o secret_access_key=…` | **rclone 1.60.1 (apt): FAIL** (`command "set" failed: command not found`). **rclone 1.76.1: PASS:** rc=0 in 25 ms; 142/142 writes across the set and the deletion of the old S3 user; every object listed with the new key; no remount. The deleted key kept working 12.3 s and got `AccessDenied` at 15.3 s. |
| 6 | One-use token with `expiresAt` 7 days out | **PASS** (created, listed with `oneUse=True status=active`, mounted). |
| 7 | `connectedClients` | Gives the client's public `ipAddress`, `connectedAt`, `lastActivity`, `mountPath`, `clientVersion`; `hostname` was the same private address on both sandboxes. **No field says which user a client used.** The entry went at once after `kill -9`. |
| 8 | Does a client killed with `kill -9` block S3 writes? | No: S3 PUTs before, during and 1 s after all rc=0. |

## Findings for drive2disk

1. **Every disk Archil creates has a standing full-access token user.** `POST /api/disks` adds `<disk name>-default`:
   type token, `oneUse=false`, `readOnly=false`, no `expiresAt`, its token in the create answer. Checked on production
   (13 Dec, read-only GET of two drive2disk disks, Reports and team-notes): both had it, `status=active`.
   drive2disk discarded the create answer, so the token is very likely held by nobody, but it is a credential that
   never expires and opens the whole disk read-write. **Fixed in the working tree:** deleted right after each disk is
   created (`folders.ts` `dropDefaultUser`), and the hourly audit (`access.ts` `audit`) deletes it from disks made
   before. The disk-create error no longer prints the create answer (it carried that token).
2. **A live swap keeps a writable space mounted through a renewal**: native with `archil update-token`, S3 with
   rclone ≥ 1.6x's `backend/command set` (not Ubuntu's 1.60.1, which the reader installs today). This is what renewal
   in place needs (task 45, not built yet).
3. **One-use native tokens refuse a second mount**, including a remount of the same machine after a crash. A renewal
   by swap must delete the old user immediately after `update-token`, then confirm the new token's `consumedAt`;
   otherwise a copy of the new token can take the line for up to about 60 s (2b).
4. **Revocation lag**: a deleted S3 key works for 12–15 s; a deleted native user, up to about 60 s, with writes still
   reaching the disk. drive2disk's guard cuts writable spaces itself and does not depend on this lag.
5. **`status` is not a copy detector**: it stayed `active` after a copy mounted (2b) and after a clean unmount (4).

`[untested]`: the run-1 `SlowDown` errors from rclone S3 writes (two leftover native clients on the disk then; not seen
again in runs 2 and 3); whether `update-token` behaves the same with many clients on one disk.
