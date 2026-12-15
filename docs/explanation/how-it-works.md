# How it works

The parts of drive2disk, how a folder gets from Drive to a machine, and how access is taken back. Why it is built this
way is in [Why drive2disk exists](why-drive2disk.md); the code-level view, with its weak points, is in the
[architecture review](architecture-review.md); the promised behaviour, each item with its check, is in
[`SPEC.md`](../../SPEC.md).

## The parts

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

- **The service** (`app/worker/`) is one Cloudflare Worker in front of one Durable Object. The Durable Object's
  SQLite holds all state: folders, tokens, sessions, the Google grant, and a ledger of every Archil credential it
  made.
- **The pipeline** (`drive2disk/`) runs in Archil exec VMs: copy with rclone, extract text (pdftotext, Office
  parsers, Tesseract for scans and photos), write a manifest with the Drive IDs.
- **The reader** (`app/worker/reader/`) is what the one command installs on a machine: `connect.py` (connect and
  mount), the guard, and the `drive2disk` command.
- **Archil** holds the disks: a working disk where syncs run, one disk per Drive folder (the finished copy machines
  mount), and one disk per space.

## Sync

The Durable Object reads the Drive change feed once a minute for all folders. When a folder changed, it runs rclone
and `drive2disk.py` in an Archil exec VM beside the working disk: copy, extract text, write the manifest. It then
publishes the result to the folder's own disk. Machines keep the last finished copy until the new one is published.

Every Drive item is accounted for: items that cannot be read (Forms, Sites, Apps Script, third-party files, name
clashes) are listed with the reason. How each file type is read is in [`drive2disk/HANDLERS.md`](../../drive2disk/HANDLERS.md)
(a design, partly built) and [`drive2disk/README.md`](../../drive2disk/README.md).

## Mount

The pasted command installs the reader. The reader asks the service for this machine's **session** and mounts each
folder through Archil, with Archil's own client or with rclone over Archil's S3 API (where TCP port 8100 is closed,
as in many sandboxes). Drive folders are read-only, enforced by Archil's server; spaces can be writable.

The machine keeps only this session's Archil credentials (root-only) and a **machine key** to renew them: no Google
grant, and no copy of the token kept by the program. Search runs on the machine, over the text the sync already
extracted.

What proves a machine may have the folders is one of: a reader token in the command, a **pairing** a signed-in person
approves in their browser, a one-time code, or an environment token that the environment's proxy adds. Pairing works
like this; nothing secret is copied anywhere, because the machine makes its own secret and sends only its hash:

```mermaid
sequenceDiagram
  participant M as Machine
  participant S as Service
  participant P as Maya, in her browser
  M->>M: make a pairing secret, keep it in root's folder
  M->>S: the secret's hash, the host name
  S-->>M: pairing ID K7QX-2M4P (approve within 10 minutes)
  M-->>P: prints the ID
  loop every 3 seconds, until approved
    M->>S: approved yet?
  end
  P->>S: approve K7QX-2M4P at /me?pair=K7QX-2M4P, signed in
  S-->>M: one session, with only the approved folders
  M->>M: mount, start the guard, delete the pairing secret
```

## A machine's life: sessions and renewal

Every session lasts **3 days**. Archil's credentials end then by themselves, even if the service is down. A machine
renews by trading its machine key for a new session, with no token (`sudo drive2disk reconnect`).

```mermaid
flowchart TD
  A[Session starts: 3 days] --> B{12 h left?}
  B -- no --> A
  B -- yes --> C[~/drive/RENEW-SOON.txt appears]
  C --> D{A writable space on this machine?}
  D -- no --> E[The guard renews by itself, at most once an hour]
  D -- yes --> F[You save your work, then run sudo drive2disk reconnect]
  F --> G{Done before the last 10 minutes?}
  G -- no --> H[The guard takes the writable space away 10 minutes before the end]
  G -- yes --> A
  E --> A
```

The rules, as the code has them:

- **12 hours before the end**, `~/drive/RENEW-SOON.txt` says when access runs out and what to run.
- **With no writable space on the machine**, the guard renews by itself, at most once an hour. A renewal remounts
  everything, so it never does this while someone may be saving into a space.
- **With a writable space**, the person renews: save, then `sudo drive2disk reconnect`. If they do not, the guard
  takes the space away **10 minutes before the end**, so that no save is accepted that cannot reach the space.
  Measured with 3-minute sessions: the space was cut 59 s before the end and 303 writes were all kept (M3); with the
  cut turned off, writes stopped 0.5–2.5 s before Archil's expiry (M2) ([`results/tear.md`](../../results/tear.md)).
