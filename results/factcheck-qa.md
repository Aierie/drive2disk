# Fact-check of the docs and the pitch video, and QA of the video's flows (15 Dec 2026)

**Scope.** The key claims in `README.md`, `EVIDENCE.md`, `SPEC.md`, the explanation pages, the tutorial and
`demo/README.md`, as of commit 8c2ee35. Also the pitch video, `demo/drive2disk-voiceover.mp4`, and the flows it shows,
run again on production. All documents were synthetic.

**Production during the QA.**

| Builds | When | Content |
|---|---|---|
| `8c2ee35-dirty`, then `d8d9956` | while the QA ran | the reworded renewal text and MCP tool description below |
| `7f79c4c` | after the QA | adds two wording-only fixes: a stray bracket in the MCP reply, and "1 minutes" in the pairing message |

After the last deploy, the test routes `/test/fault`, `/dev/seed`, `/bench/run` and `/app` still answer 404 with the
admin token. QA sign-in answers 403 (request not from the page) or 401 ("Signed out"), as before.

**How.**

- A separate agent checked every figure in `EVIDENCE.md` against the write-up it cites. It also compared every number
  across the docs and checked the code tour and five code claims against the source.
- The video's claims come from its subtitles and from the session that made it.
- Two production runs:
  - `demo/make/record-machines.py` (admin page, two fresh Archil sandboxes);
  - a pairing run: one fresh sandbox, an agent using the drive2disk MCP server, and the owner approving and ending the
    machine in their own browser.

## Results: the video's flows on production

