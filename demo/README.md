# drive2disk: your Google Drive, as a folder every agent can grep

**One click to sync it. One command to mount it. One button to take it back.**

Demo video (2 min 23 s): [`drive2disk-demo.mp4`](drive2disk-demo.mp4).

Everything in the video ran live on 13 Dec 2026, against the deployed service, a real Google Drive account and two
fresh Archil sandboxes. Nothing in it was staged or mocked. The terminal scenes replay the recorded sessions, and each
command shows how long it really took. Tokens are blurred, Drive and disk IDs are scrubbed, and the service's address is shown as
`drive2disk.example.workers.dev`.

---

## The pitch, in three lengths

- **Tagline.** Your Google Drive, as a folder every agent can grep.
- **One sentence.** drive2disk turns a Google Drive folder into a searchable folder on an Archil disk, kept in sync
  every minute. Any Linux machine mounts it with one command. The admin can end any one machine's access with one
  button.
- **Thirty seconds.** Agents work best with files: `ls`, `grep`, `cat`. Company knowledge lives in Google Drive,
  behind an API, as PDFs, scans and phone photos. drive2disk copies a Drive folder onto an Archil disk, reads the
  text of every file (OCR included), and keeps it in sync. A person pastes one command on any Linux machine, and
  their folders appear under `~/drive`, along with shared spaces their team can write to. On 36 finance tasks, an
  agent working on the disk was as accurate as one using a Google Drive connector and used about half the tokens.
  Every machine is listed on the admin page and can be ended on its own. Machines never hold the Google grant, and the
  program keeps no copy of the token (the shell history keeps the pasted command: see Limits).

## What makes it different (the USP)

| | drive2disk on Archil | An agent with a Google Drive connector | `rclone` on each machine (measured in our spikes) |
|---|---|---|---|
| What the agent works with | Plain folders, plus the text of every file: PDFs, scans and photos (OCR) | An API: one call per search or file read | Raw files. A scan or photo carries no text |
| Cost on 36 finance tasks (same model, prompt and answers) | 36/36, median 50 s, 114k tokens per task | 36/36, median 57.5 s, 212k tokens per task | not measured |
| How fresh, and how you know | Synced every minute; every folder and every search says "in sync with Drive as of …" | Live | When the user last synced |
| Nothing silently missing | Status accounts for every Drive item; anything skipped is listed with its reason | n/a | Same-name files, Forms and Sites skipped with exit 0 and no error (gaps 11, 27) |
| What sits on the machine | That session's Archil credentials, expiring after 3 days, and a key to renew them. No Google grant; the program keeps no copy of the token | not examined | A Google OAuth token in the rclone config |
| Taking one machine's access back | End it on the admin page: its Archil credentials are deleted at once, and within about 15 s each writable space on it is replaced by a notice saying why. The other machines keep working | not examined | Revoking at Google ends every grant of the app at once (gap 46) |
| Teams | Shared writable spaces on the same disk; a note reaches another machine in about 10 s | n/a | Only through Drive itself |

The core claim is the first row. **An agent with real folders and real text is faster and cheaper than an agent
calling an API**, and because the folders live on an Archil disk, any machine or sandbox can have them in seconds.
The last three rows are what makes it safe to hand those folders to many machines.

## What the video shows

| Time | Scene | What happened (measured in this take) |
|---|---|---|
| 0:00 | Title, the three moves | |
| 0:15 | **One click.** The admin pastes a Drive folder link | Copied, text read, **ready 11 s after the click** (8 files). The 2,041-file `corpus` folder is shown in sync |
| 0:40 | A reader token for Maya, with `corpus` read-only and the `team-notes` space writable | The command is shown once (blurred) |
| 0:54 | **One command** on Maya's laptop (an Archil sandbox, Ubuntu 24.04, her own user) | Both folders mounted in **9.8 s**. `drive2disk status` shows "in sync with Drive as of 10 s ago". `drive2disk search 897074` finds the invoice, which exists only as a phone photo (read by OCR), and the bank statement line that paid it: **2,041 files in 554 ms** |
| 1:11 | Her workstation runs the same command; the laptop writes a note into the shared space | Workstation mounted in **9.5 s**; it reads the note **10.1 s** after the laptop wrote it |
| 1:28 | **One button.** The admin page lists both machines; End the laptop | |
| 1:38 | The laptop's space is cut **14.3 s** after the click and replaced by a notice saying the admin ended this machine; a write fails. The workstation, on the same token, keeps writing | |
| 1:57 | The numbers, how it works, close | |

## Measured

