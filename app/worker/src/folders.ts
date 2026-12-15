/**
 * The product: one click per Drive folder, then it is synced, searchable and kept current.
 *
 * Each folder is a row in ds_folders with its own store on the disk (spike-d/store/<key>/: corpus/ written only by
 * rclone, text/ manifest.jsonl ... written only by extraction) and its own job. Jobs for different folders run at the
 * same time; each has its own exec client and its own in-flight exec record, so one folder never cancels or overwrites
 * another (gaps 28, 29, 41). One alarm tick reads the account-wide Drive change feed once for all folders and marks the
 * folders a change touches (gap 12). Removing a folder deletes only its store; the Google grant stays (gap 46).
 *
 * Freshness for agents: every tick writes, over Archil's S3 API (no VM), each store's service.json and one index of
 * all folders, spike-d/store/INDEX.json and INDEX.md. "in sync with Drive as of" is the start of the latest tick
 * whose change-feed read found nothing pending for that folder, or the start of its latest complete sync.
 */
import { out } from "./net";
import { ExecClient, s3BaseFor } from "./exec-client";
import { b64, buildCommand, extra, parseEvents, redactUrls, summarize, type RcEnv } from "./command";
import SCRIPT from "../vm/rc.sh";
import EXTRACT_SH from "../../../drive2disk/archil/extract.sh";
import BUILD_TOOLS_SH from "../../../drive2disk/archil/build-tools.sh";
import INVENTORY_PY from "../../../drive2disk/archil/inventory.py";
import { ensurePyz, pyzBody, pyzSha16 } from "./pyz";
import { archilApi, type ArchilCall } from "./archil-api";
import { diskName, folderKey, instanceTag, spaceKey, spaceName } from "./names";
import { PENDING_MS, RETRY_MS } from "./wake";
import AGENT_MD from "../../../drive2disk/AGENT.md";
/** The store's launcher, as extract.sh writes it (keep the two the same). */
const LAUNCHER = `#!/usr/bin/env python3
"""drive2disk: the code is drive2disk.pyz beside this file. Run: python3 drive2disk.py --help"""
import os, runpy, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "drive2disk.pyz"))
runpy.run_module("drive2disk", run_name="__main__")
`;

/** The version of everything pushCode copies into a store (the pyz, AGENT.md, the launcher): a change to any of them
 *  reaches idle folders. Keyed on the pyz alone, a change to AGENT.md alone never did (found 15 Dec 2026). */
let codeShaMemo: Promise<string> | undefined;
export function codeSha16(): Promise<string> {
  return codeShaMemo ??= (async () => {
    const bytes = new TextEncoder().encode(`${await pyzSha16()}\n${AGENT_MD}\n${LAUNCHER}`);
    const h = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
    return [...h].map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 16);
  })();
}

const TOP = "spike-d/";
export const STORE_ROOT = `${TOP}store`;
export const storeOf = (key: string) => `${STORE_ROOT}/${key}`;
const TOOLS_TAR = `${TOP}.tools/ocr-jammy.tar`;
// Google-native files are not copied by rclone: extraction exports each by Drive ID (docx/xlsx/pptx/svg, with
// fallbacks) through sources/gdrive.py on the VM, so same-named Docs no longer overwrite each other on the disk.
const FLAGS = ["--drive-skip-gdocs", "--create-empty-src-dirs", "--drive-skip-dangling-shortcuts", "--track-renames", "--max-size", "4096M"];
const ROUND_SECS = 120;            // rclone --max-duration per exec: progress shows after each round
const MAX_ROUNDS = 10;             // per job; a bigger folder carries on at the next tick
const EXTRACT_BUDGET_SECS = 200;
const LEASE_MS = 10 * 60_000;      // a job that stops renewing this (DO restarted) is started again
const STALE_REPORT_MS = 90_000; // progress older than this may come from a step that stopped: no time left is shown
const FOLDER_ID_RE = /^[A-Za-z0-9_-]{10,80}$/;
const MIN_INTERVAL = 30;

export interface FoldersHost {
  sql: SqlStorage;
  env: { ARCHIL_API_KEY: string; ARCHIL_DISK_ID: string; GOOGLE_CLIENT_ID: string };
  controlBase: string;
  connected(): boolean;
  accessToken(): Promise<{ access: string; expiresIn: number }>;
  kvGet<T>(k: string): T | undefined;
  kvSet(k: string, v: unknown): void;
  /** Make the alarm agree with the rows now (src/wake.ts). Synchronous; called after writing a row that implies
   *  work (a disk create, a job's end) and before the external call it records. */
  wake(): void;
  /** A folder starts going (removed or disconnected): the access layer drops it from every token, at once. */
  folderRemoving?(key: string): void;
  /** Run the reconcile passes (src/reconcile.ts): removals, and the credentials of a removed folder. */
  reconcile?(): Promise<void>;
  /** The clock (the Tear model's moves on at quiet). Default Date.now. */
  now?(): number;
  /** The Archil control API (default archilApi; a test build may wrap it to inject failures). */
  archil?: ArchilCall;
  /** Extra rclone flags for one folder's sync (a test build's timing runs). With any set, each round's full run log is
   *  kept at spike-d/.runs/<key>/. Not set in production. */
  syncFlags?(key: string): string[];
}

export interface FolderRow {
  key: string; drive_id: string; title: string; link: string | null; autosync: number; interval_sec: number; created_at: string;
  state: "queued" | "syncing" | "ready" | "error" | "removing"; phase: string | null; detail: string | null;
  job_started_at: string | null; first_ready_at: string | null; first_ready_ms: number | null; last_ok_at: string | null;
  verified_at: string | null; last_check_at: string | null; last_error: string | null; removing: number; dirty_seq: number;
  done_seq: number; gate: string | null; lease_until: number; inflight: string | null; summary: string | null;
  errors: number; next_try: number; fail_since: number | null; disk_id: string | null; mirrored_at: string | null; disk_name: string | null; disk_name_at: number | null; wanted: number;
  /** 'drive': a Drive folder, synced, read-only for everyone. 'space': a plain disk, never synced; tokens may write. */
  kind: "drive" | "space";
}

export interface TickRecord { at: string; ms: number; feed?: { calls: number; changes: number }; relevant?: Record<string, number>; started?: string[]; verified?: string[]; code?: string[]; note?: string }

class Cancelled extends Error {}

/** A Drive folder link (any of the usual shapes) or a bare folder ID, to the ID. */
export function parseFolderLink(s: string): string | null {
  const t = s.trim();
  const m = /\/folders\/([A-Za-z0-9_-]{10,80})/.exec(t) ?? /[?&]id=([A-Za-z0-9_-]{10,80})/.exec(t);
  if (m) return m[1];
  return FOLDER_ID_RE.test(t) ? t : null;
}

