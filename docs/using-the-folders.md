# Using the folders

For people and agents working on a machine that is already connected (see [Connecting a machine](connecting-a-machine.md)).

The examples use the demo's synthetic `Reports` folder and a space called `team-notes`.

Contents:

1. [Where the folders are](#1-where-the-folders-are)
2. [Searching: `drive2disk search`](#2-searching-drive2disk-search)
3. [Exit codes, and ABSENCE NOT ESTABLISHED](#3-exit-codes-and-absence-not-established)
4. [Checking: `drive2disk status`, line by line](#4-checking-drive2disk-status-line-by-line)
5. [Inside a Drive folder](#5-inside-a-drive-folder)
6. [Shared spaces and writing](#6-shared-spaces-and-writing)
7. [Working from an agent](#7-working-from-an-agent)

---

## 1. Where the folders are

Each folder is a link under `~/drive`:

```text
~/drive/Reports       a Drive folder: read-only
~/drive/team-notes    a shared space: writable if your token may write it
~/drive/README.md     notes on all of this, written at each connect
```

`drive2disk folders` lists each folder's title and where its link is. Everything here is plain files: `ls`, `cat`,
`grep` and `rg` work as on any folder.

---

## 2. Searching: `drive2disk search`

```text
drive2disk search <words> [options]
```

It searches **every** folder on the machine. For each Drive folder it runs that folder's own `drive2disk.py search`,
so every option of the folder tool works (full list in the [folder tool reference](reference/folder-tool.md)):

| Option | What it does |
|---|---|
| (words) | Every word must be in the same file. Quote a phrase: `"evacuation drills"`. |
| `--any` | Files with any of the words. |
| `--regex` | Each word is a regular expression. |
| `--limit N` | Show at most N files per folder (default 20). |
| `--path 'GLOB'` | Only files whose path matches, for example `'2024/*'`. Not case-sensitive. |
| `--name TEXT` | Only files whose name contains TEXT. |
| `--type pdf,jpg` | Only these extensions. |
| `--after YYYY-MM-DD`, `--before YYYY-MM-DD` | Only files modified in that range. |
| `--method ocr` | Only files whose text was got this way: `plain`, `text_layer`, `ocr`, `mixed`, `office`, `none`. |
| `--json` | One JSON object per matching file. |

How a word matches, strongest first:

- **exact**: as written, ignoring case. An amount also matches with or without thousands commas.
- **loose**: the same letters and digits, ignoring punctuation and spaces (`INV-204817` finds `inv 204817`).
- **approx**: in text read by OCR only, one character off, to survive a misread digit. Such a hit is marked `<- one
  character off in OCR text: open the original to confirm`.

### Example

```text
$ drive2disk search evacuation drills
=== Reports (/home/maya/drive/Reports)
1 files match; searched 20 files (2 read by OCR, 1 with no text). in sync with Drive as of 2026-12-13T12:50:36.752Z (13 s ago); last check 2026-12-13T12:50:36.752Z (13 s ago); state: ready

[exact] 2024/High-rise evacuation survey 2024.pdf  [PDF file, id …, <folder link>
    id=…  modified=2026-12-13  text=ocr
    2: High-rise evacuation survey 2024
    12: timed evacuation drills, one by day and one in the evening.

No match in the other 1 folder: team-notes.
Searched 21 files in 2 folders.
```

Reading it:

- `=== Reports (…)`: the folder. A folder with no match is not printed; it is named in `No match in … folder`.
- `1 files match; searched 20 files (2 read by OCR, 1 with no text)`: how much was searched, and how much of it a
  search can only partly see.
- `in sync with Drive as of …`: every change made in Drive before that time is in the copy. See
  [section 4](#4-checking-drive2disk-status-line-by-line).
- `[exact] 2024/High-rise evacuation survey 2024.pdf`: the strength of the match and the file's path inside the
  folder. The original is at `~/drive/Reports/corpus/2024/High-rise evacuation survey 2024.pdf`.
- `text=ocr`: this text was read from a scan; it may hold misread characters. The original is the evidence.
- `2: …`, `12: …`: line numbers in the extracted text, with the line.

Other things a hit may say:

| Line | Meaning |
|---|---|
| `NO TEXT HERE, matched by name only: …` | The file has no text a search can see; only its name matched. |
| `NOT CURRENT (…): this text is from an earlier revision; see status` | The file changed in Drive and has not been read again yet. |
| `transcript of: …` | The text is a transcript of a recording; `[m:ss]` before a line is where it is said. |
| `also at: …` | The same file is reachable under other paths (Drive shortcuts). |
| `... N more; raise --limit or add terms or filters` | More files matched than `--limit`. |

When nothing matches and the folder is complete, the folder tool adds: `No match is not proof of absence for scans,
recordings or files with no text. List them with: drive2disk ls --method ocr,mixed,none …, then open the originals.`
Run that inside a folder as `python3 drive2disk.py ls --method ocr,mixed,none` (section 5).

More examples:

```text
drive2disk search "evacuation drills" --path '2024/*'
drive2disk search methodology --type pdf --after 2024-01-01
drive2disk search A-201 --json
```

**In shared spaces**, search is a plain text search: every word must be in the file, case ignored. Binary files (PDF,
Office, images) and files over 5 MB are not read, and hidden folders are skipped. It shows at most 20 lines. Options
are not understood there, and an option's value (the `5` in `--limit 5`) counts as one more word to find, so a search
with options may miss files in a space.

---

## 3. Exit codes, and ABSENCE NOT ESTABLISHED

| Code | `drive2disk search` | `drive2disk status` |
|---|---|---|
| 0 | Every folder was searched and is complete. Matches or no matches, the answer can be trusted up to "in sync as of". | Every folder still granted is mounted, readable and complete. |
| 1 | No words given (`Usage: drive2disk search <words> [options]`), or nothing was ever set up here (`No folders are set up on this machine. Run the one command from the admin page first.`). | Nothing was ever set up here (same message). |
| 3 | **ABSENCE NOT ESTABLISHED.** See below. | A folder is not complete, its status failed, or the machine is being connected right now. |
| 4 | Nothing could be searched: nothing is mounted, access has ended, or the folders cannot be read. | Access has ended or expired, or no folder can be read or is mounted. |

Code 2 means the program refused to run: `sudo drive2disk reconnect` run without `sudo` (`Renewing needs root: run
sudo drive2disk reconnect.`), a `DRIVE2DISK_…` setting passed through `sudo`, or a home the program will not write
into (owned by someone else, or writable by others).

### ABSENCE NOT ESTABLISHED

This line means: **no match proves nothing, and the matches shown are real but may not be all.** It appears, with
exit code 3, when:

- a folder was not completely synced (a sync is running, the first sync has not finished, files are not read yet or
  are behind Drive):

  ```text
  ABSENCE NOT ESTABLISHED: nothing found, but Reports was not completely synced. Exit code 3.
  ```

  The folder's own block above it says why, for example `ABSENCE NOT ESTABLISHED: a sync is running now (extracting):
  files may be half-listed, half-copied or not yet extracted. A search proves no absence until this clears: run
  status again when it says ready (exit code 3 means this).`
- a folder is not mounted (after a restart, see [Connecting a machine](connecting-a-machine.md#8-after-a-restart-or-a-crashed-mount)):

  ```text
  ABSENCE NOT ESTABLISHED: nothing found, but Reports is not mounted on this machine. Run `sudo drive2disk reconnect`, then search again. Exit code 3.
  ```

- a folder's search program failed (`This folder's search failed (exit N): nothing here was established.`);
- the machine is being connected right now (`ABSENCE NOT ESTABLISHED: nothing was searched. This machine is being
  connected right now (a run started at 12:50:05 UTC); try again in a few seconds. Exit code 3.`).

What to do: wait, run `drive2disk status` until the folder says `state: ready` and `INDEXING: up to date`, and search
again. An agent should report the result as "not found so far", not "not there".

---

## 4. Checking: `drive2disk status`, line by line

```text
$ drive2disk status
Guard for writable spaces: running.
Access: reader token "Maya", active.
Renewal: by `sudo drive2disk reconnect`; this machine's access runs out in 2 d 23 h (automatic renewal: off, because a space you write to is mounted here).
This machine's session: 5d276cf8 (the admin page lists it under the token).

team-notes  (/home/maya/drive/team-notes)
  Shared space (you can write here), 1 files. Not from Drive: no sync.

Reports  (/home/maya/drive/Reports)
  store: /var/lib/drive2disk/1001-…/mnt/5d276cf8/reports-…
  synced from: Reports  (Drive folder ID …)
  last sync: 2026-12-13T12:50:05.526Z   last extraction: 2026-12-13T12:50:12Z   Drive listed: 2026-12-13T12:49:59Z
  in sync with Drive as of 2026-12-13T12:50:36.752Z (12 s ago); last check 2026-12-13T12:50:36.752Z (12 s ago); state: ready
  last sync changed: copied 16, deleted 0, moved 0
  20 records; text obtained by: none 1, ocr 2, office 4, plain 5, text_layer 8; state: ok 19, unsupported 1
  INDEXING: up to date: 20 of 20 files indexed (19 with text, 1 with no text)
  Drive folder holds 20 files: 20 on the disk, 0 skipped: not on the disk or not readable here (listed below)
  with a Drive ID: 20; Google files: 4

  read by OCR (text may contain misread characters): 2
    2024/Site photo tower B level 32.heic
    2024/High-rise evacuation survey 2024.pdf

  NO TEXT (search cannot see inside these; on the disk, no handler reads them or reading failed): 1
    Calls/site-call.m4a

  (the full report, with what each file type's text leaves out: python3 drive2disk.py status, in this folder)
```

### The machine

| Line | Meaning |
|---|---|
| `Guard for writable spaces: running.` | Shown only when a writable space is mounted. The guard checks every 15 s and takes the space away if access ends. `NOT running: if your access ends, you will not be told here.` means start it: `sudo drive2disk status`, or run the one command again. |
| `Access: reader token "Maya", active.` | The service answered and access is on. Also `Ends <date>.` if the token has an end date. `not checked (…)` means the service could not be asked; the reason follows. Machines connected by a grant also say "reader token" with the grant's name. |
| `Renewal: by sudo drive2disk reconnect; … runs out in 2 d 23 h (automatic renewal: …)` | When this machine's session ends, and whether the guard renews it by itself: `on`; `off, because a space you write to is mounted here`; `off, because a space you wrote to was taken away here`; or `off for now: the guard that renews is not running`. |
| `Renewal: none; this machine was approved for one session, which runs out in …` | A session approved for once: it is not renewed. Pair again when it ends. |
| `Renewal: the last one failed (…); nothing is mounted.` | A renewal failed for a passing reason. The machine retries every hour, or run `sudo drive2disk reconnect`. |
| `This machine's session: 5d276cf8 (…)` | The 8 characters the admin page shows for this machine. Give them to the admin when asking about it. |
| `No longer granted (removed by the admin): …` | Folders the token lost since the machine connected. |
| `ACCESS ENDED: …` (exit 4) | Access is over; the reason and what to do follow. See [Troubleshooting](troubleshooting.md#access-ended). |
| `EXPIRED: …` (exit 4) | The session ran out. Run `sudo drive2disk reconnect`, or pair again for a session approved for once. |

### Each folder

The folder's title and its link, then:

| Line | Meaning |
|---|---|
| `Shared space (you can write here), 1 files. Not from Drive: no sync.` | A space: whether you may write, and how many files it holds. |
| `store: …` | Where the folder is mounted, in root's folder. |
| `synced from: Reports (Drive folder ID …)` | Which Drive folder this is a copy of. |
| `last sync: …   last extraction: …   Drive listed: …` | When files were last copied, when their text was last read, when Drive was last listed. |
| `in sync with Drive as of <time> (12 s ago); last check <time>; state: ready` | **The freshness line.** Every change made in Drive before "as of" is in this copy. "last check" is when the service last looked at Drive for this folder (about once a minute). `state` is `ready`, `syncing`, `queued` or `error`. |
| `WARNING: …` | Recent Drive changes may be missing: `THE LAST SYNC FAILED: …`, `a sync is running now; …`, `auto-sync is off …`, or `not confirmed in sync with Drive for … : the sync service may have stopped`. Say so when it matters to an answer. |
| `ABSENCE NOT ESTABLISHED: …` | This folder is not complete now (section 3). |
| `last sync changed: copied 16, deleted 0, moved 0` | What the last sync did. |
| `20 records; text obtained by: …; state: …` | How each file's text was got: `plain` (text files), `text_layer` (PDFs with text), `office` (Office files and Google files exported), `ocr` (scans and photos), `mixed` (some pages scanned), `none` (no text). `state` counts `ok`, `pending`, `unsupported`, `failed`. |
| `INDEXING: an update is running (…)` | A sync is running: its step, files read so far, files to go, and about how long is left. Until it is published, search uses the last finished sync. |
| `INDEXING: up to date: 20 of 20 files indexed (…)` | Every file's text is final. |
| `NEEDS REINDEXING: N (…); listed below` | Files the next extraction reads again: not extracted yet, behind Drive, or waiting for a tool. Search cannot see what they say now. |
| `Drive folder holds 20 files: 20 on the disk, 0 skipped …` | Every Drive item is accounted for. Skipped items are listed below with their reason. |
| `with a Drive ID: 20; Google files: 4` | Files that came from Drive, and how many are Google Docs, Sheets, Slides or Drawings. |

Groups that may follow, each with at most 5 files here (all of them with `python3 drive2disk.py status` in the
folder): `read by OCR`, `partly OCR`, `WAITING FOR A TOOL`, `NO TEXT`, `NOT YET EXTRACTED`, `UNSUPPORTED Google
items` (Forms, Sites and others Drive cannot export; they match searches by name only), `SKIPPED: not readable here`,
`BEHIND: re-read pending`, `READ FROM A FALLBACK EXPORT`, `DOWNLOAD DISABLED for viewers`.

A folder may instead say:

| Line | Meaning |
|---|---|
| `First sync not finished yet: nothing to search here. ABSENCE NOT ESTABLISHED.` | The admin just added it. |
| `The store's record of its files is missing right now (the store may be being updated): nothing was searched. ABSENCE NOT ESTABLISHED.` | Between two versions of the copy. Try again in a minute. |
| `NOT MOUNTED on this machine (…). Nothing is lost.` | See [after a restart](connecting-a-machine.md#8-after-a-restart-or-a-crashed-mount). |
| `removed by the admin, no longer available` | The folder was taken off your token, or deleted. |
| `unmounted on this machine because access ended: …` | A space the guard took away; the reason follows. |
| `cannot be read (Permission denied)` | Access has probably ended; the lines above say why. |

---

## 5. Inside a Drive folder

A Drive folder is a copy prepared for searching:

| Path | What it is |
|---|---|
| `corpus/` | The original files, with Drive's folder structure. They are the evidence: cite them by their path. |
| `text/` | The extracted text of every original, at the same path plus `.txt`: `corpus/2024/survey.pdf` → `text/2024/survey.pdf.txt`. |
| `renditions/` | The exports of Google Docs, Sheets, Slides and Drawings, by Drive ID. Their paths end `.gdoc`, `.gsheet`, `.gslides`, `.gdraw`. |
| `manifest.jsonl` | One line per Drive item: path, source and live link, how its text was got, its state and any error. |
| `drive.json` | Every item in the Drive folder. |
| `accounting.json` | The Drive items with no file here, and why. |
| `service.json` | The sync service's latest check: the "in sync as of" time. |
| `state.json` | When the copy was last synced and extracted. |
| `AGENT.md` | How to use this folder, written for an agent. |
| `drive2disk.py`, `drive2disk.pyz` | The folder tool. |

Run the folder tool inside the folder:

```text
cd ~/drive/Reports
python3 drive2disk.py status                       # the full report
python3 drive2disk.py ls --method ocr,mixed,none   # files a search can only partly see
python3 drive2disk.py show "2024/High-rise evacuation survey 2024.pdf"   # one file's record and text
```

`show` also takes a Drive ID, a live link, or a unique part of the path. Reference: [folder tool](reference/folder-tool.md).

Plain tools work too, on the text: `rg -il methodology ~/drive/Reports/text/`.

Things to know:

- **Read-only.** A write fails with "Read-only file system".
- **The whole folder as the connected Google account sees it.** Drive's per-file sharing is not copied.
- **Changes in Drive arrive by themselves.** Measured: an edit was searchable 26–56 s after it was made, with
  auto-sync alone (`results/drivesearch-e2e.md`, section 1).
- `AGENT.md` mentions `../INDEX.md`. That file exists only on the service's working disk, not on a machine's mount.

---

## 6. Shared spaces and writing

A space is a plain folder that lives only on the service's disk. Nothing in Drive is behind it.

- `drive2disk status` says whether you may write it: `you can write here` or `read-only for this token`.
- **Several people can work in it at once.** If two save the same file, the last save wins (Archil's documented
  behaviour; `[untested]` here). A note written on one machine was read on another 10.1 s later in the demo
  ([`demo/README.md`](../demo/README.md)). A file someone else added can take a little while to appear in a listing.
- **Deleting a file deletes it for everyone. There is no backup and no undo.**
- Files show as yours on this machine (with rclone). With Archil's own client only root could save; the connect run
  tells you if that happened.

### When your write access ends

If the admin ends this machine, revokes your token, removes the space from it, or your session is about to run out,
the guard (every 15 s):

1. unmounts the space;
2. copies files whose upload was not confirmed to `~/drive-unsaved/<space>-<time>/`;
3. puts a file in place of `~/drive/team-notes` that starts `Your access to the shared space "team-notes" on this
   machine ended:` and says why, and appends the same to `~/drive/ACCESS-ENDED.txt`.

Measured: a space was replaced by the notice 9.5–10.5 s after End on production (`results/tear.md`, P12), 14.3 s in the
demo; [`SPEC.md`](../SPEC.md) 4.5 gives 13.9 s for the guard to notice.

Files in `~/drive-unsaved` may have reached the space after all: compare before copying any back. Saves made in the
seconds just before the cut may or may not have reached the space (two revoke runs gave opposite results, gc3 and gc4 in
[`RUNBOOKS.md`](../app/worker/RUNBOOKS.md)).

---

## 7. Working from an agent

An agent on a connected machine needs nothing more than a shell:

1. `drive2disk status` first: which folders, how fresh, and whether anything is incomplete.
2. `drive2disk search <words>`, then open the originals under `corpus/` to confirm.
3. Check the exit code: 3 means "not found so far", never "not there".
4. For one folder in depth, read its `AGENT.md` and use `python3 drive2disk.py` in it.
5. Cite files by their path under `corpus/`, and for Google files by their live link, which every hit prints.

What an agent can and cannot see is in the [security model](security-model.md#what-an-agents-transcript-can-and-cannot-see).
In short: nothing on the folders or in `drive2disk`'s output is a secret, so a transcript holds folder contents and the
session's 8 characters, never a token or key, unless someone pastes a reader-token command into the chat.

### With the MCP server

An agent with the drive2disk MCP server (`https://drive2disk.example.workers.dev/mcp`) has two tools:

- `status`: the folders shared with the signed-in person, which machines hold them, and their environment tokens.
- `connect_this_machine`: the pairing steps, or, with `pairing`, the `/me?pair=…` link for the person to approve the
  machine in their browser. It never approves.

Details: [MCP tools reference](reference/mcp-tools.md) and [Connecting a machine](connecting-a-machine.md#3-with-no-token-pairing).
The MCP server does not search or read files: the agent does that on the machine.
