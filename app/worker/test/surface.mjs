#!/usr/bin/env node
// What the production Worker answers without credentials, route by route: every row of src/routes.ts, every test-build
// route (src/dev/routes.ts) and the spike's retired paths, each requested once with no token, cookie or key, under
// `wrangler dev --local` (nothing leaves this machine). Prints JSON: path -> [status, content-type]. Run it on two
// commits and diff the output to see what a change did to the unauthenticated surface.
//
//   node test/surface.mjs [port]
import { spawn } from "node:child_process";
import { readFileSync } from "node:fs";

const PORT = Number(process.argv[2] ?? 8796), W = `http://127.0.0.1:${PORT}`;
const RETIRED = ["/app", "/app/login", "/app/api/folders", "/d-sync", "/d-psync", "/d-gwrite", "/d-agent", "/d-files", "/d-stats", "/oauth/status",
  "/oauth/google/link", "/oauth/google/disconnect", "/oauth/google/changes", "/src/a/x", "/srca/a/x", "/tree/00000000-0000-0000-0000-000000000000/x",
  "/echo", "/run", "/reset", "/files", "/report"];
const rows = (file, name) => [...readFileSync(file, "utf8").matchAll(/method: "([^"]+)", path: "([^"]+)"/g)].map((m) => ({ method: m[1].split(",")[0].trim(), path: m[2], from: name }));
const targets = [...rows("src/routes.ts", "routes"), ...(() => { try { return rows("src/dev/routes.ts", "dev"); } catch { return []; } })(),
  ...RETIRED.map((p) => ({ method: "GET", path: p, from: "retired" })), ...RETIRED.map((p) => ({ method: "POST", path: p, from: "retired" }))];
const DEV_PATHS = ["/admin/api/test/fault", "/admin/api/dev/seed", "/me/qa-signin", "/bench/run", "/ds/folders", "/ds/bench", "/ds/tick", "/ds/add", "/ds/testflags", "/ds/sync", "/ds/remove", "/ds/index"];
for (const p of DEV_PATHS) if (!targets.some((t) => t.path === p)) targets.push({ method: p === "/ds/folders" || p === "/ds/bench" ? "GET" : "POST", path: p, from: "dev" });

const vars = { PUBLIC_BASE: W, DS_ADMIN_TOKEN: "surface-test-admin-token-not-secret", ARCHIL_API_KEY: "unused" };
const dev = spawn("npx", ["wrangler", "dev", "--local", "--port", String(PORT), "--ip", "127.0.0.1", "--persist-to", `/tmp/d2d-surface-${PORT}`,
  ...Object.entries(vars).flatMap(([k, v]) => ["--var", `${k}:${v}`])], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-dev.pid, "SIGTERM"); } catch {} };
try {
  for (let i = 0; ; i++) { try { await fetch(`${W}/get`); break; } catch { if (i > 120) throw new Error("wrangler dev did not start"); await new Promise((r) => setTimeout(r, 1000)); } }
  const out = {};
  for (const t of targets) {
    const path = t.path.replace(/:[A-Za-z_]+/g, (m) => (m === ":provider" ? "google" : m === ":key" ? "k-000000" : "x"));
    const r = await fetch(W + path, { method: t.method, redirect: "manual", ...(t.method === "POST" ? { body: "{}", headers: { "content-type": "application/json" } } : {}) });
    await r.arrayBuffer();
    out[`${t.method} ${t.path}`] = [r.status, (r.headers.get("content-type") ?? "").split(";")[0]];
  }
  console.log(JSON.stringify(out, Object.keys(out).sort(), 1));
} finally { stop(); }
