# Access control: folders, one admin token, reader tokens

**Part A verdict (Archil checks, run before building).** Archil can carry the access model:
- A read-only grant is enforced by Archil's server, not by a mount flag.
- Deleting a disk user cuts mounts that are already open, in 0.1 to 30 s, with "Permission denied" and no hang.
- One disk per folder costs nothing extra and takes 40 ms to create.
- Changes are visible to a mounted reader within about 30 ms.

The constraint that shapes the design is where readers run:
- Archil's own client cannot mount in a Claude cloud container. Its mount servers (TCP 8100) are unreachable, and
  the client retries for ever instead of failing.
- The same disk mounts there through rclone over Archil's S3 API, with read-only keys.
- So the one command picks the route itself: Archil's client where it can reach Archil, else rclone.

Tags:
- [ran-probe]: measured against Archil from this container and from an Archil sandbox (`ac-rig`, Ubuntu 24.04,
  Archil client v1.0.0) on two throwaway disks (`ac-test-1`, `ac-test-2`), 2026-12-11.
- [ran-deployed]: the deployed Worker `archil-spike-d`.
- [docs]: from Archil's documentation or SDK.
- [untested]: not run; the reason is given.

Raw evidence: `results/raw/access-20261211/`. Token values never left mode-600 files; every log was passed through
a scrubber that replaces known token values and secret fields, and IP addresses are replaced with `<ip>`.

## A. Archil checks

