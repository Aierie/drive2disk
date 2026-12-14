# drive2disk: a simpler architecture for a rewrite

Status: proposal, 2026-12-12. Nothing here is built. Sources: `SPEC.md`, `results/tear.md`, `results/journey.md`,
`results/access.md`, and the code under `app/worker/` and `drive2disk/`. Anything the code and the write-ups do
not show is marked *(assumption)*.

## Summary

The current build has three hard parts: a ledger that survives Archil's eventually consistent control API, a root
guard process on each machine, and machine identity (sessions, lineages, keys, renewal). Only the first is inherent,
and it is smaller than it looks.

The proposal removes four mechanisms outright:

| Removed | Replaced by |
|---|---|
| Root on the reader's machine (the store, the ACL, `as_user`, the lint) | Everything runs as the person, in their own home |
| The guard process (cut, notice, rescue, liveness, expiry timers) | No write cache: a save is either in the space or refused at once |
| Sessions, lineages, keys, renewal, copy detection | One row per machine; credentials last a fixed time; the command is the renewal |
| Archil's native client as a second route | rclone over Archil's S3 API, everywhere |

It also shrinks the service's ledger: a row is written **before** a disk is created (as now), but **after** a
credential is created, in the same commit as the reply that carries it. Every credential carries an expiry that
Archil enforces, so a credential nobody recorded is also a credential nobody holds, and it dies by itself.

Rough size: service, reader and VM scripts go from about 7,000 lines to about 2,400. Extraction and search
(`drive2disk/`, about 6,200 lines) are kept as they are.

The costs are real and listed in section 3. The largest two: a writable space accepts whole-file saves only (no
append, no edit in place), and a machine's access lasts a fixed number of days, after which the person runs the
command again.

**Recommendation:** rewrite the access layer and the reader; keep the sync engine and `drive2disk/`. Run two short
probes first (section 8), because one decision depends on rclone behaviour that the repository does not show.

---

## 1. Where the current complexity comes from

### Inherent (any design has these)

1. **Archil's control API is eventually consistent and can lose an answer.** A create may succeed with its answer
   lost; a user list lags a create by 67 to 347 ms; a deleted user can be listed for up to about 2 s; a delete can
   fail. Something must retry deletes until they succeed, and must never leak a disk.
2. **A check made before an `await` is stale after it.** Revoke, End and remove can land while a connect is waiting
   on Archil. The decision to hand out a credential must be made synchronously with the reply.
3. **Access must be taken back within about a minute**, per machine, per token and per folder. Expiry alone cannot
   do that, so the service must delete credentials at Archil.
4. **Credentials must die on their own**, for machines that are never seen again.
5. **A person must be told the truth**, at the moment they look. The truth has three levels (token, machine,
   folder), and it lives in the service.
6. **Drive's change feed is account-wide.** Mapping a change to a folder needs the folder's set of Drive IDs, and a
   change that arrives during a sync must not be lost.

### Artefacts of choices (a rewrite can choose differently)

1. **Root runs in the person's home.** The one command runs under `sudo` because Archil's native client needs root
   to mount. Passes 6, 7 and 8 are almost entirely about this: root writing by path in a tree the person controls,
   root's tools reading the person's `.curlrc` and Python user site, identity from `SUDO_UID`, a closed store with an
   ACL, `as_user`, `root_procs()`, and a lint to hold it all in place.
2. **A write-back cache sits between the person and Archil's refusal.** rclone with `--vfs-cache-mode writes`
   accepts a save locally and uploads later, so a revoked writer loses saves silently. The guard exists to cover
   that one gap. Its own liveness, identity, lock, restarts, rescue of unsent files, and the 10-minute cut before
   expiry all follow from it.
3. **Two mount routes.** The native client and rclone behave differently on refusal, on ownership (only root can
   save through the native client), on process names and on teardown. Each difference became a rule.
4. **A machine is modelled as a chain of sessions.** Short sessions (3 days) plus a wish to keep the token off the
   machine led to per-session keys, renewal by key, a 30-day window, lineages, one-use keys, copy detection,
   `renew-raced`, tombstoned session names, `replaces` lists, and an admin page that must list expired sessions
   that can still renew (pass 9). Self-renewal then needed the guard again, and a special case for writable spaces.
5. **The ledger is written before every credential create.** That needs pending rows, a 2-minute window, lookups by
   nickname, an in-flight set, a "connecting" set, and three lifecycle columns (`ident`, `given`, `dead`). It is
   needed for disks. For credentials it is not, once every credential expires and its secret leaves the service only
   in a committed reply.
6. **The alarm is derived from rows.** Correct, but it exists because the alarm was optional. The service already
   wakes every minute for the change feed.
7. **The admin token is also a reader credential.** Admin sessions carry an admin-token hash on every row, a list
   of retired hashes, and their own invariants.
8. **Facts are stored on the machine and then shown.** `state.json`, the README's folder list, `ACCESS-ENDED.txt`,
   `RENEW-SOON.txt` and rclone's cache each told a person something that had stopped being true (pass 10).
