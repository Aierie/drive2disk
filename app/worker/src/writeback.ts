/**
 * Write-back (beta, off unless DS_BETA_WRITEBACK=1): a shared space copied one way to one Drive folder.
 *
 * Turned on per space by the admin. The destination is a folder this service makes in the admin's My Drive the first
 * time write-back is turned on for that space, and it never changes: turning write-back off and on again goes on in
 * the same folder, and there is no route that points it elsewhere (a new destination means a new space). If the
 * folder is deleted or trashed in Drive, write-back stops and says so; it never makes another one.
 *
 * Google access: a grant of its own (d_oauth slot "google-wb") with the scope drive.file only, which lets this
 * service see and change the files it made and nothing else in the account. The read-only grant that syncs Drive
 * folders is not used and not widened. Turning write-back off never revokes the grant: Google ends every grant of the
 * client with any revoke (results/d.md, disconnect), which would stop every Drive folder too.
 *
 * One round (every WB_INTERVAL_SEC, or "Sync now"):
 *   1. the destination is still there (files.get);
 *   2. an exec lists the space's disk, mounted read-only (vm/wb-list.py): names, sizes, mtimes;
 *   3. Drive lists what is ours for this space (files.list on the appProperty d2dSpace);
 *   4. the planner (src/writeback-plan.ts) says what to do;
 *   5. folders, moves and trashes are made from here; files go up from an exec that mounts the space read-only
 *      (vm/wb-upload.py), with the token added by Archil's egress policy, as the Drive sync does.
 * The machines that use the space see nothing of this: their mounts are not touched.
 */
import { out } from "./net";
import { b64 } from "./command";
import { planWriteback, pathTag, parentOf, baseOf, WB_LIMITS, type DiskListing, type DriveItem, type Plan, type WbFile, type WbLimits, type WbOp } from "./writeback-plan";
import WB_LIST_PY from "../vm/wb-list.py";
import WB_UPLOAD_PY from "../vm/wb-upload.py";

export const WB_SCOPE = "https://www.googleapis.com/auth/drive.file";
export const WB_SLOT = "google-wb";
const WB_INTERVAL_SEC = 600;
const LEASE_MS = 6 * 60_000;           // longer than an exec's 300 s limit: a round a restart cut cannot overlap the next
const UPLOAD_EXECS_PER_ROUND = 3;
const UPLOAD_BUDGET_S = 200;
const JOB_MAX_BYTES = 60 * 1024;       // an exec command is at most 100 KiB, the scripts included
const FOLDER = "application/vnd.google-apps.folder";

export interface WbSpace { key: string; title: string; kind: string; removing: number; disk_id: string | null; created_at: string }

export interface WritebackHost {
  sql: SqlStorage;
  /** The space's row (src/folders.ts), or undefined when it is gone. */
  space(key: string): WbSpace | undefined;
  /** The scope Google granted the write-back slot, or null when there is no grant. */
  grantScope(): string | null;
  /** A fresh access token of the write-back slot (never stored, never logged). */
  token(): Promise<string>;
  /** A consent link for the write-back slot; after it, the space's write-back is turned on. */
  consentLink(key: string): Promise<string>;
  /** Run a command in an exec VM with the space's disk mounted read-only at `mount`; `access`, when given, is added
   *  by the egress policy to requests for www.googleapis.com. */
  exec(disk: string, cmd: string, access: string | null): Promise<{ exitCode: number; stdout: string; stderr: string }>;
  wake(): void;
  now?(): number;
  /** Tests: Drive's base URL and the fetch that reaches it; where the exec mounts the space. */
  driveBase?: string;
  fetch?: typeof fetch;
  mount?: string;
  limits?: Partial<WbLimits>;
}

export interface WbRow {
  key: string; space_created: string; dest_id: string | null; dest_name: string; dest_made: number; enabled: number; created_at: string;
  interval_sec: number; last_run_at: string | null; last_run_ms: number; last_ok_at: string | null; last_error: string | null;
  errors: number; next_try: number; lease_until: number; allow_deletes: number; stats: string | null; totals: string;
}