| # | Question | Answer | Evidence |
|---|---|---|---|
| A1 | Read-only by token, or only by the mount flag? | **By token.** A read-only token mounts read-only without `--read-only`. The kernel mount is `ro`, and every write is refused with EROFS: create, append, truncate, mkdir, rm, mv, chmod, touch, ln. `archil checkout` is refused ("mount token has readOnly: true"), with or without `--force`. Read-only S3 keys can list, head and get, but put, delete, copy and multipart all get 403 AccessDenied. A token or key of one disk does not open another disk. | [ran-probe]; raw console output of A1 was not kept, only the results recorded at the time. Rerun with `a2-more.py`'s `mount()` helper. |
| A2 | Does revoking cut an open mount, and how fast? | **Yes.** After `DELETE /api/disks/{id}/users/token`, every probe failed with errno 13 "Permission denied", including reads from a file that was already open: after 30.2 s, 0.1 s and 0.2 s in three runs. Nothing hung. `archil status` still says "Mounted", so the message must come from the read. A remount with the deleted token is refused, naming docs.archil.com/concepts/disk-users. Natural expiry (`ttl` 2m): new opens and listings fail at 120.1 s, and an already-open file 33 s later. Read-only S3 keys deleted: key-signed GETs fail after 21.2 s and 20.7 s; a presigned GET URL made with the keys fails after 20.0 s. | [ran-probe] `a2run1.json`, `a2more.log`, `a2-expiry.txt`, `a2s3d.log` |
| A3 | Writer commit to reader visible: new file, overwrite, rename | **About 30 ms or less, at default settings.** Writer in the serverless exec (as the sync is), reader a token mount in the sandbox. New file, overwrite, rename and write-then-rename replace were each visible to the reader within 0 to 28 ms of the writer's `sync` (20 cases). That was about 1 s before the exec call even returned. With writer and reader as two mounts in one VM: 2 to 27 ms. A mounted reader does not slow the writer: 300 files took 1.45 to 1.58 s with a reader mounted and 1.68 to 1.80 s without. | [ran-probe] `a3x.log`, `a3-writer.log` |
| A4 | Can `archil mount` run where agents run? Fallback and its cost | **Archil sandbox: yes.** **This Claude cloud container: no.** The client installs, but TCP 8100 to the mount server is refused, and `archil mount` retries every 5 s without ever failing (90 s timeout hit). **Fallback here: works.** `rclone mount` of the disk over Archil's S3 API with read-only keys: listing in 0.3 s, reads work, writes get "Read-only file system". It needs fuse3 and rclone (apt) and costs nothing per request ([docs] no request fee; $0.07/GB out). This container's rclone 1.60 refuses the `AWS_CA_BUNDLE` variable the container sets; passing the same file as `--ca-cert` fixes it. Second finding: this container's proxy drops the `Authorization` header on requests to workers.dev, so tokens travel in a custom header. | [ran-probe] `a4-this-container.txt` |
| A5 | Do tokens expire on their own? Does `update-token` work without remounting? | **Tokens expire only if given a TTL** ([docs]; no TTL means no expiry); a TTL as short as 5 s is accepted. **`update-token` works**: a live mount took a new token with no remount, and the old token was deleted 0.4 s later without effect on reads. Two oddities, not relied on: (1) after the swap, the new token's own expiry had not cut the mount 45 s past it; (2) ~~`update-token` returned success with another disk's token too~~ [unknown: the probe's `rc=` was `tail`'s exit status, not `update-token`'s; corrected 2026-12-11], while the mount kept reading its own disk. Giving it a read-write token did not make the mount writable. A `oneUse` token mounts once and is refused the second time. `GET /api/disks/{id}` lists connected clients (mount path, host, client version) but not which token each uses. | [ran-probe] `a5.log` |
| A6 | One disk per folder: cost and limits | **No blocking limit.** Disk create 0.04 to 0.15 s; first exec 1.1 s; token mint 0.04 s; disk delete 8.0 s (5 runs). 200 read-only tokens on one disk without an error (8.9 s to make, 9.0 s to delete), and 20 S3 key pairs. Each folder's store is 2 to 3 MB (`du`), plus 19 MB of shared tools. [docs]: 1,000 disks per region on the Developer plan, no per-disk fee. Billing usage did not move measurably during the tests. | [ran-probe] `a6.log` |

What part A decided:
- **One disk per folder.** A disk user always reaches a whole disk: [docs] the SDK says S3 keys "reach the whole
  disk", and there is no path scope. A reader gets exactly their folders only if each folder is its own disk.
- **Revocation is a delete.** Revoking deletes the token's Archil users: open mounts end within about 30 s
  (native) or 21 s (S3), and new mounts are refused. No short-lived tokens or renewal are needed underneath. An
  optional end date is also set on the Archil users, so Archil itself cuts at the end.
- **The one command picks the route.** It tries Archil's client and falls back to rclone over S3 when the client
  reports that the mount server is unreachable. In a Claude cloud session that is always rclone.
- **No `update-token`.** Its behaviour with foreign and expired tokens is unclear (A5), and nothing needs it.
- **The token travels in a header, never a URL.** It goes in `x-drivesearch-token`, because a proxy may strip
  `Authorization` (A4); `Authorization: Bearer` is also accepted.

## B. End-to-end tasks, driven as a person would

**Verdict.** Fifteen of the sixteen tasks pass end to end. The admin tasks were driven in the real admin page with
Playwright (Chromium). The reader tasks pasted the one command into fresh Archil sandboxes (Ubuntu 24.04) and into
this Claude cloud container. A9 (disconnect Google) was not run: the standing rule is not to disconnect unless the
owner asks, and reconnecting needs a person to sign in to Google. The connect-Google click in A1 is untested for
the same reason; Google was already connected.

How it was run, 2026-12-11, against the deployed Worker `archil-spike-d`:
- **Page.** `app/worker/test/access-e2e.mjs <task>`.
  - It clicks and types only what a person would, and counts each click and each typed field.
  - It times every step, accepts each confirmation dialog (and counts it as a click), and saves screenshots.
  - Token fields and the shown-once command are masked in the screenshots. The admin token is typed into a
    password field.
- **Readers.**
  - `readers/rr.py` runs the command exactly as copied from the page: `time bash -c "$PASTE"`.
  - Sandboxes: `ds-reader-1` (s1), `ds-reader-2` (s2), `ds-reader-3` (s3) and `ds-admin-reader` (s4). "Here" is
    this container.
  - A bare ubuntu:24.04 image has no curl, so curl was installed before the paste. The command itself installs
    python3 when it is missing.
- **Folders.** Two synthetic Drive folders made for this test:
  - `ac-alpha`: two text files, a Google Doc and a Google Form. The Form is skipped, with its reason shown.
  - `ac-beta`: a text file and a CSV.
  - Each file carries a unique mark (for example `ALPHA-MARK-7341`), so a search shows exactly which folder a
    reader can see.
- **Tokens.** `alpha-reader` (ac-alpha), `beta-reader` (ac-beta), and `ends-soon` (ac-alpha, with an end time
  4 minutes ahead).
- **Evidence.** In `results/raw/access-e2e-20261211/`:
  - screenshots and `<task>.json` (steps with timestamps, clicks, typed fields);
  - `readers/` holds the terminal output and the probe scripts.
  - Drive IDs are redacted, and so are all token values. Token values never left mode-600 files.

Clicks include the Open click that logs in. Typed counts the admin token field. Seconds are wall-clock seconds in
the page from the first click to the result. A1 and A2 page loads include a 30-s wait in the driver, not in the page;
the ready times are counted from the Add folder click.

| Task | What the person does | Clicks / typed | Seconds | Result | Evidence |
|---|---|---|---|---|---|
| A1 Open, connect Google, add a folder, watch it reach ready | Opens `/admin`, pastes the admin token, clicks Open, pastes the folder link, clicks Add folder, watches the card go through syncing to ready | 2 / 2 | ready **12.4 s** after Add folder | **pass**; the connect-Google click is **[untested]** (already connected; needs a person's Google sign-in) | `a1-syncing.png`, `a1-ready.png`, `a1.json` |
| A2 Second folder | Same steps with the second link. The card shows each phase in words: "Listing the folder in Drive…", "Copying from Drive (2 files)…", "Reading the text of every file…" | 2 / 2 | ready **39.4 s** | **pass** | `a2-syncing.png`, `a2-ready.png`, `a2.json` |
| A3 See every folder | Opens the page. Each card shows state, freshness ("in sync with Drive as of …"), files in Drive, how many are searchable, how many were skipped, and readers. "Skipped" opens a list with each file and why (the Form: "Google Form: Drive cannot export a form's questions (export gives no text); open it in Forms") | 2 / 1 | 1.4 | **pass**. The files line in the screenshot is the old wording; it now reads "N in Drive: M searchable, K skipped" (deployed after the screenshot) | `a3-folders.png`, `a3-skipped.png`, `a3.json` |
| A4 Read everything myself | Clicks Copy beside the admin command (shown masked), pastes it on a fresh machine (s4) | 2 / 1 in the page; 1 paste | page 1.3; mount of all 9 folders by the Archil client in one run | **pass**. `drivesearch search` across all folders found the alpha and beta marks | `a4-command.png`, `a4.json`, `readers/a4-admin-reader.txt` |
| A5 Create a reader token | Types a name, ticks folders, optionally sets an end date, clicks Create. The command is shown once with Copy and "I have copied it", and is gone after closing and after a reload | 5 / 2 (3 with end date) | 2.7 | **pass** (alpha-reader, beta-reader, ends-soon) | `a5-alpha-shown-once.png`, `a5-ends-shown-once.png`, `a5-*.json` |
| A6 See all tokens | Opens the page. The table shows name, folders, created, last used ("6 min ago"), and Active, Ended or Revoked with its date | 1 / 1 | 1.4 | **pass**. "Last used" counts connects and status checks, not each file read (reads go to Archil directly) | `a6-tokens.png`, `a6.json` |
| A7 Revoke in one click with a confirmation | Clicks Revoke on alpha-reader, confirms "Revoke …?" | 3 / 1 | row shows Revoked **0.6 s** after the click | **pass** | `a7-revoked.png`, `a7.json` |
| A8 Remove a folder | Clicks Remove folder on ac-beta and confirms ("Its copy is deleted and every reader token loses it. Drive is not touched.") | 3 / 1 | card gone **4.0 s** after the click | **pass**. beta-reader's row shows "none left"; the folder's Archil disk is gone from the disk list. A machine that had it mounted gets "Permission denied" on `ls`, and `drivesearch search` prints "=== ac-beta: removed by the admin, no longer available". A fresh connect with beta-reader says "This token has no folders. Ask the admin for a token with the folders you need." (exit 1) | `a8-removed.png`, `a8.json`, `readers/a8-after.txt`, `readers/a8-cli.txt`, `readers/a8-cli-s3-v2.txt` |
| A9 Disconnect Google | (Disconnect, then confirm) | – | – | **[untested]**. Not run: standing rule "do not run disconnect unless the owner asks", and reconnecting needs a person to sign in to Google. The code path deletes every folder, disk, token and Archil user | – |
| A10 Replace the admin token | Without the token, the login screen has "Lost or leaked the admin token?", which opens the one command. Whoever deployed runs it in the service's folder; it prints `New admin token: …` | 1 click to show the command; 1 command | old token refused **≤ 6.8 s** after the upload (first poll); new token accepted at **11.2 s**; an open admin session cut **5.6 to 11 s** after | **pass**. In the page the old token gets "That is not the admin token. … open "Lost or leaked the admin token?" below". The machine using the old token gets "ACCESS ENDED: The admin token has been replaced. Copy the new admin command from the admin page and run it here." Re-running the new command on that machine works | `a10-lost/`, `a10-old/`, `a10-new/`, `readers/a10-rotate.txt`, `readers/a10-poll.txt`, `readers/a10-s4.log`, `readers/a10-reconnect.txt` |
| R1 Granted folders only, read-only, searchable | Pastes the alpha-reader command on s1 | 1 paste | **1.7 s** (second run; the first also installed python3) | **pass**. Only `~/drive/ac-alpha`, mounted read-only. The searches find the alpha marks, including the Google Doc's | `readers/r1-s1-connect.txt`, `readers/r1-s1-checks.txt` |
| R2 No other folder, no writes | On s1 and here: touch, append, rm, mkdir and mv | – | – | **pass**. Every write gives "Read-only file system". `BETA-MARK-5512` is found nowhere (also not by `grep -r ~/drive`). The reader's own S3 keys listing ac-beta's disk get "AccessDenied: Access Denied, status code: 403" | `readers/r1-s1-checks.txt`, `readers/r4-concurrent.txt` |
| R3 A Drive change arrives on its own | A new file and an edit in Drive at 16:50:47; readers only look | – | edit visible at **32.8 to 34.5 s**; new file at **33.0 to 36.7 s** (s1, s2, here) | **pass** | `readers/r3-arrival.txt`, `readers/r3poll.sh` |
| R4 Same token in two fresh environments at once | Pastes the same command on s1 and s2 (Archil client). Here, it runs through rclone | 1 paste each | s2 4.6 s including the python3 install; here 1.5 s | **pass**. Searches ran concurrently on s1 and s2 at 16:49:21. The third run here failed at that moment (exit 4: its mount from an earlier rig run had ended). After the command was re-run at 16:50 it searched fine, with s1 and s2 still mounted | `readers/r4-concurrent.txt`, `readers/r4-s2-connect.txt`, `readers/r4-here-connect.txt` |
| R5 After revocation, access ends | Revoked in the page at 16:56:59.735 (A7). Probes in three open sessions read every 0.5 s and searched every 5 s, then a new session started | – | **new session: refused at once** (0.73 s run). **Open sessions: s1 +0.2 s, s2 +0.3 s** (Archil client; the first probe after the click); **here +13.5 s** (rclone over S3) | **pass**. The new session gets 'This reader token ("alpha-reader") was revoked by the admin on 2026-12-11 16:56 UTC. Ask the admin for a new reader token; this one cannot be turned back on.' (exit 1). Open sessions: `ls` and `cat` get "Permission denied" (Archil client) or "Input/output error" (rclone), never an empty listing; no probe gap over 2.2 s, so nothing hung. `drivesearch search` prints "ACCESS ENDED:" plus the same revoked message (exit 4) | `readers/r5-new-session.txt`, `readers/r5-s1.log`, `readers/r5-s2.log`, `readers/r5-here.log`, `readers/r5probe.sh` |
| R6 Wrong, revoked or ended token | Pastes a command with a changed token, the revoked one, the ended one, and none | – | 0.73 to 0.78 s each | **pass**. Wrong: "This token is not recognised. Check that you pasted the whole command. If it still fails, ask the admin for a new reader token." Ended: 'This reader token ("ends-soon") ended on 2026-12-11 16:49 UTC. Ask the admin for a new reader token.' Revoked: as in R5. None: "No token was given. Copy the whole command from the admin page: it sets DRIVESEARCH_TOKEN." (exit 2) | `readers/r6-messages.txt`, `readers/r5-new-session.txt` |

The page explains the model in five sentences, including that a reader sees each folder whole, as the connected
Google account sees it, and that revoking cannot recall what was already read (see `a10-old/login-check-login.png`).

### Bugs the end-to-end run found, all fixed and re-run

- **Replacing the admin token did not end it.** After `wrangler secret put`, the old token kept working for more
  than a minute.
  - Cause: the Durable Object keeps its old copy of the secret until it restarts.
  - Fix: the Worker now passes the secret's hash on every request (clients cannot set it), and a replaced hash is
    retired for good.
  - Sessions opened with the old token are now ended as well. Before the fix they stayed mounted.
- **The replacement command could lose the new token.** With `tee /dev/stderr`, the token could be overwritten or
  glued to wrangler's warnings. It was lost on the first run here, so the secret had to be replaced again.
  - The command now prints `New admin token: …` on its own line, and only after the upload succeeded.
- **"Lost it?" on the login screen led nowhere.** The replacement command was only on the logged-in page. It is
  now on the login screen.
- **Re-running the command after access ended crashed** (FileExistsError).
  - A mount whose access had ended answers `stat` with "Permission denied", so it was not seen as a mount and was
    not removed.
  - Mounts are now found from the mount table. The pkill pattern now escapes folder names such as "corpus (2)".
- **Reader messages.**
  - A folder removed by the admin made search say "remount".
  - A token with no folders left searched nothing and exited 0.
  - An admin whose token was replaced was told to ask the admin for a reader token.
  - Each now says what happened and what to do. Search output is now one line per folder with matches, plus a
    summary line.

### Limits and caveats

- **Drive's per-file permissions are not mirrored.** A grant is to the whole folder, as the connecting Google
  account saw it.
- **Revoking stops future reads; it cannot recall what was already read.** The same holds for removing a folder
  and for replacing the admin token.
- **Time to cut an open session depends on the route.**
  - Archil client: within a second here; up to 30 s in part A.
  - rclone over S3, as in a Claude cloud container: 13.5 s here; about 21 s in part A.
  - The page says "within about a minute".
- **Replacing the admin token leaves a gap of a few seconds** while the new secret reaches every Worker copy.
  Neither token works during it (A10: 6.8 to 11.2 s).
  - Reader tokens keep working. If the old admin token leaked, the admin should check the token list and revoke
    any reader token they did not create; the page says so.
- **Environment quirks met on the way:**
  - bare images have no curl;
  - this container's proxy strips `Authorization` to workers.dev, so the token travels in a custom header;
  - Cloudflare rejects Python's default user agent (error 1010);
  - rclone needs `--no-checksum`, because Archil's ETag is not an MD5 for files written through its filesystem.
- **Two folders are titled "corpus"**, so the admin's machine mounts them as `corpus` and `corpus (2)`.
