# Drive folder to searchable store, end to end: one click per folder

**Verdict: it works on the deployed Worker and a real Google Drive account.** You paste a folder link and click once.
The folder is copied onto the Archil disk, its text is extracted (OCR included), and it is kept in sync every minute
with nothing else to do. Each further folder is one more paste and click, and works while another folder is still
syncing. One index file on the disk lists every folder with its freshness, and every store's `status` and `search`
say "in sync with Drive as of <time>". No Cloudflare AI or agent code is involved: a Durable Object schedules, and
rclone plus `drivesearch.py` run in Archil exec VMs.

Tags:
- [ran-deployed]: the Worker `archil-spike-d` (https://archil-spike-d.example.workers.dev), DO class `SpikeD`,
  version 258b055d (the engine itself is unchanged since de86f0d3).
- [ran-container]: this container driving real Archil exec and real Drive.
- [ran-cloud]: Claude Code cloud sessions started from this session, one per eval task (vouchbench harness).
- [docs]
- [untested]

Raw evidence: `results/raw/dse2e-*`. Code: `app/worker/src/folders.ts` (the engine), `folders-page.ts` (the
page), `drivesearch/` (extraction and search, run unchanged inside the VM).

## 1. The one-click product

### From click to ready [ran-deployed]

A real browser (Playwright, Chromium) on the deployed page, 2026-12-11. Evidence:
`raw/dse2e-oneclick-20261211T1037Z/` (event log, screenshots, the DO's folder records).

| Folder | Files | Clicked | Ready after the click | Where the time went |
|---|---|---|---|---|
| A, `corpus` copy (editable, My Drive) | 2,041 (2,117 Drive items with folders) | 10:37:26Z | **437.8 s** (7 min 18 s) | listing 6.2 s, copying 399 s in 4 rounds, extraction about 33 s |
| B, `ds-demo-b` | 8 (6 memos, a receipt, a Google Doc) | 10:37:56Z, while A was copying | **6.7 s** (9.6 s as the browser saw it) | listing 2.2 s, copying 3.2 s, extraction under 1 s |

- Nothing was done after each click. The page polled every 2 s and showed the progress phases: checking the folder,
  listing, copying with counts and round, reading the text. Each folder ended at "Ready", showing:
  - files (2,041 searchable copies of 2,041 Drive files: 32 read by OCR, 788 plain text, 1,221 PDF text);
  - skipped items with reasons (none here; the lab folder below shows the reasons);
  - the store path on the disk;
  - "In sync with Drive as of", "Last synced", the first-sync time, and auto-sync on (every 60 s).
  Screenshots `03-ready-…` and `04-ready-…`.
- A's 7 minutes are almost all rclone copying from Drive (about 5 files per second). Extraction of 2,041 files took
  about 33 s.
- Neither folder cancelled or overwrote the other (gaps 28, 29, 41):
  - each folder has its own job, its own exec client, its own in-flight exec ID and its own store;
  - B was added, synced and became ready while A's copy round was running;
  - A finished with every file.

### An edit in each folder reaching search, with auto-sync alone [ran-deployed]

`drivesearch/eval/edit_reach.py`: change a file through the Drive API, then poll `drivesearch.py search` on the disk
(read-only exec, as an agent would) until the new marker is found. A random wait of up to 40 s before each change
puts it at a random point of the 60 s schedule. Evidence: `raw/dse2e-oneclick-edits-20261211T1040Z.jsonl`.

| Folder | Change | Searchable after |
|---|---|---|
| B | edit a text file | 42 s |
| B | edit a Google Doc (searched as its Markdown export) | 26 s |
| A (2,041 files) | edit a text file | 56 s |
| A, after B was removed | edit a text file | 42 s |

- A sync after a change in A took 18 s in total: listing 5.3 s, copying 5.2 s, extraction about 7 s. Unchanged files
  are not extracted again.
- Earlier, on the single-folder service with the same 60 s schedule: 12 jittered add, edit, rename, trash and delete
  changes reached search in 21.5 to 68.3 s, median about 56 s
  (`raw/dse2e-latency-jitter-20261211T1017Z.jsonl`).
- Expect up to about 60 s for the tick, plus the Drive change feed's own lag (up to about 40–60 s, gap 17), plus the
  sync itself.

### One feed read per tick for all folders (gap 12) [ran-deployed]

Every tick takes one access token and reads the account-wide change feed once. It then matches each change's file ID
and parents against each folder's inventory of file and folder IDs, and starts a sync only for the folders it
touches. The DO records each tick; all 10 recorded ticks across both folders show `feed.calls: 1`
(`raw/dse2e-oneclick-20261211T1037Z/ds-folders-after-*.json`). An idle tick took 0.3–0.6 s with no VM.

One redundant sync was seen. B was synced again at 10:45:28 with nothing to copy, most likely a late feed entry for
the Doc edit made at 10:42. It is harmless, and it is counted in the tick record.

### Removing one folder [ran-deployed]

B was removed from the page (Remove, then a confirmation). Evidence: `raw/dse2e-oneclick-20261211T1037Z/remove-events.jsonl`,
`a-before-remove.txt`, `a-after-remove.txt`, `oauth-*-remove.json`, `index-after-remove.txt`.

- B's card was gone 1.5 s after the click, and its store directory was gone from the disk.
- A's files hashed the same before and after (4,090 files in the store, one digest over all of them).
- The Google grants were unchanged: same three slots, same connection times, Drive API still answering 200.
  Removing a folder never calls disconnect (gap 46).
- B's folder in Drive still holds its 8 items. Removing only deletes the copy.
- `INDEX.md` and `INDEX.json` list A only. A kept syncing: the next edit reached search in 42 s.

### The index and freshness for an agent [ran-deployed]

- `spike-d/store/INDEX.md` and `INDEX.json` list every synced folder with:
  - its store path, state and "in sync with Drive as of" time;
  - its last sync, last check, pending changes, file and skipped counts;
  - its auto-sync setting and any error.
  It also says that only the folders listed are kept in sync. It is rewritten after every tick and job, through
  Archil's S3 API, with no VM.
- Each store's `service.json` carries the same freshness. `drivesearch.py status` prints, for example:
  `in sync with Drive as of 2026-12-11T10:42:27.822Z (49 s ago); last check 10:42:33Z (43 s ago); state: ready`.
  `search` ends every result with the same line.
- Both commands warn in these cases: the last sync failed, a sync is running, auto-sync is off (and whether changes
  are pending), or the store has not been confirmed in sync for more than 3 intervals plus 3 minutes.
- Definition: "in sync as of T" means the latest tick whose feed read found nothing pending for the folder started at
  T, or the latest complete sync did. Every change made in Drive before T is in the store, apart from the feed's lag.

### Google consent on first use

The click carries the folder through Google's consent:
1. With no Google grant, or with Google refusing the stored refresh token (`invalid_grant`), the click goes to Google's
   consent screen. The pasted link is stored against the consent request's state.
2. When Google returns, the callback stores the grant and adds the folder, which starts its sync.
3. The browser then lands on the page with that folder's card syncing, with no second click.

- **Ran end to end** [ran-deployed], 2026-12-11 11:13Z (`raw/dse2e-oneclick-consent-20261211T1113Z/`):
  1. The owner opened a first-use page session (a login link made with `?firstuse=1`; it takes the consent path once
     without revoking the grant, gap 46).
  2. They pasted the `ds-demo-c` link (4 synthetic notes), clicked once, and went through Google's screens.
  3. Google's callback stored the new read-only grant at 11:13:20.900Z. The folder was created 176 ms later, inside
     that callback, and was ready 5.9 s after that.
  4. Its store, the index row and a search for its marker were all on the disk with no second click on our page.
- The `invalid_grant` path (an expired grant) takes the same route, but has not been run [untested].

## 2. What still takes more than one click, and why

- **Signing in to the page.** The demo page is behind a one-time login link that the owner fetches with the admin
  key. This is the demo's access control, not part of the product. A real deployment would use the host's own
  sign-in.
- **Google's consent screens, on first use only.** Google shows them, not our page, and we cannot skip them:
  - choosing the account;
  - while the OAuth app is in Testing, the "Google hasn't verified this app" warning, which needs a further click;
  - the permission screen.
  One consent serves every later folder in the account. Removing the warning needs Google's app verification.
  `drive.readonly` is a restricted scope, so verification includes a security assessment [docs:
  Google OAuth restricted scopes, not checked in this session].
- **Consent again every 7 days, while the app is in Testing.** Google expires the refresh token (gap 1; the current
  grant was given at 11:13Z on 11 Dec). The page then sends the next click through consent again, carrying that folder, and
  shows the folder as needing attention until then. Publishing the app removes the expiry.
- **Removing a folder asks for confirmation.** Two clicks, on purpose: it deletes the copy.
- Pasting the link counts as part of the one action. A Google Picker could replace the paste, but the Picker gives
  `drive.file` access, and whether that reaches a picked folder's contents was not tested (the earlier Picker
  attempt in this project stopped at the API key, `/app/picker`).

## 3. Search over the disk store (from earlier the same day)

These ran on the eval corpus store `spike-d/store/corpus`, synced by the single-folder service that preceded the
one-click engine. The engine uses the same rclone flags and the same extraction.

- **First sync of the eval corpus** (1,653 files, Drive ID `17VsgT9_…`): copy 386 s, extraction 50 s in one exec
  (1,221 PDF text, 400 plain, 32 OCR). 1,653 of 1,653 Drive files on the disk, 0 skipped. [ran-deployed]
  `raw/dse2e-first-sync-*`.
- **Recall:** 412 of 412 Harrowgate invoices found exactly by number and by total, across text, clean scans and poor
  scans. The search ran on the disk from an exec. [ran-container] `raw/dse2e-recall-*`.
- **Search speed on the disk:** 70–240 ms per search from a read-only exec, after adding the packed text file
  (`text.pack.json`); 1.7–4 s before it. [ran-container] `raw/dse2e-search-timing-*`.
- **Accounting:** status accounts for every Drive item. The lab folder `ds-lab` holds the odd cases (22 files: 15 on
  the disk, 7 skipped). Each skipped item is listed with its reason:
  - same-name pairs;
  - names differing only in Unicode normalization;
  - a `.rcpart` name;
  - a Google Site and a Google Form, which have no export;
  - a duplicated folder name.
  A drawing PDF with no text is flagged NO TEXT. The Apps Script file did not appear in the listing [untested].
  [ran-deployed] `raw/dse2e-lab-status-*`.
- **The 36 eval tasks, done from the disk store:** 36 of 36 correct. The agents were Claude Code subagents whose only
  access to the documents was `./run` (one command in a fresh exec VM, store mounted read-only). Median 79.5 s,
  13.5 responses and 210k input-token equivalents per task. [ran-deployed store, ran-container agents]
  `raw/dse2e-eval-20261211T101239Z/`.
  - Breakdown with a six-task control in the same harness without the VM hop
    (`raw/dse2e-eval-cost-20261211T1100Z/README.md`):
    - **Tokens come from the harness.** Its 60k-token start context is re-read on every response, and it adds two
      responses (reading TASK.md, the hand-back) that the cloud baseline did not have.
    - **Time comes from the hop.** About 33 s per task, while model time was the same with or without it.
  - Most hop failures were one wasted call. Agents assumed `./run` starts inside `corpus/`, because the eval store's
    own directory is also named `corpus`.
  - These subagent figures are not comparable with the cloud baselines, because the harness differs. The
    like-for-like run is below.
- **The 36 eval tasks as cloud sessions, same harness as the baselines:** 36 of 36 correct. Each task was one Claude
  Code cloud session, with the same prompt and model as the vouchbench baselines. The session held no documents, only
  `./run`, which sends a bash script to the Worker's read-only bench route on a new eval store built by the one-click
  engine from the real Drive folder (byte-identical to the earlier store).
  [ran-deployed store, ran-cloud agents] `raw/dse2e-archil-cloud-20261211T1147Z/README.md`.

  | Arm (36 runs each) | Median s | Slowest s | Responses | Equivalents/task |
  |---|---|---|---|---|
  | Archil disk via `./run` | 50 | 92 | 9 | 114k |
  | Prepared store in the repository | 34 | 61 | 9 | 106k |
  | Raw files in the repository | 97.5 | 1,085 | 15 | 159k |
  | Google Drive connector | 57.5 | 436 | 12 | 212k |

  The tokens are the prepared store's (+8%). The extra 16 s matches about 6 exec calls a task at about 2.85 s each,
  an estimate, since per-call times were not recorded. Against the Drive connector: faster on 29 of 36, cheaper on 35,
  and about half the tokens. 7 sessions hit the organization's container limit at creation; they are timed from the
  start that ran.

## 4. Robustness checks

- A user folder named `.tools` was silently excluded by the old sync. The exclusion is removed, and such a folder now
  syncs and is searchable. [ran-deployed]
- A trashed or missing synced folder: rclone would see an empty source and delete the whole copy. Every sync now
  checks the folder first and refuses to walk a trashed or unreachable one; the copy is kept and the folder shows the
  error. See the trash case below.
- A DO restart in the middle of a job: each running folder holds a 10-minute lease, and its in-flight exec ID is
  stored. Each job's progress is saved, so the next tick resumes the folder. [untested in this round; restart recovery
  was proven in Spike C]
- A change made during a sync is never lost: each folder carries a dirty sequence number and a done sequence number,
  and a sync clears only what it saw at its start.

**Trash case, one-click engine** [ran-deployed] (`drivesearch/eval/trash_case.py`, `raw/dse2e-oneclick-trash-20261211T1107Z.jsonl`).
Folder B was added again, reached ready with 8 files, and was then trashed in Drive.
- 41 s later the folder showed "Needs attention" with the message "The folder is in the Drive trash. Nothing on the
  disk was changed; restore it to resume syncing." All 8 files were still on the disk.
- After the restore it was back to ready 66 s later, with no click and still 8 files.

## 5. Not proven

- A folder larger than about 2,000 files, or with very large files. The 4,096 MB size limit and the copy rounds were
  not exercised here beyond Spike D's 150 MB file.
- Shared drives, and folders shared with the account rather than owned by it. Folder A is owned. Spike D covered
  sharing only partly.
- Many folders at once. Two were run together. Each job is independent, but Drive's per-user API quota and Archil
  exec concurrency set the real limit; neither was measured.
- Behaviour after 7 days, when the Testing refresh token expires: the `invalid_grant` path is built, not run.
- OneDrive: not started, on purpose (it stays last).