interface RoundStats {
  at: string; ms: number; listed: number; created: number; updated: number; moved: number; trashed: number; folders: number;
  adopted: number; conflicts: number; waiting: number; deferred: number; held: number; unmanaged: number; bytes: number;
  refused: { path: string; why: string }[]; refusedCount: number; errors: { path: string; why: string }[];
}

class WbError extends Error {}

export class Writeback {
  private running = new Map<string, Promise<void>>();
  private readonly base: string;
  private readonly f: typeof fetch;
  private readonly mount: string;
  private readonly limits: WbLimits;

  constructor(private readonly h: WritebackHost) {
    this.base = h.driveBase ?? "https://www.googleapis.com";
    this.f = h.fetch ?? ((i, init) => out(i, init));
    this.mount = h.mount ?? "/mnt/archil/s";
    this.limits = { ...WB_LIMITS, ...(h.limits ?? {}) };
    h.sql.exec(`CREATE TABLE IF NOT EXISTS wb_spaces (key TEXT PRIMARY KEY, space_created TEXT NOT NULL, dest_id TEXT, dest_name TEXT NOT NULL, dest_made INTEGER NOT NULL DEFAULT 0,
      enabled INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, interval_sec INTEGER NOT NULL DEFAULT ${WB_INTERVAL_SEC}, last_run_at TEXT,
      last_run_ms INTEGER NOT NULL DEFAULT 0, last_ok_at TEXT, last_error TEXT, errors INTEGER NOT NULL DEFAULT 0, next_try INTEGER NOT NULL DEFAULT 0,
      lease_until INTEGER NOT NULL DEFAULT 0, allow_deletes INTEGER NOT NULL DEFAULT 0, stats TEXT, totals TEXT NOT NULL DEFAULT '{"files":0,"bytes":0}')`);
    h.sql.exec(`CREATE TABLE IF NOT EXISTS wb_files (space TEXT NOT NULL, path TEXT NOT NULL, id TEXT NOT NULL, size INTEGER NOT NULL,
      mtime_ms INTEGER NOT NULL, md5 TEXT, PRIMARY KEY (space, path))`);
    h.sql.exec(`CREATE TABLE IF NOT EXISTS wb_dirs (space TEXT NOT NULL, path TEXT NOT NULL, id TEXT NOT NULL, PRIMARY KEY (space, path))`);
  }

  private now() { return this.h.now?.() ?? Date.now(); }
  row(key: string): WbRow | undefined { return this.h.sql.exec(`SELECT * FROM wb_spaces WHERE key = ?`, key).toArray()[0] as unknown as WbRow | undefined; }
  rows(): WbRow[] { return this.h.sql.exec(`SELECT * FROM wb_spaces ORDER BY created_at`).toArray() as unknown as WbRow[]; }
  private set(key: string, f: Partial<Record<keyof WbRow, unknown>>) {
    const ks = Object.keys(f);
    if (ks.length) this.h.sql.exec(`UPDATE wb_spaces SET ${ks.map((k) => `${k} = ?`).join(", ")} WHERE key = ?`, ...ks.map((k) => (f as any)[k]), key);
  }
  files(key: string): WbFile[] {
    return (this.h.sql.exec(`SELECT path, id, size, mtime_ms, md5 FROM wb_files WHERE space = ?`, key).toArray() as any[])
      .map((r) => ({ path: r.path, id: r.id, size: r.size, mtimeMs: r.mtime_ms, md5: r.md5 ?? null }));
  }
  dirs(key: string): Record<string, string> {
    return Object.fromEntries((this.h.sql.exec(`SELECT path, id FROM wb_dirs WHERE space = ?`, key).toArray() as any[]).map((r) => [r.path, r.id]));
  }
  /** "ok", "missing" (no grant: consent needed) or "too-broad" (Google granted more than drive.file). */
  grant(): "ok" | "missing" | "too-broad" {
    const s = this.h.grantScope();
    if (s === null) return "missing";
    return s.trim().split(/\s+/).every((x) => x === WB_SCOPE) ? "ok" : "too-broad";
  }

