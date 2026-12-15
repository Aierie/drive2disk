/**
 * Access: folders, one admin token, reader tokens. Nothing else is shown to a person.
 *
 * - The admin token is the Worker secret DS_ADMIN_TOKEN. It opens the admin page and, like a reader token, the
 *   one command (it reads every folder).
 * - A reader token is random (dsr_ + 32 characters); only its SHA-256 is stored. It names the folders the admin
 *   ticked, an optional end, and whether it was revoked.
 * - Underneath, each folder has its own Archil disk (Folders.folderDisk). The one command trades the token, in an
 *   Authorization header (never a URL; header x-drive2disk-token), for read-only Archil credentials of exactly those disks: a mount token
 *   where the machine can reach Archil's mount servers, else read-only S3 keys for an rclone mount. Each trade is
 *   a "session" with its own Archil users, so two machines can use one token at once.
 * - Revoking deletes every Archil user made for the token: Archil ends open mounts within about 30 s (measured,
 *   results/access.md A2) and refuses new ones. An end time is also set on the Archil users themselves.
 *
 * How races are ruled out (src/reconcile.ts; results/tear.md, "Refactor"):
 * - ac_creds is a ledger written BEFORE each Archil user is created (ident '' = being created), with the
 *   nickname sent to Archil, so a user can always be found again, even after a crash.
 * - justified(row) is the one rule for whether a credential may exist. It is synchronous and reads only SQLite.
 *   connect() hands out only rows that pass it, with no await between the check and the reply.
 * - Nothing here deletes at Archil except reconcileCreds(), which deletes every row that fails justified().
 *   Revoke, admin-token replacement, folder removal and disconnect only change rows and ask for a reconcile.
 *
 * Grants by identity: a token row may name an owner (an email, as a sign-in vouched for it) and have no holder: its
 * hash is of a value nobody was given. Such a grant is used through one-time enrolment codes (dse_, ac_enrol), which
 * the owner gets after signing in. A code stands for its grant at /r/status and /r/connect until the connect that
 * hands out a session spends it, in that connect's commit; after that the machine's own keys renew, exactly as with
 * a token. A code's expiry limits only when it can connect, never how long the session lasts.
 *
 * Environment tokens: the owner, signed in, mints a token from one of their grants for one environment (a Claude Code
 * cloud environment's network secret, an Amp orb's DRIVE2DISK_TOKEN), so no secret passes through an agent's tool
 * calls. It is a token row of its own (parent: the grant), with the grant's folders: it can be refreshed (a new value;
 * the old one stops at once) or revoked alone, and it is refused whenever its grant is (revoked or ended).
 *
 * Pairing: a machine with no token makes its own secret (dsp_), registers only its hash (/r/pair) and shows a short
 * pairing ID. Its owner approves that ID while signed in, in their browser at /me (an agent can only hand them the
 * link: it could be told which ID to approve). "Keep connected" ticked: renewable, like any session, until it is
 * ended; unticked: one session of at most AGENT_SESSION_MS, whose key may re-key it while it lasts (e.g. to change
 * route) but never past its first end. Approval may pick a
 * subset of the grant's folders. Approving turns the pairing into an enrolment code whose value only the machine
 * holds; the machine's next run presents its secret and connects exactly as with a code. What an agent sees (the ID)
 * opens nothing without the secret.
 */
import { archilApi, type ArchilCall } from "./archil-api";
import { s3BaseFor } from "./exec-client";
import type { Folders } from "./folders";
import { KEY_HASH_RE, nick, SESSION_KEY_RE, SESSION_RE, sessionId, tokenId } from "./names";
import { PENDING_MS, RETRY_MS } from "./wake";

export interface AccessHost {
  sql: SqlStorage;
  env: { ARCHIL_API_KEY: string; ARCHIL_REGION: string; DS_ADMIN_TOKEN?: string; PUBLIC_BASE: string };
  controlBase: string;
  folders: Folders;
  googleConnected(): boolean;
  consentLink(pendingLink?: string): Promise<string>;
  /** Revoke the Google grant at Google and forget it. Called only by reconcileGoogle(). */
  revokeGoogle(): Promise<string>;
  /** The credentials reconcile (single-flight, src/reconcile.ts); resolves when it has acted on every change made
   *  before the call. Whatever it could not finish stays in the rows, and the alarm follows the rows. */
  reconcile(): Promise<void>;
  /** Every reconcile (credentials, folders, the Google grant). */
  reconcileAll(): Promise<void>;
  /** The clock (tests move it; default Date.now). */
  now?(): number;
  /** Sessions one token may hold at once (default SESSIONS_PER_TOKEN; the model uses 2). */
  sessionsPerToken?: number;
  /** How long a session lasts (default SESSION_MS, 3 days; the model uses 10 minutes). A function is asked each time
   *  (a test build may change it while running); undefined from it means the default. */
  sessionMs?: number | (() => number | undefined);
  /** The Archil control API (default archilApi; a test build may wrap it to inject failures). */
  archil?: ArchilCall;
  /** What the reconcile and connect decided, for a test build's race checks. Not set in production. */
  trace?(m: string): void;
  /** Make the alarm agree with the rows now (src/wake.ts). Synchronous; called after writing a row that implies
   *  work and before the external call it records. */
  wake(): void;
}

/** only: the folders this session may have (a subset of the token's, chosen at pairing); renews: false for a session an
 *  agent approved (its key does not renew it); until: the end a re-key of such a session may not pass. */
type Who = { kind: "admin"; id: "admin"; name: "admin"; only?: string[] | null; renews?: boolean; until?: number }
  | { kind: "reader"; id: string; name: string; row: TokenRow; enrol?: string; only?: string[] | null; renews?: boolean; until?: number };
/** A machine known by one of its session's keys: the token's rules, for that one session. */
type KeyWho = Who & { session: string; lineage: string; adminHash?: string };
interface NameRow { token_id: string; session: string; ended: number; given_at: number | null; issued_at: number | null; expires_at: number | null; end_reason: string | null; key_hash: string | null; view_hash: string | null; admin_hash: string | null; lineage: string | null; folders: string | null; no_renew: number }
interface TokenRow { id: string; name: string; hash: string; folders: string; write: string; created_at: string; ends_at: string | null; revoked_at: string | null; last_used_at: string | null; purge: number; owner: string | null; parent: string | null }
/** A one-time enrolment code (dse_): its hash, its grant, until when it may connect, and the session that spent it. */
interface EnrolRow { hash: string; token_id: string; created_at: number; expires_at: number; used_session: string | null; used_at: number | null; folders: string | null; renews: number; via: string | null }
/** A machine's request to be paired: the hash of the secret it holds (dsp_), the ID it shows, its host name, until when
 *  it may be approved, and, once approved, by whom and how. */
interface PairRow { hash: string; pair_id: string; label: string; created_at: number; expires_at: number; approved_at: number | null; approved_by: string | null; via: string | null; country?: string; network?: string }
/** One Archil user. ident '' while it is being created; admin_hash: the admin token it was made for. */
type EndReason = "replaced" | "released" | "limit" | "admin" | "owner" | "renewed" | "stale-key";
/** Why a session holds nothing: an EndReason, or "expired" (its life ran out; it is not ended, and its key may
 *  still renew it inside the window). */
interface CredRow { id: number; token_id: string; session: string; folder_key: string; disk: string; type: string; ident: string; nickname: string; admin_hash: string | null; dead: number; created_at: string; mode: "ro" | "rw"; given: number }
const AUDIT_MS = 60 * 60_000;       // the listing audit (Archil's own user lists against the ledger) runs at most hourly

const SESSIONS_PER_TOKEN = 25;
/** How long an enrolment code may be used to connect (the session it makes lasts SESSION_MS like any other). */
export const ENROL_MS = 15 * 60_000;
/** How long a pairing may wait for approval; after approval the machine has ENROL_MS to collect. */
export const PAIR_MS = 10 * 60_000;
/** A session approved for one session (keep connected unticked) lasts at most this long; its key does not renew it. */
export const AGENT_SESSION_MS = 24 * 3600_000;
const PENDING_PAIRS = 10_000;       // pairings waiting for approval at once, from everywhere (anyone may ask; a bound on storage)
const PAIRS_PER_SOURCE = 5;         // … from one source: an IPv4 address or an IPv6 /64 (what one machine or home is given)
const PAIRS_PER_NETWORK = 20;       // … and from the network around it: an IPv4 /24 or an IPv6 /48 (D2D-02)
const EXPIRED_PAIRS_KEPT = 5000;    // unapproved pairings past their end, kept only to tell a late run "expired"
function fnv(s: string): string {
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; }
  return h.toString(16).padStart(8, "0");
}
/** The address's source (IPv4 address or IPv6 /64) and wider network (IPv4 /24 or IPv6 /48), as short, stable
 *  stand-ins (the limits keep no address). A missing or unreadable address is one source of its own, "none". */
