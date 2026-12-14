// drive2disk's service: one Durable Object holds the state (Google grant, folders, tokens, sessions, alerts) and drives
// Archil (disks, disk users, exec VMs). The Worker in front serves the connect command, the OAuth callback and the
// MCP server and /me (src/mcp.ts), and passes everything else to the object.
//
// Production builds this with no extensions (src/index.ts). A test build (src/dev/index.ts) passes Extensions: test
// routes, injected Archil failures, shorter sessions and holds, and QA sign-in. Nothing in this file checks whether it
// is a test build.
import { DurableObject } from "cloudflare:workers";
import { controlBaseFor, ExecClient } from "./exec-client";
import { redactUrls } from "./command";
import { pyzSha16 } from "./pyz";
import { Folders } from "./folders";
import { Access, AccessError, ADMIN_HASH_HEADER, sha256, type AccessHost } from "./access";
import { withMcp, type McpBackend, type MeRoute } from "./mcp";
import { Reconciler } from "./reconcile";
import { Wake } from "./wake";
import { FOLDER_KEY_SEGMENT, TOKEN_ID } from "./names";
import type { ArchilCall } from "./archil-api";
import { renderAdminPage } from "./access-page";
import GET_SH from "../reader/get.sh";
import CONNECT_PY from "../reader/connect.py";
import CLI_PY from "../reader/drive2disk-cli.py";
import { GOOGLE_RW_SCOPE, consentUrl, exchangeCode, refresh, type OAuthEnv, type Provider } from "./oauth";
import { Writeback, WB_SCOPE, WB_SLOT, isWbError } from "./writeback";
import { Alerts, type AlertsHost, type EmailBinding } from "./alerts";

export interface Env extends OAuthEnv {
  SPIKE: DurableObjectNamespace;
  ARCHIL_API_KEY: string;
  ARCHIL_REGION: string;
  ARCHIL_DISK_ID: string;
  PUBLIC_BASE: string;
  /** The admin token of the access model (admin page, reads every folder). Set with wrangler secret put. */
  DS_ADMIN_TOKEN?: string;
  /** "1" turns on the write-back beta (src/writeback.ts): the admin may copy a shared space one way to a Drive folder.
   *  Off (unset) by default: no table is read, no alarm is set, and its route answers 404. */
  DS_BETA_WRITEBACK?: string;
  /** The commit this was deployed from (npm run deploy sets it). A running object keeps the env it started with, so
   *  /admin/api/ledger's `build` says which deploy the live object runs: compare it after a deploy. */
  DS_BUILD?: string;
  /** Cloudflare's version metadata (wrangler.jsonc version_metadata): the deployed version's ID, as wrangler deploy
   *  prints it. A Durable Object keeps running the version it started with until it restarts (by default up to
   *  5 minutes after a deploy while it is busy; here code_update_strategy.max_delay), so /r/build reports both the
   *  front end's and the object's, and npm run deploy waits until they match. */
  CF_VERSION?: { id: string; tag?: string; timestamp?: string };
  /** Sign-in by identity and /mcp (src/mcp.ts): on only when all four are set. */
  OAUTH_KV?: KVNamespace;
  ACCESS_TEAM_DOMAIN?: string;
  ACCESS_CLIENT_ID?: string;
  ACCESS_CLIENT_SECRET?: string;
  /** Alert emails (src/alerts.ts): Cloudflare Email Service's send_email binding. No API key: the binding is the
   *  permission. Without it (or without DS_ALERT_FROM) the Alerts section says "Email is not configured". */
  ALERT_EMAIL?: EmailBinding;
  /** The alert sender, an address on the domain onboarded for Email Service, e.g. "drive2disk <alerts@alerts.example.com>". */
  DS_ALERT_FROM?: string;
}

/** What a test build adds to the object. Production passes none of these. */
export interface Extensions {
  /** Routes tried after the service's own, before its 404. Null: not this route. */
  routes?(svc: Service, req: Request, u: URL): Promise<Response | null>;
  /** The Archil control API, wrapped (injected failures). */
  archil?: ArchilCall;
  /** A session's life, when the test build has shortened it (undefined: the default). */
  sessionMs?: AccessHost["sessionMs"];
  /** What the access layer decided, for race checks. */
  trace?(m: string): void;
  /** Extra rclone flags for one folder's sync. */
  syncFlags?(key: string): string[];
  /** Local alert tests: an http receiver on this machine, and short holds. */
  alerts?: AlertsHost["test"];
  /** Extra fields for GET /admin/api/ledger. */
  ledger?(): Record<string, unknown>;
}