  /** What the admin page shows, one entry per space that ever had write-back turned on. */
  view() {
    const grant = this.grant();
    return this.rows().filter((r) => this.spaceOf(r)).map((r) => ({
      key: r.key, enabled: !!r.enabled, grant,
      dest: r.dest_id ? { id: r.dest_id, name: r.dest_name, link: `https://drive.google.com/drive/folders/${r.dest_id}`, made: !!r.dest_made } : null,
      intervalSec: r.interval_sec, lastRunAt: r.last_run_at, lastOkAt: r.last_ok_at, lastError: r.last_error, errors: r.errors,
      running: this.running.has(r.key) || r.lease_until > this.now(), stats: JSON.parse(r.stats ?? "null"), totals: JSON.parse(r.totals),
      filesInDrive: (this.h.sql.exec(`SELECT COUNT(*) AS n FROM wb_files WHERE space = ?`, r.key).toArray()[0] as any).n as number,
    }));
  }

  // ------------------------------------------------------------------ admin actions

  /** Turn write-back on. Without a drive.file grant: a consent link (the callback calls this again). The first time:
   *  the destination folder is made, and from then on it is the only place this space is written to. */
  async enable(key: string): Promise<{ consent?: string; dest?: { id: string; name: string } }> {
    const s = this.spaceOrThrow(key);
    const g = this.grant();
    if (g === "missing") return { consent: await this.h.consentLink(key) };
    if (g === "too-broad") throw new WbError("Google granted write-back more than drive.file. Remove this app's access in your Google account (Security, Third-party access), connect Google again, then turn write-back on.");
    const old = this.row(key);
    if (old && old.space_created !== s.created_at) this.forgetSpace(key);
    if (!this.row(key)) {
      this.h.sql.exec(`INSERT OR IGNORE INTO wb_spaces (key, space_created, dest_name, created_at) VALUES (?, ?, ?, ?)`, key, s.created_at, `${s.title} (drive2disk space)`.slice(0, 200), new Date(this.now()).toISOString());
    }
    const access = await this.h.token();
    await this.ensureDest(key, access);
    this.set(key, { enabled: 1, next_try: 0 });
    this.h.wake();
    this.kick(key);
    const r = this.row(key)!;
    return { dest: { id: r.dest_id!, name: r.dest_name } };
  }

  disable(key: string) {
    if (!this.row(key)) throw new WbError("Write-back was never turned on for this space.");
    this.set(key, { enabled: 0 });
    this.h.wake();
  }

  /** A round now. allowDeletes: deletions held back as too many at once go ahead in this one round. */
  syncNow(key: string, allowDeletes = false) {
    this.spaceOrThrow(key);
    const r = this.row(key);
    if (!r?.enabled) throw new WbError("Turn write-back on first.");
    this.set(key, { next_try: 0, last_run_ms: 0, ...(allowDeletes ? { allow_deletes: 1 } : {}) });
    this.h.wake();
    this.kick(key);
  }

  /** The space a row belongs to: the same key and the same creation time (a later space can never inherit a row). */
  private spaceOf(r: WbRow): WbSpace | undefined {
    const s = this.h.space(r.key);
    return s && s.created_at === r.space_created ? s : undefined;
  }

  private spaceOrThrow(key: string): WbSpace {
    const s = this.h.space(key);
    if (!s || s.removing) throw new WbError("No such space.");
    if (s.kind !== "space") throw new WbError("Only a shared space can be written back to Drive; a Drive folder is already in Drive.");
    return s;
  }

  /** The destination's ID is chosen (Drive's generateIds) and written before the folder is made, so a create whose
   *  answer was lost is made again under the same ID (Drive answers 409), never as a second folder. */
  private async ensureDest(key: string, access: string) {
    let r = this.row(key)!;
    if (!r.dest_id) {
      const g = await this.drive(access, "GET", `/drive/v3/files/generateIds?count=1&space=drive&type=files`);
      const id = String(g?.ids?.[0] ?? "");
      if (!/^[A-Za-z0-9_-]{10,80}$/.test(id)) throw new WbError("Drive gave no ID for the destination folder.");
      this.h.sql.exec(`UPDATE wb_spaces SET dest_id = ? WHERE key = ? AND dest_id IS NULL`, id, key);   // never replaced
      r = this.row(key)!;
    }
    if (!r.dest_made) {
      try {
        await this.drive(access, "POST", `/drive/v3/files?fields=id`, { id: r.dest_id, name: r.dest_name, mimeType: FOLDER, appProperties: { d2dSpace: key, d2dRoot: "1" } });
      } catch (e) { if ((e as any).status !== 409) throw e; }
      this.set(key, { dest_made: 1 });
      this.h.sql.exec(`INSERT OR REPLACE INTO wb_dirs (space, path, id) VALUES (?, '', ?)`, key, r.dest_id);
    }
  }

