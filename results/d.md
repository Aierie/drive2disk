# Spike D: rclone in Archil exec, driven by the Durable Object

**Verdict: it works, on a deployed DO and a real Google Drive account.** An adversarial review (`results/d-review.md`) found and fixed real defects (open routes, a disconnect that would have failed half-way, gate misses, dangling shortcuts, concurrent syncs) and left open ones listed in `results/gaps.md` (gaps 21–36). Corrections from the review are applied below.

The DO owns OAuth, token storage and refresh, per-user state and scheduling. rclone runs in an Archil exec
microVM with the disk mounted and does each provider's API (listing, paging, retries, Google Docs export,
hashes, renames). The provider token can stay out of the VM entirely, through Archil's credential brokering.

- On the deployed DO, the nine-check harness passed 3 of 3 runs. [ran-deployed]
- A real Drive folder (317 files, Docs, Sheets, Slides, odd names, a 150 MB file) synced, re-synced and
  followed edits. Four runs were checked against Drive with `rclone check`: 313 files by MD5; the 4 Google-native exports by presence only (review, gap 30). [ran-deployed]
- With a small DO-side gate on Drive's changes feed, an idle tick costs 100 quota units per feed page
  (1 page when idle; 58 changes took 2 pages) and about 0.2 s. In one measurement a Google Doc edit reached
  the disk as Markdown 6.3 s after the edit; the feed itself can lag up to about 40 s (gap 17), so expect
  6 s to about a minute plus the tick interval. [ran-deployed]
- OneDrive is not exercised yet: the user chose to get Drive right first.

Tags:
- [ran-deployed]: the Worker `archil-spike-d` at https://archil-spike-d.example.workers.dev, DO class `SpikeD`.
- [ran-container]: this container driving real Archil exec.
- [docs]: with URL.
- [untested]

Gaps, by severity and by who they affect: `results/gaps.md`.
Raw evidence: `results/raw/d-*`.

## 1. Runtime: build on Archil serverless exec

