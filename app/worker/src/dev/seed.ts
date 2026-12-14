/** Local demos only: folders and spaces that look synced, with no Drive folder and no Archil disk behind them, so a
 *  page can be shown without Google or Archil. Nothing syncs them (autosync off, nothing pending). Part of the test
 *  build only (POST /admin/api/dev/seed in src/dev/index.ts). */
import type { Folders } from "../folders";

export interface SeedItem { title: string; kind?: "drive" | "space"; files?: number; error?: string | null; key?: string }

export function devSeed(sql: SqlStorage, folders: Folders, items: SeedItem[]): string[] {
  const set = (key: string, f: Record<string, unknown>) => {
    const ks = Object.keys(f);
    sql.exec(`UPDATE ds_folders SET ${ks.map((k) => `${k} = ?`).join(", ")} WHERE key = ?`, ...ks.map((k) => f[k]), key);
  };
  const now = new Date().toISOString(), keys: string[] = [];
  for (const it of (items ?? []).slice(0, 12)) {
    // An item with the key of a seeded folder and `error`: that folder fails (a string) or recovers (null), as a
    // failed or finished sync would leave it (the alert tests).
    const was = it.key ? folders.row(it.key) : undefined;
    if (it.key && "error" in it && was?.drive_id.startsWith("demo-")) {
      set(it.key, it.error ? { state: "error", last_error: String(it.error).slice(0, 400), errors: was.errors + 1, ...(was.errors ? {} : { fail_since: Date.now() }) }
        : { state: "ready", last_error: null, errors: 0, fail_since: null, last_ok_at: now });
      keys.push(it.key); continue;
    }
    const title = String(it.title ?? "").slice(0, 80).trim(); if (!title) continue;
    const kind = it.kind === "space" ? "space" : "drive";
    const key = `${title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 24) || "demo"}-${Math.random().toString(16).slice(2, 8)}`;
    sql.exec(`INSERT INTO ds_folders (key, drive_id, title, link, autosync, created_at, state, first_ready_at, last_ok_at, verified_at, last_check_at, dirty_seq, done_seq, kind, summary)
      VALUES (?, ?, ?, NULL, 0, ?, 'ready', ?, ?, ?, ?, 1, 1, ?, ?)`, key, kind === "space" ? "" : `demo-${key}`, title, now, now, now, now, now, kind,
      JSON.stringify({ files: it.files ?? 0 }));
    if (it.error && kind === "drive") set(key, { state: "error", last_error: String(it.error).slice(0, 400), errors: 1, fail_since: Date.now() });
    keys.push(key);
  }
  return keys;
}
