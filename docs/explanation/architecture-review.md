# drive2disk: architecture review

A reviewer's write-up of the code on `drivesearch-e2e` (same as `main`; branch names refer to the development
repository), written from reading the source. Nothing was run, deployed or called.

**Since this review (14 Dec 2026):** `src/index.ts` was split. The service is `src/service.ts`; the production entry
`src/index.ts` composes it with nothing; a test build `src/dev/index.ts` adds fault injection, demo seeding, QA sign-in
and the evaluation routes by injection. The spike's routes, harness, scheduler and OneDrive/Picker tests are deleted.
Section 6 and likely defect 7 describe the code before that. Every `file:line` reference on this page is to the code
before that split: use it to find the function, then search for it in the current tree.

`SPEC.md` is the behaviour contract; this document says how the code delivers it, where the complexity sits, and
what looks fragile. For a shorter description of the parts, see [How it works](how-it-works.md).

Path shorthand: `src/` is `app/worker/src/`, `reader/` is `app/worker/reader/`, `test/` is
`app/worker/test/`, `ds/` is `drive2disk/`. Claims marked *(inferred)* are my reasoning, not something the code
or a write-up states.

What I read in full: `SPEC.md`, `src/access.ts`, `folders.ts`, `reconcile.ts`, `wake.ts`, `names.ts`,
`archil-api.ts`, both reader programs and `get.sh`, `RUNBOOKS.md` ("Things to know"), `ds/AGENT.md`,
`ds/archil/extract.sh`. Read in part: `src/index.ts` (constructor, alarm, OAuth, access routes, the Worker entry; the
development routes only skimmed), `ds/drive2disk.py` and `ds/core/index.py`, `results/tear.md` (summary table,
passes 9 and 10 closely, 5 to 8 skimmed), `results/journey.md`, `results/access.md`, the test files' headers and
check names. Not read: the individual format handlers, `ds/sources/gdrive.py`, the test bodies.

---

## 1. Summary and components

drive2disk is one Cloudflare Worker in front of one Durable Object (DO). The DO's SQLite holds the whole truth:
folders, tokens, sessions and a ledger of every Archil credential. A one-minute alarm reads Google Drive's change
feed; for each changed folder the DO runs rclone, text extraction and a copy step in Archil exec VMs, landing the
result on a per-folder Archil disk. Readers never talk to Google. A reader token is traded at the DO for per-machine
Archil credentials on exactly the granted disks, which the machine mounts (Archil's client, or rclone over Archil's
S3 API). Taking access back is always a row change followed by a reconciler deleting Archil users or disks; a root
guard on each machine asks the DO every 15 s and removes writable spaces the machine has lost. Search runs on the
machine against text the sync already extracted.

```mermaid
flowchart LR
  subgraph CF[Cloudflare]
    W[Worker entry<br/>serves /get and the reader programs,<br/>stamps the admin-token hash]
    DO[Durable Object<br/>Access · Folders · Reconcilers · Wake]
    SQL[(SQLite<br/>folders, tokens, sessions,<br/>credential ledger, Google grant)]
    W --> DO --- SQL
  end
  Admin[Admin page<br/>static HTML + admin token] -->|/admin/api/*| W
  G[Google Drive<br/>drive.readonly grant] -->|change feed, 1/min| DO
  subgraph AR[Archil]
    CTL[Control API<br/>disks, disk users, exec]
    VM[Exec VMs<br/>inventory, rclone, extract, rsync]
    MAIN[(Main disk<br/>one store per folder + tools)]
    FD[(Per-folder disks<br/>readers' copies)]
    SP[(Space disks<br/>writable)]
    S3[S3 endpoint]
    VM --- MAIN
    VM -->|rsync| FD
  end
  DO -->|create/delete users and disks, start execs| CTL
  DO -->|service.json, INDEX, pyz| S3
  G -->|files, exports| VM
  subgraph M[Reader machine, Linux]
    RD[connect.py, run as root<br/>by the pasted command]
    GU[guard, root, every 15 s]
    CLI[drive2disk search / status]
    MNT[mounts in root's store,<br/>links in ~/drive]
  end
  RD -->|/r/connect, token or keys| W
  GU -->|/r/status, session key| W
  FD -. native client or rclone/S3 .-> MNT
  SP -. native client or rclone/S3 .-> MNT
  CLI --- MNT
```

Notes on the picture:

- There is one DO instance for everything (`idFromName("spike")`, `src/index.ts:1393`). The system is single-tenant:
  one Google account, one admin token.
- A Drive folder exists twice at Archil: as a store on the main disk, where the sync works, and as a finished copy on
  its own disk, which is all a reader can mount (`src/folders.ts:523-526, 638-644`). A space has only its own disk.
- The Worker entry is thin. Its one security job is to hash the admin secret from the request's own env and pass it
  in a header the client cannot set (`src/index.ts:1438-1441`), because a running DO keeps an old secret for minutes
  after a rotation (`src/access.ts:207-215`).

---

## 2. Data model

All tables live in the DO's SQLite. Schema changes are done by `ALTER TABLE` in the constructors
(`src/access.ts:121-194`, `src/folders.ts:108-137`).

