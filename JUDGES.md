# For judges

drive2disk turns a Google Drive folder into a folder on an Archil disk that any Linux machine can mount, with the text
of every file extracted (OCR included) and kept in sync once a minute. The admin can end any single machine's access.
Video: [`demo/drive2disk-demo.mp4`](demo/drive2disk-demo.mp4) (2 min 23 s).

## Reading path

| Order | File | What to look for |
|---|---|---|
| 1 | [`demo/README.md`](demo/README.md) | What the video shows, the measured figures, what it does not do. |
| 2 | [`SPEC.md`](SPEC.md) | The promised behaviour. Each item names its check or is marked [not verified]. |
| 3 | [`EVIDENCE.md`](EVIDENCE.md) | Each claim, how it was checked, where it ran, and its status, failures included. |
| 4 | [`app/worker/src/index.ts`](app/worker/src/index.ts) (7 lines) and [`service.ts`](app/worker/src/service.ts) (476) | The production entry and the service it composes: routing, the alarm, the OAuth callbacks, and the extension points the test build uses. |
| 5 | [`app/worker/src/reconcile.ts`](app/worker/src/reconcile.ts) (53) | The rule the access layer follows: rows say what should exist, and reconcile passes delete what they no longer justify. |
| 6 | [`app/worker/src/access.ts`](app/worker/src/access.ts) (1,313) | Tokens, sessions, per-machine Archil users, End and revoke, pairing. |
| 7 | [`app/worker/reader/connect.py`](app/worker/reader/connect.py) (1,189) | What runs on a machine: connect, mount, the guard that cuts a writable space when access ends. |
| 8 | [`app/worker/test/tear/access.tear.ts`](app/worker/test/tear/access.tear.ts) (916) | The model test of the access ledger: actions, invariants, planted bugs. |

Other modules in `app/worker/src/`: `folders.ts` (sync scheduling), `alerts.ts` (email and webhooks), `mcp.ts` (the
MCP server and `/me`), `writeback.ts` (a beta, off by default). The pipeline that runs inside Archil is
[`drive2disk/drive2disk.py`](drive2disk/drive2disk.py) with its handlers in `drive2disk/handlers/`.

## Run it yourself

### No credentials needed

From `app/worker`:

```bash
npm install
```

```bash
npm run typecheck
```

```bash
bun test
```

```bash
npm run test:tear
```

```bash
npm run docs -- --check
```

```bash
npm run check:bundle
```

The model tests take a few minutes. `npx tear test test/tear/alerts.tear.ts --runs 300` and `pair.tear.ts` are the
two models not in `test:tear`; the pairing model runs the real reader as processes and needs Python 3 and Linux.

From `drive2disk`:

```bash
python3 -m unittest discover tests
```

The local end-to-end scripts start the test build under `wrangler dev` and need no account:
`node test/alerts-local.mjs` and `node test/mcp/local-e2e.mjs`. `node test/writeback-local.mjs` has 2 checks that
fail because `wrangler.jsonc` turns the write-back beta on; they failed the same way before the last refactor.

### Needs a deploy, Archil and Google

A Cloudflare account, an Archil disk and API key, and a Google OAuth client (see the README's Deploy section). Then
`test/e2e/journey.py`, `test/access-e2e.mjs` and `test/e2e/filetypes.py` run against the deployed service on fresh
Archil sandboxes, and `demo/make/` re-records the video.

## Production and test builds

`app/worker/src/index.ts` is what deploys. `app/worker/src/dev/index.ts` is a separate test build that adds:

- fault injection for the race tests (only with `DS_TEST_FAULTS=1`);
- demo seeding (only with `DS_DEV_SEED` on a localhost address);
- QA sign-in for agents running end-to-end checks (only with the `DS_QA_KEY` secret, and only for addresses ending in
  `@qa.drive2disk.invalid`, a domain that cannot exist);
- evaluation routes `/ds/*` (only with the `D_ADMIN_KEY` secret) and `/bench/run` (only with a bench token set
  through `/ds/bench/key`).

Production imports none of it. `npm run check:bundle` builds both and checks that 14 markers of the test build are
absent from the production bundle. The two route lists are generated separately: `docs/reference/http-routes.md` and
`docs/reference/dev-routes.md`. This split was made on 14 Dec ([`results/dev-routes-refactor.md`](results/dev-routes-refactor.md)).
This repository's first commit was then deployed to production and checked end to end there
([`results/production-check.md`](results/production-check.md)).

## Not verified

From `SPEC.md` and `demo/README.md`:

- a real 3-day credential expiry (only shortened lives were run end to end);
- disconnecting Google on a deployed service;
- two people saving the same file at once;
- search over a large space;
- Linux other than Ubuntu 24.04; macOS is not supported;
- Google's app verification: in Testing mode, consent lasts 7 days;
- the write-back beta against live Drive.

Known open items: three informational findings of the OWASP review (`results/owasp-review.md`), and an alert digest
whose subject counts removals as "recovered" (`results/alerts-prod.md`).

## Provenance

- Built during the hackathon with coding agents directed by the owner. Reviews marked "a separate agent" or "the
  reviewer" in `results/` were done by another agent reading the code.
- This repository is a single-commit import of the development repository, with account details removed: hosts read
  `example.workers.dev`, and Drive and disk IDs read `<drive-id>` and `dsk-<disk-id>`. Commit IDs in `results/` refer
  to the development repository.
- The raw evidence (logs, transcripts, footage) is not included; see the end of [`EVIDENCE.md`](EVIDENCE.md).
