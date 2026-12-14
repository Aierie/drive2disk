/**
 * Model test: the sync scheduler (Folders.tick and Folders.job in src/folders.ts). Drive changes arrive while a
 * job is listing or copying, ticks read the change feed at any point, and execs finish only when the model says
 * so. The question: when the folder says "nothing pending" and is idle, is every change the service has read
 * from the feed in the store?
 *
 * Faked: Drive (folder metadata, change feed) and the execs (listing, rclone copy, extraction, mirror) at their
 * method boundary. tick() and job() and their bookkeeping (dirty_seq, done_seq, gate, buffers) run as deployed.
 *
 *   npx tear test test/tear/sync.tear.ts --runs 300
 */
import { assert, choice, host, test, type Choice } from "@anomaly/tear/mbt";
import { Folders } from "../../src/folders";
import { FakeArchil, sqlStorage } from "./fakes";
import { Wake } from "../../src/wake";

type Act = { op: "edit" } | { op: "add" } | { op: "tick" } | { op: "now" } | { op: "exec"; fail?: boolean } | { op: "restart" } | { op: "autosync"; on: boolean };
type Reply = string;

interface Exec { kind: "list" | "copy"; resolve: (r: { exitCode: number; stdout: string; stderr: string }) => void; fail?: boolean }
interface App {
  folders: Folders; archil: FakeArchil; pending: Set<Promise<unknown>>; wake: Wake; alarm: number | null;
  drive: { files: string[]; log: { v: number; fileId: string }[]; v: number };
  execs: Exec[];
  feedSeen: number;      // Drive version of the newest change the service has consumed from the feed (its saved page token)
  kv: Map<string, unknown>;
  stored: number;        // Drive version the last finished copy saw
  make: () => Folders;   // a new object over the same storage (a deploy or eviction restarts the Durable Object)
  stuck: string[];       // a tick that left a folder syncing with no job running in this object
}
interface Snap { stuck: string[]; alarmOk: string | null; backwards: string[]; dirty: number; done: number; state: string; running: boolean; execs: number; feedSeen: number; stored: number; driveV: number; error: string | null }