export function sourceOf(ip: string): { src: string; net: string } {
  const a = ip.trim().toLowerCase();
  const v4 = /^(?:::ffff:)?(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(a);
  if (v4) { const q = v4.slice(1, 5).map(Number); if (q.every((n) => n <= 255)) return { src: fnv("4:" + q.join(".")), net: fnv("4n:" + q.slice(0, 3).join(".")) }; }
  if (/^[0-9a-f:]+$/.test(a) && a.includes(":")) {
    const [head, tail = null, ...more] = a.split("::");
    const hs = head ? head.split(":") : [], ts = tail ? tail.split(":") : [];
    const fill = tail === null ? 0 : 8 - hs.length - ts.length;
    const g = [...hs, ...Array(Math.max(fill, 0)).fill("0"), ...ts];
    if (!more.length && g.length === 8 && g.every((x) => x.length >= 1 && x.length <= 4)) {
      const n = g.map((x) => parseInt(x, 16).toString(16));
      return { src: fnv("6:" + n.slice(0, 4).join(":")), net: fnv("6n:" + n.slice(0, 3).join(":")) };
    }
  }
  return { src: "none", net: "none" };
}
const PAIR_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ";
const PAIR_RE = /^[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{4}-[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{4}$/;
export function pairId(): string {
  const b = crypto.getRandomValues(new Uint8Array(8));
  const c = [...b].map((x) => PAIR_ALPHABET[x % PAIR_ALPHABET.length]).join("");
  return `${c.slice(0, 4)}-${c.slice(4)}`;
}
/** A pairing ID as a person or agent may type it: case, spaces and a missing dash forgiven. */
export function normPairId(v: unknown): string | null {
  const c = String(v ?? "").toUpperCase().replace(/[^0-9A-Z]/g, "");
  const id = c.length === 8 ? `${c.slice(0, 4)}-${c.slice(4)}` : "";
  return PAIR_RE.test(id) ? id : null;
}
const EMAIL_RE = /^[^\s@]{1,64}@[^\s@]{1,255}$/;
/** A session's life: its Archil users expire then, and the service stops holding it a little before (margin()). */
const SESSION_MS = 72 * 3600_000;
/** How long after a session was handed its name its key may still renew it (never past the token's end). */
export const RENEW_WINDOW_MS = 30 * 24 * 3600_000;
/** The service's own end of a session comes this long before Archil's, so the rows, not Archil's clock, decide. */
const margin = (ms: number) => Math.min(5 * 60_000, Math.floor(ms / 4));
/** Session names from a request body: strings of the session form only, at most 50. */
const sessionList = (v: unknown): string[] => Array.isArray(v) ? v.filter((x): x is string => typeof x === "string" && SESSION_RE.test(x)).slice(0, 50) : [];      // older sessions of one token are ended when a 26th machine connects
const NEXT = {
  unknown: "Check that you pasted the whole command. If it still fails, ask the admin for a new reader token.",
  revoked: "Ask the admin for a new reader token; this one cannot be turned back on.",
  ended: "Ask the admin for a new reader token.",
};

export class AccessError extends Error {
  constructor(readonly status: number, readonly code: string, message: string, readonly next: string, readonly extra?: Record<string, string>) { super(message); }
  json() { return { error: this.message, code: this.code, next: this.next, ...this.extra }; }
}

const hex = (b: ArrayBuffer) => [...new Uint8Array(b)].map((x) => x.toString(16).padStart(2, "0")).join("");
export const ADMIN_HASH_HEADER = "x-ds-admin-hash";
/** The email of a person signed in at /me (Cloudflare Access, e.g. with Google) who calls /admin/api/*. Only the
 *  Worker in front sets it, after checking the sign-in cookie; it deletes any value a client sent. */
export const ADMIN_EMAIL_HEADER = "x-d2d-admin-email";
export interface AdminRow { email: string; added_at: string; added_by: string }
export async function sha256(s: string) { return hex(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s))); }
function randomToken(prefix: string, n = 24) {
  const b = crypto.getRandomValues(new Uint8Array(n));
  return prefix + btoa(String.fromCharCode(...b)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
/** The token: header x-drive2disk-token (some egress proxies, e.g. Claude's cloud sessions, drop Authorization on
 *  hosts they do not manage), or Authorization: Bearer. Never a URL parameter. */
function presented(req: Request): [string, string] | null {
  const x = (req.headers.get("x-drive2disk-token") ?? "").trim();
  if (x) return [x, x];
  return /^Bearer\s+(\S+)$/.exec(req.headers.get("authorization") ?? "") as [string, string] | null;
}
const day = (t: string) => t.replace("T", " ").replace(/:\d\d(\.\d+)?Z$/, " UTC");

const hostSessionMs = (h: AccessHost) => typeof h.sessionMs === "function" ? h.sessionMs() : h.sessionMs;

export class Access {
  /** Rows whose Archil create is awaited right now by a connect in this object (they are not stale). */
  private inflight = new Set<number>();
  /** Sessions whose connect is running in this life of the object. A row made by a connect that is no longer running
   *  (it failed, or the object restarted mid-connect) and was never handed out has no holder: it is not justified. */
  private connecting = new Set<string>();
  private now(): number { return this.h.now?.() ?? Date.now(); }
  private iso(): string { return new Date(this.now()).toISOString(); }
  /** A session's life: 3 days unless the host says otherwise. */
  sessionMs(): number { return hostSessionMs(this.h) ?? SESSION_MS; }
  private trace(m: string) { this.h.trace?.(m); }

  constructor(private readonly h: AccessHost) {
    h.sql.exec(`CREATE TABLE IF NOT EXISTS ac_tokens (id TEXT PRIMARY KEY, name TEXT NOT NULL, hash TEXT UNIQUE NOT NULL, folders TEXT NOT NULL,
      created_at TEXT NOT NULL, ends_at TEXT, revoked_at TEXT, last_used_at TEXT, purge INTEGER NOT NULL DEFAULT 0)`);
    // Every session name, per token, kept for good: used by a connect (once), and ended (once, for good) by a later
    // connect's replaces or a release, also before any connect with it has arrived. See connect and endSessions.
    if (!h.sql.exec(`SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'ac_session_names'`).toArray().length) {
      h.sql.exec(`CREATE TABLE ac_session_names (token_id TEXT NOT NULL, session TEXT NOT NULL, ended INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (token_id, session))`);
      if (h.sql.exec(`SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'ac_creds'`).toArray().length)
        h.sql.exec(`INSERT OR IGNORE INTO ac_session_names (token_id, session) SELECT DISTINCT token_id, session FROM ac_creds`);
    }
    // end_reason: why the name ended (replaced, released, limit, admin); seen_at: the machine's guard last asked about it.
    const nc = new Set((h.sql.exec(`PRAGMA table_info(ac_session_names)`).toArray() as any[]).map((c) => c.name));
    if (!nc.has("end_reason")) h.sql.exec(`ALTER TABLE ac_session_names ADD COLUMN end_reason TEXT`);
    if (!nc.has("seen_at")) h.sql.exec(`ALTER TABLE ac_session_names ADD COLUMN seen_at TEXT`);
    // The machine's keys for this session (sha256 of dsk_ and dsv_), the admin token's hash for an admin session, the
    // session it renews (lineage: itself until reconnect by key exists), when it was handed its name, and the
    // machine's host name. Sessions from before keys have none: only their token reaches them.
    // folders: the subset this session may have (a pairing's choice, kept by its renewals; null: all of the token's);
    // no_renew: 1 for a session an agent approved (its key does not renew it).
    for (const [c, t] of [["key_hash", "TEXT"], ["view_hash", "TEXT"], ["admin_hash", "TEXT"], ["lineage", "TEXT"], ["issued_at", "INTEGER"], ["label", "TEXT"], ["folders", "TEXT"], ["no_renew", "INTEGER NOT NULL DEFAULT 0"]] as const)
      if (!nc.has(c)) h.sql.exec(`ALTER TABLE ac_session_names ADD COLUMN ${c} ${t}`);
    h.sql.exec(`CREATE UNIQUE INDEX IF NOT EXISTS ac_session_key ON ac_session_names (key_hash) WHERE key_hash IS NOT NULL`);
    h.sql.exec(`CREATE UNIQUE INDEX IF NOT EXISTS ac_session_view ON ac_session_names (view_hash) WHERE view_hash IS NOT NULL`);
    h.sql.exec(`CREATE TABLE IF NOT EXISTS ac_creds (id INTEGER PRIMARY KEY AUTOINCREMENT, token_id TEXT NOT NULL, session TEXT NOT NULL,
      folder_key TEXT NOT NULL, disk TEXT NOT NULL, type TEXT NOT NULL, ident TEXT NOT NULL, created_at TEXT NOT NULL,
      nickname TEXT NOT NULL DEFAULT '', admin_hash TEXT, dead INTEGER NOT NULL DEFAULT 0)`);
    // Rows from before the ledger: add the columns. Admin sessions of that time cannot be told from ones a replaced
    // admin token opened, so they are marked dead (deleted at the first reconcile; the admin runs the command again).
    const tc = new Set((h.sql.exec(`PRAGMA table_info(ac_tokens)`).toArray() as any[]).map((c) => c.name));
    if (!tc.has("purge")) h.sql.exec(`ALTER TABLE ac_tokens ADD COLUMN purge INTEGER NOT NULL DEFAULT 0`);
    // created_by: the admin who made it, by the email they signed in with; null when made with the admin token.
    if (!tc.has("created_by")) h.sql.exec(`ALTER TABLE ac_tokens ADD COLUMN created_by TEXT`);
    // write: the shared spaces (a subset of folders) this token may write to. Drive folders are never writable.
    if (!tc.has("write")) h.sql.exec(`ALTER TABLE ac_tokens ADD COLUMN write TEXT NOT NULL DEFAULT '[]'`);
    // owner: for a grant by identity, the email (lowercased) whose sign-in may mint its enrolment codes. Null: a token.
    if (!tc.has("owner")) h.sql.exec(`ALTER TABLE ac_tokens ADD COLUMN owner TEXT`);
    h.sql.exec(`CREATE INDEX IF NOT EXISTS ac_tokens_owner ON ac_tokens (owner) WHERE owner IS NOT NULL`);
    // parent: an environment token's grant. Refused whenever that grant is.
    if (!tc.has("parent")) h.sql.exec(`ALTER TABLE ac_tokens ADD COLUMN parent TEXT`);
    h.sql.exec(`CREATE TABLE IF NOT EXISTS ac_enrol (hash TEXT PRIMARY KEY, token_id TEXT NOT NULL, created_at INTEGER NOT NULL,
      expires_at INTEGER NOT NULL, used_session TEXT, used_at INTEGER)`);
    // folders: the subset a pairing's approval chose (null: all of the grant's); renews: 0 when an agent approved it;
    // via: how it was approved (agent, browser; null: a code minted at /me).
    const ec = new Set((h.sql.exec(`PRAGMA table_info(ac_enrol)`).toArray() as any[]).map((c) => c.name));
    if (!ec.has("folders")) h.sql.exec(`ALTER TABLE ac_enrol ADD COLUMN folders TEXT`);
    if (!ec.has("renews")) h.sql.exec(`ALTER TABLE ac_enrol ADD COLUMN renews INTEGER NOT NULL DEFAULT 1`);
    if (!ec.has("via")) h.sql.exec(`ALTER TABLE ac_enrol ADD COLUMN via TEXT`);
    h.sql.exec(`CREATE TABLE IF NOT EXISTS ac_pair (hash TEXT PRIMARY KEY, pair_id TEXT UNIQUE NOT NULL, label TEXT NOT NULL DEFAULT '',
      created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, approved_at INTEGER, approved_by TEXT, via TEXT)`);
    const pc = new Set((h.sql.exec(`PRAGMA table_info(ac_pair)`).toArray() as any[]).map((c) => c.name));
    if (!pc.has("src")) h.sql.exec(`ALTER TABLE ac_pair ADD COLUMN src TEXT NOT NULL DEFAULT ''`);
    if (!pc.has("net")) h.sql.exec(`ALTER TABLE ac_pair ADD COLUMN net TEXT NOT NULL DEFAULT ''`);
    // Where the request came from, as Cloudflare saw it (not what the machine says): shown to the person approving.
    if (!pc.has("country")) h.sql.exec(`ALTER TABLE ac_pair ADD COLUMN country TEXT NOT NULL DEFAULT ''`);
    if (!pc.has("network")) h.sql.exec(`ALTER TABLE ac_pair ADD COLUMN network TEXT NOT NULL DEFAULT ''`);
    h.sql.exec(`CREATE INDEX IF NOT EXISTS ac_pair_open ON ac_pair (approved_at, expires_at)`);
    const cc = new Set((h.sql.exec(`PRAGMA table_info(ac_creds)`).toArray() as any[]).map((c) => c.name));
    if (!cc.has("nickname")) {
      h.sql.exec(`ALTER TABLE ac_creds ADD COLUMN nickname TEXT NOT NULL DEFAULT ''`);
      h.sql.exec(`UPDATE ac_creds SET nickname = (CASE WHEN token_id = 'admin' THEN 'admin' ELSE 'r-' || token_id END) || '-' || session`);
    }
    if (!cc.has("admin_hash")) h.sql.exec(`ALTER TABLE ac_creds ADD COLUMN admin_hash TEXT`);
    // mode: what the Archil user was made as (readOnly or not). A rw row is justified only while its write is granted.
    if (!cc.has("mode")) h.sql.exec(`ALTER TABLE ac_creds ADD COLUMN mode TEXT NOT NULL DEFAULT 'ro'`);
    if (!cc.has("dead")) { h.sql.exec(`ALTER TABLE ac_creds ADD COLUMN dead INTEGER NOT NULL DEFAULT 0`); h.sql.exec(`UPDATE ac_creds SET dead = 1 WHERE token_id = 'admin'`); }
    // given: 0 until the connect that made the row hands it out; then the order in which sessions were handed out.
    if (!cc.has("given")) {
      h.sql.exec(`ALTER TABLE ac_creds ADD COLUMN given INTEGER NOT NULL DEFAULT 0`);
      // The old rule counted every session, newest first by row id, and refused those past the limit. End them now,
      // before any becomes "handed out": a session the old rule had ended must not come back.
      const limit = h.sessionsPerToken ?? SESSIONS_PER_TOKEN;
      const rows = h.sql.exec(`SELECT token_id, session, max(id) AS m FROM ac_creds WHERE ident != '' AND dead = 0 GROUP BY token_id, session ORDER BY m DESC`).toArray() as { token_id: string; session: string }[];
      const seen = new Map<string, number>();
      for (const r of rows) {
        const n = (seen.get(r.token_id) ?? 0) + 1; seen.set(r.token_id, n);
        if (n > limit) h.sql.exec(`UPDATE ac_creds SET dead = 1 WHERE token_id = ? AND session = ?`, r.token_id, r.session);
      }
      h.sql.exec(`UPDATE ac_creds SET given = id WHERE ident != '' AND dead = 0`);
    }
    // given_at: when the session was handed out (its connect's commit). Only such a session's key can renew it: the
    // name and keys of an attempt that never got that far speak for nothing. Sessions from before: those whose rows
    // were handed out.
    // expires_at: when the service stops holding the session (issued + life - margin, never past the token's end).
    // Sessions from before: their life starts now, and so does their renewal window.
    if (!nc.has("expires_at")) {
      h.sql.exec(`ALTER TABLE ac_session_names ADD COLUMN expires_at INTEGER`);
      const now = h.now?.() ?? Date.now(), ms = hostSessionMs(h) ?? SESSION_MS;
      h.sql.exec(`UPDATE ac_session_names SET issued_at = ?, expires_at = ? WHERE ended = 0`, now, now + ms - margin(ms));
    }
    if (!nc.has("given_at")) {
      h.sql.exec(`ALTER TABLE ac_session_names ADD COLUMN given_at INTEGER`);
      h.sql.exec(`UPDATE ac_session_names SET given_at = coalesce(issued_at, 0) WHERE EXISTS (SELECT 1 FROM ac_creds c WHERE c.token_id = ac_session_names.token_id AND c.session = ac_session_names.session AND c.given > 0)`);
    }
    // Names are looked up by session alone (a name is used once, by any token), by key and by lineage: the table
    // keeps every name for good, so these are indexed.
    h.sql.exec(`CREATE INDEX IF NOT EXISTS ac_names_session ON ac_session_names (session)`);
    h.sql.exec(`CREATE INDEX IF NOT EXISTS ac_names_key ON ac_session_names (key_hash)`);
    h.sql.exec(`CREATE INDEX IF NOT EXISTS ac_names_view ON ac_session_names (view_hash)`);
    h.sql.exec(`CREATE INDEX IF NOT EXISTS ac_names_lineage ON ac_session_names (token_id, lineage)`);
  }

  private archil(method: string, path: string, body?: unknown) { return (this.h.archil ?? archilApi)(this.h.env.ARCHIL_API_KEY, this.h.controlBase, method, path, body); }
  private tokens(): TokenRow[] { return this.h.sql.exec(`SELECT * FROM ac_tokens WHERE purge = 0 ORDER BY created_at DESC`).toArray() as unknown as TokenRow[]; }
  private token(id: string): TokenRow | undefined { return this.h.sql.exec(`SELECT * FROM ac_tokens WHERE id = ?`, id).toArray()[0] as unknown as TokenRow | undefined; }
  private status(t: TokenRow): "active" | "revoked" | "ended" {
    return t.revoked_at ? "revoked" : t.ends_at && Date.parse(t.ends_at) <= this.now() ? "ended" : "active";
  }
  private kv<T>(k: string): T | undefined { const v = this.h.sql.exec<{ v: string }>(`SELECT v FROM d_kv WHERE k = ?`, k).toArray()[0]?.v; return v === undefined ? undefined : JSON.parse(v); }
  private setKv(k: string, v: unknown) { this.h.sql.exec(`INSERT OR REPLACE INTO d_kv (k, v) VALUES (?, ?)`, k, JSON.stringify(v)); }

  // ------------------------------------------------------------------ who is calling

  /** The Worker in front of this object reads the secret afresh on every request and passes its hash in
   *  ADMIN_HASH_HEADER (a client cannot set it: the Worker overwrites it). This object's own env keeps an old
   *  secret until the object restarts, which after `wrangler secret put` can take minutes. */
  private async adminHash(req?: Request) {
    const edge = req?.headers.get(ADMIN_HASH_HEADER);
    if (edge) return edge === "-" ? null : edge;
    const a = this.h.env.DS_ADMIN_TOKEN;
    return a && a.length >= 20 ? await sha256(a) : null;
  }
  private retired(): string[] { return this.kv<string[]>("ac:adminRetired") ?? []; }
  /** Is h the admin token's hash as this object knows it now? Synchronous. */
  private adminCurrent(h: string | null): boolean {
    if (!h || this.retired().includes(h)) return false;
    const cur = this.kv<string>("ac:adminHash");
    return cur === undefined || cur === h;
  }

  /** The admin token was replaced (a request carries a new hash): one synchronous change of rows, then a reconcile
   *  deletes every admin credential made for the old token. A replaced hash is never accepted again. */
  async adminRotation(req?: Request) {
    const h = await this.adminHash(req);
    if (!h || this.retired().includes(h)) return;
    const prev = this.kv<string>("ac:adminHash");
    if (prev === h) return;
    if (prev) this.setKv("ac:adminRetired", [...this.retired().filter((x) => x !== prev), prev].slice(-20));
    this.setKv("ac:adminHash", h);
    if (prev) void this.h.reconcile();
  }

  /** The admin token, or a reader token that is active. Anything else: an AccessError that says which and what to do.
   *  For the admin, the hash it was accepted with (credentials are bound to it). */
  async who(req: Request, allowEnded = false, allowCode = false): Promise<Who & { adminHash?: string }> {
    const m = presented(req);
    if (!m) throw new AccessError(401, "missing", "No token was sent.", NEXT.unknown);
    await this.adminRotation(req).catch(() => {});
    const h = await this.adminHash(req), presentedHash = await sha256(m[1]);
    // Every await first; the decision is synchronous, against the rotation state as it is now.
    if (h && presentedHash === h && this.adminCurrent(h)) return { kind: "admin", id: "admin", name: "admin", adminHash: h };
    let row = this.h.sql.exec(`SELECT * FROM ac_tokens WHERE hash = ? AND purge = 0`, presentedHash).toArray()[0] as unknown as TokenRow | undefined;
    // An enrolment code stands for its grant, without being spent (the reader asks /r/status before /r/connect).
    const code = row ? undefined : this.enrolRow(presentedHash);
    if (!row && !code) {
      // A machine's pairing secret before its approval: say so (the reader shows the ID again), never "unknown".
      const p = this.pairRow(presentedHash);
      if (p) throw p.approved_at !== null
        ? new AccessError(401, "pair-expired", `Pairing ${p.pair_id} was approved, but this machine did not finish connecting within ${ENROL_MS / 60_000} minutes.`, "Run the command again for a new pairing ID.")
        : p.expires_at > this.now()
        ? new AccessError(401, "pair-pending", `Pairing ${p.pair_id} has not been approved yet.`, "Approve it (connect_this_machine with this ID, or at /me); the machine connects by itself once it is.", { pairing: p.pair_id })
        : new AccessError(401, "pair-expired", `Pairing ${p.pair_id} expired before it was approved.`, "Run the command again for a new pairing ID.");
    }
    if (code) {
      if (!allowCode) throw new AccessError(401, "enrol-code", "A one-time code only connects a machine.", "Run the one command it came with on the machine to connect.");
      row = this.token(code.token_id);
    }
    const no = this.refusal(row, allowEnded) ?? (code ? this.enrolRefusal(code) : null);
    if (no) {
      if (no.code === "ended") void this.h.reconcile();     // its credentials are no longer justified
      throw no;
    }
    return { kind: "reader", id: row!.id, name: row!.name, row: row!, ...(code ? { enrol: code.hash, only: code.folders ? JSON.parse(code.folders) as string[] : null, renews: code.renews !== 0 } : {}) };
  }

  private pairRow(hash: string): PairRow | undefined { return this.h.sql.exec(`SELECT * FROM ac_pair WHERE hash = ?`, hash).toArray()[0] as unknown as PairRow | undefined; }
  /** The session's own rules, from its name row: its folder subset and whether its key renews it. */
  private sessionRules(n: NameRow): { only: string[] | null; renews: boolean } {
    return { only: n.folders ? JSON.parse(n.folders) as string[] : null, renews: !n.no_renew };
  }

  private enrolRow(hash: string): EnrolRow | undefined { return this.h.sql.exec(`SELECT * FROM ac_enrol WHERE hash = ?`, hash).toArray()[0] as unknown as EnrolRow | undefined; }
  /** Why an enrolment code may not connect now (null: it may). Synchronous. Its grant's own state is refusal()'s. */
  private enrolRefusal(e: EnrolRow | undefined): AccessError | null {
    if (!e) return new AccessError(401, "unknown", "This token is not recognised.", NEXT.unknown);
    if (e.used_session) return new AccessError(401, "enrol-used", "This one-time code was already used to connect a machine.",
      "If that was this machine and the command stopped before it finished, run `sudo drive2disk reconnect` here. Otherwise ask for a new code.",
      { token_id: e.token_id });    // the reader renews by the keys it holds for this grant, if any (connect.py main)
    if (e.expires_at <= this.now()) return new AccessError(401, "enrol-expired", `This one-time code expired (codes last ${ENROL_MS / 60_000} minutes).`, "Ask for a new code and run its command within the time.");
    return null;
  }

  /** The machine's key (x-drive2disk-key: dsk_, root's) or, where view is allowed, the person's (x-drive2disk-view:
   *  dsv_, status only). Every await first; then, synchronously: the key's session row, and the same rules as its token
   *  (revoked, ended, purged; an admin session only while the admin token it was made with is current). */
  async byKey(req: Request, view: boolean, allowEnded = false): Promise<KeyWho> {
    const k = (req.headers.get("x-drive2disk-key") ?? "").trim(), v = view ? (req.headers.get("x-drive2disk-view") ?? "").trim() : "";
    const key = k || v, col = k ? "key_hash" : "view_hash";
    const unknown = new AccessError(401, "key-unknown", "This machine's key is not recognised.", "Run the one command from the admin page again on this machine.");
    if (!key || !SESSION_KEY_RE.test(key) || !key.startsWith(k ? "dsk_" : "dsv_")) throw unknown;
    await this.adminRotation(req).catch(() => {});
    const hash = await sha256(key);
    const n = this.h.sql.exec(`SELECT * FROM ac_session_names WHERE ${col} = ?`, hash).toArray()[0] as unknown as NameRow | undefined;
    if (!n) throw unknown;
    const base = { session: n.session, lineage: n.lineage ?? n.session, ...this.sessionRules(n) };
    if (n.token_id === "admin") {
      if (!this.adminCurrent(n.admin_hash)) throw new AccessError(401, "unknown", "The admin token this machine connected with has been replaced.", "Copy the new admin command from the admin page and run it here.");
      return { kind: "admin", id: "admin", name: "admin", adminHash: n.admin_hash!, ...base };
    }
    const row = this.token(n.token_id);
    const no = this.refusal(row, allowEnded);
    if (no) { if (no.code === "ended") void this.h.reconcile(); throw no; }
    return { kind: "reader", id: row!.id, name: row!.name, row: row!, ...base };
  }

  /** Reconnect by key (x-drive2disk-key: the machine's keys, newest first, at most 4; no token). Every await first,
   *  then synchronously:
   *   1. the new session's name was used before (by any token): 409 session-used;
   *   2. no key is known: 401 key-unknown;
   *   3. the first key whose session was handed out and has not ended (expired is fine), named less than
   *      RENEW_WINDOW_MS ago, under its token's rules (or, admin, its admin token current): the
   *      reconnect goes on as that token, continuing that session's lineage, and that session ends at hand-out;
   *   4. else, if the token refuses: its refusal;
   *   4b. else, a handed-out, un-ended key past its window: 403 session-ended;
   *   5. else, if no key is of an ended session (only attempts never handed out): 409 renew-raced while one is still
   *      connecting, else 401 key-unknown;
   *   6. else (a key of an ended session, none live, the token fine): a copy of this machine's key was used
   *      (another machine renewed the lineage, or this one was ended). Every live session of those lineages ends now
   *      (stale-key), and the answer is 403 key-stale, or session-ended when none was live. */
  private async renewer(req: Request, asked: string | null): Promise<KeyWho> {
    const raw = (req.headers.get("x-drive2disk-key") ?? "").split(",").map((x) => x.trim()).filter(Boolean);
    const unknown = new AccessError(401, "key-unknown", "This machine's key is not recognised.", "Run the one command from the admin page again on this machine.");
    if (!raw.length || raw.length > 4 || raw.some((k) => !SESSION_KEY_RE.test(k) || !k.startsWith("dsk_"))) throw unknown;
    await this.adminRotation(req).catch(() => {});
    const hashes = await Promise.all(raw.map((k) => sha256(k)));
    const known = hashes.map((h) => this.h.sql.exec(`SELECT * FROM ac_session_names WHERE key_hash = ?`, h).toArray()[0] as unknown as NameRow | undefined).filter((n): n is NameRow => !!n);
    if (!known.length) throw unknown;
    // Only after a key is known: the answer would otherwise tell anyone whether a name exists.
    if (asked !== null && this.h.sql.exec(`SELECT 1 FROM ac_session_names WHERE session = ?`, asked).toArray().length)
      throw new AccessError(409, "session-used", "That session name was used before.", "Run `sudo drive2disk reconnect` again: it picks a new one.");
    const rule = (n: NameRow): AccessError | null => n.token_id === "admin"
      ? (this.adminCurrent(n.admin_hash) ? null : new AccessError(401, "unknown", "The admin token this machine connected with has been replaced.", "Copy the new admin command from the admin page and run it here."))
      : this.refusal(this.token(n.token_id));
    const now = this.now(), inWindow = (n: NameRow) => (n.issued_at ?? now) + RENEW_WINDOW_MS > now;
    for (const n of known) {
      // Expired is fine (that is what renewing is for), inside the window.
      if (n.ended || n.given_at === null || !inWindow(n) || rule(n)) continue;
      // A session an agent approved: re-keyed only while it lasts (another route, new credentials), never past its end.
      if (n.no_renew && !(n.expires_at !== null && n.expires_at > now)) continue;
      const base = { session: n.session, lineage: n.lineage ?? n.session, only: this.sessionRules(n).only, renews: !n.no_renew, ...(n.no_renew ? { until: n.expires_at! } : {}) };
      if (n.token_id === "admin") return { kind: "admin", id: "admin", name: "admin", adminHash: n.admin_hash!, ...base };
      const row = this.token(n.token_id)!;
      return { kind: "reader", id: row.id, name: row.name, row, ...base };
    }
    const no = rule(known[0]);
    if (no) { if (no.code === "ended") void this.h.reconcile(); throw no; }
    // An agent's approval is for one session: once it has run out, its key does not renew it (the machine pairs again).
    if (known.some((n) => n.no_renew && !n.ended && n.given_at !== null))
      throw new AccessError(403, "pair-again", "This machine was approved for one session (keep connected was not ticked), so its key does not renew it.", "Run the one command again on this machine: it shows a new pairing ID to approve.");
    // A copy shows as a key whose session ended (renewed elsewhere, or the lineage already caught). Keys only of
    // sessions never handed out are no such sign: a connect of this machine's still on its way (try again), or
    // attempts that never finished (this machine never had access by key).
    // Past the window: the key no longer renews (it is not a sign of a copy).
    const next = this.againText(known[0].token_id);
    if (known.some((n) => !n.ended && n.given_at !== null && !inWindow(n)))
      throw new AccessError(403, "session-ended", "This machine's access expired too long ago to be renewed by its key.", next);
    if (!known.some((n) => n.ended)) {
      if (known.some((n) => this.connecting.has(`${n.token_id}|${n.session}`)))
        throw new AccessError(409, "renew-raced", "An earlier request from this machine is still being answered.", "Run `sudo drive2disk reconnect` again in a minute.");
      throw new AccessError(401, "key-unknown", "This machine's keys are of a connect that never finished.", "Run the one command from the admin page again on this machine.");
    }
    const tokenId = known[0].token_id, lineages = [...new Set(known.filter((n) => n.token_id === tokenId).map((n) => n.lineage ?? n.session))];
    const live = lineages.flatMap((l) => (this.h.sql.exec(`SELECT session FROM ac_session_names WHERE token_id = ? AND ended = 0 AND coalesce(lineage, session) = ?`, tokenId, l).toArray() as { session: string }[]).map((r) => r.session));
    if (live.length) {
      if (this.endSessions(tokenId, live, "stale-key").changed) void this.h.reconcile();
      throw new AccessError(403, "key-stale", "This machine's access was renewed elsewhere with a copy of its key, so it has been ended everywhere.", "Tell the admin this machine's key may have been copied; then run the one command from the admin page again on this machine.");
    }
    const newest = [...known].sort((a, b) => (b.issued_at ?? 0) - (a.issued_at ?? 0))[0];
    const by = newest.end_reason === "owner" ? "the person it was approved for ended it on their drive2disk page"
      : newest.end_reason === "admin" ? "the admin ended it" : "it was ended, by the admin or by a newer run of the command";
    throw new AccessError(403, "session-ended", `This machine's access was ended (${by}), so its key no longer renews it.`, next);
  }

  /** What a machine whose key no longer renews it does next, by how its token reached it: a grant pairs again (the
   *  person approves in their browser), an environment token connects again by itself, a reader token is run again. */
  private againText(tokenId: string): string {
    const row = tokenId === "admin" ? null : this.token(tokenId);
    if (row?.owner && !row.parent) return "Run the one command again on this machine: it shows a new pairing ID to approve in your browser.";
    if (row?.parent) return "Run the one command again on this machine: its environment token connects it again.";
    return "Run the one command from the admin page again on this machine: the token still works.";
  }

  private keyed(req: Request) { return !!(req.headers.get("x-drive2disk-key") || req.headers.get("x-drive2disk-view")); }

  /** Why a reader token row may not be used now (null: it may). Synchronous. */
  private refusal(row: TokenRow | undefined, allowEnded = false): AccessError | null {
    if (!row || row.purge) return new AccessError(401, "unknown", "This token is not recognised.", `${NEXT.unknown} If this was the admin token, it has been replaced: copy the new command from the admin page.`);
    const st = this.status(row);
    if (st === "revoked") return new AccessError(403, "revoked", `This reader token ("${row.name}") was revoked by the admin on ${day(row.revoked_at!)}.`, NEXT.revoked);
    if (st === "ended" && !allowEnded) return new AccessError(403, "ended", `This reader token ("${row.name}") ended on ${day(row.ends_at!)}.`, NEXT.ended);
    if (row.parent) {
      const p = this.token(row.parent), pst = p && !p.purge ? this.status(p) : "revoked";
      if (pst === "revoked") return new AccessError(403, "revoked", `This environment token ("${row.name}") came from a grant the admin revoked.`, NEXT.revoked);
      if (pst === "ended" && !allowEnded) return new AccessError(403, "ended", `This environment token ("${row.name}") came from a grant that ended on ${day(p!.ends_at!)}.`, NEXT.ended);
    }
    return null;
  }

  /** The admin token, or an AccessError. Returns the hash it was accepted with: a mutation that grants something
   *  (createToken) checks it again, synchronously with its insert, so a request that straddles a replacement of the
   *  admin token grants nothing. */
  async requireAdmin(req: Request): Promise<string | undefined> {
    const m = presented(req);
    const email = !m ? (req.headers.get(ADMIN_EMAIL_HEADER) ?? "").trim().toLowerCase() : "";
    if (email) {
      // Signed in (Access, e.g. Google) as someone on the admin list: an admin, re-checked on every request, so a
      // removal takes effect at once. Grants made this way are bound to the admin token as it is now (if any).
      if (!this.admins().some((a) => a.email === email))
        throw new AccessError(403, "not-admin-email", `${email} is not an admin of this drive2disk.`, "Ask an admin to add you under People & access → Admins, or sign in with the admin token.");
      const h = await this.adminHash(req);
      return h && this.adminCurrent(h) ? h : undefined;
    }
    await this.adminRotation(req).catch(() => {});
    const h = await this.adminHash(req), presentedHash = m ? await sha256(m[1]) : null;
    if (!m || !h || presentedHash !== h || !this.adminCurrent(h)) {
      throw new AccessError(401, "not-admin", m ? "That is not the admin token." : "Paste the admin token to open this page.",
        "Paste the admin token. If it was lost or leaked, replace it: open \"Lost or leaked the admin token?\" below (whoever deployed the service runs the command).");
    }
    return h;
  }

  /** Who is calling /admin/api/*: the email of a signed-in admin, or null for the admin token. */
  adminCaller(req: Request): string | null { return presented(req) ? null : (req.headers.get(ADMIN_EMAIL_HEADER) ?? "").trim().toLowerCase() || null; }
  /** People who sign in (Access, e.g. Google) and may use the admin page. Kept here; managed from the admin page. */
  admins(): AdminRow[] { return this.kv<AdminRow[]>("ac:admins") ?? []; }
  isAdminEmail(email: string): boolean { const e = email.trim().toLowerCase(); return this.admins().some((a) => a.email === e); }
  addAdmin(rawEmail: string, by: string | null): { admins: AdminRow[]; added: boolean } {
    const email = String(rawEmail ?? "").trim().toLowerCase();
    if (!EMAIL_RE.test(email)) throw new AccessError(400, "email", "That is not an email address.", "Type the address they sign in with, for example name@gmail.com.");
    const list = this.admins();
    if (list.some((a) => a.email === email)) return { admins: list, added: false };
    if (list.length >= 50) throw new AccessError(400, "too-many", "This service already has 50 admins.", "Remove someone first.");
    const next = [...list, { email, added_at: this.iso(), added_by: by ?? "the admin token" }];
    this.setKv("ac:admins", next);
    return { admins: next, added: true };
  }
  removeAdmin(rawEmail: string): { admins: AdminRow[]; removed: boolean } {
    const email = String(rawEmail ?? "").trim().toLowerCase(), list = this.admins();
    const next = list.filter((a) => a.email !== email);
    if (next.length !== list.length) this.setKv("ac:admins", next);
    return { admins: next, removed: next.length !== list.length };
  }

  private grantedKeys(w: Who): string[] {
    const live = new Set(this.h.folders.rows().filter((r) => !r.removing).map((r) => r.key));
    const all = w.kind === "admin" ? [...live] : (JSON.parse(w.row.folders) as string[]).filter((k) => live.has(k));
    return w.only ? all.filter((k) => w.only!.includes(k)) : all;
  }
  /** May this token write to this folder? Only a live shared space, only if the token lists it as writable (the
   *  admin writes to every space). Synchronous; the same rule as justified()'s, from the same rows. */
  private mayWrite(tokenId: string, key: string): boolean {
    const f = this.h.folders.row(key);
    if (!f || f.removing || f.kind !== "space") return false;
    if (tokenId === "admin") return true;
    const t = this.token(tokenId);
    return !!t && (JSON.parse(t.folders) as string[]).includes(key) && (JSON.parse(t.write || "[]") as string[]).includes(key);
  }

  // ------------------------------------------------------------------ the one rule

  /** Why this credential may not exist now (null: it may). Synchronous; reads SQLite only. */
  justified(c: CredRow): string | null {
    // dead: an abandoned connect, or a session ended because newer ones took its place (set once, at the commit that
    // handed out the newer session, so an ended session can never become justified again).
    if (c.dead) return "abandoned or ended";
    // Its session was replaced or given back: final, whatever this row's connect is still doing.
    if (this.sessionEnded(c.token_id, c.session)) return "session ended";
    // Created but never handed out, and its connect is not running: nobody holds this credential.
    if (c.ident !== "" && !c.given && !this.connecting.has(`${c.token_id}|${c.session}`)) return "never handed out";
    const f = this.h.folders.row(c.folder_key);
    if (!f || f.removing || f.disk_id !== c.disk) return "folder gone";
    if (c.mode === "rw" && !this.mayWrite(c.token_id, c.folder_key)) return "write not granted";
    if (c.token_id === "admin") return this.adminCurrent(c.admin_hash) ? null : "admin token replaced";
    const t = this.token(c.token_id);
    if (this.refusal(t)) return "token not active";
    if (!(JSON.parse(t!.folders) as string[]).includes(c.folder_key)) return "folder not granted";
    return null;
  }

  // ------------------------------------------------------------------ readers

  /** What a token may see, for `drive2disk status` and the start of the one command. */
  async readerStatus(req: Request) {
    // By key: that key's session, whatever the query says. By token: the token, or ?session= (an older guard).
    const kw = this.keyed(req) ? await this.byKey(req, true) : null;
    const w = kw ?? await this.who(req, false, true);
    const session = kw ? kw.session : new URL(req.url).searchParams.get("session");
    this.touch(w);
    const rows = new Map(this.h.folders.rows().map((r) => [r.key, r]));
    const mine = session ? this.sessionStatus(w.id, session) : null;
    const named = session ? this.h.sql.exec(`UPDATE ac_session_names SET seen_at = ? WHERE token_id = ? AND session = ? RETURNING end_reason`, this.iso(), w.id, session).toArray()[0] as { end_reason: string | null } | undefined : undefined;
    const over = !!session && (!named || this.sessionEnded(w.id, session));
    return {
      kind: w.kind, name: w.name, token_id: w.id, ends_at: w.kind === "reader" ? w.row.ends_at : null, keys: 1,
      // How the token reached the machine: "grant" (shared with a person by email: they pair it), "env" (that person's
      // environment token), "token" (a reader token from the admin), "admin".
      access: w.kind === "admin" ? "admin" : w.row.owner ? (w.row.parent ? "env" : "grant") : "token",
      // Ended means the session itself is over (closed, run out, or never named), never merely that it holds no folder
      // right now: a session whose every folder the admin removed is still live, and each folder says so (live: false).
      ...(mine ? { session: over ? "ended" : "live", ...this.lifeOf(w, session!),
        ...(over && (named?.end_reason || this.sessionExpired(w.id, session!)) ? { ended_reason: named?.end_reason || "expired" } : {}) } : {}),
      // Also for a key whose session ended (it learns that and why): the one command, renewing, needs the token's
      // folders to go on to the reconnect that finds a copy (renewer rule 6).
      folders: this.grantedKeys(w).map((k) => {
        const r = rows.get(k)!;
        // With ?session= (the reader's guard): what that machine's own credentials allow, by the rule that deletes them.
        const may = mine ? { live: mine.has(k), writable: mine.get(k) ?? false } : { writable: this.mayWrite(w.id, k) };
        return { key: k, title: r.title, ready: !!r.mirrored_at, state: r.state, kind: r.kind, ...may };
      }),
    };
  }

  /** One connected session's folders, from its rows through justified(): key -> may write. A folder it holds no
   *  justified credential for is absent: its Archil user is gone or about to be. Synchronous; reads SQLite only. */
  sessionStatus(tokenId: string, session: string): Map<string, boolean> {
    const out = new Map<string, boolean>();
    for (const c of this.h.sql.exec(`SELECT * FROM ac_creds WHERE token_id = ? AND session = ?`, tokenId, session).toArray() as unknown as CredRow[]) {
      if (c.ident === "" || this.justified(c) !== null) continue;
      out.set(c.folder_key, (out.get(c.folder_key) ?? false) || c.mode === "rw");
    }
    return out;
  }

  /** The trade: a token for read-only Archil credentials of exactly the granted folders' disks.
   *  Each credential's row is written before Archil creates it; only rows that pass justified() at the end, with
   *  no await between that check and the reply, are handed out. Anything else is left to the reconcile. */
  async connect(req: Request) {
    // With the token, or (reconnect) with the machine's keys and no token: see renewer().
    const byKeys = !presented(req) && !!req.headers.get("x-drive2disk-key");
    const body = await req.json().catch(() => ({})) as { route?: string; replaces?: unknown; session?: unknown; key_hash?: unknown; view_hash?: unknown; label?: unknown };
    const renews = byKeys ? await this.renewer(req, typeof body.session === "string" ? body.session : null) : null;
    const w = renews ?? await this.who(req, false, true);
    if (renews && body.key_hash === undefined) throw new AccessError(400, "key", "A reconnect must bring the new session's keys.", "Run `sudo drive2disk reconnect` again.");
    // The machine's two keys for this session, as hashes: both or neither (a machine from before keys).
    const kh = body.key_hash, vh = body.view_hash;
    if ((kh !== undefined || vh !== undefined) && !(typeof kh === "string" && typeof vh === "string" && KEY_HASH_RE.test(kh) && KEY_HASH_RE.test(vh) && kh !== vh))
      throw new AccessError(400, "key", "The machine's keys could not be read.", "Run the command from the admin page again.");
    const keys = typeof kh === "string" ? { kh, vh: vh as string } : null;
    const label = typeof body.label === "string" ? body.label.replace(/[^A-Za-z0-9._-]/g, "").slice(0, 40) : "";
    // Sessions this machine held before (its last run, or an attempt earlier in this run): ended when this one is
    // handed out, in the same commit. Only this token's own sessions; anything else in the list is ignored.
    const replaces = sessionList(body.replaces);
    const route = body.route === "s3" ? "s3" : "native";
    const type = route === "s3" ? "s3" : "token";
    if (!this.grantedKeys(w).length) throw new AccessError(403, "no-folders", "This token has no folders (they were removed).", "Ask the admin to create a token with the folders you need.");
    // The machine names its session, and records the name before it asks: if this answer is lost, the machine still
    // knows the session and its next run ends it (replaces). A name is used once per token, ever.
    const asked = typeof body.session === "string" ? body.session : null;
    if (asked !== null && !SESSION_RE.test(asked)) throw new AccessError(400, "session", "The session name is not 8 hex characters.", "Run the command from the admin page again.");
    const session = asked ?? sessionId();
    // Recorded for good (rows of a failed connect are deleted, but its Archil user's name, which the session is part
    // of, may still be found later): a name a second connect could reuse would make two users of one name.
    // A reconnect continues its session's lineage (and its admin token); a connect with the token starts one.
    // Its life: the service holds it until expires_at; its Archil users expire a margin later, by Archil's own clock.
    const issued = this.now(), life = w.renews === false ? Math.min(this.sessionMs(), AGENT_SESSION_MS) : this.sessionMs(), tokenEnds = w.kind === "reader" && w.row.ends_at ? Date.parse(w.row.ends_at) : Infinity;
    // A re-key of a session an agent approved ends when that session would have (its Archil users a margin later).
    const until = w.until ?? Infinity;
    const expires = Math.min(issued + life - margin(life), tokenEnds, until);
    if (!this.h.sql.exec(`INSERT OR IGNORE INTO ac_session_names (token_id, session, key_hash, view_hash, admin_hash, lineage, issued_at, expires_at, label, folders, no_renew) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING session`,
      w.id, session, keys?.kh ?? null, keys?.vh ?? null, w.kind === "admin" ? w.adminHash ?? null : null, renews?.lineage ?? session, issued, expires, label,
      w.only ? JSON.stringify(w.only) : null, w.renews === false ? 1 : 0).toArray().length)
      throw new AccessError(409, "session-used", "That session name was used before.", "Run the command again: it picks a new one.");
    const nickname = nick.make(w.id, session);
    const ends = new Date(Math.min(issued + life, tokenEnds, until + margin(life))).toISOString();
    const got = new Map<number, any>();
    const abandon = () => { this.h.sql.exec(`UPDATE ac_creds SET dead = 1 WHERE token_id = ? AND session = ?`, w.id, session); void this.h.reconcile(); };
    this.connecting.add(`${w.id}|${session}`);
    // keyed: the machine's keys were recorded with the session, so it may keep them in place of the token.
    try {
      const r = await this.connectSession(w, session, route, type, nickname, ends, got, abandon, replaces.filter((x) => x !== renews?.session), renews?.session ?? null);
      return { ...r, keyed: !!keys, ...this.lifeOf(w, session) };
    }
    finally { this.connecting.delete(`${w.id}|${session}`); }
  }

  private async connectSession(w: Who & { adminHash?: string }, session: string, route: "s3" | "native", type: string, nickname: string, ends: string | null,
    got: Map<number, any>, abandon: () => void, replaces: string[], renewed: string | null) {
    try {
      for (const k of this.grantedKeys(w)) {
        let disk: string;
        try { disk = await this.h.folders.folderDisk(k); }
        catch (e) { if (this.folderGoing(k)) continue; throw e; }
        // The row first. If it is not justified now (revoked, removed, replaced meanwhile), nothing is created.
        const mode = this.mayWrite(w.id, k) ? "rw" : "ro";
        const id = (this.h.sql.exec<{ id: number }>(`INSERT INTO ac_creds (token_id, session, folder_key, disk, type, ident, created_at, nickname, admin_hash, mode)
          VALUES (?, ?, ?, ?, ?, '', ?, ?, ?, ?) RETURNING id`, w.id, session, k, disk, type, this.iso(), nickname, w.kind === "admin" ? w.adminHash ?? null : null, mode).toArray()[0]).id;
        if (this.justified(this.cred(id)!)) { this.h.sql.exec(`DELETE FROM ac_creds WHERE id = ?`, id); continue; }
        this.inflight.add(id);
        this.h.wake();                       // the pending row is a reason to wake; the alarm exists before the POST leaves
        let u: any;
        try {
          // readOnly follows the row's mode, which justified() checks: a write that is taken away ends this user.
          u = await this.archil("POST", `/api/disks/${disk}/users`, { type, nickname, readOnly: this.cred(id)!.mode !== "rw", expiresAt: ends });
        } catch (e) {
          // The create may or may not have happened: the row stays pending and the reconcile looks it up by name.
          this.trace(`connect row ${id} ${nickname}: POST failed (${(e as any).status})`);
          this.inflight.delete(id);
          if (this.folderGoing(k)) { void this.h.reconcile(); continue; }
          throw e;
        }
        this.inflight.delete(id);
        this.trace(`connect row ${id} ${nickname}: created`);
        this.h.sql.exec(`UPDATE ac_creds SET ident = ? WHERE id = ?`, String(u.identifier ?? u.s3AccessKeyId ?? ""), id);
        got.set(id, u);
      }
    } catch (e) {
      abandon();
      throw e;
    }
    // The commit. No await from here to the return: a mutation after this point finds these rows and the reconcile
    // deletes them; one that landed earlier is seen here and nothing is handed out.
    const refused = w.kind === "reader" ? this.refusal(this.token(w.id)) : this.adminCurrent(w.adminHash ?? null) ? null
      : new AccessError(401, "unknown", "This token is not recognised.", `${NEXT.unknown} If this was the admin token, it has been replaced: copy the new command from the admin page.`);
    const mine = this.h.sql.exec(`SELECT * FROM ac_creds WHERE token_id = ? AND session = ?`, w.id, session).toArray() as unknown as CredRow[];
    const kept = mine.filter((c) => c.ident && got.has(c.id) && !this.justified(c));
    if (refused) { abandon(); throw refused; }
    // A reconnect whose key's session ended meanwhile (the admin's End, a revoke of the lineage by a stale key): the
    // key no longer speaks for anything, so nothing is handed out.
    if (renewed && this.sessionClosed(w.id, renewed)) {
      abandon();
      // Replaced or renewed meanwhile by another request with this machine's keys or token (an earlier run's
      // request still on its way, or a copy's): not final here. The next attempt presents the newer keys and
      // either goes on or finds the copy (key-stale).
      const r = (this.h.sql.exec(`SELECT end_reason FROM ac_session_names WHERE token_id = ? AND session = ?`, w.id, renewed).toArray()[0] as { end_reason: string | null } | undefined)?.end_reason;
      if (r === "replaced" || r === "renewed") throw new AccessError(409, "renew-raced", "Another request from this machine changed its access meanwhile.", "Run `sudo drive2disk reconnect` again.");
      throw new AccessError(403, "session-ended", "This machine's access was ended while it was being renewed.", "Ask the admin for a new command.");
    }
    // Ended while it connected (the admin's End, or a release): say so, not "no folders".
    const why = this.h.sql.exec(`SELECT end_reason FROM ac_session_names WHERE token_id = ? AND session = ? AND ended = 1`, w.id, session).toArray()[0] as { end_reason: string | null } | undefined;
    // Its life ran out before it was handed out (a connect slower than a test deploy's short life): never held, so
    // try again with a new name, and a new life.
    if (!why && this.sessionExpired(w.id, session)) { abandon(); throw new AccessError(409, "renew-raced", "This session's life ran out while it was connecting.", "Run the command again."); }
    if (why) { abandon(); throw new AccessError(409, "session-ended", why.end_reason === "admin" ? "The admin ended this machine's access while it was connecting." : "This session was ended while it was connecting.", "Run the command again if you should still have access; if the admin ended it, ask them first."); }
    if (!kept.length) { abandon(); throw new AccessError(403, "no-folders", "This token has no folders (they were removed).", "Ask the admin to create a token with the folders you need."); }
    // An enrolment code is spent here, by the one connect that is handed out (another connect with the same code that
    // got this far first spent it: this one hands out nothing). Expired meanwhile: nothing either.
    if (w.kind === "reader" && w.enrol) {
      const at = this.now();
      if (!this.h.sql.exec(`UPDATE ac_enrol SET used_session = ?, used_at = ? WHERE hash = ? AND used_session IS NULL AND expires_at > ? RETURNING hash`, session, at, w.enrol, at).toArray().length) {
        abandon();
        throw this.enrolRefusal(this.enrolRow(w.enrol))!;
      }
    }
    let changed = kept.length !== mine.length;
    for (const c of mine) if (!kept.includes(c)) this.h.sql.exec(`UPDATE ac_creds SET dead = 1 WHERE id = ?`, c.id);
    // Hand out: this session is now the newest. Sessions past the limit end here, once and for good (only handed-out
    // sessions count, so a connect still in progress, or one that fails, never ends anyone).
    const order = (this.h.sql.exec<{ g: number }>(`SELECT coalesce(max(given), 0) + 1 AS g FROM ac_creds`).one()).g;
    for (const c of kept) this.h.sql.exec(`UPDATE ac_creds SET given = ? WHERE id = ?`, order, c.id);
    this.h.sql.exec(`UPDATE ac_session_names SET given_at = ? WHERE token_id = ? AND session = ?`, this.now(), w.id, session);
    // The session the reconnect's key belonged to is renewed by this one, in the same commit: its key is dead now.
    const renewedEnd = renewed ? this.endSessions(w.id, [renewed], "renewed") : null;
    if (renewedEnd?.changed) changed = true;
    // Replaced: the machine's earlier sessions, as machines: every live session of their lineages (a copy that renewed
    // one of them since included), never the one handed out now.
    const ended = this.endSessions(w.id, this.lineagesOf(w.id, replaces.filter((s) => s !== session), session), "replaced");
    if (ended.changed) changed = true;
    ended.names = [...new Set([...replaces.filter((s) => s !== session), ...ended.names])];
    if (renewed) ended.names.push(renewed);
    if (this.endSessions(w.id, this.sessionsOf(w.id).filter((x) => !this.sessionExpired(w.id, x)).slice(this.h.sessionsPerToken ?? SESSIONS_PER_TOKEN), "limit").changed) changed = true;
    if (changed) void this.h.reconcile();
    this.touch(w);
    const rows = new Map(this.h.folders.rows().map((r) => [r.key, r]));
    return {
      kind: w.kind, name: w.name, token_id: w.id, access: w.kind === "admin" ? "admin" : w.row.owner ? (w.row.parent ? "env" : "grant") : "token", route, region: this.h.env.ARCHIL_REGION || "aws-us-east-1", session, ends_at: w.kind === "reader" ? w.row.ends_at : null,
      // Which of the replaced sessions hold nothing now: the machine forgets only these.
      ended: ended.names,
      folders: kept.map((c) => {
        const u = got.get(c.id), r = rows.get(c.folder_key)!;
        return { title: r.title, key: c.folder_key, disk: c.disk, ready: !!r.mirrored_at, kind: r.kind ?? "drive", writable: c.mode === "rw",
          ...(route === "s3" ? { s3: { endpoint: s3BaseFor(this.h.controlBase), accessKeyId: u.s3AccessKeyId, secretAccessKey: u.s3SecretKey } } : { mountToken: u.token }) };
      }),
    };
  }

  /** A machine gives back sessions it will not use (a run that failed after its connect, or sessions of the token it
   *  used before). Ended at once, like replaces; the answer lists those that hold nothing now. Only this token's. */
  async release(req: Request) {
    const kw = this.keyed(req) ? await this.byKey(req, false, true) : null;
    const w = kw ?? await this.who(req, true);
    const body = await req.json().catch(() => ({})) as { sessions?: unknown };
    let sessions = sessionList(body.sessions);
    if (kw) {
      // By key: the key's own session, and of the names listed, those of its lineage or not yet seen (a connect of
      // this machine's still on its way: ended before it arrives). Never another session of the token.
      const lin = kw.lineage;
      sessions = [kw.session, ...sessions.filter((s) => {
        const n = this.h.sql.exec(`SELECT lineage, session FROM ac_session_names WHERE token_id = ? AND session = ?`, w.id, s).toArray()[0] as { lineage: string | null; session: string } | undefined;
        return !n || (n.lineage ?? n.session) === lin;
      })];
    }
    const ended = this.endSessions(w.id, sessions, "released");
    if (ended.changed) void this.h.reconcile();
    return { ended: ended.names };
  }

  /** The admin ends one machine's session of a token (or of the admin token): like a replace, for good, and the
   *  reconcile deletes its Archil users before this answers (retried by alarm if Archil fails). The token and its
   *  other machines are untouched. */
  async endSession(tokenId: string, session: string, reason: "admin" | "owner" = "admin") {
    if (!this.h.sql.exec(`SELECT 1 FROM ac_session_names WHERE token_id = ? AND session = ?`, tokenId, session).toArray().length)
      throw new AccessError(404, "no-session", "No such session.", "Reload the page.");
    // A machine is a lineage: the name the page showed may have been renewed since (by the machine, or a copy of
    // its key), so every session of it ends, the newest included.
    const names = this.lineagesOf(tokenId, [session], null);
    this.endSessions(tokenId, names, reason);
    const t0 = Date.now();
    await this.h.reconcile();
    let left = 0;
    for (const s of names) left += this.h.sql.exec<{ n: number }>(`SELECT count(*) AS n FROM ac_creds WHERE token_id = ? AND session = ?`, tokenId, s).one().n;
    return { ended: true, sessions: names.length, credentialsLeft: left, ms: Date.now() - t0 };
  }

  /** The machines of a token, newest first, for the admin page: every session a key could still renew (handed out,
   *  not ended, inside its window), so everything renewable can be Ended. One whose life ran out holds nothing until it
   *  renews (expired, with renew_until). */
  private machines(tokenId: string) {
    const titles = new Map(this.h.folders.rows().map((r) => [r.key, r.title]));
    const now = this.now();
    const ss = (this.h.sql.exec(`SELECT session, admin_hash FROM ac_session_names WHERE token_id = ? AND ended = 0 AND given_at IS NOT NULL AND coalesce(issued_at, ?) + ? > ?
      AND (no_renew = 0 OR expires_at > ?) ORDER BY given_at DESC`, tokenId, now, RENEW_WINDOW_MS, now, now).toArray() as { session: string; admin_hash: string | null }[])
      .filter((n) => tokenId !== "admin" || this.adminCurrent(n.admin_hash)).map((n) => n.session);
    return ss.map((s) => {
      const may = this.sessionStatus(tokenId, s);
      const r = this.h.sql.exec(`SELECT min(created_at) AS issued, max(type) AS type FROM ac_creds WHERE token_id = ? AND session = ? AND dead = 0`, tokenId, s).toArray()[0] as any;
      const n = this.h.sql.exec(`SELECT seen_at, label, key_hash FROM ac_session_names WHERE token_id = ? AND session = ?`, tokenId, s).toArray()[0] as any;
      const life = this.h.sql.exec(`SELECT issued_at, expires_at, no_renew FROM ac_session_names WHERE token_id = ? AND session = ?`, tokenId, s).toArray()[0] as { issued_at: number | null; expires_at: number | null; no_renew: number };
      return { session: s, label: n?.label || null, keyed: !!n?.key_hash, route: r?.type === "s3" ? "s3" : "native", issued_at: r?.issued ?? (life.issued_at ? new Date(life.issued_at).toISOString() : null), seen_at: n?.seen_at ?? null,
        expired: this.sessionExpired(tokenId, s), expires_at: life.expires_at ? new Date(life.expires_at).toISOString() : null,
        renew_until: life.issued_at && !life.no_renew ? new Date(life.issued_at + RENEW_WINDOW_MS).toISOString() : null, renews: !life.no_renew,
        folders: [...may.keys()].map((k) => titles.get(k) ?? k), writable: [...may].filter(([, w]) => w).map(([k]) => titles.get(k) ?? k) };
    });
  }

  /** The un-ended sessions of the lineages these names belong to (the names themselves included, also names not seen
   *  yet), never `except`. */
  private lineagesOf(tokenId: string, names: string[], except: string | null): string[] {
    const out = new Set<string>();
    for (const x of names) {
      if (x !== except) out.add(x);
      const l = (this.h.sql.exec(`SELECT coalesce(lineage, session) AS l FROM ac_session_names WHERE token_id = ? AND session = ?`, tokenId, x).toArray()[0] as { l: string } | undefined)?.l;
      if (!l) continue;
      for (const r of this.h.sql.exec(`SELECT session FROM ac_session_names WHERE token_id = ? AND coalesce(lineage, session) = ? AND ended = 0`, tokenId, l).toArray() as { session: string }[])
        if (r.session !== except) out.add(r.session);
    }
    return [...out];
  }

  /** End these sessions of this token, for good: the name is marked ended (recorded now if no connect with it has
   *  arrived yet, so one that arrives later is refused), and every credential of it, now or made later by a connect
   *  still running, is unjustified. Synchronous. Returns the names (all now ended) and whether any row changed. */
  private endSessions(tokenId: string, names: string[], reason: EndReason): { names: string[]; changed: boolean } {
    let changed = false;
    for (const s of names) {
      // The first reason stays: a name ended once is not ended again for another reason.
      this.h.sql.exec(`INSERT INTO ac_session_names (token_id, session, ended, end_reason) VALUES (?, ?, 1, ?)
        ON CONFLICT (token_id, session) DO UPDATE SET end_reason = CASE WHEN ended = 0 THEN excluded.end_reason ELSE end_reason END, ended = 1`, tokenId, s, reason);
      if (this.h.sql.exec(`UPDATE ac_creds SET dead = 1 WHERE token_id = ? AND session = ? AND dead = 0 RETURNING id`, tokenId, s).toArray().length) changed = true;
    }
    return { names, changed };
  }

  /** Ended, or its life ran out: it holds nothing. */
  private sessionEnded(tokenId: string, session: string): boolean {
    return this.sessionClosed(tokenId, session) || this.sessionExpired(tokenId, session);
  }
  /** Ended for good (replaced, released, the limit, the admin, renewed, a stale key). */
  private sessionClosed(tokenId: string, session: string): boolean {
    return this.h.sql.exec(`SELECT 1 FROM ac_session_names WHERE token_id = ? AND session = ? AND ended = 1`, tokenId, session).toArray().length > 0;
  }
  private sessionExpired(tokenId: string, session: string): boolean {
    return this.h.sql.exec(`SELECT 1 FROM ac_session_names WHERE token_id = ? AND session = ? AND expires_at IS NOT NULL AND expires_at <= ?`, tokenId, session, this.now()).toArray().length > 0;
  }
  /** A session's life as the machine is told it: when the service stops holding it, and until when its key may renew
   *  it (RENEW_WINDOW_MS after it was named, never past the token's end). */
  private lifeOf(w: Who, session: string): { expires_at?: string; expires_in_s?: number; renew_until?: string; renews?: boolean } {
    const n = this.h.sql.exec(`SELECT issued_at, expires_at, no_renew FROM ac_session_names WHERE token_id = ? AND session = ?`, w.id, session).toArray()[0] as { issued_at: number | null; expires_at: number | null; no_renew: number } | undefined;
    if (!n || n.expires_at === null) return {};
    const tokenEnds = w.kind === "reader" && w.row.ends_at ? Date.parse(w.row.ends_at) : Infinity;
    return { expires_at: new Date(n.expires_at).toISOString(), expires_in_s: Math.max(0, Math.floor((n.expires_at - this.now()) / 1000)),
      ...(n.no_renew ? { renews: false } : { renews: true, renew_until: new Date(Math.min((n.issued_at ?? n.expires_at) + RENEW_WINDOW_MS, tokenEnds)).toISOString() }) };
  }

  private cred(id: number) { return this.h.sql.exec(`SELECT * FROM ac_creds WHERE id = ?`, id).toArray()[0] as unknown as CredRow | undefined; }
  private folderGoing(key: string) { const r = this.h.folders.row(key); return !r || !!r.removing; }
  private sessionsOf(tokenId: string): string[] {
    return this.h.sql.exec<{ session: string }>(`SELECT session, max(given) AS m FROM ac_creds WHERE token_id = ? AND dead = 0 AND given > 0 GROUP BY session ORDER BY m DESC`, tokenId).toArray().map((r) => r.session);
  }

  private touch(w: Who) {
    if (w.kind === "reader") this.h.sql.exec(`UPDATE ac_tokens SET last_used_at = ? WHERE id = ?`, this.iso(), w.id);
    else this.setKv("ac:adminUsed", this.iso());
  }

  // ------------------------------------------------------------------ the reconcile pass (the only deleter)

  /** Delete at Archil every credential the rows no longer justify (ended sessions included), then its
   *  row. A credential still being created is left to its connect, unless that connect is gone: then it is looked
   *  up by its nickname. Resolves true when something is left (a delete failed). */
  async reconcileCreds(): Promise<boolean> {
    const now = this.now();
    const all = this.h.sql.exec(`SELECT * FROM ac_creds`).toArray() as unknown as CredRow[];
    const targets = all.filter((c) => !this.inflight.has(c.id) && (c.ident === "" || this.justified(c) !== null));
    const res = await Promise.allSettled(targets.map(async (c) => {
      if (c.ident === "") {
        // Its connect is gone (failed, or this object restarted): find what Archil made under the nickname, if anything.
        const young = now - Date.parse(c.created_at) < PENDING_MS;
        if (young && this.justified(c) === null) { this.trace(`row ${c.id} ${c.nickname} pending, young, justified: wait`); return "wait"; }
        const all = await this.diskUsers(c.disk);
        const found = all.filter((u) => u.nickname === c.nickname);
        this.trace(`row ${c.id} ${c.nickname} pending young=${young} why=${this.justified(c)} listed=${all.length} found=${found.length}`);
        for (const u of found) { await this.deleteUser(c.disk, u.type, u.identifier); this.trace(`row ${c.id} deleted user type=${u.type}`); }
        // Archil's user list can lag a create by a few hundred ms (measured): "not listed" proves nothing while the
        // row is young, so it is kept and looked up again; only an old row that is still not listed is dropped.
        if (!found.length && young) return "wait";
      } else {
        await this.deleteUser(c.disk, c.type, c.ident);
      }
      this.trace(`row ${c.id} ${c.nickname} dropped`);
      this.h.sql.exec(`DELETE FROM ac_creds WHERE id = ?`, c.id);
      return "done";
    }));
    // Tokens a disconnect removed go once nothing of theirs is left.
    this.h.sql.exec(`DELETE FROM ac_tokens WHERE purge = 1 AND id NOT IN (SELECT token_id FROM ac_creds)`);
    return res.some((r) => r.status === "rejected" || r.value === "wait") || this.inflight.size > 0;
  }

  private async deleteUser(disk: string, type: string, ident: string) {
    try { await this.archil("DELETE", `/api/disks/${disk}/users/${type}?identifier=${encodeURIComponent(ident)}`); this.trace(`DELETE ${type} 200`); }
    catch (e) { this.trace(`DELETE ${type} failed ${(e as any).status}`); if (![404, 410].includes((e as any).status)) throw e; }
  }
  private async diskUsers(disk: string): Promise<{ type: string; nickname: string; identifier: string }[]> {
    try { return ((await this.archil("GET", `/api/disks/${disk}`))?.authorizedUsers ?? []) as any[]; }
    catch (e) { if ((e as any).status === 404) return []; throw e; }
  }

  /** The backstop, at most hourly: Archil's own user list of every folder disk against the ledger. A user with one
   *  of our nicknames and no row is deleted (it can only come from a bug or a lost answer). */
  async audit(force = false): Promise<{ deleted: number; disks: number } | null> {
    const last = this.kv<number>("ac:auditAt") ?? 0;
    if (!force && this.now() - last < AUDIT_MS) return null;
    this.setKv("ac:auditAt", this.now());
    let deleted = 0;
    for (const f of this.h.folders.rows().filter((r) => r.disk_id && !r.removing)) {
      const users = await this.diskUsers(f.disk_id!);
      const rows = this.h.sql.exec(`SELECT ident, nickname FROM ac_creds WHERE disk = ?`, f.disk_id).toArray() as unknown as CredRow[];
      for (const u of users) {
        // Archil's own default user of a disk drive2disk made: a standing read-write token nobody should hold.
        if (u.type === "token" && f.disk_name && u.nickname === `${f.disk_name}-default` && u.identifier) {
          this.trace(`audit: ${u.nickname} is Archil's default user; deleting`);
          await this.deleteUser(f.disk_id!, u.type, u.identifier).then(() => deleted++, () => {});
          continue;
        }
        if (!nick.parse(u.nickname ?? "")) continue;
        if (rows.some((c) => c.ident === u.identifier || (c.ident === "" && c.nickname === u.nickname))) continue;
        this.trace(`audit: ${u.nickname} has no row; deleting`);
        await this.deleteUser(f.disk_id!, u.type, u.identifier).then(() => deleted++, () => {});
      }
    }
    const disks = await this.h.folders.auditDisks().catch(() => 0);
    return { deleted, disks };
  }

  /** Folders.remove: the folder is going; no token lists it from now on (a re-added folder starts with no readers). */
  folderRemoving(key: string) {
    for (const t of this.h.sql.exec(`SELECT * FROM ac_tokens`).toArray() as unknown as TokenRow[]) {
      const f = JSON.parse(t.folders) as string[], wr = JSON.parse(t.write || "[]") as string[];
      if (f.includes(key) || wr.includes(key)) this.h.sql.exec(`UPDATE ac_tokens SET folders = ?, write = ? WHERE id = ?`,
        JSON.stringify(f.filter((k) => k !== key)), JSON.stringify(wr.filter((k) => k !== key)), t.id);
    }
  }

  // ------------------------------------------------------------------ admin

  state() {
    const titles = new Map(this.h.folders.rows().map((r) => [r.key, r.title]));
    const counts = new Map<string, number>();
    const tokens = this.tokens().map((t) => {
      const st = this.refusal(t, true)?.code === "revoked" ? "revoked" : this.status(t);   // an environment token of a revoked grant too
      const folders = (JSON.parse(t.folders) as string[]).filter((k) => titles.has(k));
      if (st === "active") for (const k of folders) counts.set(k, (counts.get(k) ?? 0) + 1);
      const wr = new Set(JSON.parse(t.write || "[]") as string[]);
      return { id: t.id, name: t.name, folders: folders.map((k) => ({ key: k, title: titles.get(k), write: wr.has(k) })), created_at: t.created_at,
        last_used_at: t.last_used_at, ends_at: t.ends_at, revoked_at: t.revoked_at, status: st, sessions: st === "active" ? this.machines(t.id) : [], owner: t.owner ?? null, parent: t.parent ?? null, created_by: (t as TokenRow & { created_by?: string | null }).created_by ?? null };
    });
    const folders = this.h.folders.view().map((f) => ({ ...f, readers: counts.get(f.key) ?? 0 }));
    return { connected: this.h.googleConnected(), base: this.h.env.PUBLIC_BASE, folders, tokens, adminSessions: this.machines("admin") };
  }

  /** A reader token, or (owner: an email) a grant by identity: the same row, whose hash is of a value nobody is given;
   *  it is used only through enrolment codes its owner mints after signing in (mintEnrol). */
  async createToken(body: { name?: string; folders?: string[]; write?: string[]; ends?: string | null; owner?: string }, adminHash?: string, by: string | null = null) {
    const owner = body.owner === undefined ? null : String(body.owner).trim().toLowerCase();
    if (owner !== null && !EMAIL_RE.test(owner)) throw new AccessError(400, "owner", "That email address could not be read.", "Type the email address the person signs in with.");
    const name = String(body.name ?? "").trim().slice(0, 80) || (owner ?? "");
    if (!name) throw new AccessError(400, "name", "Give the token a name.", "Type a name that says who or what will use it.");
    const token = randomToken("dsr_"), hash = await sha256(token);
    // From here to the insert, no await: a folder removed meanwhile is not granted (its key would come back to
    // this token if the folder were added again, since keys are derived from the Drive folder).
    const live = new Set(this.h.folders.rows().filter((r) => !r.removing).map((r) => r.key));
    const folders = [...new Set((body.folders ?? []).map(String))].filter((k) => live.has(k));
    if (!folders.length) throw new AccessError(400, "folders", "Tick at least one folder.", "Tick the folders this token may read.");
    const spaces = new Set(this.h.folders.rows().filter((r) => !r.removing && r.kind === "space").map((r) => r.key));
    const asked = [...new Set((body.write ?? []).map(String))];
    if (asked.some((k) => live.has(k) && !spaces.has(k))) throw new AccessError(400, "write", "Drive folders are read-only.", "Only shared spaces can be given with write access.");
    const write = asked.filter((k) => spaces.has(k) && folders.includes(k));
    let ends: string | null = null;
    if (body.ends) {
      const t = Date.parse(String(body.ends));
      if (!Number.isFinite(t)) throw new AccessError(400, "ends", "That end date could not be read.", "Pick a date and time, or leave it empty.");
      if (t <= this.now()) throw new AccessError(400, "ends", "The end date is in the past.", "Pick a later date and time, or leave it empty.");
      ends = new Date(t).toISOString();
    }
    const id = tokenId();
    if (adminHash !== undefined && !this.adminCurrent(adminHash)) throw new AccessError(401, "not-admin", "The admin token was replaced while this was being created.", "Open the admin page with the new admin token and create the token again.");
    this.h.sql.exec(`INSERT INTO ac_tokens (id, name, hash, folders, write, created_at, ends_at, owner, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      id, name, hash, JSON.stringify(folders), JSON.stringify(write), this.iso(), ends, owner, by);
    // A grant's value is dropped here: nobody holds it, so it opens nothing.
    return owner ? { id, name, owner } : { id, name, token, command: this.command(token) };
  }

  /** The grants an email owns that may be used now, newest first. */
  grantsOf(email: string): TokenRow[] {
    return (this.h.sql.exec(`SELECT * FROM ac_tokens WHERE owner = ? AND parent IS NULL AND purge = 0 ORDER BY created_at DESC`, email.trim().toLowerCase()).toArray() as unknown as TokenRow[])
      .filter((t) => !this.refusal(t));
  }

  /** The owner's environment tokens of their active grants (revoked ones are shown until purged), newest first. */
  envTokensOf(email: string) {
    const live = new Set(this.grantsOf(email).map((g) => g.id));
    return (this.h.sql.exec(`SELECT * FROM ac_tokens WHERE owner = ? AND parent IS NOT NULL AND purge = 0 ORDER BY created_at DESC`, email.trim().toLowerCase()).toArray() as unknown as TokenRow[])
      .filter((t) => live.has(t.parent!))
      .map((t) => ({ id: t.id, name: t.name, grant: t.parent, created_at: t.created_at, last_used_at: t.last_used_at, status: this.refusal(t) ? (t.revoked_at ? "revoked" : "ended") : "active",
        machines: this.refusal(t) ? [] : this.machines(t.id) }));
  }

  /** A new environment token from one of the signed-in owner's grants: the value is returned once, never stored. */
  async createEnvToken(email: string, grant: string | undefined, label: string) {
    const token = randomToken("dsr_"), hash = await sha256(token);
    const gs = this.grantsOf(email);
    const g = grant ? gs.find((t) => t.id === grant) : gs.length === 1 ? gs[0] : undefined;
    if (!g) throw new AccessError(gs.length ? 409 : 403, gs.length ? "choose-grant" : "no-grant", gs.length ? "Choose which set of folders this token is for." : "No folders are shared with this account.",
      gs.length ? `One of: ${gs.map((t) => `${t.id} (${t.name})`).join(", ")}.` : "Ask the admin to share folders with the email address you signed in with.");
    const name = `${g.name} · ${String(label ?? "").replace(/[\u0000-\u001f]/g, "").trim().slice(0, 60) || "environment"}`;
    const id = tokenId();
    this.h.sql.exec(`INSERT INTO ac_tokens (id, name, hash, folders, write, created_at, ends_at, owner, parent) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      id, name, hash, g.folders, g.write, this.iso(), g.ends_at, g.owner, g.id);
    return { id, name, token };
  }

  private ownEnvToken(email: string, id: string): TokenRow {
    const t = this.token(id);
    if (!t || t.purge || !t.parent || t.owner !== email.trim().toLowerCase()) throw new AccessError(404, "no-token", "No such environment token of yours.", "Reload the page.");
    return t;
  }

  /** A new value for an environment token: the old value stops at once; machines it connected keep their sessions
   *  (they renew by their own keys) until those run out or are ended. */
  async refreshEnvToken(email: string, id: string) {
    const token = randomToken("dsr_"), hash = await sha256(token);
    const t = this.ownEnvToken(email, id);
    const no = this.refusal(t);
    if (no) throw no;
    this.h.sql.exec(`UPDATE ac_tokens SET hash = ? WHERE id = ?`, hash, t.id);
    return { id: t.id, name: t.name, token };
  }

  async revokeEnvToken(email: string, id: string) {
    this.ownEnvToken(email, id);
    return this.revoke(id);
  }

  /** What a signed-in person has: each active grant with its folders, its end and its machines. */
  mine(email: string) {
    const titles = new Map(this.h.folders.rows().filter((r) => !r.removing).map((r) => [r.key, r]));
    return this.grantsOf(email).map((t) => {
      const wr = new Set(JSON.parse(t.write || "[]") as string[]);
      return { id: t.id, name: t.name, ends_at: t.ends_at, shared_by: (t as TokenRow & { created_by?: string | null }).created_by ?? null,
        folders: (JSON.parse(t.folders) as string[]).filter((k) => titles.has(k)).map((k) => ({ key: k, title: titles.get(k)!.title, kind: titles.get(k)!.kind, write: wr.has(k) })),
        machines: this.machines(t.id) };
    });
  }

  /** A one-time code for one of the signed-in owner's grants (grant: its id; may be left out when there is one),
   *  and the command that connects a machine with it. Synchronous from the lookup to the insert. */
  async mintEnrol(email: string, grant?: string) {
    const code = randomToken("dse_"), hash = await sha256(code);
    const gs = this.grantsOf(email);
    if (!gs.length) throw new AccessError(403, "no-grant", "No folders are shared with this account.", "Ask the admin to share folders with the email address you signed in with.");
    const g = grant ? gs.find((t) => t.id === grant) : gs.length === 1 ? gs[0] : undefined;
    if (!g) throw new AccessError(grant ? 404 : 409, grant ? "no-grant" : "choose-grant", grant ? "That grant is not yours, or is no longer active." : "More than one set of folders is shared with this account.",
      `Choose one of: ${gs.map((t) => `${t.id} (${t.name})`).join(", ")}.`);
    const now = this.now(), expires = now + ENROL_MS;
    // Codes nobody used are kept a day past their end (a late run is told "expired", not "not recognised"), then go.
    this.h.sql.exec(`DELETE FROM ac_enrol WHERE used_session IS NULL AND expires_at < ?`, now - 24 * 3600_000);
    this.h.sql.exec(`INSERT INTO ac_enrol (hash, token_id, created_at, expires_at) VALUES (?, ?, ?, ?)`, hash, g.id, now, expires);
    return { grant: { id: g.id, name: g.name }, code, command: this.command(code), expires_at: new Date(expires).toISOString() };
  }

  /** A machine asks to be paired: the hash of the secret it made (the secret itself it presents only later, to this
   *  service, to collect what was approved; it is never shown to whoever approves) and its host name. Anyone may ask;
   *  nothing is granted until the owner of a grant approves the ID it gets back. from: the network address asking. */
  pairStart(body: { hash?: unknown; label?: unknown }, from = "", where: { country?: unknown; network?: unknown } = {}) {
    const hash = typeof body.hash === "string" ? body.hash : "";
    if (!KEY_HASH_RE.test(hash)) throw new AccessError(400, "pair", "The pairing request could not be read.", "Run the command again.");
    const label = typeof body.label === "string" ? body.label.replace(/[^A-Za-z0-9._-]/g, "").slice(0, 40) : "";
    const now = this.now();
    // Pairings nobody approved are kept a day past their end (a late run is told "expired"), at most
    // EXPIRED_PAIRS_KEPT of them, then go. A waiting pairing is never pushed out by a new one (anyone may ask): one
    // source may have PAIRS_PER_SOURCE waiting at once, its network PAIRS_PER_NETWORK, and all together PENDING_PAIRS; past that, asking is refused.
    this.h.sql.exec(`DELETE FROM ac_pair WHERE approved_at IS NULL AND expires_at < ?`, now - 24 * 3600_000);
    this.h.sql.exec(`DELETE FROM ac_pair WHERE hash IN (SELECT hash FROM ac_pair WHERE approved_at IS NULL AND expires_at <= ? ORDER BY expires_at DESC LIMIT -1 OFFSET ?)`, now, EXPIRED_PAIRS_KEPT);
    const { src, net } = sourceOf(from);
    const waiting = (q: string, ...a: unknown[]) => (this.h.sql.exec(`SELECT COUNT(*) AS n FROM ac_pair WHERE approved_at IS NULL AND expires_at > ?` + q, now, ...a).one() as { n: number }).n;
    if (waiting(` AND src = ?`, src) >= PAIRS_PER_SOURCE)
      throw new AccessError(429, "pair-busy", `${PAIRS_PER_SOURCE} machines on this network are already waiting to be paired.`, `Approve the pairing IDs they showed, or wait ${PAIR_MS / 60_000} minutes for them to expire, then run the command again.`);
    if (waiting(` AND net = ?`, net) >= PAIRS_PER_NETWORK)
      throw new AccessError(429, "pair-busy", `${PAIRS_PER_NETWORK} machines on this network are already waiting to be paired.`, `Approve the pairing IDs they showed, or wait ${PAIR_MS / 60_000} minutes for them to expire, then run the command again.`);
    if (waiting("") >= PENDING_PAIRS)
      throw new AccessError(503, "pair-busy", "Too many machines are waiting to be paired right now.", "Run the command again in a few minutes.");
    if (this.pairRow(hash) || this.enrolRow(hash) || this.h.sql.exec(`SELECT 1 FROM ac_tokens WHERE hash = ?`, hash).toArray().length)
      throw new AccessError(409, "pair-used", "That pairing secret was used before.", "Run the command again: it makes a new one.");
    for (let i = 0; i < 5; i++) {
      const id = pairId();
      if (this.h.sql.exec(`INSERT OR IGNORE INTO ac_pair (hash, pair_id, label, created_at, expires_at, src, net, country, network) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING hash`, hash, id, label, now, now + PAIR_MS, src, net,
        String(where.country ?? "").replace(/[^A-Z]/g, "").slice(0, 2), String(where.network ?? "").replace(/[^\p{L}\p{N} .,&()'-]/gu, "").slice(0, 80)).toArray().length)
        return { pairing: id, expires_at: new Date(now + PAIR_MS).toISOString(), expires_in_s: PAIR_MS / 1000 };
    }
    throw new AccessError(503, "pair", "No free pairing ID was found.", "Run the command again.");
  }

  /** The signed-in owner approves a pairing ID for one of their grants (grant: its id; may be left out when there is
   *  one), optionally for some of its folders (keys or titles), in their browser at /me (agents cannot approve: an
   *  agent can be told which ID to approve by text it reads). keep true: the machine can renew until it is ended (by itself unless a writable space is mounted)
   *  (or goes RENEW_WINDOW_MS without renewing); otherwise one session of at most AGENT_SESSION_MS, never renewed by
   *  key. Synchronous from the lookups to the writes. */
  approvePair(email: string, pairing: unknown, opts: { grant?: string; folders?: unknown; keep?: boolean } = {}) {
    const via = "browser";
    const id = normPairId(pairing);
    if (!id) throw new AccessError(400, "pair-id", "That is not a pairing ID (it looks like K7QX-2M4P).", "Copy the pairing ID the machine printed.");
    const gs = this.grantsOf(email);
    if (!gs.length) throw new AccessError(403, "no-grant", "No folders are shared with this account.", "Ask the admin to share folders with the email address you signed in with.");
    const g = opts.grant ? gs.find((t) => t.id === opts.grant) : gs.length === 1 ? gs[0] : undefined;
    if (!g) throw new AccessError(opts.grant ? 404 : 409, opts.grant ? "no-grant" : "choose-grant", opts.grant ? "That grant is not yours, or is no longer active." : "More than one set of folders is shared with this account.",
      `Choose one of: ${gs.map((t) => `${t.id} (${t.name})`).join(", ")}.`);
    const rows = new Map(this.h.folders.rows().filter((r) => !r.removing).map((r) => [r.key, r]));
    const mine = (JSON.parse(g.folders) as string[]).filter((k) => rows.has(k));
    let only: string[] | null = null;
    // A list, or (some MCP clients send an argument their tool list did not declare as text) a JSON list or "a, b".
    let asked: unknown[] | null = Array.isArray(opts.folders) ? opts.folders : null;
    if (typeof opts.folders === "string" && opts.folders.trim()) {
      try { const v = JSON.parse(opts.folders); asked = Array.isArray(v) ? v : [String(v)]; } catch { asked = opts.folders.split(","); }
    }
    if (asked && asked.length) {
      const want = asked.map((x) => String(x).trim().toLowerCase()).filter(Boolean);
      const pick = mine.filter((k) => want.includes(k.toLowerCase()) || want.includes(rows.get(k)!.title.trim().toLowerCase()));
      const missing = want.filter((x) => !mine.some((k) => k.toLowerCase() === x || rows.get(k)!.title.trim().toLowerCase() === x));
      if (missing.length || !pick.length) throw new AccessError(400, "folders", `Not among this grant's folders: ${missing.join(", ") || "(none chosen)"}.`, `Choose from: ${mine.map((k) => rows.get(k)!.title).join(", ")}.`);
      only = pick;          // as named, even if that is every folder now: one the admin adds later is not approved
    }
    if (!mine.length) throw new AccessError(403, "no-folders", "This grant has no folders (they were removed).", "Ask the admin to share the folders again.");
    const p = this.h.sql.exec(`SELECT * FROM ac_pair WHERE pair_id = ?`, id).toArray()[0] as unknown as PairRow | undefined;
    const now = this.now();
    if (!p) throw new AccessError(404, "pair-unknown", `No machine is waiting with pairing ID ${id}.`, "Check the ID the machine printed, or run the command there again for a new one.");
    if (p.approved_at !== null) throw new AccessError(409, "pair-approved", `Pairing ${id} was already approved.`, "Run the command again on the machine to finish connecting.");
    if (p.expires_at <= now) throw new AccessError(410, "pair-expired", `Pairing ${id} expired (pairings wait ${PAIR_MS / 60_000} minutes).`, "Run the command on the machine again for a new ID.");
    const renews = opts.keep === true;
    if (!this.h.sql.exec(`UPDATE ac_pair SET approved_at = ?, approved_by = ?, via = ? WHERE hash = ? AND approved_at IS NULL RETURNING hash`, now, email.trim().toLowerCase(), via, p.hash).toArray().length)
      throw new AccessError(409, "pair-approved", `Pairing ${id} was already approved.`, "Run the command again on the machine to finish connecting.");
    this.h.sql.exec(`INSERT INTO ac_enrol (hash, token_id, created_at, expires_at, folders, renews, via) VALUES (?, ?, ?, ?, ?, ?, ?)`,
      p.hash, g.id, now, now + ENROL_MS, only ? JSON.stringify(only) : null, renews ? 1 : 0, via);
    return { pairing: id, machine: p.label || null, asked_s_ago: Math.max(0, Math.round((now - p.created_at) / 1000)), grant: { id: g.id, name: g.name },
      folders: (only ?? mine).map((k) => rows.get(k)!.title), renews, session_hours: renews ? this.sessionMs() / 3600_000 : Math.min(this.sessionMs(), AGENT_SESSION_MS) / 3600_000,
      collect_by: new Date(now + ENROL_MS).toISOString() };
  }

  /** For the approval page (/me?pair=ID), to a signed-in person with a grant: what is waiting under this ID, and where
   *  the request came from as Cloudflare saw it (the label is the machine's own host name: whoever ran it chose it). */
  pairInfo(email: string, pairing: unknown) {
    const id = normPairId(pairing);
    if (!id) throw new AccessError(400, "pair-id", "That is not a pairing ID (it looks like K7QX-2M4P).", "Copy the pairing ID the machine printed.");
    if (!this.grantsOf(email).length) throw new AccessError(403, "no-grant", "No folders are shared with this account.", "Ask the admin to share folders with the email address you signed in with.");
    const p = this.h.sql.exec(`SELECT * FROM ac_pair WHERE pair_id = ?`, id).toArray()[0] as unknown as PairRow | undefined;
    const now = this.now();
    if (!p) throw new AccessError(404, "pair-unknown", `No machine is waiting with pairing ID ${id}.`, "Check the ID the machine printed, or run the command there again for a new one.");
    if (p.approved_at !== null) throw new AccessError(409, "pair-approved", `Pairing ${id} was already approved.`, "Run the command again on the machine to finish connecting.");
    if (p.expires_at <= now) throw new AccessError(410, "pair-expired", `Pairing ${id} expired (pairings wait ${PAIR_MS / 60_000} minutes).`, "Run the command on the machine again for a new ID.");
    return { pairing: id, machine: p.label || null, asked_s_ago: Math.max(0, Math.round((now - p.created_at) / 1000)), expires_in_s: Math.round((p.expires_at - now) / 1000),
      country: p.country || null, network: p.network || null };
  }

  /** A signed-in person ends one of their own machines (a session of one of their grants or environment tokens). */
  async endMyMachine(email: string, tokenId: string, session: string) {
    const e = email.trim().toLowerCase();
    const mine = this.grantsOf(email).some((t) => t.id === tokenId)
      || (this.h.sql.exec(`SELECT 1 FROM ac_tokens WHERE id = ? AND owner = ? AND parent IS NOT NULL`, tokenId, e).toArray().length > 0);
    if (!mine || !SESSION_RE.test(session)) throw new AccessError(404, "no-machine", "That machine is not one of yours.", "Reload the page.");
    return this.endSession(tokenId, session, "owner");
  }

  command(token: string) { return `curl -fsSL ${this.h.env.PUBLIC_BASE}/get | DRIVE2DISK_TOKEN='${token}' sh`; }

  /** The row changes at once; the reconcile then deletes the token's Archil users (retried by alarm if Archil fails). */
  async revoke(id: string) {
    const t = this.token(id);
    if (!t || t.purge) throw new AccessError(404, "no-token", "No such token.", "Reload the page.");
    if (!t.revoked_at) this.h.sql.exec(`UPDATE ac_tokens SET revoked_at = ? WHERE id = ?`, this.iso(), id);
    const t0 = Date.now();
    await this.h.reconcile();
    const left = this.h.sql.exec<{ n: number }>(`SELECT count(*) AS n FROM ac_creds WHERE token_id = ?`, id).one().n;
    return { revoked: true, credentialsLeft: left, ms: Date.now() - t0 };
  }

  async addFolder(link: string) {
    if (!this.h.googleConnected()) return { consent: await this.h.consentLink(link) };
    const r = await this.h.folders.add(link);
    return { key: r.key, existed: r.existed };
  }

  /** Remove a folder's copy, or delete a shared space. A space's files exist nowhere else, so its exact name must be
   *  typed (confirm) for it to go. */
  removeFolder(key: string, confirm?: string) {
    const f = this.h.folders.row(key);
    if (!f) throw new AccessError(404, "no-folder", "No such folder.", "Reload the page.");
    if (f.kind === "space" && confirm !== f.title) throw new AccessError(400, "confirm", "Type the space's name to delete it.", "Its files are deleted for good and cannot be got back; type the name exactly to go ahead.");
    this.h.folders.remove(key, confirm);
    return { removing: key };
  }

  /** A shared space: an empty disk that tokens can be given read-write. Needs no Google. */
  async addSpace(name: string) {
    try { return await this.h.folders.addSpace(name); }
    catch (e) { throw new AccessError(400, "space", (e as Error).message, "Pick a name and try again."); }
  }

  /** Every folder and token goes, and the Google grant: rows first, in one synchronous block (from its end Google
   *  counts as not connected, so no folder can be added meanwhile, and nothing can be handed out), then the
   *  reconciles revoke the grant and delete disks, stores and Archil users, retrying until done. */
  async disconnect() {
    this.setKv("ac:disconnecting", this.iso());
    this.setKv("ac:grantEpoch", this.grantEpoch() + 1);        // a consent already under way may not store its grant
    this.h.sql.exec(`DELETE FROM d_kv WHERE k = 'ds:pageToken'`);   // the change feed's cursor belonged to that grant
    // Drive folders only: a shared space holds files nobody can get back from Drive, and the grant has nothing to do
    // with it. Its rows, disk and tokens stay.
    const keys = this.h.folders.rows().filter((r) => !r.removing && r.kind !== "space").map((r) => r.key);
    for (const k of keys) this.h.folders.remove(k);                 // drops those keys from every token, synchronously
    this.h.sql.exec(`UPDATE ac_tokens SET purge = 1, revoked_at = COALESCE(revoked_at, ?) WHERE folders = '[]'`, this.iso());
    this.h.wake();
    await this.h.reconcileAll();
    const left = this.h.sql.exec<{ n: number }>(`SELECT count(*) AS n FROM ac_creds`).one().n;
    return { google: this.disconnecting() ? "revoking (retried until Google answers)" : this.kv<string>("ac:googleRevoked") ?? "revoked",
      foldersRemoving: keys.length, credentialsLeft: left };
  }

  /** The ledger as the deployed checks compare it with Archil (test/deployed-races.mjs). No secrets: nicknames and
   *  whether each row is justified. */
  ledger() {
    const creds = this.h.sql.exec(`SELECT * FROM ac_creds ORDER BY id`).toArray() as unknown as CredRow[];
    return {
      creds: creds.map((c) => ({ token: c.token_id, session: c.session, folder: c.folder_key, disk: c.disk, nickname: c.nickname, mode: c.mode, pending: c.ident === "", dead: !!c.dead, why: this.justified(c) })),
      folders: this.h.folders.rows().map((r) => ({ key: r.key, kind: r.kind, title: r.title, disk_id: r.disk_id, disk_name: r.disk_name, removing: !!r.removing })),
      disconnecting: this.disconnecting(),
      // Each session that still has rows: when its life runs out (the alarm follows these).
      expiries: Object.fromEntries((this.h.sql.exec(`SELECT DISTINCT n.session AS s, n.expires_at AS e FROM ac_session_names n JOIN ac_creds c ON c.token_id = n.token_id AND c.session = n.session WHERE n.expires_at IS NOT NULL`).toArray() as { s: string; e: number }[]).map((r) => [r.s, r.e])),
      sessionMs: this.sessionMs(),
    };
  }

  /** A disconnect is under way: Google counts as not connected, and a new grant is refused until it is done
   *  (revoking would end the new grant too: Google ends every grant of this client at once). */
  disconnecting(): boolean { return this.kv<string>("ac:disconnecting") !== undefined; }
  /** Changes whenever the Google grant is ended or replaced: a consent compares it before storing its grant. */
  grantEpoch(): number { return this.kv<number>("ac:grantEpoch") ?? 0; }
  bumpGrantEpoch() { this.setKv("ac:grantEpoch", this.grantEpoch() + 1); }

  /** The reconcile pass for the Google grant: revoke it while a disconnect is under way. True: work left. */
  async reconcileGoogle(): Promise<boolean> {
    if (!this.disconnecting()) return false;
    const r = await this.h.revokeGoogle();              // throws if Google could not be reached: retried by the alarm
    this.setKv("ac:googleRevoked", r);
    this.h.sql.exec(`DELETE FROM d_kv WHERE k = 'ac:disconnecting'`);
    return false;
  }

  /** When this part's rows next need the object awake (src/wake.ts): credentials to delete or look up, a token's
   *  end, the hourly audit, a Google revoke still to do. Synchronous; reads SQLite only. */
  wakeAt(now: number): number | null {
    let t: number | null = null;
    // A time already past means the work was tried and is still there (Archil failing): look again after RETRY_MS,
    // not every second.
    const at = (x: number) => { const y = x > now ? x : now + RETRY_MS; if (t === null || y < t) t = y; };
    if (this.disconnecting()) at(now + RETRY_MS);
    const creds = this.h.sql.exec(`SELECT * FROM ac_creds`).toArray() as unknown as CredRow[];
    for (const c of creds) {
      if (c.ident === "") at(this.inflight.has(c.id) ? Date.parse(c.created_at) + PENDING_MS + 5_000 : this.justified(c) !== null ? now + RETRY_MS : Date.parse(c.created_at) + PENDING_MS);
      else if (this.justified(c) !== null) at(now + RETRY_MS);
    }
    // A session's life runs out: its credentials stop being justified then.
    for (const n of this.h.sql.exec(`SELECT DISTINCT n.expires_at AS e FROM ac_session_names n JOIN ac_creds c ON c.token_id = n.token_id AND c.session = n.session WHERE n.ended = 0 AND n.expires_at IS NOT NULL AND c.dead = 0`).toArray() as { e: number }[]) at(n.e);
    // A token that ends: its credentials stop being justified then.
    for (const tk of this.h.sql.exec(`SELECT DISTINCT t.ends_at AS e FROM ac_tokens t JOIN ac_creds c ON c.token_id = t.id WHERE t.ends_at IS NOT NULL AND t.revoked_at IS NULL`).toArray() as { e: string }[]) at(Date.parse(tk.e));
    if (this.h.folders.rows().some((r) => r.disk_id && !r.removing)) at((this.kv<number>("ac:auditAt") ?? 0) + AUDIT_MS);
    return t;
  }
}