  // ------------------------------------------------------------------ the schedule

  private held(r: WbRow, now: number) { return this.running.has(r.key) || r.lease_until > now; }

  /** When the rows next need the object awake (src/wake.ts). */
  wakeAt(now: number): number | null {
    let t: number | null = null;
    for (const r of this.rows()) {
      if (!r.enabled || this.running.has(r.key)) continue;
      const due = Math.max(r.last_run_ms + r.interval_sec * 1000, r.next_try, r.lease_until);
      if (t === null || due < t) t = due;
    }
    return t;
  }

  /** The alarm: start a round for every space that is due. Resolves when they end. */
  tick(): Promise<void> {
    const now = this.now();
    for (const r of this.rows()) {
      if (!r.enabled || this.held(r, now)) continue;
      if (now >= Math.max(r.last_run_ms + r.interval_sec * 1000, r.next_try)) this.kick(r.key);
    }
    return Promise.all([...this.running.values()]).then(() => {});
  }

  private kick(key: string) {
    const r = this.row(key);
    if (!r || this.held(r, this.now())) return;
    this.set(key, { lease_until: this.now() + LEASE_MS, last_run_ms: this.now() });
    const p = this.round(key).catch(() => {}).finally(() => { this.running.delete(key); this.set(key, { lease_until: 0 }); this.h.wake(); });
    this.running.set(key, p);
  }

  /** Every exec of a round renews the round's lease first, so a restart never starts a second round beside it. */
  private exec(key: string, disk: string, cmd: string, access: string | null) {
    this.set(key, { lease_until: this.now() + LEASE_MS });
    return this.h.exec(disk, cmd, access);
  }

  /** Tests: wait for a running round. */
  settle(key: string) { return this.running.get(key) ?? Promise.resolve(); }

  // ------------------------------------------------------------------ one round

