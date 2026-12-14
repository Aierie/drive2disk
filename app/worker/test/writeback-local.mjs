/**
 * Write-back (beta): the Worker's wiring, on this machine under `wrangler dev --local` (local only: no Cloudflare
 * account, no deploy, and no call to Google or Archil: no space is created, so nothing reaches Archil).
 * Two runs: the beta off (the default) and on (DS_BETA_WRITEBACK=1).
 *
 *   node test/writeback-local.mjs [outdir]
 *
 * Prints statuses and booleans only; the admin token is random and never printed. Exit 1 if a check fails.
 */
import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const OUT = process.argv[2] ?? "test/out/writeback-local";
mkdirSync(OUT, { recursive: true });
const PORT = 8797, W = `http://127.0.0.1:${PORT}`;
const results = {}, fails = [];
const check = (name, ok, got) => { results[name] = { ok, got }; console.log(`${ok ? "pass" : "FAIL"} - ${name}: ${JSON.stringify(got)}`); if (!ok) fails.push(name); };

async function withWorker(vars, f) {
  const persist = mkdtempSync(join(tmpdir(), "wb-local-"));
  const dev = spawn("npx", ["wrangler", "dev", "src/dev/index.ts", "--local", "--port", String(PORT), "--ip", "127.0.0.1", "--persist-to", persist, ...Object.entries(vars).flatMap(([k, v]) => ["--var", `${k}:${v}`])],
    { stdio: ["ignore", "pipe", "pipe"], detached: true });
  let log = ""; dev.stdout.on("data", (d) => log += d); dev.stderr.on("data", (d) => log += d);
  try {
    for (let i = 0; ; i++) { try { await fetch(`${W}/get`); break; } catch { if (i > 120) throw new Error("wrangler dev did not start"); await new Promise((r) => setTimeout(r, 1000)); } }
    await f();
  } finally {
    try { process.kill(-dev.pid, "SIGTERM"); } catch {}
    await new Promise((r) => setTimeout(r, 1500));
    writeFileSync(join(OUT, `wrangler-${vars.DS_BETA_WRITEBACK ? "on" : "off"}.log`), log.replace(/local-admin-[0-9a-f]+/g, "local-admin-<redacted>"));
    rmSync(persist, { recursive: true, force: true });
  }
}

const ADMIN = "local-admin-" + randomBytes(16).toString("hex");
const api = async (method, path, body, token = ADMIN) => {
  const r = await fetch(W + path, { method, headers: { "content-type": "application/json", ...(token ? { "x-drive2disk-token": token } : {}) }, body: body ? JSON.stringify(body) : undefined });
  return { status: r.status, json: await r.json().catch(() => null) };
};
const base = { PUBLIC_BASE: W, DS_ADMIN_TOKEN: ADMIN, ARCHIL_API_KEY: "unused" };

await withWorker(base, async () => {
  const st = await api("GET", "/admin/api/state");
  check("off: state answers, writeback is null", st.status === 200 && st.json.writeback === null, { status: st.status, writeback: st.json?.writeback });
  const on = await api("POST", "/admin/api/spaces/team-notes-a1b2c3/writeback", { action: "on" });
  check("off: the write-back route answers 404 beta-off", on.status === 404 && on.json?.code === "beta-off", { status: on.status, code: on.json?.code });
  const page = await (await fetch(`${W}/admin`)).text();
  check("off: the admin page is served (the block shows only when state.writeback is set)", page.includes("function wbBlock(f)") && page.includes("!STATE.writeback"), true);
});

await withWorker({ ...base, DS_BETA_WRITEBACK: "1" }, async () => {
  const st = await api("GET", "/admin/api/state");
  check("on: state lists write-back (empty)", st.status === 200 && Array.isArray(st.json.writeback) && st.json.writeback.length === 0, { status: st.status, writeback: st.json?.writeback });
  const noTok = await api("POST", "/admin/api/spaces/team-notes-a1b2c3/writeback", { action: "on" }, null);
  check("on: without the admin token, 401", noTok.status === 401, { status: noTok.status });
  const none = await api("POST", "/admin/api/spaces/team-notes-a1b2c3/writeback", { action: "on" });
  check("on: a space that does not exist is refused, nothing else happens", none.status === 400 && /No such space/.test(none.json?.error ?? ""), { status: none.status, error: none.json?.error });
  const bad = await api("POST", "/admin/api/spaces/team-notes-a1b2c3/writeback", { action: "bogus" });
  check("on: an unknown action is refused", bad.status === 400 && bad.json?.code === "action", { status: bad.status, code: bad.json?.code });
  const led = await api("GET", "/admin/api/ledger");
  check("on: no alarm is set with no write-back rows", led.status === 200 && led.json.alarm === null, { status: led.status, alarm: led.json?.alarm });
});

writeFileSync(join(OUT, "results.json"), JSON.stringify(results, null, 1) + "\n");
console.log(fails.length ? `${fails.length} check(s) failed` : "all checks passed");
process.exit(fails.length ? 1 : 0);
