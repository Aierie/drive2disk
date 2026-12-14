// The test build: the same service as src/index.ts, composed with what only tests, demos and QA use. It is never
// the production Worker: local tests run it with `wrangler dev` and a config whose main is this file, and a test deploy
// would use its own Worker name. Each part below is still off unless its own variable or secret is set.
//
//   DS_TEST_FAULTS=1     POST /admin/api/test/fault (Archil failures, shorter sessions) and the access trace
//   DS_DEV_SEED=1        POST /admin/api/dev/seed (demo folders), on a localhost PUBLIC_BASE only
//   D_ADMIN_KEY          /ds/* (scripted checks and the bench admin), sent as x-admin-key
//   bench token          POST /bench/run (eval agents; the token is set through /ds/bench/key)
//   DS_QA_KEY            POST /me/qa-signin (src/dev/qa-signin.ts)
//   DS_ALERT_LOCAL_TEST=1, DS_ALERT_HOLD_S   an http alert receiver on this machine, and short holds (localhost only)
import { Service, createWorker, type Env, type Extensions } from "../service";
import { archilApi } from "../archil-api";
import { AccessError } from "../access";
import { faultyArchil, setArchilFault } from "./faults";
import { devSeed } from "./seed";
import { benchAdmin, benchRun, type BenchHost } from "./bench";
import { qaSignin } from "./qa-signin";

export interface DevEnv extends Env {
  DS_TEST_FAULTS?: string;
  DS_DEV_SEED?: string;
  D_ADMIN_KEY?: string;
  DS_QA_KEY?: string;
  DS_ALERT_LOCAL_TEST?: string;
  DS_ALERT_HOLD_S?: string;
}

const LOCAL = /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/;
const J = (x: unknown, status = 200) => Response.json(x, { status, headers: { "cache-control": "no-store" } });

/** Tests only: extra rclone flags for one folder (kv ds:testflags:<key>), from this allow-list. With any set, each
 *  round's full run log is kept at spike-d/.runs/<key>/ so a test can time changes against the walk. */
export function testFlags(v: unknown): string[] {
  const a = Array.isArray(v) ? v.map(String) : [];
  const out: string[] = [];
  for (let i = 0; i < a.length; i++) {
    if (a[i] === "-vv") out.push("-vv");
    else if (["--tpslimit", "--checkers", "--transfers"].includes(a[i]) && /^\d{1,3}(\.\d+)?$/.test(a[i + 1] ?? "")) out.push(a[i], a[++i]);
    else throw new Error(`test flag not allowed: ${a[i]}`);
  }
  return out;
}

function devExtensions(ctx: DurableObjectState, env: DevEnv): Extensions {
  const faultsOn = env.DS_TEST_FAULTS === "1";
  const kv = <T>(k: string): T | undefined => {
    const v = ctx.storage.sql.exec<{ v: string }>(`SELECT v FROM d_kv WHERE k = ?`, k).toArray()[0]?.v;
    return v === undefined ? undefined : JSON.parse(v) as T;
  };
  const trace: string[] = [];
  const hold = Number(env.DS_ALERT_HOLD_S);
  return {
    archil: faultsOn ? faultyArchil(archilApi) : undefined,
    sessionMs: faultsOn ? () => kv<number>("ac:sessionMs") ?? undefined : undefined,
    trace: faultsOn ? (m) => { trace.push(`${Date.now() % 1_000_000} ${m}`); if (trace.length > 200) trace.shift(); } : undefined,
    syncFlags: (key) => testFlags(kv(`ds:testflags:${key}`)),
    alerts: env.DS_ALERT_LOCAL_TEST === "1" && LOCAL.test(env.PUBLIC_BASE ?? "")
      ? { localReceivers: true, holdMs: env.DS_ALERT_HOLD_S !== undefined && Number.isFinite(hold) ? hold * 1000 : undefined } : undefined,
    ledger: () => ({ faults: faultsOn, ...(faultsOn ? { trace: trace.slice(-80) } : {}) }),
    routes: (svc, req, u) => devRoutes(svc, ctx, env, req, u),
  };
}

