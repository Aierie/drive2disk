/**
 * Stand-ins for the model tests: SQLite in place of Durable Object storage, and a fake Archil control/S3 API
 * behind globalThis.fetch. Only the network boundary is faked; Access and Folders run as deployed.
 * Every fake reply waits a few macrotask hops drawn from the trial's seed, so concurrent calls interleave
 * differently from seed to seed and the same seed replays the same order.
 */
import { Database } from "bun:sqlite";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

// crypto.subtle.digest resolves on a thread pool, which would make the order of concurrent calls vary between
// replays. Same result, resolved in order.
// Bun has no loader that gives a file's bytes, so `import PYZ from "….pyz"` (src/pyz.ts) is the file's path here,
// where wrangler's Data rule gives the Worker its bytes: a path is read, so the hash is the deployed one. Without
// this a job's last step (recording the pyz's hash, src/folders.ts job()) threw in the alerts model, so no
// modelled sync there ended "ready" (pass 13).
/** Put in place by FakeArchil.install(), so in every trial: the harness may give a trial its own crypto after this
 *  module loads. */
export function syncDigest() {
  const subtle = crypto.subtle as any;
  const digest = async (_alg: string, data: ArrayBuffer | Uint8Array | string) => {
    if (typeof data === "string") data = readFileSync(data);
    const b = createHash("sha256").update(data instanceof Uint8Array ? data : new Uint8Array(data)).digest();
    return b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength);
  };
  try { subtle.digest = digest; } catch { /* below */ }
  if (subtle.digest !== digest) Object.defineProperty(subtle, "digest", { value: digest, configurable: true, writable: true });
}
syncDigest();
export const sha256hex = (s: string) => createHash("sha256").update(s).digest("hex");

export function sqlStorage(): SqlStorage {
  const db = new Database(":memory:");
  return {
    exec(q: string, ...b: unknown[]) {
      const rows = db.query(q).all(...(b.map((x) => (x === undefined ? null : x)) as any[])) as Record<string, unknown>[];
      return {
        toArray: () => rows,
        one: () => { if (rows.length !== 1) throw new Error(`expected one row, got ${rows.length}`); return rows[0]; },
        [Symbol.iterator]: () => rows[Symbol.iterator](),
        rowsRead: 0, rowsWritten: 0, columnNames: [], raw: () => rows.map((r) => Object.values(r))[Symbol.iterator](),
      };
    },
  } as unknown as SqlStorage;
}

export interface ArchilUser { disk: string; type: string; ident: string; nickname: string; visibleAt?: number; readOnly?: boolean; createdAt?: number; expiresAt?: number | null }
export type Fault = "post-lost" | "post-late" | "delete-fails";

export class FakeArchil {
  disks = new Set<string>();
  names = new Map<string, string>();          // disk id -> name
  faults: Fault[] = [];                       // one-shot, consumed by the next matching call
  onCreate?: (kind: "disk" | "user", name: string) => void;   // called just before a resource is made
  deletedDisks = new Set<string>();
  users: ArchilUser[] = [];
  ghosts: (ArchilUser & { goneAt: number })[] = [];   // deleted users still listed for a moment
  /** Creates whose answer was lost but which land at Archil a little later (fault "post-late"): run after n more calls. */
  late: { n: number; run: () => void }[] = [];
  landLate() { for (const l of this.late.splice(0)) l.run(); }
  /** Requests between the Worker and Archil. Archil acts on each within seconds (the service assumes within
   *  PENDING_MS of its row), so a jump of minutes lets them land first: a jump never puts one minutes late. */
  flying = 0;
  async land() { while (this.flying > 0) await new Promise((r) => setTimeout(r, 0)); this.landLate(); }
  clock: () => number = Date.now;              // the model's clock (it jumps forward at quiet)
  epoch = 0;                                   // the Durable Object's life (access.tear.ts restarts it)
  private n = 0;
  private rnd: bigint;
  constructor(seed: bigint) { this.rnd = seed | 1n; }
  next() { this.rnd = (this.rnd * 6364136223846793005n + 1442695040888963407n) & ((1n << 64n) - 1n); return Number(this.rnd >> 33n); }
  async hops() { const k = this.next() % 4; for (let i = 0; i < k; i++) await new Promise((r) => setTimeout(r, 0)); }

