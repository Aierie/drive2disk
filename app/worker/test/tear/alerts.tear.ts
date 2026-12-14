/**
 * Model test: alerts for a folder that fails to sync (src/alerts.ts) on top of the real scheduler (src/folders.ts).
 * The folder's Drive folder goes to the trash and back, Archil's execs fail and work again, a sync is held open
 * while time passes, the folder is removed, the object restarts (cutting a held sync), and time passes the way the
 * Durable Object lives it: it wakes at its alarm, runs a folder tick and then the alerts pass (as `alarm()` in
 * src/index.ts), and a job the tick started runs on meanwhile.
 *
 * The question: does the alert list hear "keeps failing" once a folder has failed for the hold time, hear "syncs
 * again" only once a sync really finished, and hear nothing the story cannot produce?
 *
 * The model's truth is a log of every finished and every failed sync, taken from the job's own outcome writes
 * (Folders.set with `errors`); the rules never read the alert tables.
 *
 * Faked: Drive (folder metadata, the change feed), the execs, Archil (test/tear/fakes.ts), the clock (Date), and
 * the email binding. Folders.tick, Folders.job, the retry back-off, Alerts.run/evaluate/flush/deliver and Wake run
 * as deployed. Not modelled: Google access ending, the reconciler's removal (`removal_done` deletes the row).
 *
 *   npx tear test test/tear/alerts.tear.ts --runs 300
 */
import { assert, choice, host, test, type Choice } from "@anomaly/tear/mbt";
import { Folders } from "../../src/folders";
import { Alerts, HOLD, DIGEST_MS, STUCK_MS, type AlertEvent } from "../../src/alerts";
import { FakeArchil, sqlStorage } from "./fakes";
import { Wake } from "../../src/wake";

// ------------------------------------------------------------------ the clock
// One clock for the process: trials run one at a time, one action per step (no rounds: a wait moves the clock), and
// each sets it in open().
const RealDate = Date;
const T0 = RealDate.UTC(2026, 11, 14, 9, 0, 0);
let CLOCK = T0;
class ModelDate extends RealDate {
  constructor(...a: unknown[]) { if (a.length === 0) super(CLOCK); else super(...(a as [number])); }
  static now() { return CLOCK; }
}
/** The harness may put its own Date in place after this module loads: every host call puts this one back. */
const useClock = () => { (globalThis as any).Date = ModelDate; };

const TRASH = "The folder is in the Drive trash. Nothing on the disk was changed; restore it to resume syncing.";
const KEY = "fa", TITLE = "Synthetic Reports";
const SLACK = 2 * 60_000;   // the alarm wakes at a hold's end; this covers the tick and the job around it
const HOLD_F = HOLD["folder.sync_failing"];

type Act =
  | { op: "trash" } | { op: "untrash" } | { op: "archil_down" } | { op: "archil_up" }
  | { op: "edit" } | { op: "now" } | { op: "remove" } | { op: "removal_done" } | { op: "restart" }
  | { op: "hold" } | { op: "release" } | { op: "flap" }
  | { op: "wait"; min: number };
type Reply = string;

// n: the order things happened in. Several can share a clock time (an alarm, then a move, with no wait between).
interface Logged { t: number; n: number; e: AlertEvent }
interface Outcome { t: number; n: number; ok: boolean }
let SEQ = 0;
interface App {
  folders: Folders; alerts: Alerts; archil: FakeArchil; wake: Wake; alarm: number | null; pending: Set<Promise<unknown>>;
  drive: { trashed: boolean; log: { fileId: string }[]; files: string[] };
  execFail: boolean;
  holdNext: boolean;                              // the next exec waits for "release"
  held: { since: number; release: () => void } | null;
  open: { from: number; to: number | null }[];    // syncs held open by the model: from the hold to the next outcome (a restart does not end one)
  kv: Map<string, unknown>;
  make: () => void;
  events: Logged[];                               // every event evaluate() produced
  mail: { t: number; text: string }[];
  outcomes: Outcome[];                            // every sync's end, from the job's own write
  removedAt: number | null;
  lastAlertsRun: number;
  firesAt: { streak: number; at: number } | null; // the view's fires_at for the current failure run, as last seen
  notes: string[];                                // rule breaks seen at the moment they happen
}
interface Snap { now: number; outcomes: Outcome[]; removedAt: number | null; lastAlertsRun: number; events: Logged[]; notes: string[]; alarmOk: string | null;
  state: string | null; errors: number | null; lastError: string | null; mails: number; open: { from: number; to: number | null }[] }