async function shortHash(s: string): Promise<string> {
  const d = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)));
  return [...d.slice(0, 3)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export class Folders {
  private jobs = new Map<string, Promise<void>>();
  private making = new Map<string, Promise<string>>();     // disk creates in flight, one per folder
  private finishing = new Map<string, Promise<void>>();    // removals in flight, one per folder
  private ticking: Promise<TickRecord> | null = null;
  private indexChain: Promise<void> = Promise.resolve();

  private now() { return this.h.now?.() ?? Date.now(); }
  constructor(private readonly h: FoldersHost) {
    const COLS = `(key TEXT PRIMARY KEY, drive_id TEXT NOT NULL, title TEXT NOT NULL, link TEXT,
      autosync INTEGER NOT NULL DEFAULT 1, interval_sec INTEGER NOT NULL DEFAULT 60, created_at TEXT NOT NULL, state TEXT NOT NULL, phase TEXT,
      detail TEXT, job_started_at TEXT, first_ready_at TEXT, first_ready_ms INTEGER, last_ok_at TEXT, verified_at TEXT, last_check_at TEXT,
      last_error TEXT, removing INTEGER NOT NULL DEFAULT 0, dirty_seq INTEGER NOT NULL DEFAULT 1, done_seq INTEGER NOT NULL DEFAULT 0, gate TEXT,
      lease_until INTEGER NOT NULL DEFAULT 0, inflight TEXT, summary TEXT, errors INTEGER NOT NULL DEFAULT 0, next_try INTEGER NOT NULL DEFAULT 0)`;
    h.sql.exec(`CREATE TABLE IF NOT EXISTS ds_folders ${COLS}`);
    // drive_id was UNIQUE, which made a second store of one folder (add(link, as), the reference copy of the
    // mid-walk tests) impossible: rebuild the table once without it.
    const def = (h.sql.exec(`SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'ds_folders'`).toArray()[0] as any)?.sql ?? "";
    if (/drive_id TEXT UNIQUE/.test(def)) {
      h.sql.exec(`ALTER TABLE ds_folders RENAME TO ds_folders_old`);
      h.sql.exec(`CREATE TABLE ds_folders ${COLS}`);
      h.sql.exec(`INSERT INTO ds_folders SELECT * FROM ds_folders_old`);
      h.sql.exec(`DROP TABLE ds_folders_old`);
    }
    // One Archil disk per folder: readers mount only the folders they were given (a disk user reaches a whole disk).
    const have = new Set((h.sql.exec(`PRAGMA table_info(ds_folders)`).toArray() as any[]).map((c) => c.name));
    if (!have.has("disk_id")) h.sql.exec(`ALTER TABLE ds_folders ADD COLUMN disk_id TEXT`);
    if (!have.has("mirrored_at")) h.sql.exec(`ALTER TABLE ds_folders ADD COLUMN mirrored_at TEXT`);
    // disk_name is written before the disk is created (disk_id NULL meanwhile), so a disk can always be found again.
    // disk_name_at: when the name was written, i.e. when its create may have been sent (ms).
    if (!have.has("kind")) h.sql.exec(`ALTER TABLE ds_folders ADD COLUMN kind TEXT NOT NULL DEFAULT 'drive'`);
    if (!have.has("disk_name_at")) h.sql.exec(`ALTER TABLE ds_folders ADD COLUMN disk_name_at INTEGER`);
    if (!have.has("wanted")) h.sql.exec(`ALTER TABLE ds_folders ADD COLUMN wanted INTEGER NOT NULL DEFAULT 0`);
    // When the current run of failed syncs began (ms): set by the first failure after a finished sync, cleared by the
    // next finished sync. `errors` counts the run; `state` is only what the job is doing now (a retry is "syncing").
    // Alerts measure "keeps failing" from this (src/alerts.ts conditions()). NULL on rows that failed before it existed.
    if (!have.has("fail_since")) h.sql.exec(`ALTER TABLE ds_folders ADD COLUMN fail_since INTEGER`);
    if (!have.has("disk_name")) {
      h.sql.exec(`ALTER TABLE ds_folders ADD COLUMN disk_name TEXT`);
      h.sql.exec(`UPDATE ds_folders SET disk_name = substr('ds-' || key, 1, 60) WHERE disk_id IS NOT NULL`);
    }
  }

  // ------------------------------------------------------------------ rows

  rows(): FolderRow[] { return this.h.sql.exec(`SELECT * FROM ds_folders ORDER BY created_at`).toArray() as unknown as FolderRow[]; }
  /** The rows the sync works on: live Drive folders. A space never enters the sync, the index or the change feed. */
  private syncRows(): FolderRow[] { return this.rows().filter((r) => !r.removing && r.kind !== "space"); }
  row(key: string): FolderRow | undefined { return this.h.sql.exec(`SELECT * FROM ds_folders WHERE key = ?`, key).toArray()[0] as unknown as FolderRow | undefined; }
  private set(key: string, f: Partial<Record<keyof FolderRow, unknown>>) {
    const ks = Object.keys(f);
    if (!ks.length) return;
    this.h.sql.exec(`UPDATE ds_folders SET ${ks.map((k) => `${k} = ?`).join(", ")} WHERE key = ?`, ...ks.map((k) => (f as any)[k]), key);
  }
  private detail(key: string, d: Record<string, unknown>) {
    const cur = JSON.parse(this.row(key)?.detail ?? "{}");
    this.set(key, { detail: JSON.stringify({ ...cur, ...d }), lease_until: Date.now() + LEASE_MS });
  }
  /** A job moves to its next phase: the row, and service.json in the store and the readers' copy, so an agent's
   *  `drive2disk.py status` shows the update while it runs (the tick does not write service.json for a running job). */
  private async phase(key: string, phase: string) {
    this.set(key, { phase });
    await this.writeFreshness(key);
  }
  /** The running update's progress as status and the page show it (null when no update runs). */
  private progress(r: FolderRow): Record<string, unknown> | null {
    if (r.state !== "syncing" && r.state !== "queued") return null;
    const d = JSON.parse(r.detail ?? "{}");
    // Time left from a report older than STALE_REPORT_MS would be frozen (a step that stopped): drop it; the page and
    // status say when the last report came (extract.updated_at).
    const ex = d.extract && Date.now() - Date.parse(d.extract.updated_at ?? "") > STALE_REPORT_MS ? { ...d.extract, eta_s: null } : d.extract ?? null;
    return { phase: r.phase ?? (r.state === "queued" ? "queued" : null), started_at: r.job_started_at, drive_files: d.driveFiles ?? null,
      copied: d.copied ?? null, extract: ex, note: d.note ?? null };
  }
  /** When this object started. Only one instance of a Durable Object runs at a time, and a job's lease is renewed
   *  (now + LEASE_MS) only by the object running it: a lease last renewed before this object started was held by an
   *  object that is gone (a deploy restarts it within code_update_strategy.max_delay), and its job is dead. */
  private readonly bootAt = Date.now();
  /** A job holds this folder: one running in this object, or a lease renewed since this object started. Before,
   *  a dead object's lease kept the folder "syncing" for up to LEASE_MS (10 min) after every restart, its progress
   *  frozen and showing time left (prod, 13 Dec 2026). */
  private held(r: FolderRow, now: number): boolean {
    return this.jobs.has(r.key) || (r.lease_until > now && r.lease_until - LEASE_MS > this.bootAt);
  }
  private detailOf(key: string): Record<string, unknown> { return JSON.parse(this.row(key)?.detail ?? "{}"); }
  /** A small JSON file on the dev disk, over S3 (null when it is not there). */
  private async readJson(rel: string): Promise<unknown> {
    const res = await out(this.s3Url(rel), { headers: { authorization: `Bearer ${this.h.env.ARCHIL_API_KEY}` } });
    return res.ok ? await res.json() : null;
  }
  ticks(): TickRecord[] { return this.h.kvGet<TickRecord[]>("ds:ticks") ?? []; }

  /** What the page and the admin route show. */
  view() {
    return this.rows().map((r) => ({
      key: r.key, kind: r.kind ?? "drive", title: r.title, driveId: r.drive_id, link: r.link, state: r.state, phase: r.phase, detail: JSON.parse(r.detail ?? "{}"),
      autosync: !!r.autosync, intervalSec: r.interval_sec, createdAt: r.created_at, jobStartedAt: r.job_started_at,
      firstReadyAt: r.first_ready_at, firstReadyMs: r.first_ready_ms, lastSyncedAt: r.last_ok_at, inSyncAsOf: r.verified_at,
      lastCheckAt: r.last_check_at, lastError: r.last_error, pendingChanges: r.dirty_seq > r.done_seq,
      store: storeOf(r.key), running: this.jobs.has(r.key), summary: JSON.parse(r.summary ?? "null"), readerCopyAt: r.mirrored_at,
      progress: this.progress(r),
    }));
  }

  // ------------------------------------------------------------------ actions

  /** Add a folder (idempotent per Drive folder) and start its first sync now. Needs the Google grant. */
  async add(link: string, as = ""): Promise<{ key: string; existed: boolean }> {
    const id = parseFolderLink(link);
    if (!id) throw new Error("That is not a Google Drive folder link.");
    // `as` (tests): a second store of the same Drive folder, synced on its own, e.g. a fresh reference copy.
    if (as && !/^[a-z0-9]{1,12}$/.test(as)) throw new Error("as: 1-12 lowercase letters or digits");
    const have = as
      ? this.h.sql.exec<{ key: string; removing: number }>(`SELECT key, removing FROM ds_folders WHERE drive_id = ? AND key LIKE ?`, id, `%-${as}`).toArray()[0]
      : this.h.sql.exec<{ key: string; removing: number }>(`SELECT key, removing FROM ds_folders WHERE drive_id = ? ORDER BY created_at LIMIT 1`, id).toArray()[0];
    if (have?.removing) throw new Error("That folder is being removed; add it again in a minute.");
    if (have) return { key: have.key, existed: true };
    const { access } = await this.h.accessToken();
    const meta = await this.folderMeta(access, id);
    // The change feed's starting point must be older than this folder's first listing, or a change made between
    // the listing and the first tick would never be seen.
    if (!this.h.kvGet<string>("ds:pageToken")) { const t = await this.startPageToken(access); if (!this.h.kvGet<string>("ds:pageToken")) this.h.kvSet("ds:pageToken", t); }
    const key = folderKey.make(meta.name, await shortHash(id), as);
    // Asked again after the awaits, in one synchronous block with the insert: a second add of the same link, a
    // removal, or a disconnect may have happened meanwhile.
    if (!this.h.connected()) throw new Error("Google is not connected.");
    const again = this.row(key);
    if (again?.removing) throw new Error("That folder is being removed; add it again in a minute.");
    if (again) return { key, existed: true };
    this.h.sql.exec(`INSERT INTO ds_folders (key, drive_id, title, link, created_at, state, dirty_seq, done_seq) VALUES (?, ?, ?, ?, ?, 'queued', 1, 0)`,
      key, id, meta.name, `https://drive.google.com/drive/folders/${id}`, new Date().toISOString());   // built from the ID, never the text given (D2D-06)
    this.kick(key);
    this.h.wake();
    await this.writeIndex();
    return { key, existed: false };
  }

  /** Make a shared space: an empty disk that tokens may be given read-write. The row first (with its disk name
   *  chosen by folderDisk before the create); a lost create is adopted by the folder reconcile. */
  async addSpace(rawName: string): Promise<{ key: string; existed: boolean }> {
    const name = spaceName.clean(rawName);
    if (!name) throw new Error("Give the space a name.");
    const have = this.h.sql.exec<{ key: string; removing: number }>(`SELECT key, removing FROM ds_folders WHERE kind = 'space' AND title = ?`, name).toArray()[0];
    if (have?.removing) throw new Error("A space with that name is being removed; pick another name or wait a minute.");
    if (have) return { key: have.key, existed: true };
    const key = spaceKey.make(name), now = new Date().toISOString();
    this.h.sql.exec(`INSERT INTO ds_folders (key, kind, drive_id, title, created_at, state, autosync, dirty_seq, done_seq, mirrored_at, verified_at)
      VALUES (?, 'space', '', ?, ?, 'ready', 0, 1, 1, ?, ?)`, key, name, now, now, now);
    await this.folderDisk(key).catch(() => {});                // a failure leaves the name pending: the reconcile makes it
    return { key, existed: false };
  }

  syncNow(key: string) {
    const r = this.row(key);
    if (!r || r.removing) throw new Error("no such folder");
    if (r.kind === "space") throw new Error("A shared space is not synced: it has no Drive folder.");
    this.bump(key);
    this.set(key, { next_try: 0, wanted: 1 });                 // a row, so a sync asked for survives a restart
    this.kick(key);
  }

  async setAutosync(key: string, on: boolean) {
    const r = this.row(key);
    if (!r) throw new Error("no such folder");
    if (r.kind === "space") throw new Error("A shared space is not synced: it has no Drive folder.");
    this.set(key, { autosync: on ? 1 : 0 });
    this.h.wake();
    await this.writeFreshness(key);
    await this.writeIndex();
  }

  /** Mark a mark: one more change to sync. Atomic in SQL, never read-then-write across an await. */
  bump(key: string) { this.h.sql.exec(`UPDATE ds_folders SET dirty_seq = dirty_seq + 1 WHERE key = ? AND removing = 0`, key); }

  /** Start removing this folder's copy. Synchronous: the row is marked, tokens drop the folder, and the reconcile
   *  finishes the job (stop the sync, delete the store and the disk, then the row), retrying until it is done. */
  remove(key: string, confirm?: string) {
    const r = this.row(key);
    if (!r) throw new Error("no such folder");
    // A space's files exist nowhere else: its exact name must be given, here, so that no route can skip it.
    if (r.kind === "space" && confirm !== r.title) throw new Error("Type the space's name to delete it.");
    if (r.removing) return;
    // last_error is the removal's from here on (alerts read it as "the removal keeps failing"), not the last sync's.
    this.set(key, { removing: 1, state: "removing", phase: null, last_error: null });
    this.h.folderRemoving?.(key);
    if (r.inflight) this.plainClient().cancel(r.inflight).catch(() => {});
    void this.h.reconcile?.();
  }

  /** The reconcile pass for folders: the only code that deletes a store, a disk or a folder row. True: work left. */
  async reconcileFolders(): Promise<boolean> {
    const going = this.rows().filter((r) => r.removing);
    const res = await Promise.allSettled(going.map((r) => {
      let p = this.finishing.get(r.key);
      if (!p) { p = this.finishRemoval(r.key).finally(() => this.finishing.delete(r.key)); this.finishing.set(r.key, p); }
      return p;
    }));
    // A live folder whose disk create was sent but whose answer was lost: find the disk by its name and put it on
    // the row (or make it). Without this the disk would exist with no row pointing at it until the next sync.
    const pending = this.rows().filter((r) => !r.removing && r.disk_name && !r.disk_id);
    const made = await Promise.allSettled(pending.map((r) => this.folderDisk(r.key)));
    return res.some((x) => x.status === "rejected") || made.some((x) => x.status === "rejected")
      || this.rows().some((r) => r.removing || (r.disk_name && !r.disk_id));
  }

  private async finishRemoval(key: string) {
    // 1. Stop its sync: the job's current exec is cancelled (read now, not when remove() ran) and the job awaited.
    for (let i = 0; i < 3 && this.jobs.has(key); i++) {
      const id = this.row(key)?.inflight;
      if (id) await this.plainClient().cancel(id).catch(() => {});
      await Promise.race([this.jobs.get(key)!.catch(() => {}), new Promise((ok) => setTimeout(ok, 5_000))]);
    }
    if (this.jobs.has(key)) throw new Error("removal: the sync is still stopping");
    await this.making.get(key)?.catch(() => {});
    // 2. The store (a space has none: its files live only on its disk). A key this code did not make is not used in
    //    a shell command: the removal stops here and says so.
    if (this.row(key)?.kind !== "space" && !folderKey.valid(key)) { this.set(key, { last_error: "removal: the folder's key is not one this service makes; remove its store by hand" }); throw new Error("removal: unexpected key"); }
    if (this.row(key)?.kind !== "space") {
      const c = this.plainClient();
      const dir = `${c.mountBase}/${storeOf(key)}`;
      const r = await c.run(`rm -rf '${dir}' && test ! -e '${dir}' && echo gone`, { timeoutSeconds: 280 });
      if (r.exitCode !== 0 || !r.stdout.includes("gone")) { this.set(key, { last_error: `removal failed: ${r.stderr.slice(0, 200)}` }); throw new Error("removal: store not deleted"); }
    }
    // 3. The disk: the one on the row, and any other carrying its name (a create whose answer was lost). Deleting it
    //    ends every reader's mount of it.
    const r = this.row(key);
    if (!r || !r.removing) return;
    const ids = new Set<string>(r.disk_id ? [r.disk_id] : []);
    if (r.disk_name) for (const d of await this.disksNamed(r.disk_name)) ids.add(d);
    // A create whose answer was lost can still be on its way to Archil: until its window has passed, a name that is
    // not listed yet is not proof that no disk will exist. The row stays (and keeps the alarm) until then.
    if (r.disk_name && !r.disk_id && !ids.size && this.now() - (r.disk_name_at ?? 0) < PENDING_MS) {
      this.set(key, { last_error: "removal: waiting to see whether the disk's create landed" });
      throw new Error("removal: disk create may still land");
    }
    for (const id of ids) {
      try { await this.archil("DELETE", `/api/disks/${id}`); }
      catch (e) { if ((e as any).status !== 404) { this.set(key, { last_error: `removal failed: ${(e as Error).message.slice(0, 200)}` }); throw e; } }
    }
    // 4. The row, only if it is still this removal's (synchronous with the check).
    if (this.row(key)?.removing) this.h.sql.exec(`DELETE FROM ds_folders WHERE key = ? AND removing = 1`, key);
    await this.writeIndex();
  }

  private async disksNamed(name: string): Promise<string[]> {
    const d = await this.archil("GET", "/api/disks");
    const list = (Array.isArray(d) ? d : d?.disks ?? []) as { id: string; name: string }[];
    return list.filter((x) => x.name === name).map((x) => x.id);
  }

  // ------------------------------------------------------------------ the scheduler

  /** One alarm: read the change feed once for every folder, mark the folders it touches, start their jobs, and
   * record "in sync as of" for the rest. Then the next alarm at the shortest interval among auto-sync folders. */
  tick(): Promise<TickRecord> {
    // One at a time (the alarm and POST /ds/tick can overlap): a second caller gets the running tick.
    if (!this.ticking) this.ticking = this.tickOnce().finally(() => { this.ticking = null; });
    return this.ticking;
  }

  private async tickOnce(): Promise<TickRecord> {
    const t0 = Date.now(), at = new Date().toISOString();
    const rec: TickRecord = { at, ms: 0 };
    try {
      const rows = this.syncRows();
      if (!rows.length) { rec.note = "no folders"; return rec; }
      if (!this.h.connected()) { rec.note = "Google not connected"; return rec; }
      const { access } = await this.h.accessToken();
      let token = this.h.kvGet<string>("ds:pageToken");
      const relevant: Record<string, number> = {};
      if (!token) {
        token = await this.startPageToken(access);   // first tick ever: every folder is new and syncs in full anyway
        this.h.kvSet("ds:pageToken", token);
      } else {
        const ch = await this.fetchChanges(access, token);
        rec.feed = { calls: ch.calls, changes: ch.changes.length };
        // Rows read again after the await, and all marks made in this one synchronous block: a job may have set a
        // new gate or finished meanwhile.
        for (const r of this.syncRows()) {
          // A job between its start and its new gate: the old gate does not know items made since the last walk,
          // so keep what the feed said; the job matches it against the new gate (job(), after the listing).
          const buf = this.h.kvGet<{ fileId: string; parents?: string[] }[] | null>(`ds:buf:${r.key}`);
          if (buf && ch.changes.length) {
            const next = buf.concat(ch.changes);
            this.h.kvSet(`ds:buf:${r.key}`, next.length > 20000 ? [{ fileId: "*overflow*" }] : next);
          }
          if (!r.gate) {
            // Still being listed: the listing may or may not include these changes, so sync once more afterwards.
            if (ch.changes.length && r.done_seq < r.dirty_seq) { relevant[r.key] = ch.changes.length; this.bump(r.key); }
            continue;
          }
          const g = JSON.parse(r.gate) as { ids: string[]; folderIds: string[] };
          const ids = new Set(g.ids), fids = new Set(g.folderIds);
          const n = ch.changes.filter((c) => ids.has(c.fileId) || fids.has(c.fileId) || (c.parents ?? []).some((x) => fids.has(x))).length;
          if (n) { relevant[r.key] = n; this.bump(r.key); }
        }
        // Saved after the marks, and only if nobody moved it meanwhile: a change is never dropped, the token never goes back.
        if (this.h.kvGet<string>("ds:pageToken") === token) this.h.kvSet("ds:pageToken", ch.newToken);
      }
      rec.relevant = relevant;
      rec.started = []; rec.verified = [];
      const now = Date.now();
      for (const r of this.syncRows().filter((x) => x.state === "ready" && !x.mirrored_at && !this.held(x, now))) {
        this.bump(r.key);
      }
      for (const r of this.syncRows()) {
        const running = this.held(r, now);
        if (r.dirty_seq > r.done_seq) {
          // r.state "syncing" with no job: a job a restart ended (autosync off, wanted already 0): carry it on.
          if (!running && (r.autosync || !r.done_seq || r.wanted || r.state === "syncing") && now >= r.next_try) { this.kick(r.key); rec.started.push(r.key); }
        } else if (!running && r.state === "ready") {
          this.set(r.key, { verified_at: at, last_check_at: at });
          rec.verified.push(r.key);
        }
        if (!running) this.set(r.key, { last_check_at: at });
      }
      await Promise.all(this.syncRows().filter((r) => !this.jobs.has(r.key)).map((r) => this.writeFreshness(r.key)));
      await this.writeIndex();
      await this.pushCode(rec);
    } catch (e) {
      rec.note = redactUrls(e instanceof Error ? e.message : String(e)).slice(0, 300);
    } finally {
      rec.ms = Date.now() - t0;
      this.h.kvSet("ds:ticks", [...this.ticks(), rec].slice(-60));
      this.h.wake();
    }
    return rec;
  }

  /** When this part's rows next need the object awake (src/wake.ts). Synchronous; reads SQLite and this object only.
   *  - a removal, or a disk create whose answer was lost: retry soon;
   *  - an auto-sync folder: its interval after the last tick (while Google is connected);
   *  - a first sync not finished (any folder): the job's lease, or its retry time, after which a tick restarts it. */
  wakeAt(now: number): number | null {
    let t: number | null = null;
    const at = (x: number) => { if (t === null || x < t) t = x; };
    const last = this.ticks().at(-1);
    const lastTick = last ? Date.parse(last.at) : 0;
    const on = this.h.connected();
    for (const r of this.rows()) {
      if (r.removing || (r.disk_name && !r.disk_id)) { at(now + RETRY_MS); continue; }
      if (!on || r.kind === "space") continue;
      if (r.autosync) at(lastTick + Math.max(MIN_INTERVAL, r.interval_sec) * 1000);
      else if (!r.done_seq || r.wanted || r.state === "syncing") at(Math.max(this.jobs.has(r.key) ? r.lease_until : 0, r.next_try, lastTick + MIN_INTERVAL * 1000));
    }
    return t;
  }

  /** The backstop for disks, run with the hourly audit: a disk with a name this code makes (src/names.ts) and no row
   *  that names it can only come from a lost answer whose row is gone; it is deleted. Disks named any other way,
   *  including this service's older `ds-<key>` disks, are never touched. Assumes one deployment per Archil account. */
  /** This object's tag in its disk names, minted once. */
  instance(): string {
    let t = this.h.kvGet<string>("ds:instance");
    if (!t) { t = instanceTag(); this.h.kvSet("ds:instance", t); }
    return t;
  }

  async auditDisks(): Promise<number> {
    const d = await this.archil("GET", "/api/disks");
    const list = (Array.isArray(d) ? d : d?.disks ?? []) as { id: string; name: string }[];
    let deleted = 0;
    for (const x of list) {
      if (!x.name || diskName.parse(x.name)?.instance !== this.instance()) continue;   // only disks this object made
      // Read the rows per disk, after the listing's await: a create that started meanwhile has its row already.
      const known = this.h.sql.exec(`SELECT 1 FROM ds_folders WHERE disk_name = ? OR disk_id = ?`, x.name, x.id).toArray().length > 0;
      if (known) continue;
      try { await this.archil("DELETE", `/api/disks/${x.id}`); deleted++; } catch { /* next audit */ }
    }
    return deleted;
  }

  hasFolders() { return this.rows().length > 0; }

  // ------------------------------------------------------------------ one folder's job

  private kick(key: string) {
    if (this.jobs.has(key) || this.row(key)?.kind === "space") return;
    const p = this.job(key).catch(() => {}).finally(() => { this.jobs.delete(key); this.h.wake(); });
    this.jobs.set(key, p);
  }

  private check(key: string) { if (this.row(key)?.removing !== 0) throw new Cancelled("removed"); }

  private async job(key: string): Promise<void> {
    const r0 = this.row(key);
    if (!r0 || r0.removing) return;
    const seq = r0.dirty_seq;
    this.h.kvSet(`ds:buf:${key}`, []);                // feed changes seen until this job's gate is set (tick())
    const startedAt = new Date().toISOString(), t0 = Date.now();
    this.set(key, { state: "syncing", phase: "checking", job_started_at: startedAt, detail: JSON.stringify({ startedAt }), lease_until: t0 + LEASE_MS });
    await this.writeIndex();
    try {
      const { access } = await this.h.accessToken();
      const meta = await this.folderMeta(access, r0.drive_id);
      if (meta.name !== r0.title) this.set(key, { title: meta.name });
      const network = { egress: { default: "allow", allow: ["www.googleapis.com", "docs.google.com"].map((h) => ({ target: h, transform: { headers: { Authorization: `Bearer ${access}` } } })) } };
      const bro = new ExecClient({ apiKey: this.h.env.ARCHIL_API_KEY, controlBase: this.h.controlBase, diskId: this.h.env.ARCHIL_DISK_ID, mode: "conditional", network });
      await this.drain(key);

      // 1. List the folder through the Drive API: every item (Forms, duplicates, shortcuts) into drive.json, and the
      //    file and folder IDs the change feed is matched against.
      await this.phase(key, "listing");
      const l0 = Date.now();
      const inv = await this.execTracked(key, bro, `printf '%s' '${b64(INVENTORY_PY)}' | base64 -d > /tmp/inv.py && python3 /tmp/inv.py '${r0.drive_id}' '${bro.mountBase}/${storeOf(key)}' --exports md,xlsx,pptx,pdf`);
      const ev = parseEvents(inv.stdout).find((e) => e.event === "remote") as any;
      if (!ev?.rootId) throw new Error(`listing the folder failed: ${(inv.stderr || inv.stdout).slice(-200)}`);
      const files = (ev.files ?? []) as { id: string; d: boolean }[];
      const split = (id: string) => id.split("\t");
      const gate = { ids: files.filter((f) => !f.d).flatMap((f) => split(f.id)), folderIds: [ev.rootId, ...files.filter((f) => f.d).flatMap((f) => split(f.id))] };
      // Matched against the change feed from now on, also while this job is still copying: a change made after the
      // listing marks the folder dirty again, and it syncs once more after this job.
      this.set(key, { gate: JSON.stringify(gate) });
      {
        const seen = this.h.kvGet<{ fileId: string; parents?: string[] }[] | null>(`ds:buf:${key}`) ?? [];
        this.h.kvSet(`ds:buf:${key}`, null);
        const ids = new Set(gate.ids), fids = new Set(gate.folderIds);
        const hit = seen.filter((c) => c.fileId === "*overflow*" || ids.has(c.fileId) || fids.has(c.fileId) || (c.parents ?? []).some((x) => fids.has(x))).length;
        if (hit) { this.bump(key); this.detail(key, { changesDuringListing: hit }); }
      }
      this.detail(key, { driveFiles: files.filter((f) => !f.d).length, driveItems: ev.items, listMs: Date.now() - l0,
        listStart: new Date(l0).toISOString(), listEnd: new Date().toISOString() });
      this.check(key);

      // 2. Copy with rclone, in rounds of ROUND_SECS so the page can show progress.
      await this.phase(key, "copying");
      this.detail(key, { copyStart: new Date().toISOString() });
      const conf = ["[r]", "type = drive", "scope = drive.readonly", `client_id = ${this.h.env.GOOGLE_CLIENT_ID}`, `root_folder_id = ${r0.drive_id}`,
        `token = ${JSON.stringify({ access_token: "dummy-not-a-token", token_type: "Bearer" })}`].join("\n") + "\n";
      const tflags = this.h.syncFlags?.(key) ?? [];
      const env: RcEnv = { BASE: bro.mountBase, ALLOWED_PREFIX: TOP, TOOLS_REL: `${TOP}.tools`, RC_CONFIG_B64: b64(conf), EXTRA_B64: extra([...FLAGS, ...tflags]), MODE: "sync", MAX_DURATION: String(ROUND_SECS) };
      let copied = 0, deleted = 0, moved = 0, rounds = 0, lastExit: number | undefined, duplicates: unknown[] = [];
      const c0 = Date.now();
      for (; rounds < MAX_ROUNDS; ) {
        rounds++;
        this.detail(key, { round: rounds, copied, deleted });
        const r = await this.execTracked(key, bro, buildCommand(SCRIPT, "sync", ["r:", `${storeOf(key)}/corpus`], env));
        const full = await this.fullStdout(r.stdout);
        if (tflags.length) await this.put(`${TOP}.runs/${key}/${startedAt.replace(/[:.]/g, "")}-r${rounds}.jsonl`, full, "application/x-ndjson").catch(() => {});
        const s = summarize(parseEvents(full));
        copied += s.copied.length; deleted += s.deleted.length; moved += s.moved.length;
        lastExit = s.rclone?.exit ?? r.exitCode;
        duplicates = s.duplicates ?? [];
        this.detail(key, { round: rounds, copied, deleted, moved, copyMs: Date.now() - c0 });
        await this.writeFreshness(key);
        this.check(key);
        if (lastExit === 10) continue;              // --max-duration reached: the next round carries on
        if (lastExit !== 0) throw new Error(`rclone exit ${lastExit}: ${(s.errors[0] ?? s.error ?? r.stderr ?? "").toString().slice(0, 240)}`);
        break;
      }
      if (lastExit === 10) {                          // not finished in this job: keep the folder dirty, carry on next tick
        this.set(key, { state: "syncing", phase: "copying", lease_until: 0, gate: JSON.stringify(gate) });
        this.detail(key, { note: `copied ${copied} so far; continues at the next tick` });
        return;
      }

      // 3. Extract text beside corpus/ (OCR tools unpacked from the disk), resumable across execs.
      await this.phase(key, "extracting");
      this.detail(key, { copyEnd: new Date().toISOString() });
      const state = { source: "Google Drive", folder: meta.name, folder_id: r0.drive_id, store_key: key, synced_at: new Date().toISOString(), big_mb: 4096,
        sync: { copied, deleted, moved } };
      const ex = await this.extract(key, state);
      if (ex.exit !== 0) throw new Error(`extraction failed: ${String(ex.error ?? ex.out ?? "").slice(-240)}`);

      // 4. The readers' copy: the finished store onto the folder's own disk (readers never see a half-done walk).
      await this.phase(key, "publishing");
      const m0 = Date.now();
      await this.mirror(key);
      this.detail(key, { mirrorMs: Date.now() - m0 });

      // 5. Ready.
      const r1 = this.row(key)!;
      const clean = r1.dirty_seq === seq;
      const doneAt = new Date().toISOString();
      const summary = { files: ex.files, gen: ex.gen ?? null, by: ex.by, indexing: ex.indexing ?? null, driveFiles: ex.driveFiles, skipped: ex.skipped, skippedList: ex.skippedList, extraOnDisk: ex.extraOnDisk,
        copied, deleted, moved, rounds, duplicates: duplicates.length, ms: Date.now() - t0 };
      this.set(key, { state: "ready", phase: null, last_ok_at: doneAt, mirrored_at: doneAt, verified_at: clean ? startedAt : r1.verified_at, last_check_at: doneAt, done_seq: seq, wanted: 0,
        gate: JSON.stringify(gate), summary: JSON.stringify(summary), last_error: null, lease_until: 0, errors: 0, fail_since: null, next_try: 0,
        ...(r1.first_ready_at ? {} : { first_ready_at: doneAt, first_ready_ms: Date.now() - Date.parse(r1.created_at) }) });
      this.h.kvSet(`ds:code:${key}`, await codeSha16());   // extract.sh put this build's code in the store; the mirror carried it
    } catch (e) {
      if (e instanceof Cancelled) return;
      const msg = redactUrls(e instanceof Error ? e.message : String(e)).slice(0, 400);
      const r1 = this.row(key);
      if (!r1 || r1.removing) return;
      const errors = r1.errors + 1;
      this.set(key, { state: "error", phase: null, last_error: /invalid_grant/.test(msg) ? "Google access expired or was removed: connect Google again" : msg,
        lease_until: 0, errors, next_try: Date.now() + Math.min(30 * 60_000, 60_000 * 2 ** (errors - 1)),
        ...(r1.errors === 0 ? { fail_since: Date.now() } : {}) });
    } finally {
      this.h.kvSet(`ds:buf:${key}`, null);           // a job that failed before its gate re-lists everything on retry
      await this.writeFreshness(key);
      await this.writeIndex();
    }
  }

  private async extract(key: string, state: Record<string, unknown>): Promise<any> {
    const put = (f: string, text: string) => `printf '%s' '${b64(text)}' | base64 -d > /tmp/${f}`;
    const pyz = await ensurePyz(this.h.env, this.h.controlBase, `${TOP}.tools`, (k) => this.h.kvGet(k), (k, v) => this.h.kvSet(k, v));
    let last: any = {};
    // Progress for status and the page: the store's indexing counts after each exec, and a rate from the files this
    // job's execs read and the seconds they took (an estimate: files differ in size; it says "at the current rate").
    const startedAt = new Date().toISOString();
    let read = 0, secs = 0;
    for (let i = 0; i < 6; i++) {
      // Google files are exported by ID from this exec: its egress policy adds a fresh token for the Drive hosts.
      const { access } = await this.h.accessToken();
      const network = { egress: { default: "allow", allow: ["www.googleapis.com", "docs.google.com"].map((h) => ({ target: h, transform: { headers: { Authorization: `Bearer ${access}` } } })) } };
      const c = new ExecClient({ apiKey: this.h.env.ARCHIL_API_KEY, controlBase: this.h.controlBase, diskId: this.h.env.ARCHIL_DISK_ID, mode: "conditional", network });
      const cmd = [put("extract.sh", EXTRACT_SH), put("build-tools.sh", BUILD_TOOLS_SH), put("AGENT.md", AGENT_MD)].join(" && ")
        + ` && STORE_REL='${storeOf(key)}' PYZ_REL='${pyz}' NATIVES=api TOOLS_TAR='${TOOLS_TAR}' BUDGET='${EXTRACT_BUDGET_SECS}' STATE_B64='${b64(JSON.stringify(state))}' bash /tmp/extract.sh`;
      // While the step runs, the extractor writes extract-progress.json every few seconds (core/index.py tracked());
      // read it every 15 s, so status and the page move inside a step of up to EXTRACT_BUDGET_SECS, not only after it.
      const stepFrom = new Date(Date.now() - 5000).toISOString().replace(/\.\d+Z$/, "Z");
      let live = true, stop = () => {};
      const ended = new Promise<void>((ok) => { stop = ok; });
      const waiting0 = (this.detailOf(key).extract as any)?.waiting ?? 0;
      const poll = (async () => {
        while (live) {
          let t: ReturnType<typeof setTimeout> | undefined;
          await Promise.race([ended, new Promise((ok) => { t = setTimeout(ok, 15_000); })]);
          if (t !== undefined) clearTimeout(t);
          if (!live) break;
          const p = await this.readJson(`${storeOf(key)}/extract-progress.json`).catch(() => null) as any;
          if (!live || !p?.files || !p.started_at || p.started_at < stepFrom) continue;
          const stepSecs = Math.max(0, (Date.parse(p.updated_at) - Date.parse(p.started_at)) / 1000);
          const rate = secs + stepSecs > 0 && read + p.read > 0 ? (read + p.read) / (secs + stepSecs) : null;
          const waiting = p.waiting ?? waiting0;
          const togo = Math.max(0, p.files - p.done - waiting);
          // updated_at: when the extractor last wrote, not when this poll read it: a stopped extractor's file stays
          // old, so the page and status stop showing time left (STALE_REPORT_MS).
          this.detail(key, { extract: { files: p.files, done: p.done, pending: togo, waiting, runs: i + 1, rate_per_min: rate ? Math.round(rate * 600) / 10 : null,
            eta_s: rate && togo ? Math.round(togo / rate) : null, started_at: startedAt, updated_at: p.updated_at ?? new Date().toISOString(), in_step: true } });
          await this.writeFreshness(key);
        }
      })();
      let r: Awaited<ReturnType<Folders["execTracked"]>>;
      try { r = await this.execTracked(key, c, cmd); } finally { live = false; stop(); }
      await poll.catch(() => {});
      last = parseEvents(r.stdout).find((e) => e.event === "extract") ?? { exit: r.exitCode, error: r.stderr.slice(0, 300) || r.stdout.slice(-300) };
      const ix = last.indexing ?? {};
      read += last.lastExtract?.extracted ?? 0; secs += last.lastExtract?.seconds ?? 0;
      const togo = (ix.not_extracted ?? last.pending ?? 0) + (ix.behind ?? 0);
      const rate = secs > 0 && read > 0 ? read / secs : null;
      this.detail(key, { extracted: last.files, pending: last.pending, extract: {
        files: ix.files ?? last.files ?? null, done: ix.indexed ?? null, pending: togo, waiting: ix.waiting ?? 0, runs: i + 1,
        rate_per_min: rate ? Math.round(rate * 600) / 10 : null, eta_s: rate && togo ? Math.round(togo / rate) : null,
        started_at: startedAt, updated_at: new Date().toISOString() } });
      await this.writeFreshness(key);
      if (r.exitCode !== 0 || !last.pending) break;
      this.check(key);
    }
    return last;
  }

  /** One exec, its ID recorded on this folder's row while it runs (only this folder's: never a global record). */
  private async execTracked(key: string, c: ExecClient, cmd: string) {
    if (new TextEncoder().encode(cmd).length > 100 * 1024) throw new Error("command over 100 KiB");
    const id = await c.start(cmd, { timeoutSeconds: 300 });
    this.set(key, { inflight: id, lease_until: Date.now() + LEASE_MS });
    try { return await c.waitFor(id, Date.now(), 400_000); } finally { this.set(key, { inflight: null }); }
  }

  /** A previous job of THIS folder that lost its DO (deploy, eviction) may still have an exec running. Its work is
   *  worth keeping (an extraction step saves what it read only when it ends, up to EXTRACT_BUDGET_SECS of OCR), so
   *  wait for it to finish, and stop it only if it outlives its own time limit. Two execs never write one store. */
  private async drain(key: string) {
    const id = this.row(key)?.inflight;
    if (!id) return;
    const c = this.plainClient();
    try {
      const s = await c.status(id, 0);
      if (s.status === "running") {
        this.detail(key, { note: "finishing the step a restart of the sync service left running, so its work is kept" });
        await this.writeFreshness(key);
        const done = await c.waitFor(id, Date.now(), 330_000).then(() => true, () => false);
        if (!done) { await c.cancel(id); await c.waitFor(id, Date.now(), 120_000).catch(() => {}); }
        this.detail(key, { note: null });
      }
    } catch { /* unknown exec */ }
    this.set(key, { inflight: null });
  }

  /** Archil cuts exec stdout at 4 MiB (gap 32): rc.sh also writes the run to a file on the disk, read over S3. */
  private async fullStdout(stdout: string): Promise<string> {
    const rf = /"event":"runfile","key":"([^"]+)"/.exec(stdout.slice(0, 500))?.[1];
    if (!rf || stdout.includes('"event":"end"')) return stdout;
    const res = await out(this.s3Url(rf), { headers: { authorization: `Bearer ${this.h.env.ARCHIL_API_KEY}` } });
    return res.ok ? await res.text() : stdout;
  }

  private archil(method: string, path: string, body?: unknown) {
    return (this.h.archil ?? archilApi)(this.h.env.ARCHIL_API_KEY, this.h.controlBase, method, path, body);
  }

  /** The folder's own disk, made on first use (about 40 ms). Readers mount this disk and nothing else.
   *  Its name is written to the row before Archil creates it, so the disk can always be found (and removed) again,
   *  also if this object restarts or an answer is lost. Only finishRemoval() ever deletes it. */
  async folderDisk(key: string): Promise<string> {
    const r = this.row(key);
    if (!r || r.removing) throw new Error("no such folder");
    if (r.disk_id) return r.disk_id;
    let p = this.making.get(key);
    if (!p) { p = this.makeDisk(key).finally(() => this.making.delete(key)); this.making.set(key, p); }
    return p;
  }

  private async makeDisk(key: string): Promise<string> {
    let name = this.row(key)!.disk_name;
    if (!name) {
      name = diskName.make(key, this.instance());
      this.h.sql.exec(`UPDATE ds_folders SET disk_name = ?, disk_name_at = ? WHERE key = ? AND disk_name IS NULL`, name, this.now(), key);
      name = this.row(key)?.disk_name ?? name;
    }
    // Archil's disk create is idempotent by name (measured: a second create, even one sent at the same moment,
    // answers 200 with the same disk). So a pending name is adopted by creating it again, never by reading a list.
    this.h.wake();                                              // the pending name is a reason to wake: a lost answer is adopted
    this.h.sql.exec(`UPDATE ds_folders SET disk_name_at = ? WHERE key = ? AND disk_name = ? AND disk_id IS NULL`, this.now(), key, name);
    const d = await this.archil("POST", "/api/disks", { name });
    const id = d?.diskId ?? d?.id ?? d?.disk?.id;
    // Never the answer itself in an error: it carries the token of the disk's default user.
    if (!/^dsk-[0-9a-f]{16}$/.test(String(id))) throw new Error(`disk create: no id in an answer with keys ${Object.keys(d ?? {}).join(",").slice(0, 120)}`);
    this.h.sql.exec(`UPDATE ds_folders SET disk_id = ? WHERE key = ? AND disk_name = ? AND disk_id IS NULL`, id, key, name);
    await this.dropDefaultUser(id, name).catch(() => {});        // the hourly audit (access.ts) retries
    const now = this.row(key);
    if (!now || now.removing) throw new Error("no such folder");   // the disk is on the row; the removal deletes it
    return now.disk_id!;
  }

  /** Archil gives every disk it creates a token user "<disk name>-default": read-write, any number of mounts, no
   *  expiry, its token in the create answer (Archil spike, results/oneuse-swap.md). drive2disk never uses it, so it is
   *  deleted at once. Returns how many were deleted. */
  async dropDefaultUser(id: string, name: string): Promise<number> {
    const d = await this.archil("GET", `/api/disks/${id}`);
    let n = 0;
    for (const u of (d?.authorizedUsers ?? []) as { type?: string; nickname?: string; identifier?: string }[]) {
      if (u.type !== "token" || u.nickname !== `${name}-default` || !u.identifier) continue;
      await this.archil("DELETE", `/api/disks/${id}/users/token?identifier=${encodeURIComponent(u.identifier)}`);
      n++;
    }
    return n;
  }

  /** Copy the finished store onto the folder's disk (rsync: changed files only, each replaced whole). */
  private async mirror(key: string) {
    const disk = await this.folderDisk(key);
    const c = new ExecClient({ apiKey: this.h.env.ARCHIL_API_KEY, controlBase: this.h.controlBase, diskId: this.h.env.ARCHIL_DISK_ID, mode: "readonly",
      extraDisks: { f: { disk, conditional: true } } });
    // --delay-updates: every changed file goes into place at the end, together, so a mounted reader sees a mixed
    // store for as short a time as possible (it still can, briefly: drive2disk.py's Store.manifest() checks the
    // records against the text and says ABSENCE NOT ESTABLISHED until they agree). service.json is the readers' own
    // (writeFreshness), written after this; extract-progress.json is the sync's.
    const r = await this.execTracked(key, c, `rsync -a --delete --delay-updates --exclude /.archil --exclude fetch-log.jsonl --exclude /service.json --exclude /extract-progress.json --exclude '/.*.tmp' '/mnt/archil/d/${storeOf(key)}/' /mnt/archil/f/ && echo mirrored`);
    if (r.exitCode !== 0 || !r.stdout.includes("mirrored")) throw new Error(`copying to the readers' disk failed: ${(r.stderr || r.stdout).slice(-200)}`);
  }

  private plainClient() {
    return new ExecClient({ apiKey: this.h.env.ARCHIL_API_KEY, controlBase: this.h.controlBase, diskId: this.h.env.ARCHIL_DISK_ID, mode: "conditional" });
  }

  // ------------------------------------------------------------------ freshness on the disk

  private s3Url(rel: string, disk = this.h.env.ARCHIL_DISK_ID) {
    return `${s3BaseFor(this.h.controlBase)}/${disk}/${rel.split("/").map(encodeURIComponent).join("/")}`;
  }
  private async put(rel: string, body: BodyInit, type = "application/json", disk?: string) {
    for (let i = 0; i < 4; i++) {
      const r = await out(this.s3Url(rel, disk), { method: "PUT", headers: { authorization: `Bearer ${this.h.env.ARCHIL_API_KEY}`, "content-type": type }, body });
      if (r.ok) return;
      if (r.status !== 409 && r.status < 500) throw new Error(`S3 PUT ${rel}: HTTP ${r.status}`);
      if (i === 3) throw new Error(`S3 PUT ${rel}: HTTP ${r.status} after 4 tries`);   // never a silent success
      await new Promise((ok) => setTimeout(ok, 250 * 4 ** i));
    }
  }

  /** Remove one file over S3; absent already is done. Best effort: a file left behind is only clutter. */
  private async del(rel: string, disk?: string) {
    try { await out(this.s3Url(rel, disk), { method: "DELETE", headers: { authorization: `Bearer ${this.h.env.ARCHIL_API_KEY}` } }); } catch { /* clutter only */ }
  }

  /** service.json in one store: what `drive2disk.py status` and `search` print as freshness. */
  private async writeFreshness(key: string) {
    const r = this.row(key);
    if (!r || r.removing) return;
    const body = { folder: r.title, folder_id: r.drive_id, state: r.state, phase: r.phase, in_sync_as_of: r.verified_at, last_synced: r.last_ok_at,
      checked_at: r.last_check_at, pending_changes: r.dirty_seq > r.done_seq, error: r.last_error, schedule_enabled: !!r.autosync,
      interval_sec: r.interval_sec, written_at: new Date().toISOString(), progress: this.progress(r),
      note: "in_sync_as_of: every change made in Drive before this time is in this store (the Drive change feed can lag by up to about a minute)" };
    // copy: which store this file sits in; the reader's copy says so, and status adds that its search uses the text
    // of the last finished sync while an update runs.
    try { await this.put(`${storeOf(key)}/service.json`, JSON.stringify({ ...body, copy: "store" }, null, 1) + "\n"); } catch { /* next tick */ }
    // The readers' copy says the same, except that it is only as new as the last finished sync.
    if (r.disk_id && r.mirrored_at) {
      // store_gen: the manifest this service published there. A reader whose mount still shows another one says
      // ABSENCE NOT ESTABLISHED instead of answering from it (drive2disk.py Store.manifest()).
      const gen = (JSON.parse(r.summary ?? "null") as { gen?: string } | null)?.gen ?? undefined;
      const reader = { ...body, copy: "reader", store_gen: gen, last_synced: r.mirrored_at, in_sync_as_of: r.dirty_seq > r.done_seq || r.state !== "ready" ? (r.verified_at && r.verified_at <= r.mirrored_at ? r.verified_at : r.mirrored_at) : r.verified_at };
      try { await this.put("service.json", JSON.stringify(reader, null, 1) + "\n", "application/json", r.disk_id); } catch { /* next tick */ }
    }
  }

  /** New search code for a folder no sync has touched since this build. A store's drive2disk.pyz and AGENT.md came
   *  only with its folder's next sync (extract.sh), so a quiet folder kept answering with old code: the fixes in a
   *  deploy never reached it (review by a separate agent, 13 Dec 2026). Each tick copies them, over S3, into the store and the
   *  readers' copy of every idle folder whose copy is older than this build (kv ds:code:<key>), with the launcher
   *  (drive2disk.py, the same text extract.sh writes), and removes the files of the old name (drivesearch.pyz and
   *  drivesearch.py, until 13 Dec 2026). Each file is replaced whole; a search that loses the race fails and the
   *  reader says ABSENCE NOT ESTABLISHED for that folder. */
  private async pushCode(rec: TickRecord) {
    const sha = await codeSha16();
    for (const r0 of this.syncRows()) {
      // Read again per folder (the PUTs before it await): a sync started meanwhile runs and publishes this code itself.
      const r = this.row(r0.key);
      if (!r || r.removing || (r.state !== "ready" && r.state !== "error") || this.held(r, Date.now()) || !r.disk_id || !r.mirrored_at
        || this.h.kvGet<string>(`ds:code:${r.key}`) === sha) continue;
      try {
        for (const disk of [undefined, r.disk_id]) {
          const base = disk ? "" : `${storeOf(r.key)}/`;
          await this.put(`${base}drive2disk.pyz`, pyzBody(), "application/zip", disk);
          await this.put(`${base}AGENT.md`, AGENT_MD, "text/markdown", disk);
          await this.put(`${base}drive2disk.py`, LAUNCHER, "text/x-python", disk);
          for (const old of ["drivesearch.pyz", "drivesearch.py"]) await this.del(`${base}${old}`, disk);
        }
        this.h.kvSet(`ds:code:${r.key}`, sha);
        (rec.code ??= []).push(r.key);
      } catch { /* the next tick tries again */ }
    }
  }

  /** spike-d/store/INDEX.json and INDEX.md: every synced folder, its store and freshness. One writer at a time. */
  writeIndex(): Promise<void> {
    this.indexChain = this.indexChain.then(() => this.writeIndexNow()).catch(() => {});
    return this.indexChain;
  }
  private async writeIndexNow() {
    const now = new Date().toISOString();
    const folders = this.syncRows().map((r) => {
      const s = JSON.parse(r.summary ?? "null");
      return { folder: r.title, drive_folder_id: r.drive_id, store: storeOf(r.key), state: r.state, phase: r.phase, in_sync_as_of: r.verified_at,
        last_synced: r.last_ok_at, last_check: r.last_check_at, pending_changes: r.dirty_seq > r.done_seq, files: s?.files ?? null,
        skipped: s?.skipped ?? null, auto_sync: !!r.autosync, interval_sec: r.interval_sec, error: r.last_error };
    });
    const idx = { written_at: now, disk_paths_are_relative_to: "the Archil disk's mount point (in an exec: /mnt/archil/<name>)", folders };
    const age = (t: string | null) => (t ? `${t.replace("T", " ").replace(/\.\d+Z$/, "Z")}` : "never");
    const md = [
      "# Google Drive folders synced onto this disk", "",
      `Written ${age(now)} by the sync service (times are UTC). One row per folder. To use one: \`cd <store>\` and run`,
      "`python3 drive2disk.py status` (what is there, what was skipped and why, how fresh), then `python3 drive2disk.py search <terms>`.", "",
      "\"In sync as of\" means every change made in Drive before that time is in the store (the Drive change feed can lag by up to about a minute).",
      "Only the folders listed here are kept in sync; any other directory beside this file is not.", "",
      "| Folder | Store (from the disk root) | State | In sync with Drive as of | Last synced | Files | Skipped | Auto-sync |",
      "|---|---|---|---|---|---|---|---|",
      ...folders.map((f) => `| ${f.folder.replace(/\|/g, "/")} | \`${f.store}\` | ${f.state}${f.phase ? ` (${f.phase})` : ""}${f.error ? `: ${f.error.replace(/\|/g, "/").slice(0, 120)}` : ""}${f.pending_changes && f.state === "ready" ? " (changes waiting)" : ""} | ${age(f.in_sync_as_of)} | ${age(f.last_synced)} | ${f.files ?? "-"} | ${f.skipped ?? "-"} | ${f.auto_sync ? `every ${f.interval_sec} s` : "off"} |`),
      "", folders.length ? "" : "No folders yet.", "",
    ].join("\n");
    await this.put(`${STORE_ROOT}/INDEX.json`, JSON.stringify(idx, null, 1) + "\n");
    await this.put(`${STORE_ROOT}/INDEX.md`, md, "text/markdown");
  }

  // ------------------------------------------------------------------ Drive

  private async folderMeta(access: string, id: string): Promise<{ name: string }> {
    const res = await out(`https://www.googleapis.com/drive/v3/files/${id}?fields=id,name,trashed,mimeType&supportsAllDrives=true`, { headers: { authorization: `Bearer ${access}` } });
    if (res.status === 404 || res.status === 403) throw new Error("This Google account cannot open that folder (deleted, or not shared with it). Nothing on the disk was changed.");
    if (!res.ok) throw new Error(`Could not check the folder: HTTP ${res.status}. Nothing on the disk was changed.`);
    const m = await res.json() as { name: string; trashed?: boolean; mimeType?: string };
    if (m.mimeType !== "application/vnd.google-apps.folder") throw new Error("That link is a file, not a folder.");
    // A trashed folder's children count as trashed: rclone would see it empty and delete the whole copy (gap 31).
    if (m.trashed) throw new Error("The folder is in the Drive trash. Nothing on the disk was changed; restore it to resume syncing.");
    return { name: m.name };
  }

  private async startPageToken(access: string): Promise<string> {
    const r = await out("https://www.googleapis.com/drive/v3/changes/startPageToken", { headers: { authorization: `Bearer ${access}` } });
    const j = await r.json() as any;
    if (!r.ok) throw new Error(`changes.getStartPageToken HTTP ${r.status}`);
    return j.startPageToken;
  }

  private async fetchChanges(access: string, pageToken: string) {
    let token = pageToken, calls = 0;
    const changes: { fileId: string; parents?: string[] }[] = [];
    for (;;) {
      const u = new URL("https://www.googleapis.com/drive/v3/changes");
      u.searchParams.set("pageToken", token); u.searchParams.set("pageSize", "1000");
      u.searchParams.set("fields", "nextPageToken,newStartPageToken,changes(fileId,removed,file(parents))");
      const r = await out(u, { headers: { authorization: `Bearer ${access}` } }); calls++;
      const j = await r.json() as any;
      if (!r.ok) throw new Error(`changes.list HTTP ${r.status} ${j?.error?.message ?? ""}`);
      for (const c of j.changes ?? []) changes.push({ fileId: c.fileId, parents: c.file?.parents });
      if (j.nextPageToken) { token = j.nextPageToken; continue; }
      return { changes, newToken: j.newStartPageToken as string, calls };
    }
  }
}