  private async round(key: string): Promise<void> {
    const t0 = this.now(), at = new Date(t0).toISOString();
    const st: RoundStats = { at, ms: 0, listed: 0, created: 0, updated: 0, moved: 0, trashed: 0, folders: 0, adopted: 0, conflicts: 0, waiting: 0,
      deferred: 0, held: 0, unmanaged: 0, bytes: 0, refused: [], refusedCount: 0, errors: [] };
    this.set(key, { last_run_at: at });
    try {
      const space = this.spaceOf(this.row(key)!);
      if (!space || space.removing) { this.forgetSpace(key); return; }
      if (!space.disk_id) throw new WbError("The space's disk is not made yet.");
      if (this.grant() !== "ok") throw new WbError(this.grant() === "missing" ? "Google write-back access is missing (Google was disconnected?). Turn write-back on again to reconnect." : "The write-back grant is broader than drive.file; reconnect it.");
      const r0 = this.row(key)!;
      const access = await this.h.token();
      if (!r0.dest_made) await this.ensureDest(key, access);
      const r = this.row(key)!;
      const allowDeletes = !!r.allow_deletes;

      // 1. The destination: still there, still a folder, not in the trash. Never replaced.
      let dest: any;
      try { dest = await this.drive(access, "GET", `/drive/v3/files/${r.dest_id}?fields=id,trashed,mimeType`); }
      catch (e) { if ((e as any).status === 404) throw new WbError("The Drive folder this space writes to was deleted. Write-back never writes anywhere else: restore it from Drive's trash, or make a new space."); throw e; }
      if (dest.trashed) throw new WbError("The Drive folder this space writes to is in Drive's trash. Restore it there; write-back never writes anywhere else.");
      if (dest.mimeType !== FOLDER) throw new WbError("The destination is no longer a folder.");

      // 2. The space's disk, as an exec sees it (read-only mount).
      const ls = await this.exec(key, space.disk_id, `printf '%s' '${b64(WB_LIST_PY)}' | base64 -d > /tmp/wb-list.py && python3 /tmp/wb-list.py '${this.mount}'`, null);
      const ev = lastEvent(ls.stdout, "wblist");
      if (!ev || ev.error || ls.exitCode !== 0) throw new WbError(`listing the space failed: ${String(ev?.error ?? ls.stderr ?? "").slice(-200)}`);
      if (ev.truncated) throw new WbError("The space has more than 50,000 entries: too many for the beta. Nothing was sent.");
      const disk: DiskListing = { now: Number(ev.now), files: (ev.files as [string, number, number][]).map(([path, size, mtimeMs]) => ({ path, size, mtimeMs })),
        dirs: ev.dirs as string[], other: (ev.other as [string, string][]).map(([path, why]) => ({ path, why })) };
      st.listed = disk.files.length;

      // 3. What Drive holds of ours for this space.
      const drive = await this.listOurs(access, key);

      // 4. The plan.
      const plan = planWriteback({ space: key, rootId: r.dest_id!, disk, drive, files: this.files(key), dirs: this.dirs(key), limits: this.limits, allowDeletes });
      Object.assign(st, { conflicts: plan.conflicts, waiting: plan.waiting.length, deferred: plan.deferred, held: plan.held, unmanaged: plan.unmanaged,
        refused: plan.refused.slice(0, 20), refusedCount: plan.refused.length });

      // 5. Carry it out. The space and the switch are read again before anything is changed in Drive.
      await this.apply(key, access, space.disk_id, plan, st);
      if (allowDeletes && !plan.held) this.set(key, { allow_deletes: 0 });
      const ok = !st.errors.length;
      this.set(key, { last_error: ok ? null : `${st.errors.length} file(s) not sent: ${st.errors[0].path}: ${st.errors[0].why}`.slice(0, 400), errors: 0, next_try: 0,
        ...(ok ? { last_ok_at: at } : {}) });
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      const r1 = this.row(key);
      if (!r1) return;
      const errors = r1.errors + 1;
      this.set(key, { last_error: /invalid_grant/.test(msg) ? "Google write-back access expired or was revoked: turn write-back on again to reconnect." : msg.replace(/https?:\/\/\S+/g, "<url>").slice(0, 400),
        errors, next_try: this.now() + Math.min(30 * 60_000, 60_000 * 2 ** (errors - 1)) });
    } finally {
      st.ms = this.now() - t0;
      if (this.row(key)) {
        const tot = JSON.parse(this.row(key)!.totals);
        this.set(key, { stats: JSON.stringify(st), totals: JSON.stringify({ files: tot.files + st.created + st.updated, bytes: tot.bytes + st.bytes }) });
      }
    }
  }

  /** Still allowed to change Drive for this space? Read synchronously, right before each change. */
  private live(key: string) {
    const r = this.row(key), s = r && this.spaceOf(r);
    return !!s && !s.removing && !!r.enabled;
  }

