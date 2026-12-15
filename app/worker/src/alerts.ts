/**
 * Alerts: email and signed webhooks when syncs fail (design: results/alerts.md).
 *
 * A **condition** is computed from the rows the service already keeps (ds_folders, ac_creds) on every alarm. It
 * **fires** once it has held for its quiet period and **resolves** when it is gone; only those two changes are sent.
 * Changes are gathered and sent at most every DIGEST_MS as one message per email address and per webhook (the
 * outbox, al_outbox), retried with backoff. Nothing is sent while a condition stays the same.
 *
 * Webhooks follow Standard Webhooks (webhook-id, webhook-timestamp, webhook-signature: v1,<base64 HMAC-SHA256 of
 * "id.timestamp.body">). Their URL is checked by checkUrl() and, before every delivery, its DNS answers by
 * resolveCheck(): HTTPS on 443 only, no private, loopback, link-local or metadata address or name, no redirects.
 *
 * Never in a payload, a log line, an error or the state API: a secret, a token, a Drive ID, a file name, a raw sync
 * error, or a webhook URL's path or query (only its host).
 */
import { AccessError } from "./access";
import type { FolderRow } from "./folders";

// ------------------------------------------------------------------ constants

export const HOLD = {
  "google.reconnect_needed": 5 * 60_000,
  "folder.sync_failing": 15 * 60_000,
  "folder.stuck": 0,                       // the condition itself needs 3 h
  "folder.removal_stuck": 30 * 60_000,
  "access.cleanup_stuck": 30 * 60_000,
} as const;
export type Kind = keyof typeof HOLD;
export const STUCK_MS = 3 * 3600_000;
export const DIGEST_MS = 5 * 60_000;
/** While anyone is on the alert list, conditions are looked at least this often, even when no folder needs the
 *  alarm (e.g. every folder is in error and waits for Google). */
