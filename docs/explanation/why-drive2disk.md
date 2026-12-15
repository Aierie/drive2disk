# Why drive2disk exists, and what it is not

## The premise

Agents work best with files. `ls`, `grep`, `cat` and `rg` need no API, no pagination and no tool definitions, and
they work the same on every machine.

Much of a company's knowledge is in Google Drive, behind an API, and much of it is PDFs, scans and phone photos whose
text no file tool can see.

So drive2disk gives every agent a real folder: a copy of a Drive folder on an Archil disk, with the text of every
file extracted (OCR included), kept in sync with Drive about once a minute, that any Linux machine mounts with one
command. Because many machines and sandboxes will hold these folders, access is given and taken back **per
machine**, and no machine ever holds the Google grant.

The project set out to check two things:

1. that an agent working on such a folder answers as well as one using a Google Drive connector, at lower cost;
2. that the folders can be handed to many machines and taken back from any one of them, with the others unaffected.

## What it is

- A Drive folder, copied onto its own Archil disk, read-only for everyone. Next to each file is its extracted text
  (`text/`), and a manifest that says how the text was obtained and lists every Drive item that could not be read,
  with the reason.
- Sync about once a minute: the service reads Drive's change feed and copies only the folders a change touched.
  `drive2disk status` and each Drive folder's search results say "in sync with Drive as of &lt;time&gt;" (not `--json`
  output, and not spaces, which have no Drive behind them).
- Shared **spaces**: writable folders that live only on an Archil disk, with no Drive behind them, for notes a team or
  a set of agents share.
- One command (`curl -fsSL https://drive2disk.example.workers.dev/get | sh`) that mounts the folders under `~/drive`
  and installs `drive2disk search` and `drive2disk status`.
- An admin page that lists every machine and can End any one of them. A machine holds only its own Archil
  credentials, which Archil itself expires after 3 days, and a key to renew them.

## What was measured

On 36 finance tasks over one synthetic corpus, with the same model and prompt on both arms:

| | drive2disk on Archil | An agent with a Google Drive connector | `rclone` on each machine (from the spikes) |
|---|---|---|---|
| What the agent works with | Plain folders, plus the text of every file: PDFs, scans and photos (OCR) | An API: one call per search or file read | Raw files. A scan or photo carries no text |
| Result on 36 finance tasks | 36/36, median 50 s, 114k token equivalents per task | 36/36, median 57.5 s, 212k token equivalents per task | not measured |
| How fresh, and how you know | Synced every minute; status and search results say "in sync with Drive as of …" for each Drive folder | Live | When the user last synced |
| Items that cannot be read | Status accounts for every Drive item; anything skipped is listed with its reason | n/a | Same-name files, Forms and Sites skipped with exit 0 and no error (gaps 11, 27 in [`results/gaps.md`](../../results/gaps.md)) |
| What sits on the machine | That session's Archil credentials, expiring after 3 days, and a key to renew them. No Google grant; the program keeps no copy of the token | not examined | A Google OAuth token in the rclone config |
| Taking one machine's access back | End it on the admin page: its Archil credentials are deleted at once, and within about 15 s each writable space on it is replaced by a notice saying why. The other machines keep working | not examined | Revoking at Google ends every grant of the app at once (gap 46) |
| Teams | Shared writable spaces on the same disk; a note reached another machine in about 10 s | n/a | Only through Drive itself |

The agent on the disk was faster on 29 of the 36 tasks and cheaper on 35. Limits of this result: one company's
synthetic corpus, each task run once; the agent had no mounted folder but reached the disk through `./run`, one exec
call in an Archil VM per command; 7 sessions hit a container limit at creation and are timed from the start that
ran. Source: [`results/drivesearch-e2e.md`](../../results/drivesearch-e2e.md),
section 3, and [`drive2disk/README.md`](../../drive2disk/README.md). Every other figure, with how it was checked and
what failed, is in [`EVIDENCE.md`](../../EVIDENCE.md).

Other measured figures, from the same write-ups and the demo:

| Claim | Figure | Source |
|---|---|---|
| A 2,041-file folder from one click to ready | 437.8 s (almost all of it copying from Drive); extraction about 33 s | `results/drivesearch-e2e.md`, section 1 |
| A Drive edit becoming searchable, with auto-sync alone | 26–56 s | same, section 1 |
| Recall | 412 of 412 invoices found by number and by total, poor scans included | same, section 3 |
| Search on the disk | 70–240 ms from an exec VM; 554 ms over 2,041 files from a mounted machine | same; [the demo](../../demo/README.md) |
| Ending one machine | Machine cut 10.5 s after End on production (P12), and the other machine wrote 10.7 s after; 14.3 s in the demo; 12.4 s on 15 Dec | [`results/tear.md`](../../results/tear.md), [`results/factcheck-qa.md`](../../results/factcheck-qa.md) |
| Access design | 13 passes of adversarial review; a model checker over the access ledger (100–300 randomized runs per model per pass, thousands of steps each, with planted bugs it must catch); races against the deployed service; end-to-end runs on fresh Archil sandboxes | `results/tear.md` |

## What it is not

- **Not two-way sync** (apart from a write-back beta, below). Drive is read-only by design: nothing is written back to Drive. Spaces are separate folders
  on the disk. (A write-back beta exists behind `DS_BETA_WRITEBACK`: the committed configuration turns the switch on, and nothing
  is copied until the admin turns it on for a space. Its live path is untested,
  [`results/writeback-beta.md`](../../results/writeback-beta.md).)
- **Not Drive's sharing model.** A copy holds the whole folder as the connected Google account sees it. Drive's
  per-file sharing is not copied: anyone given the folder sees every file in it.
- **Not a backup.** A space's disk is the only copy of its files. There is no undo, and when two people save the
  same file the last save wins (Archil's documented behaviour; not tested here).
- **Not multi-tenant.** One deployment serves one Google account, with one admin token (plus admins who sign in with
  Google).
- **Linux only.** Tested on Ubuntu 24.04. macOS and other distributions are not supported or not tested.
- **Not past Google's app review.** The Google app is in Testing mode, so consent lasts 7 days. Anything beyond test
  users needs Google's verification of a restricted permission.
- **Not run at full length:** a real 3-day expiry (only shortened lives were run end to end), and a fresh deployment
  to new accounts. The full list is in [`EVIDENCE.md`](../../EVIDENCE.md) ("Not verified") and
  [`SPEC.md`](../../SPEC.md).
- **The token is not hidden from the shell.** The pasted command, with its token, stays in the machine's shell
  history. Revoking the token, or giving it an end date, bounds that. Pairing and environment tokens avoid it.

## Why Archil

- Disks mount anywhere: a laptop, a CI runner, an agent sandbox. The same disk is a filesystem for agents and an S3
  bucket for the service.
- Exec VMs run the heavy tools (rclone, Tesseract) next to the data, started by a Worker that has no shell of its own.
- Per-user credentials with an expiry that Archil enforces make "this machine, for 3 days" a boundary that holds even
  when the service is down.

How the parts fit together is in [How it works](how-it-works.md).
