# This repository, deployed and checked end to end (14 Dec 2026)

**Asked:** make sure the code presented here stands on its own and does what the project set out to do: a Google
Drive folder becomes a searchable folder on an Archil disk, kept in sync; one command mounts it on a Linux machine;
the admin can end one machine's access while the others keep working.

**Done:** this repository's `app/worker`, at its first commit (`14afce6`), was deployed over the existing production
Worker and checked there with fresh Archil sandboxes, the real admin page and the real Google Drive grant. All
documents were synthetic. Tags: [ran-deployed] on the deployed service; [untested] not run.

## The deploy

| Step | Result |
|---|---|
| `WRANGLER_CONFIG=wrangler.local.jsonc npm run deploy` from `app/worker` (the reader's lint and local checks ran first) | live after 30 s: version `295313bf`, build `14afce6`, on the front end and the Durable Object [ran-deployed] |
| The deployment's earlier code | The development repository's `simpler` branch: this service plus an experimental second Durable Object (`Svc`, routes under `/v2`). The owner chose to remove it: the local config added a migration deleting the `Svc` class and its storage. |
| State kept across the deploy | 10 Drive folders, all ready before and after; the same folder keys; Google still connected; 776 tokens before and after [ran-deployed] |

The tracked `wrangler.jsonc` has placeholders. The deploy used an untracked `wrangler.local.jsonc` with this
deployment's IDs and its migration history (README, "Deploy").

## The test build is not in production

| Request (production) | Answer |
|---|---|
| `POST /admin/api/test/fault`, `POST /admin/api/dev/seed`, with the admin token | 404 [ran-deployed] |
| `GET /ds/folders`, `POST /bench/run`, `GET /app`, `GET /d-tree`, `GET /oauth/status`, `GET /v2/admin` | 404 [ran-deployed] |
| `POST /me/qa-signin` (from the service's origin, with a QA address) | 401 "Signed out": no QA session is issued [ran-deployed] |
| `GET /admin/api/ledger` | no `faults` or `trace` fields [ran-deployed] |

## The premise, on fresh machines (`demo/make/record-machines.py`)

Two new Ubuntu 24.04 Archil sandboxes, the admin page driven by a browser, the token's command pasted as a person
with sudo [ran-deployed]:

| Step | Result |
|---|---|
| The admin removes `ds-demo-c` and adds it back by its Drive link | ready 16 s after "Add folder" |
| A reader token for `corpus` (read-only) and the space `team-notes` (writable) | the command shown once |
| The command on the laptop | both folders mounted in 10.7 s (rclone over S3) |
| `drive2disk status` | "in sync with Drive as of … (14 s ago)"; 2,041 records, 32 read by OCR, 2,041 of 2,041 indexed |
| `drive2disk search 897074` | 0.6 s: the invoice that exists only as a phone photo (OCR) and the bank statement line that paid it; 2,042 files searched |
| The command on the workstation | mounted in 42.1 s (most of it installing packages on the new sandbox) |
| A note written on the laptop into `team-notes` | read on the workstation 10.1 s later |
| The admin ends the laptop | its `team-notes` became a notice ("the admin ended this machine's access") within 22 s of the start of the End scene, a wait that began before the click (the 15 Dec re-run measured 12.4 s from the click, `results/factcheck-qa.md`); a write there failed. The workstation, on the same token, kept writing. |

The run cleaned up: the note removed, both sandboxes deleted, the token revoked.

## Every statement and timed promise (`app/worker/test/e2e/journey.py`)

Three machines (a person with the rclone route, root with the Archil client, a second person), two tokens, a new
space. Each moment a person or the admin acts, everything shown is checked against the service's state, the
machine's mounts and real reads and writes [ran-deployed]:

- **1,266 lines shown; 678 checked: 678 true, 0 false.** 514 match no rule, 450 of them README prose; they are
  listed by the run, not hidden.
- **11 of 11 timed promises kept**: a saved file reaches the other machines (2.0 s and 3.1 s); End takes the
  machine's folders within a minute, cuts the writable space first, leaves the token's other machines working, and the
  machine can connect again with the command; revoke stops reads within a minute on every machine; removing a folder
  and deleting a space take them from every machine.
- Measured, as documented: right after a revoke, the person's machine could still save one file, and it reached the
  space; root's save was refused. The notice on the machine says files saved around the cut may or may not have
  arrived.

The removed folder was added back, and the run's space and tokens were removed.

## Alerts

`POST /admin/api/alerts/test` [ran-deployed]: each email sent; the webhook answered HTTP 200, and the test receiver
(`app/worker/mailcatch/`) verified its signature (the delivery carried two signatures: a rotation earlier that day keeps the old secret signing for 24 h). The mail arrived
with DKIM and DMARC passing. This is the delivery path that broke when the spike harness was removed and was fixed
before this deploy (`results/dev-routes-refactor.md`).

## Found

- The folder `ds-demo-b` was stored with a bare Drive ID as its link, so its card has no "Open in Drive" item. The demo recorder looks for that item and stopped on
  its first run; the second run used `ds-demo-c`. The data was the same before the deploy. Not fixed.

## Not tested

- **A fresh deployment to a new account** from this repository alone. It needs the owner's Google OAuth client to
  accept a new redirect URI, an Archil API key and a new KV namespace [untested]. The deploy above used the existing
  Worker, its secrets and its Google grant.
- The browser QA run (`demo/make/record-qa.py`, 27 checks) signs in through QA sign-in, which is only in the test
  build. It was not run against this deploy [untested].
- The race tests with injected faults (`test/deployed-races.mjs`) need the test build on a separate Worker [untested].
- Pairing and `/me` on this deploy [untested]; they ran on the previous code (`results/qa-e2e.md`).
