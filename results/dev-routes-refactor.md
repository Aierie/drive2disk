# The production Worker without test code (14 Dec 2026)

Branch `dev-routes-refactor`. Asked: take the development-only routes out of the production Worker and give what tests,
demos and QA need through injection, so the submitted code is modular and tidy. The reviewer wrote the plan from the code
before anything changed. Nothing was deployed. Tags: [ran-local] run on this machine for this page, [ran-model] the
Tear model tests, [untested] not run.

## What changed

- **`src/service.ts`** (476 lines) is the service: the Durable Object class `Service` and `createWorker()`. It has no
  test switch. It takes an optional `Extensions` object (routes tried before its 404, a wrapped Archil call, a session
  length, a trace, rclone flags for one folder, local alert settings, extra ledger fields) and the Worker factory
  takes `WorkerExtensions` (routes before the object, a `/me` route).
- **`src/index.ts`** (7 lines), the production entry, composes it with nothing: `export class SpikeD extends Service {}`
  and `export default createWorker()`. The class keeps the name `SpikeD` because the deployed object's storage is bound
  to it. `wrangler.jsonc` is unchanged.
- **`src/dev/index.ts`**, the test build, composes the same service with fault injection (`dev/faults.ts`), demo seeding
  (`dev/seed.ts`), the evaluation routes `/ds/*` and `/bench/run` (`dev/bench.ts`) and QA sign-in (`dev/qa-signin.ts`).
  Each part is still off unless its own variable or secret is set, as before. The local tests run it with
  `wrangler dev src/dev/index.ts`.
- **Modules lost their test checks.** `archil-api.ts` has no fault code; `access.ts` takes `sessionMs`, `archil` and
  `trace` from its host instead of reading `DS_TEST_FAULTS`; `folders.ts` takes `archil` and `syncFlags` and no longer
  has `devSeed` or `testFlags`; `alerts.ts` takes `test: { localReceivers, holdMs }` instead of `DS_ALERT_LOCAL_TEST` and
  `DS_ALERT_HOLD_S`; `mcp.ts` takes an optional `/me` route instead of importing QA sign-in.
- **Deleted, spike only:** the nine-check harness base class (the service now extends `DurableObject`), the `/app`
  pages and their single-folder scheduler, the `/d-*` and `/oauth/*` test routes, `/src`, `/srca`, `/tree` and `/echo`,
  OneDrive and Google Picker tests, `app.ts`, `folders-page.ts`, `port.ts`, `source.ts`, and nine spike test scripts.
  The service no longer imports `contract/`. About 1,100 lines of `src/index.ts` are gone.
- **Routes:** `src/routes.ts` lists production routes only; `src/dev/routes.ts` lists the test build's. `npm run docs`
  checks each against its own entry and writes `docs/reference/http-routes.md` and `docs/reference/dev-routes.md`, and
  fails if a test-build path is also matched in production code.
- **Production text:** the OAuth callback page's title is "drive2disk" (was "archil-spike-d") and its link goes to
  `/admin` (was `/app`, which no longer exists). `GET /admin/api/ledger` no longer has a `faults` field in production.
- **`test/deployed-races.mjs`** no longer redeploys production with faults on. Its fault scenarios need the test build
  at `BASE` and a `REDEPLOY` command; with neither it stops with that message.
- Docs, runbooks and `ARCHITECTURE.md` say the above. `package.json` loses three scripts whose files did not exist
  (`test:local`, `test:standin`, `probe`) and gains `check:bundle`.

## A bug the refactor exposed

`Alerts` delivered webhooks with `this.fetch(...)`, where `fetch` was a getter returning the global `fetch`. Called that
way, workerd's `fetch` throws "Illegal invocation". It worked only because the spike harness had replaced
`globalThis.fetch` with a bound wrapper when its module loaded. With the harness gone, the local alert test failed 11 of
43 checks, every webhook delivery "could not connect" [ran-local]. Fixed: the getter returns a plain function. Had the
harness been removed without this test, production webhooks would have stopped.

## Checks

| Check | Result | Evidence |
|---|---|---|
| `npx tsc --noEmit` | clean [ran-local] | |
| `bun test` | 48 pass, 0 fail [ran-local] | |
| Tear: access, sync, reader, alerts, 300 runs each | 300/300 each [ran-model] | `raw/refactor-20261214/tear-*.txt` |
| Tear: pairing (`pair.tear.ts`, real reader processes), 300 runs | 300/300 [ran-model] | `raw/refactor-20261214/tear-pair.txt` |
| `npm run docs -- --check` | 5 reference pages match the code; every route documented [ran-local] | |
| `npm run check:bundle`: production bundle lacks 14 test-build markers; the test build has all 14 | pass [ran-local] | `raw/refactor-20261214/check-bundle.txt` |
| `test/alerts-local.mjs` (test build under `wrangler dev`) | 43/43 after the fix; 32/43 before it; 43/43 on the old code [ran-local] | `raw/refactor-20261214/alerts-local.txt` |
| `test/mcp/local-e2e.mjs` (sign-in, /me, MCP, QA sign-in through the new `/me` route) | report identical to the old code's, on fresh local state [ran-local] | `raw/refactor-20261214/mcp-local-*.json` |
| `test/writeback-local.mjs` | 2 checks fail, the same 2 on the old code (they expect the beta off; `wrangler.jsonc` turns it on) [ran-local] | |
| Unauthenticated surface: every route requested with no credentials, old code against new (`test/surface.mjs`) | 62 of 102 unchanged, every production route among them; 40 changed, all retired or test-build paths, now 404 | `raw/refactor-20261214/surface-diff.txt` |
| `wrangler.jsonc` | unchanged | `git diff drivesearch-e2e -- app/worker/wrangler.jsonc` is empty |

Two of the 40 surface changes are production paths: `POST /oauth/token` and `/oauth/register` went from 403 to 404. That
run has no Cloudflare Access settings, so those paths fall through to the object; before, the spike's `/oauth/*`
development routes answered them with 403. With Access configured, as in production, the OAuth library serves them,
in front of either version.

The old code for these comparisons: `drivesearch-e2e` at `e831d02` for the surface run; for the local alert and MCP runs,
the `simpler` worktree at `4fc60f1`, which contains `drivesearch-e2e` up to the pass 13 fix.

## Not tested

- **A deploy.** Nothing here ran on Cloudflare. The base class of the live object changes from the harness class to
  `DurableObject`; storage, the class name, the binding and the migration are unchanged, so it should load its data as
  before [untested]. The spike's tables stay in storage, unread.
- **Production deploys come from the `simpler` branch**, which adds a second object (`SVC`) and `/v2` routes. This
  branch does not have them: deploying it as is would drop that binding. Merge into `simpler` first if it is to be
  deployed.
- **State the spike scheduler or test flags left in production** (`app:config`, `ds:testflags:*`) is now ignored. I did
  not read production to see whether any is set [untested].
- **The race tests against a deployed test build** (`deployed-races.mjs` fault scenarios) need a separate test Worker,
  which does not exist yet [untested].
- **The evaluation drivers in `drive2disk/eval/`** called `/d-gwrite` to write test files to Drive. That route is
  deleted; those drivers cannot set up a corpus any more. The measurements they produced stand; re-running them needs a
  Drive writer [untested].
