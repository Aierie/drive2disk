# Tear models of the Worker: from three races to a clean design

**Verdict.** The loop asked for (Tear, then a root-cause analysis by the reviewer, then a fix, until the design is clean
and the end-to-end and deployed checks pass) ran ten times. It ended with a design that has one rule for each
thing that used to be decided ad hoc. Pass 4's finding came from the deployed runtime, not the model; it is
fixed, and the models now cover that case too. Pass 5 added shared spaces (plain write disks for teams). Its two
findings came from the deployed end to end, not the model: one was in the reader, and one was a person not being
told that their access had ended. Both are fixed and checked on the deployment. Pass 10 checked every line the
product shows people against ground truth; its 7 false statements are fixed, and the last run had none.

| Pass | Found by | Bugs | Root cause (the reviewer) | Fix |
|---|---|---|---|---|
| 1 | Tear | 3 races (below, "Pass 1") | SQLite used as a log of what already happened at Archil; each operation decides once, from a snapshot, before its awaits | Intent-first ledger: a row before every Archil create, one synchronous `justified()`, mutations only change rows, a single-flight reconciler is the only deleter |
| 2 | Tear | Alarm set only after a *failed* pass; the audit's nickname pattern could never match a reader | P5: wake-ups set by whichever path remembered to. P6: one name made and parsed in two places | `src/wake.ts`: the alarm is derived from rows. `src/names.ts`: every name has one definition. Disconnect as intent. One reconciler per lifecycle |
| 3 | Tear (3 actions per round), then a review by a separate agent | A revoke during a connect's create left rows with no alarm until its request ended; plus 7 from the review (below) | The same two patterns, in places pass 2 missed | Wake with the mutation, in one synchronous block; instance-tagged disk names; past-due retries at 30 s; a Google grant epoch; and the rest below |
| 4 | **Deployed runtime** | A user created by a connect whose answer was lost **leaked**: the reconcile looked it up by name, did not find it, and dropped the row | Archil's user list lags a create by 67 to 347 ms (measured). The fake listed users at once | A pending row whose user is not listed is kept and looked up again until it is 2 minutes old. The fake now lags (0, 200 or 400 ms on the model's clock), and the model finds the old behaviour |
| 5 (shared spaces) | Tear (5 planted bugs caught), the deployed end to end, then probes | rclone `--daemon` died with the one command's shell; a revoked writer's client kept reporting saves as done although none reached the space | Not the reviewer's: from the probes. The design's cut-off was right (writes and reads end within ~0.1 s, measured); the reader assumed the server's refusal reaches the person, and it does not, through a write-back cache | rclone as its own session; a reader guard that checks every 15 s and unmounts a space the token may no longer write, leaving a notice. Both checked on the deployment |
| 6 | A review by a separate agent, a new Tear check, and a person who is not root | Root wrote by path in the person's home (rescue, README, state); an ended session could be justified again after a failed connect; only root could save in a natively mounted space | Root working inside a tree the person can change; an answer the guard treats as lasting that was not; every earlier test ran as root | Root's state and mounts in its own folder, every write in the home as the person; a session past the limit is ended once, when a newer one is handed out; people who are not root save through rclone mounted as them. Checked on the deployment (P1–P6, 15/15, G4–G7, races 11/11) |
| 7 | A review by a separate agent, a restart in the model, then production | Root still loaded the person's Python user site and `.curlrc` (HOME kept through sudo) and read the old state folder in the home; other users could reach native mounts; runs and guard checks interleaved; sessions never released; credentials no one held survived a restart. Then, from production, in the fix: a guard that moved to a new program copy forgot whose home it served | Whose home, and tools' configuration, taken from the ambient environment; a lifecycle combination with no owner | Identity from `SUDO_UID`, root's environment rebuilt and Python isolated, enforced by lint; a closed store with a person-only ACL; one store lock; `replaces`; never-handed-out rows justified only while their connect runs. Checked: Tear, 19 local reader checks with mutations, races, and P1–P8, G4–G7 on production (5958ba1) |
| 8 | A review by a separate agent, then the model (twice, while the fix was being written) | A guard of an older version, or one that re-executed itself, was taken as proof the new state was guarded; a session whose answer was lost, or whose token changed, was forgotten while live; a failed rerun left a state that made the guard post a false "too many machines" notice; root read space files (a link to `/etc/shadow`, a FIFO); the person's status always said the guard was not running; root trusted other users' process names. From the model: an abandoned connect could be handed out after the next run replaced it | Liveness and identity proved by something that names nobody (a held lock, a process name, rows); the service naming what the machine must remember; a lock that serialises but leaves the state untrue | The guard's lock names its pid and program copy, each run replaces the guard, no self re-exec; the machine names its session and keeps it until the service says it ended; an ended name is final (a tombstone); the state is emptied right after teardown; root reads mounts only as the person; root trusts only root's processes. Checked: Tear, 26 local reader checks (11 new or changed, all failing on the pass-7 reader), races with a new `names` scenario, and P1–P11, G4–G7 and shared spaces 15/15 on production (fb1b4d1) |
| 9 | A blind review by a separate agent of steps 1–4 (below, "Pass 9") | Expired sessions invisible yet renewable; End and replaces acted on one name while a machine is a lineage; and the rest below | A machine is its lineage, not one session name | Sessions listed while a key could renew them; End, replaces and status act on the lineage (`b215162`) |
| 10 | **The journey audit** (`test/e2e/journey.py`, `results/journey.md`): every line shown to a person or the admin, checked against ground truth at the moments they act | 7 false statements, none about access itself: "access was ended" for a live session holding no folder (the guard stopped); stale renewal wording, README and ACCESS-ENDED.txt; reconnect advice contradicting the End dialog; a deleted space listed from cache; "late saves did not reach the space" when an rclone save after a revoke did | Three levels of truth (token, session, per-folder credential) collapsed into one word; statements computed from a local or stale source (state file, rclone's cache, an append-only file) while the truth lives in the service | The service says "ended" only for an ended session, with a reason; status and search ask the service first; words hedged to what was measured (`a0e5235`, `8183f92`). Run 5 on production: 730 lines checked, 0 false, 11/11 promises |
| 13 | **Production** (the first real sync failure), then Tear and the reviewer (below, "Pass 13") | A folder that kept failing alerted after ~31 min, not 15; the next retry sent "syncs again" while it still failed; a removed failing folder got "removal keeps failing" | "Failing" read from what the job is doing now (`state`), not how the last syncs ended (`errors`) | `fail_since` on the row; failing while `errors > 0`; one failure run is one incident (`d1a8c40`) |

What makes this class of bug impossible now (`src/reconcile.ts` and `src/wake.ts` carry the rules):
- **Rows say what should exist.** Every Archil user and disk gets its row, with a name chosen in advance, before
  the create. A lost answer is found again by that name.
- **One predicate.** `justified()` decides whether a credential may exist. It is synchronous and reads only
  SQLite. `connect()` hands out only rows that pass it, with no await between the check and the reply.
- **Only reconcilers delete.** Revoke, admin-token replacement, folder removal and disconnect change rows and ask
  for a reconcile, in one synchronous block that also sets the alarm. Cloudflare commits that block together.
- **The alarm is derived.** The alarm is set if and only if some part's rows are due, and never later than the
  earliest due time. Nothing else calls `setAlarm` or `deleteAlarm`.
- **Names have one definition** (`src/names.ts`), and a round-trip test checks them.
- **Backstops claim only what is provably theirs.** The hourly audit deletes only Archil users with this
  service's nicknames that have no row, and `dsf-<instance tag>-…` disks of *this* object with no row. Another
  instance on the same Archil key (wrangler dev, staging), or an older `ds-…` disk, is never touched.

## Shared spaces: plain write disks for teams (2026-12-11)

**What it is.** The admin page has a "Shared spaces" section. A space is a plain Archil disk with no Drive folder
behind it and no sync. A token can be given a space read-only (the default) or ticked "can write". Several people
can write a space at once. Archil's shared mount is last-write-wins, with server-side creates, renames and deletes.
Drive folders stay read-only for everyone, the admin included. Deleting a space needs its name typed, on the page
and on the server, and there is no undo.

**How it fits the design.** A space is a `ds_folders` row with `kind = 'space'`. The sync loop skips it (`syncRows()`).
Removal goes through the same reconciler as a Drive folder. A token's write grant is `ac_tokens.write`. Each
credential row carries `mode` (`ro`/`rw`), which decides the Archil user's `readOnly`, and `justified()` has one new
line: an `rw` row whose token may no longer write that space (`mayWrite()`) is not justified. Disconnecting Google
removes Drive folders only. A token left with no folders is deleted; spaces and their tokens stay.

### Model (`test/tear/access.tear.ts`, `sync.tear.ts`)
New actions: create and delete a space, and tokens with and without write on it. New checks, after every reply:
`drive-folders-read-only`, `write-only-if-granted`. Once quiet: `live-folder-has-disk`, `drive-disks-read-only`,
`archil-mode-matches-row`, `disconnect-keeps-spaces`.

| Run | Result |
|---|---|
| access, width 2 and 3 | 300/300 [ran-model] |
| sync, width 2 and 3 | 300/300 [ran-model] |
| access after the guard's `/r/status` change | 100/100 [ran-model] |

Planted bugs, each found by the model [ran-model]:

| Mutation | Caught by |
|---|---|
| S1: every Archil user created read-only | `archil-mode-matches-row` |
| S2: disconnect removes spaces too | `disconnect-keeps-spaces` |
| S3: disconnect purges every token | `disconnect-keeps-spaces` (once the check was fixed: a purged token is deleted outright, so the check now asks that the token still exists) |
| S4: write ignores the token's grant | `write-only-if-granted` |
| S5: the admin may write Drive folders | `drive-folders-read-only` |

### Deployed runtime (faults deploy, `test/deployed-races.mjs`)
check, faults, revoke ×10, remove ×4 and burst all pass on the Worker with spaces [ran-deployed]
(`raw/spaces-20261211/deployed-races/`). The faults alarm came in 4 s, not 30 s, because an earlier alarm was
still set; the derived alarm is "never later than", so this is allowed.

### End to end on production (fresh Archil sandboxes, the real admin page)
`raw/spaces-20261211/` (`sp-e2e.py`, then `s8-check.py`, `sp-revoke.py`, `sp-readrevoke.py`, `guard-check.py`).

| Step | Result |
|---|---|
| S1 create a space on the page; its disk is made at once | pass [ran-deployed] (the 0.048 s time is meaningless: the space existed from a crashed first try) |
| S1 tokens: three can write, one read-only, as listed on the page | pass [ran-deployed] |
| S2 two writers on two machines: B opens A's new file, and sees it in an already-listed folder | pass, 0.0 s both [ran-deployed] (P1, a separate probe: also 0.0 s in a listing B had cached) |
| S3 A reads B's edit | pass, 0.0 s [ran-deployed] |
| S4 the read-only token reads; writes refused | pass, 5/5 EROFS [ran-deployed] |
| S5 `drivesearch search` finds a file in a space (plain text search, said so) | pass [ran-deployed] |
| S6 revoke on the page; a new connect is refused | pass, row shows Revoked 0.599 s after the click [ran-deployed] |
| S6 "writes fail after a revoke" | First reported **FAIL** ("writes kept succeeding for 77 s"). **That was a harness fault**: the probe took `$?` from `head`, not from the write, so every write logged success. Re-scored from the saved error text (correction below): the native client refused the revoked machine's writes 0.2 s after the revoke and its reads 0.3 s before the recorded revoke time (clock skew); no write succeeded after. **pass** [ran-deployed, re-scored] |
| S7 delete the space (name typed); a reader is told it was removed | pass, card gone 1.035 s after the click [ran-deployed] |
| S8 rclone route, writable and read-only (first run) | **FAIL**: rclone started with `--daemon` died when the one command's shell ended |
| S8 again after the fix (`start_new_session`, no `--daemon`) | pass [ran-deployed]: both rclone mounts alive after the commands ended; an rclone write read natively after 1.5 s, a native write read through rclone after 8.5 s; the read-only token over rclone: 5/5 EROFS |

**What a revoke does to an open writer** (separate probes, two machines):
- P3, writes. The ledger held no credential of the revoked token 8 s after the revoke. The last of its writes to
  reach the space was written 0.1 s after the revoke; none of the next ~640 arrived (one a second for 11 min)
  [ran-deployed]. ~~But every one of those writes *succeeded on the revoked machine*~~: **wrong, a harness
  fault** (correction below). The native Archil client *refused* them: from the next write on (one a second,
  so within ~1 s), every write failed with "cannot create …".
- P4, reads of what others write. The revoked machine read one file that the other wrote 0.1 s after the revoke,
  and none of the next 200 ("No such file or directory") [ran-deployed].
- So the service's cut-off holds both ways within about a second. What was missing was telling the person *why*:
  on the native client their saves fail with "Permission denied" and no explanation; on the rclone route they
  are accepted into rclone's cache and the uploads get 403 (`pass5/gc3`), which *is* silent loss.
- **Correction (pass 6).** The P3 and S6 probes recorded `$?` after `… 2>&1 | head -c N`, which is `head`'s
  status, always 0. Their "writes kept succeeding" was the harness, and the earlier write-up's "the client
  never reported a failure" was wrong for the native client. The saved logs hold the error text, and re-scored
  they show the native client refusing writes within about a second of the revoke (S6 in both runs: first
  refused write within 0.5 s). The scripts now keep the write's own status (`sp-e2e.py`, `sp-revoke.py`). A
  search of every probe script for the same pattern found one more: `a5.py`'s "`update-token` returned success
  with another disk's token" (corrected in `access.md`). The R5 and `sp-readrevoke` probes judge by text and
  are unaffected; gc3/gc4's `rc=` has no pipe and is right.

**Fix: the reader's guard** (`drivesearch guard`, `reader/drivesearch-cli.py`). The one command starts it when a
writable space is mounted, one per home directory. Every 15 s it asks `/r/status`, which now gives each folder's
`kind` and `writable`. When the token may no longer write a space, the guard unmounts it and leaves a read-only
notice file in its place, so later writes fail with "Not a directory" and `cat` says why. `drivesearch status` says
the same. A network failure, a 5xx or a 429 keeps the mount (the service still enforces); a hostile user can stop
the guard, which only stops the warning. Also fixed on the way: `drivesearch status` called any HTTP error, a 5xx
included, "access ended". Local test against a fake service: a 500 keeps the mount; removal and revoke cut; a
non-empty directory is never removed [ran-local].

Guard on real mounts (`guard-check.py`, one sandbox, three writers of one space) [ran-deployed]:

| Check | Result |
|---|---|
| A guard runs for each of the three connects | pass, 3 processes |
| Files written before the revoke by the two writers to be revoked are read by the third | pass |
| Native writer revoked: space replaced by the notice, then a write fails "Not a directory", no mount left | pass, 6.0 s after the revoke |
| rclone writer revoked: the same | pass, within 11.5 s of the revoke |
| The third writer, still granted, keeps its mount and writes | pass |
| Space deleted: its last writer's mount replaced by the notice; `drivesearch status` says why | pass, 1.1 s after the delete |

With a check every 15 s, a cut comes within about 15 s of the revoke, plus one `/r/status` round trip. Writes in
that window are lost as before; the notice says so.

The Drive-folder end to end was run again after the reader change (`raw/spaces-20261211/drive-e2e-guard/`,
`drive-r5-guard/`) [ran-deployed]: A5, R1 (3.2 s), R2 (5/5 EROFS), A7 (0.529 s), R5 new session refused, A8
(3.043 s, reader told), A1 (44.5 s) pass. R5's open-session probe did not start in that run (the old harness:
no `/tmp/r5.log`), so R5 was not run there [harness fault, not a result]. In a rerun with the start check, R5
passed: the last good read was 0.7 s after the revoke, and the first failed read 1.2 s after it. `e2e2.py` now has the start check too.

