# Journey audit: is what the product tells people true? (2026-12-12)

**Verdict.** Every timed promise held, on the first run as on the last:
- End, revoke, folder removal and space deletion each take effect within the minute the admin page promises, on
  every machine;
- the token's other machine keeps working;
- the ended machine can come back with the same command.

What was wrong was what people were *told* at those moments. The first run found 5 product statements that were
false (below), plus related ones found in review; they are fixed in `a0e5235`. Run 4 then found two more,
fixed in `8183f92`. Both builds were deployed. The last run (run 5, on `8183f92`) checked 730 lines against
ground truth with 0 false, and kept 11 of 11 promises. 450 lines have no rule, almost all README prose. They are
listed in the evidence, not hidden.

## Why this was needed

The demo found a bug the existing end-to-end checks had passed for days: right after connecting, the person's own
`drivesearch status` said the guard was "NOT running" (fixed in `17fa880`). The check existed (P3b in `pre9.py`),
but it ran after a step that slept 12 s, and it grepped one line. Two things in how the checks were written caused
the gap:
- **Convenient moments.** Checks ran when the harness was ready, not when a person first looks: right after
  connect, a few seconds after the admin acts.
- **Hand-picked lines.** Each check grepped one substring, and nothing listed which printed statements no check
  covered.

## What the audit does (`app/worker/test/e2e/`)

**Machines.** `journey.py` drives two fresh Archil machines and the real admin page:
- A: person `u`, pasted command, rclone;
- B: root on the Archil client with the same token, plus person `v` with a second token.

**Moments.** It samples each at the moments people act:
- connect (immediately after, and 20 s later);
- the space shared across machines, and search;
- the admin Ends A (+2, +15, +60, +90 s);
- A runs `sudo drivesearch reconnect`, then the command again;
- revoke (A and B);
- the admin removes a Drive folder, then deletes the space (v), each sampled the same way.

**Captures.** `cap.py` captures everything shown on the machine:
- `drivesearch status` as the person and with sudo;
- each `~/drive` entry, with an actual list, read and save in every folder;
- notices, README, `~/drive-unsaved`;
- the machine's truth: guard processes, mounts, the store's state, the guard log.

Page tasks record the admin's dialogs and rows. Every shown line goes through a rule that checks it against
ground truth:
- the service's state;
- the process table;
- the actual read or write;
- the test's own actions (which session the admin ended, when).

A line no rule recognises is UNCHECKED and is counted. Each admin dialog's promise is also checked as a timed
promise.

## Findings (run 1 on `17fa880`) and fixes (`a0e5235`)