/** The current run of failed syncs: its start, or null if the last sync finished (or none failed). */
function streak(o: Outcome[]): number | null {
  let s: number | null = null;
  for (const x of o) s = x.ok ? null : (s ?? x.t);
  return s;
}

const sv = host<App, Act, Reply, Snap>({
  async open(ctx) {
    useClock();
    CLOCK = T0; SEQ = 0;
    const archil = new FakeArchil(ctx.seed);
    archil.install();
    const sql = sqlStorage();
    const kv = new Map<string, unknown>();
    const env = { ARCHIL_API_KEY: "k", ARCHIL_DISK_ID: "dsk-ffffffffffffffff", GOOGLE_CLIENT_ID: "g" };
    const app: App = { archil, pending: new Set(), drive: { trashed: false, log: [], files: ["f1", "f2"] }, execFail: false, holdNext: false, held: null, open: [],
      kv, alarm: null, events: [], mail: [], outcomes: [], removedAt: null, lastAlertsRun: 0, firesAt: null, notes: [] } as unknown as App;
    let retire = () => {};
    app.make = () => {
      retire();
      let gone = false;
      retire = () => { gone = true; };
      const osql = { exec: (q: string, ...b: unknown[]) => { if (gone) throw new Error("this object was restarted"); return sql.exec(q, ...b); } } as unknown as typeof sql;
      const kvGet = (k: string) => structuredClone(kv.get(k)) as any, kvSet = (k: string, v: unknown) => { if (!gone) kv.set(k, structuredClone(v)); };
      const folders = new Folders({
        sql: osql, env, controlBase: "https://control.fake.archil", connected: () => true, accessToken: async () => ({ access: "a", expiresIn: 3600 }),
        kvGet, kvSet, wake: () => void (app.folders === folders && app.wake.sync()),
      });
      const f = folders as any;
      // The truth: a job's outcome is the write that sets `errors` (0 with last_ok_at: finished; more: failed).
      const set0 = f.set.bind(f);
      f.set = (k: string, v: Record<string, unknown>) => {
        const r = set0(k, v);
        if (!gone && k === KEY && typeof v.errors === "number") {
          if (v.errors === 0 && v.last_ok_at) { app.outcomes.push({ t: CLOCK, n: ++SEQ, ok: true }); close(app); }
          else if (v.errors > 0) { app.outcomes.push({ t: CLOCK, n: ++SEQ, ok: false }); close(app); }
        }
        return r;
      };
      f.folderMeta = async () => { await archil.hops(); if (app.drive.trashed) throw new Error(TRASH); return { name: TITLE }; };
      f.startPageToken = async () => { await archil.hops(); return String(app.drive.log.length); };
      f.fetchChanges = async (_a: string, token: string) => {
        await archil.hops();
        const changes = app.drive.log.slice(Number(token));
        return { changes: changes.map((c) => ({ fileId: c.fileId, parents: ["root-fa"] })), newToken: String(app.drive.log.length), calls: 1 };
      };
      f.drain = async () => {};
      f.mirror = async () => { await archil.hops(); };
      f.extract = async () => { await archil.hops(); return { exit: 0, files: app.drive.files.length, by: {}, driveFiles: app.drive.files.length, skipped: 0, skippedList: [] }; };
      // Execs answer after a few hops: ok, or Archil failing while archil_down holds, or (held) when the model says.
      f.execTracked = async (_key: string, _c: unknown, cmd: string) => {
        await archil.hops();
        if (app.holdNext && app.folders === folders) {
          app.holdNext = false;
          if (!app.open.some((o) => o.to === null)) app.open.push({ from: CLOCK, to: null });
          await new Promise<void>((release) => { app.held = { since: CLOCK, release }; });
        }
        if (app.execFail) return { exitCode: 1, stdout: "", stderr: "Archil exec failed: HTTP 502" };
        if (cmd.includes("inv.py")) {
          const files = app.drive.files.map((id) => ({ id, d: false }));
          return { exitCode: 0, stdout: JSON.stringify({ event: "remote", rootId: "root-fa", files, items: files.length }) + "\n", stderr: "" };
        }
        return { exitCode: 0, stdout: JSON.stringify({ event: "rclone", exit: 0 }) + "\n" + JSON.stringify({ event: "end" }) + "\n", stderr: "" };
      };
      const alerts = new Alerts({
        sql: osql, env: { PUBLIC_BASE: "https://d2d.example.workers.dev", DS_ALERT_FROM: "drive2disk <alerts@example.com>",
          ALERT_EMAIL: { send: async (m) => { await archil.hops(); app.mail.push({ t: CLOCK, text: m.text }); return {}; } } },
        rows: () => folders.rows(), deadCreds: () => 0, kvGet, kvSet, wake: () => void (app.alerts === alerts && app.wake.sync()), now: () => CLOCK,
      });
      const ev = alerts.evaluate.bind(alerts);
      alerts.evaluate = () => { const out = ev(); for (const e of out) app.events.push({ t: CLOCK, n: ++SEQ, e }); return out; };
      app.folders = folders; app.alerts = alerts;
      app.wake = new Wake([(n) => folders.wakeAt(n), (n) => alerts.wakeAt(n)], { setAlarm: (t: number) => { app.alarm = t; }, deleteAlarm: () => { app.alarm = null; } });
      app.wake.sync();
    };
    app.make();
    app.alerts.setEmails(["qa@example.com"]);
    sql.exec(`INSERT INTO ds_folders (key, drive_id, title, created_at, state) VALUES (?, 'drive-fa-000000', ?, ?, 'queued')`, KEY, TITLE, new Date().toISOString());
    kv.set("ds:pageToken", "0");
    app.wake.sync();
    // The folder's first sync, before the story starts (a folder is added, then watched).
    await alarm(app);
    return app;
  },
  act(app, a) {
    useClock();
    const run = async (): Promise<Reply> => {
      switch (a.op) {
        // Trashing a folder or restoring it changes its files' state, so Drive's change feed lists them.
        case "trash": app.drive.trashed = true; for (const id of app.drive.files) app.drive.log.push({ fileId: id }); return "trashed in Drive";
        case "untrash": app.drive.trashed = false; for (const id of app.drive.files) app.drive.log.push({ fileId: id }); return "restored in Drive";
        case "archil_down": app.execFail = true; return "Archil execs fail";
        case "archil_up": app.execFail = false; return "Archil execs work";
        case "edit": { const id = app.drive.files[app.drive.log.length % app.drive.files.length]; app.drive.log.push({ fileId: id }); return "edited " + id; }
        case "now": try { app.folders.syncNow(KEY); return "sync now"; } catch (e) { return String(e); }
        case "hold": app.holdNext = true; return "the next exec waits";
        case "flap": {
          // Between two alerts passes, someone restores the folder and presses Sync now (it finishes), then trashes it
          // and presses Sync now again (it fails): a recovery no pass sees (the reviewer, pass 13, case 2.8).
          if (app.held || !app.folders.rows().some((r) => r.key === KEY && !r.removing)) return "not now";
          app.drive.trashed = false; app.execFail = false; for (const id of app.drive.files) app.drive.log.push({ fileId: id });
          app.folders.syncNow(KEY); await quiet(app);
          app.drive.trashed = true; for (const id of app.drive.files) app.drive.log.push({ fileId: id });
          app.folders.syncNow(KEY); await quiet(app);
          return "restored, synced, trashed, synced";
        }
        case "release": { const h = app.held; app.held = null; app.holdNext = false; if (!h) return "nothing held"; h.release(); await quiet(app); return "released"; }
        case "remove": try { app.folders.remove(KEY); return "removing"; } catch (e) { return String(e); }
        case "removal_done": {
          // The reconciler's last step (Folders.finishRemoval): the job is stopped, then the row goes.
          const r = app.folders.rows().find((x) => x.key === KEY);
          if (!r?.removing) return "nothing being removed";
          app.held?.release(); app.held = null;
          await quiet(app);
          (app.folders as any).h.sql.exec(`DELETE FROM ds_folders WHERE key = ?`, KEY);
          return "row deleted";
        }
        case "restart": {
          // An eviction or a deploy: a held exec never answers the old object; its job is gone mid-await.
          if (!app.held) await quiet(app);
          app.held = null;
          app.make();
          return "restarted";
        }
        case "wait": {
          const target = CLOCK + a.min * 60_000;
          let n = 0;
          for (; n < 400 && app.alarm !== null && app.alarm <= target; n++) {
            CLOCK = Math.max(CLOCK, app.alarm);
            await alarm(app);
          }
          CLOCK = target;
          return `+${a.min} min, ${n} alarm${n === 1 ? "" : "s"}`;
        }
      }
    };
    const p = run().finally(() => { removed(app); app.wake.sync(); });
    app.pending.add(p); p.finally(() => app.pending.delete(p));
    return p;
  },
  async settle(app) {
    useClock();
    for (let i = 0; i < 50; i++) { await Promise.allSettled([...app.pending]); await quiet(app); if (!app.pending.size && i > 3) break; }
  },
  observe(app) {
    useClock();
    const now = CLOCK, due = app.wake.due(now);
    const alarmOk = due !== null && (app.alarm === null || app.alarm > due + 50) ? `due at +${due - now} ms, alarm ${app.alarm === null ? "not set" : `at +${app.alarm - now} ms`}` : null;
    const r = app.folders.rows().find((x) => x.key === KEY);
    return { now, outcomes: app.outcomes, removedAt: app.removedAt, lastAlertsRun: app.lastAlertsRun, events: app.events, notes: app.notes, alarmOk,
      state: r?.state ?? null, errors: r?.errors ?? null, lastError: r?.last_error ?? null, mails: app.mail.length, open: app.open };
  },
});

