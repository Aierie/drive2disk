# drive2disk: the demo videos

- **The pitch video (2 min 26 s, voiceover):** [on YouTube](https://youtu.be/a3tipVJNtKU), or the file
  [`drive2disk-voiceover.mp4`](drive2disk-voiceover.mp4). The owner's
  voiceover over drawn scenes and replays of recorded sessions. It is described first, below, with notes on what in it
  is staged or not measured.
- **The measured run (2 min 23 s, captions):** [`drive2disk-demo.mp4`](drive2disk-demo.mp4). One live take, with the
  timing of every step. The figures in [`EVIDENCE.md`](../EVIDENCE.md) that say "in the video" come from this one.

What drive2disk is for, and what it is not, is in
[`docs/explanation/why-drive2disk.md`](../docs/explanation/why-drive2disk.md); how the parts fit together is in
[`docs/explanation/how-it-works.md`](../docs/explanation/how-it-works.md).

## The pitch video

| Time | What is on screen | Where it comes from |
|---|---|---|
| 0:00 | Drawn: an agent reaching Drive through an MCP connector, one search and one file at a time | drawn |
| 0:24 | A terminal on a mounted machine: `ls ~/drive`, `grep`, `rg` over the extracted text | replay of a recorded session, 13 Dec |
| 0:38 | Drawn: Drive, drive2disk, a file system | drawn |
| 0:47 | The admin page: Add folder, then Syncing, Reading file text, Ready (18 s after the click, shown faster) | screen recording of the deployed admin page, 13 Dec |
| 0:55 | `drive2disk search evacuation drills`: hits found in extracted text (text layer, OCR, Office) | replay, 13 Dec |
| 1:03 | Pairing: the one command prints a pairing ID; the person approves it on `/me`; the machine mounts | QA run 12 on 14 Dec (`results/qa-e2e.md`), on the build before `14afce6`, signed in through the test build's QA sign-in |
| 1:14 | `drive2disk search "Bank A" 2026`, a shared script, a search that finds a phone photo (.heic) by OCR | replay, 13 Dec |
| 1:31 | `drive2disk status`, excerpt | replay, 13 Dec |
| 1:42 | A shared space: a script one session wrote, used from another | replay, 13 Dec |
| 1:52 | Drawn: existing Drive processes and people unaffected; agents get `~/drive`; an idea for other drives | drawn |

### Notes on the pitch video

Checked on 15 Dec 2026 ([`results/factcheck-qa.md`](../results/factcheck-qa.md)):

- **"Ask your agent to connect, and click approve when it sends you the link" (1:03).** The footage shows a person
  running the command. The flow as spoken was run on production on 15 Dec: an agent called the drive2disk MCP
  server's `connect_this_machine` with the machine's pairing ID, got the approval link, and the owner approved it in
  their own browser. See the write-up for the result.
- **"Things like grep, things like find" (0:24).** `find` is not shown; `ls`, `grep` and `rg` are.
- **The shared script at 1:42** is shown as `cat ~/drive/team-notes/find_reports.sh` under "next morning, a new
  shell". The command actually run was `cat > …`, which wrote that file minutes earlier in the same recording. The
  file's content is as recorded; the command line and "next morning" are staging.
- **Terminal output is excerpted.** "…" marks cuts. The status scene leaves out a recording with no text and an
  "unsupported 1" count.
- **"More efficient than Google Drive MCP" (1:36)** is stated as an aim. The measurement behind it: on 36 finance
  tasks, both arms answered 36/36; the agent on the disk used 114k token equivalents per task against 212k, with a
  median of 50 s against 57.5 s. It used one synthetic corpus, each task ran once, and the agent reached the disk
  through exec calls rather than a mount ([`EVIDENCE.md`](../EVIDENCE.md) row 1).
- **"Avoids problems like the partial syncing of drives on desktop" (1:31).** Google's help page
  ([Stream & mirror files with Drive for desktop](https://support.google.com/drive/answer/13401938)) says Drive for
  desktop streams by default: files are downloaded only when opened or marked "Available offline", and shared drives
  can only be streamed. drive2disk was not compared with Drive for desktop here.
- **The approval page at 1:06** reads "it renews itself until you or the admin end it". On a machine with a writable
  space, renewal waits for `sudo drive2disk reconnect`. The page now says so.
- **OneDrive (2:05)** is an idea; nothing for it is built.
- **The mounts in the footage use rclone over S3**, not Archil's own client.

### Voiceover

> Your work, your company's work, is built around Google Drive, but Google Drive isn't built for agents. The main
> way that agents are meant to interact with Google Drive is through the MCP. So you search for a file, and then you
> find maybe a few hits for "bank" from 2006. Your agent downloads each file and checks through it. Now compare this to a
> file system, where your agent has good tools at its disposal that it knows how to use well. Things like grep,
> things like find, and just plain old directory traversal. So what if you could just bring Drive to your agents as a
> file system instead? Well, with drive2disk you can. You select a folder in Google Drive to sync, and drive2disk
> syncs it for you and keeps track of the sync state. It also does some conversion to text for your agents to use as
> a search tool behind the scenes. And all you need to do after your folder has been synced is to ask your agent to
> connect, and click approve when it sends you the link. drive2disk aims to make knowledge work easier for agents and
> humans, so it becomes faster to sift through lots of documents for your accountant, or for your marketing team to
> dig through a large folder full of photos that just haven't been tagged for a while. It avoids problems like the
> partial syncing of drives on desktop, and aims to be more efficient than Google Drive MCP for the tasks it's used
> for. It also allows your agents and you to build process around a stable file structure, rather than files fetched
> ad hoc from a remote, while keeping your existing processes that have to deal with Google Drive alive, and keeping
> a nice interface for people who are used to viewing Google Drive. drive2disk is still in its early stage, but I
> think it can be applied to things like OneDrive as well, so you can have multiple different drives represented as
> file systems and script across them. That's it for drive2disk. Thank you.

The voiceover was transcribed by machine ("2006" may be "2026"). The pitch video was assembled from footage and drawing sources kept in the development repository; they are not
included here.

## The measured run

Everything in `drive2disk-demo.mp4` ran live on 13 Dec 2026, against the deployed service, a real Google Drive
account and two fresh Archil sandboxes. Nothing in it was staged or mocked. The terminal scenes replay the recorded
sessions, and each command shows how long it really took. Tokens are blurred, Drive and disk IDs are scrubbed, and the
service's address is shown as `drive2disk.example.workers.dev`.

### What the video shows

| Time | Scene | What happened (measured in this take) |
|---|---|---|
| 0:00 | Title | |
| 0:15 | The admin pastes a Drive folder link | Copied, text read, **ready 11 s after the click** (8 files). The 2,041-file `corpus` folder is shown in sync |
| 0:40 | A reader token for Maya, with `corpus` read-only and the `team-notes` space writable | The command is shown once (blurred) |
| 0:54 | The one command on Maya's laptop (an Archil sandbox, Ubuntu 24.04, her own user) | Both folders mounted in **9.8 s**. `drive2disk status` shows "in sync with Drive as of 10 s ago". `drive2disk search 897074` finds the invoice, which exists only as a phone photo (read by OCR), and the bank statement line that paid it: **2,041 files in 554 ms** |
| 1:11 | Her workstation runs the same command; the laptop writes a note into the shared space | Workstation mounted in **9.5 s**; it reads the note **10.1 s** after the laptop wrote it |
| 1:28 | The admin page lists both machines; End the laptop | |
| 1:38 | The laptop's space is cut **14.3 s** after the click and replaced by a notice saying the admin ended this machine; a write fails. The workstation, on the same token, keeps writing | |
| 1:57 | The numbers, how it works, close | |

### Reproduce the measured run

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
