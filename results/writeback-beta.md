# Write-back to Drive (beta): a shared space copied one way to one Drive folder

The question: can the writable disks (shared spaces) sync back to Drive, and what would it take? The answer, then a
beta that is off unless `DS_BETA_WRITEBACK=1` and then turned on per space by the admin.

Tags as elsewhere in `results/`: [ran-local] run on this machine for this report; [ran-deployed] measured earlier on
the deployed service (cited); [docs] from Google's or Archil's documentation, not re-checked here; [untested] not run.
Nothing here ran against Google Drive, Archil or the deployed service.

## Verdict

**Feasible, as a one-way copy to one Drive folder the service makes. Built as a beta; the live path is [untested].**

- The smallest scope that works is `drive.file`: the service only ever needs the files it made itself, and those are
  exactly what `drive.file` covers. This repository already measured that on Drive: with a `drive.file`-only token,
  the files our OAuth client had created were listed and read, and nothing else was (gap 38 in `results/gaps.md`,
  [ran-deployed] 9 Dec 2026). `drive.file` is not a restricted scope, unlike the `drive.readonly` the Drive folders
  need, so it adds no verification or security-assessment burden [docs].
- What is not feasible with `drive.file`: writing into a Drive folder that already exists and holds other people's
  files (we could not see them, gap 38), and two-way sync. Both are out of the beta.
- Main risks, all [untested] until a live run: how fast an Archil exec VM uploads to Google (it bounds the file size),
  whether an exec's read-only mount sees a machine's writes promptly and without disturbing the writer, and what
  Archil charges for data leaving an exec VM.

## How "a directory that can't be changed" was read

The request was clarified as: "sync back to drive would designate a directory that can't be changed." The beta reads
it as **the destination is fixed**: write-back writes to exactly one Drive folder, made the first time write-back is
turned on for that space, and that folder never changes. Turning write-back off and on again goes on in the same
folder; there is no route or button to point it elsewhere; for another destination, make a new space. If the folder
is deleted or put in Drive's trash, write-back stops with a message and never makes another.

Two other readings, so that nothing is guessed silently:

- **"The Drive copy can't be changed by people in Drive."** The beta goes part of the way: every round undoes changes
  made in Drive to our files (an edit is overwritten with a new revision, the old one stays in Drive's version
  history; a rename or move is put back; a file trashed in Drive is sent again). Between rounds (10 minutes) people can
  still change them, and files people add to the folder in Drive are left alone (under `drive.file` the service cannot
  even see them). Drive can lock a file's content (`contentRestrictions.readOnly`) [docs]; the beta does not use it.
  It would cost two extra calls per update (unlock, write, lock) and is [untested].
- **"A directory inside the space is the one that syncs."** Not built. It would be a path filter on the listing; the
  rest is unchanged.

## What the code already had

- `src/oauth.ts`: the sync's scope is `drive.readonly`. `GOOGLE_RW_SCOPE` (full `drive`) is used only by the test
  driver slot `google-rw` (`/d-gwrite`, development routes only).
- The `google-file` slot (`src/index.ts`, `oauthLink`, `/app/picker`, `/app/picked`, `/d-drivefile-visible`) holds a
  `drive.file`-only token for the **Google Picker spike test** that produced gap 38. All its routes are development
  routes (`DS_DEV_ROUTES=1`). The product does not use it. The beta does not reuse it either: it has its own slot,
  `google-wb`, so a Picker test grant never becomes the write-back grant, and the two can be told apart.
- Grants of one OAuth client: several refresh tokens (`google`, `google-rw`, `google-file`) were held side by side
  [ran-deployed]. Asking for `drive.file` without `include_granted_scopes` gives a token with only `drive.file`
  (gap 37 found that the parameter merged earlier grants in; it was removed). **Revoking any one token ends every grant
  of the client** (results/d.md, "Disconnect on the real account", [ran-deployed]). So turning write-back off must
  never revoke its token, or every Drive folder would stop too; it does not. "Disconnect Google" on the admin page
  already revokes and forgets every `google%` slot, the write-back slot included (`revokeGoogleGrant`, code reading).