/** The Durable Object's alarm (src/index.ts alarm()): a folder tick, then the alerts pass. A job the tick started
 *  runs on meanwhile, as it does there; time does not move until it ends, unless it is held. */
async function alarm(app: App) {
  if (app.folders.hasFolders()) await app.folders.tick().catch(() => {});
  await app.alerts.run();
  app.lastAlertsRun = CLOCK;
  await quiet(app);
  app.wake.sync();
  // The page's "fires at" for a failure run never moves later while the run goes on (the production symptom).
  const s = streak(app.outcomes), w = app.alerts.view().waiting.find((x: any) => x.kind === "folder.sync_failing") as { fires_at: string } | undefined;
  if (s === null || !w) { if (s === null) app.firesAt = null; return; }
  const at = Date.parse(w.fires_at);
  if (app.firesAt && app.firesAt.streak === s && at > app.firesAt.at + 1000)
    app.notes.push(`fires-at-holds: the folder has failed since +${min(s)}; at +${min(CLOCK)} the page moved "fires at" from +${min(app.firesAt.at)} to +${min(at)}`);
  app.firesAt = { streak: s, at };
}

/** Until no job runs, or the only one left waits on a held exec. */
async function quiet(app: App) {
  for (let i = 0; i < 500; i++) {
    const jobs = (app.folders as any).jobs as Map<string, Promise<void>>;
    if (!jobs.size || (app.held && jobs.size === 1)) break;
    await new Promise((r) => setTimeout(r, 0));
  }
  await new Promise((r) => setTimeout(r, 0));
}