9. **Spike history.** `src/index.ts` is 1,443 lines, most of it bench, OneDrive, `/d-*` and `/app` routes.
   `vm/rc.sh` carries test hooks. The schema is built by ten rounds of `ALTER TABLE`.

---

## 2. The simpler design

### 2.1 Design decisions, each with its reason

**Does the machine need root? No.** rclone mounts as an ordinary user through `fusermount3`. Root is needed once,
to install `rclone` and `fuse3` if they are missing, and that is one fixed `sudo apt-get install` command with no
input from the person's environment. State lives in the person's home, mode 0700. The credentials are the person's
own access, so hiding them from the person protected nothing; other local users are kept out by the home's
permissions and by FUSE's default (no `--allow-other`).

**Do rclone and the native client both need supporting? No, rclone only.** The native client cannot mount where
cloud agents run (its mount port is unreachable there, `results/access.md` A4), and a person who is not root cannot
save through it. rclone works in both cases, so rclone is the one route that is always needed. The native client is
faster (a cut within about 1 s, changes visible in about 30 ms), and that is given up (section 3).

**Does the machine need a guard process? No, if writable spaces are mounted without a write cache.** With
`--vfs-cache-mode off`, rclone streams a save to Archil and `close()` returns the upload's result *(assumption:
rclone's documented behaviour; probe P1 must confirm it against Archil)*. A save after access ends fails at once
with an error, and a save that returned success is in the space. There is no unsent work, so there is nothing to
cut, rescue or warn about. Read-only folders are already mounted this way today (`connect.py`, `s3_mount`). The
price is that rclone without a cache cannot append or edit in place (section 3). If the owner will not pay that
price, see "Option W2" in 2.7: a small watcher, run as the person, for machines with a writable space only.