All from the write-ups in `results/`. The raw evidence behind them is not in this repository (see `results/README.md`).

| Claim | Figure | Source |
|---|---|---|
| Agent on the Archil disk vs a Google Drive connector, 36 finance tasks, same model and prompt | 36/36 vs 36/36 correct; median **50 s vs 57.5 s**; **114k vs 212k** token equivalents per task; faster on 29 of 36, cheaper on 35 | `results/drivesearch-e2e.md`, section 3 |
| A 2,041-file folder from one click to ready | 437.8 s (almost all of it copying from Drive); extraction about 33 s | same, section 1 |
| A Drive edit becoming searchable, with auto-sync alone | 26–56 s | same, section 1 |
| Recall | 412 of 412 invoices found by number and by total, poor scans included | same, section 3 |
| Search on the disk | 70–240 ms from an exec VM; 554 ms from the laptop in the video | same; this video |
| Ending one machine | Machine cut 10.5 s after End on production (P12); 14.3 s in this video; the other machine wrote 14.6 s after | `results/tear.md` |
| Access design | Nine rounds of adversarial review; a model checker over the access ledger (thousands of randomized runs per round, with planted bugs it must catch); races against the deployed service; end-to-end runs on fresh Archil sandboxes | `results/tear.md` |

## How it works

```mermaid
flowchart LR
  G[Google Drive<br/>read-only grant] -->|change feed, once a minute| D[Cloudflare Durable Object<br/>schedules folders, keeps the access ledger]
  D -->|rclone + text extraction + OCR<br/>in Archil exec VMs| K[(Archil disk<br/>one store per folder<br/>+ shared spaces)]
  D -->|per-machine Archil users,<br/>expire after 3 days| M1[Laptop]
  D --> M2[Workstation / agent sandbox]
  K -. mount .-> M1
  K -. mount .-> M2
  A[Admin page] -->|add folder · token · End · revoke| D
```

- **Sync.** A Cloudflare Durable Object reads the Drive change feed once a minute for all folders. When a folder
  changed, it runs rclone and `drive2disk.py` in an Archil exec VM beside the disk: copy, extract text (pdftotext,
  Tesseract for scans and photos), write a manifest with the Drive IDs.
- **Mount.** The pasted command installs a small reader. The reader asks the service for this machine's session and
  mounts each folder through Archil (the native client, or rclone over Archil's S3 API). Drive folders are read-only;
  spaces can be writable. The machine keeps only this session's Archil credentials (root-only) and a key to renew
  them: no Google grant, and no copy of the token kept by the program.
- **Take back.** End or revoke deletes that session's Archil users at once. A guard on the machine notices within
  about 15 s and replaces each writable space with a notice, so no one keeps writing into a space they lost. Archil
  itself enforces the 3-day expiry on every credential, so a machine that is never seen again loses access anyway.

### Why Archil

- Disks mount anywhere: a laptop, a CI runner, an agent sandbox. The same disk is a filesystem for agents and an S3
  bucket for the service.
- Exec VMs run the heavy tools (rclone, Tesseract) next to the data, started by a Worker that has no shell of its own.
- Per-user credentials with an expiry that Archil enforces make "this machine, for 3 days" a real boundary rather than
  a promise.

## What it does not do yet (said plainly)

- **Linux only.** Tested on Ubuntu 24.04. macOS and other distributions are not supported or not tested.
- **One way.** Drive is read-only by design. Writable spaces are separate folders on the disk, and when two people
  save the same file there, the last save wins.
- **Google's app review.** The Google app is in Testing mode, so consent lasts 7 days. Anything beyond test users
  needs Google's verification of a restricted permission.
- **Not run at full length:** a real 3-day expiry (only shortened lives were run end to end).
- **Shell history.** The pasted command, with its token, stays in the machine's shell history. Revoking the token, or
  issuing it with an end date, bounds that.

## Reproduce the video

From the repository root, with the service deployed and the admin token in `app/worker/.secrets/ds-admin-token`:

```bash
python3 demo/make/record-machines.py /tmp/demo-footage
```

```bash
node demo/make/render.mjs /tmp/demo-footage demo/drive2disk-demo.mp4
```

`record-machines.py` drives the real admin page (`record-page.mjs`, Playwright) and two fresh Archil sandboxes,
logging every command with its real timing. It cleans up after itself: the token is revoked, the space deleted and
the sandboxes deleted. `render.mjs` replays the transcript (`scenes.html`), trims the page clips and joins everything
with ffmpeg. The wording of every card and caption is in `render.mjs`.
