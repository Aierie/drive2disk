# drive2disk

drive2disk copies Google Drive folders onto an [Archil](https://archil.com) disk, extracts the text of every file
(OCR included) and keeps them in sync. It also offers shared writable folders, called **spaces**. A Linux machine
mounts them under `~/drive` with one command and searches them with `drive2disk search`. The admin page lists every
machine, and the admin can end any one of them. Machines never hold the Google grant.

The service is a Cloudflare Worker with a Durable Object. Archil exec VMs copy the files and extract the text.
It was built for Archil's holiday hackathon (December 2026).

- **Demo video:** [`demo/drive2disk-demo.mp4`](demo/drive2disk-demo.mp4) (2 min 23 s). [`demo/README.md`](demo/README.md)
  has the measured figures, how it works and what it does not do.
- **For judges:** [`JUDGES.md`](JUDGES.md) is a reading path and the commands to run. [`EVIDENCE.md`](EVIDENCE.md)
  lists each claim with how it was checked, including what failed and what was not tested.
- **Behaviour contract:** [`SPEC.md`](SPEC.md). Each promise names the check that verifies it, or is marked
  **[not verified]**. [`ARCHITECTURE.md`](ARCHITECTURE.md) is how the code delivers it.
- **Documentation:** [`docs/`](docs/README.md): an admin guide, connecting a machine, using the folders, the security
  model, troubleshooting, and generated references for the command, the MCP tools and the HTTP routes.

## Layout

| Path | What it is |
| --- | --- |
| `app/worker/` | **The submitted service**: the Worker and Durable Object (`src/`), the admin page, the MCP server, alerts, and the command a machine runs (`reader/`). |
| `app/worker/src/index.ts` | The production entry. `src/dev/` is a separate test build (fault injection, demo seeding, QA sign-in, benchmark routes) that production does not import; `npm run check:bundle` checks this. |
| `drive2disk/` | The sync and text-extraction pipeline that runs in an Archil exec VM, with its file-type handlers, fixtures and tests. |
| `docs/` | User documentation. `docs/reference/` is generated from the code. `docs/design/` holds a proposal for a simpler rewrite; it is not part of this code. |
| `demo/` | The video, its page, and the scripts that recorded and assembled it (`demo/make/`). |
| `results/` | Write-ups of the test passes that the code and docs cite. See [`results/README.md`](results/README.md). |

Some names come from the project's first spike and were kept because deployed state is bound to them: the Worker
`archil-spike-d`, the Durable Object class `SpikeD` and its binding `SPIKE`, and `drivesearch` (the product's earlier
name) in some state paths and storage keys.

## Deploy

The admin guide's [first section](docs/admin-guide.md#1-what-you-set-up-once) lists what to set up: a Cloudflare
account, an Archil disk and API key, a Google OAuth client
([`app/worker/SETUP-google.md`](app/worker/SETUP-google.md)), and the admin token. Set your disk's ID as
`ARCHIL_DISK_ID`, your KV namespace and your alert sender in `app/worker/wrangler.jsonc`, then:

```bash
cd app/worker
```

```bash
npm install
```

```bash
npm run deploy
```

`npm run deploy` deploys `src/index.ts` only. It runs the reader's lint and local checks first, then waits until the
new version serves both the Worker and the Durable Object. To keep your IDs out of the tracked file, copy
`wrangler.jsonc` to `wrangler.local.jsonc` (ignored by git), fill it in, and run
`WRANGLER_CONFIG=wrangler.local.jsonc npm run deploy`.

## Checks

Run from `app/worker` after `npm install`. None of these needs credentials.

| Command | What it checks |
| --- | --- |
| `npm run typecheck` | Types (builds the pipeline archive first). |
| `bun test` | Unit tests. |
| `npm run test:tear` | Model tests (`@anomaly/tear`) of access, sync and the reader on a virtual clock with a fake Archil. `test/tear/` also has models of alerts and pairing. |
| `npm run docs -- --check` | The generated reference pages match the code, and every route is documented. |
| `npm run check:bundle` | The production bundle contains none of the test build's routes or switches. |

From `drive2disk/`: `python3 -m unittest discover tests`.

What was tested on the deployed service, and what was not, is in [`EVIDENCE.md`](EVIDENCE.md).

## Licence

MIT. See [`LICENSE`](LICENSE).