- Spaces (`src/folders.ts`): `kind = 'space'`, a disk of their own, never synced, no store. Machines mount them
  read-write (native client or rclone over S3). The admin guide says they have "no backup and no undo".
- Exec next to a disk: the Drive sync's publish step already mounts a folder's own disk in an exec as a second disk
  (`extraDisks`), and brokers the Drive token through the exec's egress policy so the VM gets a dummy. The beta reuses
  both patterns, with the space mounted **read-only**.
- Archil facts that shape the design: a synchronous exec over about 2 minutes gets HTTP 524 (gap 42, so start + poll);
  exec stdout is cut at 4 MiB (gap 32, so the listing is capped); an S3 PUT silently beats an exec that holds the file
  open, and an exec edit can leave the S3 ETag stale (results/a.md T23, T25), so the space is listed by `stat()` in an
  exec, not by S3 ETags.

## Design

### Direction and what each change does

One way: the space is the truth, the Drive folder is its copy.

| On the space | In Drive |
|---|---|
| New file | Uploaded (resumable upload: Drive shows the whole file or nothing) |
| File changed (size or mtime) | A new revision of the same Drive file (same ID, link and sharing) |
| File deleted | Our file goes to Drive's trash (recoverable there for 30 days [docs]) |
| File renamed or moved | The new path is uploaded, the old one trashed (no rename detection: a renamed big file is sent again) |
| New directory, empty or not | A Drive folder |
| Directory deleted | Its files are trashed; **folders are never deleted** (they may hold files people added in Drive, which we cannot see) |
| A file still being written (mtime younger than 60 s by the VM's clock) | Waits for a later round |
| A file that changes while it goes up | Re-checked by `stat()` after the upload; sent again next round |
| Link, socket, device, name that is not UTF-8 | Refused, listed on the admin page with the reason |
| Lock and swap files (`~$x`, `.~lock.x#`, `.x.swp`, `*.partial`, `.DS_Store`) | Ignored |
| File over 2 GiB | Refused (the beta's limit; see "Large files") |
| More than 50,000 entries | The round stops: too many for the beta (exec stdout limit) |

| In Drive (to our files) | Next round |
|---|---|
| Edited (new bytes) | Overwritten from the space, counted as a conflict on the admin page; Drive's version history keeps the edit (for files that are not Google Docs, 30 days unless marked to keep [docs]) |
| Renamed or moved | Put back |
| Trashed or deleted | Sent again as a new file |
| A folder of ours trashed | Made again, its files sent again |
| A file a person added | Never seen, never touched (`drive.file`) |
| The destination folder deleted or trashed | The round stops and says so; nothing is written anywhere else |

**Google Docs, Sheets and Slides.** Write-back uploads bytes and never converts, so a `.docx` stays a `.docx` (Drive
opens it in Office compatibility mode). A Google-native file cannot be overwritten with bytes; one of ours could only
become one by a conversion we never ask for, and if Drive ever lists one, the planner refuses it with that reason.

**Deletions held back.** If a round would trash at least 10 files and more than a quarter of what we sent, or would
trash anything while the listing is empty, the deletions wait and the admin page says so, with "Allow them once". A
space that looks emptied is more likely a disk that was not there than a person deleting everything.

**Lost answers.** Every file and folder we make carries `appProperties` (`d2dSpace`, `d2dPath`: a 64-bit hash of the
space path, plus size and mtime). If an upload's answer is lost, the next round finds the file by its tag and takes it
back (no duplicate), then sends its bytes again into the same file, because a lost answer may also have hidden a torn
upload (the model test found that case, below). An unclaimed file of ours whose path is gone is trashed like any
deletion. The destination's ID comes from Drive's `generateIds` and is written to the row before the folder is made,
so a lost create is made again under the same ID (Drive answers 409), never as a second folder.

### One round

Every 10 minutes per space (the Durable Object's alarm, `src/wake.ts` gets a fifth source), or "Copy to Drive now":

1. `files.get` on the destination: present, a folder, not trashed. Never replaced.
2. An exec with the space's disk mounted read-only at `/mnt/archil/s` runs `vm/wb-list.py`: names, sizes, mtimes, the
   VM's clock. It reads no bytes and writes nothing.
3. `files.list` on `appProperties has { key='d2dSpace' and value='<space>' }`: what Drive holds of ours.
4. `src/writeback-plan.ts` plans (pure; the model test runs it).
5. Folders, moves (put back) and trashes are made from the Durable Object. Files go up from an exec that mounts the
   space read-only and runs `vm/wb-upload.py` (resumable upload, 32 MiB chunks, a status query after a 5xx; at most 3
   upload execs of 200 s per round; the rest waits). The token is added by the exec's egress policy for
   `www.googleapis.com` only; the VM sends a dummy bearer and prints no URL (a resumable session URI is itself a
   credential for that upload).

Before every change in Drive the round reads again that the space exists, is not being deleted, and that write-back is
still on. A space being deleted therefore never trashes anything in Drive; when it is gone, its write-back rows go and
**its Drive folder stays**: for a space, which has no other copy, the Drive folder is then the backup.

A round holds a lease in its row (renewed before each exec, longer than an exec's 300 s limit), so a restart of the
Durable Object never runs a second round beside one whose exec is still uploading.

### What the machines see

Nothing changes for them: their mounts, credentials and guard are untouched, and write-back only reads the disk,
through an exec's read-only mount. [untested]: whether an exec's read-only mount of a disk that machines are writing
through Archil's native client recalls their delegations (a flush, a pause); and how soon the exec sees a write a
machine has not closed yet. Writers using rclone over S3 upload whole files when they close them.

### Failure reporting

`GET /admin/api/state` carries `writeback` (null when the beta is off). The space card shows: the Drive folder (a
link, "fixed"), copying now or when it last copied, files in Drive and files sent since it was turned on, the last
round (new, updated, to Drive's trash, moved back, edited in Drive and overwritten, still being written, next round),
the refused files with their reasons, held deletions with "Allow them once", the last error, and a warning when the
grant is missing (Google was disconnected) or broader than `drive.file`. A failing round backs off from 1 to 30
minutes.

### Quotas and costs

- **Archil exec** ($0.05 per 1,000 calls, results/d.md): one listing exec per round, so an idle space costs 144 calls a
  day, about $0.007 a day or $0.22 a month; a round with changes adds 1 to 3 upload execs. Raising the interval, or a
  cheap change check before the listing, would cut the idle cost. Data leaving an exec VM for Google: price not
  checked [untested].
- **Drive API**: 2 calls per idle round (files.get, files.list per 1,000 items), plus one per folder, move or trash,
  and one plus one per 32 MiB chunk for each upload. Far below the default per-user limits [docs].
- **Drive itself**: the files count against the Google account's storage; "Drive storage is full" stops the batch and
  shows on the page. Google limits uploads to 750 GB a day per user [docs].
- **Large files**: the beta refuses files over 2 GiB, and an upload that does not finish within its exec starts again
  next round (no resume across execs). How fast an exec uploads to Google is not measured [untested]; the Drive sync
  downloaded at about 50 MB/s (results/d.md). If uploads are much slower, a big file fails every round with "the upload
  exec ended without a result": lower the limit, or keep the session URI on the row and resume across execs.

### Security notes

- Whoever may write a space now also puts files into the admin's Drive: they use its storage, and Drive's own scanning
  applies. The folder is private to the Google account until the admin shares it.
- A writer whose access was revoked can still write for several seconds (admin guide, RUNBOOKS.md); what they wrote is
  copied to Drive like anything else. Drive's revisions and trash keep the earlier state.
- The token: as for the Drive sync, it stays in the Durable Object and in the exec's egress policy; the VM never has
  it (checked locally, below).

## What was built

| File | What |
|---|---|
| `app/worker/src/writeback-plan.ts` | The planner: pure, no imports |
| `app/worker/src/writeback.ts` | Turn on (consent, destination), off, now, allow deletions; the schedule; one round; the admin view |
| `app/worker/vm/wb-list.py` | Lists the space (stat only) in the exec |
| `app/worker/vm/wb-upload.py` | Resumable uploads from the exec |
| `app/worker/src/index.ts` | `DS_BETA_WRITEBACK`; the `Writeback` object only when it is "1"; wake source; alarm; `google-wb` consent (drive.file) and its callback; `writeback` in the admin state; the route |
| `app/worker/src/routes.ts` | `POST /admin/api/spaces/:key/writeback`, auth `admin token` (and `docs/reference/http-routes.md` regenerated) |
| `app/worker/src/access-page.ts` | The space card's write-back block and menu items |
| `app/worker/test/writeback.test.ts` | Planner cases, the model, two mutants |
| `app/worker/test/writeback-e2e.test.ts` | The real class and scripts against a fake Drive on 127.0.0.1 |
| `app/worker/test/writeback-local.mjs` | The Worker's wiring under `wrangler dev --local`, beta off and on |

Nothing was changed in `src/access.ts`, `src/folders.ts` or `reader/`. Tables of its own: `wb_spaces` (one row per
space, the destination's ID written once), `wb_files` (what we sent), `wb_dirs` (the folders we made).

## How it was tested [ran-local]

| Check | Result |
|---|---|
| `npx tsc --noEmit -p .` | clean |
| `bun test test/writeback.test.ts` | 14 pass, 0 fail. 11 cases; the model at 500 runs (default); two in-test mutants, each caught |
| Model, more runs: `WB_RUNS=5000` and `WB_RUNS=3000` | 0 failures. Coverage over 3000 runs: 30,108 new uploads, 5,394 updates, 1,340 uploads over a Drive edit, 15,964 trashes, 2,946 rounds with held deletions, 13,364 rounds with files still being written, 3,528 moves back, 1,563 file and 1,650 folder adoptions, 1,676 torn uploads, 2,756 lost upload answers, 2,047 lost folder answers |
| Planted bug: a copy of the planner that no longer puts back a file renamed in Drive (the name check dropped), run with `WB_PLANNER=<copy>` | **Caught by the model: 32 of 500 runs failed** ("after quiet, b.md: Drive has undefined ... Drive still has b.md (renamed)"). The 11 cases passed with the bug: their rename case also moved the file to another folder |
| What the model found while it was written | A real bug: an upload that was both torn and lost was adopted on trust of its tags, and the torn bytes stayed in Drive. Fixed (adopted files are always sent again) |
| `bun test test/writeback-e2e.test.ts` | 10 pass, 0 fail, 59 expect() calls (scenario below) |
| `node test/writeback-local.mjs` | 8 of 8 checks pass |
| `python3 test/reader-cut.py` | exit 0, 60 pass, 0 fail (same as before the change) |
| `node test/mcp/local-e2e.mjs <scratch>` | exit 0; its results.json is identical to the run before the change except one random pairing ID |
| `npx tear test test/tear/access.tear.ts --runs 300` | PASS, 300/300, 0 failed (3600 steps), 3 min 36 s; the same as before the change (300/300) |
| `npm run docs -- --check` | the pages match the code; one problem that predates this branch and is not about write-back: `/me/api/end` is matched in `src/mcp.ts` with no row in `src/routes.ts` |

The model (`test/writeback.test.ts`): a space and a Drive folder change at random over 14 steps: people write, delete,
rename (keeping mtimes), make directories, keep writing a file, and delete most of the space; in Drive people edit,
rename, move and trash our files and add their own (invisible to the app). Each round lists both sides, plans, and
applies the plan the way `src/writeback.ts` does, with faults (lost answers, torn uploads). Checked every round: nothing
not ours touched; nothing made outside the destination; no folder trashed; nothing sent while being written; nothing
still on the disk trashed; no deletions over the guard without the admin; the destination itself never changed. Then
quiet (time passes, the admin allows held deletions): our files in Drive must equal the space's, path for path and
byte for byte.

The end-to-end test (`test/writeback-e2e.test.ts`) runs the real `Writeback` class and the real Python scripts
(python3 here in place of an exec VM) against a fake Drive that speaks generateIds, files create/get/patch/list with
appProperties (in pages of 3), and resumable uploads (308 between chunks; a 503 on a chunk, resumed after a status
query; 256 KiB chunks so a 700 KiB file takes 3). In order: without a grant, turning on answers a consent link and makes
no Drive call; a broader scope is refused; the first round copies a file, a 3-chunk file byte for byte, a nested file
and an empty folder, ignores a lock file, refuses a link and a non-UTF-8 name, and leaves a file still being written;
the access token is never in an exec command, the listing exec gets no token, the scripts send only the dummy bearer,
and no session URI is printed; a person's own file in the destination is untouched while an edit on the space becomes a
new revision of the same file, an edit made in Drive is overwritten (counted), a deletion goes to the trash and the
finished file goes up; a rename in Drive and a trashed folder are put back; off and on keeps the same destination (no
second generateIds, one root folder); a trashed destination stops the round and nothing is written elsewhere, and
restoring it resumes; most of the space deleted holds the deletions until allowed, and folders stay; a space being
deleted drops its rows and leaves Drive exactly as it was; the admin page's script parses.

## Not tested [untested]

- Everything against real Google Drive: the consent, the `drive.file` token on `generateIds`, create with a chosen ID,
  `appProperties` queries, resumable uploads, moves, trash, the error reasons as Google words them.
- Everything in an Archil exec: the space mounted read-only beside the main disk, python3 and the scripts there, the
  egress policy adding the token for uploads (the upload host is `www.googleapis.com`, which the Drive sync's policy
  already covers), upload speed, the 300 s limit with a big file.
- The Durable Object's alarm running a round through `ctx.waitUntil`, and the lease across a real restart.
- What a machine writing through the native client notices, if anything, while an exec reads the disk.
- Archil's price for data leaving an exec.

## To try it live (the user's steps; nothing here was done)

1. **Google Cloud console**, the project of the OAuth client: **Data access** must list
   `https://www.googleapis.com/auth/drive.file` (SETUP-google.md already asks for it beside `drive.readonly`). If the
   app is in **Testing**, the Google account that will own the copies must be a test user.
2. **Deploy with the beta on**: set the Worker variable `DS_BETA_WRITEBACK` to `1` (for example
   `--var DS_BETA_WRITEBACK:1` on the deploy, or under `vars` in `wrangler.jsonc`). No new secret is needed.
3. **Admin page**, **Shared spaces**: on a test space (synthetic files only), open its **⋯** menu, choose **Write back
   to Drive (beta)…**, read the confirmation and press OK.
4. **Google's consent screen**: it asks for one permission, to see, edit, create and delete only the Drive files this
   app uses ("drive.file"). Choose the account, press **Continue** / **Allow**. Back on the admin page: "Write-back is
   on. The space is copied to the Drive folder "<space> (drive2disk space)"."
5. Press **Copy to Drive now** (or wait up to 10 minutes) and open the folder from the link on the card.
6. Worth recording, in this order: the first round's time and files; a 100 MB and a 1 GB file (upload speed from the
   exec, and whether 1 GB finishes within one exec); an edit on the space (same Drive file, new version); an edit in
   Drive (overwritten, the card counts it); a delete (in Drive's trash); deleting most files (held, then **Allow them
   once**); a file kept open and written by a machine during a round (waits, then goes); whether a machine writing the
   space notices anything while a round runs; Archil's billing for the exec calls and any data-transfer line.
7. To stop: **Turn off write-back** in the space's menu. The Drive folder and files stay. Do not remove the app's
   access in the Google account to stop write-back: that ends every grant of the app, and every Drive folder stops
   syncing too.
