# Spike D review: holes looked for, tested, fixed and left

Reviewer pass on `app/worker` and its write-ups (`results/d.md`, `results/gaps.md`), 9 Dec 2026.

**Summary.** The sync design holds, but the spike had holes that the first pass did not exercise:

- **Open routes.** Four routes that list, replace or delete a synced copy needed no key. Fixed.
- **Disconnect could not purge.** The purge step always threw, so a disconnect would have left the copy on the disk. Purge fixed; disconnect still not run.
- **The change gate skipped real changes** (a folder moved out, the synced folder renamed, files added under a shortcut's target folder) and moved on after a failed walk. Fixed.
- **One odd source item stops all deletions.** A dangling shortcut, a file and folder of the same name, or a file replaced by a same-name folder each make every sync fail and delete nothing. The first is fixed; the other two are open.
- **Files dropped with no error:** `*.rcpart`, a folder named `.tools`, Forms, Apps Script, Sites, a second same-name folder.
- **A second sync call cancelled the first.** Fixed.
- Nothing was injected through `folder` or `name`, and the real access token was not found in the VM during a brokered Drive sync.

Tags: [ran-deployed] the Worker `archil-spike-d`; [ran-container] this container driving Archil exec; [source] code reading; [docs]; [untested]. Evidence files are `results/raw/d-review-NN-*`, cited by number. New gap numbers (21–36) refer to `results/gaps.md`.

Test fixtures were created with `/d-gwrite` inside `archil-sync-test` (subfolders `review`, `review-target`, `review-loop`, `review-loop-b`, `review-bigexport`) and synced to dests named `review-*`. Two scratch items were created at My Drive root and moved into the folder. All of it is deleted again; `gd` was re-verified at the end (`317 matching files`, `d-review-21`).

## 1. Holes considered

Severity: **blocks** a demo / **degrades** / **cosmetic**. Affects: **every path** / **VM tool** (a sync tool in a VM) / **DO writer** (hand-written DO-side logic, which includes D's gate) / **spike code** (this Worker's own routes).

### Access and injection

| Hole | Test | Result | Severity | Affects |
|---|---|---|---|---|
| Admin gate misses routes | No key: `GET /d-files?name=gd`, `POST /d-sync?set=small&name=review-unauth`, `GET /d-stats` | `317 Project notes.md` (the real Drive listing); the sync ran and `deleted 1` in a dest holding another tree. [ran-deployed] 01. **Fixed**: `HTTP 403` (08). Gap 21 | Degrades | Spike code |
| `/d-purge` and disconnect's purge | `POST /d-purge?name=review-unauth` with the key | `{"error":"invalid path spike-d/sync/review-unauth"}`. Disconnect calls the same function after it has revoked and deleted the token. [ran-deployed] 07. **Fixed**: `{"purged":19}` (08). Gap 22 | Degrades | Spike code |
| Shell or flag injection through `folder` | `POST /d-psync` with `folder=…' ; touch /mnt/archil/d/spike-d/PWNED ; echo '$(touch …)\`id\``, `folder=--config=/x`, `folder=../archil-sync-test/review-loop` | rclone `exit 3`, `directory not found`; no `PWNED` file; dest not created. [ran-deployed] 08 | None found | – |
| Injection through `name`, `export`, `transfers` | `name=../x`; `export=md --delete-excluded&transfers=abc` | `{"error":"bad name"}`; rclone `exit 2` (bad flag value), nothing written. [ran-deployed] 08 | None found | – |
| `/d-agent` dest name not validated | `POST /d-agent?name=../../..` | `files: 7122 … ./d/probe-a/…` (other spikes' data). Admin-only. [ran-deployed] 07. **Fixed**: `bad name` (08). Gap 34 | Cosmetic | Spike code |
| Token in the VM during a real brokered sync | `POST /d-psync?…&leak=1`: the VM searches process environments and command lines, its env, rclone's log (with `--dump headers`), and files under `/etc /tmp /root /home /run /var /dev/shm` for 8 characters from the middle of the real access token | `procHits 0, envHits 0, logHits 0, fileHits 0, selfTest 1`. Control with `auth=vm`: `fileHits 1`. [ran-deployed] 20. rclone's memory not searched (`rcloneCoreHit -1`: no `gcore` in the VM) | None found | VM tool |
| Hosts contacted that are not brokered | Call counts in every sync result | Only `doc-*.googleusercontent.com` (export downloads), as `d.md` says. [ran-deployed] 02, 15 | None new | VM tool |
| Shared exec client carries the broker policy | Code reading: `providerSync` replaces `this._exec` during a brokered sync | Another exec started by the DO in that window would get the token-injecting policy. [source], [untested]. Gap 35 | Cosmetic now | VM tool |
| Token or secret in committed output | `grep` of every staged diff for the admin key, stand-in token, `ya29.`, `1//0`, `GOCSPX`, client ID | 0 hits. File IDs in gate output replaced by `{file-id}` | None found | – |

### Change gate

| Hole | Test | Result | Severity | Affects |
|---|---|---|---|---|
| Subfolder moved out of the tree | Move `review/native` out with `/d-gwrite`, wait 75 s, `POST /d-psync?…&gate=1` | Before: `ignored: […, "native", …]`. [ran-deployed] 04. **Fixed**: `relevantNames: ["dupdir", …]`, `deleted ["names/dupdir/from first.txt"]` (13). Gap 23 | Degrades | DO writer |
| Synced folder itself renamed | Rename `review-loop`, gate tick | Before: `relevant: 0 … ignored: ["review-loop-renamed", …] SKIPPED`. [ran-deployed] 06. **Fixed**: `relevantNames: ["review-renamed"]` (13). Gap 23 | Degrades | DO writer |
| New file in a folder reached through a shortcut | Add a file to the shortcut's target folder (outside the synced folder) | Before: `ignored: […, "new in target.txt"]`; rclone's ID for a shortcut is `target<TAB>shortcut` (`idlen 67 tabs 1`). [ran-deployed] 04. **Fixed**: relevant and copied (13). Gap 24 | Degrades | DO writer |
| Page token advanced after a failed walk | Walk with `exit 1`, then the next gate tick | Before: gate state saved after `exit 1`; next tick `SKIPPED` with 4 stale files on the disk. [ran-deployed] 04, 09. **Fixed**: `"tokenNotAdvanced": "walk exit 3"`, next tick walks (13). Gap 25 | Degrades | DO writer |
| File moved in from outside the folder; folder moved in with a child | Create at My Drive root, move into `review`, gate tick | `relevantNames: […, "review-scratch-dir", "review-scratch moved in.txt"]`, both copied. [ran-deployed] 13 | None found | – |
| Subfolder permanently deleted | Delete the second `dupdir` with its child | The child's removal matched a recorded file ID (relevant). [ran-deployed] 04. Confounded: that folder was never on the disk (duplicate name) | None found | – |
| Synced folder trashed | Trash `review-loop`, gate tick, forced walk | Tick: HTTP 500 `lsremote failed … "rootId":null`; walk: `exit 3 … directory not found`, `deleted 0`. The copy stays. [ran-deployed] 06 (old gate code). Gap 31 | Cosmetic | Every path by name |
| Synced folder renamed, forced walk | `POST /d-psync` without gate | `exit 3 … error reading source root directory: directory not found`, `deleted 0`. [ran-deployed] 06. Gap 31 | Cosmetic | Every path by name |
| Feed pages are not always full | gd tick after the clean-up | `changes: 58` took `"changes.list": 2` (200 units). [ran-deployed] 21. `d.md` says 100 units per idle tick; that holds only when one page comes back | Cosmetic | DO writer |
| Gate output shows names outside the folder | Any tick | `ignored: ["review-bigexport", "big sheet"]`. [ran-deployed] 13. Gap 36 | Cosmetic | DO writer |
| Same dest used for two folders | `folder=…/review-loop&name=review-c1` where `review-c1` holds another folder | With gate: `SKIPPED`. Without: `deleted ["big sheet.xlsx"]`. [ran-deployed] 18. Gap 29 | Degrades | Spike code |

### What rclone does with odd Drive content

| Hole | Test | Result | Severity | Affects |
|---|---|---|---|---|
| Dangling shortcut | Shortcut whose target was permanently deleted; sync | `Failed to copy: … can't read dangling shortcut`, `exit 1`, and from then on `not deleting files as there were IO errors`: `deleted 0` with `'-': 4` pending. [ran-deployed] 02, 04. **Fixed** with `--drive-skip-dangling-shortcuts` (10). Gap 26 | Degrades | VM tool |
| File and folder with the same name | `both` (file) and `both/` (folder) | `names/both.….rcpart: partial file rename failed`, `exit 1`, deletions off. [ran-deployed] 02, 10. Open. Gap 26 | Degrades | VM tool |
| File replaced by a same-name folder | Trash file `swap`, create folder `swap` with a child | `mkdir …/names/swap: not a directory`, `exit 1`, `deleted 0`: stuck on every sync. [ran-deployed] 11. `deletebefore=1`: `exit 0 copied 1 deleted 5` (12). Open by default. Gap 26 | Degrades | VM tool |
| `--delete-before` when the source folder is missing | Rename the synced folder, tick with `deletebefore=1` | `exit 3 … deleted ["review-scratch moved in.txt"]`: a root-level file was removed from the disk. [ran-deployed] 13 step 2. Reason it is not the default | Degrades (if adopted) | VM tool |
| Three files with one name | Three `trip.txt` | One on the disk (5 bytes, the third); listed in `duplicates`. [ran-deployed] 02, 14 | Known (gap 11) | Every path |
| Two folders with one name | Two `dupdir`, each with a file | `Duplicate directory found in source - ignoring`: the second folder's file is missing and was not in `duplicates`. [ran-deployed] 02. **Fixed** reporting only. Gap 27 | Degrades | Every path |
| Names differing only in Unicode normalization | `café norm.txt` in NFC and NFD | One on the disk; listed as a duplicate. [ran-deployed] 02, 14. Gap 27 | Degrades | VM tool |
| Names differing only in case | `Case Only.txt`, `case only.txt` | Both on the disk. [ran-deployed] 02 | None found | – |
| Google Doc `Clash` next to a file `Clash.md` | Sync with `export=md,…` | One `Clash.md` on the disk: 24 bytes, the Doc's export; the real file (35 bytes) is missing. Listed as a duplicate. [ran-deployed] 02, 14. Gap 27 | Degrades | Every path |
| File named `*.rcpart`; folder named `.tools` | `notes.rcpart`, `.tools/in tools.txt` | Neither on the disk, no notice, and `verify` skips them too (our excludes). [ran-deployed] 02, 14. Open. Gap 27 | Degrades | VM tool |
| Forms, Apps Script, Sites, Drawings | Empty files of each type | Drawing → `native drawing.pdf`. Form, script and Site: not on the disk and not even listed. [ran-deployed] 02. Gap 27 | Degrades | Every path |
| Shortcut to a folder | Shortcut to `review-target` | Followed: `shortcuts/link to folder/in target.txt` copied. [ran-deployed] 02 | Known (gap 13) | VM tool |
| Shortcut loops | A folder shortcut to itself; two folders pointing at each other | `Ignoring folder shortcut as it points to an ancestor directory creating a loop`, `exit 0`. [ran-deployed] 05, 06 | None found | – |
| `/` in a Drive name | `a/b slash.txt` | On the disk as `a／b slash.txt` (full-width slash). [ran-deployed] 02 | Cosmetic | VM tool |
| Names over 255 bytes | 100 CJK characters + `.txt` (304 bytes); 254-character Doc + `.md` (257 bytes) | Both written; the disk accepted them. [ran-container] `ls names … wc -c`: `257`, `304` | None found | – |
| Name `.. ` (dot dot space) | Sync | Written as a file with that name. [ran-deployed] 02 | None found | – |
| Export over 10 MB | 15 MB CSV uploaded as a Sheet; `files.export`; then sync | `files.export`: `403 … exportSizeLimitExceeded`. rclone: `copied ["big sheet.xlsx"]`, 13,422,014 bytes, through `docs.google.com /spreadsheets/export`. [ran-deployed] 15 | None found (one Sheet) | – |
| Modtime fidelity | `rclone lsjson` on Drive against `find -printf` on the disk | Equal to the millisecond for 12 of 12 comparable files, 2 of them exports. [ran-deployed] 14 | None found | – |

### Verification, bookkeeping, concurrency, limits

| Hole | Test | Result | Severity | Affects |
|---|---|---|---|---|
| `verify` cannot check Google-native exports | Overwrite an exported `.md` and an ordinary file on the disk, keeping mtimes; `verify=1` | Ordinary file: `md5 differ`. Export: counted in `18 matching files`; `3 hashes could not be checked`. [ran-deployed] 16. Gap 30 | Degrades the claim | VM tool |
| Files table against the disk | `GET /d-files` against `sha256sum` after the same overwrite | Paths equal (19 of 19); `sha256 differs: ['names/Case Only.txt', '…/target doc.md']`. On gd, 315 of 317 rows have a SHA-256. [ran-deployed] 16, 21. Gap 30 | Cosmetic | VM tool |
| Concurrent `/d-psync` calls | Start one, start a second 2.5 s later on another dest | Before: the first returned HTTP 200 with `exit -1 … "exec failed: stopped by user"` and an empty dest. [ran-deployed] 17. **Fixed**: the second gets `busy: True`. Gap 28 | Degrades | Spike code |
| DO restart during a sync | `wrangler deploy` 30 s into a 150 s sync | The DO was **not** restarted: the request finished on the old code, which kept serving for about 5 minutes after the deploy. [ran-deployed] gap 33. So a restart was not tested | Cosmetic | Any DO |
| Exec stdout over 4 MiB | `head -c 5000000 … ; echo '{"event":"rclone",…}'` in one exec | `exitCode 0 stdout bytes 4194304 tail has rclone event False`. [ran-container] 19. The DO then uses the exec's exit code as rclone's ([source]). No sync that large was run. Gap 32 | Degrades at scale | VM tool |
| Failing syncs cost three attempts | Any sync with an error | `Attempt 1/3 … 2/3 … 3/3`; 2,955 units against 925 for the same tree without errors. [ran-deployed] 03, 16 | Cosmetic | VM tool |
| Harness after the fixes | `contract/run.ts d …` | All nine checks and four gates `PASS`. [ran-deployed] `d-20261209T115130Z.json` | – | – |

## 2. Not tested, and why

- **Drive 403 and 429.** None occurred, and provoking them would mean burning the account's quota. rclone's behaviour under rate limiting is unverified here.
- **A DO restart in the middle of a sync.** The deploy did not restart the instance (gap 33), and there is no other way to kill it from outside. The `d_inflight` recovery path is therefore still unexercised in Spike D.
- **Disconnect on the real account.** Forbidden for this pass. Only its purge step was fixed and run, through `/d-purge`.
- **A real sync large enough to pass 4 MiB of stdout** (gap 32). It would need several thousand files; only the truncation itself was run.
- **Exports over 10 MB for Docs and Slides.** Only one Sheet (13.4 MB) was tried.
- **Google My Maps and Jamboard files.** Drive returned `500 Internal Error` on creating them through the API.
- **Paths longer than 4,096 bytes**, and `--no-unicode-normalization` for the NFC/NFD pair.
- **A deny-by-default egress policy** with an allow rule for `*.googleusercontent.com` (gap 15 remains untested).
- **rclone's process memory** in the leak search, and the shared-client hazard (gap 35), which is from code reading only.
- **A change that lands during a walk.** The token is taken before the walk by design; no test forced a change mid-walk.
- **Trashing the synced folder with the fixed gate.** Run only with the old gate code (HTTP 500, nothing deleted).
- **`--delete-before` together with `--track-renames`**, and `--drive-root-folder-id` as a way to follow a renamed folder.
- **Shared drives, OneDrive, the 7-day token expiry, `drive.file` with the Picker.** Unchanged from `d.md`.
- **The harness routes** (`/run`, `/report`, `/reset`, `/src`, `/tree`, `/echo`) are still open by design. `/reset` purges only `spike-d/harness`. Not attacked further.
- **Admin-key comparison** is a plain string compare (not constant-time). Not attacked.

## 3. Claims in `d.md` and `gaps.md` that are overstated, wrong or unsupported

| Claim | Where | What the evidence says |
|---|---|---|
| "Every run was hash-verified against Drive" | `d.md` summary | 4 of the 14 `d-gdrive-*` raw files contain a check. In each, `4 hashes could not be checked`: the Google-native exports are compared by presence only (gap 30) |
| "317 of 317 files equal by `rclone check` (Drive MD5 vs disk)" | `gaps.md` Works | 313 by MD5, 4 unchecked; and the folder holds 318 files, one skipped as a duplicate |
| `D_ADMIN_KEY` "gates the admin routes" | `d.md` Code | `/d-files`, `/d-sync`, `/d-purge`, `/d-stats` were open (gap 21). True after the fix |
| Disconnect is "built: … revokes, deletes the token, purges the copy, then lists to confirm" | `d.md` §4, `gaps.md` 9 and Pending | It would have thrown at the purge, after revoking and deleting the token (gap 22). Still never run end to end |
| "A Google Doc edit reaches the disk as Markdown about 6 s after the edit" | `d.md` summary | One measurement in which the feed had no lag. Gap 17 in the same log records lags up to about 40 s; this pass waited 60–75 s before each tick and did not measure the lag |
| "an idle tick costs 100 quota units" | `d.md` summary, §3 | Per page. A tick with 58 changes took 2 pages (200 units), far below the 1,000-per-page the scaling note assumes |
| Gate "runs rclone only when a change touches a recorded file ID or a recorded folder ID" | `gaps.md` change gate | Folder IDs were only matched as parents, not as the changed item (gap 23); true after the fix |
| "Async, cancel: … cancel on DO restart" | `d.md` §1 | No Spike D run restarts the DO; inherited from Spike C. The same mechanism cancelled live syncs on a second call (gap 28) |
| "Google's export limit is 10 MB per file …; not hit here" | `d.md` §3 | The limit is on `files.export`. rclone uses the export link and fetched 13.4 MB where `files.export` answered 403 |
| "Shortcuts are followed and become full copies" | `d.md` §3 | True for live targets. A dangling one failed every sync and stopped deletions (gap 26) |
| Check 9 "files table equals disk" as the property that matters | `d.md` §2 | Holds for path, size and mtime. The SHA-256 column goes stale after a same-mtime overwrite, and 2 of 317 gd rows have none |
| "Real-account entries are pending until Google and Microsoft OAuth clients exist" | `gaps.md` header | Stale sentence; replaced |

Claims checked and supported: brokered sync keeps the token out of the VM (now on real Drive, 20); modtimes to the millisecond (14); odd names arrive verbatim (02); the arithmetic for 12 GB in 4 minutes, $68 a month and 120,000 units a minute.

## 4. Fixes made

All small, in `app/worker/src/index.ts`, `src/command.ts` and `vm/rc.sh`; each is marked `Review fix` or `Review test` in the code. Deployed (version `b2b9b67c`).

| Fix | Before | After |
|---|---|---|
| Admin key on `/d-sync`, `/d-files`, `/d-purge`, `/d-stats` | listing of `gd` with no key (01) | `HTTP 403` (08) |
| `purgeDest()` for `/d-purge` and disconnect | `invalid path spike-d/sync/…` (07) | `{"purged":19}` (08) |
| Gate: a changed recorded folder is relevant | `ignored: ["native"]`, `SKIPPED` after a root rename (04, 06) | `relevantNames: ["dupdir", …]`, `["review-renamed"]` (13) |
| Gate: both halves of a shortcut ID recorded | `ignored: ["new in target.txt"]` (04) | relevant and copied (13) |
| Gate: page token kept when the walk did not exit 0 | `SKIPPED` with stale files (09) | `tokenNotAdvanced: "walk exit 3"` (13) |
| `--drive-skip-dangling-shortcuts` on by default (`skipdangling=0` turns it off), also passed to `verify` | `can't read dangling shortcut`, `exit 1` (02) | no such error (10, 12) |
| A second `/d-psync` is refused while one runs | first call `exit -1 … stopped by user` (17) | second call `busy: True` (17) |
| `duplicates` also lists duplicate folders, each path once | 12 repeated entries, no folder (02) | 3 entries (10) |
| `/d-agent` validates `name` | whole disk reachable (07) | `bad name` (08) |
| Test hooks only: `leak=1` (token search in the VM), `deletebefore=1` | – | 20, 12 |

Not fixed, on purpose (each needs a design choice): gaps 26 (b) and (c), 27, 29, 30, 31, 32, 35, 36. With the gate fix for failed walks, an unresolved gap 26 item now causes a walk on every tick instead of a silent skip.

Cost of this pass: about 150 Archil exec calls, about 45 Drive syncs of small folders, one 150 MB download and one walk of the 317-file folder.