/** What a test build adds to the Worker in front of the object. */
export interface WorkerExtensions {
  /** Routes tried before the object is asked. Null: not this route. */
  routes?(req: Request, env: Env): Promise<Response | null>;
  /** Routes under /me (QA sign-in). */
  meRoute?: MeRoute<Env>;
}

const CSP = "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'";

export class Service extends DurableObject<Env> {
  readonly folders: Folders;
  readonly access: Access;
  /** The write-back beta, or null when DS_BETA_WRITEBACK is not "1". */
  readonly writeback: Writeback | null;
  /** Email and webhook alerts on sync failures (src/alerts.ts, results/alerts.md). */
  readonly alerts: Alerts;

  constructor(ctx: DurableObjectState, env: Env, private readonly ext: Extensions = {}) {
    super(ctx, env);
    // Tables of the spike this grew from (d_tree, d_inflight, d_sync_files, files, runs) may still exist in a live
    // object's storage. Nothing reads them, and nothing drops them.
    // OAuth: refresh tokens live here and nowhere else (not in the VM, the repo, logs or chat).
    ctx.storage.sql.exec(`CREATE TABLE IF NOT EXISTS d_oauth (provider TEXT PRIMARY KEY, refresh_token TEXT NOT NULL, info TEXT NOT NULL, connected_at TEXT NOT NULL)`);
    ctx.storage.sql.exec(`CREATE TABLE IF NOT EXISTS d_kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)`);
    ctx.storage.sql.exec(`CREATE TABLE IF NOT EXISTS d_state (state TEXT PRIMARY KEY, provider TEXT NOT NULL, created_at INTEGER NOT NULL, pending TEXT, origin TEXT)`);
    // A consent's pending folder and origin were kv rows beside d_state, and leaked when a consent was not finished.
    const sc = new Set((ctx.storage.sql.exec(`PRAGMA table_info(d_state)`).toArray() as any[]).map((c) => c.name));
    if (!sc.has("pending")) { ctx.storage.sql.exec(`ALTER TABLE d_state ADD COLUMN pending TEXT`); ctx.storage.sql.exec(`ALTER TABLE d_state ADD COLUMN origin TEXT`); }
    if (!sc.has("verifier")) ctx.storage.sql.exec(`ALTER TABLE d_state ADD COLUMN verifier TEXT`);   // PKCE (D2D-09)
    ctx.storage.sql.exec(`DELETE FROM d_kv WHERE k LIKE 'ds:pending:%' OR k LIKE 'ds:origin:%'`);
    this.folders = new Folders({
      sql: ctx.storage.sql, env: env as any, controlBase: controlBaseFor(env.ARCHIL_REGION || "aws-us-east-1"),
      connected: () => this.googleOn(),
      accessToken: () => this.accessToken("google"),
      kvGet: (k) => this.kvGet(k), kvSet: (k, v) => this.kvSet(k, v),
      wake: () => void this.wake.sync(),
      folderRemoving: (key) => this.access?.folderRemoving(key),
      reconcile: () => Promise.all([this.folderRec.run(), this.credRec.run()]).then(() => {}),
      archil: ext.archil, syncFlags: ext.syncFlags,
    });
    this.access = new Access({
      sql: ctx.storage.sql, env: env as any, controlBase: controlBaseFor(env.ARCHIL_REGION || "aws-us-east-1"), folders: this.folders,
      googleConnected: () => this.googleOn(),
      consentLink: (pending) => this.oauthLink("google", "google", pending, "admin"),
      revokeGoogle: () => this.revokeGoogleGrant(),
      reconcile: () => this.credRec.run(),
      reconcileAll: () => Promise.all([this.credRec.run(), this.folderRec.run()]).then(() => {}),
      wake: () => void this.wake.sync(),
      archil: ext.archil, sessionMs: ext.sessionMs, trace: ext.trace,
    });
    this.writeback = env.DS_BETA_WRITEBACK === "1" ? new Writeback({
      sql: ctx.storage.sql,
      space: (key) => this.folders.row(key),
      grantScope: () => { const g = this.oauthStatus().find((x) => x.provider === WB_SLOT); return g ? String(g.info?.scope ?? "") : null; },
      token: async () => (await this.accessToken("google", WB_SLOT)).access,
      consentLink: (key) => this.oauthLink("google", WB_SLOT, `wb:${key}`, "admin"),
      exec: async (disk, cmd, access) => {
        // The space's disk read-only at /mnt/archil/s; the Drive token, when given, only on Google's API host.
        const network = access ? { egress: { default: "allow", allow: [{ target: "www.googleapis.com", transform: { headers: { Authorization: `Bearer ${access}` } } }] } } : undefined;
        const c = new ExecClient({ apiKey: env.ARCHIL_API_KEY, controlBase: this.controlBase(), diskId: env.ARCHIL_DISK_ID, mode: "readonly", extraDisks: { s: { disk, readOnly: true } }, network });
        const id = await c.start(cmd, { timeoutSeconds: 300 });   // async start + poll: a synchronous exec over ~2 min gets a 524 (gap 42)
        const r = await c.waitFor(id, Date.now(), 400_000);
        return { exitCode: r.exitCode, stdout: r.stdout, stderr: redactUrls(r.stderr) };
      },
      wake: () => void this.wake.sync(),
    }) : null;
    this.alerts = new Alerts({
      sql: ctx.storage.sql, env,
      rows: () => this.folders.rows(),
      // Credentials of ended machines and revoked tokens that Archil has not deleted yet (the reconciler's backlog).
      deadCreds: () => (ctx.storage.sql.exec(`SELECT count(*) AS n FROM ac_creds WHERE dead = 1`).one() as { n: number }).n,
      kvGet: (k) => this.kvGet(k), kvSet: (k, v) => this.kvSet(k, v),
      wake: () => void this.wake.sync(),
      test: ext.alerts,
    });
    // The one owner of the alarm (src/wake.ts): derived from the rows of every part.
    this.wake = new Wake([(n) => this.access.wakeAt(n), (n) => this.folders.wakeAt(n), (n) => this.writeback?.wakeAt(n) ?? null, (n) => this.alerts.wakeAt(n)], ctx.storage);
    // The only deleters (src/reconcile.ts), one per lifecycle: credentials (readers are cut in seconds, never
    // behind a store deletion), and folder removals with the Google grant.
    this.credRec = new Reconciler([() => this.access.reconcileCreds()], () => void this.wake.sync());
    // The Google revoke first: it never waits behind a store deletion (a reconnect is refused until it is done).
    this.folderRec = new Reconciler([() => this.access.reconcileGoogle(), () => this.folders.reconcileFolders()], () => void this.wake.sync());
    // Work left by an earlier life of this object (a removal, a credential being created, a failed delete).
    ctx.waitUntil(Promise.all([this.credRec.run(), this.folderRec.run()]).catch(() => {}));
  }