async function devRoutes(svc: Service, ctx: DurableObjectState, env: DevEnv, req: Request, u: URL): Promise<Response | null> {
  if (u.pathname === "/admin/api/test/fault" && req.method === "POST") return admin(svc, req, async () => {
    if (env.DS_TEST_FAULTS !== "1") return J({ error: "Test faults are off on this deploy.", next: "Run the test build with DS_TEST_FAULTS=1 for the race tests." }, 403);
    const b = await req.json().catch(() => ({})) as { kind?: string; n?: number };
    // session-ms: sessions named from now on last n ms (at least a minute; n 0: back to 3 days).
    if (b.kind === "session-ms") {
      const n = Number(b.n ?? 0);
      if (n !== 0 && !(n >= 60_000 && n <= 72 * 3600_000)) return J({ error: "session-ms: n is 0 or 60000 to 259200000 ms" }, 400);
      svc.setKv("ac:sessionMs", n || undefined);
      return J({ ok: true, kind: b.kind, sessionMs: svc.access.sessionMs() });
    }
    if (!["delete-fails", "post-lost", "clear"].includes(String(b.kind))) return J({ error: "kind: delete-fails, post-lost, clear or session-ms" }, 400);
    setArchilFault(b.kind as "delete-fails" | "post-lost" | "clear", Math.max(1, Math.min(100000, Number(b.n ?? 1))));
    return J({ ok: true, kind: b.kind });
  });
  if (u.pathname === "/admin/api/dev/seed" && req.method === "POST") {
    if (env.DS_DEV_SEED !== "1" || !LOCAL.test(env.PUBLIC_BASE ?? "")) return null;
    return admin(svc, req, async () => {
      const body = await req.json().catch(() => ({})) as { items?: unknown };
      return J({ keys: devSeed(ctx.storage.sql, svc.folders, Array.isArray(body.items) ? body.items : []) });
    });
  }
  const bench: BenchHost = { kvGet: (k) => svc.kv(k), kvSet: (k, v) => svc.setKv(k, v), kvDel: (k) => svc.setKv(k, undefined), client: () => svc.readonlyExec() };
  if (u.pathname === "/bench/run" && req.method === "POST") return benchRun(bench, req);
  if (!u.pathname.startsWith("/ds/")) return null;
  // Scripted checks and the bench admin: the development key, not the admin token.
  if (!env.D_ADMIN_KEY || req.headers.get("x-admin-key") !== env.D_ADMIN_KEY) return J({ error: "admin key required" }, 403);
  const f = svc.folders, key = u.searchParams.get("key") ?? "";
  if (u.pathname === "/ds/bench" || u.pathname.startsWith("/ds/bench/")) return benchAdmin(bench, u);
  if (u.pathname === "/ds/folders") return J({ folders: f.view(), ticks: f.ticks().slice(-Number(u.searchParams.get("ticks") ?? 10)), alarm: await ctx.storage.getAlarm() });
  if (req.method !== "POST") return J({ error: "not found" }, 404);
  if (u.pathname === "/ds/tick") return J(await f.tick());
  if (u.pathname === "/ds/add") return J(await f.add(u.searchParams.get("link") ?? "", u.searchParams.get("as") ?? ""));
  if (u.pathname === "/ds/testflags") {
    const body = await req.json().catch(() => ({})) as { flags?: unknown };
    const flags = testFlags(body.flags ?? []);
    svc.setKv(`ds:testflags:${key}`, flags);
    return J({ flags });
  }
  if (u.pathname === "/ds/sync") { f.syncNow(key); return J({ syncing: true }); }
  if (u.pathname === "/ds/remove") { f.remove(key); return J({ removing: true }); }
  if (u.pathname === "/ds/index") { await f.writeIndex(); return J({ ok: true }); }
  return J({ error: "not found" }, 404);
}

/** An admin-token route of the test build: the same check, and the same error answers, as the service's own. */
async function admin(svc: Service, req: Request, f: () => Promise<Response>): Promise<Response> {
  try { await svc.access.requireAdmin(req); return await f(); }
  catch (e) { if (e instanceof AccessError) return J(e.json(), e.status); throw e; }
}

export class SpikeD extends Service {
  constructor(ctx: DurableObjectState, env: DevEnv) { super(ctx, env, devExtensions(ctx, env)); }
}

export default createWorker({ meRoute: (req, env, session) => qaSignin(req, env as DevEnv, session) });