const sv = host<App, Act, Reply, Snap>({
  async open(ctx) {
    const archil = new FakeArchil(ctx.seed);
    archil.install();
    const sql = sqlStorage();
    const kv = new Map<string, unknown>();
    const env = { ARCHIL_API_KEY: "k", ARCHIL_DISK_ID: "dsk-ffffffffffffffff", GOOGLE_CLIENT_ID: "g" };
    const app: App = { archil, pending: new Set(), drive: { files: ["f1", "f2"], log: [], v: 0 }, execs: [], feedSeen: 0, stored: -1, alarm: null, stuck: [], kv } as unknown as App;
    let retire = () => {};
    app.make = () => {
    // Each object reaches storage through its own handle; a restart cuts the old one off, as the old object's code
    // is gone (its unfinished job can write nothing more).
    retire();
    let gone = false;
    retire = () => { gone = true; };
    const osql = { exec: (q: string, ...b: unknown[]) => { if (gone) throw new Error("this object was restarted"); return sql.exec(q, ...b); } } as unknown as typeof sql;
    const folders = new Folders({
      sql: osql, env, controlBase: "https://control.fake.archil", connected: () => true, accessToken: async () => ({ access: "a", expiresIn: 3600 }),
      kvGet: (k) => structuredClone(kv.get(k)) as any, kvSet: (k, v) => { if (!gone) kv.set(k, structuredClone(v)); }, wake: () => void (app.folders === folders && app.wake.sync()),
    });
    app.wake = new Wake([(n) => folders.wakeAt(n)], { setAlarm: (t: number) => { app.alarm = t; }, deleteAlarm: () => { app.alarm = null; } });
    const f = folders as any;
    f.folderMeta = async () => { await archil.hops(); return { name: "fa" }; };
    f.startPageToken = async () => { await archil.hops(); return String(app.drive.log.length); };
    f.fetchChanges = async (_a: string, token: string) => {
      // The feed read can take long enough (several pages, retries) for a job to finish meanwhile.
      for (let i = 0; i < 6; i++) await archil.hops();
      const from = Number(token), changes = app.drive.log.slice(from);
      return { changes: changes.map((c) => ({ fileId: c.fileId, parents: ["root-fa"] })), newToken: String(app.drive.log.length), calls: 1 };
    };
    f.drain = async () => {};
    f.mirror = async () => { await archil.hops(); };
    f.extract = async () => { await archil.hops(); return { exit: 0, files: app.drive.files.length, by: {}, driveFiles: app.drive.files.length, skipped: 0, skippedList: [] }; };
    // An exec waits until the model runs an "exec" action; what it sees of Drive is Drive at that moment.
    f.execTracked = (_key: string, _c: unknown, cmd: string) => new Promise((resolve) => { if (app.folders === folders) app.execs.push({ kind: cmd.includes("inv.py") ? "list" : "copy", resolve }); });
    return folders;
    };
    app.folders = app.make();
    // Marks only ever go up, and a folder is never further than it has been asked to be: recorded by SQLite itself,
    // so a write from a stale read is seen whichever code path makes it.
    sql.exec(`CREATE TABLE backwards (what TEXT)`);
    sql.exec(`CREATE TRIGGER dirty_down AFTER UPDATE OF dirty_seq ON ds_folders WHEN NEW.dirty_seq < OLD.dirty_seq
      BEGIN INSERT INTO backwards VALUES ('dirty_seq ' || OLD.dirty_seq || ' -> ' || NEW.dirty_seq); END`);
    sql.exec(`CREATE TRIGGER done_down AFTER UPDATE OF done_seq ON ds_folders WHEN NEW.done_seq < OLD.done_seq
      BEGIN INSERT INTO backwards VALUES ('done_seq ' || OLD.done_seq || ' -> ' || NEW.done_seq); END`);
    sql.exec(`CREATE TRIGGER done_ahead AFTER UPDATE ON ds_folders WHEN NEW.done_seq > NEW.dirty_seq
      BEGIN INSERT INTO backwards VALUES ('done_seq ' || NEW.done_seq || ' > dirty_seq ' || NEW.dirty_seq); END`);
    const now = new Date().toISOString();
    sql.exec(`INSERT INTO ds_folders (key, drive_id, title, created_at, state) VALUES ('fa', 'drive-fa-000000', 'fa', ?, 'queued')`, now);
    kv.set("ds:pageToken", "0");   // as add() does before the first job (src/folders.ts add: the feed's start token)
    app.wake.sync();   // as the request that added it would
    return app;
  },
  act(app, a) {
    const run = async (): Promise<Reply> => {
      const d = app.drive;
      if (a.op === "edit") { d.v++; d.log.push({ v: d.v, fileId: d.files[d.v % d.files.length] }); return `v${d.v}`; }
      if (a.op === "add") { d.v++; const id = `f${d.files.length + 1}`; d.files.push(id); d.log.push({ v: d.v, fileId: id }); return `v${d.v}`; }
      if (a.op === "now") { app.folders.syncNow("fa"); return "sync now"; }
      if (a.op === "autosync") { await app.folders.setAutosync("fa", a.on); return `autosync ${a.on ? "on" : "off"}`; }
      if (a.op === "restart") {
        // The old object's code is gone: its job never hears from its exec again (that exec is stopped by drain()).
        app.execs = []; app.folders = app.make(); app.wake.sync();
        return "restarted";
      }
      if (a.op === "tick") {
        const obj = app.folders;
        const r = await obj.tick();
        if (app.folders !== obj) return JSON.stringify({ started: r.started, note: r.note, by: "the object before a restart" });
        const row = app.folders.rows()[0], jobs = (app.folders as any).jobs as Map<string, unknown>;
        if (row.state === "syncing" && !jobs.has(row.key) && row.dirty_seq > row.done_seq && !row.last_error && Date.now() >= row.next_try)
          app.stuck.push(`after a tick, '${row.key}' is ${row.state} (${row.phase}) with no job running in this object; lease ${Math.round((row.lease_until - Date.now()) / 1000)} s`);
        return JSON.stringify({ started: r.started, note: r.note });
      }
      const e = app.execs.shift();
      if (!e) return "no exec";
      if (a.fail) { e.resolve({ exitCode: 1, stdout: "", stderr: "boom" }); return `${e.kind} failed`; }
      if (e.kind === "list") {
        const files = d.files.map((id) => ({ id, d: false }));
        e.resolve({ exitCode: 0, stdout: JSON.stringify({ event: "remote", rootId: "root-fa", files, items: files.length }) + "\n", stderr: "" });
        return `listed at v${d.v}`;
      }
      app.stored = d.v;
      e.resolve({ exitCode: 0, stdout: JSON.stringify({ event: "rclone", exit: 0 }) + "\n" + JSON.stringify({ event: "end" }) + "\n", stderr: "" });
      return `copied v${d.v}`;
    };
    const p = run().finally(() => app.wake.sync()); app.pending.add(p); p.finally(() => app.pending.delete(p));
    return p;
  },
  async settle(app) {
    // Quiet: every act answered, and the job (if any) is either finished or waiting for its next exec.
    for (let i = 0; i < 300; i++) {
      await Promise.allSettled([...app.pending]);
      await new Promise((r) => setTimeout(r, 0));
      const jobs = (app.folders as any).jobs as Map<string, Promise<void>>;
      if (!app.pending.size && (!jobs.size || app.execs.length >= jobs.size) && i > 5) break;
    }
  },
  observe(app) {
    const r = app.folders.rows()[0];
    // Consumed = before the saved page token. A read whose token was never saved (its object restarted first) is read
    // again by the next tick; the marks are saved before the token, so a change past the token is never lost.
    const tok = Number(app.kv.get("ds:pageToken") ?? 0);
    app.feedSeen = tok > 0 ? app.drive.log[tok - 1].v : 0;
    const now = Date.now(), due = app.wake.due(now);
    const alarmOk = due !== null && (app.alarm === null || app.alarm > due + 50) ? `due at +${due - now} ms, alarm ${app.alarm === null ? "not set" : `at +${app.alarm - now} ms`}`
      : due === null && app.alarm !== null ? "nothing due but an alarm is set" : null;
    return { stuck: app.stuck, alarmOk, backwards: (app.folders as any).h.sql.exec(`SELECT what FROM backwards`).toArray().map((x: any) => x.what), dirty: r.dirty_seq, done: r.done_seq, state: r.state, running: (app.folders as any).jobs.has("fa"), execs: app.execs.length,
      feedSeen: app.feedSeen, stored: app.stored, driveV: app.drive.v, error: r.last_error };
  },
});