| | (a) Archil exec, one shot per call (chosen) | (b) Archil persistent sandbox | (c) Cloudflare Container owned by the DO |
|---|---|---|---|
| rclone | Static binary kept on the disk (`spike-d/.tools/rclone-v1.76.0`, SHA-256-checked install). Start: about 0.27 s; whole exec 0.31 s [ran-container]. Fetched per run: 0.7–1.2 s. Official `rclone/rclone:1.76.0` image: 1.2–5.9 s queue, Alpine, no bash [ran-container] | Any OCI image; installed once [docs] | Our own image |
| Disk | Mounted (`/mnt/archil/d`, conditional mode), POSIX rename | Mounted | No mount: rclone's S3 backend to Archil's S3 endpoint. Spike A found rename is copy+delete there |
| Limits | 5 min per command, 100 KiB command, 4 MiB stdout [docs](https://docs.archil.com/compute/serverless-execution.md). rclone's `--max-duration 240s` plus a DO loop handles long syncs | No per-command limit; 24 h session, 30 min idle pause [docs](https://docs.archil.com/reference/limits.md) | Up to 4 vCPU, 12 GiB [docs](https://developers.cloudflare.com/containers/platform/limits/) |
| Async, cancel | `async` start, execId persisted, cancel on DO restart (Spike C's client, copied; the restart path was proven in Spike C, not re-run in D) | Process API | DO starts and stops it |
| Credential | Brokering (`network.egress` transform) works per exec [ran-deployed] | Same firewall, updatable live [docs](https://docs.archil.com/compute/sandboxes/firewall.md) | Outbound intercept to a Worker entrypoint can inject headers [docs](https://developers.cloudflare.com/containers/configuration/outbound-traffic/) |
| Price | $0.05 per 1,000 calls [docs](https://docs.archil.com/administration/billing.md) | $0.055/vCPU-h + $0.020/GiB-h while running: $0.095/h at 1 vCPU, 2 GiB | Workers Paid includes 375 vCPU-min, 25 GiB-h; egress $0.025/GB past 1 TB [docs](https://developers.cloudflare.com/containers/platform/pricing/) |
| Status here | Built and measured | Docs only | Docs only. The Cloudflare token gets 403 on the Containers API |

- **Why (a):** a one-way periodic sync is short work. An idle tick needs no VM at all (the gate), a change
  tick is one to three execs, and exec bytes into Archil are free.
- **When (b) helps:** only for files too big to download in about 4 minutes. rclone does not resume a
  partial file across execs (gap 2), and at the 50 MB/s measured from Drive, about 4 minutes is roughly
  12 GB. It would also help for a long-running `rclone bisync` or `mount`. A sandbox left running costs
  about $68 a month, so it must be stopped between syncs.
- **(c) is not worth asking for Containers access now.** It gives up the mount and its rename semantics for
  nothing (a) lacks.

## 2. Mechanics, no account needed

**Stand-in source.** The Worker serves fixture trees for rclone's `http` backend (`/src/v1`, `/src/small`,
`/src/v2`), with sizes and Last-Modified, plus an auth-only copy (`/srca`) for broker tests.

**From the container, against real exec** [ran-container] `results/raw/d-mech-20261209T073909Z.json`:

| Case | Result |
|---|---|
| Fresh sync, 20 files incl. 97.7 MB | 20 of 20 SHA-256 match; rclone 1.1 s, exec 1.4 s (Spike C: 97.7 MB alone 1.2–1.4 s in VM) |
| Rerun | `copied=0`, `combined={"=":20}`, 0.4 s |
| `kill -9` rclone after 5 files, rerun | 20 of 20 match, no partial files left |
| Exec cancelled through the API at 1.5 s | `20967424 media/node-v22.12.0.tar.gz.8e443ff0.rcpart` left; rerun redownloads from 0, 20 of 20 match, partial gone |
| Source delete + rename + edit + add | Disk listing equals source, 19 of 19 match; rename is copy+delete by default, `Moved (server-side)` with `--track-renames` |
| Names with spaces, accents, CJK; zero-byte file | Correct |

**Machine-readable output.** `--use-json-log` gives one line per file (`Copied (new)`, `Deleted`,
`Moved (server-side) to:`). `--combined` gives `+ * = - !` per path, and `lsjson --hash --hash-type sha256`
gives the DO the files table. API calls are counted from `--dump headers`, which redacts Authorization.

**From the deployed DO** [ran-deployed]:

- **Nine-check harness**, 3 of 3 runs, all gates PASS, colo ORD:
  `results/raw/d-20261209T104121Z.json`, `…104158Z`, `…104227Z`.
  - The port: one `rclone copy` per batch from a per-batch tree the Worker serves (`/tree/<id>/`). `list`,
    `rename` and `remove` are rclone in one exec each; `get` reads S3 with the API key as a bearer token.
  - Check 3 (fresh 97.7 MB): 2.6–3.0 s end to end.
  - Check 8: rclone is killed (`kill -9`) inside the VM after the 10th copy; the DO keeps only rows whose
    SHA-256 the same exec proved.
  - The harness's "small put" and "100 MB" figures are not per-file times. rclone reports one time per
    batch, which the DO spreads evenly across the files. Use check 3's 2.6–3.0 s for the large file.
- **Which checks map:** all nine run.
  - Checks 4 and 5 (exec sees a put, the port sees an exec write) are trivially true, because every write
    is an exec.
  - The one that matters for D's real design is check 9 (files table equals disk; holds for path, size and mtime, while the SHA-256 column can go stale after a same-mtime overwrite, review). The real build fills its
    table from rclone's output and a listing (`providerSync`), not from per-file puts.
- **Whole-tree syncs from the DO** (`POST /d-sync`): fresh 2.5 s, rerun 1.5 s, v1→v2 with track-renames
  1.5 s. `results/raw/d-dsync-deployed-*.json`
- **Disk layout:** the DO never writes to the disk (Spike B's finding). Provider files go to
  `spike-d/sync/<name>/`, written only by the sync exec.

## 3. Provider integration (Drive measured; OneDrive from docs)

**Non-interactive config.**
- The DO writes a per-exec `rclone.conf` from its own OAuth state:
  - Drive: `type=drive`, `scope`, our `client_id`, `token` JSON.
  - OneDrive: `type=onedrive`, `drive_id`, `drive_type` (from Graph `/me/drive`, fetched by the DO at
    connect), `token`.
- rclone's own shared Drive client is retiring ("The shared client_id is being retired and will stop working
  during 2026", `rclone help backend drive`); we use our own.

**What enters the VM.** Two modes, both run on real Drive [ran-deployed]:
- **broker (default).** rclone gets `access_token: dummy-not-a-token` with no expiry, so it never tries to
  refresh. Archil's egress proxy **overwrites** the Authorization header for `www.googleapis.com` and
  `docs.google.com` [ran-container: `isStandin: true, isDummy: false`].
  - No credential in the VM: `procHits=0 envHits=0 fileHits=0` against the stand-in.
  - Doc exports redirect to `doc-*.googleusercontent.com`, which needs no header. A deny-by-default policy
    must allow it (gap 15).
- **vm.** A one-hour access token, with no refresh token and no client secret, in a mode-600 config.
  - When it expires, rclone stops with a fatal error and deletes nothing (exit 7).
  - The refresh token and client secret never leave the DO in either mode.

**OneDrive** [docs/source, from the research pass; untested here]:
- API calls go to `graph.microsoft.com`; downloads are pre-authenticated URLs on personal accounts, so
  brokering one host should suffice.
- For Business, rclone v1.76 needs a SharePoint-audience token per host (gap 6).
- "Shared with me" is unsupported by rclone (gap 4).
- Microsoft refresh tokens last 90 days and rotate; the DO stores the new one
  ([docs](https://learn.microsoft.com/en-us/entra/identity-platform/refresh-tokens)).

**Google Docs** [ran-deployed, rclone v1.76.0]:
- `--drive-export-formats md,xlsx,pptx,pdf`: Doc → Markdown, Sheet → `.xlsx`, Slides → `.pptx`.
- An edit is detected by modtime and re-exported; unchanged Docs are not.
- Markdown export is in rclone's changelog from v1.69.0 (research pass).
- Google's export limit is 10 MB per file ([docs](https://developers.google.com/workspace/drive/api/reference/rest/v3/files/export)). rclone uses the export link instead, which returned a 13.4 MB Sheet export where `files.export` answered 403 (review).

**Shared drives, shortcuts, shared files.**
- Shortcuts to live targets are followed and become full copies (gap 13). A dangling shortcut made every sync exit 1 and blocked deletions until the review set `--drive-skip-dangling-shortcuts` (gap 26).
- A file shared with the account syncs once the user adds a shortcut to it in the folder (gap 19).
- Shared drives (`--drive-team-drive`) were not exercised.

**Incremental sync.** Measured on 317 files in 7 folders:

| | Wall time | Drive units |
|---|---|---|
| First sync | 34.9 s | 64,115 |
| rclone re-walk, no change | 3.8 s | 715 |
| rclone re-walk after edit + rename + move + trash | 4.0 s | 1,115 |
| Gate, no change | 0.16–0.3 s | 100 |
| Gate + walk, one Doc edit | 6.3 s edit-to-disk | 1,215 |

- rclone itself never uses the changes feed in `sync` (research pass: `ChangeNotify` is mount-only), so the
  gate is ours: about 90 lines in the DO, plus one `lsjson` to record IDs after each walk.
- The feed lags by up to about 40 s (gap 17) and is account-wide (gap 12).
- Pace: about 10 files a second (pacer default 100 ms), about 120,000 units a minute, under Google's 325,000
  per user per minute (planner, relayed). No 403 or 429 seen.

## 4. Real accounts: what it took

- **Google: External + Testing, read-only scope.** The owner created the project with `gcloud`, then the
  consent screen and Web client in the console. The DO serves the consent link and callback; the refresh
  token lives only in DO SQLite. Setup file: `app/worker/SETUP-google.md`.
  - The consent screen showed the unverified-app warning.
  - Testing-status refresh tokens expire after 7 days
    ([docs](https://developers.google.com/identity/protocols/oauth2)). Google's new "Personal" user type
    avoids that, but is limited to the creator's account
    ([docs](https://support.google.com/cloud/answer/15549945)). Not tried yet.
- **Test driver.** A second, read-write token in a separate DO slot changes the source, so the sync could be
  tested without clicks: edits, a 150 MB upload, permanent delete, move out, new folder, shortcut. The sync
  itself never uses that token.
- **Not done:**
  - (done since) `drive.file` with the Google Picker: see "Timebox" below; it does not sync an existing folder;
  - disconnect on the real account (`POST /oauth/google/disconnect` revokes, deletes the token, purges the
    copy, then lists to confirm; the purge step threw until the review fixed it, gap 22; never run end to end);
  - OneDrive.

## 5. D against A (the DO talks to each provider itself)

| | A: DO-side integration | D: rclone in exec, DO as brain |
|---|---|---|
| **Drive, to a demo** | List with paging, changes feed with folder filtering, export, stream download into S3 PUT (multipart above 96 MiB), retries and backoff, duplicate names, shortcuts, hashes. About 700–900 lines, **7–9 h** | Done here: OAuth (≈150 lines), config, output parsing, gate (≈90 lines). Remaining **3–4 h**: cut spike scaffolding, schedule by DO alarm, a status page |
| **+ OneDrive** | Graph delta (its delta is folder-scoped, unlike Drive's feed), `downloadUrl`, QuickXorHash, throttling. **+4–6 h** | Azure app, config stanza (`drive_id`, `drive_type`), broker `graph.microsoft.com`; optional delta gate. **+1.5–2 h** |
| **+ Dropbox** | `list_folder/continue` cursors, content host, content hash. **+4–5 h** | Config stanza, broker `api.dropboxapi.com` / `content.dropboxapi.com`; rclone lists folder by folder. **+1–1.5 h** |
| **Rules out** | Bytes pass through the DO (CPU, 100 MiB body cap). Every provider quirk is ours to find | Files too big to fetch in about 4 minutes, without resume (gap 2). Behaviour is rclone's defaults unless we flag otherwise (duplicates, shortcuts) |
| **Two-way** | Possible, all custom | rclone `bisync` exists (untested); the problems in `gaps.md` apply to both |
| **Token exposure** | Token only in the DO | Only in the DO with brokering; the VM gets a dummy |

**Archil cost per sync**, realistic folder of 500 files, 2 GB, from the measured rates ($0.05 per 1,000 exec
calls; data into Archil free; storage $0.20/GiB-month active, $0.025/GB-month archive):

| | A | D |
|---|---|---|
| First sync | S3 PUTs from the DO: no per-request line on Archil's price list; Workers CPU and subrequests on Cloudflare | About 50–60 s of exec (500 files at ~10/s, 2 GB at ~50 MB/s): 1 sync exec + 1 listing + 1 ID listing = 3 calls ≈ **$0.00015**. Drive: about 100,000 units |
| No-change tick | 1 `changes.list` from the DO | Same with the gate: **0 execs, $0**, 100 units |
| Change tick | A few PUTs | 2–3 execs ≈ $0.0001 |
| Storage, either design | 2 GiB active ≈ $0.40/month, archive ≈ $0.05/month | same |

Archil spend for the whole comparison, read from `GET /api/billing/usage` at the end of the timebox (15:34 UTC): **$0.14** (2,659 serverless calls $0.13, active data $0.01, no sandbox hours, no data transfer; `results/raw/d-billing-usage-20261209-timebox.json`). Earlier, after D's first runs: **$0.04** of the $15
cap. That is 695 serverless calls ($0.03) and 0.028 GiB-months of active data ($0.01), with no sandbox
hours and no data transfer (`results/raw/d-billing-usage-20261209.json`). Spikes A–C had reached $0.02
with 398 calls.

## Hours to a demo

**Built in the timebox (9 Dec, until 16:00 UTC):** the scheduler and the page below. What remains for a recorded
demo is about 1 h: reconnect Google after the disconnect test, start the schedule, and record. Stripping the
spike-only routes is optional for a demo (they are admin-gated).

## Timebox (9 Dec 2026, 12:00–16:00 UTC): demo path

All run on the deployed DO unless marked otherwise.

| Item | State | Evidence |
|---|---|---|
| Scheduler: a DO alarm every 60 s; each tick asks Drive's changes feed (gate), walks only on a relevant change; `invalid_grant` pauses it and flags "reconnect" | **Running** [ran-deployed]. Idle ticks 142–216 ms, 100 units, no exec. A file created in Drive at 11:59:29 was on the disk after the 12:00:28 tick (9.4 s tick, 1,220 units). The `invalid_grant` path was exercised with a garbage refresh token swapped in for one tick: `kind: needs-reconnect`, schedule paused, reconnect flag set; with the real token put back, the next tick was `skipped` (100 units) and the schedule resumed (`results/raw/d-invalid-grant-*.json`) | page "Recent checks"; `appTick`/`alarm` in `src/index.ts` |
| Status page `/app`: connect/reconnect, sync now, start/pause, set folder (purges the old copy and gate state, the review's "one dest, two folders"), duplicates notice, recent checks with Drive units, disconnect | **Built and used** [ran-deployed]: login link, page, "Sync now" (`skipped in 213 ms`), "Start schedule". Disconnect button: not pressed | `src/app.ts` |
| Login: one-time link minted by an admin call, then an HttpOnly session cookie (7 days, path `/app`); form posts carry a token | Built and used [ran-deployed] | `appLoginLink`, `appRoute` |
| `drive.file` + Google Picker | **Tested, negative** [ran-deployed]. First run invalid (the token had merged scopes, gap 37, retracted). Valid run, granted scope exactly `drive.file`, control file outside the folder invisible: the API saw 5 of 11 children and rclone synced 3 of 318 files, only those our client had created (gap 38). An existing folder needs `drive.readonly` | `results/raw/d-picker-drivefile-valid-*.json` |
| Large trees: Archil cuts exec stdout at 4 MiB with exit 0 | **Fixed and verified** [ran-deployed]. 10,000 files: before, `sha rows 0`; after, the VM also writes the event stream to `spike-d/.runs/*.jsonl` and the DO reads it over S3 when the end marker is missing: `read spike-d/.runs/... (4659482 bytes; stdout was 4194304)`, `sha rows 10000`. rclone 159 s for 10,000 files (about 63 files/s) | `results/raw/d-scale-10000-*.json` |
| Concurrency: a stand-in `/d-sync` and a scheduler tick share the single in-flight exec record, so a tick could cancel the other's exec | Fixed in code (busy guard on `/d-sync`), deployed after the 20,000-file run | `src/index.ts` |
| Disconnect on the real account | **Run** [ran-deployed] after the owner approved in their chat (15:38Z), against a fresh copy `gd-disc` (318 files, 157 MB) so `gd` stayed for Spikes B and E: `google revoke HTTP 200`, `purgedFiles 318`, `filesLeftOnDisk 0`, `tokenRows 0`. Revoking one refresh token ended the client's whole grant: the test-driver token now gets `invalid_grant ... Token has been expired or revoked`, and the page shows Not connected. `gd` (318 files) remains, frozen; it is a deliberate exception for B/E and should be purged when they finish | `results/raw/d-disconnect-*.json` |
| Personal mode project, OneDrive | Not done (not supplied) | |
| Synchronous exec over about 2 minutes returns HTTP 524 from Archil's edge (gap 42) | Found; big-file path moved to async start + poll | `results/raw/d-bigfetch-resume-*.json` |
| 20,000-file first sync (gap 40) | First run: files all synced over 4 execs, but the table stopped at 16,853 of 20,000. **Fixed** with `limits.cpu_ms: 300000`: rerun reached 20,000 rows, all with SHA-256, and kept going after the HTTP caller disconnected at 300 s | Worker tail: `canceled /d-sync?set=many20000`; `/d-files` 20000 / 20000 |
| Files too big for one exec (gap 2) | **Prototype works** [ran-deployed]: curl Range resume across 3 execs for a throttled 150 MB file, MD5 equals Drive's, rclone then leaves it alone. **Wired into the scheduler** (threshold 4096 MiB; tested at 100 MB with a new 120 MB file: fetched in one tick with Drive's MD5, then its delete propagated) | `results/raw/d-bigfetch-resume-*.json` |

## Code

`app/worker/`:
- `src/index.ts` (DO, OAuth slots, `providerSync`, gate, test driver, harness port glue)
- `src/oauth.ts`, `src/command.ts`, `src/port.ts`, `src/source.ts` (stand-in trees)
- `src/exec-client.ts` (Spike C's, copied)
- `vm/rc.sh` (VM wrapper: sync, ls, hash, check, lsremote, moveto, deletefile, purge)
- `test/` (`mech.mjs`, `broker.mjs`, `gtest.mjs`, `gshared.mjs`, `psync.sh`, `rc.mjs`, `ex.mjs`)

Secrets on the Worker (names only):
- `ARCHIL_API_KEY`
- `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`
- `D_ADMIN_KEY`, which gates the admin routes (four routes were open until the review fixed them, gap 21) (local copy in the gitignored `.secrets/`)
- `D_STANDIN_TOKEN`, a random stand-in token used by the broker tests