  readonly wake: Wake;
  readonly credRec: Reconciler;
  readonly folderRec: Reconciler;

  /** Google counts as connected while a grant is stored and no disconnect is under way. */
  googleOn() { return !this.access?.disconnecting() && this.oauthStatus().some((x) => x.provider === "google"); }
  /** slot = where the refresh token is stored: "google" / "ms" (sync, read-only) or "google-rw" (test driver only). */
  async oauthLink(p: Provider, slot: string = p, pendingLink?: string, origin?: "admin"): Promise<string> {
    const state = crypto.randomUUID();
    // One row per consent, with everything it carries (pruned after an hour, completed or not).
    this.ctx.storage.sql.exec(`DELETE FROM d_state WHERE created_at < ?`, Date.now() - 3600_000);
    // PKCE: the verifier stays here with the state; Google is sent only its hash (D2D-09).
    const verifier = b64u(crypto.getRandomValues(new Uint8Array(32)));
    const challenge = b64u(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier))));
    this.ctx.storage.sql.exec(`INSERT INTO d_state (state, provider, created_at, pending, origin, verifier) VALUES (?, ?, ?, ?, ?, ?)`, state, slot, Date.now(), pendingLink ?? null, origin ?? null, verifier);
    return consentUrl(this.env, p, state, slot === "google-rw" ? GOOGLE_RW_SCOPE : slot === "google-file" || slot === WB_SLOT ? WB_SCOPE : undefined, challenge);
  }

  /** /mcp, over RPC, as the email Access signed in: that email's grants, and a one-time code for one of them. */
  async mcpMine(email: string) { return this.access.mine(email); }
  async meIsAdmin(email: string) { return this.access.isAdminEmail(email); }
  async mcpEnrol(email: string, grant?: string): Promise<Awaited<ReturnType<McpBackend["enrol"]>>> { return this.coded(() => this.access.mintEnrol(email, grant)); }
  /** /me, over RPC, as the signed-in email: their environment tokens; make, refresh, revoke one. */
  async meEnvTokens(email: string) { return this.access.envTokensOf(email); }
  async meCreateEnv(email: string, grant: string | undefined, label: string) { return this.coded(() => this.access.createEnvToken(email, grant, label)); }
  async meRefreshEnv(email: string, id: string) { return this.coded(() => this.access.refreshEnvToken(email, id)); }
  async meRevokeEnv(email: string, id: string) { return this.coded(() => this.access.revokeEnvToken(email, id)); }
  /** Approve a machine's pairing ID, as the signed-in email: via the MCP server (an agent) or /me (a browser). */
  async mePair(email: string, pairing: string, opts: { grant?: string; folders?: unknown; keep?: boolean }) {
    return this.coded(async () => this.access.approvePair(email, pairing, opts));
  }
  async mePairInfo(email: string, pairing: string) { return this.coded(async () => this.access.pairInfo(email, pairing)); }
  async meEndMachine(email: string, tokenId: string, session: string) { return this.coded(() => this.access.endMyMachine(email, tokenId, session)); }
  private async coded<T extends object>(f: () => Promise<T>): Promise<any> {
    try { return { ok: true, ...(await f()) }; }
    catch (e) { if (e instanceof AccessError) return { ok: false, ...e.json() }; throw e; }
    finally { this.wake.sync(); }
  }

  /** Reached over RPC, not through fetch(): it syncs the alarm itself. */
  async oauthCallback(p: Provider, code: string, state: string): Promise<string> {
    try { return await this.oauthCallbackInner(p, code, state); } finally { this.wake.sync(); }
  }

  private async oauthCallbackInner(p: Provider, code: string, state: string): Promise<string> {
    const st = this.ctx.storage.sql.exec<{ provider: string; created_at: number; pending: string | null; origin: string | null; verifier: string | null }>(`SELECT provider, created_at, pending, origin, verifier FROM d_state WHERE state = ?`, state).toArray()[0];
    const epoch = this.access.grantEpoch();
    this.ctx.storage.sql.exec(`DELETE FROM d_state WHERE state = ?`, state);
    if (!st || !(st.provider === p || st.provider.startsWith(`${p}-`)) || Date.now() - st.created_at > 3600_000) throw new Error("unknown or expired state; ask for a new link");
    const slot = st.provider;
    // A disconnect still revoking the old grant would end this new one with it (Google ends every grant of the client).
    if (p === "google" && this.access.disconnecting()) throw new Error("the last disconnect is still finishing; wait a minute, then connect Google again");
    const t = await exchangeCode(this.env, p, code, st.verifier);
    if (!t.refresh_token) throw new Error("provider returned no refresh token (Google: prompt=consent + access_type=offline are set; remove the app's access at myaccount.google.com/permissions and retry)");
    const info: Record<string, unknown> = { scope: t.scope };
    if (p === "ms") {
      const r = await fetch("https://graph.microsoft.com/v1.0/me/drive", { headers: { authorization: `Bearer ${t.access_token}` } });
      const d = (await r.json()) as any;
      if (!r.ok) throw new Error(`Graph /me/drive: HTTP ${r.status} ${d?.error?.code ?? ""}`);
      info.drive_id = d.id; info.drive_type = d.driveType;
    } else {
      const r = await fetch("https://www.googleapis.com/drive/v3/about?fields=user(emailAddress),storageQuota(usage)", { headers: { authorization: `Bearer ${t.access_token}` } });
      info.about_status = r.status;
    }
    // Checked again after the awaits, in one synchronous block with the insert: a disconnect (or another consent)
    // that happened meanwhile wins, and this grant is not stored.
    if (p === "google" && (this.access.disconnecting() || this.access.grantEpoch() !== epoch)) throw new Error("Google was disconnected (or connected again) while this consent was open; connect again");
    this.ctx.storage.sql.exec(`INSERT OR REPLACE INTO d_oauth (provider, refresh_token, info, connected_at) VALUES (?, ?, ?, ?)`, slot, t.refresh_token, JSON.stringify(info), new Date().toISOString());
    if (p === "google") this.access.bumpGrantEpoch();
    // The folder pasted before consent: add it now, so the sync starts with no second click (one-click flow).
    const pending = st.pending ? { link: st.pending } : undefined;
    if (pending && slot === "google") {
      try { const r = await this.folders.add(pending.link); void r; return `redirect:/admin?m=${encodeURIComponent("Google connected. The folder is being added.")}`; }
      catch (e) { return `redirect:/admin?m=${encodeURIComponent(e instanceof Error ? e.message : String(e))}`; }
    }
    if (slot === "google") return `redirect:/admin?m=${encodeURIComponent("Google connected.")}`;
    // Write-back (beta): the consent asked from a space's "Turn on write-back"; turn it on now.
    if (slot === WB_SLOT) {
      const key = st.pending?.startsWith("wb:") ? st.pending.slice(3) : "";
      if (!this.writeback || !key) return `redirect:/admin?m=${encodeURIComponent("Google write-back access stored.")}`;
      try { const r = await this.writeback.enable(key); return `redirect:/admin?m=${encodeURIComponent(r.dest ? `Write-back is on. The space is copied to the Drive folder "${r.dest.name}".` : "Write-back access stored. Turn write-back on again.")}`; }
      catch (e) { return `redirect:/admin?m=${encodeURIComponent(e instanceof Error ? e.message : String(e))}`; }
    }
    return p === "ms" ? `OneDrive connected (drive type ${info.drive_type}).` : "Connected.";
  }

  oauthStatus() {
    return this.ctx.storage.sql.exec<{ provider: string; info: string; connected_at: string }>(`SELECT provider, info, connected_at FROM d_oauth`).toArray()
      .map((r) => ({ provider: r.provider, connected_at: r.connected_at, info: JSON.parse(r.info) }));
  }

  /** A fresh access token for one sync. Microsoft rotates refresh tokens, so store the new one. */
  private async accessToken(p: Provider, slot: string = p): Promise<{ access: string; expiresIn: number; info: any }> {
    const r = this.ctx.storage.sql.exec<{ refresh_token: string; info: string }>(`SELECT refresh_token, info FROM d_oauth WHERE provider = ?`, slot).toArray()[0];
    if (!r) throw new Error(`${slot} is not connected`);
    const t = await refresh(this.env, p, r.refresh_token);
    // Only over the token this refresh started from: a grant stored meanwhile (a new consent) is not overwritten.
    if (t.refresh_token && t.refresh_token !== r.refresh_token) this.ctx.storage.sql.exec(`UPDATE d_oauth SET refresh_token = ? WHERE provider = ? AND refresh_token = ?`, t.refresh_token, slot, r.refresh_token);
    return { access: t.access_token, expiresIn: t.expires_in ?? 3600, info: JSON.parse(r.info) };
  }
  private kvGet<T>(k: string): T | undefined {
    const v = this.ctx.storage.sql.exec<{ v: string }>(`SELECT v FROM d_kv WHERE k = ?`, k).toArray()[0]?.v;
    return v === undefined ? undefined : (JSON.parse(v) as T);
  }
  private kvSet(k: string, v: unknown) { this.ctx.storage.sql.exec(`INSERT OR REPLACE INTO d_kv (k, v) VALUES (?, ?)`, k, JSON.stringify(v)); }

  /** The alarm: whatever the rows say is due (src/wake.ts). */
  private alarmRunning = 0;   // while > 0 the alarm that woke us is spent and the next is set only at the end

  async alarm(): Promise<void> {
    this.wake.fired();
    this.alarmRunning++;
    // Never throws: the rows say what is left, and the alarm they imply is set in `finally`.
    try {
      // Credentials first and on their own: a revoke whose Archil delete failed is retried here, and neither a slow
      // nor a failing Drive tick may hold it up. Then the product's folders (one change-feed read for all of them),
      // then whatever the folder rows say is left.
      const creds = this.credRec.run().catch(() => {});
      if (this.folders.hasFolders()) await this.folders.tick().catch((e) => console.log(`tick: ${e instanceof Error ? e.message : String(e)}`.slice(0, 300)));
      // Write-back rounds run on their own (an upload can take minutes); each holds a lease in its row.
      if (this.writeback) this.ctx.waitUntil(this.writeback.tick().catch(() => {}));
      await Promise.all([creds, this.folderRec.run().catch(() => {})]);
      await this.access.audit().catch(() => {});
      // After the folder tick and the reconcile passes, so the conditions see this tick's rows. Never throws.
      await this.alerts.run();
    } catch (e) {
      console.log(`alarm: ${e instanceof Error ? e.message : String(e)}`.slice(0, 300));
    } finally {
      this.alarmRunning--;
      this.wake.sync();
    }
  }

  /** Access model's disconnect: revoke the Google grant (Google ends every token of this client with it) and forget
   *  every Google slot. Folders and tokens are deleted by Access.disconnect(). */
  async revokeGoogleGrant(): Promise<string> {
    const rows = this.ctx.storage.sql.exec<{ provider: string; refresh_token: string }>(`SELECT provider, refresh_token FROM d_oauth WHERE provider LIKE 'google%'`).toArray();
    let out = rows.length ? "" : "no Google grant stored";
    for (const r of rows) {
      const res = await fetch("https://oauth2.googleapis.com/revoke", { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" },
        body: new URLSearchParams({ token: r.refresh_token }).toString() });
      // 200: revoked. 400: Google no longer knows the token (revoked or expired already). Anything else (5xx, 429):
      // not revoked, so the grant is kept and the reconcile tries again.
      if (res.status !== 200 && res.status !== 400) throw new Error(`Google revoke: HTTP ${res.status}; retried`);
      out += `${out ? "; " : ""}${r.provider}: revoke HTTP ${res.status}`;
    }
    this.ctx.storage.sql.exec(`DELETE FROM d_oauth WHERE provider LIKE 'google%'`);
    this.ctx.storage.sql.exec(`DELETE FROM d_kv WHERE k LIKE 'google%'`);
    return out;
  }

  /** /admin/api/* (admin token) and /r/* (any valid token). Errors say what happened and what to do next. */
  async accessRoute(req: Request, u: URL): Promise<Response> {
    const J = (x: unknown, status = 200) => Response.json(x, { status, headers: { "cache-control": "no-store" } });
    try {
      if (u.pathname === "/r/status" && req.method === "GET") return J(await this.access.readerStatus(req));
      if (u.pathname === "/r/connect" && req.method === "POST") return J(await this.access.connect(req));
      if (u.pathname === "/r/release" && req.method === "POST") return J(await this.access.release(req));
      if (u.pathname === "/r/pair" && req.method === "POST") return J(this.access.pairStart(await req.json().catch(() => ({})) as any, req.headers.get("cf-connecting-ip") ?? "",
        { country: req.headers.get("x-d2d-country") ?? "", network: req.headers.get("x-d2d-network") ?? "" }));
      if (!u.pathname.startsWith("/admin/api/")) return J({ error: "Not found.", next: "Use the command from the admin page." }, 404);
      const adminHash = await this.access.requireAdmin(req);
      const body = req.method === "POST" ? await req.json().catch(() => ({})) as any : {};
      const caller = this.access.adminCaller(req);
      if (u.pathname === "/admin/api/state" && req.method === "GET")
        return J({ ...this.access.state(), writeback: this.writeback ? this.writeback.view() : null, me: { email: caller }, admins: this.access.admins() });
      if (u.pathname === "/admin/api/admins" && req.method === "GET") return J({ admins: this.access.admins() });
      if (u.pathname === "/admin/api/admins" && req.method === "POST") return J(this.access.addAdmin(String(body.email ?? ""), caller));
      if (u.pathname === "/admin/api/admins/remove" && req.method === "POST") return J(this.access.removeAdmin(String(body.email ?? "")));
      if (u.pathname === "/admin/api/ledger" && req.method === "GET") {
        const now = Date.now();
        return J({ ...this.access.ledger(), build: this.env.DS_BUILD ?? null, version: this.env.CF_VERSION?.id ?? null, now, alarm: await this.ctx.storage.getAlarm(), due: this.wake.due(now), alarmRunning: this.alarmRunning > 0, ...this.ext.ledger?.() });
      }
      if (u.pathname === "/admin/api/alerts" && req.method === "GET") return J(this.alerts.view());
      if (req.method !== "POST") return J({ error: "Not found.", next: "Reload the page." }, 404);
      if (u.pathname === "/admin/api/alerts/emails") return J(this.alerts.setEmails(body.emails));
      if (u.pathname === "/admin/api/alerts/webhooks") return J(await this.alerts.addWebhook(String(body.url ?? "")));
      if (u.pathname === "/admin/api/alerts/test") return J(await this.alerts.test());
      const wh = /^\/admin\/api\/alerts\/webhooks\/(wh_[0-9a-f]{16})\/(rotate|enable|disable|remove)$/.exec(u.pathname);
      if (wh) return J(wh[2] === "rotate" ? this.alerts.rotate(wh[1]) : wh[2] === "remove" ? this.alerts.removeWebhook(wh[1]) : this.alerts.setEnabled(wh[1], wh[2] === "enable"));
      if (u.pathname === "/admin/api/connect") return J({ url: await this.oauthLink("google", "google", undefined, "admin") });
      if (u.pathname === "/admin/api/folders") {
        try { return J(await this.access.addFolder(String(body.link ?? "").trim())); }
        catch (e) {
          const msg = e instanceof Error ? e.message : String(e);
          if (/invalid_grant|not connected/.test(msg)) return J({ consent: await this.oauthLink("google", "google", String(body.link ?? ""), "admin") });
          throw new AccessError(400, "folder", msg, /link/.test(msg) ? "Copy the folder's link from Drive (Share, Copy link) and paste it." : "Fix that in Drive, then add the folder again.");
        }
      }
      let m = new RegExp(`^/admin/api/folders/(${FOLDER_KEY_SEGMENT})/remove$`).exec(u.pathname);
      if (m) return J(this.access.removeFolder(m[1], body.confirm === undefined ? undefined : String(body.confirm)));
      if (u.pathname === "/admin/api/spaces" && req.method === "POST") return J(await this.access.addSpace(String(body.name ?? "")));
      m = new RegExp(`^/admin/api/spaces/(${FOLDER_KEY_SEGMENT})/writeback$`).exec(u.pathname);
      if (m) return J(await this.writebackRoute(m[1], String(body.action ?? "")));
      if (u.pathname === "/admin/api/tokens") return J(await this.access.createToken(body, adminHash, caller));
      m = new RegExp(`^/admin/api/tokens/(${TOKEN_ID})/revoke$`).exec(u.pathname);
      if (m) return J(await this.access.revoke(m[1]));
      m = new RegExp(`^/admin/api/tokens/(${TOKEN_ID}|admin)/sessions/([0-9a-f]{8})/end$`).exec(u.pathname);
      if (m && req.method === "POST") return J(await this.access.endSession(m[1], m[2]));
      if (u.pathname === "/admin/api/disconnect") return J(await this.access.disconnect());
      return J({ error: "Not found.", next: "Reload the page." }, 404);
    } catch (e) {
      if (e instanceof AccessError) return J(e.json(), e.status);
      return J({ error: redactUrls(e instanceof Error ? e.message : String(e)).slice(0, 300), next: "Try again in a minute. If it keeps failing, the service needs a look." }, 500);
    }
  }

  /** POST /admin/api/spaces/:key/writeback {action}: "on" (answers a consent link when the drive.file grant is
   *  missing), "off", "now", or "allow-deletes" (one round may make the deletions it held back). */
  private async writebackRoute(key: string, action: string): Promise<Record<string, unknown>> {
    if (!this.writeback) throw new AccessError(404, "beta-off", "Write-back to Drive is a beta that is off on this deploy.", "Set DS_BETA_WRITEBACK=1 on the Worker to try it.");
    try {
      if (action === "on") return { ok: true, ...(await this.writeback.enable(key)) };
      if (action === "off") { this.writeback.disable(key); return { ok: true }; }
      if (action === "now" || action === "allow-deletes") { this.writeback.syncNow(key, action === "allow-deletes"); return { ok: true }; }
    } catch (e) {
      if (isWbError(e)) throw new AccessError(400, "writeback", e.message, "Fix that, then try again.");
      if (/invalid_grant/.test(String(e))) return { consent: await this.oauthLink("google", WB_SLOT, `wb:${key}`, "admin") };
      throw e;
    }
    throw new AccessError(400, "action", "action: on, off, now or allow-deletes.", "Reload the page.");
  }

  private controlBase() { return controlBaseFor(this.env.ARCHIL_REGION || "aws-us-east-1"); }

  async fetch(req: Request): Promise<Response> {
    // Whatever a request changed, the alarm follows the rows afterwards (and a request is how a fresh object
    // first learns its alarm is unknown).
    try { return await this.fetchInner(req); } finally { this.wake.sync(); }
  }

  private async fetchInner(req: Request): Promise<Response> {
    const u = new URL(req.url);
    if (u.pathname === "/admin" && req.method === "GET") {
      return new Response(renderAdminPage(this.env.PUBLIC_BASE), { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store",
        "content-security-policy": CSP, "referrer-policy": "no-referrer" } });
    }
    if (u.pathname === "/r/build" && req.method === "GET") {
      return Response.json({ object: this.env.CF_VERSION?.id ?? null, build: this.env.DS_BUILD ?? null, pyz: await pyzSha16() },
        { headers: { "cache-control": "no-store" } });
    }
    if (u.pathname.startsWith("/admin/api/") || u.pathname === "/r/status" || u.pathname === "/r/connect" || u.pathname === "/r/release" || u.pathname === "/r/pair") {
      if (this.ext.routes) { const r = await this.ext.routes(this, req, u); if (r) return r; }
      return await this.accessRoute(req, u);
    }
    if (this.ext.routes) { const r = await this.ext.routes(this, req, u); if (r) return r; }
    return Response.json({ error: "not found" }, { status: 404 });
  }

  /** For a test build's routes (src/dev/): the object's key-value rows. */
  kv<T>(k: string): T | undefined { return this.kvGet<T>(k); }
  setKv(k: string, v: unknown | undefined) { if (v === undefined) this.ctx.storage.sql.exec(`DELETE FROM d_kv WHERE k = ?`, k); else this.kvSet(k, v); }
  /** For a test build's routes: an exec client on the service's disk, read-only. */
  readonlyExec(): ExecClient { return new ExecClient({ apiKey: this.env.ARCHIL_API_KEY, controlBase: this.controlBase(), diskId: this.env.ARCHIL_DISK_ID, mode: "readonly" }); }
}