- **A key renews only within 30 days** of its session's start, and never past the token's or grant's end date.
- **Sessions approved for once** ("keep this machine connected" unticked) are **never renewed**: at most 24 hours,
  then the machine is paired again.
- If a renewal fails for a passing reason (the service unreachable), the machine keeps its access and tries again
  every hour.
- A machine that renews keeps its identity (its *lineage*). A copied key is detected when both copies renew: the
  lineage ends (`key-stale`).

`[untested]` A real 3-day expiry on production (P18 in `results/tear.md`); the 72-hour values were checked at connect
only (P17). A once-approved session running out after 24 hours on production is also untested
([`results/pairing.md`](../../results/pairing.md)).

## Taking access back

Every way of taking access back (End one machine, revoke a token or grant, remove a folder, replace the admin token)
is one synchronous change of rows in the Durable Object. A single reconcile step then deletes the Archil users the
rows no longer justify, retrying every 30 s until Archil agrees; an hourly audit deletes service-named Archil users
with no row. On each machine, a **guard** (root, every 15 s) asks the service about its session and takes away each
writable space the machine has lost, leaving a notice in its place.

Ending one machine, in order:

```mermaid
sequenceDiagram
  participant A as Admin page
  participant S as Service
  participant R as Archil
  participant M as The ended machine
  A->>S: End machine 2e901d56
  S->>S: end every session of that machine's line, for good
  S->>R: delete its Archil credentials
  S-->>A: done (credentials left: 0)
  Note over M: the guard asks every 15 s
  M->>S: status of my session?
  S-->>M: ended, reason: admin
  M->>M: unmount each writable space, put a notice in its place
  R--xM: reads of read-only folders now fail ("Permission denied")
```

| Step | Measured | Source |
|---|---|---|
| End answers, with the machine's Archil credentials already deleted | 0.1–0.2 s, 0 credentials left | `results/tear.md`, P12 (several production runs) |
| A writable space on the ended machine replaced by the notice | 9.5–10.5 s after End on production; 14.3 s in the demo | `results/tear.md` P12; [the demo](../../demo/README.md) |
| The token's other machine still writing | 10.0–10.7 s after End | `results/tear.md` P12 |
| Reads of a read-only folder stopping (rclone route) | 16–21 s after End | `results/pairing.md` |
| Archil cutting an open native mount after its user is deleted | 0.1–30.2 s | [`results/access.md`](../../results/access.md), A2 |

Why the guard exists: with rclone, the machine keeps a short write-back cache, and rclone can report a save as done
that never reached the space. The guard takes the space away and copies unconfirmed files to `~/drive-unsaved`. The
[security model](security-model.md) has every action with its timing, and its known limits.

## Production and test builds

`app/worker/src/index.ts` (7 lines) is what deploys: it composes the service in `src/service.ts` with no extensions.
`app/worker/src/dev/index.ts` is a separate test build that adds:

- fault injection for the race tests (only with `DS_TEST_FAULTS=1`);
- demo seeding (only with `DS_DEV_SEED` on a localhost address);
- QA sign-in for end-to-end checks run by agents (only with the `DS_QA_KEY` secret, and only for addresses ending in
  `@qa.drive2disk.invalid`, a domain that cannot exist);
- evaluation routes `/ds/*` (only with the `D_ADMIN_KEY` secret) and `/bench/run` (only with a bench token set
  through `/ds/bench/key`).

Production imports none of it. `npm run check:bundle` builds both and checks that 14 markers of the test build are
absent from the production bundle. The two route lists are generated separately:
[HTTP routes](../reference/http-routes.md) and [test-build routes](../reference/dev-routes.md). The split was made on
14 Dec ([`results/dev-routes-refactor.md`](../../results/dev-routes-refactor.md)); this repository's first commit was
then deployed to production and checked end to end there
([`results/production-check.md`](../../results/production-check.md)).

## Names kept from the first spike

Some names come from the project's first spike and were kept because deployed state is bound to them: the Worker
`archil-spike-d`, the Durable Object class `SpikeD` and its binding `SPIKE`, and `drivesearch` (the product's earlier
name) in some state paths and storage keys. Renaming them would mean migrating that state, so they stay.
