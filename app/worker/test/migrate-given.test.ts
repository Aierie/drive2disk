/**
 * The `given` migration (src/access.ts): on a ledger from before it, sessions the old rule had already ended (past
 * the per-token limit, newest first by row id) must stay ended, and the rest become "handed out" in their old order.
 *   bun test test/migrate-given.test.ts
 */
import { expect, test } from "bun:test";
import { Access } from "../src/access";
import { sqlStorage } from "./tear/fakes";

test("sessions past the limit before the migration stay ended", () => {
  const sql = sqlStorage();
  sql.exec(`CREATE TABLE d_kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)`);
  // The ledger as it was before `given` (all other columns present).
  sql.exec(`CREATE TABLE ac_creds (id INTEGER PRIMARY KEY AUTOINCREMENT, token_id TEXT NOT NULL, session TEXT NOT NULL,
    folder_key TEXT NOT NULL, disk TEXT NOT NULL, type TEXT NOT NULL, ident TEXT NOT NULL, created_at TEXT NOT NULL,
    nickname TEXT NOT NULL DEFAULT '', admin_hash TEXT, dead INTEGER NOT NULL DEFAULT 0, mode TEXT NOT NULL DEFAULT 'ro')`);
  const add = (tok: string, s: string, ident = "u-" + s) => sql.exec(`INSERT INTO ac_creds (token_id, session, folder_key, disk, type, ident, created_at, nickname) VALUES (?, ?, 'k', 'dsk-0', 'token', ?, '2026-12-01', 'n')`, tok, s, ident);
  for (const s of ["s1", "s2", "s3", "s4"]) { add("t1", s); add("t1", s, `u2-${s}`); }   // two folders each; s4 newest
  add("t2", "x1");
  add("t1", "p", "");                    // a pending row: not a session yet
  new Access({ sql, env: {} as any, controlBase: "", folders: { rows: () => [], row: () => undefined } as any, googleConnected: () => false,
    consentLink: async () => "", revokeGoogle: async () => "", reconcile: async () => {}, reconcileAll: async () => {}, wake: () => {}, sessionsPerToken: 2 } as any);
  const rows = sql.exec(`SELECT session, dead, given FROM ac_creds ORDER BY id`).toArray() as { session: string; dead: number; given: number }[];
  const by = (s: string) => rows.filter((r) => r.session === s);
  for (const s of ["s1", "s2"]) expect(by(s).every((r) => r.dead === 1)).toBe(true);
  for (const s of ["s3", "s4", "x1"]) expect(by(s).every((r) => r.dead === 0 && r.given > 0)).toBe(true);
  expect(by("p")[0].given).toBe(0);
});