export default test<Act, Record<string, never>, { sv: typeof sv }>({
  id: "sync-no-lost-change",
  maxSteps: 14,
  concurrency: Number(process.env.TEAR_WIDTH ?? 2),
  hosts: { sv },
  state: () => ({}),
  choices(w): Choice<Act>[] {
    const c = [choice<Act>({ op: "edit" }, 2), choice<Act>({ op: "add" }), choice<Act>({ op: "tick" }, 3), choice<Act>({ op: "now" }), choice<Act>({ op: "restart" }), choice<Act>({ op: "autosync", on: false }), choice<Act>({ op: "autosync", on: true })];
    if (w.apps.sv.execs.length) c.push(choice<Act>({ op: "exec" }, 4), choice<Act>({ op: "exec", fail: true }));
    return c;
  },
  act(w, a) { w.hosts.sv.send(a); },
  check(w) {
    const s = w.snapshots.sv;
    for (const b of s.backwards) assert(false, "marks-never-go-back", b);
    for (const x of s.stuck) assert(false, "a-restart-never-strands-a-sync", x);
    if (s.alarmOk) assert(false, "alarm-follows-rows", s.alarmOk);
    if (!s.running && s.state === "ready" && s.dirty === s.done) {
      assert(s.stored >= s.feedSeen, "idle-folder-has-every-seen-change",
        `the folder says nothing is pending, but the store was copied at Drive v${s.stored} and the feed has already shown changes up to v${s.feedSeen}`);
    }
  },
});