**Do sessions need lineages and key renewal? No.** A machine is one row. Its credentials last a fixed time
(`machine_days` on the token, default 7 *(the owner's call)*), never past the token's end, and Archil enforces the
expiry. To continue, the person runs the same command again. That is already what the product asks after End and
after 30 days. Machines where agents run are usually short-lived and get the command from a setup script. Today a
copied store can renew for 30 days; in this design nothing on the machine can renew at all.

**Are per-machine credentials needed, or would per-token ones do? Per-machine, kept.** Ending one machine is a
headline feature, and it needs credentials that belong to one machine. Per-token credentials would also force every
machine of a token to expire at the same moment, which brings renewal back for everyone. Per-machine credentials
cost one table and about 40 ms per folder at connect (measured: 200 users on a disk is fine).

**Can Archil's own expiry replace logic? Yes, in four places.**
- Session expiry in the service (the margin, the expiry alarm, the reconcile at expiry): Archil ends the credential.
  The service only reports "expired" and tidies rows.
- The intent-first ledger for credentials: an unrecorded credential has no holder and an expiry.
- The hourly audit as a safety mechanism: it becomes optional hygiene.
- The renewal window and its admin view: there is nothing to renew.

It cannot replace deletion: taking access back within a minute still needs a delete at Archil, with retries.

**Does the admin token need to mount folders? No.** The admin creates a reader token for themselves. The admin
token then opens the admin page and nothing else, it is checked in the Worker (stateless), and the Durable Object
never sees it.

### 2.2 Components

```mermaid
flowchart LR
  subgraph CF["Cloudflare"]
    W["Worker: routes, admin token check, static reader files"]
    DO["Durable Object: SQLite rows, one alarm every minute"]
    W --> DO
  end
  subgraph AR["Archil"]
    CTL["Control API: disks, disk users with expiry"]
    EXEC["Exec VM: rclone copy, text extraction"]
    WORK["Work disk: one store per Drive folder"]
    FD["One disk per folder or space"]
    S3["S3 API"]
  end
  G["Google Drive: change feed, files"]
  ADMIN["Admin page in a browser"]
  subgraph M["Reader machine, as the person"]
    CLI["drive2disk: connect, status, search, disconnect"]
    RC["rclone mount per folder, no cache"]
    HOME["~/drive/NAME"]
    CLI --> RC --> HOME
  end

  ADMIN -->|admin token| W
  DO -->|create and delete disks and users| CTL
  DO -->|run sync step| EXEC
  DO -->|change feed, once a minute| G
  EXEC -->|read files, token added by egress rule| G
  EXEC --> WORK
  EXEC -->|publish finished store| FD
  CLI -->|reader token once, then machine key| W
  RC -->|S3 keys of this machine| S3
  S3 --> FD
```

| Component | What it does | What it no longer does |
|---|---|---|
| Worker | Routes; checks the admin token against its own secret; serves `get.sh` and `drive2disk` | Pass an admin hash to the object |
| Durable Object | Rows, the commit rule, one sweep that deletes at Archil, the sync tick | Derive an alarm; track sessions, keys, lineages; hold pending credential rows |
| Exec VM | One `sync-step` script: list, copy, extract, publish; resumable | Separate listing, copy rounds, extract and mirror calls driven from the object |
| Reader | One Python file, run as the person | Root, guard, native client, keys, renewal, notices, rescue |
| `drive2disk/` | Extraction and search | (unchanged) |

### 2.3 Data model

Five tables and one settings row. Built once, with no migrations carried over.

```sql
CREATE TABLE folders (
  id          TEXT PRIMARY KEY,       -- 8 hex, minted by the service
  kind        TEXT NOT NULL,          -- 'drive' or 'space'
  title       TEXT NOT NULL,
  drive_id    TEXT,                   -- null for a space
  disk_name   TEXT NOT NULL,          -- dsf-<instance tag>-<id>, written before the create
  disk_asked  INTEGER NOT NULL,       -- when the create was last sent
  disk_id     TEXT,                   -- null until Archil has answered
  removing    INTEGER NOT NULL DEFAULT 0,
  dirty       INTEGER NOT NULL DEFAULT 1,   -- bumped when the feed touches the folder
  done        INTEGER NOT NULL DEFAULT 0,   -- the value of dirty the last complete sync started from
  gate        TEXT,                   -- JSON: the Drive IDs this folder holds, from its last listing
  lease_until INTEGER NOT NULL DEFAULT 0,   -- a running sync job renews this
  in_sync_at  TEXT, last_error TEXT, summary TEXT
);
CREATE TABLE tokens (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, hash TEXT UNIQUE NOT NULL,
  machine_days INTEGER NOT NULL DEFAULT 7, ends_at TEXT, revoked_at TEXT, created_at TEXT NOT NULL
);
CREATE TABLE grants (
  token_id TEXT NOT NULL, folder_id TEXT NOT NULL, can_write INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (token_id, folder_id)
);
CREATE TABLE machines (
  token_id TEXT NOT NULL, id TEXT NOT NULL,      -- id: 16 hex, minted by the machine before it asks
  key_hash TEXT NOT NULL,                        -- sha256 of the machine's status key
  gen INTEGER NOT NULL DEFAULT 0,                -- which connect's credentials are current
  label TEXT, connected_at INTEGER, expires_at INTEGER, seen_at INTEGER,
  ended TEXT,                                    -- null, or why: 'admin', 'limit', 'released'. Final.
  PRIMARY KEY (token_id, id)
);
CREATE TABLE creds (
  id INTEGER PRIMARY KEY,
  token_id TEXT NOT NULL, machine_id TEXT NOT NULL, gen INTEGER NOT NULL,
  folder_id TEXT NOT NULL, disk_id TEXT NOT NULL,
  ident TEXT NOT NULL,                           -- Archil's identifier for the user (never the secret)
  can_write INTEGER NOT NULL
);
-- settings: instance tag, Google refresh token, grant epoch, change-feed cursor, 'disconnecting' flag
```

There is no session table, no session-name table, no key table, and no `ident`/`given`/`dead` state on credentials.
A row in `creds` exists only for a credential that Archil has confirmed.

**The one predicate.** `valid(cred)` is synchronous and reads only SQLite. A credential may exist if and only if:

- its token exists, is not revoked and has not ended;
- its machine exists, is not ended, has `gen` equal to the credential's, and `now < expires_at`;
- its folder exists, is not `removing`, and still has the credential's `disk_id`;
- a grant row joins the token and the folder;
- if `can_write`: the folder is a space and the grant says `can_write`.

Status answers, connect replies and the sweep all use this one function.

### 2.4 The three service rules

1. **Decide at the reply.** A connect awaits Archil, then runs one synchronous block: read the rows again, keep the
   credentials for which `valid()` holds, write their rows, and return them. There is no `await` between the check
   and the reply. The Durable Object's output gate holds the reply until those rows are durable.
2. **Mutations change rows; one sweep deletes.** Revoke, End, remove, unshare and disconnect each change rows in one
   synchronous block and then call `sweep()`. The sweep deletes at Archil every credential row that fails
   `valid()`, and removes the row on a 200 or a 404. Then it deletes the disk of each `removing` folder that has no
   credential rows left, and then the folder row. A failed delete leaves its row. The sweep is single-flight with a
   "run again" flag (the 20 useful lines of today's `Reconciler`).
3. **The alarm always exists.** The alarm handler's first statement sets the next alarm 60 s ahead. The constructor
   sets one if none is set. Each tick runs `sweep()`, then the sync tick. Nothing else touches the alarm, and no
   code path has to remember to wake the object.

**Why a credential row can be written after its create.** A credential is dangerous only when someone holds its
secret. The secret exists in Archil's answer, then in the object's memory, then in the reply. Rule 1 puts the row
and the reply in one commit. If the answer is lost, or the object restarts, or the connect is refused at the
commit, nobody ever held the secret. Such a credential is deleted at once where its identifier is known (it is
written as a row with `gen = -1`, which fails `valid()`, so the sweep retries it), and otherwise it expires at
Archil. Today's invariant "nothing at Archil without a row" becomes "nothing at Archil with a holder without a row,
and nothing at Archil without an expiry".

**Why a disk row is still written before its create.** A disk has no expiry and holds data. The row carries the
name before the create is sent. Archil's disk create is idempotent by name (measured, pass 4), so a lost answer is
adopted by creating again. A `removing` folder's disk is deleted no sooner than 60 s after `disk_asked`, and by
creating it again first when `disk_id` is still null, so a create that lands late is still found. Disk names carry
the instance tag, so no cleanup ever claims another instance's disks.

### 2.5 Service flows

**Add a Drive folder.** Insert the row (`disk_name` set, `dirty = 1`), create the disk, start the first sync.
The page shows syncing, then ready. Adding a space is the same without the sync.

**Sync (every minute).** As today in substance, with three simplifications.
1. Read the change feed once. For each Drive folder, bump `dirty` if a change touches its `gate`. For a folder
   whose job is running, bump `dirty` on **any** change in the feed. This replaces the per-folder buffer and its
   overflow case; it costs an occasional extra sync.
2. Save the new cursor after the marks, in the same synchronous block (as today: the cursor never goes back, and a
   seen change is never dropped).
3. For each folder with `dirty > done` and no live lease, run the job: call the exec VM with one `sync-step`
   script until it answers `done`. The script lists the folder, copies with rclone into the work disk's store,
   extracts text, and publishes the finished store to the folder's disk with `rsync`. Each call is bounded and
   resumable. When it is done, set `done` to the value `dirty` had when the job started, and set `in_sync_at`.

The work disk and the publish step are kept: readers see only complete stores. The per-minute freshness files on
each disk (`service.json`, `INDEX.json`, `INDEX.md`) are dropped; freshness comes from the status answer.

**Connect.** `POST /m/connect`, the token in the `x-drive2disk-token` header.

```mermaid
sequenceDiagram
  participant M as Machine
  participant S as Service
  participant A as Archil
  M->>M: mint machine id and key if none, save them
  M->>S: connect: token, machine id, key hash, label
  S->>S: token active? machine row not ended, key matches?
  loop each granted folder with a disk
    S->>A: create S3 user: read-only unless granted, expiresAt
    A-->>S: identifier and keys
  end
  S->>S: commit, no await: re-check rows, bump gen, write cred rows, end machines past 25
  S-->>M: folders with keys, expires_at
  S->>A: sweep: delete the old gen's users and any refused ones
  M->>M: unmount old mounts, mount new ones, write state
```

Details:
- The machine mints its id and key **before** it asks, and keeps the id for good. A lost answer is repaired by the
  next run, which is simply another connect for the same machine.
- A known machine id must present the same key hash. Otherwise the answer is 409 and the reader mints a new id.
- An ended machine id stays ended. The reader is told so, mints a new id and connects again (End is not a ban, as
  `SPEC.md` 4.1 says).
- `gen` is bumped at the commit, not before. A connect that fails changes nothing, so the machine's current mounts
  keep working. Two connects for one machine at once: the later commit wins, and the earlier one's credentials
  fail `valid()` and are swept.
- `expires_at = min(now + machine_days, token end)`. Archil's `expiresAt` is set 2 minutes later, so the service's
  rows, not Archil's clock, decide what status says.
- Machines past the newest 25 of a token are ended in the same commit (`ended = 'limit'`). Only committed connects
  count.

**Status.** `GET /m/status`, the machine's key in `x-drive2disk-key`. One answer carries all three levels:

```json
{ "token":   { "name": "…", "state": "active | revoked | ended", "ends_at": null },
  "machine": { "state": "live | expired | ended", "reason": null, "expires_at": "…" },
  "folders": [ { "id": "…", "title": "…", "kind": "drive", "held": true, "writable": false,
                 "sync": "ready | syncing | error", "in_sync_at": "…" } ],
  "removed": [ "titles of folders this machine was given and the token no longer has" ] }
```

`held` is `valid()` over this machine's rows. "ended" is said only for an ended machine, always with a reason. A
live machine that holds nothing is live.

**Take back.** Each is one synchronous change of rows, then `sweep()`, then the answer (with how many deletes are
still pending).

| Action | Row change | Effect |
|---|---|---|
| End a machine | `machines.ended = 'admin'` | Its credentials fail `valid()` and are deleted |
| Revoke a token | `tokens.revoked_at` | Every credential of the token is deleted; connect is refused for good |
| Change a token's folders or write access | `grants` | Credentials that no longer match are deleted |
| Remove a folder, delete a space | `folders.removing = 1` (a space needs its name typed, checked here) | Credentials deleted, then the disk, then the row and its grants |
| Disconnect Google | `disconnecting` set; every Drive folder `removing`; cursor cleared; epoch bumped | As a removal for each; the grant is revoked at Google first; spaces and their tokens stay |

**Expiry.** The service does nothing at the moment a machine expires. Archil refuses the credentials. Status says
"expired". The tick deletes expired credential rows (and their users, if Archil still lists them) and drops machine
rows a week after they expired.

**Replace the admin token.** `wrangler secret put`, as today. The Worker compares against its own secret, so the
old token stops as the new Worker version rolls out (measured today: 7 to 11 s). No reader access depends on it.

### 2.6 The machine side

One file, `drive2disk`, run as the person. `get.sh` checks for `python3`, `curl`, `rclone` and `fusermount3`,
installs what is missing with one fixed `sudo apt-get install` (or prints that line), and starts the program.

State, all in `~/.local/state/drive2disk/` (0700):

| File | Content | Can it go stale? |
|---|---|---|
| `machine.json` | Service address, machine id, status key | No: fixed for the machine's life |
| `rclone.conf` (0600) | This connect's S3 keys | Replaced whole at each connect |
| `mounts.json` | Folder id, title, mount path, `expires_at` | Only read together with a status answer and the kernel's mount table |

**`connect` (the pasted command).**
1. Read or create `machine.json`. Ask the service. On a coded refusal, print the reason and what to do; nothing
   local has changed.
2. Unmount this program's old mounts, found from the kernel's mount table under `~/drive`, and end their rclone
   processes (recorded pids, checked by start time).
3. Write `rclone.conf`. For each folder, start `rclone mount` in its own session at `~/drive/<name>`:
   `--vfs-cache-mode off --dir-cache-time 10s --no-checksum`, plus `--read-only` unless writable. List it once to
   confirm.
4. Write `mounts.json` from what is actually mounted, write a static `~/drive/README.md`, install the program on
   the person's `PATH`.
5. If a mount fails, undo this run's mounts and say so. The token is never written to disk.

**`status`.** Ask the service first. Then, for each folder in the answer, check the mount table and list the
folder (with a time limit). Print one line per folder from both facts. If the service cannot be reached, say "not
checked" with the reason and report only what was just read. A 5xx, a proxy's 403 or an HTML page is "not
checked", never "ended". Exit codes as in `SPEC.md` 5.4. Within the last day before expiry, status and search say
so and name the fix (run the command again).

**`search`.** Ask the service first, as status does. For a Drive folder, run the store's own `drive2disk.py` (the
disk is written only by the service, and the script now runs as the person). For a space, a plain text search:
regular files only, `O_NOFOLLOW`, at most 5 MB each. A folder that is not held or not readable is skipped, with a
line saying so. The freshness line uses `in_sync_at` from the status answer.

**`disconnect`.** Unmount everything, tell the service (`POST /m/release`, by key: the machine row ends as
`released`), delete the state.

Nothing runs between commands. There is no notice file, no lock and no background process.

### 2.7 Options that are the owner's call

**Writable spaces: W1 (recommended) or W2.**

| | W1: no write cache, no guard | W2: write cache and a watcher |
|---|---|---|
| A save after access ends | Refused at once with an I/O error; `drive2disk status` says why | Accepted locally; the watcher replaces the space with a notice within about 15 s |
| Silent loss | None: success means the file is in the space | Possible in the window; the notice says "may not have reached the space" |
| What works in a space | Create, overwrite, rename, delete. No append, no edit in place, no file open for read and write | Everything |
| Machine-side cost | Nothing | About 150 lines, run as the person, only when a writable space is mounted; rescue of unsent files; a liveness line in status |
| Service | Same | Same |

W2 is much smaller than today's guard, because it runs as the person, watches one kind of mount, and has no
renewal duties. It can be added later without changing anything else.

**Machine life.** `machine_days` is per token. 7 is proposed. 3 keeps today's exposure for a lost machine at the
price of a rerun every 3 days.

**A modest alternative (not recommended): trim in place.** Keep sessions, keys and the guard; drop the native
route, admin sessions and the spike routes; write credential rows after the create. This removes perhaps 1,500
lines and none of the three hard parts. Root in the person's home, the guard's liveness and the lineage rules
would all remain, and those are where passes 5 to 10 found their bugs.

---

## 3. What it gives up, against `SPEC.md`

| `SPEC.md` | Today | Proposed | Cost |
|---|---|---|---|
| 2.2 | Pasted as root | Pasted as the person; `sudo` only to install packages | None. A machine with no `sudo` and no rclone cannot connect (today the same holds for FUSE) |
| 2.3 | Credentials root-only; a renewal key; a view key | Credentials are the person's (0600); one status key that can only ask and release | The person can read their own S3 keys. They can already read every file those keys open. Nothing on the machine can extend access |
| 2.4 | A rerun replaces the previous session | Same, by machine id and `gen` | None |
| 3.1 | 3-day session | `machine_days`, default 7 | A lost machine keeps access 7 days, not 3, unless Ended. Set 3 to keep today's bound |
| 3.2 | Renew by key for 30 days | **Dropped.** Run the command again | The person must keep the command (they must today, after End or 30 days). A copied store can no longer renew for 30 days: a security gain |
| 3.3 | Self-renewal; `RENEW-SOON.txt` | **Dropped.** Status and search warn in the last day | An unattended machine stops after `machine_days`. For long-lived unattended machines, issue a token with a longer `machine_days`, or rerun from a scheduler that holds the command |
| 3.4 | Writable spaces cut 10 min before the end | **Dropped (W1).** Nothing unsent exists | A save at the moment of expiry fails with an I/O error |
| 3.5 | The page lists every renewable machine | The page lists every machine that is live or expired within the last week | None: an expired machine can do nothing |
| 3.6 | A copied key is detected | **Dropped.** There is no key that renews | A cloned disk keeps the credentials until they expire or the machine is Ended, as today within one session. It is not detected. It also cannot renew |
| 4.4 | Reads stop within about a minute; writes within about 1 s (native) | Reads: about 15 to 30 s (measured for S3 keys: 13.5 to 21 s, plus a 10 s directory cache). Writes: when Archil refuses the S3 key *(assumption: the same lag as reads; probe P1)* | Writes stop in tens of seconds, not one. In that window a save really is saved, and after it a save really fails |
| 4.5 | The guard replaces a space with a notice; rescue to `~/drive-unsaved` | **Dropped (W1).** The mount stays and answers with errors | A person sees "Input/output error", not a notice. They must run `drive2disk status` to learn why. The README says so |
| 4.6 | The guard cuts only on a lasting answer | Not needed: nothing cuts | None |
| 4.8 | Replacing the admin token ends the sessions it made | **Changed.** The admin token makes no sessions | The admin mounts with a reader token of their own |
| 5.5 | `ACCESS-ENDED.txt` | **Dropped** | As 4.5 |
| 5.6 | The notice says saves "may not" have arrived | Not needed (W1): success means saved | None; the statement is stronger |
| 5.7 | A refused renewal says why | A refused connect says why | None |
| 5.8 | Root's and the person's status agree | One status | None |
| 6.4 | Freshness in every store, written each minute | Freshness from the service at search time; with no service, "last complete sync …, not checked now" | An agent that reads the mount without the CLI sees the last sync time, not a per-minute check |
| Failure: guard killed | Status restarts it | Not applicable | None |
| Not in `SPEC.md` | Native client where it works | **Dropped** | Slower listings and reads on machines that could use the native client. Cloud agent containers already use rclone |
| Not in `SPEC.md` | Append and in-place edits in a space | **Dropped (W1)** | The largest user-facing cost. Tools that append (`>>`, logs), databases and git do not work inside a space. They fail at once and visibly |

Unchanged: 1.1 to 1.6, 2.1, 2.5, 2.6, 4.1 to 4.3, 4.7, 4.9, 5.1 to 5.4, 5.9, 6.1 to 6.3.

---

## 4. What it keeps: the hard-won rules

| Rule (from `results/tear.md`) | How the new design satisfies it |
|---|---|
| **One predicate, checked at the reply, no await between check and reply** (pass 1) | `valid()`, section 2.3. Same rule, over five tables with no lifecycle columns |
| **Mutations only change rows; one place deletes** (pass 1) | `sweep()`, rule 2. One function, not two reconcilers plus a wake source each |
| **A wake-up must not depend on a code path remembering it** (passes 2, 3) | The alarm always exists. `wake.ts` is not needed |
| **Rows say what should exist, before it exists** (pass 1) | Kept for disks. For credentials: the row is committed with the reply, and Archil's expiry covers the rest |
| **Never assume Archil reads its own writes** (pass 4) | Nothing reads a list to decide. Disks are adopted by creating again. Deletes treat 404 as done. No decision depends on a deleted user being unlisted |
| **A late-landing create must still be found** (pass 4, finding C) | `disk_asked` plus 60 s before a disk delete; every Archil call has a 30 s limit |
| **Every name has one definition; cleanup claims only what is provably this instance's** (passes 2, 3) | Two names remain (disk, user nickname), both with the instance tag, both in one small module with a round-trip test |
| **Past-due work retries at a fixed pace, never in a tight loop** (pass 3) | The minute tick is the retry |
| **Ended is final; an ended machine never becomes justified again** (passes 6, 8, step 1) | `machines.ended` is set once and never cleared. A new connect uses a new id |
| **The limit ends a machine once, at the commit that hands out a newer one; connects in progress do not count** (pass 6, 7b) | Same, in the commit block |
| **The machine names itself before it asks** (pass 8) | The machine id is minted and saved before the first request, and reused for good. No session names, tombstone table or `replaces` list |
| **A machine is one thing to the admin** (pass 9) | A machine is one row. End acts on the row |
| **"Ended" only for an ended machine, with a reason; three levels of truth kept apart** (pass 10) | The status answer has `token`, `machine` and `folders` as separate fields |
| **Say nothing from a stale local source; ask the service first** (pass 10) | The machine stores no facts about access. Status and search are computed from the service's answer and a read made now |
| **Only a lasting, coded answer means access ended** (pass 5, finding 4; pass 6, 7a) | Kept in status: anything else is "not checked" |
| **Root must not act in a tree the person controls, nor trust their environment or process names** (passes 6 to 8) | There is no root process |
| **A refusal must reach the person** (pass 5) | No write cache (W1): the refusal is the save's own error |
| **Do not upload stale cached work over newer saves** (pass 5, finding 5) | No cache |
| **Find mounts from the kernel's mount table, not from `stat` or a state file** (`results/access.md`) | Kept in `connect` and `status` |
| **A failed run leaves the state true** (pass 8, finding 3) | `mounts.json` is written last, from the mount table; a failed connect changes nothing at the service |
| **Drive folders are read-only for everyone; a space delete needs its name, checked in one place** (pass 5) | In `valid()` and in the remove function |
| **Change feed: marks never go back; a seen change is never dropped; a consent open across a disconnect is refused** (passes 1, 3) | Kept as they are: cursor saved after the marks, `dirty`/`done`, the grant epoch |
| **Words promise only what was measured** (pass 10) | W1 lets the product say something stronger and simpler: a save that succeeded is in the space |
| **Check a write's own exit status; run the mount path before deploy** (passes 5, 6) | Test practice, kept: `pyflakes` and one real connect in the deploy script |
| **Environment facts** | The token travels in `x-drive2disk-token` (a proxy strips `Authorization`); a custom user agent (Cloudflare rejects Python's); `--no-checksum`; `--ca-cert` for old rclone |

---

## 5. Size estimate

Today's numbers are from `wc -l`. Proposed numbers are estimates.

| Component | Today | Proposed | Note |
|---|---|---|---|
| Access (`access.ts`, `reconcile.ts`, `wake.ts`, `names.ts`) | 1,089 | about 350 | Tokens, machines, connect, status, `valid()`, `sweep()` |
| Folders and sync (`folders.ts`) | 745 | about 450 | No buffer, no freshness files, one exec script |
| Routes and object (`index.ts`) | 1,443 | about 200 | Spike routes removed |
| Pages (`access-page.ts`, `folders-page.ts`) | 314 | about 300 | Machines list simpler |
| Other service files (exec client, Archil API, OAuth, and spike helpers) | 788 | about 250 | `bench`, `port`, `source`, `app` removed |
| **Service total** | **4,379** | **about 1,550** | |
| Reader (`connect.py`, `drive2disk-cli.py`, `get.sh`) | 2,033 | about 450 | About 600 with W2 |
| VM scripts (`vm/rc.sh`, `drive2disk/archil/`) | 598 | about 400 | Test hooks removed; one `sync-step` |
| **Service, reader and VM** | **7,010** | **about 2,400** | |
| Extraction and search (`drive2disk/`: engine 2,177, handlers 4,057) | 6,234 | 6,234 | Unchanged |
| Tear models (`test/tear/`) | 1,461 | about 750 | Section 6 |
| Reader local checks (`reader-cut.py`, `lint-reader.py`) | 1,167 | about 250 | |
| Journey audit (`test/e2e/`) | 826 | about 650 | Fewer rules; same moments |
| Deployed races (`deployed-races.mjs`) | 761 | about 400 | |
| Runbooks (`RUNBOOKS.md`) | 449 | about 250 | Fewer kinds of secret, no key or guard incidents |

---

## 6. Verification

**Carries over, smaller.**
- `access.tear.ts` (real code, a fake Archil that lags, loses answers and lands creates late). The approach is the
  main reason the current design is trustworthy, and it should be written first. Checks that carry over as they
  are: `credential-granted`, `write-only-if-granted`, `token-lists-live-folders`, `drive-disks-read-only`,
  `drive-folders-read-only`, `no-removed-folder-in-reply`, `credential-folder-live`, `removals-finish`,
  `nothing-pending-at-quiet`, `no-access-after-revoke`, `no-connect-after-revoke-replied`,
  `admin-ended-session-ends`, `ended-is-final`, `session-limit`, `replaced-session-ends` (now: an older `gen`
  holds nothing), `expired-session-holds-nothing`, `status-matches-credentials`, `live-folder-has-disk`,
  `archil-mode-matches-row`, `pending-disk-adopted`, `disconnect-keeps-spaces`, `space-needs-its-name`, and the
  restart action.
- Two checks change meaning. `ledger-before-resource` holds for disks only. `every-credential-handed-out` becomes:
  every secret in a reply has a row committed with that reply, and every user at Archil without a row has an
  expiry and was never in a reply.
- `sync.tear.ts`: unchanged (`idle-folder-has-every-seen-change`, `marks-never-go-back`), plus the new "any change
  during a job marks it dirty" rule.
- `reader.tear.ts`: the same idea (the real reader against a stand-in service and stand-in mounts that can
  disagree). Rules kept: `status-ended-true`, `status-usable-true`, `status-removed-true`,
  `status-folder-ended-true`, `status-exit-true`. Actions: End, revoke, delete a space, Archil catches up, paste
  the command, run status.
- **The journey audit carries over whole and is the acceptance test.** Same machines, same moments (connect, the
  shared save, search, End at +2/15/60/90 s, the command again, revoke, remove a folder, delete a space), same
  method (every shown line against ground truth; unchecked lines counted). Add the expiry moment on a short-life
  deploy, which today's audit does not cover.
- Deployed races: check, faults, revoke, remove, burst, restart, and End landing inside a connect.
- `access-e2e.mjs` and `drive2disk/tests`: unchanged.

**Becomes unnecessary.**
- Model checks: `one-live-session-per-lineage`, `machine-keeps-a-key`, `stale-key-ends-lineage`,
  `keys-speak-for-their-session-only` (one line remains: a key speaks for its machine), `replaced-machine-ends`,
  `admin-sees-every-renewable-machine`, `session-named-by-machine`, `every-session-has-a-holder`, `row-has-user`,
  `alarm-follows-rows`, `no-access-after-admin-token-replaced`, `no-connect-after-rotation-replied`; the ops
  `keyrelease` and reconnect.
- `reader.tear.ts`: `guard-cuts`, `cut-is-lasting`, `notice-not-stale`; the guard-check and reconnect actions.
- `reader-cut.py`: about 40 of its 47 cases (cut, rescue, guard lock and liveness, keys, reconnect, expiry cut,
  self-renewal, sudo identity, planted `.pth`, the store's ACL, the store lock, look-alike processes). What stays:
  names and reserved names, status cases and exit codes, non-lasting answers, a rerun replacing mounts, a failed
  run leaving nothing behind.
- `lint-reader.py`: all of it (no root). `pyflakes` at deploy stays.
- The deployed `names` race.

**New checks needed.** With W1: a save after End either reaches the space or returns an error, never neither
(today's G6, now a hard promise). A machine past its expiry is refused by Archil with no action by the service.

---

## 7. Migration

**Recommendation: rewrite the access layer and the reader from scratch, in a new directory and a new Worker with a
fresh Durable Object. Port the sync engine. Keep `drive2disk/` untouched.**

Why not carve the current code down step by step:
- The mechanisms to remove are the ones the current tests protect. Removing the guard, keys, lineages, root and the
  native route one at a time means keeping 47 reader checks and a dozen model invariants passing for mechanisms
  that are about to go.
- The session model is in every function of `access.ts`, in the schema's migrations and in every reader file.
  There is no small first cut.
- The record shows that fixes made inside this structure tended to bring their own class of bug back (pass 8:
  three of six defects were pass-7 fixes).

What makes a rewrite safe here:
- The requirements are written (`SPEC.md`), the rules are written (section 4), and the acceptance test exists (the
  journey audit).
- The riskiest domain logic is not rewritten: extraction, search, and the sync job's order of steps.
- The new access layer is small enough to model in full before it is deployed.

Order of work:
1. Run probes P1 to P3 (section 8). Decide W1 or W2 and `machine_days`.
2. Write the access model and its Tear test together, with the fake Archil taken from today's `fakes.ts`.
3. Write the reader and its local checks and model.
4. Port the sync: `folders.ts` without the buffer and freshness files; `sync-step` from `rc.sh`, `inventory.py`
   and `extract.sh`. Port `sync.tear.ts`.
5. Deploy beside the current service. Run the races and the journey audit.
6. Cut over: add the folders again on the new service (a resync from Drive), issue new tokens, then disconnect and
   delete the old one. Existing tokens and machines are not migrated *(assumption: there are no outside users whose
   commands must keep working; if there are, both services run side by side until their tokens end)*.

---

## 8. Risks and open questions

**Probes to run before building** (none could be run for this document: no network).

| # | Question | Why it matters |
|---|---|---|
| P1 | With `rclone mount --vfs-cache-mode off` on a writable Archil disk: does `close()` return an error once the S3 key is deleted? How long after End do saves still land? Which operations fail (append, rename over, large files)? | W1 rests on it. If a save can return success and be lost, use W2 |
| P2 | Does Archil enforce `expiresAt` on S3-type users over days, and are expired users removed from a disk's user list? | Expiry carries more weight here. `SPEC.md` lists a real 3-day expiry as not verified. If expired users stay listed, the tick deletes them |
| P3 | Does `rclone mount` work as a non-root user, with packages from `apt`, on Ubuntu 24.04 and in a cloud agent container? | The no-root decision rests on it. Fallback: run the same program as root, still with no guard and no second user to protect against |

**Risks.**
1. **Whole-file saves only (W1).** This may be wrong for how teams use spaces. The repository shows notes and
   result files being saved, not what else people expect to do.
2. **rclone everywhere is slower** than the native client where the native client worked. Search over a large
   folder reads the store through S3. The measured agent tasks ran in cloud sessions, where the route is rclone
   already *(assumption: that those runs used the rclone route, as `results/access.md` A4 implies)*.
3. **Dead mounts are less friendly than notices.** After End, `ls ~/drive/x` gives an error until the person runs
   `drive2disk status` or `disconnect`.
4. **A fixed life with no self-renewal** will surprise someone running an unattended machine.
5. **Orphan credentials are tolerated, not prevented.** After a lost create answer, an Archil user with no row
   exists until it expires. It has no holder. An optional hourly audit (by nickname and instance tag, deleting only
   users with no row seen in two consecutive passes) keeps the lists clean.
6. **A rewrite can lose a lesson that nobody wrote down.** Section 4 is the list to hold it against; the model and
   the journey audit are the net.
7. **Deleting a disk** is assumed to end its users, as today's removal relies on deleting users first *(assumption;
   the new design keeps the same order: users, then disk)*.

**Questions for the owner.**
1. W1 or W2 for writable spaces? (Recommended: W1 if P1 passes.)
2. `machine_days`: 7 by default, or 3 as today? Should the admin be able to set it per token?
3. Is dropping the admin's own mount command acceptable, given a reader token does the same job?
4. Is dropping the native client acceptable, or is its speed part of the pitch?
5. Are there tokens or machines in use that must survive the cut-over?
6. Is `ACCESS-ENDED`-style notification (a file that appears without the person asking) a requirement in itself?
   If so, W2's watcher is the place for it, and it should be asked for as a feature, not kept as a side effect.
