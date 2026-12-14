/**
 * The routes only the test build (src/dev/index.ts) serves, for docs/reference/dev-routes.md. The production Worker
 * answers 404 on every one of them. Data only, like src/routes.ts, and checked the same way by `npm run docs -- --check`
 * against the paths src/dev/index.ts and src/dev/qa-signin.ts compare.
 */
export interface DevRoute {
  method: string;
  path: string;
  /** Who may call, and what turns the route on. */
  needs: string;
  summary: string;
  source: "dev/index.ts" | "dev/qa-signin.ts";
}

export const DEV_ROUTES: DevRoute[] = [
  { method: "POST", path: "/admin/api/test/fault", needs: "admin token; DS_TEST_FAULTS=1 (else 403)", source: "dev/index.ts", summary: "Archil failures for the race tests (delete-fails, post-lost, clear) and shorter sessions (session-ms)." },
  { method: "POST", path: "/admin/api/dev/seed", needs: "admin token; DS_DEV_SEED=1 and a localhost PUBLIC_BASE (else 404)", source: "dev/index.ts", summary: "Adds folders and spaces that look synced, with nothing behind them, for local demos and the local alert test." },
  { method: "POST", path: "/me/qa-signin", needs: "the DS_QA_KEY secret in x-qa-key (else 404)", source: "dev/qa-signin.ts", summary: "Signs an @qa.drive2disk.invalid identity in to /me, so an agent can test browser approval." },
  { method: "POST", path: "/bench/run", needs: "the bench token (x-bench-key), set through /ds/bench/key", source: "dev/index.ts", summary: "Runs an eval agent's script in an exec VM with one store mounted read-only." },
  { method: "GET", path: "/ds/folders", needs: "D_ADMIN_KEY in x-admin-key", source: "dev/index.ts", summary: "Folder rows, recent ticks and the alarm." },
  { method: "GET, POST", path: "/ds/bench", needs: "D_ADMIN_KEY in x-admin-key", source: "dev/index.ts", summary: "Bench settings: /ds/bench/key (new token), /ds/bench/store, /ds/bench/off." },
  { method: "POST", path: "/ds/tick", needs: "D_ADMIN_KEY in x-admin-key", source: "dev/index.ts", summary: "Runs one sync tick." },
  { method: "POST", path: "/ds/add", needs: "D_ADMIN_KEY in x-admin-key", source: "dev/index.ts", summary: "Adds a folder by link." },
  { method: "POST", path: "/ds/testflags", needs: "D_ADMIN_KEY in x-admin-key", source: "dev/index.ts", summary: "Extra rclone flags for one folder (timing tests)." },
  { method: "POST", path: "/ds/sync", needs: "D_ADMIN_KEY in x-admin-key", source: "dev/index.ts", summary: "Syncs one folder now." },
  { method: "POST", path: "/ds/remove", needs: "D_ADMIN_KEY in x-admin-key", source: "dev/index.ts", summary: "Removes one folder." },
  { method: "POST", path: "/ds/index", needs: "D_ADMIN_KEY in x-admin-key", source: "dev/index.ts", summary: "Rewrites INDEX.md and INDEX.json." },
];
