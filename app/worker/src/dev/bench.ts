/**
 * Read-only command route for eval agents ("bench"): an agent in its own cloud VM sends one shell script, which runs
 * with bash in a fresh Archil exec VM, the disk mounted read-only, working directory the configured store's top
 * directory, extraction and OCR tools unpacked. The Archil key never leaves the Worker; the agent holds only the bench
 * token (sent as x-bench-key, injected by its environment's proxy), whose SHA-256 is all the DO keeps.
 *
 *   POST /bench/run          body: the script (text). Answer: {exitCode, stdout, stderr, ms}
 *   POST /ds/bench/key       admin: new token, returned once (the old one stops working)
 *   POST /ds/bench/store?path=spike-d/store/<key>   admin: which store /bench/run uses
 *   POST /ds/bench/off       admin: disable the route
 */
import { ExecClient } from "../exec-client";

const TOOLS = "spike-d/.tools/ocr-jammy.tar";
const MAX_SCRIPT = 64 * 1024;

export interface BenchHost {
  kvGet<T>(k: string): T | undefined;
  kvSet(k: string, v: unknown): void;
  kvDel(k: string): void;
  client(): ExecClient;   // readonly mount
}

async function sha256(s: string): Promise<string> {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function b64(s: string): string {
  const bytes = new TextEncoder().encode(s);
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin);
}

export async function benchAdmin(h: BenchHost, u: URL): Promise<Response> {
  if (u.pathname === "/ds/bench/key") {
    const tok = "bk_" + crypto.randomUUID().replace(/-/g, "") + crypto.randomUUID().replace(/-/g, "");
    h.kvSet("bench:keyhash", await sha256(tok));
    return Response.json({ token: tok, note: "shown once; store it as the environment's network secret (header x-bench-key) for this Worker's host" });
  }
  if (u.pathname === "/ds/bench/store") {
    const path = u.searchParams.get("path") ?? "";
    if (!/^spike-d\/store\/[a-z0-9][a-z0-9-]{0,63}$/.test(path)) return Response.json({ error: "path must be spike-d/store/<store>" }, { status: 400 });
    h.kvSet("bench:store", path);
    return Response.json({ store: path });
  }
  if (u.pathname === "/ds/bench/off") { h.kvDel("bench:keyhash"); return Response.json({ off: true }); }
  if (u.pathname === "/ds/bench") {
    return Response.json({ enabled: !!h.kvGet("bench:keyhash"), store: h.kvGet("bench:store") ?? null, calls: h.kvGet<number>("bench:calls") ?? 0 });
  }
  return Response.json({ error: "no such route" }, { status: 404 });
}

export async function benchRun(h: BenchHost, req: Request): Promise<Response> {
  const want = h.kvGet<string>("bench:keyhash");
  const got = req.headers.get("x-bench-key") ?? "";
  if (!want || !got || (await sha256(got)) !== want) return Response.json({ error: "bench token required" }, { status: 403 });
  const store = h.kvGet<string>("bench:store");
  if (!store) return Response.json({ error: "no store configured" }, { status: 409 });
  const script = await req.text();
  if (!script.trim()) return Response.json({ error: "empty script" }, { status: 400 });
  if (script.length > MAX_SCRIPT) return Response.json({ error: `script over ${MAX_SCRIPT} bytes` }, { status: 413 });
  const c = h.client();
  const root = c.mountBase;
  const cmd = `printf '%s' '${b64(script)}' | base64 -d > /tmp/run.sh; `
    + `(tar -C / -xf ${root}/${TOOLS} && ldconfig) >/dev/null 2>&1; `
    + `cd ${root}/${store} && exec bash /tmp/run.sh`;
  const t0 = Date.now();
  const r = await c.run(cmd, { timeoutSeconds: 280 });
  h.kvSet("bench:calls", (h.kvGet<number>("bench:calls") ?? 0) + 1);
  return Response.json({ exitCode: r.exitCode, stdout: r.stdout, stderr: r.stderr, ms: Date.now() - t0 });
}