function close(app: App) { for (const o of app.open) if (o.to === null) o.to = CLOCK; }

function removed(app: App) {
  const r = app.folders.rows().find((x) => x.key === KEY);
  if ((!r || r.removing) && app.removedAt === null) app.removedAt = CLOCK;
}

const failingEv = (e: AlertEvent) => e.type === "folder.sync_failing";

export default test<Act, Record<string, never>, { sv: typeof sv }>({
  id: "alerts-say-what-happened",
  maxSteps: 16,
  hosts: { sv },
  state: () => ({}),
  choices(w): Choice<Act>[] {
    const c = [
      choice<Act>({ op: "trash" }, 4), choice<Act>({ op: "untrash" }, 4), choice<Act>({ op: "archil_down" }, 2), choice<Act>({ op: "archil_up" }, 2),
      choice<Act>({ op: "edit" }, 2), choice<Act>({ op: "now" }, 2), choice<Act>({ op: "remove" }), choice<Act>({ op: "removal_done" }), choice<Act>({ op: "restart" }),
      choice<Act>({ op: "hold" }, 2), choice<Act>({ op: "release" }, 2), choice<Act>({ op: "flap" }, 2),
      choice<Act>({ op: "wait", min: 1 }, 2), choice<Act>({ op: "wait", min: 5 }, 4), choice<Act>({ op: "wait", min: 16 }, 4), choice<Act>({ op: "wait", min: 40 }, 3),
    ];
    return c;
  },
  act(w, a) { w.hosts.sv.send(a); },
  check(w) {
    const s = w.snapshots.sv;
    for (const n of s.notes) assert(false, n.split(":")[0], n);
    if (s.alarmOk) assert(false, "alarm-follows-rows", s.alarmOk);
    const ok = s.outcomes.filter((o) => o.ok);
    const fe = s.events.filter((x) => failingEv(x.e));
    let lastFiring: Logged | null = null;
    for (const x of fe) {
      if (x.e.status === "firing") {
        // At most one "keeps failing" per failure: between two of them, the list heard it ended.
        if (lastFiring) assert(false, "one-firing-per-failure", `"keeps failing" at +${min(lastFiring.t)} and again at +${min(x.t)} with no "resolved" between`);
        // The "since" it gives is when the failures began (within the time a pass can lag).
        const run = streakAt(s.outcomes, x.n);
        if (run !== null && x.e.since) assert(Math.abs(Date.parse(x.e.since) - run) <= SLACK, "since-is-the-failures-start",
          `"keeps failing" at +${min(x.t)} says since +${min(Date.parse(x.e.since))}; the failures began at +${min(run)}`);
        lastFiring = x;
      } else if (lastFiring) {
        // "syncs again" only if a sync finished after the "keeps failing"; a folder gone or going says "removed".
        if (x.e.state === "removed") assert(s.removedAt !== null && s.removedAt <= x.t, "removed-only-if-removed", `"${x.e.message}" at +${min(x.t)}, but the folder was not removed`);
        else assert(ok.some((o) => o.n > lastFiring!.n && o.n < x.n), "no-false-recovery",
          `at +${min(x.t)} the list was told "${x.e.message}", but no sync finished since "keeps failing" at +${min(lastFiring.t)}`);
        if (s.removedAt !== null && s.removedAt <= x.t) assert(x.e.state === "removed", "removed-says-removed", `at +${min(x.t)} a removed folder was reported as "${x.e.message}"`);
        lastFiring = null;
      } else assert(false, "resolved-only-after-firing", `"${x.e.message}" at +${min(x.t)} with no "keeps failing" before it`);
    }
    // Liveness: a folder failing for the hold (and a little) by the last alerts pass has had its "keeps failing".
    const run = streak(s.outcomes);
    if (run !== null && s.removedAt === null && s.lastAlertsRun - run >= HOLD_F + SLACK) {
      const last = fe.at(-1);
      assert(!!last && last.e.status === "firing" && last.t >= run - SLACK, "fires-within-hold",
        `the folder has failed (${s.lastError}) since +${min(run)} (${min(s.lastAlertsRun - run, true)} by the last alerts pass at +${min(s.lastAlertsRun)}), `
        + `and the list's last word is ${last ? `"${last.e.message}" at +${min(last.t)}` : "nothing"}; the hold is ${HOLD_F / 60_000} min`);
    }
    // A failure that was announced and then ended with a finished sync is announced as ended by the next pass.
    if (lastFiring && run === null && s.removedAt === null) {
      const after = ok.find((o) => o.n > lastFiring!.n);
      if (after !== undefined && s.lastAlertsRun > after.t)
        assert(false, "recovery-announced", `"keeps failing" at +${min(lastFiring.t)}; a sync finished at +${min(after.t)}, and the list was never told`);
    }
    // Nothing the story cannot produce: no Google or credential alerts (Google never fails here), no removal alert
    // (no removal fails), and "stuck" only after a sync has been open for 3 hours.
    for (const x of s.events) {
      const k = x.e.type;
      if (k === "folder.sync_failing") continue;
      if (k === "folder.stuck" && x.e.status === "firing") {
        assert(s.open.some((o) => o.from <= x.t - STUCK_MS + SLACK && (o.to === null || o.to >= x.t - SLACK)), "no-unexplained-alert",
          `"${x.e.message}" at +${min(x.t)}, but no sync had been open for ${STUCK_MS / 3600_000} h`);
        continue;
      }
      if (k === "folder.stuck") continue;
      assert(false, "no-unexplained-alert", `${k} ${x.e.status} at +${min(x.t)}: "${x.e.message}"`);
    }
    // A digest goes out: an event older than the digest interval (and a pass since) has been mailed.
    const old = s.events.filter((x) => s.lastAlertsRun - x.t >= DIGEST_MS + SLACK);
    if (old.length) assert(s.mails > 0, "digest-sent", `${old.length} event(s) from +${min(old[0].t)} on, and no mail by +${min(s.lastAlertsRun)}`);
  },
});

/** The failure run going on when the n-th thing happened. */
function streakAt(o: Outcome[], n: number) { return streak(o.filter((x) => x.n < n)); }
function min(t: number, span = false) { const m = (span ? t : t - T0) / 60_000; return `${Math.round(m * 10) / 10} min`; }
