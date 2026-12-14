#!/usr/bin/env node
// Builds the production Worker (src/index.ts, as wrangler.jsonc names it) and the test build (src/dev/index.ts) with
// `wrangler deploy --dry-run`, which uploads nothing, and checks that no test-build code is in production:
// none of the markers below may appear in the production bundle, and every one must appear in the test build's (so
// the check is shown able to fail). Exit 1 on any miss.
//
//   node scripts/check-bundle.mjs
import { execFileSync } from "node:child_process";
import { mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const MARKERS = ["DS_TEST_FAULTS", "DS_DEV_SEED", "DS_QA_KEY", "D_ADMIN_KEY", "x-admin-key", "/me/qa-signin", "/admin/api/test/fault",
  "/admin/api/dev/seed", "/ds/", "/bench/run", "ac:sessionMs", "ds:testflags", "DS_ALERT_LOCAL_TEST", "test fault"];

function bundle(entry) {
  const out = mkdtempSync(join(tmpdir(), "d2d-bundle-"));
  try {
    execFileSync("npx", ["wrangler", "deploy", "--dry-run", "--outdir", out, ...(entry ? [entry] : [])], { stdio: ["ignore", "pipe", "pipe"], env: { ...process.env, CLOUDFLARE_API_TOKEN: process.env.CLOUDFLARE_API_TOKEN ?? "dummy" } });
    return readdirSync(out).filter((f) => f.endsWith(".js")).map((f) => readFileSync(join(out, f), "utf8")).join("\n");
  } finally { rmSync(out, { recursive: true, force: true }); }
}

const prod = bundle(null), dev = bundle("src/dev/index.ts");
let bad = 0;
for (const m of MARKERS) {
  const inProd = prod.includes(m), inDev = dev.includes(m);
  if (inProd) bad++;
  if (!inDev) bad++;
  console.log(`${inProd ? "FAIL" : "ok  "} production ${inProd ? "contains" : "lacks"} ${JSON.stringify(m)}; test build ${inDev ? "has it" : "LACKS IT (marker is stale)"}`);
}
console.log(`production bundle ${prod.length} bytes, test build ${dev.length} bytes`);
console.log(bad ? `check-bundle: ${bad} problem(s)` : "check-bundle: no test-build code in the production bundle");
process.exit(bad ? 1 : 0);