| Table | A row means | Source of truth for |
|---|---|---|
| `ds_folders` | One Drive folder or one space (`kind`). Carries sync state (`state`, `phase`, `dirty_seq`/`done_seq`, `gate`, `lease_until`, `inflight`, `next_try`, `wanted`), freshness times, `removing`, and the disk: `disk_name` (written before the create), `disk_name_at`, `disk_id` | The Archil disk of that folder or space, and its store directory on the main disk. `removing = 1` means "must not exist"; the row goes last |
| `ac_tokens` | One reader token: `hash` (SHA-256 only), `folders` and `write` (JSON lists of folder keys), `ends_at`, `revoked_at`, `purge` (set by disconnect) | Which folders a token grants, and whether it is usable |
| `ac_session_names` | One session name, kept for good: `token_id`, `session`, `ended` + `end_reason`, `issued_at`, `expires_at`, `given_at` (handed out), `key_hash`/`view_hash` (the machine's two keys), `admin_hash`, `lineage`, `label`, `seen_at` | Whether a session is live, expired or ended, which keys speak for it, and which machine (lineage) it belongs to |
| `ac_creds` | One Archil disk user, the ledger: `token_id`, `session`, `folder_key`, `disk`, `type` (`token` or `s3`), `nickname` (chosen before the create), `ident` (`''` while being created), `mode` (`ro`/`rw`), `given` (hand-out order, 0 until handed out), `dead`, `admin_hash` | Every Archil user this service made. A user with no row is a leak; a row that fails `justified()` is a user to delete |
| `d_oauth` | The Google refresh token (`src/index.ts:89`) | The Google grant |
| `d_state` | One open consent (state, pending folder link, origin), pruned after an hour (`src/index.ts:141-143`) | Nothing external |
| `d_kv` | Small singletons: `ac:adminHash`, `ac:adminRetired`, `ac:auditAt`, `ac:disconnecting`, `ac:grantEpoch`; `ds:pageToken` (change-feed cursor), `ds:ticks`, `ds:buf:<key>`, `ds:instance`; `pyz:rel` | Admin-token rotation state, the feed cursor, "a disconnect is under way" |

Two more facts hold state outside SQLite, in the DO's memory: `Access.inflight` (rows whose create is being awaited)
and `Access.connecting` (sessions whose connect is running) (`src/access.ts:103-107`). They are lost on restart by
design: a row whose connect is gone is then unjustified and cleaned up.

Leftovers from the spike in the same database: `d_tree`, `d_inflight`, `d_sync_files`, and the harness's `files`
(`src/index.ts:83-87`). The product does not use them.

On the machine (root's store, `/var/lib/drive2disk/<uid>-<hash>/`, `reader/drive2disk-cli.py:93-102`):
`state.json` (what is mounted, the session in use, `expires_at`, cut reasons), `sessions-held.json` (every session
the machine named and has not been told ended, with both keys), `view-key` (the person's), `rclone.conf` (S3 keys,
rclone route only), `guard.lock`, `guard.status`, `store.lock`, caches and logs.

---

## 3. Main flows

### 3.1 Add a folder, first sync

1. Admin page posts the link to `/admin/api/folders` (`src/index.ts:851-857`). With no Google grant the answer is a
   consent URL that carries the link; the OAuth callback stores the grant and adds the folder
   (`src/index.ts:148-186`).
2. `Folders.add` (`src/folders.ts:170-198`): parse the link, fetch the folder's name, make sure the change-feed
   cursor exists before the first listing (`:184`), then, in one synchronous block after the awaits, re-check and
   insert the row as `queued` (`:188-193`), start the job (`kick`, `:436`) and sync the alarm.
3. `Folders.job` (`src/folders.ts:444-551`), four kinds of exec against the main disk:
   - **List** (`:462-472`): `inventory.py` lists the folder through the Drive API, writes `drive.json`, and returns
     every file and folder ID. Those IDs become the row's `gate`.
   - **Copy** (`:484-513`): rclone in rounds of 120 s, at most 10 per job; a bigger folder carries on next tick.
   - **Extract** (`:516-521`, `:553-571`, `ds/archil/extract.sh`): unpack the OCR toolchain from the disk, run
     `drive2disk.pyz extract` with a 200 s budget, up to 6 execs; files not reached stay `pending`.
   - **Publish** (`:523-526`, `:638-644`): create the folder's own disk if needed (`folderDisk`, `:608-635`) and
     `rsync --delete` the finished store onto it.
4. The row becomes `ready` with `mirrored_at` set (`:535`); `service.json` and the index are written over S3
   (`:665-708`).

No Google credential enters a VM. The exec's egress policy adds the access token for Google's hosts
(`src/folders.ts:456`, `:560`); rclone's config holds a dummy token (`:487-488`).

### 3.2 Ongoing sync

1. The alarm fires (`src/index.ts:360-383`): credentials reconcile first and on its own, then `folders.tick()`, then
   the folder reconciler, then the hourly audit.
2. `tickOnce` (`src/folders.ts:322-387`) reads the account-wide change feed once (`fetchChanges`, `:730-744`) and,
   in one synchronous block, matches each change against every folder's gate and bumps `dirty_seq` for folders it
   touches (`:340-357`). The cursor is saved after the marks, and only if nobody moved it (`:359`).
3. A job that has started but not yet set its new gate cannot be matched against the old one, so the tick buffers
   the changes (`ds:buf:<key>`, `:343-347`) and the job matches them once its listing is done (`:473-479`).
4. A folder with `dirty_seq > done_seq` and no running job is kicked (`:370`); an idle, clean folder gets
   `verified_at` (`:372`), which readers see as "in sync with Drive as of".
5. A job ends with `done_seq = seq` it started from (`:535`), so a change that arrived mid-job leaves the folder
   dirty and it runs again. Failures back off, doubling to 30 min (`:545`).

### 3.3 Create a token

`/admin/api/tokens` (`src/index.ts:862`) calls `Access.createToken` (`src/access.ts:786-811`): a random `dsr_` token,
only its hash stored; folders filtered to live ones and write filtered to spaces, with no await between that check
and the insert (`:790-798`); the admin hash is re-checked next to the insert so a request that straddles an admin
rotation grants nothing (`:807`). The answer holds the token once, inside the one command (`:813`).

### 3.4 Connect

On the machine:

1. `get.sh` re-runs itself under sudo passing only the token, fetches `connect.py` and `drive2disk-cli.py`, and
   runs Python isolated (`reader/get.sh`; served at `src/index.ts:1400-1402`).
2. `connect.py main` (`reader/connect.py:395-427`) asks `/r/status`, takes the store lock, then `run` (`:610`):
   install root's copies of both programs, stop the guard, tear down earlier mounts (`:624`), write a state that
   names nothing (`:628`), give back sessions of other tokens (`:633`).
3. Route order (`:642-644`): the Archil client first, except that a non-root person with a writable space gets
   rclone first, because the client keeps file owners and only root could save.
4. `connect_as` (`:528-596`): mint a session name and two keys locally, **record them in `sessions-held.json` before
   the request leaves** (`:541-543`), then post name, key hashes, and the list of this token's other held sessions
   as `replaces` (`:544-548`).

In the DO, `Access.connect` (`src/access.ts:441-485`) and `connectSession` (`:487-576`):

5. Insert the session name with its key hashes, lineage and life; a name used before is refused (`:471-473`).
6. For each granted folder: get the disk, insert the `ac_creds` row with `ident = ''` (`:496`), drop it at once if
   it is not justified (`:498`), sync the alarm (`:500`), then create the Archil user with `readOnly` from the row's
   mode and `expiresAt` set (`:504`).
7. **The commit** (`:521-563`), with no await to the return: re-check the token, keep only rows that were created
   here and pass `justified()` (`:526`), refuse if the session was ended or expired meanwhile, mark `given` and
   `given_at`, end the renewed session, end every live session of the `replaces` lineages (`:558`), end sessions
   past 25 (`:562`). Anything not handed out is marked dead and left to the reconciler.
8. The reply carries a mount token or S3 keys per folder (`:566-575`).

Back on the machine: mount each folder in root's store (`reader/connect.py:247-276` native, `:291-331` rclone),
write the person's view key (`:699`), write the state (`:705-707`), start the guard **before** linking writable
spaces into `~/drive` (`:710-720`), write the README.

### 3.5 Renew by key

`sudo drive2disk reconnect` (`reader/drive2disk-cli.py:1168-1179`) runs root's copy of `connect.py` with no token.
It asks `/r/status` for every held key to find the live one (`reader/connect.py:365-392`), then presents up to four
keys, live one first (`:537-539`).

`Access.renewer` (`src/access.ts:291-334`) picks the first key whose session was handed out, is not ended, is inside
the 30-day window and whose token is still fine. The connect then proceeds as that token and continues the lineage
(`:472`); the renewed session ends in the same commit (`:554`), so a key works once. If every presented key belongs
to an ended session, a copy has been used: every live session of those lineages is ended as `stale-key` (`:327-331`).

The guard renews by itself in the last 12 h only on machines with no writable space, at most hourly
(`reader/drive2disk-cli.py:1040-1045`, `:1048-1073`).

### 3.6 Taking access back

All four are a synchronous row change, then a reconcile.

| Action | Row change | Then |
|---|---|---|
| **End** a machine | `endSession` marks every live session of the name's lineage ended, reason `admin` (`src/access.ts:602-614`, `:639-663`) | awaits `reconcileCreds` |
| **Revoke** a token | `revoked_at` set (`src/access.ts:816-824`) | awaits `reconcileCreds` |
| **Remove folder** | `removing = 1` (`src/folders.ts:239-249`); the key is dropped from every token (`src/access.ts:761-767`) | both reconcilers |
| **Delete space** | the same, after the typed name is checked twice (`src/access.ts:837`, `src/folders.ts:243`) | both reconcilers |

`reconcileCreds` (`src/access.ts:702-728`) deletes the Archil user of every row that fails `justified()`, then the
row. `reconcileFolders` / `finishRemoval` (`src/folders.ts:252-304`) cancels the folder's exec, deletes the store,
deletes the disk (and any disk carrying its name), then the row.

### 3.7 The guard's check

`cmd_guard` (`reader/drive2disk-cli.py:1106-1165`) loops every 15 s under the store lock. `guard_once`
(`:989-1045`) asks `/r/status` with the session's `dsk_` key. The DO answers from that session's own credential rows
through `justified()` (`readerStatus`, `src/access.ts:400-425`; `sessionStatus`, `:429-436`): per folder `live` and
`writable`, and for the session `live` or `ended` with a reason.

The guard cuts a writable space only on a lasting answer (`:999-1021`): a coded refusal that ends the token, the
session ended, the folder not held, write no longer allowed, or under 10 minutes of life left. Unreachable, unknown
key and uncoded errors keep the mount (`access()`, `:169-198`). `cut` (`:777-809`) kills the mount's process,
unmounts, copies rclone's unconfirmed files to `~/drive-unsaved` (`rescue`, `:705-726`), and swaps the link for a
notice in one rename (`:733-746`).

### 3.8 Search

`drive2disk search` (`reader/drive2disk-cli.py:395-453`) walks the state's folders. For a Drive folder it runs the
folder's own `drive2disk.py` from the mount, isolated and never as root (`:296-301`); that program searches
`manifest.jsonl` and the extracted text with exact, loose and approx matching (`ds/drive2disk.py:240-276`,
`:291`) and returns exit 3 with ABSENCE NOT ESTABLISHED when the store is incomplete (`:426-449`, `:464-500`). For a
space it does a plain text scan as the person, skipping binaries and files over 5 MB (`:242-282`).

---

## 4. The rules that keep it correct

| Rule | Where enforced | Verified by |
|---|---|---|
| **Rows before resources.** Every Archil user and disk has a row, with its name chosen first | Credential row before the POST (`src/access.ts:496` then `:504`); session name before anything (`:471`); disk name before the create (`src/folders.ts:618-628`); space row before its disk (`:209-211`). Lost answers: users are found by nickname, with a 2-minute pending window because Archil's list lags (`src/access.ts:707-717`); disks are adopted by creating the same name again, which Archil treats as idempotent (`src/folders.ts:624-631`) | `access.tear.ts`: `ledger-before-resource`, `pending-disk-adopted`, `row-has-user` |
| **One `justified()` predicate** | `src/access.ts:379-395`. Called before the create (`:498`), at the commit (`:526`), by the reconciler (`:705`), by status (`:432`), by the alarm source (`:908-909`) and by the debug ledger (`:872`) | `credential-granted`, `credential-folder-live`, `write-only-if-granted`, `status-matches-credentials`, `session-limit` |
| **Only reconcilers delete** | `Reconciler` (`src/reconcile.ts:20-53`), two instances (`src/index.ts:118-120`). Deleters: `reconcileCreds` (`src/access.ts:702`), `reconcileFolders` (`src/folders.ts:252`), `reconcileGoogle` (`src/access.ts:890`). Mutations only write rows and call `run()` | `removals-finish`, `nothing-pending-at-quiet`, `every-credential-handed-out` |
| **A derived alarm** | `Wake` (`src/wake.ts:27-52`) is the only caller of `setAlarm`/`deleteAlarm` in `src/`. Sources: `Access.wakeAt` (`src/access.ts:900-917`), `Folders.wakeAt` (`src/folders.ts:393-406`), the spike scheduler (`src/index.ts:133-136`). Synced after every request (`src/index.ts:1193`), every alarm (`:381`), every reconcile (`src/reconcile.ts:31, 50`) | `alarm-follows-rows` (access model), the alarm check in `sync.tear.ts` |
| **Names with one definition** | `src/names.ts`: `nick`, `diskName`, `folderKey` each have `make` and `parse`. The audits recognise their own resources with the same parsers (`src/access.ts:750`, `src/folders.ts:423`); routes build their patterns from it (`src/index.ts:859-865`) | `test/names.test.ts` (round trip) |
| **A machine is a lineage** | `lineage` column set at connect (`src/access.ts:472`); `lineagesOf` (`:639-649`) used by End (`:607`) and `replaces` (`:558`); release by key is limited to the lineage (`:588-592`); a stale key ends the lineage (`:327-331`). Reader: a guard told `renewed` reconnects once to report the copy (`reader/drive2disk-cli.py:1029-1038`) | `one-live-session-per-lineage`, `stale-key-ends-lineage`, `replaced-machine-ends`, `admin-ended-session-ends`, `admin-sees-every-renewable-machine` |
| **Statements computed from the service's answer** | Server: `ended` means the session itself is over, never "holds nothing now" (`src/access.ts:409-415`). Reader: one `session_over` test for status and guard (`reader/drive2disk-cli.py:206-209`); status consults the service before the local listing (`:351-363`); `ACCESS-ENDED.txt` removed by a connect that mounts everything (`reader/connect.py:726-729`) | `reader.tear.ts` (8 rules, e.g. `status-ended-true`, `status-usable-true`, `notice-not-stale`); `test/e2e/journey.py` |

Three qualifications, so the table is not read as stronger than the code:

- **"Only reconcilers delete" has two other deleters.** The hourly audit deletes Archil users with our nicknames and
  no row (`src/access.ts:741-758`) and instance-tagged disks with no row (`src/folders.ts:418-430`). Those are
  backstops for things that have no row to reconcile from, so they do not contradict the rule's intent, but they are
  a second code path that deletes at Archil.
- **`justified()` does not read only SQLite**, whatever its comment says: it also reads the in-memory `connecting`
  set (`src/access.ts:386`). That is deliberate (a restart makes orphaned rows unjustified), but the predicate's
  answer for a not-yet-handed-out row depends on which life of the object asks.
- **The rules are enforced by convention.** "No await between the check and the reply" is a comment and a model
  check. Nothing in the types stops a future edit from adding an await inside the commit block
  (`src/access.ts:521-563`). The Tear models are what catch it, and they are run by hand.

---

## 5. Trust boundaries and secrets

| Secret | Lives | Who can do what with it |
|---|---|---|
| `ARCHIL_API_KEY` | Worker secret | Everything at Archil: all disks read-write, exec, S3. Never sent to a machine. It is the bearer for the DO's own S3 writes (`src/folders.ts:655-662`) |
| `DS_ADMIN_TOKEN` | Worker secret; pasted into the admin page and kept in that tab's `sessionStorage` (`src/access-page.ts:1, 88`) | The admin API. It is also a reader token for every folder with write to every space (`src/access.ts:363, 371`). Rotation retires the old hash for good and unjustifies every credential made with it (`:226-234`, `:390`) |
| Google client secret, refresh token | Worker secret; `d_oauth` in SQLite, in plain text (`src/index.ts:89`) | `drive.readonly` on the connected account (`src/oauth.ts:24`). The short-lived access token is handed to Archil's egress proxy for each exec, so Archil sees it; the VM does not |
| Reader token `dsr_…` | Shown once. Server keeps the hash. On the machine: the process environment during the run, and **the shell history** (the program stores no copy) | Connect any number of machines (the 26th ends the oldest), ask status, and release, which ends, any session of that token by name (`src/access.ts:580-597`). Bounded only by revoke or an end date |
| Session key `dsk_…` | `sessions-held.json`, root-only. Server keeps the hash | Status for its session; release its own lineage; renew once (which mints the next key) for up to 30 days from when the session was named. A copy of the store is a copy of the machine |
| View key `dsv_…` | `view-key`, owned by the person, 0600 | Status for this one session, nothing else (`byKey(…, view=true)` is used only by `readerStatus`, `src/access.ts:402`) |
| Archil mount token / S3 keys | Native: in the mount process's environment (`reader/connect.py:252`). rclone: `rclone.conf`, root-only (`:663`) | Direct access to one disk, read-only or read-write as the row's mode says, until the DO deletes the user or Archil expires it at 72 h. This is the real enforcement boundary; the guard is only the messenger |

Boundaries worth stating plainly:

- **Per-folder isolation is per-disk.** An Archil disk user reaches a whole disk, so each folder has its own disk
  (`results/access.md`, part A). A reader cannot reach the main disk, where all stores sit side by side.
- **Root versus the person.** The command runs as root, and root never reads or writes by path in the person's home:
  identity comes from `SUDO_UID`, not `HOME` (`reader/drive2disk-cli.py:21-54`); root's environment is rebuilt
  (`:106-113`); Python runs with `-I` (lint-enforced, `test/lint-reader.py`); every write in the home happens in a
  child that has dropped to the person (`as_user`, `:549-587`); code that comes from a mount is run as the person
  (`:296-301`).
- **The Worker is a software supply chain into root.** `/get`, `/r/connect.py` and `/r/drive2disk-cli.py` are
  served unauthenticated and unsigned, and executed as root on every machine that pastes the command. Whoever can
  deploy the Worker has root on those machines at their next run. `RUNBOOKS.md` says the Cloudflare token opens
  "everything"; this is the concrete meaning.
- **Drive permissions are not mirrored.** A grant is the folder as the connected account sees it.

---

## 6. Failure handling

| Failure (SPEC) | How it is absorbed |
|---|---|
| Archil's answer to a create is lost | The row exists already. A POST is never retried on 5xx (`src/archil-api.ts:25-27`). Users: the reconciler lists the disk's users and matches the nickname, keeping a pending row for 2 minutes because the list lags (`src/access.ts:707-717`). Disks: the same name is created again and Archil returns the same disk (`src/folders.ts:624-631`) |
| Archil outage, a delete fails | The row stays unjustified or `removing`; `wakeAt` returns now + 30 s while any such row exists (`src/access.ts:904-909`, `src/folders.ts:400`); 404 and 410 count as deleted (`src/access.ts:732`) |
| DO restarts mid-request | The constructor starts both reconcilers (`src/index.ts:122`). `inflight` and `connecting` are empty, so half-made credentials are looked up and deleted; a sync job whose lease (10 min) lapses is restarted by a tick and first cancels its old exec (`src/folders.ts:582-591`) |
| A connect's answer never reaches the machine | The machine recorded the session before asking (`reader/connect.py:541-543`); the next run lists it in `replaces` and it ends in that run's commit |
| Machine cannot reach the service | `access()` returns "not checked"; mounts stay; writable spaces are still cut 10 minutes before the last expiry the service gave, by the machine's clock (`reader/drive2disk-cli.py:935-947`, `:999-1001`) |
| Renewal fails for now | A state naming the still-renewable session with `renew_pending` is written and the guard retries hourly (`reader/connect.py:62-83`). Nothing is mounted in the meantime, because the teardown happens before the connect |
| Renewal refused for good | Codes in `FINAL` drop the view key, write `ended_note` into the state, and status repeats it (`reader/connect.py:563-579`) |
| Guard killed | Root's `status` restarts it; the person's `status` reads the guard's heartbeat file and says it is not running (`reader/drive2disk-cli.py:837-846`, `:875-902`) |
| A save just after access ends (rclone) | Not prevented. The notice says files "may not" have reached the space, and unconfirmed uploads go to `~/drive-unsaved` |
| 26th machine | Ended in the newer connect's commit, reason `limit` (`src/access.ts:562`) |
| Copied key | Detected only when both copies renew (renewer rule 6, `src/access.ts:327-331`) |
| Google consent expires or is revoked | Jobs fail with a "connect Google again" error and back off (`src/folders.ts:544-545`); folders keep their last copy; `service.json` carries the error to readers. Not verified end to end |
| A session nobody ever sees again | Its credentials stop being justified at `expires_at` and are deleted by the alarm (`src/access.ts:912`); Archil's own `expiresAt` is 5 minutes later (`:72`, `:470`, `:475`) as the backstop |

---

## 7. Where the complexity is

Ranked by how much it costs to hold in your head and how many of the ten Tear passes found bugs there, not by line
count alone.

### 1. What a "machine" is: sessions, keys, lineage, expiry (`src/access.ts`, `reader/connect.py`)

**Size and shape.** `access.ts` is 918 lines; about 250 of them are connect and renew (`:277-334`, `:441-576`).
`connectSession` has six different refusals at its commit besides success (`:527-545`). `renewer` is seven numbered rules. A session has six end
reasons plus "expired", which is deliberately not an end. A credential row's fate depends on six facts in two tables
and two in-memory sets: `ident`, `dead`, `given`, the session's `ended`, its `expires_at`, the folder's `removing`,
`inflight`, `connecting`.

**Bug history.** Passes 5 (the guard asked about the token, not the session), 6 (an ended session came back), 7
(credentials nobody held survived a restart), 8 (an abandoned connect handed out after being replaced), 9 (expired
sessions invisible yet renewable; End acted on one name of a renewed machine), 10 (live called ended).

**Inherent or artefact?** Mostly artefact, on top of a small inherent core.

- Inherent: answers get lost, so the client must be able to name what it asked for; one token on several machines
  needs per-machine credentials; a revoke must race correctly with a connect.
- Artefact: the model was grown in four steps on top of "a token has sessions" (`results/tear.md`, machine
  credentials steps 1 to 4). Per-machine End came first, then per-session keys, then renewal by key, then 3-day
  lives, then lineage to repair what renewal did to End. "Machine" never became a row of its own. It is a derived
  notion, `coalesce(lineage, session)`, reconstructed by query each time (`src/access.ts:639-649`), and pass 9's
  findings are all places that forgot to reconstruct it. A `machines` table with sessions as children would make
  End, `replaces`, the 25 limit and the admin list each a one-row operation *(inferred)*.
- Artefact: the client-side protocol. The machine presents up to four keys, the server guesses which is live, the
  machine separately asks status for every key to put the live one first (`reader/connect.py:365-392`, `:537-539`).
  This exists because failed attempts each mint a new key that might or might not be known to the server.
- Artefact: about 70 lines of constructor migrations for ledgers and machines from before each step
  (`src/access.ts:126-193`), plus reader-side handling of pre-key stores (`guard-token`, `sessions-unused.json`,
  `{"t": …}` entries). For a system with one deployment these could be deleted once that deployment has migrated.

### 2. The reader as root on someone else's machine (`reader/`, about 2,000 lines of Python)

**Shape.** Two mount routes, a daemon with its own identity protocol (lock file naming pid and program copy), a cut
path with rescue of rclone's cache, notices swapped in by rename, a privilege-dropping child for every write in the
home, status with roughly fifteen output branches, three generations of on-disk layout.

**Bug history.** The most findings of any part: passes 5, 6, 7, 8 and 10 are predominantly reader bugs (root writing
through a planted link, root loading the person's Python site, a guard taken as proof of the wrong thing, false
status lines).

**Inherent or artefact?** Split.

- Inherent: once a space is writable through rclone's write-back cache, a revoked machine keeps "saving" into the
  cache with success reported. Something on the machine has to notice and say so. Mounting needs root, the person
  owns the home, so the root/person boundary is real.
- Artefact: **two mount routes double nearly everything** (mount, teardown, ownership, cut, what a late save does).
  They exist because Archil's client cannot reach its mount servers from some containers and cannot map file owners
  for non-root writers (`results/access.md` A4; `reader/connect.py:639-644`). Choosing rclone for everyone would
  remove a route and the "only root can save" case, at the cost of the native client's faster cut-off *(inferred)*.
- Artefact: writable spaces were added to a read-only design. Pass 5's root causes say so directly ("read-only-era
  teardown reused for writable mounts"). The guard, the cut, the rescue, `RENEW-SOON.txt`, the "no self-renewal with
  a writable space" rule and the 10-minute pre-expiry cut all exist only for spaces.
- Artefact: renewal tears the mounts down before it asks for the new session (`reader/connect.py:624` before
  `:653`), which is why `renew_pending`, `FALLBACK` and the hourly retry exist. The review's fuller fix (mount new,
  then drop old) was offered and not done (`results/tear.md`, pass 9, item 3).

### 3. Sync scheduling: gate, marks, buffers, leases (`src/folders.ts:316-551`)

**Shape.** Per folder: `dirty_seq`/`done_seq`, a gate of every file and folder ID, a change buffer for the window
between job start and new gate, a lease, a retry time, a `wanted` flag, and an in-memory job map.

**Bug history.** Lighter: the sync model (pass 1, model 2) and the no-read-your-writes pass. `sync.tear.ts` covers
`tick` and `job` with faked execs.

**Inherent or artefact?** The race is inherent: an account-wide change feed has to be matched against a walk that
takes minutes. The mechanism is heavier than it needs to be in two ways. The gate is the full ID list serialised
into the folder's row and parsed for every folder on every tick (`:353-355`), with a 20,000-change overflow marker on
the buffer (`:346`). And every Drive folder is stored twice, synced to the main disk and then rsynced to its own
disk, because per-folder disks arrived with the access model after the sync was built *(inferred from
`results/access.md` part A and the `spike-d/store/<key>` layout)*. Syncing straight onto the folder's disk into a
staging directory would remove a copy step and the main disk's role as a second home for every corpus *(inferred)*.

### 4. The ledger core: `reconcile.ts`, `wake.ts`, `justified()`

About 120 lines in total, and where the bugs of passes 1 to 4 were. Now the simplest part to read, and the most
valuable. The remaining complexity is the discipline it demands of callers: synchronous blocks, wake before the
external call, reliance on the DO's output gate to make "row and alarm, then network" atomic (`src/wake.ts:14-16`).
That is inherent to writing a consistent ledger over an eventually consistent API from an async runtime. It is as
small as it will get.

### 5. What people are told (`cmd_status`, notices, `readerStatus`)

Not much code, but pass 10 found seven false statements under checks that had passed for days. The cause was three
levels of truth (token, session, per-folder credential) rendered through one word. The fix is right, and the
`reader.tear.ts` rules are implications rather than string matches. This stays expensive because every new state in
item 1 needs a sentence here. Inherent to promising "never something false", and multiplied by item 1.

### 6. `src/index.ts` (1,443 lines)

The largest file and the least essential. The product's surface is the constructor, the alarm, the OAuth callback,
`accessRoute` and the Worker entry: roughly 250 lines. The rest is the spike it grew from: a nine-check harness base
class, OneDrive, the Google Picker test, big-file fetch, a bench route, a second single-folder scheduler that still
shares the alarm (`:372-376`). The class is `SpikeD`, the DO is named `spike`, the store prefix is `spike-d/`. Pure
artefact. It makes the service look riskier to change than it is, and it is where an unauthenticated route survives
(section 8).

**Done since** (14 Dec 2026): the spike parts are deleted; the service is `src/service.ts`, about 470 lines.

### 7. Extraction and search (`ds/`)

By line count the biggest (handlers about 4,000 lines, plus `core/` and `sources/gdrive.py`), but it is ordinary
format-handling code behind a narrow interface (`manifest.jsonl`, `text/`, exit codes), with its own unit tests and
no shared invariants with the access layer. Inherent, and well contained. It was outside the Tear passes.

**In one line for the owner:** the ledger core is small and sound. The cost is concentrated in (1) a machine identity
model assembled in steps without ever getting its own row, and (2) a root reader that carries two mount routes and a
writable-space feature the original design did not plan for. Both are mostly choices, not the problem.

---

## 8. Known weak points and open questions

**Likely defects (read, not exercised)**

1. **Unauthenticated harness routes in production.** `SpikeD.fetchInner` ends with `return super.fetch(req)`
   (`src/index.ts:1382`), and the base class serves `POST /run`, `POST /reset`, `GET /files` and `GET /report` with
   no key (`contract/harness.ts:215-231`). `/run` starts exec VMs and writes under `spike-d/harness/` on the main
   disk; `/reset` purges that directory. They do not touch stores or credentials, but anyone who finds the URL can
   spend Archil exec time. The development routes above them are gated by `devKey`; these are not.
   **Fixed after this review** (`e4ec5bc`): they now sit behind `devKey` and answer 404 in production. Before
   the fix, production answered an unauthenticated `GET /files` with 200.
2. **Search can stop instead of skipping (SPEC 6.1, already marked not verified).** In `cmd_search`, an unreadable
   folder goes to `unreadable()`, which skips only when the token no longer lists the folder; otherwise it calls
   `ended()`, which exits 4 (`reader/drive2disk-cli.py:220-239`, `:405-408`). A folder this session no longer holds
   while the token still lists it, or a mount that simply died, ends the whole search. It also does not use the
   per-folder `live` answer that status uses.

**Fragile by construction**

3. **Correctness depends on hand-run models.** There is no CI in the repository. `npm run test:tear` covers the
   three models; `names.test.ts` and `migrate-given.test.ts` run under `bun test` and appear in neither
   `package.json`'s scripts nor SPEC's "How to verify". `npm run deploy` runs only the reader lint and
   `reader-cut.py`.
4. **Long jobs live in DO memory.** A sync job is an un-awaited promise chain of up to 10 rclone rounds plus 6
   extraction execs (`src/folders.ts:436-440`). An eviction loses it and the folder waits out a 10-minute lease
   before restarting *(inferred: nothing in the code keeps the object alive for a job)*.
5. **The mirror is not atomic.** `rsync -a --delete` rewrites a mounted reader's disk in place
   (`src/folders.ts:642`). During it a reader can see new text beside an old manifest. The comment says readers
   "never see a half-done walk", which is true of the walk and not of the rsync *(inferred)*.
6. **A renewal leaves the machine with nothing mounted until it succeeds** (section 7, item 2). An unattended
   read-only machine that hits a bad hour at renewal time is offline until the hourly retry works.
7. **Test and fault switches are deploy variables on the production Worker** (`DS_TEST_FAULTS`, `DS_DEV_ROUTES`).
   The runbook records the old object serving the fault route for over five minutes after a clean redeploy.
   **Fixed since** (14 Dec 2026): the production Worker has no test switches; they are in the test build
   (`src/dev/index.ts`), and `npm run check:bundle` shows none of its code is in the production bundle.

**Scaling limits** *(all inferred from reading; none measured)*

8. Every request ends in `wake.sync()` (`src/index.ts:1193`), which runs `Access.wakeAt`: `SELECT * FROM ac_creds`
   and `justified()` per row, each several queries (`src/access.ts:906-910`). Every guard polls every 15 s and each
   poll also writes `seen_at` and `last_used_at` (`:405-408`). The admin page polls `state()` every 3 s, which runs
   `machines()` with several queries per session. Fine for tens of machines; one DO will feel hundreds.
9. `ac_session_names` only grows. `endSessions` inserts a row for any unknown name it is asked to end
   (`src/access.ts:658`), and a token holder may send 50 names per release. Noted as not fixed in pass 9.
10. Gates and buffers are whole-folder ID lists in single rows (section 7, item 3).

**Over-built, or kept past its use**

11. `index.ts`'s spike code, the unused tables, and the second scheduler on the shared alarm.
12. Migration code for pre-ledger rows, pre-key machines and the pre-store home layout, on both sides.
13. Two mount routes. Worth an explicit decision rather than inheritance from the probes.
14. The four-key presentation protocol for renewals; a server-issued machine ID would replace it *(inferred)*.

**Security posture to decide on, not bugs**

15. The reader programs are served unsigned and run as root (section 5).
16. The admin token doubles as an all-folders, all-spaces reader token, and sits in `sessionStorage` on a page whose
    CSP allows inline script (`src/index.ts:1202`).
17. A reader token can end any session of the same token by name (`/r/release`). Harmless between a person's own
    machines; relevant when one token is shared, which the runbook already advises against.
18. A copied key is detected only when both copies renew. A copy that renews first and an original that never comes
    back is undetected for up to 30 days per renewal, and each renewal restarts the window (`results/tear.md`, pass 9, item 1).
19. The Google refresh token is stored in plain text in the DO, and Archil's egress proxy sees each access token.
20. There is no backup of the DO. For spaces, whose disks are the only copy, losing the DO loses the mapping from
    space to disk (`RUNBOOKS.md`, last section).

**Under-tested (beyond SPEC's own list)**

21. `reader.tear.ts` reads only root's status. The person's status by view key, search, expiry and renewal, and two
    machines on one token are outside it (`results/tear.md`, pass 10).
22. The model's `replaces`-by-name plant was not caught in 300 runs and was caught at run 1,243 of 1,500
    (`results/tear.md`, pass 9 table). `npm run test:tear` uses 300 runs, so the default run would usually miss a
    regression of that lineage rule.
23. Google failure paths (expired consent, quota, revoked grant) and disconnect have never been run on a deployment.
24. Nothing checks the admin page's folder cards, sync state and counts (`results/journey.md`, "not covered").

**Open questions for the owner**

- Is single-tenant (one DO, one Google account, one admin) the intended end state? Several choices above are fine
  if yes and need redoing if no.
- Should "machine" become a first-class row before more features land on sessions?
- Is the native mount route worth its share of the reader, given that non-root writers already use rclone?
- Should the main disk remain the place where every corpus lives, or should each folder sync onto its own disk?