### Pass 5: A review by a separate agent of spaces and the guard, and the fixes

The reviewer reviewed the spaces code and the reader (read-only). It found **no authorization hole on the server**: no
way for a token to write a Drive folder or an ungranted space, keep write after the grant goes, or get a writable
Archil user with a read-only grant. The findings were in the reader and in one rule kept in two places.

| # | Finding | Root cause | Fix | Checked |
|---|---|---|---|---|
| 1 | The guard asked "may this *token* write?", but credentials are deleted per *session*: a machine whose session was ended past the 25-session limit stayed "writable" and lost saves unseen | Two definitions of "may this credential exist": `justified()`, plus a session limit applied only in the reconcile | The limit moves into `justified()`; `/r/status?session=` answers from that session's own rows through `justified()` (`sessionStatus()`) | Model: limit 2, `status-matches-credentials` and `session-limit`; M1 (token-level status) and M2 (no limit in `justified()`) each caught at step 3 [ran-model]. Deployed: G5 |
| 2 | Any unexpected error (a read timeout, an HTML 200, a half-written `state.json`) ended the guard, and nothing noticed | The guard was started once by one code path, like the alarm before `wake.ts` | No exception ends it; it keeps the mount on anything it cannot read; one per home; `drivesearch status` reports it and restarts it; `state.json` is written whole (rename) | Local: killed guard restarted by status; garbled state survived; second guard steps aside [ran-local] |
| 3 | Lazy unmount leaves open files and shells inside on a detached mount that keeps accepting writes | Read-only-era teardown reused for writable mounts | `cut()` ends the mount's own client process (exact match on its mount point) before unmounting | Local, real rclone FUSE: an open file and a cwd inside fail 0.5 s after the revoke [ran-local]. Deployed: G4 |
| 4 | Any 4xx but 429 counted as "access ended" (a proxy's 403 would unmount every writer) | "Refused" taken as "revoked" | Cut only on the service's codes for ended access (`revoked`, `ended`, `unknown`, `missing`, `no-folders`) or a session/folder status | Local: 9 cases (ok, 500, proxy 403, uncoded 403, HTML 200, malformed body keep; revoked, session ended, folder not held cut) [ran-local] |
| 5 | rclone uploads unsent cached files the next time it runs with that cache: stale work over teammates' newer saves | One cache shared by every mount of a space | A cache per mount (session); unsent files (rclone's `vfsMeta` `Dirty`, checked on real rclone here) are copied to `~/drive-unsaved` and named in the notice, never uploaded | Local [ran-local]. Deployed: G6 |
| 6 | Two development routes deleted a space with no name typed | A rule enforced in a wrapper (pass 4's "second authority") | The check moves into `Folders.remove()` | Model: `space-needs-its-name`; M3 caught [ran-model] |
| 7 | `connect.py` cleanup: loose `pkill` pattern, a hung unmount aborted the run, a failed run left writable mounts unguarded, notices removed by flag not content | as 3 | Exact process match, timeouts caught, this run's mounts undone on failure, notices recognised by content, `stop_guard` waits for the old guard | Local syntax and the deployed runs below |
| 8 | Root acted on paths in a user-writable folder | — | `cut()` never acts through a symbolic link; the notice is created with `O_EXCL|O_NOFOLLOW` | Code review only [untested] |
| 9 | A space named `README.md` crashed `connect.py` | — | `README.md` and `ACCESS-ENDED.txt` are reserved mount names | [untested] |

Overclaims the reviewer found in this write-up and the runbook were corrected: the confirm is now enforced on every
route; the guard's timing depends on it running (now restarted by `drivesearch status`); "not saved" became "did
not reach the space" with the rescued files named; the session limit is in the runbook. S4 and S8's "EROFS" show
the *client's* read-only mount; G7 below checks that Archil itself refuses a read-only user's write.

The guard, `connect.py` and `cut()` are outside every Tear model; they are covered by the local tests and the
deployed checks only.

Two more findings came from re-running the deployed races on the pass-5 code; neither was in the service:
- **"Due, but the alarm is null"** (remove race, once). The ledger was read while an alarm handler ran:
  Cloudflare has consumed the alarm that woke it, and the next one is set when the handler ends (the read came
  ~0.1 s before the alarm was due to fire). The ledger now says `alarmRunning`, and the check reads again once
  the handler has ended. The same shape in the model (access, width 3, 1 of 270: an alarm kept while a
  reconcile kicked by an action was still running) was the model's notion of quiet: `settle` now waits until
  both reconcilers are idle.
- **"Archil user with no ledger row"** (faults race, 3 of 24 runs). A trace (kept by the service on a
  `DS_TEST_FAULTS` deploy only) showed the lost-answer row looked up, its user found, `DELETE` answering 200, and
  only then the row dropped; nothing deleted the user again, and it was gone within ~0.3–0.7 s (in a later run, up to 1–2 s). Archil sometimes
  lists a user for a moment after its delete has answered 200 (18 timed deletes outside the races never showed
  it). The service never relies on a deleted user being unlisted; the checker did. The checker now re-reads for up
  to 10 s, and the Tear fake lists deleted users for 0, 400 or 800 ms (access 100/100 still passes).

#### Pass 5 on the deployed Worker (`raw/spaces-20261211/pass5/`)

**Deployed races** [ran-deployed], on a `DS_TEST_FAULTS` deploy of the pass-5 code (production was then
redeployed with no flags):
- First runs (`races/`, `races2/`, `faultloop*`): the two harness findings above. Remove failed once ("due, but
  alarm null"), and faults failed 1 of 19 in a loop ("user with no row"); the trace is in `faultloop/`.
- After the harness fixes (`races3/`): check, faults, revoke ×10, remove ×6, burst and restart pass, and 10
  more faults runs pass: **16 of 16**. In one run the checker had to re-read Archil for 2 s before a deleted
  user stopped being listed (`deletedStillListedS`).
- Archil's delete lag measured alone (`dellag.txt`, `dellag2.txt`): 18 timed deletes, none listed after the
  DELETE answered. It shows up only under the races' load, so the measured bound is "up to about 2 s, seen in
  the races".

**Tear** [ran-model] (`tear/`): access and sync, widths 2 and 3, 300 runs each: **all pass** (access with the
session limit at 2 and Archil's delete lag in the fake).

**Reader guard on production** [ran-deployed]: sandboxes connected with the real one-command reader to
production, version 0cd2e39b (the archil-client fix below, no flags). Scripts in `scripts/`.

| Check | What it shows | Result |
|---|---|---|
| G7 | A read-only token's own S3 keys, used by rclone without `--read-only`, cannot write: Archil answers 403 AccessDenied | **pass** (`gc2b/`) |
| G4 | A native (archil-client) writable mount with a file held open: after the revoke, writes through the open file fail, and the guard cuts the mount | **pass** in `gc2b/`: writes through the open file failed from 0.7 s after the revoke, none after; cut at 8.5 s. **FAILED** in the first run (`gc2-before-client-name-fix/`): see below |
| G5 | A machine whose session is pushed past the 25-session limit by 25 newer connects is cut, and the notice says why | **pass**: cut 18.5 s after the first of the 25 |
| Other writer | A writer whose access never changed keeps its mount and can write | **pass** |
| G6 (as first written) | A file written through rclone after the revoke is moved to `~/drive-unsaved` | **FAIL** (`gc2b/`), and the criterion was wrong: rclone did not have the folder cached, so the late writes were refused at once (`Input/output error`, `Directory nonexistent`). Nothing was accepted, so nothing needed rescuing |
| G6 (rewritten) | No silent loss: every write after the revoke is refused, reaches the space, or is rescued and named in the notice | **pass** (`gc4/`): with the folder warm in rclone's cache, the six late writes returned 0, all six reached the space, the mount was cut, and `late-1.txt` (still marked unsent at the cut) was also copied to `~/drive-unsaved` |

What the two rclone runs show, and what they do not:
- In the probe `gc3/` (warm cache, a separate run), the late writes returned 0, rclone's uploads got **403**, and
  the files stayed in the cache marked unsent: the case the rescue is for. In `gc4/` the uploads of the same
  kind of late writes **reached the space**. So for some seconds after a revoke, a revoked writer's uploads
  may or may not still land; it varies by run. That is within what P3 measured (the last write to land was made
  0.1 s after the revoke), but here they landed over ~6 s of late writes. [measured, 2 runs; the window is not bounded]
- G6 was not run with uploads refused *and* the guard cutting the mount in the same run: the rescue path is
  [ran-local] (real rclone, fake service) plus gc3's 403s, not [ran-deployed] end to end.

**The archil-client fix.** The first guard run (`gc2-before-client-name-fix/`) failed G4: the native client runs
as `/opt/archil/archil-client`, and `stop_client` matched only `archil` and `rclone`. The mount was unmounted
lazily, so a file held open kept a working handle (the failure Finding 3 was about). Both the guard and
`connect.py` now match `archil-client` too (commit "Guard and connect: the Archil client runs as
archil-client…"); G4 passed in the next run.

**A broken reader on production, 21:55–22:42 UTC.** An edit to `connect.py` for Finding 7 removed four
functions (`safe_name`, `install`, `native_ready`, `native_mount`). The syntax check passed, but every
reader connect to production in that window failed with a `NameError` before mounting anything. It was found
by the first guard run on production, not by the local tests (they did not run `connect.py`'s mount path).
The functions were restored, and `npm run deploy` now runs `pyflakes` over `reader/*.py` first and stops on an
undefined name (checked by planting one) [ran-local]. Anyone who ran the reader command in that window got an
error and no mounts; running it again works. No data was at risk: the failure came before any mount.

### Pass 6: root in the person's home, an ended session that came back, and who can save

**On the deployed Worker before the pass-6 changes** (version d52c0b50, the cut() handle fix below; `raw/spaces-20261211/pass6/`) [ran-deployed]:
- Shared-space end to end, with the fixed probe (`sp-e2e/`): **15 of 15 pass**. S6: the first refused write 0.4 s after the revoke, no good write after.
- Guard checks (`gc2-d52c0b50/`): G7, G4 (native mount cut 7.5 s after the revoke; writes through the open file failed from 0.6 s), G5 (cut 15.4 s after the 25 newer connects) and the untouched writer pass. Its G6 is the old criterion (FAIL, as in pass 5).
- G6 "no silent loss" (`gc4-d52c0b50/`): **pass**; again all six late rclone writes reached the space.
- The first sp-e2e run of this pass (`sp-e2e-harness-fault/`) is the one whose S6 exposed the `$?` harness fault (correction above).

**Findings 8 and 9 tested** (`cut-links-local.txt`) [ran-local]: the link checks came *before* the acts, so a
link swapped into `~/drive` mid-cut steered root's notice outside it. Fixed first with a directory handle, then
replaced by the layout below.

**The reviewer's sixth review** (read-only; it reproduced 1a and 2 locally). Server authorization: clean.

| # | Finding | Root cause | Fix | Checked |
|---|---|---|---|---|
| 1 | Root still read and wrote paths in the person's home: the rescue copy (a planted `~/drive-unsaved` link put a person-named file anywhere, as root), `README.md`, and `~/.config/drivesearch/state.json`, which the root guard read for the paths it unmounts | Root working inside a tree the person can change (class 5, widened) | **Layout:** root's state, token, logs, caches and mount points in `/var/lib/drivesearch/<uid>-<hash of the home's path>/` (root-only; first keyed by uid alone, as in the `pre6` runs, then by home too, because the guard checks set up several homes as root on one machine and root may legitimately do so); `~/drive/<folder>` is a link to the mount point; every write in the home (links, README, notices, rescued files) runs in a child that has dropped to the home's owner (`as_user`); rescued files are opened as root from root's folder and written as the person | `test/reader-cut.py` (home owned by `nobody`): 11 checks pass; with `as_user` disabled, 5 fail [ran-local]. Sandbox P4, P5 below |
| 2 | During a cut the mount point was a plain empty folder: a save then made `rmdir` fail and the space stayed a local folder that took saves for good | Teardown order (class 4) | Same layout: a cut replaces the link with the notice in one rename; the mount point it pointed at is root's, and refuses the person's writes | `reader-cut.py` [ran-local]; P4 |
| 3 | The client was found by its command line only; no match meant a silent lazy unmount | class 4 | The pid is recorded at mount time (checked by start time against reuse), the command-line match is kept as a second way, and a cut that ended no process says so in the notice | `reader-cut.py` (a reused pid is not killed) [ran-local]; guard log "client processes ended: 1" in P4 |
| 4 | The guard was started once, after the mounts and after copying to `/usr/local/bin` (which can fail), and "running" was a pid whose command line contained "guard" | class 2 | The guard runs from root's own copy in the store, is started and confirmed (it holds `guard.lock`) *before* the links appear; if it cannot start, writable spaces are not mounted and the command says so. Liveness is the lock | `reader-cut.py` (lock) [ran-local]; P3 |
| 5 | Teardown and rescue existed twice (connect.py and the guard) and had drifted (SIGTERM vs SIGKILL; rescue errors uncaught in one) | One rule in two places (class 1) | connect.py loads drivesearch-cli.py and uses its functions; its own copies are gone | lint; `reader-cut.py` teardown check [ran-local] |
| 6 | rclone's `Dirty` flag was reported as "had not been uploaded"; gc4's `late-1.txt` was in the space *and* rescued | An overclaim | "Whose upload had not been confirmed … some may have reached the space after all: compare before copying any back" | `reader-cut.py` [ran-local] |
| 7a | `missing` (a proxy dropping the token header) cut every writable mount, for good | A non-lasting answer treated as lasting (new class) | `missing` no longer cuts | [code review] |
| 7b | A connect still in progress counted toward the 25-session limit: an older machine was told "ended" (its guard cut it) and, if that connect then failed, was justified again | as 7a | A session past the limit is ended once, at the commit that hands out a newer one (`dead = 1`); only handed-out sessions count (`given`, in hand-out order) | New Tear check `ended-is-final` (guards asked after every action and at every Archil create): **fails on the old code** at widths 2 and 3 (an Archil 500 during a connect), passes 200/200 at both on the fix; removing the ending of old sessions is caught by `session-limit` [ran-model] |
| 8 | The alarm ran the Drive tick before the credentials reconcile, and a throwing tick skipped it; Google calls had no time limit | class 2 | Credentials first and on their own; every alarm-path call to Google and Archil's S3 has a 60 s bound (`src/net.ts`) | Tear access and sync pass [ran-model]; the alarm itself is not in the model [deployed races below] |

On C (the ~6 s in which a revoked writer's rclone uploads still land), the reviewer found nothing in the service that
lengthens it: the revoke deletes in parallel at once; only a reconcile already running, or a failed delete
retried by the alarm, adds time. It is Archil's.

**Found while testing the new layout: only root could save in a space.** The test had a person who is not root
(`u`). Writing into the space mounted by Archil's own client gave "Permission denied" [measured, sandbox]: the
client keeps each file's owner on the disk, the space's top folder is root's, and the client has no option to
map owners (its `mount --help`, checked). Every earlier test ran as root, so this was never seen. It held for
the old layout too. Fix: a person who is not root and may write a space gets the rclone route, mounted
`--allow-other --default-permissions --uid/--gid <theirs> --umask 077`. Every file shows as theirs, S3 keeps no
owners (so teammates on other machines are not locked out of each other's files), and other local users are
locked out of the mount. Root's own homes keep the native client first. When only the native client works for
a person who is not root, the command says that only root can save there.

**Pre-deploy check on a sandbox against production** (`pre6/`; the new reader files run directly, not yet
served) [ran-deployed service, local reader]: two people who are not root, `u` (route chosen: rclone) and `v`.

| Check | What it shows | Result (runs `pre6-f/`, `pre6-g/`) |
|---|---|---|
| P1 | `~/drive/<space>` is a link owned by the person, to root's mount point; `/var/lib/drivesearch/u<uid>` is root's (0711); the token file is the person's (0600) | pass, both |
| P2 | `u` and `v` (not root) write and read the space through their links; each sees the other's file; root sees both | pass, both (rclone chosen for `u` on its own) |
| P2b | `v` cannot list, read or write in `u`'s mount point | Recorded FAIL in both, **harness**: in `pre6-f` the mount path came back through the output scrubber (`…-xxxxxx`), so `v` was pointed at nothing; in `pre6-g` the path was right and all three were refused ("Permission denied", `nonroot.txt`), but the check looked for the text `from-u`, which the error messages contain. Re-scored from `pre6-g/nonroot.txt`: **pass**. Both checks are fixed in `scripts/pre6.py` and rerun after the deploy |
| P3 | `drivesearch status` (root) says the guard runs, for both homes | pass, both |
| P4 | Revoke both: each link becomes a notice owned by the person (polls of 1 s: 0–11), the mounts are gone, the guard log says "client processes ended: 1" | pass, both |
| P5 | `v` planted `~/drive-unsaved` as a link to `/root`: nothing landed in `/root`; the copy failed as `v`; the cache was kept and the notice names it | pass, both |
| P6 | Running the command again in `u`'s home with a new token: the notice is replaced by a new link and a new guard runs | pass, both |

Earlier attempts of this check (not kept) failed in the harness, not the reader: the sandbox had no `python3`
(`get.sh` installs it), and then a package install cut off by the 280 s exec limit left apt broken, so rclone
could not be installed.

**Deployed races on the pass-6 server code** (version 0c738f54, deployed with test faults; `pass6/races/`)
[ran-deployed]: **11 of 11 runs pass**: check; revoke ×10; remove ×6; a burst of 30 connects on one token (all
answered, 25 sessions kept, then cleaned to 0); restart (a revoke with every Archil delete failing, then a
deploy: Archil clean 300 s after the deploy finished); and faults six times.

**After deploying without flags** (version 327b04cc, the same server source as the race deploys, commit
`c4b9791`, plus the per-home store reader; `pass6/post-327b04cc/`) [ran-deployed]:

| Check | Result |
|---|---|
| Fault route answers 403 (faults off) | **400 for over 5 minutes**: the old object, still running the race deploy's code with faults on, served requests until between 00:06:14 and 00:06:44, 298–328 s after the clean deploy was created; 403 from then on (`fault-flag-after-deploy.txt`). Pass 5 measured about 140 s. The runbook now says to poll for the 403 rather than wait a fixed time, and that secrets likely linger the same way [reasoned] |
| P1–P6 through the pasted command, `get.sh` from production, as two people who are not root (`via-get/`) | **all pass**: P1 layout; P2 both write and read (route for `u`: rclone); P2b `v` locked out of `u`'s mount point; P3 guards run; P4 both links became notices, written as the person (polls 0 and 11 s); P5 the planted `~/drive-unsaved` link to `/root` was not followed and the cache was kept; P6 reconnect replaced the notice |
| Shared-space end to end (`sp-e2e/`) | **15 of 15 pass**. S6: writes and reads failed from the revoke on (stamped 0.2 s before the revoke's own timestamp, which is taken when the click's request returns); no good write after |
| Guard checks (`gc2/`) | G7, G4 (native mount cut 8.5 s after the revoke; writes through the open file failed from 0.6 s), G5 (cut 18.4 s after the first of 25 newer connects) and the untouched writer pass. Old-criterion G6: FAIL as before, for the same reason: all three late writes were refused at once (`Input/output error`, `Directory nonexistent`), so nothing was accepted |
| G6 "no silent loss" (`gc4/`) | **pass**: the mount was cut; all six late rclone writes reached the space |

The `via-get` run and the start of `sp-e2e` were served by the old object (faults on, none injected); its
server code is the same commit. The rest ran on 327b04cc.

### Pass 7: root still trusted the person's environment; sessions with no holder; the store open to other users

**The reviewer's seventh review** (read-only; `raw/spaces-20261211/pass7/`). Its common cause for the worst findings: the
pass-6 boundary covered the paths root opens itself, not what root's *tools* open because of the environment, nor a
migration path that still read the home.

| # | Finding | Root cause (class) | Fix | Checked |
|---|---|---|---|---|
| 1 (high) | `get.sh` kept `HOME` through sudo, so root's `curl` read the person's `.curlrc` and root's Python loaded the person's user site (`.pth`), at every run and in the guard | Whose home, and every tool's configuration, taken from the ambient environment | Whose home comes from `SUDO_UID` (never `HOME`); only the token passes sudo; root rebuilds its environment at start; Python runs `-I` (the installed `drivesearch` too: its first line is written with `-I`), curl `-q`; a home others may write is refused. `lint-reader.py` fails on any `HOME` read, a Python started without `-I`, curl without `-q`, sudo keeping more than the token, and any environment read after root's is replaced | `reader-cut.py` [ran-local]: sudo identity, planted `.pth` (and a control that shows the plant works), refused home; each fails under its mutation. P7 on production [ran-deployed] |
| 2 (high) | `legacy_cleanup` read the old `~/.config/drivesearch` as root on every run: it killed a pid from a file there and lazily unmounted any path that file named | A migration exempted from "root reads only root's store" | Removed. Old mounts and guards are found from the kernel's mount table and process list, listed, and the command stops until the admin undoes them | `reader-cut.py` (an old-style guard is found from `/proc`) [ran-local] |
| 3 | The store was 0711 and `state.json` 0644: any local user could reach a native mount (which shows the disk's own modes) and read folder titles | Access control left to each mount backend | The store is root's, 0700, with an ACL that lets only the person pass through; `guard.log` 0600 | `reader-cut.py` (the person reads through, another uid cannot, nobody lists) [ran-local]; P2b, P2c on production [ran-deployed] |
| 4 | Two runs at once, or a run and a guard check, interleaved: one could kill the other's client (same mount point), and a guard bound to the old session stopped, leaving a new writable mount unguarded until root next ran `drivesearch` | Multi-step changes to one store, unserialised; "a guard exists" taken for "this state is guarded" | One store lock (a run holds it throughout; the guard per check); the guard follows the state, not a session, and moves to a new copy of the program; mount points per session | `reader-cut.py` (lock; the guard moves to a new copy and keeps its home) [ran-local]; P6 [ran-deployed] |
| 5 | Each run, and each failed route attempt, left its session live at the service until 25 newer ones existed | "Handed out" treated as "in use", with no release | A connect passes `replaces` (the machine's previous session, and any a failed run was handed); they end in the commit that hands out the new one | Tear `replaced-session-ends`: fails on the old code, passes on the fix [ran-model]; P8 on production [ran-deployed] |
| 6 | A credential created, then never handed out because the object restarted mid-connect, stayed justified for good; the `given` migration revived sessions the old rule had ended | Lifecycle spread over three columns, one combination with no owner | `justified()`: a row never handed out is justified only while its connect runs in this life of the object; the migration ends sessions past the limit first | Tear with a new `restart` action: `every-credential-handed-out` fails on the old code, passes 300/300 (width 2) and 200/200 (width 3); `migrate-given.test.ts` fails on the old migration [ran-model] |
| 7 | Store and owner from an ambient `HOME`; `sudo drivesearch status` looked in root's store | As 1 | As 1: `sudo drivesearch` finds the person by `SUDO_UID` | P7 [ran-deployed] |

Not done from the review: one `state` column in place of `ident`/`given`/`dead` (the rule in 6 closes the one
combination with no owner); a home whose path moves keeps its old store's guard running [untested].

**Found on production, in the fix itself.** P4 failed on the first deploy of the pass-7 reader (d8b448a): `u`'s link
never became a notice. P7's run had installed a new copy of the program; the guard moved to it with its *own*
environment, which it had already replaced at start, so `DRIVESEARCH_HOME` was gone and it came back as root's guard,
found nothing to watch, and stopped. Same class as 1 (identity carried by the environment). Fix: one function builds
the guard's command for its start and its move; every environment read is in the header, and the lint fails on a
later one. The new local check fails on d8b448a and passes on the fix.

**On production** [ran-deployed] (`raw/spaces-20261211/pass7/`):

| Deploy | What ran | Result |
|---|---|---|
| d8b448a (the pass-7 reader and server) | P1–P8 through the pasted command; shared spaces; gc2; gc4 (`post-d8b448a/`) | P1, P2, P2b, P2c, P3, P5–P8 pass; **P4 FAIL** (above, fixed); shared spaces 15/15; G4 (cut 8.5 s), G5 (cut 18.1 s), G7, untouched writer pass; G6 "no silent loss" pass (five late writes reached the space, one was rescued). The live object switched to this build 260–275 s after the deploy (`build` in the ledger) |
| e6640ae (fix, with test faults) | Deployed races (`races/`) | **All pass**: check ×2, revoke ×10, remove ×6 (`FOLDER=ds-race`; the first attempt was started without it and did not run), burst (30/30 connects, 25 sessions kept), restart (Archil clean 290 s after the deploy), faults ×7. One faults run ended "fetch failed" at 0.4 s when this container restarted; it never reached the service and was run again (`run2.log`). `remove` reported 7 live credentials at quiet, all of test tokens still in use from this pass's sandboxes |
| **5958ba1 (production, no flags)** | Ledger `build` 5958ba1, `faults` false, 300 s after the deploy; fault route **403**; P1–P8; gc2; gc4 (`post-5958ba1/`) | **All pass**: P1–P8 with P2b and P2c (P4: both links became notices, written as the person, in 8 and 10 s, after P7's run had replaced the program under `u`'s guard); G4 (cut 8.5 s), G5 (cut 18.5 s), G7, untouched writer; G6 "no silent loss": all six late writes reached the space. The old G6 criterion fails as in every pass (the late writes were refused at once) |

Tear on the fixed server: access 300/300 (width 2), 200/200 (width 3), sync 100/100 [ran-model].

### Pass 8: guards and sessions named by what proves them; the state true at every release

**The reviewer's eighth review** (read-only, of the pass-7 changes). Six defects, three of them pass-7 fixes reintroducing
their own class; none lets another local user escalate to root. Two more came from the model while the fixes were
being written.

| # | Finding | Root cause (class) | Fix | Checked |
|---|---|---|---|---|
| 1 | "A guard exists" was still taken for "this state is guarded": a pass-6 guard (same store, no store lock, no re-exec) held `guard.lock`, so the new run started none and that guard stopped at its next check, leaving the new writable mount unguarded; a pass-7 guard that re-executed itself was accepted without proof that the new image started; a root probe could make a starting guard exit | Liveness proved by a held lock that names nobody | The guard writes its pid and program copy into `guard.lock`; `start_guard` (always with the store locked) accepts only one guard that names itself there and runs the current copy, and ends any other. Each run ends the guard first and starts its own last. A guard whose program changes stops; it never re-executes. The guard retries its lock for 5 s | `reader-cut.py` [ran-local]: a new copy gets a new guard for the same home; an older version's guard is ended; a probe does not stop a starting guard (each fails on the pass-7 reader). P11 on production [ran-deployed] |
| 2 | A session was recorded by the machine only after the service's answer: a lost answer (timeout, dropped connection) left a live session nobody could end; a new token's run overwrote the list of the old token's sessions; a run that failed after connecting kept its credential live until the next run | The service names what the machine must remember; "handed out" is not "received" | The machine names its session (8 hex) and records it, with its token, in `sessions-held.json` before asking; it forgets one only when the service says it ended (`ended` in the connect answer, `POST /r/release`). A failed run releases its sessions; sessions of a token used before are released with that token | Tear `every-session-has-a-holder` (lost answers) and `session-named-by-machine`: both fail on the pass-7 server (and client), pass on the fix [ran-model]; `reader-cut.py` (named and recorded before the request; forgotten only when ended; another token's released) [ran-local]; races `names` [ran-deployed]; P10 [ran-deployed] |
| 2b (model) | The fixed server still let an abandoned connect through: a machine that gave up (its timeout) while the request was on its way or running had that session replaced by its next run, was told "ended" and forgot it; the late request, or rows the running connect made after the replace, were then handed out to nobody. A failed connect's name could also be used again once its rows were deleted, giving two Archil users one name | As 2: "ended" recorded on rows, not on the name | Session names are kept for good (`ac_session_names`, seeded from existing rows). Replaces and releases mark the *name* ended, inserting it if no connect with it has arrived yet (a tombstone). `justified()` refuses every credential of an ended name, and a connect naming a used or ended name is refused (409) | Tear with machines that give up: `every-session-has-a-holder` **fails on 97c89a4** (the first pass-8 server), passes on the fix: 300/300 at width 2, 200/200 at width 3 [ran-model]; races `names` (a name released before its connect arrives is refused; a connect given up mid-run ends with the next run's replaces; reuse refused) [ran-deployed] |
| 3 | A rerun that failed after its teardown (no FUSE, a mount failure) left `state.json` naming the ended session and the unmounted folders; the guard's next check got "ended" and posted a permanent "access ended: token used on too many machines" notice | A lock that serialises changes but leaves the state untrue at release | Right after teardown the state is written with no folder and no session (the old one is held, to be ended) | `reader-cut.py` (fails on the pass-7 reader) [ran-local]; P9 on production (no `/dev/fuse`: state empty, one session held, no notice) [ran-deployed] |
| 4 | `sudo drivesearch search` read a space's files as root: a teammate on another machine could plant a link to `/etc/shadow` (a matching line printed), a FIFO (hang) or a device | Root acting on data other people write (pass 7 dropped privileges for a folder's script, not here) | The space search (and status's file count) runs as the person through `as_user`, opens with `O_NOFOLLOW`, regular files only, at most 5 MB. Lint: no walk or open under a mount as root | `reader-cut.py`: a link to a root-only file, a FIFO and a root-only file are not read (the pass-7 reader followed the link and hung on the FIFO until the case's 60 s limit) [ran-local] |
| 5 | The person's own `drivesearch status` always said the guard was NOT running (`guard.lock` became 0600 in pass 7) | Closing data broke its one reader | The guard writes `guard.status` (root's, 0644) after each check; the person's status reads it (recent, and its pid is root's). `guard.lock` stays 0600: a lock the person could open, they could hold, and keep their guard from starting | `reader-cut.py` (fails on the pass-7 reader) [ran-local]; P3b [ran-deployed]; visible in pass 7's own evidence (`post-5958ba1/via-get/status.txt`) |
| 6 | Root trusted `/proc` command lines any user controls: a user's process ending in `… drivesearch guard` blocked every home's connect; a decoy `x mount x <mount point>` could be taken for the mount's client and killed instead of it | Identity from a name anyone can choose | `root_procs()` lists only processes owned by root, and is the one place a command line is read (lint). An old guard is one holding a lock in a home's `~/.config/drivesearch`; old mounts are root's (`user_id=0`) at `<a home>/drive/<name>` | `reader-cut.py` (a user's look-alike guard and a user's decoy client are ignored; each fails on the pass-7 reader) [ran-local] |
| minor | Root read the person-owned token file; `prepare_store` chmodded 0700 before setting the ACL (the person was shut out for a moment); `DRIVESEARCH_*` were silently ignored under sudo (`sudo -i` keeps `SUDO_UID`); a `None` state on the unguarded path | — | Root reads its own copy (`guard-token`); the ACL is set in one step; those settings are refused under sudo; the state just written is reused | Sudo refusal [ran-local]; the ACL order [code review only] |

Not changed: the one-time `given` migration (connects in flight at that deploy) [reasoned, one-time].

**On production** [ran-deployed] (`raw/spaces-20261211/pass8/`):

| Deploy | What ran | Result |
|---|---|---|
| fb1b4d1 (with test faults) | Deployed races (`races/`): names ×2, check, faults, revoke ×10, burst, remove ×6 (`FOLDER=ds-race`), restart | **All pass**. The build was live 277 s after the deploy. `names`: reuse 409, a name released before its connect 409, the replacing connect ended both old sessions, nothing left after the last release. Burst kept at most 25 sessions; restart: Archil clean 310 s after the redeploy |
| **fb1b4d1 (production, no flags)** | Ledger `build` fb1b4d1, `faults` false, 272 s after the deploy; fault route **403**; P1–P11 through the pasted command (`post/via-get/`); shared spaces; gc2; gc4 | P1–P11 with P2b, P2c and P3b **all pass** (P4: both links became notices, written as the person, in 7 and 11 polls; P9: a rerun without `/dev/fuse` left no folder, no session, one held session and no notice; P10: the next run ended it; P11: two homes with a writable space, two guards, each named by its lock). Shared spaces **15/15** (`post/sp-e2e-b/`; the first attempt stopped at S1-tokens because the harness looks tokens up by name and three revoked tokens from an earlier run had the same `sp8-` names: a harness collision, rerun with a fresh prefix; kept as `post/sp-e2e/`). G4 (native mount cut 10.0 s after the revoke; writes through the open file failed from 0.3 s), G5 (cut 14.8 s), G7 and the untouched writer pass; G6 "no silent loss": all six late writes reached the space. The old G6 criterion fails as in every pass (nothing was left to rescue) |

Tear on the final server: access 300/300 (width 2), 200/200 (width 3), sync 100/100 [ran-model].

### Machine credentials, step 1: the admin ends one machine (`7193f87`, `f7441ab`)

The reviewer's plan for taking the reusable `dsr_` token off machines runs in four steps (admin End; per-session keys;
reconnect by key; a 3-day expiry). Step 1 gives the admin a way to end one machine without revoking the token,
which the later steps need for lost or stale machines.

- **Service.** Each session name now records why it ended (`replaced`, `released`, `limit`, `admin`) and when
  that machine's guard last asked about it. `POST /admin/api/tokens/<id|admin>/sessions/<name>/end` ends the name
  for good, as a replace does, and deletes its Archil users before it answers. The token and its other machines
  are not touched. An unknown name, or another token's name, gets 404. Sessions past a token's limit now end by
  name too, not only by their rows.
- **Admin page.** Under each token, one line per machine: session, when connected, when last checked, folders,
  and an **End** button.
- **Reader.** The status answer carries `ended_reason`, and the guard's notice names it ("the admin ended this
  machine's access").

| Check | Result |
|---|---|
| Tear, new op `endsession` (the admin ends r1's newest machine's session: one in use, or one still connecting); new check `admin-ended-session-ends` (after End replies, that session is never told it holds a folder, and it holds no credential at quiet) | Planted bug (End marks the rows dead but writes no tombstone): **fails in 2 steps**, End landing while a new machine's connect runs [ran-model]. Fixed code: 300/300 at width 2, 200/200 at width 3; sync 100/100 [ran-model] |
| `reader-cut.py`, new case: the guard cuts an admin-ended session with the admin's reason; no reason, or an unknown one, gives the general text | 27/27 [ran-local] |
| Race `endsession` on 7193f87 (faults on): two machines on one token, End one, then End landing 0–0.9 s into a connect of that very session ×6 | All checks pass, **but** the three connects cut mid-way were told "This token has no folders (they were removed)". Fixed in f7441ab: the hand-out checks the name first and answers **409 `session-ended`** ("The admin ended this machine's access while it was connecting"), and the race now checks the code (`races-first/`) [ran-deployed] |
| Races on f7441ab (faults on): endsession ×8, names, check, faults, revoke ×6, burst, remove ×4, restart | **All pass** (`races/`). endsession: End replied in 347 ms, Archil had no user of the ended session at the first look, the other machine stayed live with its 8 users, unknown and another token's names got 404; the three connects an End cut got 409 `session-ended`, and every ended session held nothing at quiet and was told "ended". Restart: Archil clean 305 s after the redeploy [ran-deployed] |
| **Production f7441ab, no flags** (live 303 s after the deploy, ledger `faults` false, fault route **403**): P12 on two fresh sandboxes, one token with a writable space (`post/p12/`) | **P12a** the admin page lists both machines, each by the session its machine holds. **P12b** End replied in 0.2 s (`credentialsLeft` 0); the ended machine's link became the notice **10.0 s** after End, naming the admin; a write after it failed. **P12c** the other machine wrote and read 10.3 s after End; the ledger and the page hold only its session [ran-deployed] |
| Production f7441ab: P1–P11 through the pasted command (`post/via-get/`) | All 14 pass [ran-deployed] |

Evidence: `raw/spaces-20261211/keys-step1/`.

Left for step 2: the admin-end notice says "Run the one command again if you should still have it", and its
last line says "ask the admin for a new command". Running the command again works after End (the token is still
active); the wording will be made consistent with step 2's reader change. Not tested: End of an admin-token
machine on production (the route accepts `admin`; [ran-model] for reader tokens only, [untested] for admin).

### Machine credentials, step 2: per-session keys; no token on the machine (`8557d8e`, `27cb8a9`)

- **Service.** At connect, the machine sends the sha256 of two keys it made for the session: `dsk_` (root's) and
  `dsv_` (the person's). The service stores them with the session's name, with the admin token's hash for an
  admin session, and with the session's lineage, issue time and host label. `GET /r/status` and `POST /r/release`
  accept a key (`x-drivesearch-key`, or `x-drivesearch-view` for status only). A key speaks for its own session,
  under its token's rules: revoked, ended or purged; for an admin session, only while the admin token it was made
  with is current. A release by key ends its own session's lineage, plus listed names not yet seen (a connect of
  its own still on its way), and never another machine's session. Answers carry `keys: 1` and `token_id`;
  connect answers carry `keyed`.
- **Reader.** The keys are recorded in `sessions-held.json` (root's, 0600) before the request leaves. The entry
  of the session in use stays there, because its `dsk_` is the guard's. The person gets `view-key` (theirs,
  0600). No `token` or `guard-token` is written. A machine set up before keys moves to keys at its next run,
  even with no token: it uses root's old copy once, never the person's, and then deletes both. The guard asks
  with root's key, and the person's status with theirs. `key-unknown`, a missing key, or any non-lasting answer
  never cuts. A service without keys (`keys` missing) stops the run before anything is taken down. Other
  tokens' sessions are released each by its own key. `get.sh` runs without a token. `drivesearch status` shows
  the session name and the admin page shows the host label, so the admin can match machines to rows.
- **Lint.** No token is written to disk. `view-key` is read only in `_view_key()`, which returns at once for root.
  Both rules were checked by mutating the reader: each fails the lint.

| Check | Result |
|---|---|
| Tear: new ops `keystatus` (r1 or admin) and `keyrelease` (own names, or also the token's other machines' sessions); checks `token-rules-apply-to-keys` (a key answered after its token's revoke, or after a rotation past its admin token, replied) and `keys-speak-for-their-session-only` | Planted: a key taken without its token's rules **fails** `token-rules-apply-to-keys`. Planted: release by key ends every listed session; it passed 300/300 at first, because the model's machines only listed their own names. A misused-key variant was added, and the plant then **fails** `keys-speak-for-their-session-only` in 3 steps. Fixed code: 300/300 at width 2, 200/200 at width 3; sync 100/100 [ran-model] |
| `reader-cut.py`: 5 new or rewritten cases. (1) Keys recorded before the request, and only their hashes sent. (2) A run leaves no token in the store: an earlier run's copies are gone, `view-key` is the person's (0600), keys are root's (0600), and the old session is released by its own token. (3) With no token, root's own old copy is used and the person's copy is never sent. (4) A service without keys stops the run with the state and the link untouched. (5) The guard asks by root's key; `key-unknown`, a 404 or a missing key keep the mount; `revoked` or `ended` cut. The release case was rewritten for keys | 31/31 [ran-local]. On the step-1 reader, 8 fail (`reader-cut-on-step1-reader.txt`). One of them is the guard-copy case: with no token file, the old guard cuts at once, which is the behaviour step 2 removes |
| Race `keys` on 8557d8e (faults on) | The first run failed one check, and the cause was the harness, not the service: the key helper returns no `ok`, so a 200 release counted as failed (`races-first/`). Fixed in 27cb8a9. Rerun **all pass**. Keyed connects are answered `keyed: true`, and an unkeyed connect `false`. Malformed hashes get 400. Status by `dsk_` and by `dsv_` is 200 (live, `keys: 1`, the token's id). An unknown key, a malformed key, and a release by the view key each get 401 `key-unknown`. Release by one machine's key, naming the other machine's session, ended only its own; the other stayed live and kept its credentials. After the revoke, status and release by key got 403 `revoked` [ran-deployed] |
| Races on 8557d8e (faults on): endsession ×6, names, check, faults, revoke ×6, burst, remove ×4, restart | **All pass**. Restart: Archil clean 285 s after the redeploy [ran-deployed] |
| **Production 27cb8a9, no flags** (live 262 s after the deploy, `faults` false, fault route **403**): P1–P13 through the pasted command (`post/via-get/`) | All 15 pass. **P13**: neither store holds `dsr_`, and there are no token files. `view-key` is u's and v's (0600); `sessions-held.json` is root's (0600). Status is active both as the person (view key) and as root (root's key), and shows the session. **P10** now checks that the machine holds exactly one session (the one in use, with its keys) and the ledger one live session [ran-deployed] |
| Production: **P14**, a machine set up by the step-1 reader (f7441ab), then `curl …/get \| sh` as the person with **no token** (`post/p14/`) | **P14a–c pass**. The old reader left both token copies. The tokenless run (2.4 s) used root's copy once, deleted both, and holds one keyed session. The ledger has one live session (the new one; the old one ended). The person reads the old file, writes, and status is active with the guard running. The first attempt (`post/p14-first/`) failed P14c because of a harness timing problem: the file was written through the old rclone mount less than a second before the rerun, rclone had not uploaded it, and the run moved it to `~/drive-unsaved` as unconfirmed (the documented behaviour; the notice said so). Rerun with 20 s for the upload: pass [ran-deployed] |
| Production: P12 (End one machine) again, guard cuts (gc2, gc4), shared spaces | P12a–c pass. G4, G5, G7 and the untouched writer pass. G6 "no silent loss" passes; the old G6 criterion fails as in every pass. Shared spaces **15/15** [ran-deployed] |

Evidence: `raw/spaces-20261211/keys-step2/`.

Found on the way, not fixed (pre-existing): running the command again within seconds of a write through an rclone
mount moves that file to `~/drive-unsaved` instead of uploading it, because teardown does not wait for rclone's
write-back. The run's message says so, and nothing is lost, but the person has to copy the file back. A flush
before unmounting would avoid this [measured once on production, P14 first attempt].

Not tested: a machine whose `sessions-held.json` is lost while its session is live. The guard then has no key
and keeps the mount (it cannot ask), and nothing ends the session except the admin's End, a revoke, or the next
run's limit [reasoned; reader-cut checks only that the missing key does not cut].

### Machine credentials, step 3: renewing by key, without the token (`3011def` … `baedd2a`)

- **Service.** `POST /r/connect` with no token and `x-drivesearch-key: K1,K0,…` (the machine's keys, newest first,
  at most 4). After hashing, in one synchronous stretch:
  1. the new name was used before: 409 `session-used`;
  2. no key is known: 401 `key-unknown`;
  3. the first key whose session was **handed out** and has not ended, under its token's rules: the reconnect goes on
     as that token and continues that session's lineage. At the commit, the session it renews ends (`renewed`): a
     key works once;
  4. else the token's own refusal, if it has one (`revoked`, `ended`, `unknown`);
  5. else, if no presented key is of an ended session (only attempts never handed out): 409 `renew-raced` while one
     of them is still connecting, else 401 `key-unknown`;
  6. else (a key of an ended session, none live): a copy was used. Every live session of those lineages ends now
     (`stale-key`), and the answer is 403 `key-stale` (or `session-ended` when nothing was live).

  At the commit, a renewal whose renewed session was ended meanwhile gets 409 `renew-raced` (replaced or renewed by
  another request of this machine's or a copy's: try again) or 403 `session-ended` (the admin's End, a revoke).
  `given_at` (new column) records the commit; sessions from before are backfilled from their handed-out rows.
- **Reader.** `sudo drivesearch reconnect` runs root's copy of `connect.py` (written by each run, 0700, run with
  `-I` and the home and store passed explicitly), which asks status by each key, then connects presenting them.
  A refusal of the renewal tears down nothing more and releases nothing: the live session, if any, stays held. On
  `renew-raced` it waits 2, 4, 6 s; a refused attempt's keys are dropped at once. The person (not root) is told to
  use `sudo`. The space notice names `renewed` and `stale-key` endings.

| Check | Result |
|---|---|
| Tear: new ops `reconnect` (answer lost, given up, admin, a copy's) and `copy`; checks `machine-keeps-a-key` (an honest machine holding a renewable session is not refused for its keys unless the admin, the limit or a release ended it), `one-live-session-per-lineage`, `stale-key-ends-lineage`, rotated keys hold nothing after the reply; the revoke, rotation and removed-folder checks also cover reconnects. New: `TEAR_FOCUS_RENEW`, a generator of only one machine's renewal moves | Planted: one key presented (`TEAR_PLANT_SINGLE_KEY`) **fails** `machine-keeps-a-key`. Planted: a stale key checked before a live one (`TEAR_PLANT_STALE_FIRST`) **fails** on the first run, shrunk to 2 steps, but only after a test bug was fixed: the plant threw a `ReferenceError` (`AccessError` not imported) and the model took it for a refusal, so 1,300 runs had passed with the plant in (`planted-stale-first-unseen-before-import-fix.txt`). The model now counts a reconnect failing with a programming error as a violation. Final code (`fa8eb98`): focused 500/500 at width 2 and at width 3; full mix 500/500 at width 2, 200/200 at width 3; sync 100/100 [ran-model] |
| Findings by the model, each fixed (shrunk sequences in `tear/found-*.txt`) | **1** (`3011def`, focused mode, 3 runs): a machine and its copy reconnect at once with one key; the loser is told `renew-raced`, its retry presents its own refused attempt's key, which was taken as live, and both get sessions in one lineage: **the copy went unnoticed**. Fix: only a handed-out session's key renews (`given_at`). **2** (`ff75d5f`): that fix made the key of the machine's own connect still on its way look like a copy, and the machine's session was ended `key-stale` (final). Fix: only a key of an *ended* session is a sign of a copy (rule 5). **3** (`8ba029d`, width 3): refused attempts stayed held and filled the 4 keys presented, pushing out the live one: `key-unknown` (final). Fix: the reader drops an attempt refused `renew-raced` or `session-used`. Also found earlier: a reconnect raced by the machine's own given-up token connect was told the final `session-ended`; now `renew-raced` |
| `reader-cut.py`: 4 new cases. (1) A lost reconnect answer leaves both keys held; the next presents both, newest first, and no token. (2) Refused (503 before teardown; `key-stale` after): nothing taken down at 503, no release, no token sent, the live session still held. (3) `reconnect` as the person returns 2; as root it runs the store's copy isolated, with this home and store and no token. (4) `renew-raced` three times: waits 2, 4, 6 s, presents the same keys each time (the refused attempts dropped), releases nothing, says why | 35/35 [ran-local]. On the step-2 reader, the first 3 fail and the 31 others pass (`reader-cut-on-step2-reader.txt`; case 4 was added later). Lint clean |
| Race `rotate` (new) on `fa8eb98`, faults on | **All pass**. Rotation: the old key reads `ended` / `renewed`, no token sent. A reconnect aborted at 300 ms, then one presenting both keys: 200, and only the newest session is live. Two at once with one key: one 200, one 409 `renew-raced`. A copy's old key with a fresh name: 403 `key-stale`; the winner is told `stale-key`; Archil clean at the first look; the lineage's newest key afterwards: 403 `session-ended`. **Copy race** (finding 1's case): 200 and 409, then the loser's retry with its refused key and the old one: 403 `key-stale`, the winner ended `stale-key`, Archil clean. Revoke around a reconnect, 4 trials (offsets 1473, 945, −354, −437 ms): 200, 200, `revoked`, `revoked`; none handed out after the revoke replied; Archil clean [ran-deployed] |
| Races on `fa8eb98` (faults on): keys, endsession ×6, names, check, faults, revoke ×6, burst, remove ×4, restart | **All pass** (`races/`). The same set on `3011def`, before the fixes, also passed (`races-3011def/`): none of them reaches findings 1–3 [ran-deployed] |
| **Production `baedd2a`, no flags** (live 287 s after the deploy, `faults` false, fault route **403**): **P15**, a machine set up by the pasted command, then `drivesearch reconnect` as the person and `sudo drivesearch reconnect` with no token (`post/p15/`) | **Pass**. As the person: "Renewing needs root: run `sudo drivesearch reconnect`" (exit 2). With sudo (1.8 s): a new session; the ledger holds only it, the old one ended. The person writes; status active with the guard running; the store holds no `dsr_` and one held session [ran-deployed] |
| Production `baedd2a`: **P16**, the machine's store copied to a second sandbox *before* the first renewed (P15), then `sudo drivesearch reconnect` on the copy (`post/p15/`) | **Pass**. The copy: "This machine's access cannot be renewed: … renewed elsewhere with a copy of its key …" (exit 1). The first machine's space became the notice 11.5 s later: "a copy of this machine's key was used elsewhere, so this machine's access was ended. Tell the admin." The token then holds no live session, and the first machine's own reconnect is refused for good (`session-ended`). The file written about 15 s before the cut was moved to `~/drive-unsaved` as unconfirmed, as documented. The same two checks also passed on `820a770` (`post-820a770/`; cut 11.0 s after) [ran-deployed] |
| Production `baedd2a`: P1–P13 through the pasted command, P12 (End one machine), guard cuts (gc2, gc4), shared spaces | P1–P13 all 15 pass. P12a–c pass (End replied in 0.2 s; the machine cut 9.5 s after End was sent; the other wrote 10.0 s after). G4, G5, G7 and the untouched writer pass; G6 "no silent loss" passes; the old G6 criterion fails as in every pass. Shared spaces **15/15**. On `820a770` the same passed, except P12, which my harness ran in the pasted-command mode on sandboxes without `sudo` ("Mounting needs root", `post-820a770/p12/`): a harness error, rerun here as in step 2 [ran-deployed] |

Evidence: `raw/spaces-20261211/keys-step3/`.

Trade-offs, as built:
- A renewal that is refused keeps the session it held: the machine's key still speaks for it (and an End or a
  revoke still ends it), but the person has no mounts until a new command. Releasing it instead would make a
  transient refusal final.
- At most 4 keys are presented. More than 4 attempts whose answers were all lost could push out the working key;
  the machine is then told its keys are unknown and needs the token [reasoned; not reached in the model runs].
  *Pass 9: wider than written: 4 attempts refused with any code other than two also did it. Fixed; see pass 9.*
- `renew-raced` after three waits leaves the mounts down (teardown precedes the connect, as for every run) and asks
  the person to try again a minute later. The common cause is the machine's own earlier request still in flight.
- A copy is caught only when both copies renew. A copy that never renews keeps the session it was copied with
  until the next renewal by either, an End, or a revoke. Step 4's expiry bounds that.
  *Pass 9: wrong as written. The 3 days restart at each renewal, so a copy that keeps renewing is bounded only by
  the other machine's next renewal, an End or a revoke; and a read-only original never presented its key. See pass 9.*

### Machine credentials, step 4: sessions last 3 days (`3eaf482` … `101b995`)

- **Service.** Each session is held until `expires_at` = connect + 72 h − 5 min (never past its token's end date;
  the margin is min(5 min, life/4)), and every Archil user made for it carries `expiresAt` = connect + 72 h, which
  Archil enforces by its own clock. Past `expires_at` the session counts as ended (`expired`): its rows are no
  longer justified, the alarm is set for the earliest expiry, and the reconcile deletes its users. A renewal by key
  works for 30 days from the start of the session it names (rule 4b: older → 403 `session-ended`); a connect whose
  new session runs out before its commit gets 409 `renew-raced`. The connect reply and `/r/status` give
  `expires_at`, `expires_in_s` and `renew_until`. Sessions that already existed get 72 h from the deploy. A test
  deploy can shorten the life (`session-ms` fault; 403 with faults off).
- **Reader.** The guard reads `expires_in_s` at each check (or, when the service cannot be reached, goes by the
  expiry it last heard, on the local clock). 10 min before (`DRIVESEARCH_CUT_BEFORE`), it takes writable spaces
  away with a renewal notice and rescues unconfirmed files. 12 h before (`DRIVESEARCH_RENEW_AHEAD`), it writes
  `~/drive/RENEW-SOON.txt`, and a machine with no writable space renews by itself (at most hourly). A machine that
  writes to a space does not: a renewal remounts the space. `drivesearch status` shows the time left, and after
  the expiry says `EXPIRED` and exits 4.

| Check | Result |
|---|---|
| Tear: life 10 min in the model; new op `advance` (11 min, 31 days) inside the concurrent mix and the focused renewal mix; checks `expired-session-holds-nothing`, `archil-user-expires` (every user made with an expiry no later than the life), `alarm-follows-rows` across each jump, no renewal by keys all past the window | Planted, 150 runs each, all **caught**: no wake for the expiry (`NO_EXPIRY_WAKE`) → `alarm-follows-rows`; expiry ignored by `justified` (`EXPIRY_IGNORED`) → `expired-session-holds-nothing`; no 30-day window (`NO_WINDOW`) → the past-window check; no `expiresAt` sent (`NO_ARCHIL_EXPIRY`) → `archil-user-expires`. Final code (`da68ec9`): full mix 500/500 at width 2, 200/200 at width 3; focused 500/500 at width 2, 200/200 at width 3; sync 100/100 [ran-model] |
| Findings by the model | **1** (`3eaf482`, width 2, run 383): a connect whose session ran out before its commit was told the final `session-ended`. It was never held, so it is retryable: now 409 `renew-raced` (`81538e9`). **2 and 3 were the model's own** (`tear/found-s4-*.txt`): a jump of 11 min or 31 days while a request was on its way to Archil (an Archil create landing 11 min late, which the service's 2-min pending window rules out), and a refusal judged against the renewal window as it was when the request was sent, not when the jump during it closed the window. Fixed in the model (`da68ec9`); the replays pass |
| `reader-cut.py`: 4 new cases (the cut 10 min before with the renewal notice, `RENEW-SOON.txt` as the person; the unreachable service judged by the recorded expiry; self-renewal only with no writable space, within 12 h, hourly, not when ended; status time left, `EXPIRED` exit 4) | 39/39 [ran-local] on `9abe0cc`'s reader. On the step-3 reader the 4 new cases fail and 35 pass (`reader-cut-on-step3.txt`). Lint clean |
| Races `expiry` (life 60 s) and `expiry-restart` (life 10 min, redeployed in between) on `81538e9`, faults on | **Pass** both. Ledger expiry 45.0 s after the connect (expected 45) and 450.05 s (expected 450); alarm at or before it; status `live` with `expires_in_s` and `renew_until` 30 d. **M1**: Archil accepted `expiresAt` on both routes (token and s3) and lists it: 60 s and 600 s after creation. After the expiry: rows gone and Archil clean **1 s** after, also when the expiry fell after a redeploy (deploy 14 s, done well before it); status `ended` / `expired`; a renewal by the expired session's key (inside its 30 days): 200, with a new life (`expires_in_s` 44 and 449) [ran-deployed]. The masked log shows `alarmVsE` as `-xxxxxx` (the redaction of 6 hex digits caught a negative number) |
| **M3** on `da68ec9` (faults on, life 3 min): a writer as user w on the rclone route, a write every 0.5 s across the guard's cut, `DRIVESEARCH_CUT_BEFORE=60`, checks every 3 s | **Pass** (G6 criterion: no write lost). Cut **59.1 s** before the service's expiry. 303 writes: 145 in the space, 2 rescued to `~/drive-unsaved`, 156 refused after the cut, **0 lost**. The notice: "renewed every 3 days and was about to run out, so the space was taken away before any save could be lost … Run `sudo drivesearch reconnect`". `RENEW-SOON.txt` written as the person. Found: on a first connect the note was written before `~/drive` existed (one log line; the guard wrote it 3 s later). Fixed in `9abe0cc` [ran-deployed] |
| **M2** on `da68ec9`: what Archil's own expiry does to a live rclone writable mount. The guard killed, the service's deletes failing (so only Archil's clock ends the users), a write every 2 s | **Measured.** The last write that reached the space was made 2.5 s before Archil's expiry; the first that did not, 0.5 s before (rclone uploads 1 s after a write). After the expiry, creating a file fails at once with `Input/output error` (29 writes refused, none taken silently). The 2 files written and not uploaded stayed in rclone's cache; once faults were cleared and `sudo drivesearch status` restarted the guard, it cut the space at its first check and copied both to `~/drive-unsaved`. 88 landed, 2 rescued, 29 refused, **0 lost**. The first M2 run measured nothing: the default 10-min cut is longer than a 3-min life, so the guard cut the space before it was killed (correct, but every write was refused); rerun with `DRIVESEARCH_CUT_BEFORE=1`, and the verdict now requires writes that landed [ran-deployed] |
| **M4** on `da68ec9`: a reader from before step 4 (`baedd2a`'s) at the expiry | **Pass**: its guard saw the session end and cut the space **2.8 s** after the service's expiry. Its notice gives the wrong reason ("the token was used on too many machines, or the admin ended it"): it predates the `expired` reason [ran-deployed] |
| Races, faults on: check, revoke ×5, burst, faults, names, endsession ×5, keys, rotate ×5, remove ×3 on `da68ec9`; restart (which redeploys) and keys again on `f1b2297` | All pass, with one harness fix. `keys` failed once: two rows whose users Archil had not listed yet, 0 s after the connects. The quiet check re-read Archil for listed users with no row, not for rows with no listed user (Archil lists a new user 67–347 ms after its create answered). It now re-reads both ways; `keys` and `restart` then passed. **Also fixed in the harness**: its quiet check listed every Archil disk in the account to check one disk per folder, against this session's rule to read only disks the ledger names. It now checks this from the ledger alone. The races up to step 4's `all` run did list the account's disks [ran-deployed] |
| **Production `f1b2297`, no flags** (the build reads `f1b2297-dirty`: `RUNBOOKS.md`, which is not deployed, was uncommitted; fault route **403**): **P17**, a connect by a new token, native route | **Pass**. The ledger holds the session **258,900 s** (72 h − 5 min) after the connect; the alarm is before it; the reply says `expires_in_s` 258,899 and `renew_until` 30 d; all 8 Archil users expire **259,200 s** (72 h) after they were made; status `live`; the `session-ms` fault answers 403. The token was revoked and the ledger was quiet at once [ran-deployed] |
| Production `f1b2297`: P15/P16, P1–P13 by the pasted command (via-get), P12, guard cuts (gc2, gc4), shared spaces | P15 and P16 pass; P12a–c pass; G4, G5, G7 and the untouched writer pass; G6 "no silent loss" passes; the old G6 criterion fails as in every pass. Via-get: 13 of 15, with two **failures that were my checks out of date, not faults**: P13 read the first two lines of `status`, and step 4's new "Renewal:" line pushed "This machine's session:" out of them; P11 expected one guard per home *with a writable space*, and root's read-only home now has a guard by design. Both criteria were updated. Reading P11 turned up a real gap: `status` started or checked the guard only for homes with a writable space, yet told a read-only home "automatic renewal: on" whether or not a guard ran (and that guard is the one that renews). Fixed in `101b995`; a reader-cut case for it fails on the previous reader. Shared spaces: the harness crashed partway (the Archil sandbox closed its connection), with no verdict [ran-deployed] |
| **Production `101b995`, no flags** (live 287 s after the deploy, fault route **403**): P17 again, via-get, shared spaces, P15/P16 | P17 passes. Via-get **15/15**: 3 homes holding a session, 3 guards, each named by its home's lock; status shows the time left (2 d 23 h) and "automatic renewal: off, because a space you write to is mounted here". Shared spaces **15/15**. P15 and P16 pass. Not rerun on `101b995`: P12, gc2 and gc4, whose code paths `101b995` did not change (only `status`) [ran-deployed] |
| **P18**: a real session running out after 72 h on production, with a machine that writes and one that only reads (self-renewal) | [untested]. Only shortened lives were run to the end (60 s, 3 min, 10 min, across a redeploy). A 72 h service-only canary was started on `101b995` and **dropped on the owner's call** (the work ends before it would). Not verified at full length: the alarm firing 3 days out, and Archil enforcing a 3-day `expiresAt` (P17 shows Archil *stores* it; M1 and M2 show it enforced at 60 s and 3 min). The canary's token was revoked |

Evidence: `raw/spaces-20261211/keys-step4/` (`harness/m.py` is the M2–M4 sandbox harness; it keeps the pasted commands, which hold tokens, in a local `.cmd` folder (0600) that is never copied into evidence, and revokes its tokens at the end).

Trade-offs, as built:
- A machine that writes to a space never renews by itself. Unattended, its space is taken away 10 minutes before
  the 3 days are up, and the person runs `sudo drivesearch reconnect`. A self-renewal would remount the space
  under the person's open files. Read-only machines renew by themselves from 12 h before.
- The 3 days run from the connect, not from the last use, so a busy person renews every 3 days. A key renews for
  30 days, so a long weekend needs only the reconnect, not a new command.
- Deploying step 4 gives every existing session 72 h from the deploy: they all run out together.
- Past Archil's own expiry a rclone mount refuses new files with an I/O error, so a write is never taken silently
  [measured M2]. The 5-minute margin and the guard's 10-minute cut keep that from being reached in normal running.
- A guard that cannot reach the service goes by the machine's clock against the expiry it last heard. A clock that
  is badly wrong cuts too early or too late; too late is bounded by Archil's own expiry (M2).

### Pass 9: a blind review of steps 1–4; a machine is its lineage (`b215162`)

The reviewer read the step 1–4 service, reader, model and runbooks without running anything, and without my notes on
what the model checks. It found no path that hands out a credential after its row is gone, and no ledger-before-
resource break. Its findings are about what a "machine" is, what the admin can see, and renewals that fail. Each was
reproduced first, in the model or in `reader-cut.py`, and each is **CONFIRMED** unless marked.

1. **An expired session was invisible and could not be Ended, yet its key renewed it for 30 days.** The admin page
   listed sessions from their credential rows; at 72 h those go, so a lost laptop left the list while its key could
   still renew, and each renewal restarts the 30 days. The only remedy was revoking the token. *Fixed:* the page
   lists every session a key could renew (`given_at` set, not ended, inside its window), an expired one as "access
   ran out …; it can renew with its key until … unless you End it". The new model check
   `admin-sees-every-renewable-machine` failed at step 2 of the first focused run on the previous code
   (`before-focus.txt`).
2. **End, a run's `replaces`, and the reader's status acted on one session name, but a machine is a lineage.**
   (a) After a copy renewed S1 into S2, the owner running the token command again replaced S1 only, so the copy
   renewed for good. (b) A read-only original whose guard was told `renewed` exited without saying anything, and
   status told the person to run the command again, which is (a). (c) End on the name the page had just shown, after
   a renewal, ended nothing and answered "ended". *Fixed:* End and `replaces` end every live session of the name's
   lineage (End answers with how many). A guard told its session was renewed elsewhere reconnects once by key, which
   presents the stale key and ends the line (rule 6), and status prints `ACCESS ENDED` with the reason (exit 4).
3. **A self-renewal that failed after taking the mounts down dropped an unattended machine for good.** `run()`
   tears down before the connect, and every failure path wrote a state naming no session, so no guard ran and
   nothing retried, while a renewable key sat in the store. *Fixed (the minimal form the reviewer offered):* a failure that
   is not final (a coded 5xx, an uncoded 502, no answer, a mount failure) writes a state naming the session that
   can still renew (`renew_pending`) and starts the guard, which retries hourly; status says so. A final refusal
   (`key-stale`, `session-ended`, …) does not. The reviewer's fuller fix, mounting the new session before taking the old
   one down, is not done: a failed renewal still leaves the machine with nothing mounted until the retry works.
4. **Four failed attempts could push the live key out of the four presented** (wider than step 3 documented): only
   `session-used` and `renew-raced` dropped an attempt's key. *Fixed:* any coded refusal drops it (the service
   always refuses before its commit), and the key the service says is live, asked of every held key, is presented
   first. An uncoded 5xx (a proxy) still keeps the attempt.
5. Minor:
   - `ac_session_names` had no index on `session` or the key hashes, so every renewal scanned it. *Fixed:* four
     indexes. The rows themselves still grow by one per unknown name released, kept forever (not fixed).
   - A name oracle: `session-used` was checked before any key was known. *Fixed:* checked after.
   - Keys of an Ended session still get the token's name and folder titles from `/r/status`. **Accepted**: I made
     status hide them and reverted it, because `connect.py` needs them to present its keys and reach rule 6 (the
     stale-key report). Titles only; no credential.
   - The 25-machine limit counted expired sessions whose rows lingered (PLAUSIBLE). *Fixed:* it counts only
     sessions that have not run out.
   - Setting the admin secret back to a retired token locks the admin out while sessions made with the token in
     between stay renewable, until a third token is set. **Documented, not changed** (an operator mistake; the
     runbook's rotation steps never reuse a token).
   - The pasted command, token included, stays in shell history (PLAUSIBLE). **Documented** in `RUNBOOKS.md`.
6. `RUNBOOKS.md` claims the code did not support (that a renewing copy is always caught; End is final; refused
   keys are dropped; status always starts the guard) are corrected, and so is step 3's "Step 4's expiry bounds that"
   above: the 3 days restart at each renewal.

| Check | Result |
|---|---|
| Tear, new: `endsession` may target the machine's oldest name; in the focused renewal mix, the owner's token run again and End; checks that End and `replaces` end the whole lineage (`admin-ended-session-ends`, `replaced-machine-ends`) and that every renewable session is listed | Before the fix the focused mix failed at step 2 (finding 1). After: focused, width 2, 300/300 [ran-model] |
| Plants, focused mix, width 2 | End of the one name only (`NAMES_ONLY`): **caught** at step 3 of run 1. List only sessions holding rows (`LIST_HOLDING`): **caught** at step 2 of run 1. `replaces` of the names only (`REPLACE_NAMES`): **not caught in 300 runs; caught at run 1243 of 1500** (a token run racing the copy's renewal). Finding 2(a) needs the copy's renewal and the owner's token run to interleave, which the random mix rarely does [ran-model] |
| Model suite on `b215162`: focused width 2 ×2000 and width 3 ×300; full mix width 2 ×500, width 3 ×200; sync ×100 | **All pass**: focused width 2 **2000/2000**, width 3 300/300; full mix width 2 500/500, width 3 200/200; sync 100/100 [ran-model] |
| `reader-cut.py`: 3 new cases (a renewal failing for now with a coded 500, an uncoded 502, no answer, a mount failure keeps a renewable session and a guard that retries, and a `key-stale` does not; the live key presented ahead of newer lost attempts; a guard told its session was renewed elsewhere reconnects once, and status says why access ended), and the `renew-raced` case now expects the retrying fallback | **42/42** [ran-local]. On `101b995`'s reader 38 pass and the 4 new or changed cases **fail** (`reader-cut-on-101b995.txt`). Lint and `tsc` clean |
| Race `lineage` on `b215162`, faults on | **Pass**. (1) A copy renewed the session; the new session was listed; End by the *old* name replied 200 and ended **2** sessions, 0 credentials left, both names `ended`/`admin`, Archil users 0, renewing again 403. (2) A copy renewed, then the owner's token run replacing the old name: the copy `ended`/`replaced`, the owner's session live, only the owner's users in Archil. (3) Life 60 s: the expired session is listed with `expired` and `renew_until` 30 d; End 200; its key then gets 403 `session-ended`. Quiet at once [ran-deployed] |
| Races on `b215162`, faults on: check, revoke ×5, burst, faults, names, endsession ×5, keys, rotate ×5, remove ×3 (`all`), then restart (which redeploys) | All pass, **except one failure in `all` that was the harness**: endsession read the other machine's Archil users as 8, not 9, about 2 s after its connect, while the ledger held its 9 rows and the quiet check 1 s later found every row's user listed (it re-reads for rows with no listed user). The harness now re-reads (`df55238`) and also requires End of one machine to report 1 session ended. Rerun 3 times: all pass, the reads were [9], **[8, 9]**, [9]: Archil's listing lag, as in step 4's `keys`. Restart: a revoke with Archil deletes failing, then a redeploy; Archil clean 305 s after the deploy finished [ran-deployed] |
| **Production `df55238`, no flags** (the service as `b215162`, only the race harness changed; live 287 s after the deploy, fault route **403**): P17, via-get (P1–P13), P15/P16, P12, gc2, gc4, shared spaces | **All pass.** P17: the ledger holds 258,900 s, Archil users expire 259,200 s after creation, `renew_until` 30 d. Via-get **15/15** (P11: 3 homes, 3 guards; P13: no `dsr_` in either store). P15 (renewed by key, no token, 1.9 s) and P16 (the copied store refused `key-stale`; the original's space cut 11.0 s later naming a copied key) pass. P12a–c pass (End replied in 0.1 s, the ended machine cut 10.5 s after, the other wrote 10.7 s after; 1 machine listed). G4 (cut 9.0 s), G5 (17.9 s), G7 and the untouched writer pass; G6 "no silent loss": all six late writes reached the space; the old G6 criterion fails as in every pass. Shared spaces **15/15** on the third run: the first two stopped at the same step (the first command to sandbox A after B's connects), with Archil's sandbox agent closing the process channel (`connection_closed`). A probe of that step found A healthy (guard up, mount listed, answers in 0.1 s), so I added a logged retry on that error to the harness; the third run passed without needing it. I count the two stops as the sandbox's, not the service's, but that is inferred, not proved [ran-deployed] |

Evidence: `raw/spaces-20261211/keys-pass9/`.

Not run on a real machine: the reader's three new paths (a read-only machine's guard told `renewed` reconnecting
to report the copy; a self-renewal failing for now and the guard retrying it hourly; the live key presented first)
are [ran-local] in `reader-cut.py` only, against a stub service, and the service side of each is [ran-deployed]
(lineage, rotate). The hourly retry succeeding after an Archil outage ends is [untested].

### Pass 10: the journey audit, what people are told (`a0e5235`, `8183f92`)

Passes 1–9 checked what the service *does*; none checked what it *says* at the moments people look. The demo
found a status line that had been wrong for days under a passing check. So the journey audit walks two real Archil
machines and the real admin page through connect, a shared save, search, End, reconnect, revoke, folder removal and
space deletion. It captures every line shown, and checks each against the service, the process table, an actual
read or write, or the test's own actions. Run 1 found 5 false statements and run 4 found 2 more. The reviewer's root
cause, the fixes and the five runs are in `results/journey.md`. The model's keystatus invariant was itself the
bug (it allowed "ended" for a live session holding nothing). It is replaced, and the new `removeall` step fails
on the old service at once. The reader is at 47/47 and the model at 900/900. Run 5 on production: 730 lines
checked, 0 false, 11/11 timed promises kept. [ran-deployed]

**A model of what the reader says** (`test/tear/reader.tear.ts`, host `reader_host.py`). The journey walks one fixed
order of events. The model tries thousands. It runs the real `connect.py` and `drivesearch-cli.py` on one machine
against a stand-in service at the HTTP boundary, which answers `/r/status`, `/r/connect` and `/r/release` as
`src/access.ts` does. The mounts are stand-ins too: Archil deleting a credential makes its mount unreadable, as a
separate `reconcile` step, so the service and the mounts can disagree for a while, as they do in production.

Actions:
- the admin Ends the machine, deletes the space, or revokes the token;
- Archil catches up;
- the guard checks;
- the person pastes the command or runs `sudo drivesearch reconnect`.

After every step, `drivesearch status` (as root) and `~/drive` are read. Each rule is an implication from something
shown to a fact; none compares wording:
- `status-ended-true`;
- `status-usable-true`;
- `status-removed-true`;
- `status-folder-ended-true`;
- `status-exit-true`;
- `notice-not-stale`;
- `cut-is-lasting`;
- `guard-cuts`.

Results:
- **Current reader:** 300/300 runs, and 1,000/1,000 runs of 20 steps (20,000 steps). [ran-model]
- **Planted bug** (`TEAR_BUG=keep-notice`, finding 3 put back): fails `notice-not-stale`, shrunk to 4 steps (paste,
  End, guard, paste); the token replays it with `--twice`, and it passes on the fixed reader.
- **The reader from before the journey (`17fa880`)** fails at once, with three of the journey's real findings. Each
  was found with the previous rule switched off:

| Rule | Shrunk steps | Journey finding |
|---|---|---|
| `status-usable-true` | paste, delete space | 6 (first table): a deleted space listed from rclone's cache |
| `notice-not-stale` | paste, End, guard, paste | 3: `ACCESS-ENDED.txt` left after a reconnect |
| `status-exit-true` | paste, End, reconnect | review: exit 0 with nothing usable |

With those three off, it passes.

Not covered by this model [untested here]:
- the person's own status, which runs by the view key as a non-root user; only root's status is read;
- search;
- the README's wording;
- expiry and renewal;
- two machines on one token;
- concurrency between the guard and status;
- the late save that rclone still uploads after a revoke (real timing, which only the journey measures).

The service-side finding (live called ended) is covered by `access.tear.ts`.

### Pass 11: pairing and remounting (`a068043`, `0fa3e9e`)

From three live findings and the reviewer's root-cause review (the commits carry the detail):
- **The reader** (`a068043`): a run's in-between state names the run, so `status` and `search` say "being connected
  right now" (exit 3) and never "no folders left". There is one decision for remounting (`remount_due`,
  `remount_held`), used by the guard and `status` alike: a lost mount comes back at once, and only failed attempts
  back off, from 15 s doubling to 5 min. A healthy writable space is never remounted by itself, and nothing is
  remounted once a one-session machine is over. The guard's remount run decides again under the store's lock.
  `reader-cut.py` 58/58; the four new cases fail on the earlier reader, and each of three plants is caught by its own
  case only. [ran-local]
- **The service** (`0fa3e9e`): `/r/pair` accepts at most 5 waiting pairings per source and 500 overall, and no
  longer evicts waiting pairings. An approved pairing that was never collected says so. The access model was aligned
  with the reader: a coded refusal drops the attempt's name and key, and an expired one-session machine no longer
  holds a live session. Pairing focus at width 2: 2000/2000; full mix at width 2: 500/500. [ran-model]

Pass 11 left the plant check on the aligned model undone. **Done in pass 12, on the current code**
(`raw/pass12-20261214/regress.log`):
- the full mix passes at width 2 (300/300) and width 3 (300/300), and so does the pairing focus (500/500);
- sync passes 300/300 and the reader model 300/300;
- **13 of 13 plants are caught**, each in the mix it needs:
  - in the full mix: `END_ROWS_ONLY`, `KEY_NO_RULES`, `KEY_RELEASES_ANY`, `NO_EXPIRY_WAKE`, `LIST_HOLDING`,
    `EXPIRY_IGNORED`, `NO_WINDOW`, `STALE_FIRST`, `SINGLE_KEY`, and the reader's `keep-notice`;
  - in the focused renewal mix: `NAMES_ONLY` (at run 1) and `REPLACE_NAMES` (at run 258 of 1,500). Both pass 300
    runs of the full mix, as in pass 9; the renewal focus clean passes 500/500. [ran-model]

### Pass 12: the connect command's waiter (`test/tear/pair.tear.ts`)

**What is new.** Since 14 Dec a machine with no token pairs, and a background waiter connects it once the person
approves (`results/connect-waits.md`). That makes several processes, a lock and an approval arriving from outside,
which no model covered.

**The model.** `pair.tear.ts` runs the real `connect.py` as processes. `pair_machine.py` stands in only for mounting,
installing and the guard, and shortens sleeps; the waiter it starts is the real spawn and the real lock. It runs
against a stand-in service (`pair_host.py`) that answers a pairing as `access.ts` does: pending, approved (a one-time
code), used or expired.

Moves:
- runs by an agent's tool, one or two at once;
- runs at a terminal (a real pty), one or two at once, and Ctrl-C there;
- the person approving the newest or oldest ID they were shown;
- ten minutes passing;
- the machine restarting;
- the service in trouble while the waiter waits (503, a proxy's page, a dropped connection, a 200 that is not JSON);
- time for the waiter to ask.

Each rule ties what a run said, or its exit code, to facts the service and the machine's processes hold:
`one-waiter`, `one-pairing`, `said-waits-true`, `promise-kept`, `approved-collected`, `exit-true`, `watch-ends`,
`waiter-has-reason`, `no-unasked-renewal`, `no-failure`.

**Findings.**

| # | Found by | What |
|---|---|---|
| 1 | model, step 1 | Two runs at once each paired: two waiters, P1 and P2 both waiting, and the run that showed P1 promised it, while the machine asked only about P2. |
| 2 | The reviewer, then the model's new rule | The second waiter blocked on the lock, then ran `main()` once the first ended. Once the first had connected, it renewed by key, mounting again what was just mounted. With a one-session approval that was over, it paired with nobody shown. |
| 3 | The reviewer, then the model's `trouble` move | The waiter's first question went through `first_status`, where a 503 or a proxy's page is final: the waiter ended with exit 1 after a run had promised the machine connects by itself. Expiry was raised past its own handler: exit 1, "Refusal: HTTP 401", the pairing file left behind. |
| 4 | production run 1 | Two of three runs at once on a fresh machine ended with exit 100 just after "Installing python3 ...": apt's error code, most likely its lock held by the first run's install, with the output hidden and `set -e`. Nothing said why. |

**Root cause (the reviewer, `results/raw/pass12-20261214/`).** The lock only said "a waiter has started". Nothing covered the
decision to pair: a run checked for a waiter, then started one, and the child took the lock only after Python had
loaded. Meanwhile `start_pairing` wrote `pairing.json` with no lock at all, and the waiter read it once at its own
start.

**Fix (`reader/connect.py`).**
- `pairing.lock` is the lock of the decision. A run takes it, non-blocking, before it looks for a pairing, and holds
  it through `/r/pair` and the write. It hands the lock to the waiter as the same open file (`pass_fds`), so the lock
  is never free in between.
- A run that finds the lock taken sends nothing. It says which pairing it waits on, or that another run is connecting
  the machine, and at a terminal it follows the waiter.
- The waiter never takes a lock of its own and never renews or pairs: with no pairing to wait on, it exits 3.
- Every question the waiter asks, the first included, goes through `wait_for_approval`. Trouble is asked again until
  the time is up; an expiry ends with exit 3 and the pairing dropped.
- `get.sh` and `connect.py`'s installs wait up to 5 minutes for the package lock, and a failed install says what to
  install.

The reviewer advised against reusing the store's lock for this: the guard takes it on every check, and `main()` takes it
again inside a run.

**Evidence** (`results/raw/pass12-20261214/`):

| What | Result |
|---|---|
| Model, code before the fix | two at once: **FAIL** `one-waiter` and `one-pairing` at step 1; one at a time: **FAIL** `no-failure` (the waiter on trouble) [ran-model] |
| Model, fixed code, every move | **200/200** (2,000 steps) [ran-model] |
| Planted bug (the lock does nothing), fixed code | **FAIL** `one-waiter` at step 2 [ran-model] |
| `reader-cut.py` | **64/64**, including a waiting case that holds a real lock and a new case for trouble and expiry [ran-local] |
| Local e2e (`test/mcp/local-e2e.mjs`), `lint-reader`, `gen-docs --check` | exit 0, clean, clean [ran-local] |
| Production run 1, `qa-pair-race.py` on `9b516037` (3 runs at once, fresh Ubuntu 24.04) | 7/10. The fix held: one ID, one waiter, one secret, folders 8 s after approval. Finding 4: two runs exited 100. The third failure was the recorder's own (it read the log's last 4 lines) [ran-deployed] |
| Production run 2 on `3bfafebc` (finding 4 fixed) | **10/10.** All three runs exit 3 with one ID; one run asked for a pairing, the other two say they wait on it; one waiter, one secret; folders 8 s after approval; the waiter then ended with exit 0 and the secret was gone [ran-deployed] |

After the harness was corrected (the waiter it starts now runs the same copy of the reader as the run, so code from
before the fix is tested whole):
- fixed code, every move: **200/200** (`pair-final-200.txt`); the planted bug: **FAIL** `one-waiter` at step 2
  (`pair-final-plant-no-lock.txt`) [ran-model];
- the full QA flow on production, `record-qa.py` run 12 on `3bfafebc`: **27/27** (`prod-qa-run12/`). The agent's run
  exits 3; the machine connects by itself 6 s after the approval; the run at a terminal mounts 6 s after the
  approval and exits 0; a second run at a terminal shows the same pairing and keeps watching (rc 124); the remount
  after rclone was killed takes 21 s; the admin's End stops reads after 31 s [ran-deployed].
`DS_QA_KEY` was set for the production runs and deleted after; the QA route answers 404 again.

Two later corrections to the stand-in host, then the final numbers. A 200-run on fixed code failed `one-waiter` at
step 7 of run 187: the host counted the short-lived fork a run makes to act as the person as a second waiter (it
runs the same program). The first correction dropped any process whose parent is counted, which also hid the real
waiter a terminal run had started, and the next runs failed `watch-ends` at step 2. The host now drops a process
only when its parent is counted and is the same kind (a waiter forked from a waiter, a run from a run). Run 187's
replay then passes, and on that host:
- fixed code, every move: **300/300** (3,000 steps, `pair-final4-300.txt`) [ran-model];
- the planted bug (the lock does nothing): **FAIL** `one-waiter` at step 2 (`pair-final4-plant.txt`) [ran-model];
- the code from before the fix: **FAIL** `one-waiter` at step 1 (`pair-final4-old.txt`) [ran-model].

**Not tested.**
- **[untested]** Two different homes on one machine (sudo from two people) pairing at once: `CONF` is per home, so
  they get two pairings and two waiters by design; both count against the service's per-source limit.
- **[untested]** An agent tool that gives the command a pty and kills it on its own timeout. The ID is printed before
  the wait, so the agent sees it only if its tool returns partial output; the waiter outlives the kill (its own
  session) unless the tool kills the whole cgroup.
- **[untested]** A run with a token while a waiter waits: it connects in the foreground; the waiter, once approved,
  then connects with the pairing and replaces that session.
- **[untested]** The service in trouble for the whole 10 minutes on a real machine; the model and a reader case cover
  it.
- The model's waiter runs at 1/20 of real time. The stand-in service's clock is the model's, so only expiry by the
  service is modelled, not the waiter's own clock running out [ran-model only].

### Pass 13: alerts for a folder that keeps failing (`test/tear/alerts.tear.ts`)

**How it was found.** The first real sync failure on production (`results/alerts-prod.md`, "A real sync failure"):
a synthetic folder put in the Drive trash went to "error" at 08:51:16, but its alert was still "waiting" at 09:09,
with `since` 09:08:44. It fired at 09:23:44, 32 minutes after the failure began. At the next retry, a minute later,
it sent "Recovered: … syncs again." while the folder was still in the trash (`raw/pass13-20261214/prod-before/`).

**The model.** `alerts.tear.ts` runs the real `Folders` scheduler (ticks, jobs, the retry back-off) and the real
`Alerts` over the same SQLite rows, on a virtual clock. Time passes as the Durable Object lives it: it wakes at its
alarm, runs a folder tick and then the alerts pass (as `alarm()` does), and a job the tick started runs on
meanwhile. Moves: trash and restore in Drive (the change feed lists it), Archil execs failing and working, an edit,
Sync now, a sync held open across time and released, a restart (which cuts a held sync), remove and the end of the
removal, waits of 1 to 40 minutes, and a "flap": between two alerts passes the folder is restored and synced, then
trashed and synced again. The truth is the model's own log of every sync's outcome, taken from the job's outcome
write; the rules never read the alert tables. Rules: `fires-within-hold`, `fires-at-holds` (the page's "fires at"
never moves later while the failures go on), `since-is-the-failures-start`, `no-false-recovery` (a "syncs again"
only after a sync finished), `one-firing-per-failure`, `recovery-announced`, `removed-says-removed`,
`no-unexplained-alert` (no alert of a kind the story cannot produce), `digest-sent`, `alarm-follows-rows`.

**Findings.**

| # | Found by | What |
|---|---|---|
| 1 | production, then the model | The hold restarted at every retry (1, 2, 4, 8 min), so a folder that kept failing alerted after about 31 minutes, not 15, and later when the hold ended on a retry |
| 2 | production, then the model | Once the back-off passed the hold (16, 30 min), the alert fired and the next retry sent "Recovered: … syncs again."; a folder that fails for good would alternate "keeps failing" and "syncs again" every 30 minutes |
| 3 | The reviewer | A recovery and a new failure between two passes (Sync now) left the old incident running, with the old `since` |
| 4 | The reviewer, then the model (plant E) | `remove()` kept the last sync's error, which alerts read as "the removal keeps failing": a failing folder removed by an admin got "Removing … keeps failing; its disk is left behind." after 30 minutes |
| 5 | The reviewer | A stuck sync that ended in a failure was announced as "Recovered: … finished syncing." |
| 6 | this pass's own harness | In the tear models, `import PYZ from "….pyz"` is the file's path under Bun, and the shared digest shim was not in place during trials: every modelled job threw at its last step, so no modelled sync in the new model ended "ready". The shim now runs in `FakeArchil.install()` and reads a path; `sync.tear.ts` and `access.tear.ts` pass 300/300 with it |

**Root cause (the reviewer, `raw/pass13-20261214/root-cause.md`).** `conditions()` decided "failing" from `state`,
which is what the job is doing now: every retry writes `syncing` at its start, and the alarm runs the alerts pass
right after the tick that started it. The outcome of the last syncs is `errors`, which only a job's end writes. The
stored condition was the only memory of the incident, and "not in this pass's list" deleted it.

**Fix (`d1a8c40`).**
- `folders.ts`: `fail_since`, set by the first failure after a finished sync and cleared by the next finished
  sync; `remove()` clears `last_error`, so a removing row's error is the removal's.
- `alerts.ts`: a folder is failing while `errors > 0`; the hold, the page's "fires at" and the message's `since` run
  from `fail_since`; a failing condition whose stored start differs from the row's is a new run, so the old one is
  resolved first (a sync finished in between); a stuck sync that fails is dropped without "finished syncing".
- Advised against by the reviewer and not done: awaiting the tick's jobs before the alerts pass, or swapping their order
  (a real sync spans several passes); a grace time on resolve; keying on `last_error`.

**Evidence** (`raw/pass13-20261214/`):

| What | Result |
|---|---|
| First model, deployed code | **FAIL** `fires-within-hold` (a trashed folder failed 20 min, nothing sent) and `no-false-recovery` ("syncs again" after 5 failures in a row) (`alerts-before-300.txt`) [ran-model] |
| Final model, fixed code | **300/300** (4,800 steps) (`final-fixed.txt`) [ran-model] |
| Final model, deployed code | **FAIL** `fires-at-holds` at step 2: "fires at" moved from +15 to +23 min (`final-deployed-code.txt`) [ran-model] |
| Plant B: "failing" read from `state` again | **FAIL** `no-false-recovery` at step 3 [ran-model] |
| Plant C: no new-run check | **FAIL** `fires-within-hold` on the 12th trial. Before the flap move it passed 300/300 (`plant-C-no-new-run.txt`): the case needed four moves in a row between two alarms [ran-model] |
| Plant E: `remove()` keeps the sync's error | **FAIL** `no-unexplained-alert`: "Removing … keeps failing" at +30 min [ran-model] |
| Unit tests (`test/alerts.test.ts`) | 20/20; the 3 new ones (a retry keeps the condition and its hold; a new run after an unseen recovery; a stuck sync that fails) fail on the deployed `alerts.ts` [ran-local] |
| `bun test` (all), `tsc`, `gen-docs --check`, `test/alerts-local.mjs` | 48/48, clean, clean, 43/43 [ran-local] |
| Production, after the fix (`ed2b83f1`) | a second synthetic folder in the trash: "keeps failing" 15 min after its first failure, `since` its first failure; "fires at" unchanged through the retries; a retry after the alert sent no "syncs again" (nor did one for the first folder); removing both sent "No longer watched" (`prod-after/`, `results/alerts-prod.md`) [ran-deployed] |

**Not tested.**
- **[untested]** Google access ending while no job runs: the tick fails at `accessToken()` before any job starts, so
  no row reaches "error" and no alert is raised (the reviewer, read from the code; the model never loses Google).
- **[untested]** A sync cut by a restart again and again: each attempt rewrites `job_started_at`, so the 3-hour
  stuck check measures one attempt, not "no sync finished in 3 hours". `job_started_at` also drives the page's
  elapsed time, so this was left for a separate column.
- **[untested]** Removal failures that never write `last_error` ("the sync is still stopping", a failed store
  delete, a failed disk listing): such a removal can hang without an alert. The model's removal is one SQL delete.
- **[untested]** `fired_at` is set when the alert is queued, not delivered: a "keeps failing" that fails all its
  delivery attempts leaves an open alert nobody heard.
- Folders that failed before this deploy have no `fail_since` until they next sync; their condition keeps the
  first pass's time, as before.

### Not tested
- Disconnect on the deployed Worker (the owner's rule): `disconnect-keeps-spaces` is [ran-model] only.
- A lost disk create for a space on the deployed Worker: [ran-model] only.
- A write token whose end date passes while it is mounted: since step 4 the session's life is capped at the
  token's end, so the guard cuts 10 min before it, as for an expiry [reasoned from the code; untested anywhere: the
  model does not give tokens end dates].
- Two people saving the same file at the same moment: Archil documents last-write-wins; not measured here.
- Spaces larger than a few files, and search over large spaces: `drivesearch search` in a space reads each file
  (skips binaries and files over 5 MB); its speed on a big space is [untested].
- Machines other than Ubuntu 24.04 sandboxes: macOS has no `/proc` or FUSE 3 of this kind and is not supported by
  the reader; other Linux distributions (dnf, apk) are [untested].
- A person who is not root on the native route (rclone not installable): the command says only root can save; the
  message itself is [untested].
- A machine that ran a reader from before 2026-12-12: the command now stops and lists what to undo; the listing
  is checked locally for a guard process only, not for old mounts [untested on a real old machine; only test
  machines ran the old reader]. A pass-6 or pass-7 guard still running when a pass-8 run starts is ended by that
  run, which starts its own: checked locally with a stand-in process holding the lock [ran-local], not with a real
  pass-6 install [untested].
- The store's ACL set without a chmod first (no moment when the person is shut out): [code review only].
- A session name released while its connect is still running on the deployed Worker: the race `names` aborts a
  connect 0.3 s in, but whether the service was still inside it then was not recorded [ran-deployed, timing not
  shown]; the model covers both orders [ran-model].
- Filesystems without POSIX ACLs under `/var/lib`: the store falls back to 0711 and says so [untested].
- A home whose path changes: its old store's guard and mounts live on [untested].
- `missing` no longer cutting (finding 7a): [code review only].

## Pass 4: no read-your-writes assumptions, one authority (2026-12-11)

The reviewer's fourth review asked the question the deployed-only bug raised: where else does the code, or the fake,
assume that Archil answers from its latest state? It found three such places, a second authority over folders,
and an admin check made before its awaits. **Measured on Archil first**, with throwaway disks deleted afterwards
(`results/raw/pass4-20261211/archil/`):
- **disk create is idempotent by name**: a second create with the same name, also one sent at the same moment,
  answers 200 with the same disk;
- a new disk is listed at once (on the first poll);
- a user deleted 0 or 150 ms after its create answers 200 and never appears in the list (8 of 8).

| Finding | Verdict | Fix |
|---|---|---|
| A. A lost disk create retried within the listing lag makes a second disk with the same name | **Cannot happen**: creates are idempotent by name [measured] | Removed the listing from `makeDisk`: a pending name is adopted by creating it again |
| B. A delete right after a create gets 404 and the row is dropped while the user lives | **Not reproduced** (8 of 8) [measured] | None |
| C. A removal deletes a row whose disk create is still on its way; the disk lands with no row, past the audit | **Real.** The model found it at three actions per round once the fake could land a lost create late (`tear/pre-w3.txt`) | The removal keeps such a row until it is `PENDING_MS` old. Every Archil call gives up after 30 s, so nothing lands later |
| `/app` (a 7-day cookie behind `D_ADMIN_KEY`) can add and remove folders; replacing the admin token does not end it | **Real**: a second authority | `/app` and every `D_ADMIN_KEY` route need a `DS_DEV_ROUTES=1` deploy, behind one check |
| `requireAdmin` checked the token's currency before an await | Defence in depth | Every await first, then the synchronous check. `createToken` checks the admin hash again with its insert |
| Pending user rows were stamped at connect start, not at their create | Defence in depth | Stamped when their create is sent |

The fake now matches what was measured:
- disk creates are idempotent and listed at once;
- user listings lag;
- a fault lands a lost create 4 to 9 calls later.

Results:
- after the fix: access and sync 300/300 at two and at three actions per round; the saved failing case passes
  [ran-model];
- deployed with faults on: check, faults, revoke (16 trials), remove (6, with the new disk path when the folder
  is added back), burst and restart all pass [ran-deployed];
- production: the fault route answers 403, `/ds/*` and `/d-*` answer 403, `/app` answers 401, and the admin API
  takes the admin token and refuses another [ran-deployed];
- end-to-end on production (`results/raw/pass4-20261211/e2e*/`): A5, R1, R2, A7, A8 and A1 pass. R5 passes:
  - in the first run the probe on the reader machine never started, a harness fault; R5 had not run, so it is
    not a pass;
  - the harness now checks the probe started and retries;
  - in the rerun the open session's last good read was **43.7 s** after the revoke, and every read failed from
    44.2 s on;
  - the run before the refactor measured 0.1 s, so how fast Archil ends an open mount varies. Readers that need
    a hard cut should get tokens with an end date: Archil then ends the user itself.

The disk part of finding C (a disk create whose answer is lost) has no deployed fault: the fault route only
loses user creates. That path is [ran-model].

## Pass 3 review items, all fixed (`ec80b9b`, `e4d494f`)

- **Orphan disks.** A `dsf-` audit by name pattern alone would have let a second instance (wrangler dev with the
  same API key) delete production's disks. Names now carry a per-object tag, and the model checks that a foreign
  `dsf-` disk and an older `ds-` disk survive every audit.
- **No 1 Hz loop.** A past-due time (an ended token, an old pending row) with Archil failing would have re-armed
  the alarm every second. It now retries after 30 s.
- **Google, epoch.** A consent open across a disconnect could have stored its grant again. A grant epoch is now
  compared in the same block as the insert.
- **Google, revoke.** The revoke forgets the grant only on HTTP 200 or 400; a 5xx or 429 keeps it for a retry.
  It runs before folder removals, so it never waits behind a store deletion.
- **Google, cursor and rotation.** Disconnect clears the change feed's cursor. A rotated refresh token replaces
  only the token it came from (Microsoft).
- **Consent state** now lives in `d_state` columns; the kv rows leaked when a consent was not finished.
  `oauthCallback` (an RPC, not `fetch`) syncs the alarm, and `alarm()` never throws.
- **Manual sync.** A sync asked for by hand is a row (`wanted`) and survives a restart.
- **Legacy disconnect.** `/app/disconnect` and `/oauth/google/disconnect` no longer end the Google grant: that is
  the admin page's Disconnect, behind the admin token.

## Planted bugs: does the model see them?

Each is a one-line change to the real code, run for 300 trials (`results/raw/tear-pass2/mutations.txt` and the
runs in this session). **Caught:**
- no token strip on folder removal;
- a disk name that differs between the row and the create;
- no lookup by nickname for a pending row;
- the old nickname pattern;
- the audit claiming any `dsf-` disk;
- each wake source removed (removal, unjustified credential, Google revoke);
- `Wake` never deleting the alarm;
- no wake before a user create, or before a disk create;
- dropping a pending row when its user is not (yet) listed.

**Not caught, by design:** these are defence in depth, and each is covered by another guard.
- The check before an Archil create: without it, a doomed credential is created and then reconciled away, never
  handed out.
- Either one of the two commit-time checks in `connect()` (token refusal; the `justified()` filter): each covers
  the other. A folder removed *during* a connect is a concurrent case: handing it out is linearizable, and the
  reconcile deletes it right after.
- No wake at the mutation: passes at two actions per round. Three actions per round found it, and its replay
  passes with the fix.

Model runs at the end: access 300/300 at two and at three actions per round, sync 300/300 at both, names 3/3
(`bun test`). [ran-model]

## Deployed runtime (2026-12-11, `test/deployed-races.mjs`)

The model's races, run against the deployed Worker and real Archil. Real requests were fired at chosen offsets,
and Archil's own user and disk lists were compared with the Durable Object's ledger at quiet. The fault route
(`/admin/api/test/fault`) exists only on a deploy made with `--var DS_TEST_FAULTS:1`. The final deploy is
without it, and the route then answers 403. Evidence: `results/raw/refactor-verify-20261211/deployed-races/`.
[ran-deployed]

| Scenario | Result |
|---|---|
| Revoke vs. connect, 42 trials in 3 runs | **pass**. In the widest run (16 trials, revoke from 0.6 s before to 1.5 s after the connect), 10 connects finished first and were then cut, and 6 were refused. In the two narrower runs (26 trials), 25 were refused and 1 finished first and was then cut. A connect takes about 0.6 s. In all 42 trials Archil had **no** user of the revoked token at the first check after the revoke replied |
| 30 connects with one token at once | **pass**. 30/30 answered, 25 sessions kept, Archil equal to the ledger |
| Archil deletes failing (fault), then revoke | **pass** in 4 of 4 runs. The revoke reported 8 credentials left, and the alarm was set within 30 s. A new connect with the revoked token was refused at once. The alarm finished the work 18 to 33 s later |
| User create whose answer is lost (fault) | **fail, then fixed.** First run: the user leaked (pass 4 above). After the fix, 3 runs pass. The leaked user was gone at the next check, and only the audit deletes users with no row [inferred] |
| Restart mid-work: deletes failing, then `wrangler deploy` | **pass**. The fault lived in memory and ended with the object. Archil was clean 20 s after the deploy, from the rows alone |
| Folder removal vs. connect, 8 trials (`ac-alpha`, added back each time) | **pass**. 3 connects got the folder, 5 did not. Each removal (store, disk, row) finished within about 3 s |
| Alarm against rows, at every quiet check | **pass**. The alarm was set and never later than the earliest due time |

Measured on Archil, with throwaway disks deleted afterwards:
- a new disk user is listed 67 to 347 ms after its create, and a deleted one disappears within about 100 ms;
- a disk create returns `diskId`, not `id`;

Harness errors, my own and fixed, none in the Worker:
- My first revoke run sent revokes as GET, so they got 404 and 9 race tokens stayed active until I revoked them by hand.
- A fresh `ubuntu:24.04` sandbox has no `curl`, so my first e2e attempt's R1 "pass" was false; R1 now needs the
  command's own success lines.
- The R5 probe's exit codes were `cut`'s; failures are now read from the text.

## End-to-end on the deployed refactor (fresh Archil sandbox, the real admin page)

Evidence: `results/raw/refactor-verify-20261211/e2e/`. [ran-deployed]

| Task | Result |
|---|---|
| A5 create a reader token | **pass**: the command is shown once, and is gone after close and after a reload |
| R1 granted folder only, searchable | **pass**: 7.6 s for the pasted command on a fresh machine, including installing python3. curl was installed first, as on any machine that pastes a curl command. Only `ac-alpha` is mounted, and the marker is found |
| R2 no writes | **pass**: 5 of 5 writes refused with "Read-only file system" |
| A7 revoke in one click | **pass**: the row shows Revoked 0.7 s after the click |
| R5 revoke cuts readers | **pass**: a new connect is refused. The open session's first failed read was **0.1 s** after the revoke, with no good read after it (182 probes, gaps of 1.2 s at most), and search said "ACCESS ENDED" at +3.7 s |
| A8 remove a folder | **pass**: the card was gone 3.0 s after the click, and the connected reader is told the folder was removed |
| A1 add the folder again | **pass**: ready 44 s after the paste |
| R3 a Drive change arrives on its own | **pass**: a new synthetic file in `ac-alpha` was found by the reader's search **54.9 s** after the upload. Before the refactor this took 33 to 37 s; one sample each, and both are within one 60 s auto-sync interval plus the sync |
| A10 replace the admin token | **pass**: the new token was accepted at once. The old one was refused within 3.1 s, and the old admin session's rows and Archil users were gone within 3.1 s. Admin token generation 5; the old one is deleted |

**Not tested** on the refactor:
- **A9** Disconnect Google: standing rule. So the Google revoke, the epoch and the "disconnecting" state ran only
  in the model (the access side), and the OAuth callback paths are [reasoned].
- R4 and R6 were not re-run; their code paths did not change.
- The orphan-disk audit against real Archil is [ran-model] only.
- The `wanted` manual-sync restart and the Microsoft refresh-token rotation fix are [reasoned].
- The test tokens are left in the token table as Revoked: there is no delete.

## Pass 1 (as first written)


**Verdict.** I wrote two quick Tear model tests, and they found three bugs in the access layer
(`app/worker/src/access.ts` with `folders.ts`). Each is a race between a reader's (or the admin's) connect
and an admin action.

| # | Race | What goes wrong |
|---|---|---|
| 1 | Admin connect vs. admin token replaced | The old admin token keeps a working session **for good** |
| 2 | Reader connect vs. revoke | The revoked reader gets a fresh mount, until the next alarm |
| 3 | Reader connect vs. folder removed | A disk is leaked, and the reader is handed credentials for it |

The sync scheduler model found nothing: no change seen in the feed was lost in 800 trials.

**Fixed (2026-12-11).** All three are fixed:
- `connect()` re-checks the token, or the admin hash, after its Archil calls. That re-check is synchronous with
  recording the last credential, and it deletes the session it just made if the token was revoked or replaced.
- A folder removed during a connect is left out of the reply.
- `folderDisk()` deletes a disk whose folder was removed while the disk was being made.
- A failed credential delete schedules a sweep within 30 s, whatever the folders' schedule.

The model now runs with no known-bug masks. It passes 600 trials at two actions per round (6,000 steps) and 300
trials at three actions per round with 16 steps (4,800 steps). The three replay tokens below now pass:
- bug 1: the connect is refused with "This token is not recognised…";
- bug 2: the connect is refused with the revoked message;
- bug 3: the connect returns only the folder that remains.

After the deploy, a reader token created in the page connected here and searched normally, and revoking it in the
page cut it. [ran-model], [ran-deployed]

Tags:
- [ran-model]: found or passed under `tear test` (tear 0.3.1, Bun 1.4.4), against the real `Access`, `Folders.tick`
  and `Folders.job` code. Durable Object storage is replaced by SQLite (`bun:sqlite`). Archil, Drive and the execs
  are faked at the network or method boundary.
- [reasoned]: from reading the code, not run.

### How to run

```bash
cd app/worker && npm run test:tear
```

- `npm run test:tear` runs both models. Set `TEAR_WIDTH=3` for three actions per round.

Files:
- `test/tear/access.tear.ts`: the access model.
- `test/tear/sync.tear.ts`: the scheduler model.
- `test/tear/fakes.ts`: SQLite storage and the fake Archil.
- `bunfig.toml`: loads `.sh`, `.py` and `.md` as text, as wrangler does.

## Model 1: revocation (`access.tear.ts`, id `access-revocation`)

**Setup:**
- two folders, `fa` and `fb`, whose disks are made on first use, as in production;
- two reader tokens, r1 (fa, fb) and r2 (fa);
- the admin token.

**Actions**, run two at a time, a few seeded hops apart:
- connect as r1, r2 or the admin;
- revoke r1 or r2;
- remove fa or fb;
- replace the admin token (`wrangler secret put`, then the admin opens the page);
- the alarm's sweep.

**Checked at quiet** (every request answered, every removal done), against the fake Archil:
- `no-access-after-revoke`: no Archil user reads for a revoked token.
- `no-access-after-admin-token-replaced`: no Archil user was made for an admin session opened with a replaced admin
  token.
- `user-on-live-disk` and `no-leaked-disk`: every Archil user and every disk belongs to a live folder.
- `user-recorded`: every Archil user has an `ac_creds` row, so something can delete it.

**Result.** 500 trials, 4,752 steps. Bug 1 was hit 21 times, bug 2 18 times and bug 3 twice. No other invariant
failed. [ran-model]

### Bug 1: an admin connect that straddles the admin token's replacement keeps working for good

Replay (it failed before the fix and passes now):
```bash
npx tear test test/tear/access.tear.ts --test access-revocation --replay tpbt1_VFBCVAEBz8JOkh6xdQ4BAAcJAAAAAgECAAIJAFGMOE8
```
Shrunk to one step: `[rotate | connect {"who":"admin"}]`.

What happens:
1. A connect with the old admin token passes its token check.
2. While it waits for Archil to create the users, the token is replaced, and the first request with the new token
   runs `adminRotation()`. That ends every admin session on record; this one has no rows yet.
3. The connect then records its users.
4. Nothing ever deletes them:
   - `adminRotation()` only runs again when the hash changes;
   - `sweep()` looks only at reader tokens.

So whoever holds a leaked admin token and connects at the moment of replacement keeps every folder mounted. A
narrow window, but it defeats A10's promise. [ran-model]

### Bug 2: a revoke during a connect lets the connect succeed afterwards

Replay:
```bash
npx tear test test/tear/access.tear.ts --test access-revocation --replay tpbt1_VFBCVAEBxCHC0aNX9EABAAMJAAAAAgECAAAJAJfaZSU
```
Shrunk to one step: `[revoke {"who":"r1"} | connect {"who":"r1"}]`.

What happens:
1. `connect()` checks the token, then awaits Archil for each folder.
2. `revoke()` meanwhile marks the token revoked and deletes the sessions it can see.
3. The connect then records a new session and returns credentials to a token that is already revoked.

The `ac_creds` row exists, so `sweep()` deletes the users at the next alarm. Alarms run only while some folder
auto-syncs (`Folders.ensureAlarm`): every 60 s by default, and never if no folder auto-syncs. So R5's
"revocation ends access" can be off by up to a minute, or for good. [ran-model] for the race; [reasoned] for the
alarm schedule.

### Bug 3: removing a folder while a reader connects leaks a disk

Replay:
```bash
npx tear test test/tear/access.tear.ts --test access-revocation --replay tpbt1_VFBCVAEBwL2Ms7cFhrsBAAUJAAAAAgECAAAJAEmgDKo
```
Shrunk to one step: `[remove {"folder":"fa"} | connect {"who":"r1"}]`.

What happens:
1. `folderDisk()` starts making the folder's disk.
2. `remove()` purges the folder meanwhile. It sees no `disk_id`, deletes nothing, and drops the row.
3. `folderDisk()` then writes the new id to a row that no longer exists and returns it.

The result:
- The disk is never deleted.
- The reader is handed a mount token for it: an empty folder that belongs to nothing. That is the "empty folder
  that looks valid" which R5 forbids, although only for a folder that was just removed.

Cost is negligible ([docs] no per-disk fee); the misleading mount is the real problem. [ran-model]

### Fixes as first suggested

- **Bugs 1 and 2: re-check after the Archil calls.** After `connect()` has made its users, check the token again
  (and, for the admin, the admin hash). If it is no longer valid, delete what was just made and refuse with the
  revoked or replaced message. Also make `sweep()` delete admin sessions opened under a retired admin hash: store
  the hash with each admin session.
- **Bug 2, also:** schedule an alarm whenever a token is revoked, not only for auto-sync folders.
- **Bug 3:** in `folderDisk()`, if the row is gone or removing after the disk was made, delete the disk and
  throw. In `purge()`, delete the disk recorded in a pending-create marker as well.

## Model 2: no lost change (`sync.tear.ts`, id `sync-no-lost-change`)

**Setup:** one folder.

**Actions:**
- a Drive edit, or a new file in Drive;
- a tick, which reads the change feed and may start a job;
- an exec finishing or failing: the listing, then the rclone copy.

An exec waits until the model runs it, so a job stays open across later ticks and Drive changes: the mid-walk
window. The feed read can take long enough for a job to finish meanwhile.

**Checked:** `idle-folder-has-every-seen-change`. When the folder is ready and idle with `dirty_seq == done_seq`,
the copy must have seen every Drive change the feed has already shown.

**Result.** It passes: 300 trials (4,200 steps) and 500 trials (7,000 steps). [ran-model]

**Proof that it can fail.** With a bug planted in `tick()` (feed changes that match the gate are ignored), it failed
and shrank to 4 steps:
1. `tick`
2. `[edit | exec(list)]`
3. `exec(copy)`
4. `[edit | tick]`

The planted bug was then removed.

**Not covered:** [reasoned]
- The feed loop in `tick()` writes `dirty_seq` from the row snapshot it took before awaiting the feed. Two ticks
  overlapping (the alarm and `POST /ds/tick`) with a whole job finishing between them could lose a mark. The model
  cannot reach this: a job needs exec steps that a round of two actions cannot fit.
- Not modelled: the `--max-duration` continuation (exit 10), the overflow buffer, and removal during a job.