  private async apply(key: string, access: string, disk: string, plan: Plan, st: RoundStats) {
    const dirs = new Map(Object.entries(this.dirs(key)));
    const err = (path: string, e: unknown) => st.errors.push({ path, why: (e instanceof Error ? e.message : String(e)).replace(/https?:\/\/\S+/g, "<url>").slice(0, 200) });
    const uploads: Extract<WbOp, { op: "upload" }>[] = [];
    for (const op of plan.ops) {
      if (!this.live(key)) return;
      try {
        if (op.op === "adopt") {
          if (op.folder) { this.h.sql.exec(`INSERT OR REPLACE INTO wb_dirs (space, path, id) VALUES (?, ?, ?)`, key, op.path, op.id); dirs.set(op.path, op.id); }
          else this.h.sql.exec(`INSERT OR REPLACE INTO wb_files (space, path, id, size, mtime_ms, md5) VALUES (?, ?, ?, ?, ?, ?)`, key, op.path, op.id, op.size ?? -1, op.mtimeMs ?? -1, op.md5 ?? null);
          st.adopted++;
        } else if (op.op === "mkdir") {
          const parent = dirs.get(parentOf(op.path));
          if (!parent) throw new Error("its parent folder could not be made");
          const j = await this.drive(access, "POST", `/drive/v3/files?fields=id`, { name: baseOf(op.path), mimeType: FOLDER, parents: [parent], appProperties: { d2dSpace: key, d2dPath: pathTag(op.path) } });
          this.h.sql.exec(`INSERT OR REPLACE INTO wb_dirs (space, path, id) VALUES (?, ?, ?)`, key, op.path, j.id);
          dirs.set(op.path, j.id);
          st.folders++;
        } else if (op.op === "move") {
          const parent = dirs.get(parentOf(op.path));
          if (!parent) throw new Error("its folder could not be made");
          const cur = await this.drive(access, "GET", `/drive/v3/files/${op.id}?fields=parents`);
          const remove = (cur.parents ?? []).filter((p: string) => p !== parent).join(",");
          await this.drive(access, "PATCH", `/drive/v3/files/${op.id}?fields=id&addParents=${encodeURIComponent(parent)}${remove ? `&removeParents=${encodeURIComponent(remove)}` : ""}`, { name: baseOf(op.path) });
          st.moved++;
        } else if (op.op === "forget") {
          this.h.sql.exec(`DELETE FROM wb_files WHERE space = ? AND path = ?`, key, op.path);
        } else if (op.op === "upload") {
          uploads.push(op);
        } else if (op.op === "trash") {
          if (uploads.length) { await this.upload(key, disk, access, uploads.splice(0), dirs, st); if (!this.live(key)) return; }
          try { await this.drive(access, "PATCH", `/drive/v3/files/${op.id}?fields=id`, { trashed: true }); }
          catch (e) { if ((e as any).status !== 404) throw e; }
          this.h.sql.exec(`DELETE FROM wb_files WHERE space = ? AND path = ? AND id = ?`, key, op.path, op.id);
          st.trashed++;
        }
      } catch (e) { err(op.path, e); }
    }
    if (uploads.length && this.live(key)) await this.upload(key, disk, access, uploads, dirs, st);
  }

  /** Files go up from an exec that mounts the space read-only; each result is written to the manifest as it is read. */
  private async upload(key: string, disk: string, access: string, ops: Extract<WbOp, { op: "upload" }>[], dirs: Map<string, string>, st: RoundStats) {
    const jobs: { path: string; size: number; mtimeMs: number; id: string | null; parent: string; name: string; props: Record<string, string> }[] = [];
    for (const u of ops) {
      const parent = dirs.get(parentOf(u.path));
      if (!parent && !u.id) { st.errors.push({ path: u.path, why: "its folder could not be made" }); continue; }
      jobs.push({ path: u.path, size: u.size, mtimeMs: u.mtimeMs, id: u.id, parent: parent ?? "", name: baseOf(u.path),
        props: { d2dSpace: key, d2dPath: pathTag(u.path), d2dSize: String(u.size), d2dMtime: String(u.mtimeMs) } });
    }
    const byPath = new Map(ops.map((u) => [u.path, u]));
    for (let i = 0, execs = 0; i < jobs.length; execs++) {
      if (execs >= UPLOAD_EXECS_PER_ROUND || !this.live(key)) { st.deferred += jobs.length - i; return; }
      // As many as fit in one command.
      const batch: typeof jobs = [];
      while (i < jobs.length && (batch.length === 0 || b64(JSON.stringify({ ops: [...batch, jobs[i]] })).length <= JOB_MAX_BYTES)) batch.push(jobs[i++]);
      const job = b64(JSON.stringify({ ops: batch, budget_s: UPLOAD_BUDGET_S, ...(this.h.driveBase ? { base: this.h.driveBase } : {}) }));
      const r = await this.exec(key, disk, `printf '%s' '${b64(WB_UPLOAD_PY)}' | base64 -d > /tmp/wb-upload.py && WB_JOB_B64='${job}' python3 /tmp/wb-upload.py '${this.mount}'`, access);
      const seen = new Set<string>();
      for (const line of r.stdout.split("\n")) {
        let e: any; try { e = JSON.parse(line); } catch { continue; }
        if (e?.event !== "up" || !byPath.has(e.path)) continue;
        seen.add(e.path);
        const u = byPath.get(e.path)!;
        if (e.ok) {
          // A file that changed while it went up, or whose bytes Drive saw differently, is sent again next round.
          const again = e.torn || e.mismatch;
          this.h.sql.exec(`INSERT OR REPLACE INTO wb_files (space, path, id, size, mtime_ms, md5) VALUES (?, ?, ?, ?, ?, ?)`, key, u.path, String(e.id),
            again ? -1 : u.size, again ? -1 : u.mtimeMs, e.md5 ?? null);
          if (u.id) st.updated++; else st.created++;
          st.bytes += u.size;
          if (e.mismatch) st.errors.push({ path: u.path, why: "Drive's checksum differs from the bytes sent; it is sent again" });
        } else if (e.gone) {
          this.h.sql.exec(`DELETE FROM wb_files WHERE space = ? AND path = ?`, key, u.path);   // made again next round
        } else if (e.deferred) st.deferred++;
        else if (e.changed) st.waiting++;
        else st.errors.push({ path: u.path, why: String(e.why ?? "not sent") });
      }
      // An exec that died part way: what it did not report is not known to be in Drive. A file it made anyway is
      // found again next round by its d2dPath tag (the planner adopts it), never sent twice as a duplicate.
      for (const b of batch) if (!seen.has(b.path)) st.errors.push({ path: b.path, why: `the upload exec ended without a result (exit ${r.exitCode})` });
    }
  }