| # | What a person was told | What was true | Root cause | Fix |
|---|---|---|---|---|
| 1 | Admin removed a folder, then deleted the space. Notice and status said "this machine's access was ended (the token was used on too many machines, or the admin ended it)". The guard stopped | The session was live: the admin page listed it. Only the space was deleted | The service reported a session "ended" whenever it held no folder right now (`mine.size ? "live" : "ended"`). The guard took that as the session being over; status ignored it | The service says "ended" only for a session that is (closed, run out, never named), always with a reason. Status and guard share one test |
| 2 | After a space was cut: "automatic renewal: off, because a space you write to is mounted here" | Nothing was mounted | The wording ignored `cut` | Says "off, because a space you wrote to was taken away here; run `sudo drivesearch reconnect` to renew" (the guard's actual rule) |
| 3 | `~/drive/ACCESS-ENDED.txt` on a machine whose folders all worked again after re-pasting the command. Later notices were appended below the stale one | Access was live | Only ever appended; nothing removed it | A connect that mounts again removes it |
| 4 | README "Here: a, b, space" and "Shared spaces: space (you can write)" after the space was cut | The space was gone | Written once at connect | README no longer lists folders; it points to `drivesearch status` |
| 5 | After End, `sudo drivesearch reconnect`: "This machine's access cannot be renewed: This machine's access was ended and cannot be renewed. Ask the admin for a new command." | The same command worked (4.6 s), as the End dialog promises | Three hand-written strings about one policy | Refusals after End, past the renewal window, or for a copied key say to run the one command again (the token still works). Prefix "Renewing by key did not work:" |

Found in review (The reviewer's root-cause analysis of the above), same causes, also fixed:
- Right after a space was deleted, status showed it as a working folder for up to one guard period: its listing
  came from rclone's cache. Status now asks the service first ("removed by the admin … (being taken away here)").
- `drivesearch search` stopped with "cannot be read although the token is still valid" (exit 4) at a space
  already taken away, and searched nothing else. Now it skips that space and says so.
- After a refused reconnect, root's status said "not checked … (exit 0)" while the person's said "ACCESS ENDED"
  (exit 4). The person's key is now removed with the session, and both say "Nothing is mounted on this machine.
  Run the one command from the admin page again." (exit 4).
- With every folder removed, status said "active" with exit 0. Now it ends with "No folder is available on this
  machine now", exit 4.
- The notice ended with "ask the admin for a new command" for every cause. Now it says "Run `drivesearch status`
  for details and what to do". The admin-ended reason says how to get back.

The review named two shared causes:
1. Three levels of truth (token, session, per-folder credential) were collapsed into one word.
2. Statements were computed from a stale or local source (the state file, a cache, an append-only file) while
   the truth lived in the service.

The fixes remove each instance rather than patching wording.

## Checks

- **Access model** (`test/tear/access.tear.ts`).
  - The invariant "status by key said live while the session holds nothing" was itself the bug. It is replaced
    by: "ended" if and only if the session is ended (with a reason), and each folder's `live` flag equals what
    the session holds.
  - A new step, `removeall`, removes every folder and then asks by key. On the old service it fails at once
    (`said ended while the session is live (holding 0 folders)`).
  - That step also surfaced a model rule that was too strict, on the old code too (replayed): a release by key
    ended a copy's renewal of the same lineage. The service cannot tell a copy from the machine, and ending the
    copy is wanted, so the rule now counts the same lineage as the key's own.
  - Result: 900/900 runs pass.
- **Reader** (`test/reader-cut.py`): 47/47, lint clean. Four new cases (the fourth is finding 7):
  - status after a cut, with a folder the service dropped: fails on the old reader;
  - connect clears ACCESS-ENDED.txt: fails on the old reader;
  - the guard with a live session holding nothing: passes on the old reader too, because the old reader was
    right given a correct answer; it pins the reader's side.
- **Production, faults off.** Five journey runs:

| Run | Build | Lines checked | FALSE | Unchecked | Promises kept |
|---|---|---|---|---|---|
| 1 | `17fa880` | 595 | 86 (the 5 findings, repeated at each moment, plus checker bugs since fixed) | 610 | 10/10 |
| 2 | `a0e5235` | 684 | 0 | 527 | 12/12 |
| 3 | `a0e5235` | 678 | 2: a capture race, the guard cut between two reads of one capture (guard log and capture both 12:43:09); the capture now re-reads `~/drive` after the statuses | 526 | 12/12 |
| 4 | `a0e5235` | 735 | 15: findings 6 and 7 below (A:u's notice lines are genuinely false; B:root's were a checker bug, the late-file result shared across machines, now per machine) | 450 | 12/12 |
| 5 | `8183f92` | 730 | **0** | 450 | 11/11 (see below) |

### Run 4 findings, fixed in `8183f92`

| # | What a person was told | What was true | Fix |
|---|---|---|---|
| 6 | After a revoke, the notice said "Files saved here after access ended did not reach the space." | On A (rclone), a file saved right after the click returned 0 and reached the space. The service cuts the key first, but rclone's upload that was already authorised still lands. On B (native) the save was refused | The notice and status now say files saved since then *may not* have reached the space, and to check it from another machine before saving again. The README says saves stop reaching the space "within seconds". The audit's "late files never reach" promise is now a measurement, because the product no longer promises it |
| 7 | After End and a refused `sudo drivesearch reconnect`, status said "Nothing is mounted on this machine. Run the one command…" but not why | The refusal reason was known at the refusal | Connect records the reason, and status prints it ("Nothing is mounted on this machine: Renewing by key did not work: …"). A new reader case pins this |

**Measured in run 5** (`measures.json`):
- a file saved on A right after End: refused, did not reach the space (the space was already cut);
- a file saved on A (rclone) right after the revoke: saved and reached the space;
- a file saved on B (native) right after the revoke: refused.

The space is cut within seconds, not instantly. The words now say so.

## What is not covered `[untested]`

- **Expiry and renewal moments.** The three-day expiry, RENEW-SOON.txt, automatic renewal and the guard's cut
  before expiry need the faults deploy (shortened lives). These were checked in pass 9 (P15–P17), but not by
  this audit's line-by-line rules.
- **Machines past the 25-session limit**, a copied key, Google disconnect (not run on the owner's instruction),
  admin-token rotation.
- **Statements of fact with no rule** (run 5: 23 lines). Most are "last sync changed: copied/deleted/moved" (22): the
  service keeps no ground truth to check them against. The other is one search total. The other 427 unchecked lines are
  README prose: the audit only checks that the README no longer names folders.
- **The admin page beyond its dialogs and machine rows**: folder cards, sync state and counts are not checked
  line by line.
- **One run per build per day** on a small synthetic folder (8 and 4 files); the corpus folder (2,041 files) was
  not used, to keep each run near 9 minutes.

## Evidence

`results/raw/journey-20261212/`:
- `before/`: run 1's texts at the moments of findings 1–5;
- `run4/`: summary and promises for findings 6 and 7;
- `run5/`: the final run. It has the summary, promises, measures, every claim with its verdict, the run log, and the
  captures with the service's truth for each moment. Page screenshots are not committed (134 MB).

All files are scrubbed of tokens, keys, Drive links and Drive IDs. The folders are synthetic (`ds-demo-b`,
`ds-demo-c`). Run: `cd app/worker && python3 test/e2e/journey.py <out-dir>`.
