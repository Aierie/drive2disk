# Repository map

drive2disk: Google Drive folders copied onto an Archil disk with their text extracted, mounted on Linux machines.
Start with `README.md` (it has a code tour); `EVIDENCE.md` has the checked claims and `docs/README.md` indexes the
documentation.

## Layout

| Path | Contents |
|---|---|
| `app/worker/src/index.ts` | Production entry (7 lines): `Service` and `createWorker()` from `service.ts`, with no extensions. |
| `app/worker/src/service.ts` | The Durable Object and the Worker: routing, alarm, OAuth callbacks, the `Extensions` interface. |
| `app/worker/src/access.ts`, `reconcile.ts`, `wake.ts`, `names.ts` | Tokens, sessions, per-machine Archil users; the delete-by-reconcile rule; alarm times; resource names. |
| `app/worker/src/folders.ts`, `alerts.ts`, `mcp.ts`, `writeback.ts` | Sync scheduling; email and webhook alerts; MCP server and `/me`; the write-back beta. |
| `app/worker/src/dev/` | The test build (`dev/index.ts`): fault injection, demo seeding, QA sign-in, `/ds/*`, `/bench/run`. Not imported by production. |
| `app/worker/reader/` | What a machine runs: `get.sh` (the pasted command), `connect.py`, `drive2disk-cli.py`. |
| `app/worker/test/` | Unit tests (`*.test.ts`), model tests (`tear/`), local end-to-end scripts (`*-local.mjs`, `mcp/`), deployed end-to-end scripts (`e2e/`, `access-e2e.mjs`, `deployed-races.mjs`). |
| `app/worker/RUNBOOKS.md` | Operating procedures: deploy, rotate secrets, incidents. |
| `drive2disk/` | The pipeline run in an Archil exec VM: `drive2disk.py`, `handlers/`, `fixtures/`, `tests/`, `eval/`. |
| `docs/` | Documentation in four parts: `tutorials/`, `how-to/`, `reference/` (five pages generated, the rest by hand), `explanation/`. |
| `results/` | Write-ups of test passes, cited by code comments, `SPEC.md` and `docs/`. |
| `demo/` | The video and the scripts in `demo/make/` that recorded it. |

## Checks

From `app/worker` after `npm install`:

- `npm run typecheck`
- `bun test`
- `npm run test:tear` (model tests; `alerts.tear.ts` and `pair.tear.ts` run separately with `npx tear test`)
- `npm run docs -- --check`
- `npm run check:bundle`

From `drive2disk`: `python3 -m unittest discover tests`.

## Generated files

- `docs/reference/{cli,folder-tool,mcp-tools,http-routes,dev-routes}.md` come from `app/worker/scripts/gen-docs.mjs`
  (`npm run docs`); the other reference pages are written by hand. The route tables come from `src/routes.ts`
  (production) and `src/dev/routes.ts` (test build); `--check` fails if code and table differ.
- `drive2disk/dist/drive2disk.pyz` is built by `npm run prebuild` and is not committed.

## Conventions

- `SPEC.md` items end with *Checked by:* and the name of a check: a model-test invariant (`access.tear.ts`
  `drive-disks-read-only`), a unit test, or an end-to-end step (`access-e2e.mjs` a1, journey).
- **[not verified]** in `SPEC.md`: no check covers the item.
- Tags in `results/`: **[ran-model]**, **[ran-local]**, **[ran-deployed]** say where a result was produced;
  **[untested]** marks a step that did not run. Other tags used there (**[measured]**, **[reasoned]**, **[docs]**,
  **[code review only]**) are defined on the page that uses them.
- Names kept from the first spike because deployed state is bound to them: the Worker `archil-spike-d`, the class
  `SpikeD`, the binding `SPIKE`, and `drivesearch` in state paths and storage keys.