export const HEARTBEAT_MS = 5 * 60_000;
/** Delay before attempt n+1 after attempt n failed (n = 1..5); 6 attempts in all, then the message is dropped. */
export const RETRY_MS = [60_000, 5 * 60_000, 30 * 60_000, 2 * 3600_000, 6 * 3600_000];
export const MAX_ATTEMPTS = RETRY_MS.length + 1;
/** Failed attempts in a row after which a webhook is turned off. */
export const DISABLE_AFTER = 10;
export const TIMEOUT_MS = 10_000;
export const MAX_WEBHOOKS = 5;
export const MAX_EMAILS = 10;
export const ROTATE_OVERLAP_MS = 24 * 3600_000;
/** Receivers refuse deliveries whose timestamp is further than this from their clock (Standard Webhooks). */
export const TOLERANCE_S = 5 * 60;
const EMAIL_RE = /^[^\s@<>",;]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$/;

// ------------------------------------------------------------------ the URL guard

/** An IPv4 address as 4 numbers, or null. */
function v4(s: string): number[] | null {
  const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(s);
  if (!m) return null;
  const a = m.slice(1).map(Number);
  return a.every((x) => x <= 255) ? a : null;
}

/** An IPv6 address as 8 16-bit groups (with an embedded IPv4 tail), or null. */
function v6(s: string): number[] | null {
  s = s.replace(/^\[|\]$/g, "").replace(/%.*$/, "").toLowerCase();
  if (!s.includes(":")) return null;
  const tail = /(\d{1,3}(?:\.\d{1,3}){3})$/.exec(s);
  if (tail) {
    const q = v4(tail[1]); if (!q) return null;
    s = s.slice(0, -tail[1].length) + ((q[0] << 8) | q[1]).toString(16) + ":" + ((q[2] << 8) | q[3]).toString(16);
  }
  const halves = s.split("::");
  if (halves.length > 2) return null;
  const part = (x: string) => (x === "" ? [] : x.split(":"));
  const head = part(halves[0]), rest = halves.length === 2 ? part(halves[1]) : [];
  const fill = halves.length === 2 ? 8 - head.length - rest.length : 0;
  if (fill < 0 || (halves.length === 1 && head.length !== 8)) return null;
  const g = [...head, ...Array(fill).fill("0"), ...rest];
  if (g.length !== 8 || g.some((x) => !/^[0-9a-f]{1,4}$/.test(x))) return null;
  return g.map((x) => parseInt(x, 16));
}

const V4_BLOCKED: [number, number, number, number, number, string][] = [
  [0, 0, 0, 0, 8, "this network"], [10, 0, 0, 0, 8, "private"], [100, 64, 0, 0, 10, "shared (CGNAT)"], [127, 0, 0, 0, 8, "loopback"],
  [169, 254, 0, 0, 16, "link-local (cloud metadata)"], [172, 16, 0, 0, 12, "private"], [192, 0, 0, 0, 24, "reserved"], [192, 0, 2, 0, 24, "documentation"],
  [192, 88, 99, 0, 24, "reserved"], [192, 168, 0, 0, 16, "private"], [198, 18, 0, 0, 15, "benchmarking"], [198, 51, 100, 0, 24, "documentation"],
  [203, 0, 113, 0, 24, "documentation"], [224, 0, 0, 0, 4, "multicast"], [240, 0, 0, 0, 4, "reserved"],
];

function v4Blocked(a: number[]): string | null {
  const n = ((a[0] << 24) >>> 0) + (a[1] << 16) + (a[2] << 8) + a[3];
  for (const [p, q, r, s, bits, why] of V4_BLOCKED) {
    const base = ((p << 24) >>> 0) + (q << 16) + (r << 8) + s;
    const mask = bits === 0 ? 0 : (~0 << (32 - bits)) >>> 0;
    if (((n & mask) >>> 0) === ((base & mask) >>> 0)) return why;
  }
  return null;
}

/** Why an IP address may not be a webhook's, or null when it is a public unicast address. */
export function ipBlocked(ip: string): string | null {
  const a = v4(ip);
  if (a) return v4Blocked(a);
  const g = v6(ip);
  if (!g) return null;
  const zero = (n: number) => g.slice(0, n).every((x) => x === 0);
  if (zero(8)) return "unspecified";
  if (zero(7) && g[7] === 1) return "loopback";
  // IPv4-mapped (::ffff:a.b.c.d), IPv4-compatible (::a.b.c.d) and NAT64 (64:ff9b::a.b.c.d): judged by the IPv4 inside.
  const inner = [g[6] >> 8, g[6] & 255, g[7] >> 8, g[7] & 255];
  if (zero(5) && g[5] === 0xffff) return v4Blocked(inner) ?? null;
  if (zero(6)) return "IPv4-compatible";
  if (g[0] === 0x64 && g[1] === 0xff9b) return "NAT64";
  if (g[0] === 0x100 && g[1] === 0 && g[2] === 0 && g[3] === 0) return "discard";
  if (g[0] === 0x2001 && g[1] === 0xdb8) return "documentation";
  if (g[0] === 0x2001 && g[1] < 0x200) return "reserved (Teredo, benchmarking, ORCHID)";
  if (g[0] === 0x2002) return "6to4";
  if ((g[0] & 0xfe00) === 0xfc00) return "private (ULA)";
  if ((g[0] & 0xffc0) === 0xfe80) return "link-local";
  if ((g[0] & 0xffc0) === 0xfec0) return "site-local";
  if ((g[0] & 0xff00) === 0xff00) return "multicast";
  return null;
}

/** Why a host name may not be a webhook's, or null. */
export function hostBlocked(host: string, ownHost = ""): string | null {
  const h = host.toLowerCase().replace(/\.$/, "");
  if (!h) return "no host";
  if (h.startsWith("[") || v4(h)) return ipBlocked(h) ? `${ipBlocked(h)} address` : null;
  if (ownHost && h === ownHost.toLowerCase()) return "this service's own address";
  if (!h.includes(".")) return "a name without a domain (internal)";
  if (h === "localhost" || h.endsWith(".localhost")) return "localhost";
  if (/^metadata(\.|$)/.test(h) || h === "metadata.google.internal" || h === "instance-data" || h.startsWith("instance-data.")) return "a cloud metadata name";
  const tld = h.split(".").pop()!;
  if (["local", "internal", "intranet", "lan", "corp", "home", "private", "localdomain", "test", "invalid", "example"].includes(tld) || h.endsWith(".home.arpa")) return `an internal name (.${tld})`;
  if (h.endsWith(".in-addr.arpa") || h.endsWith(".ip6.arpa")) return "a reverse-DNS name";
  return null;
}

export type UrlCheck = { ok: true; url: URL } | { ok: false; reason: string };

/** The static checks on a webhook URL. `local`: tests on this machine only (http://127.0.0.1 or localhost allowed). */
export function checkUrl(raw: string, opts: { ownHost?: string; local?: boolean } = {}): UrlCheck {
  let u: URL;
  try { u = new URL(String(raw ?? "").trim()); } catch { return { ok: false, reason: "That is not a URL." }; }
  if (String(raw).length > 2000) return { ok: false, reason: "The URL is too long." };
  if (u.username || u.password) return { ok: false, reason: "The URL may not carry a user name or password; put a secret in the path, or rely on the signature." };
  // This service itself, in every mode (ownHost: host[:port] of PUBLIC_BASE): a webhook may not call its own API.
  if (opts.ownHost && u.host.toLowerCase() === opts.ownHost.toLowerCase()) return { ok: false, reason: "That address is not allowed: this service's own address." };
  if (opts.local && u.protocol === "http:" && ["127.0.0.1", "localhost"].includes(u.hostname)) return { ok: true, url: u };
  if (u.protocol !== "https:") return { ok: false, reason: "Only https:// URLs are allowed." };
  if (u.port && u.port !== "443") return { ok: false, reason: "Only the standard HTTPS port (443) is allowed." };
  const why = hostBlocked(u.hostname, opts.ownHost?.replace(/:\d+$/, ""));
  if (why) return { ok: false, reason: `That address is not allowed: ${why}.` };
  return { ok: true, url: u };
}

export type Resolver = (host: string, type: "A" | "AAAA") => Promise<{ status: number; answers: { type: number; data: string }[] }>;

/** DNS over HTTPS (Cloudflare's public resolver, JSON API). */
export const dohResolve: Resolver = async (host, type) => {
  const r = await fetch(`https://cloudflare-dns.com/dns-query?name=${encodeURIComponent(host)}&type=${type}`, { headers: { accept: "application/dns-json" }, signal: AbortSignal.timeout(5_000) });
  if (!r.ok) throw new Error(`DNS lookup answered HTTP ${r.status}`);
  const j = await r.json() as { Status: number; Answer?: { type: number; data: string }[] };
  return { status: j.Status, answers: j.Answer ?? [] };
};

/** The name's A and AAAA answers (and the CNAMEs on the way) are all public: null, or why not. */
export async function resolveCheck(host: string, resolve: Resolver = dohResolve, ownHost = ""): Promise<string | null> {
  if (v4(host) || host.startsWith("[")) return null;                      // an IP literal was judged by checkUrl
  let res: Awaited<ReturnType<Resolver>>[];
  try { res = await Promise.all([resolve(host, "A"), resolve(host, "AAAA")]); }
  catch { return "its address could not be checked (DNS lookup failed)"; }
  let addresses = 0;
  for (const r of res) {
    if (r.status !== 0 && r.status !== 3) return "its DNS lookup failed";
    for (const a of r.answers) {
      const d = String(a.data ?? "").replace(/\.$/, "");
      if (a.type === 5) { const w = hostBlocked(d, ownHost); if (w) return `it points to ${w}`; continue; }
      if (a.type === 1 || a.type === 28) { addresses++; const w = ipBlocked(d); if (w) return `it resolves to a ${w} address`; }
    }
  }
  return addresses ? null : "the name does not resolve";
}

// ------------------------------------------------------------------ Standard Webhooks signing

const enc = new TextEncoder();
const b64 = (b: ArrayBuffer | Uint8Array) => btoa(String.fromCharCode(...new Uint8Array(b)));
const unb64 = (s: string) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
const hexOf = (n: number) => [...crypto.getRandomValues(new Uint8Array(n))].map((x) => x.toString(16).padStart(2, "0")).join("");

/** whsec_ + base64 of 32 random bytes; the bytes are the HMAC key. */
export function newSecret(): string { return "whsec_" + b64(crypto.getRandomValues(new Uint8Array(32))); }

async function hmacKey(secret: string) {
  const raw = secret.startsWith("whsec_") ? unb64(secret.slice(6)) : enc.encode(secret);
  return crypto.subtle.importKey("raw", raw, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
}

/** "v1,<base64 HMAC-SHA256(key, id.timestamp.body)>" */
export async function sign(secret: string, id: string, ts: number, body: string): Promise<string> {
  return "v1," + b64(await crypto.subtle.sign("HMAC", await hmacKey(secret), enc.encode(`${id}.${ts}.${body}`)));
}

function sameBytes(a: Uint8Array, b: Uint8Array) {
  if (a.length !== b.length) return false;
  let d = 0; for (let i = 0; i < a.length; i++) d |= a[i] ^ b[i];
  return d === 0;
}

/** What a receiver does (also the snippet in docs/how-to/set-up-alerts.md): any of the signatures matches, and the timestamp is
 *  within TOLERANCE_S of now. Throws with the reason otherwise. */
export async function verify(secret: string, headers: { get(n: string): string | null }, body: string, nowMs = Date.now()): Promise<true> {
  const id = headers.get("webhook-id"), ts = headers.get("webhook-timestamp"), sigs = headers.get("webhook-signature");
  if (!id || !ts || !sigs) throw new Error("missing webhook headers");
  const t = Number(ts);
  if (!Number.isInteger(t) || Math.abs(nowMs / 1000 - t) > TOLERANCE_S) throw new Error("timestamp too old or too new");
  const want = unb64((await sign(secret, id, t, body)).slice(3));
  for (const s of sigs.split(" ")) {
    const [v, sig] = s.split(",", 2);
    if (v !== "v1" || !sig) continue;
    let got: Uint8Array; try { got = unb64(sig); } catch { continue; }
    if (sameBytes(got, want)) return true;
  }
  throw new Error("no matching signature");
}

// ------------------------------------------------------------------ conditions

export interface Condition { id: string; kind: Kind; subject: string; state: string; reason: string; since?: string }
export interface AlertEvent { type: Kind | "webhook.disabled"; status: "firing" | "resolved"; subject: string; folder?: string; state?: string; reason?: string; since?: string; at: string; message: string }

/** A sync error, as a fixed category: the raw error can carry a file name or path, and never leaves the service. */
export function category(err: string | null): string {
  const e = err ?? "";
  if (/invalid_grant|Google access expired|connect Google again/i.test(e)) return "Google access expired or was removed";
  if (/in the Drive trash/i.test(e)) return "the Drive folder is in the Drive trash (restore it to resume syncing)";
  if (/folder is gone|cannot open that folder|lost access to it/i.test(e)) return "the Drive folder was deleted or is no longer shared with the connected account";
  if (/rclone|inventory/i.test(e)) return "copying from Drive failed";
  if (/archil|S3 (PUT|GET)|\bdisk\b|exec|HTTP 5\d\d|524|timed? ?out/i.test(e)) return "Archil storage or VM error";
  if (/extract/i.test(e)) return "reading file text failed";
  return "sync failed";
}

/** The conditions true now. Folders failing because Google's access ended are folded into one condition.
 *  "Failing" is the outcome of the folder's last syncs (`errors`, set back to 0 only by a finished sync), not what its
 *  job is doing now: a retry sets `state` to "syncing" for its run, and reading `state` here ended the condition at
 *  every retry, so the hold restarted and "syncs again" was sent while the folder still failed (pass 13). */
export function conditions(rows: FolderRow[], deadCreds: number, now: number): Condition[] {
  const out: Condition[] = [], google: string[] = [];
  let googleSince: number | null = null;
  const iso = (t: number | null | undefined) => (t ? new Date(t).toISOString() : undefined);
  for (const r of rows) {
    if (r.removing) {
      if (r.last_error) out.push({ id: `folder:${r.key}:removal`, kind: "folder.removal_stuck", subject: r.title, state: "removing", reason: "the removal keeps failing; its disk is left behind" });
      continue;
    }
    if (r.kind === "space") continue;
    if (r.errors > 0 || r.state === "error") {
      const c = category(r.last_error);
      if (c.startsWith("Google access")) {
        google.push(r.title);
        if (r.fail_since && (googleSince === null || r.fail_since < googleSince)) googleSince = r.fail_since;
      } else out.push({ id: `folder:${r.key}:failing`, kind: "folder.sync_failing", subject: r.title, state: "error", reason: c, since: iso(r.fail_since) });
    } else if (r.state === "syncing" || r.state === "queued") {
      const since = r.job_started_at ?? r.created_at, t = Date.parse(since ?? "");
      if (Number.isFinite(t) && now - t >= STUCK_MS) out.push({ id: `folder:${r.key}:stuck`, kind: "folder.stuck", subject: r.title, state: r.state, reason: "no sync finished in 3 hours", since: new Date(t).toISOString() });
    }
  }
  if (google.length) out.push({ id: "google", kind: "google.reconnect_needed", subject: google.length === 1 ? `"${google[0]}"` : `${google.length} Drive folders`, state: "error", reason: "Google access expired or was removed", since: iso(googleSince) });
  if (deadCreds > 0) out.push({ id: "access:cleanup", kind: "access.cleanup_stuck", subject: `${deadCreds} credential${deadCreds === 1 ? "" : "s"}`, state: "deleting", reason: "Archil has not deleted them yet" });
  return out;
}

const hrs = (ms: number) => ms < 5400_000 ? `${Math.round(ms / 60_000)} min` : `${(ms / 3600_000).toFixed(1)} h`;

/** One line a person reads (email body, chat bridges). Titles are quoted; nothing else from Drive is in it. */
export function message(e: Omit<AlertEvent, "message">, now: number): string {
  const q = (s: string) => `"${s}"`, firing = e.status === "firing";
  if (!firing && e.state === "removed") return `No longer watched: ${q(e.subject)} was removed from drive2disk.`;
  switch (e.type) {
    case "google.reconnect_needed": return firing ? `Google access expired or was removed: ${e.subject} stopped syncing. Press Connect Google on the admin page.` : "Recovered: Google access works again.";
    case "folder.sync_failing": return firing ? `${q(e.subject)} keeps failing to sync: ${e.reason}.` : `Recovered: ${q(e.subject)} syncs again.`;
    case "folder.stuck": return firing ? `${q(e.subject)} has been syncing for ${hrs(now - Date.parse(e.since ?? new Date(now).toISOString()))} without finishing.` : `Recovered: ${q(e.subject)} finished syncing.`;
    case "folder.removal_stuck": return firing ? `Removing ${q(e.subject)} keeps failing; its disk is left behind.` : `Recovered: ${q(e.subject)} was removed.`;
    case "access.cleanup_stuck": return firing ? `${e.subject} of ended machines or revoked access are still waiting to be deleted at Archil: those machines may still read their folders.` : "Recovered: all ended access was deleted at Archil.";
    case "webhook.disabled": return `The webhook to ${e.subject} was turned off after ${DISABLE_AFTER} failed deliveries in a row. Turn it on again on the admin page once it works.`;
  }
}

// ------------------------------------------------------------------ the service part

export interface EmailBinding { send(m: { from: string; to: string; subject: string; text: string }): Promise<unknown> }

export interface AlertsHost {
  sql: SqlStorage;
  env: { PUBLIC_BASE: string; ALERT_EMAIL?: EmailBinding; DS_ALERT_FROM?: string };
  /** A local test build's settings; not set in production. localReceivers: an http receiver on this machine is allowed.
   *  holdMs: every hold is at most this long, and changes are sent at once (no digest window). */
  test?: { localReceivers?: boolean; holdMs?: number };
  rows(): FolderRow[];
  deadCreds(): number;
  kvGet<T>(k: string): T | undefined;
  kvSet(k: string, v: unknown): void;
  /** Make the alarm agree with the rows (src/wake.ts). */
  wake(): void;
  now?(): number;
  fetch?: typeof fetch;
  resolve?: Resolver;
}

interface CondRow { id: string; kind: Kind; subject: string; detail: string; first_seen: number; fired_at: number | null }
interface HookRow { id: string; url: string; secret: string; prev_secret: string | null; prev_until: number | null; created_at: string; enabled: number;
  fails: number; disabled_at: string | null; last_attempt_at: string | null; last_ok_at: string | null; last_result: string | null }
interface OutRow { id: string; target: string; type: string; body: string; attempts: number; next_at: number; created_at: number }
/** permanent: not retried. ours: the failure is on this side (the DNS check could not run), so it is retried but does
 *  not count towards turning the webhook off. */
interface Result { target: string; ok: boolean; detail: string; permanent?: boolean; ours?: boolean }

export class Alerts {
  private running: Promise<void> | null = null;
  constructor(private readonly h: AlertsHost) {
    h.sql.exec(`CREATE TABLE IF NOT EXISTS al_conditions (id TEXT PRIMARY KEY, kind TEXT NOT NULL, subject TEXT NOT NULL, detail TEXT NOT NULL, first_seen INTEGER NOT NULL, fired_at INTEGER)`);
    // secret: needed in full to sign (an HMAC key cannot be stored hashed). Never returned after create/rotate.
    h.sql.exec(`CREATE TABLE IF NOT EXISTS al_webhooks (id TEXT PRIMARY KEY, url TEXT NOT NULL, secret TEXT NOT NULL, prev_secret TEXT, prev_until INTEGER,
      created_at TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, fails INTEGER NOT NULL DEFAULT 0, disabled_at TEXT, last_attempt_at TEXT, last_ok_at TEXT, last_result TEXT)`);
    h.sql.exec(`CREATE TABLE IF NOT EXISTS al_outbox (id TEXT PRIMARY KEY, target TEXT NOT NULL, type TEXT NOT NULL, body TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
      next_at INTEGER NOT NULL, created_at INTEGER NOT NULL)`);
  }

  private now() { return this.h.now?.() ?? Date.now(); }
  private iso(t = this.now()) { return new Date(t).toISOString(); }
  /** The host's fetch, or the global one called as a plain function (called as this.fetch, workerd's global fetch throws
   *  "Illegal invocation": it must not be called with this Alerts as `this`). */
  private get fetch(): typeof fetch { return this.h.fetch ?? ((input, init) => fetch(input, init)); }
  /** A local test build only: a receiver on this machine (http) is allowed. */
  private local() { return this.h.test?.localReceivers === true; }
  private ownHost() { try { return new URL(this.h.env.PUBLIC_BASE).host; } catch { return ""; } }
  private hold(kind: Kind) { const o = this.h.test?.holdMs; return o !== undefined && Number.isFinite(o) ? Math.min(HOLD[kind], o) : HOLD[kind]; }
  private digestMs() { return this.h.test?.holdMs !== undefined ? 0 : DIGEST_MS; }
  private adminUrl() { return `${(this.h.env.PUBLIC_BASE ?? "").replace(/\/+$/, "")}/admin`; }

  // ---------------------------------------------------------------- configuration

  emails(): string[] { return this.h.kvGet<string[]>("al:emails") ?? []; }

  /** Email can be sent from this deployment: null, or why not (shown on the page and as each address's result). */
  emailProblem(): string | null {
    if (!this.h.env.ALERT_EMAIL) return "Email is not configured: this deployment has no send_email binding named ALERT_EMAIL (see the admin guide, Alerts).";
    if (!EMAIL_RE.test(String(this.h.env.DS_ALERT_FROM ?? "").replace(/^.*<([^>]+)>\s*$/, "$1"))) return "Email is not configured: the variable DS_ALERT_FROM (the sender address on your onboarded domain) is not set.";
    return null;
  }

  setEmails(list: unknown): { emails: string[] } {
    const raw = (Array.isArray(list) ? list : String(list ?? "").split(/[\s,;]+/)).map((x) => String(x).trim().toLowerCase()).filter(Boolean);
    const bad = raw.find((x) => !EMAIL_RE.test(x));
    if (bad) throw new AccessError(400, "email", "That is not an email address: " + bad.slice(0, 80), "Type one address per line.");
    const emails = [...new Set(raw)];
    if (emails.length > MAX_EMAILS) throw new AccessError(400, "email", `At most ${MAX_EMAILS} addresses.`, "Use a mailing list address for more people.");
    const status = this.h.kvGet<Record<string, unknown>>("al:emailStatus") ?? {};
    this.h.kvSet("al:emails", emails);
    this.h.kvSet("al:emailStatus", Object.fromEntries(Object.entries(status).filter(([k]) => emails.includes(k))));
    this.h.sql.exec(`DELETE FROM al_outbox WHERE target LIKE 'email:%' AND substr(target, 7) NOT IN (SELECT value FROM json_each(?))`, JSON.stringify(emails));
    return { emails };
  }

  private hooks(): HookRow[] { return this.h.sql.exec(`SELECT * FROM al_webhooks ORDER BY created_at`).toArray() as unknown as HookRow[]; }
  private hook(id: string): HookRow {
    const r = this.h.sql.exec(`SELECT * FROM al_webhooks WHERE id = ?`, id).toArray()[0] as unknown as HookRow | undefined;
    if (!r) throw new AccessError(404, "webhook", "No such webhook.", "Reload the page.");
    return r;
  }
  /** What the page shows of a URL: its origin only. The path and query often are a secret themselves. */
  static host(url: string) { try { const u = new URL(url); return u.host + (u.pathname.length > 1 || u.search ? "/…" : ""); } catch { return "?"; } }

  private async guard(url: string): Promise<URL> {
    const c = checkUrl(url, { ownHost: this.ownHost(), local: this.local() });
    if (!c.ok) throw new AccessError(400, "webhook-url", c.reason, "Use a public https:// address of the service that should receive the alerts.");
    if (!(this.local() && c.url.protocol === "http:")) {
      const why = await resolveCheck(c.url.hostname, this.h.resolve, this.ownHost().replace(/:\d+$/, ""));
      if (why) throw new AccessError(400, "webhook-url", `That address is not allowed: ${why}.`, "Use a public https:// address of the service that should receive the alerts.");
    }
    return c.url;
  }

  async addWebhook(url: string): Promise<{ id: string; host: string; secret: string }> {
    const u = await this.guard(url);
    const all = this.hooks();
    if (all.length >= MAX_WEBHOOKS) throw new AccessError(400, "webhook-limit", `At most ${MAX_WEBHOOKS} webhooks.`, "Remove one first.");
    if (all.some((w) => w.url === u.href)) throw new AccessError(409, "webhook-exists", "That webhook is already on the list.", "Rotate its secret if you lost it.");
    const id = "wh_" + hexOf(8), secret = newSecret();
    this.h.sql.exec(`INSERT INTO al_webhooks (id, url, secret, created_at) VALUES (?, ?, ?, ?)`, id, u.href, secret, this.iso());
    return { id, host: Alerts.host(u.href), secret };
  }

  /** A new secret; the old one still signs (a second signature) for ROTATE_OVERLAP_MS, then is deleted. */
  rotate(id: string): { id: string; secret: string; old_valid_until: string } {
    const w = this.hook(id), secret = newSecret(), until = this.now() + ROTATE_OVERLAP_MS;
    this.h.sql.exec(`UPDATE al_webhooks SET prev_secret = ?, prev_until = ?, secret = ? WHERE id = ?`, w.secret, until, secret, id);
    return { id, secret, old_valid_until: this.iso(until) };
  }

  setEnabled(id: string, on: boolean) {
    this.hook(id);
    if (on) this.h.sql.exec(`UPDATE al_webhooks SET enabled = 1, fails = 0, disabled_at = NULL WHERE id = ?`, id);
    else { this.h.sql.exec(`UPDATE al_webhooks SET enabled = 0, disabled_at = NULL WHERE id = ?`, id); this.h.sql.exec(`DELETE FROM al_outbox WHERE target = ?`, `wh:${id}`); }
    return { id, enabled: on };
  }

  removeWebhook(id: string) {
    this.hook(id);
    this.h.sql.exec(`DELETE FROM al_webhooks WHERE id = ?`, id);
    this.h.sql.exec(`DELETE FROM al_outbox WHERE target = ?`, `wh:${id}`);
    return { id, removed: true };
  }

  view() {
    const now = this.now();
    const status = this.h.kvGet<Record<string, { at: string; ok: boolean; detail: string }>>("al:emailStatus") ?? {};
    const conds = this.h.sql.exec(`SELECT * FROM al_conditions ORDER BY first_seen`).toArray() as unknown as CondRow[];
    const show = (c: CondRow) => { const d = JSON.parse(c.detail) as Condition; return { kind: c.kind, subject: c.subject, reason: d.reason, state: d.state, since: this.iso(c.first_seen) }; };
    return {
      email: { problem: this.emailProblem(), from: this.emailProblem() ? null : this.h.env.DS_ALERT_FROM, recipients: this.emails().map((a) => ({ address: a, last: status[a] ?? null })) },
      webhooks: this.hooks().map((w) => ({ id: w.id, host: Alerts.host(w.url), created_at: w.created_at, enabled: !!w.enabled, fails: w.fails, disabled_at: w.disabled_at,
        last_attempt_at: w.last_attempt_at, last_ok_at: w.last_ok_at, last_result: w.last_result, old_secret_until: w.prev_until && w.prev_until > now ? this.iso(w.prev_until) : null })),
      open: conds.filter((c) => c.fired_at !== null).map((c) => ({ ...show(c), fired_at: this.iso(c.fired_at!) })),
      waiting: conds.filter((c) => c.fired_at === null).map((c) => ({ ...show(c), fires_at: this.iso(c.first_seen + this.hold(c.kind)) })),
      last_digest: this.h.kvGet("al:lastDigest") ?? null,
      queued: (this.h.sql.exec(`SELECT count(*) AS n FROM al_outbox`).one() as { n: number }).n,
    };
  }

  // ---------------------------------------------------------------- the alarm's part

  /** When this part next needs the object awake: a hold ending, a digest due, a delivery or retry due. */
  wakeAt(now: number): number | null {
    let t: number | null = null;
    const at = (x: number) => { if (t === null || x < t) t = x; };
    for (const c of this.h.sql.exec(`SELECT kind, first_seen FROM al_conditions WHERE fired_at IS NULL`).toArray() as unknown as CondRow[]) at(c.first_seen + this.hold(c.kind));
    if ((this.h.kvGet<AlertEvent[]>("al:pending") ?? []).length) at((this.h.kvGet<number>("al:lastFlush") ?? 0) + this.digestMs());
    const o = this.h.sql.exec(`SELECT min(next_at) AS t FROM al_outbox`).one() as { t: number | null };
    if (o.t !== null) at(o.t);
    // An old secret is deleted when its overlap ends.
    const p = this.h.sql.exec(`SELECT min(prev_until) AS t FROM al_webhooks WHERE prev_until IS NOT NULL`).one() as { t: number | null };
    if (p.t !== null) at(p.t);
    if (this.emails().length || this.hooks().some((w) => w.enabled)) at((this.h.kvGet<number>("al:lastRun") ?? 0) + (this.digestMs() === 0 ? 2_000 : HEARTBEAT_MS));
    return t === null ? null : Math.max(t, now);
  }

  /** One pass: conditions, then a digest if one is due, then deliveries due. Never throws. */
  async run(): Promise<void> {
    if (this.running) return this.running;
    this.running = (async () => {
      try { this.h.kvSet("al:lastRun", this.now()); this.evaluate(); this.flush(); await this.deliver(); }
      catch (e) { console.log(`alerts: ${e instanceof Error ? e.name : "error"}`); }   // never a message: it could hold a URL
      finally { this.running = null; this.h.wake(); }
    })();
    return this.running;
  }

  /** Conditions now, against the stored ones: fires those held long enough, resolves those gone. */
  evaluate(): AlertEvent[] {
    const now = this.now(), at = this.iso(now), events: AlertEvent[] = [];
    const cur = conditions(this.h.rows(), this.h.deadCreds(), now);
    const stored = new Map((this.h.sql.exec(`SELECT * FROM al_conditions`).toArray() as unknown as CondRow[]).map((c) => [c.id, c]));
    const ev = (c: Condition, status: "firing" | "resolved", since?: string): AlertEvent => {
      const e = { type: c.kind, status, subject: c.subject, ...(c.kind.startsWith("folder.") ? { folder: c.subject } : {}), state: status === "resolved" ? "ok" : c.state, reason: c.reason, since, at };
      return { ...e, message: message(e, now) };
    };
    for (const c of cur) {
      let s = stored.get(c.id);
      const since = c.since ? Date.parse(c.since) : NaN;
      // One run of failures is one incident. The same folder failing with another start is a new run: a sync finished
      // in between (it set `errors` to 0), maybe between two passes, so the old incident ended and the list hears so.
      if (s && c.kind === "folder.sync_failing" && Number.isFinite(since)) {
        const d = JSON.parse(s.detail) as Condition, was = d.since ? Date.parse(d.since) : NaN;
        if (Number.isFinite(was) && was !== since) {
          if (s.fired_at !== null) events.push(ev(d, "resolved", this.iso(s.first_seen)));
          this.h.sql.exec(`DELETE FROM al_conditions WHERE id = ?`, s.id);
          stored.delete(s.id); s = undefined;
        }
      }
      // The hold runs from when the condition began (a failure run's first failure), not from the first pass that saw it.
      const first = s?.first_seen ?? (Number.isFinite(since) ? Math.min(now, since) : now);
      if (!s) this.h.sql.exec(`INSERT INTO al_conditions (id, kind, subject, detail, first_seen) VALUES (?, ?, ?, ?, ?)`, c.id, c.kind, c.subject, JSON.stringify(c), first);
      else this.h.sql.exec(`UPDATE al_conditions SET subject = ?, detail = ? WHERE id = ?`, c.subject, JSON.stringify(c), c.id);
      if (!s?.fired_at && now - first >= this.hold(c.kind)) {
        this.h.sql.exec(`UPDATE al_conditions SET fired_at = ? WHERE id = ?`, now, c.id);
        events.push(ev(c, "firing", c.since ?? this.iso(first)));
      }
    }
    const ids = new Set(cur.map((c) => c.id));
    // A folder condition that ends because the folder was removed (or is being removed) is not "syncs again".
    const rows = this.h.rows(), live = new Set(rows.filter((r) => !r.removing).map((r) => r.key));
    for (const s of stored.values()) {
      if (ids.has(s.id)) continue;
      // A stuck sync that ended in a failure did not finish: no "finished syncing"; the failure is its own condition.
      const failed = s.kind === "folder.stuck" && rows.some((r) => s.id === `folder:${r.key}:stuck` && !r.removing && r.errors > 0);
      if (s.fired_at !== null && !failed) {
        const c = JSON.parse(s.detail) as Condition, key = /^folder:(.+):[a-z]+$/.exec(s.id)?.[1];
        const e = ev(c, "resolved", this.iso(s.first_seen));
        events.push(key !== undefined && c.kind !== "folder.removal_stuck" && !live.has(key) ? { ...e, state: "removed", message: message({ ...e, state: "removed" }, now) } : e);
      }
      this.h.sql.exec(`DELETE FROM al_conditions WHERE id = ?`, s.id);
    }
    if (events.length) this.queue(events);
    return events;
  }

  private queue(events: AlertEvent[]) { this.h.kvSet("al:pending", [...(this.h.kvGet<AlertEvent[]>("al:pending") ?? []), ...events].slice(-200)); }

  /** The gathered changes as one message per address and webhook, at most every DIGEST_MS. */
  flush(force = false): number {
    const pending = this.h.kvGet<AlertEvent[]>("al:pending") ?? [];
    const now = this.now();
    if (!pending.length || (!force && now < (this.h.kvGet<number>("al:lastFlush") ?? 0) + this.digestMs())) return 0;
    const n = this.enqueue("alerts.digest", pending);
    this.h.kvSet("al:pending", []);
    this.h.kvSet("al:lastFlush", now);
    this.h.kvSet("al:lastDigest", { at: this.iso(now), events: pending.length, firing: pending.filter((e) => e.status === "firing").length, sent_to: n });
    return n;
  }

  private body(type: string, events: AlertEvent[]) {
    return JSON.stringify({ type, timestamp: this.iso(), data: { service: (this.h.env.PUBLIC_BASE ?? "").replace(/\/+$/, ""), admin_url: this.adminUrl(), events } });
  }

  private enqueue(type: string, events: AlertEvent[], except?: string): number {
    const body = this.body(type, events), now = this.now();
    const targets = [...this.emails().map((a) => `email:${a}`), ...this.hooks().filter((w) => w.enabled && w.id !== except).map((w) => `wh:${w.id}`)];
    for (const t of targets) this.h.sql.exec(`INSERT INTO al_outbox (id, target, type, body, next_at, created_at) VALUES (?, ?, ?, ?, ?, ?)`, "msg_" + hexOf(12), t, type, body, now, now);
    return targets.length;
  }

  /** Deliveries due now, each once; failures are retried with backoff, then dropped. */
  async deliver(): Promise<void> {
    const now = this.now();
    this.h.sql.exec(`UPDATE al_webhooks SET prev_secret = NULL, prev_until = NULL WHERE prev_until IS NOT NULL AND prev_until <= ?`, now);
    const due = this.h.sql.exec(`SELECT * FROM al_outbox WHERE next_at <= ? ORDER BY created_at LIMIT 25`, now).toArray() as unknown as OutRow[];
    await Promise.all(due.map(async (o) => {
      const r = await this.attempt(o.target, o.id, o.body, false);
      const attempts = o.attempts + 1;
      if (r.ok || r.permanent || attempts >= MAX_ATTEMPTS) this.h.sql.exec(`DELETE FROM al_outbox WHERE id = ?`, o.id);
      else this.h.sql.exec(`UPDATE al_outbox SET attempts = ?, next_at = ? WHERE id = ?`, attempts, this.now() + RETRY_MS[attempts - 1], o.id);
      if (!r.ok && !r.permanent && attempts >= MAX_ATTEMPTS) this.record(o.target, { ...r, detail: `${r.detail}; gave up after ${MAX_ATTEMPTS} attempts` });
    }));
  }

  private record(target: string, r: Result) {
    if (target.startsWith("email:")) {
      const s = this.h.kvGet<Record<string, unknown>>("al:emailStatus") ?? {};
      this.h.kvSet("al:emailStatus", { ...s, [target.slice(6)]: { at: this.iso(), ok: r.ok, detail: r.detail } });
    } else this.h.sql.exec(`UPDATE al_webhooks SET last_result = ? WHERE id = ?`, r.detail, target.slice(3));
  }

  /** One try at one target. `test`: does not count towards turning a webhook off. */
  private async attempt(target: string, id: string, body: string, test: boolean): Promise<Result> {
    let r: Result;
    if (target.startsWith("email:")) r = await this.sendEmail(target.slice(6), body);
    else {
      const w = this.h.sql.exec(`SELECT * FROM al_webhooks WHERE id = ?`, target.slice(3)).toArray()[0] as unknown as HookRow | undefined;
      if (!w) return { target, ok: false, detail: "removed", permanent: true };
      r = await this.post(w, id, body);
      const at = this.iso();
      if (r.ok) this.h.sql.exec(`UPDATE al_webhooks SET fails = 0, last_ok_at = ?, last_attempt_at = ?, last_result = ? WHERE id = ?`, at, at, r.detail, w.id);
      else if (test || r.ours) this.h.sql.exec(`UPDATE al_webhooks SET last_attempt_at = ?, last_result = ? WHERE id = ?`, at, r.detail, w.id);
      else {
        const fails = w.fails + 1;
        this.h.sql.exec(`UPDATE al_webhooks SET fails = ?, last_attempt_at = ?, last_result = ? WHERE id = ?`, fails, at, r.detail, w.id);
        if (w.enabled && fails >= DISABLE_AFTER) this.autoDisable(w);
      }
      return { ...r, target: `webhook ${Alerts.host(w.url)}` };
    }
    this.record(target, r);
    return { ...r, target: target.slice(6) };
  }

  private autoDisable(w: HookRow) {
    this.h.sql.exec(`UPDATE al_webhooks SET enabled = 0, disabled_at = ? WHERE id = ?`, this.iso(), w.id);
    this.h.sql.exec(`DELETE FROM al_outbox WHERE target = ?`, `wh:${w.id}`);
    const e = { type: "webhook.disabled" as const, status: "firing" as const, subject: Alerts.host(w.url), at: this.iso() };
    // Told at once (not with the next digest), to the emails and the other webhooks; the page shows it too.
    this.enqueue("webhook.disabled", [{ ...e, message: message(e, this.now()) }], w.id);
    this.h.wake();
  }

  private async post(w: HookRow, id: string, body: string): Promise<Result> {
    const target = `wh:${w.id}`;
    const c = checkUrl(w.url, { ownHost: this.ownHost(), local: this.local() });
    if (!c.ok) return { target, ok: false, detail: `refused: ${c.reason}` };
    if (!(this.local() && c.url.protocol === "http:")) {
      const why = await resolveCheck(c.url.hostname, this.h.resolve, this.ownHost().replace(/:\d+$/, ""));
      if (why) return { target, ok: false, detail: `refused: ${why}`, ours: why.includes("could not be checked") };
    }
    const ts = Math.floor(this.now() / 1000);
    const sigs = [await sign(w.secret, id, ts, body)];
    if (w.prev_secret && (w.prev_until ?? 0) > this.now()) sigs.push(await sign(w.prev_secret, id, ts, body));
    try {
      const res = await this.fetch(c.url.href, { method: "POST", redirect: "manual", signal: AbortSignal.timeout(TIMEOUT_MS), body,
        headers: { "content-type": "application/json", "user-agent": "drive2disk-alerts/1", "webhook-id": id, "webhook-timestamp": String(ts), "webhook-signature": sigs.join(" ") } });
      await res.body?.cancel().catch(() => {});                       // the answer is never read or kept
      if (res.status >= 200 && res.status < 300) return { target, ok: true, detail: `HTTP ${res.status}` };
      if (res.status >= 300 && res.status < 400) return { target, ok: false, detail: `HTTP ${res.status} (redirects are not followed)` };
      return { target, ok: false, detail: `HTTP ${res.status}` };
    } catch (e) {
      return { target, ok: false, detail: (e as Error)?.name === "TimeoutError" ? `timeout after ${TIMEOUT_MS / 1000} s` : "could not connect" };
    }
  }

  private async sendEmail(to: string, body: string): Promise<Result> {
    const target = `email:${to}`;
    const problem = this.emailProblem();
    if (problem) return { target, ok: false, detail: problem, permanent: true };
    const j = JSON.parse(body) as { type: string; data: { events: AlertEvent[]; admin_url: string } };
    const ev = j.data.events, firing = ev.filter((e) => e.status === "firing" && e.type !== "webhook.disabled").length, resolved = ev.filter((e) => e.status === "resolved").length;
    const subject = j.type === "alerts.test" ? "drive2disk: test alert"
      : j.type === "webhook.disabled" ? "drive2disk: a webhook was turned off"
      : ev.length === 1 ? `drive2disk: ${ev[0].message.slice(0, 120)}`
      : `drive2disk: ${[firing && `${firing} problem${firing === 1 ? "" : "s"}`, resolved && `${resolved} recovered`].filter(Boolean).join(", ")}`;
    const text = [...ev.map((e) => `- ${e.message}${e.status === "firing" && e.since ? ` (since ${e.since.slice(0, 16).replace("T", " ")} UTC)` : ""}`), "",
      `Admin page: ${j.data.admin_url}`, "", "You get this because your address is on the alert list of this drive2disk service. The admin page's Alerts section changes the list."].join("\n");
    try {
      await this.h.env.ALERT_EMAIL!.send({ from: this.h.env.DS_ALERT_FROM!, to, subject, text });
      return { target, ok: true, detail: "sent" };
    } catch (e) {
      const code = String((e as { code?: string })?.code ?? "");
      const transient = /RATE_LIMIT|DAILY_LIMIT|NOT_READY|INTERNAL|UNAVAILABLE/.test(code);
      return { target, ok: false, detail: code ? `not sent: ${code}` : "not sent", permanent: !transient };
    }
  }

  /** "Send a test": one try now at every address and every webhook (also turned-off ones; their failures do not count). */
  async test(): Promise<{ results: Result[]; email_problem: string | null }> {
    const ev: AlertEvent = { type: "folder.sync_failing", status: "firing", subject: "Test folder", folder: "Test folder", state: "error", reason: "this is a test", at: this.iso(),
      message: "Test alert from drive2disk: if you can read this, alerts reach you." };
    const body = this.body("alerts.test", [ev]);
    const targets = [...this.emails().map((a) => `email:${a}`), ...this.hooks().map((w) => `wh:${w.id}`)];
    if (!targets.length) throw new AccessError(400, "no-targets", "There is nobody to send a test to.", "Add an email address or a webhook first.");
    const results = await Promise.all(targets.map((t) => this.attempt(t, "msg_" + hexOf(12), body, true)));
    return { results: results.map(({ permanent: _p, ours: _o, ...r }) => r), email_problem: this.emailProblem() };
  }
}

