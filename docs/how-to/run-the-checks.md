# Run the checks

The repository's tests and checks, from the ones that need nothing to the ones that need a deployed service. What
each check has shown, and what was never run, is in [`EVIDENCE.md`](../../EVIDENCE.md); which check covers each
promised behaviour is in [`SPEC.md`](../../SPEC.md).

## No credentials needed

From `app/worker`:

```bash
npm install
```

| Command | What it checks |
| --- | --- |
| `npm run typecheck` | Types (builds the pipeline archive first). |
| `bun test` | Unit tests. |
| `npm run test:tear` | Model tests (`@anomaly/tear`) of access, sync and the reader on a virtual clock with a fake Archil. They take a few minutes. |
| `npm run docs -- --check` | The generated reference pages match the code, and every route is documented. |
| `npm run check:bundle` | The production bundle contains none of the test build's routes or switches. |

Two models in `test/tear/` are not in `test:tear`: `npx tear test test/tear/alerts.tear.ts --runs 300`, and
`pair.tear.ts`, which runs the real reader as processes and needs Python 3 and Linux.

The reader's own checks; run them with `sudo` for the full set (as another user, the checks that need two users are
skipped). From `app/worker`:

```bash
sudo python3 test/lint-reader.py && sudo python3 test/reader-cut.py
```

From `drive2disk`:

```bash
python3 -m unittest discover tests
```

The local end-to-end scripts start the test build under `wrangler dev` and need no account:
`node test/alerts-local.mjs` and `node test/mcp/local-e2e.mjs`. `node test/writeback-local.mjs` has 2 checks that
fail because `wrangler.jsonc` turns the write-back beta on; they failed the same way before the last refactor.

## Regenerate the reference pages

`docs/reference/cli.md`, `folder-tool.md`, `mcp-tools.md`, `http-routes.md` and `dev-routes.md` are written by
`app/worker/scripts/gen-docs.mjs` from the code. Do not edit them by hand. From `app/worker`:

```bash
npm run docs
```

`npm run docs -- --check` writes nothing. It exits 1 when a reference page differs from what the code gives, or when
a route is matched in `src/service.ts` or `src/mcp.ts` but has no row in `src/routes.ts` (or the other way round). The
test build's routes (`src/dev/`) are checked the same way against `src/dev/routes.ts` and listed in `dev-routes.md`.

## Needs a deploy, Archil and Google

With a deployed service ([Deploy](deploy.md)), an Archil disk and API key, and Google connected,
`test/e2e/journey.py`, `test/access-e2e.mjs` and `test/e2e/filetypes.py` run against the deployed service on fresh
Archil sandboxes, and `demo/make/` re-records the video ([the demo page](../../demo/README.md)).
`test/deployed-races.mjs` needs a fault-injecting deploy of the test build as a separate Worker, which is not set up
since the 14 Dec split (`EVIDENCE.md`, row 18).