| Flow (video time) | Result | Figures |
|---|---|---|
| Add a folder on the admin page (0:47) | **pass** | 8-file folder ready **16.0 s** after Add |
| One command mounts a machine (0:24) | **pass** | 9.1 s and 9.8 s (reader token, two sandboxes) |
| Search finds text in PDFs, scans, a phone photo, Office and mail files (0:55, 1:14) | **pass** | `drive2disk search 897074` found the OCR'd photo and the bank statement in 0.6 s over 2,041 files. On the paired machine: `evacuation drills` (OCR'd PDF), `high-rise methodology` (OCR'd .heic among 5 hits) and `'Bank A' 2026` (PDF, .msg, .eml), each 0.5–0.6 s over 20 files |
| Sync state shown (0:47, 1:31) | **pass** | status and search: "in sync with Drive as of … (14–16 s ago)". Status listed the 2 OCR'd files and the 1 with no text (`Calls/site-call.m4a`) |
| **Ask your agent to connect, click approve (1:03)** | **pass** | the agent called `connect_this_machine` with the pairing ID the sandbox printed and got the `/me?pair=…` link. The owner approved in their own browser, signed in through Cloudflare Access. The machine mounted Reports and team-notes **36.5 s** after the pairing ID appeared, including the owner's reading and clicking, with no command run again |
| A note in a shared space reaches another machine (1:42) | **pass** | 10.1 s. On the paired machine, a script written to `team-notes` ran from a new login shell |
| The person ends their own machine at `/me` | **pass** | the space became a notice. `drive2disk status` said: "ACCESS ENDED: the person this machine was approved for ended its access on their drive2disk page". The time from the click was **not measured**: the service keeps no End time, and the owner first ended a different, older machine of theirs |
| The admin ends one machine; the other keeps working | **pass** | laptop's space cut **12.4 s** after the End click (02:41:57.6 to 02:42:10 UTC), and a write there failed. The workstation, on the same token, wrote 0.4 s later |
| Machines never hold the Google grant | **pass** | on the paired sandbox, 0 files under `/var/lib/drive2disk`, `/home/u`, `/root`, `/etc` and `/usr/local/bin` contain `refresh_token`, `ya29.`, `client_secret` or `GOCSPX` |

### Found while running

1. **Fixed: the approval page overpromised renewal.** It said "it renews itself until you or the admin end it". With
   a writable space mounted, automatic renewal is off, and `drive2disk status` says so. The approval message, the
   checkbox help, the MCP text, `connect-a-machine.md` and `security-model.md` now say: renewed every 3 days, by
   itself, or by `sudo drive2disk reconnect` while a space it writes to is mounted. Commit d6bba94.
2. **Fixed: stale MCP tool description.** `connect_this_machine` told the agent to run the command again after
   approval. The machine connects by itself. Commit d8d9956.
3. **Fixed: "approve it within 1 minutes"** when the command is run again near the pairing's end. Commit 7f79c4c.
4. **Documented (follow-up below): `find ~/drive -type d` finds nothing below `~/drive`.** The folders are symbolic links, and `find` does
   not follow them. `find -L ~/drive` or `find ~/drive/Reports/` works. The voiceover names `find`; the docs do not
   say this.
5. **Open, documented: a transient `Input/output error`.** It came from `ls -l` on a file in a space just after it was written.
   The same command listed the file on the next line, and the script then ran from another shell. Seen once (rclone
   over S3); not investigated.
6. **QA tooling:** the first pairing run waited for the connect command to block. It does not: it prints the
   pairing ID and a background waiter mounts after approval. The script was fixed. One pairing ID expired before
   approval. A killed run left one sandbox, which Archil deletes after 1 hour idle.

## Results: the pitch video's claims

| Time | Claim | Verdict |
|---|---|---|
| 0:07–0:23 | agents reach Drive through an MCP connector; search, then download and read each file | **true** as a description of the Drive connector's tools (a search returns file metadata; contents need one read per file). The wording "the main way" is the owner's view |
| 0:24 | "grep, find, and directory traversal" | **true with a caveat**: `find` needs `-L` (finding 4). The video shows `ls`, `grep`, `rg`; `rg` is not on a fresh Ubuntu image |
| 0:47 | syncs and keeps track of sync state | **true** |
| 0:55 | converts to text for search | **true** |
| 1:03 | ask your agent to connect, click approve | **true** on production today; the footage itself shows a person running the command (noted on the video page) |
| 1:14 | faster for an accountant; photos nobody tagged | aim; the OCR of a photo is shown, nothing was timed |
| 1:31 | avoids the partial syncing of drives on desktop | **sourced, not compared**: Google's help says Drive for desktop streams by default (files downloaded when opened) and shared drives can only be streamed |
| 1:36 | more efficient than the Google Drive MCP | **true with caveats**: 36/36 both arms, 114k vs 212k token equivalents per task, median 50 s vs 57.5 s; one synthetic corpus, each task once, exec instead of a mount (`EVIDENCE.md` row 1) |
| 1:42 | existing Drive processes and people unaffected | **true**: the sync reads Drive only (GETs). The write-back beta is the one path that writes to Drive. Its switch is on in the committed configuration, and it copies nothing until the admin turns it on for a space |
| 1:42 (screen) | `cat find_reports.sh` "next morning, a new shell" | **staged**: the recorded command wrote the file minutes earlier (noted on the video page) |
| 1:06 (screen) | approval page: "it renews itself until you or the admin end it" | **was overpromising**; fixed (finding 1); the footage keeps the old text (noted) |
| 2:05 | OneDrive | an idea; the video says so |

## Results: the docs

The doc changes are in the same commit as this write-up.

- **Citations (`EVIDENCE.md`).** 22 of 30 rows checked out as written. Fixed:
  - row 5 pointed at row 24 instead of 25;
  - row 9 quoted 14.3 s and 14.6 s from `results/tear.md`. That file says 10.5 s cut and 10.7 s for the other
    machine; 14.3 s is the demo video and 14.6 s has no source. The row now gives the sourced figures, with 12.4 s
    from today;
  - row 18 cited the wrong write-up for the test-Worker note;
  - row 20 now names the two local-only `/oauth/*` status changes;
  - row 27 said the write-back beta was "off unless" the switch is set, but the switch is set in the committed
    configuration.
- **Consistency.**
  - **Review passes.** `why-drive2disk.md` said "nine rounds … thousands of randomized runs per round". It now says
    13 passes, 100–300 runs per model per pass.
  - **Guard cut.** `SPEC.md`'s "measured 13.9 s" had no source; it now cites 10.5 s (P12) and 12.4 s (today).
  - **Reads after End.** The time for reads to stop is now 16–31 s in all three places; QA run 12 measured 31 s,
    outside the old 16–21 s.
  - **Tutorial.** "Within about 20 s" became "within about half a minute".
  - **Production check.** Its "within 22 s" counted from the start of a wait that began before the click.
  - **Journey runs.** The 730-line run and the 678-line run are now labelled with their dates and builds.
- **Pairing limits (`security-model.md`).** It said "5 waiting pairings per network and 500 in all". The code allows
  5 per source address, 20 per network and 10,000 in all.
- **"Every search and status says 'in sync with Drive as of'"** was false as stated: `--json` output, spaces, and
  folders with no match print no such line. It is reworded.
- **Code tour line counts** all match.
- **Claims settled from the code:**
  - machines never get a Google token;
  - the only Drive writes are in the write-back beta;
  - the 3-day expiry is set on the Archil user;
  - the guard polls every 15 s.
- **The video in the repo.** The README and `demo/README.md` pointed only at the older captioned cut. The pitch video
  is now in `demo/`, with a scene table, its sources, the voiceover text and notes on what is staged or not measured.
  The older cut stays as the measured run that `EVIDENCE.md` cites.

## Not tested

- The time from the person's End click at `/me` to the cut (see above).
- A word-for-word walk of `docs/tutorials/first-folder-first-machine.md`. Its steps match the `record-machines.py`
  run (add a folder, token, one command, search, End), which passed, but the page's text was not followed line by
  line.
- Drive for desktop itself (claim at 1:31); the Drive connector's behaviour was read from its tool definitions, not
  run against the test Drive.
- Listening to the voiceover audio.
- Two links in `results/qa-e2e.md` point at files not imported into this repository (`../demo/footage/qa/`,
  `ui-restyle.md`).

## Follow-up: an agent skill for `~/drive` (15 Dec, builds `67db070` and `5abe6da`)

**What changed**

- **`drive2disk skill`** prints a one-page guide for agents, in the form of a Claude Code `SKILL.md`. It covers:
  - the layout;
  - what works: `ls`, `cat`, `grep -r`, `find -L`, notes in a space;
  - what does not: `find` without `-L`, `rg` on a fresh machine, writing in a Drive folder, audio, skipped items,
    per-file sharing;
  - six rules: no match is not absence; check OCR'd numbers against the original; quote freshness; run `status`
    before calling an error the end of access; never handle tokens.
- **`drive2disk skill --install`** writes the guide to `~/.claude/skills/drive2disk/SKILL.md`, as the person.
  Nothing is installed unless they run it.
- **Pointers to it:** `~/drive/README.md`, the connect command's last line, the MCP server's instructions and
  `docs/how-to/search-and-read.md` now mention it.
- **Wording fixed:**
  - the README's advice on "Input/output error" now says to run `status` first;
  - `AGENT.md` names the machine-wide search, notes `rg` and `find -L`, and no longer says every search prints the
    freshness line.

**Found and fixed**

The service re-copies a folder's search program and `AGENT.md` into idle folders after a deploy. It decided whether to
do so by the search program's hash alone, so a change to `AGENT.md` alone never reached existing folders: a fresh
machine still read the old text after the deploy. The version now covers all three files it copies. Commit 5abe6da;
sync model 300/300 (4,200 steps).

**Checked**

| Check | Result |
|---|---|
| Reader tests | 65/65, including a new case: print, install only when asked, copy identical, file owned by the person |
| Unit tests, `tsc`, generated docs, bundle check | all pass |
| Local install, without sudo and through sudo | file owned by the person both times |
| Fresh Archil sandbox on production, reader token for Reports and team-notes | the connect output points to the skill; `~/drive/README.md` has the new lines; `drive2disk skill` printed 65 lines; `~/.claude` did not exist until `--install`, which then wrote the file owned by the person |
| `find` on the same sandbox | `find ~/drive -maxdepth 2`: 4 entries; `find -L`: 17 |
| `AGENT.md` reaching existing folders | before the fix: still the old text after the deploy. After it, from the first sync cycle: the new text |

**In a real Claude Code session (15 Dec, 03:42–03:51 UTC)**

The test ran in a fresh Claude Code cloud container, a different machine from the one that ran the checks above.

1. It ran the one command with no token. The owner approved the pairing at `/me`, and the machine mounted Reports
   and team-notes.
2. It ran `drive2disk skill --install`, which wrote `/root/.claude/skills/drive2disk/SKILL.md`.
3. It started a separate `claude -p` process from `/tmp`, told nothing about drive2disk except that "there are
   company documents under ~/drive". The task: summarise the methodology of the 2026 Bank A lending review, say how
   up to date the copy is, and list every file in Reports whose text mentions methodology.

| Check | Result |
|---|---|
| The skill is listed when the process starts | yes, under skills and slash commands |
| The skill is used | yes: its first tool call was `Skill drive2disk` |
| What the agent did | `drive2disk status` and `~/drive/README.md` first, then `AGENT.md`, `drive2disk search methodology` and `grep -ril methodology text/`, then read the text of the files it cited |
| Rules followed | It quoted freshness ("matched Google Drive as of 2026-12-15 03:46 UTC … no sync warnings"). It cited the file under `corpus/`. It marked which hits were OCR'd, Google Docs or a photo. It said which file it could not check: the audio file has no text, so it read its transcript. It noted on its own that the copy is dated 18 March while the sign-off asks for "the final PDF" |
| Answer | correct: 13 of 20 files mention methodology, found the same way by search and by grep |
| Failed reads | none |
| The parent session's own skill list | `drive2disk` appeared during the session, after the install, with no restart |

**Not tested**
- The MCP instructions text as an MCP client shows it after the deploy (this session's connector keeps the
  instructions it had at connect).