function stub(env: Env) {
  return env.SPIKE.get(env.SPIKE.idFromName("spike"), { locationHint: "enam" }) as unknown as DurableObjectStub<Service>;
}

const text = (body: string) => new Response(body, { headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" } });

/** The Worker: the connect command and its two programs, the OAuth callback, then the object. withMcp puts the MCP
 *  server and /me in front of it. */
export function createWorker(ext: WorkerExtensions = {}) {
  const site = {
    async fetch(req: Request, env: Env): Promise<Response> {
      const u = new URL(req.url);
      // The one command (public: it holds no secret; the token comes from the person's own paste).
      if (req.method === "GET" && u.pathname === "/get") return text(GET_SH.replace("__BASE__", env.PUBLIC_BASE));
      if (req.method === "GET" && u.pathname === "/r/connect.py") return text(CONNECT_PY);
      if (req.method === "GET" && u.pathname === "/r/drive2disk-cli.py") return text(CLI_PY);
      if (req.method === "GET" && u.pathname === "/") return new Response(null, { status: 302, headers: { location: "/admin" } });
      // Which code is live (public: version IDs and a build hash, nothing secret). npm run deploy polls this until the
      // Durable Object runs the version it just uploaded.
      if (req.method === "GET" && u.pathname === "/r/build") {
        const inner = await (await stub(env).fetch(new Request(req.url))).json() as Record<string, unknown>;
        return Response.json({ worker: env.CF_VERSION?.id ?? null, ...inner }, { headers: { "cache-control": "no-store" } });
      }
      const m = /^\/oauth\/(google|ms)\/callback$/.exec(u.pathname);
      if (m) {
        const code = u.searchParams.get("code"), state = u.searchParams.get("state");
        const page = (msg: string, status = 200) => new Response(`<!doctype html><meta charset=utf-8><title>drive2disk</title><p>${msg.replace(/</g, "&lt;")}</p><p><a href="/admin">Back to the admin page</a>, or close this tab.</p>`,
          { status, headers: { "content-type": "text/html; charset=utf-8" } });
        if (!code || !state) return page(`Not connected: ${u.searchParams.get("error") ?? "no code"} ${u.searchParams.get("error_description") ?? ""}`, 400);
        try {
          const msg = await stub(env).oauthCallback(m[1] as Provider, code, state);
          if (/^redirect:\/admin\b/.test(msg)) return new Response(null, { status: 303, headers: { location: msg.slice("redirect:".length) } });
          return page(msg);
        } catch (e) { return page(`Not connected: ${e instanceof Error ? e.message : e}`, 400); }
      }
      if (ext.routes) { const r = await ext.routes(req, env); if (r) return r; }
      // The admin token's hash, read from this request's env (a replaced secret is seen here at once).
      const fwd = new Request(req);
      // Where the request came from, as Cloudflare saw it: always set here, so a client's own values never pass through.
      const cf = (req as unknown as { cf?: { country?: string; asOrganization?: string } }).cf;
      fwd.headers.set("x-d2d-country", cf?.country ?? "");
      fwd.headers.set("x-d2d-network", cf?.asOrganization ?? "");
      fwd.headers.set(ADMIN_HASH_HEADER, env.DS_ADMIN_TOKEN && env.DS_ADMIN_TOKEN.length >= 20 ? await sha256(env.DS_ADMIN_TOKEN) : "-");
      return stub(env).fetch(fwd);
    },
  };
  return withMcp<Env>(site, backend, ext.meRoute);
}

// The stub's RPC types are deep (TS2589): the backend is typed by McpBackend, not inferred through the stub.
const backend = (env: Env): McpBackend => {
  const s = stub(env) as unknown as Record<"mcpMine" | "meIsAdmin" | "mcpEnrol" | "meEnvTokens" | "meCreateEnv" | "meRefreshEnv" | "meRevokeEnv" | "mePair" | "mePairInfo" | "meEndMachine", (...a: any[]) => Promise<any>>;
  return { mine: (e) => s.mcpMine(e), isAdmin: (e) => s.meIsAdmin(e), enrol: (e, g) => s.mcpEnrol(e, g), envTokens: (e) => s.meEnvTokens(e), createEnv: (e, g, l) => s.meCreateEnv(e, g, l),
    refreshEnv: (e, id) => s.meRefreshEnv(e, id), revokeEnv: (e, id) => s.meRevokeEnv(e, id), pair: (e, p, o) => s.mePair(e, p, o),
    pairInfo: (e, p) => s.mePairInfo(e, p), endMachine: (e, t, x) => s.meEndMachine(e, t, x) };
};
/** base64url without padding. */
function b64u(b: Uint8Array): string { return btoa(String.fromCharCode(...b)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""); }
