# drive2disk

drive2disk copies Google Drive folders onto an [Archil](https://archil.com) disk, extracts the text of every file
(OCR included) and keeps them in sync about once a minute. It also offers shared writable folders, called
**spaces**. A Linux machine mounts them under `~/drive` with one command and searches them with `drive2disk search`.
The admin page lists every machine, and the admin can end any one of them while the others keep working. Machines
never hold the Google grant.

The premise: agents work best with files, and much of a company's knowledge sits in Google Drive behind an API, so
give every agent a real, searchable, synced folder, with per-machine access that can be taken back.
[Why it exists, what was measured, and what it is not](docs/explanation/why-drive2disk.md).

The service is a Cloudflare Worker with a Durable Object. Archil exec VMs copy the files and extract the text.
It was built for Archil's holiday hackathon (December 2026).

## Where to start

| To | Read |
|---|---|
| See it work | The pitch video, [on YouTube](https://youtu.be/a3tipVJNtKU) or [`demo/drive2disk-voiceover.mp4`](demo/drive2disk-voiceover.mp4) (2 min 26 s), and the measured run, [`demo/drive2disk-demo.mp4`](demo/drive2disk-demo.mp4) (2 min 23 s). [Their page](demo/README.md) notes what in the pitch video is staged or not measured |
| Understand why and how | [Why drive2disk exists](docs/explanation/why-drive2disk.md), [How it works](docs/explanation/how-it-works.md), the [security model](docs/explanation/security-model.md) |
| Check what is claimed | [`EVIDENCE.md`](EVIDENCE.md): each claim, how it was checked, where it ran, and its status, failures and untested items included. [`SPEC.md`](SPEC.md): the promised behaviour; each item names its check or is marked **[not verified]** |
| Run the checks | [Run the checks](docs/how-to/run-the-checks.md); none of the first set needs credentials |
| Deploy your own | [Deploy](docs/how-to/deploy.md), then the [tutorial](docs/tutorials/first-folder-first-machine.md) |
| Find anything else | [The documentation index](docs/README.md) |

## Code tour

| Order | File | What it holds |
|---|---|---|
| 1 | [`app/worker/src/index.ts`](app/worker/src/index.ts) (7 lines) and [`service.ts`](app/worker/src/service.ts) (476) | The production entry and the service it composes: routing, the alarm, the OAuth callbacks, and the extension points the test build uses. |
| 2 | [`app/worker/src/reconcile.ts`](app/worker/src/reconcile.ts) (53) | The rule the access layer follows: rows say what should exist, and reconcile passes delete what they no longer justify. |
| 3 | [`app/worker/src/access.ts`](app/worker/src/access.ts) (1,313) | Tokens, sessions, per-machine Archil users, End and revoke, pairing. |
| 4 | [`app/worker/reader/connect.py`](app/worker/reader/connect.py) (1,189) | What runs on a machine: connect, mount, the guard that cuts a writable space when access ends. |
| 5 | [`app/worker/test/tear/access.tear.ts`](app/worker/test/tear/access.tear.ts) (916) | The model test of the access ledger: actions, invariants, planted bugs. |

Other modules in `app/worker/src/`: `folders.ts` (sync scheduling), `alerts.ts` (email and webhooks), `mcp.ts` (the
MCP server and `/me`), `writeback.ts` (a beta). The pipeline that runs inside Archil is
[`drive2disk/drive2disk.py`](drive2disk/drive2disk.py) with its handlers in `drive2disk/handlers/`. A reviewer's
reading of the whole code, with its weak points, is the
[architecture review](docs/explanation/architecture-review.md).

## Layout

| Path | What it is |
| --- | --- |
| `app/worker/` | The service: the Worker and Durable Object (`src/`), the admin page, the MCP server, alerts, and the command a machine runs (`reader/`). [`RUNBOOKS.md`](app/worker/RUNBOOKS.md) has the operating procedures. |
| `app/worker/src/index.ts` | The production entry. `src/dev/` is a separate test build (fault injection, demo seeding, QA sign-in, benchmark routes) that production does not import; `npm run check:bundle` checks this. |
| `drive2disk/` | The sync and text-extraction pipeline that runs in an Archil exec VM, with its file-type handlers, fixtures and tests. |
| `docs/` | The documentation: tutorial, how-to guides, reference (partly generated from the code), explanation. `docs/design/` holds a proposal for a simpler rewrite; it is not built. |
| `demo/` | The video, its page, and the scripts that recorded and assembled it (`demo/make/`). |
| `results/` | Dated write-ups of the test passes that the code and docs cite. See [`results/README.md`](results/README.md). |

The names `archil-spike-d` (the Worker), `SpikeD`, `SPIKE` and `drivesearch` come from the project's first spike and
are kept because deployed state is bound to them ([glossary](docs/reference/glossary.md#names-kept-from-the-first-spike)).

## About this repository

- Built during the hackathon with coding agents directed by the owner. Reviews marked "a separate agent" or "the
  reviewer" in `results/` were done by another agent reading the code.
- This repository is an import of the development repository, with account details removed: hosts read
  `example.workers.dev`, and Drive and disk IDs read `<drive-id>` and `dsk-<disk-id>`. Commit IDs in `results/` refer
  to the development repository.
- The raw evidence (logs, transcripts, footage) is not included; see the end of [`EVIDENCE.md`](EVIDENCE.md).

## Licence

MIT. See [`LICENSE`](LICENSE).