  private async listOurs(access: string, key: string): Promise<DriveItem[]> {
    const items: DriveItem[] = [];
    let page: string | undefined;
    const q = `appProperties has { key='d2dSpace' and value='${key.replace(/['\\]/g, "")}' } and trashed = false`;
    do {
      const u = `/drive/v3/files?pageSize=1000&spaces=drive&fields=${encodeURIComponent("nextPageToken,files(id,name,parents,mimeType,md5Checksum,size,appProperties)")}&q=${encodeURIComponent(q)}${page ? `&pageToken=${encodeURIComponent(page)}` : ""}`;
      const j = await this.drive(access, "GET", u);
      for (const f of j.files ?? []) items.push({ id: f.id, name: f.name, parents: f.parents ?? [], folder: f.mimeType === FOLDER, mime: f.mimeType,
        md5: f.md5Checksum ?? null, size: f.size === undefined ? null : Number(f.size), props: f.appProperties ?? {} });
      page = j.nextPageToken;
    } while (page);
    return items;
  }

  /** One Drive API call from the Durable Object, retried on 429 and 5xx. Errors carry the status, never a URL. */
  private async drive(access: string, method: string, path: string, body?: unknown): Promise<any> {
    for (let i = 0; ; i++) {
      const res = await this.f(this.base + path, { method, headers: { authorization: `Bearer ${access}`, ...(body === undefined ? {} : { "content-type": "application/json" }) },
        body: body === undefined ? undefined : JSON.stringify(body) });
      const text = await res.text();
      let j: any; try { j = JSON.parse(text); } catch { j = null; }
      if (res.ok) return j ?? {};
      const reason = j?.error?.errors?.[0]?.reason ?? "";
      if ((res.status === 429 || res.status >= 500 || /rateLimitExceeded/i.test(reason)) && i < 3) { await new Promise((ok) => setTimeout(ok, 500 * 4 ** i)); continue; }
      const e = new Error(reason === "storageQuotaExceeded" ? "Drive storage is full." : `Drive ${method}: HTTP ${res.status} ${reason} ${String(j?.error?.message ?? "").slice(0, 160)}`.trim());
      (e as any).status = res.status;
      throw e;
    }
  }

  /** A space that is gone: its write-back rows go. Its Drive folder stays in Drive (it may now be the only copy). */
  forgetSpace(key: string) {
    this.h.sql.exec(`DELETE FROM wb_files WHERE space = ?`, key);
    this.h.sql.exec(`DELETE FROM wb_dirs WHERE space = ?`, key);
    this.h.sql.exec(`DELETE FROM wb_spaces WHERE key = ?`, key);
  }
}

export function isWbError(e: unknown): e is Error { return e instanceof WbError; }

function lastEvent(stdout: string, name: string): any {
  let found: any = null;
  for (const line of stdout.split("\n")) { try { const e = JSON.parse(line); if (e?.event === name) found = e; } catch { /* not ours */ } }
  return found;
}