  install() {
    syncDigest();
    const self = this;
    let u = 0;   // session and token ids, in order (crypto.randomUUID would differ between replays)
    (crypto as any).randomUUID = () => `${(++u).toString(16).padStart(8, "0")}-0000-4000-8000-000000000000`;
    // A call that was running when the object restarted (epoch changed): Archil may have done the work, but the
    // answer reaches nobody.
    globalThis.fetch = (async (input: any, init: any = {}) => {
      const e = self.epoch, r = await handle(input, init);
      if (self.epoch !== e) throw new Error("object restarted: the answer was lost");
      return r;
    }) as typeof fetch;
    const handle = async (input: any, init: any = {}) => {
      const url = new URL(typeof input === "string" ? input : input.url);
      const method = (init.method ?? "GET").toUpperCase();
      self.flying++;
      try { await self.hops(); } finally { self.flying--; }
      for (const l of [...self.late]) if (--l.n <= 0) { self.late.splice(self.late.indexOf(l), 1); l.run(); }
      const ok = (data: unknown) => new Response(JSON.stringify({ success: true, data }), { status: 200 });
      const no = (s: number, e: string) => new Response(JSON.stringify({ success: false, error: e }), { status: s });
      let m: RegExpExecArray | null;
      const fault = (f: Fault) => { const i = self.faults.indexOf(f); if (i < 0) return false; self.faults.splice(i, 1); return true; };
      if (method === "GET" && url.pathname === "/api/disks") return ok([...self.disks].map((id) => ({ id, name: self.names.get(id) })));
      if ((m = /^\/api\/disks\/(dsk-[0-9a-f]{16})$/.exec(url.pathname)) && method === "GET") {
        if (!self.disks.has(m[1])) return no(404, "no such disk");
        const listed = [...self.users.filter((u) => u.disk === m![1] && (u.visibleAt ?? 0) <= self.clock()),
          ...self.ghosts.filter((g) => g.disk === m![1] && g.goneAt > self.clock())];
        return ok({ id: m[1], name: self.names.get(m[1]), authorizedUsers: listed.map((u) => ({ type: u.type, nickname: u.nickname, identifier: u.ident })) });
      }
      if (method === "POST" && url.pathname === "/api/disks") {
        const name = JSON.parse(init.body).name;
        // Archil's disk create is idempotent by name (measured: a second create, even in parallel, answers 200 with
        // the same disk). A new disk is listed at once (measured).
        const have = [...self.disks].find((id) => self.names.get(id) === name);
        const make = () => {
          if ([...self.disks].some((id) => self.names.get(id) === name)) return;
          self.onCreate?.("disk", name);
          const id = "dsk-" + (++self.n).toString(16).padStart(16, "0");
          self.disks.add(id); self.names.set(id, name);
        };
        if (!have && fault("post-late")) { self.late.push({ n: 4 + (self.next() % 6), run: make }); return no(500, "lost answer (lands later)"); }
        make();
        const id = [...self.disks].find((x) => self.names.get(x) === name)!;
        if (fault("post-lost")) return no(500, "lost answer");
        return ok({ diskId: id });
      }
      if (method === "DELETE" && fault("delete-fails")) return no(503, "unavailable");
      if ((m = /^\/api\/disks\/(dsk-[0-9a-f]{16})$/.exec(url.pathname)) && method === "DELETE") {
        if (!self.disks.delete(m[1])) return no(404, "no such disk");
        self.deletedDisks.add(m[1]);
        self.users = self.users.filter((u) => u.disk !== m![1]);
        return ok({});
      }
      if ((m = /^\/api\/disks\/(dsk-[0-9a-f]{16})\/users$/.exec(url.pathname)) && method === "POST") {
        if (!self.disks.has(m[1])) return no(404, "no such disk");
        const b = JSON.parse(init.body), disk = m[1];
        if (process.env.TEAR_PLANT_NO_ARCHIL_EXPIRY) delete b.expiresAt;   // planted: as if the service sent none
        const ident = `${b.type}-${++self.n}`;
        // Archil's list lags a create by up to a few hundred ms (measured 67-347 ms): a new user is missing from the
        // listing for 0, 200 or 400 ms of the model's clock.
        const make = () => {
          if (!self.disks.has(disk)) return;
          self.onCreate?.("user", b.nickname);
          self.users.push({ disk, type: b.type, ident, nickname: b.nickname, visibleAt: self.clock() + (self.next() % 3) * 200, readOnly: b.readOnly !== false,
            createdAt: self.clock(), expiresAt: typeof b.expiresAt === "string" ? Date.parse(b.expiresAt) : null });
        };
        if (fault("post-late")) { self.late.push({ n: 4 + (self.next() % 6), run: make }); return no(500, "lost answer (lands later)"); }
        make();
        if (fault("post-lost")) return no(500, "lost answer");
        return ok(b.type === "s3" ? { s3AccessKeyId: ident, s3SecretKey: "x" } : { identifier: ident, token: "mt-" + ident });
      }
      if ((m = /^\/api\/disks\/(dsk-[0-9a-f]{16})\/users\/(\w+)$/.exec(url.pathname)) && method === "DELETE") {
        const ident = url.searchParams.get("identifier");
        const gone = self.users.filter((u) => u.disk === m![1] && u.ident === ident);
        self.users = self.users.filter((u) => !(u.disk === m![1] && u.ident === ident));
        // A deleted user is sometimes still listed for a moment after the 200 (seen on the deployed races up to
        // ~0.7 s): it stays in the listing for 0, 400 or 800 ms of the model's clock.
        for (const u of gone) self.ghosts.push({ ...u, goneAt: self.clock() + (self.next() % 3) * 400 });
        return gone.length ? ok({}) : no(404, "no such user");
      }
      if (method === "PUT" || method === "GET") return new Response("", { status: 200 });   // S3 writes of service.json / INDEX
      return no(400, `fake archil: ${method} ${url.pathname}`);
    };
  }
}
