/**
 * Sign-in by identity and the MCP endpoint.
 *
 * The Worker is an OAuth 2.1 authorization server for MCP clients (@cloudflare/workers-oauth-provider: /oauth/token,
 * /oauth/register, /.well-known/*), and an OIDC client of a Cloudflare Access for SaaS app, which signs the person in
 * (one-time PIN to their email, or any identity provider the Access app allows). Access is not in front of any route:
 * the one command, the machine endpoints and the admin page work as before.
 *
 *   MCP client -> /authorize (consent: this client, this redirect host) -> Access sign-in -> /access/callback
 *     -> id_token checked (signature, issuer, audience, nonce, expiry) -> grant for that email -> MCP access token
 *   /mcp (Bearer) -> status | connect_this_machine, as that email
 *
 * What an email may reach is the grants the admin made for it (src/access.ts, owner). No secret passes through an
 * agent. A machine with no token shows a pairing ID (its own secret stays on it); connect_this_machine with that ID
 * approves it for one session (at most 24 h, not renewed by key), optionally for some of the folders. Without an ID it
 * returns the steps and a command with no token in it. The person, signed in at /me, can approve a pairing ID too (a
 * machine approved there may keep itself connected). The person, signed in at /me
 * (the same Access app), mints an environment token and puts it in the environment's settings themselves (a Claude
 * Code cloud network secret, which the egress proxy adds to requests and the sandbox never holds; or an Amp orb's
 * DRIVE2DISK_TOKEN), and can refresh or revoke it there. /me also gives a one-time command for their own computer.
 * Without the Access settings (ACCESS_* and OAUTH_KV) this layer is off and every request goes to the site as before.
 */
import { ADMIN_EMAIL_HEADER, normPairId } from "./access";
import { esc, page, mePage, type Grant } from "./me-page";
import { AuthorizationError, CimdFetchError, OAuthProvider, authorizationErrorRedirect, type ConsentDescription, type OAuthHelpers } from "@cloudflare/workers-oauth-provider";

export interface McpEnv {
  PUBLIC_BASE: string;
  OAUTH_KV?: KVNamespace;
  /** The Access team domain, e.g. example.cloudflareaccess.com (a var). */
  ACCESS_TEAM_DOMAIN?: string;
  /** The Access for SaaS (OIDC) app's client id and secret (wrangler secret put). */
  ACCESS_CLIENT_ID?: string;
  ACCESS_CLIENT_SECRET?: string;
  OAUTH_PROVIDER?: OAuthHelpers;
}

/** What the MCP tools ask of the service, as the signed-in email. */
export type Result<T> = ({ ok: true } & T) | { ok: false; error: string; code: string; next: string };
export interface EnvToken { id: string; name: string; grant: string; created_at: string; last_used_at: string | null; status: string; machines: Grant["machines"] }
export interface McpBackend {
  mine(email: string): Promise<Grant[]>;
  isAdmin(email: string): Promise<boolean>;
  envTokens(email: string): Promise<EnvToken[]>;
  createEnv(email: string, grant: string | undefined, label: string): Promise<Result<{ id: string; name: string; token: string }>>;
  refreshEnv(email: string, id: string): Promise<Result<{ id: string; name: string; token: string }>>;
  revokeEnv(email: string, id: string): Promise<Result<{ revoked: boolean }>>;
  enrol(email: string, grant?: string): Promise<{ ok: true; grant: { id: string; name: string }; command: string; expires_at: string } | { ok: false; error: string; code: string; next: string }>;
  pair(email: string, pairing: string, opts: { grant?: string; folders?: unknown; keep?: boolean }): Promise<Result<Paired>>;
  pairInfo(email: string, pairing: string): Promise<Result<PairInfo>>;
  endMachine(email: string, tokenId: string, session: string): Promise<Result<{ ended: string[] }>>;
}
export interface PairInfo { pairing: string; machine: string | null; asked_s_ago: number; expires_in_s: number; country: string | null; network: string | null }
export interface Paired { pairing: string; machine: string | null; asked_s_ago: number; grant: { id: string; name: string }; folders: string[]; renews: boolean; session_hours: number; collect_by: string }

const SCOPE = "drive2disk";
const b64url = (b: ArrayBuffer | Uint8Array) => btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const fromB64url = (s: string) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4)), (c) => c.charCodeAt(0));
const random = (n = 32) => b64url(crypto.getRandomValues(new Uint8Array(n)));

export function mcpEnabled(env: McpEnv) { return !!(env.OAUTH_KV && env.ACCESS_TEAM_DOMAIN && env.ACCESS_CLIENT_ID && env.ACCESS_CLIENT_SECRET); }

let built: { base: string; p: OAuthProvider<any> } | null = null;

/** Every response says its content type is the one to use (D2D-12). A response whose headers cannot be changed is
 *  copied; an upgrade (101) is left alone. */
function nosniff(r: Response): Response {
  if (r.status === 101 || r.headers.has("x-content-type-options")) return r;
  try { r.headers.set("x-content-type-options", "nosniff"); return r; }
  catch { const c = new Response(r.body, r); c.headers.set("x-content-type-options", "nosniff"); return c; }
}
/** The /me page's policy: its own inline script and style, calls to itself only, nothing framed or loaded. */
const ME_CSP = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; form-action 'self'; base-uri 'none'; frame-ancestors 'none'";

/** /admin/api/* for a person signed in at /me: the request goes on with ADMIN_EMAIL_HEADER set to their email (the
 *  service checks it against its admin list). Never from a client: the header is deleted from every request first.
 *  A request that brings a token is the token's. A change (POST) must come from this site's own page (Origin); the
 *  sign-in cookie is SameSite=Strict as well. A QA-route sign-in is never an admin. */
async function adminIdentity(req: Request, env: McpEnv): Promise<Request> {
  const u = new URL(req.url);
  if (!req.headers.has(ADMIN_EMAIL_HEADER) && !u.pathname.startsWith("/admin/api/")) return req;
  const r = new Request(req);
  r.headers.delete(ADMIN_EMAIL_HEADER);
  if (!u.pathname.startsWith("/admin/api/") || !mcpEnabled(env) || r.headers.get("x-drive2disk-token") || r.headers.get("authorization")) return r;
  const sess = await meSession(env, r);
  if (!sess || sess.qa) return r;
  if (r.method !== "GET" && r.method !== "HEAD" && r.headers.get("origin") !== new URL(env.PUBLIC_BASE).origin) return r;
  r.headers.set(ADMIN_EMAIL_HEADER, sess.email);
  return r;
}

/** The site, with sign-in and /mcp in front of it when Access is configured. */
/** A route under /me that a test build adds (src/dev/qa-signin.ts). It is given a way to make a /me session cookie;
 *  null means "not mine". Production adds none. */
export type MeRoute<E> = (req: Request, env: E, session: (email: string, flags: { qa?: boolean }) => Promise<string>) => Promise<Response | null>;

export function withMcp<E extends McpEnv>(site: { fetch(req: Request, env: E, ctx: ExecutionContext): Promise<Response> }, backend: (env: E) => McpBackend, meRoute?: MeRoute<E>) {
  return {
    async fetch(req: Request, env: E, ctx: ExecutionContext): Promise<Response> {
      req = await adminIdentity(req, env);
      if (!mcpEnabled(env)) return nosniff(await site.fetch(req, env, ctx));
      if (!built || built.base !== env.PUBLIC_BASE) built = { base: env.PUBLIC_BASE, p: provider(env.PUBLIC_BASE, site, backend, meRoute) };
      return nosniff(await built.p.fetch(req, env, ctx));
    },
  };
}

function provider<E extends McpEnv>(base: string, site: { fetch(req: Request, env: E, ctx: ExecutionContext): Promise<Response> }, backend: (env: E) => McpBackend, meRoute?: MeRoute<E>) {
  return new OAuthProvider<E>({
    apiRoute: "/mcp",
    apiHandler: {
      async fetch(req: Request, env: E, ctx: ExecutionContext) {
        const email = (ctx as unknown as { props?: { email?: string } }).props?.email;
        if (!email) return new Response("no identity", { status: 401 });
        return mcp(req, email, backend(env));
      },
    },
    defaultHandler: {
      async fetch(req: Request, env: E, ctx: ExecutionContext) {
        const p = new URL(req.url).pathname;
        if (p === "/authorize") return authorize(req, env);
        if (p === "/access/callback") return callback(req, env);
        if (p === "/me" || p.startsWith("/me/")) return me(req, env, backend(env), meRoute as MeRoute<McpEnv> | undefined);
        // The admin page's "Sign in with Google": the same sign-in as /me, back to /admin.
        if (p === "/admin/signin" && req.method === "GET") return meLogin(env, "/admin");
        return site.fetch(req, env, ctx);
      },
    } as ExportedHandler<E>,
    authorizeEndpoint: "/authorize",
    tokenEndpoint: "/oauth/token",
    clientRegistrationEndpoint: "/oauth/register",
    clientIdMetadataDocumentEnabled: true,
    scopesSupported: [SCOPE],
    requiredScopes: [SCOPE],
    resourceMetadata: { resource: `${base}/mcp`, authorization_servers: [base], resource_name: "drive2disk" },
  });
}

// ------------------------------------------------------------------ sign-in

function consentPage(d: ConsentDescription, handle: string) {
  const name = esc(d.clientName);
  const origin = d.clientDomain ? `Published by <strong>${esc(d.clientDomain)}</strong>.` : "This app registered itself; its name is not verified.";
  return `<h1>Allow ${name} to use drive2disk for you?</h1>
<p>${origin} Access will be sent to <strong>${esc(d.redirectHost)}</strong>.</p>
${d.redirectIsLoopback ? `<p class="warn"><strong>This sends access to an app on your computer.</strong> Continue only if you just started signing in from it.</p>` : ""}
<p>It will see which folders are shared with you and which machines hold them, and can get one-time commands that connect a machine to them.</p>
<form method="post"><input type="hidden" name="handle" value="${esc(handle)}">
<div class="row"><button class="primary" name="decision" value="approve">Allow and sign in</button><button name="decision" value="deny">Deny</button></div></form>`;
}

function authError(e: unknown): Response {
  if (e instanceof AuthorizationError && e.redirectTo) return Response.redirect(e.redirectTo, 302);
  if (e instanceof AuthorizationError || e instanceof CimdFetchError) {
    const msg = e instanceof AuthorizationError ? e.description ?? "This sign-in could not be completed." : "This app could not be verified.";
    return page("Sign-in failed", `<h1>Sign-in failed</h1><p>${esc(String(msg))}</p><p>Start again from the app.</p>`, 400);
  }
  throw e;
}

async function authorize(req: Request, env: McpEnv): Promise<Response> {
  const oauth = env.OAUTH_PROVIDER!;
  try {
    if (req.method === "GET") {
      const request = await oauth.parseAuthRequest(req);
      const details = await oauth.describeConsent(request);   // first: a failed lookup leaves nothing in KV
      const consent = await oauth.beginConsent(request);
      return page(`Allow ${details.clientName}?`, consentPage(details, consent.handle), 200, consent.headers);
    }
    if (req.method !== "POST") return new Response("method not allowed", { status: 405 });
    const form = await req.formData();
    const handle = String(form.get("handle") ?? "");
    if (form.get("decision") !== "approve") {
      const denied = await oauth.denyConsent(req, handle);
      return new Response(null, { status: 302, headers: denied.headers });
    }
    const approved = await oauth.approveConsent(req, handle, { scope: [SCOPE] });
    const verifier = random(), nonce = random(16);
    const { state, headers } = await oauth.beginUpstream(approved.request, { data: { verifier, nonce }, headers: approved.headers });
    const oidc = await discovery(env);
    const q = new URLSearchParams({ client_id: env.ACCESS_CLIENT_ID!, response_type: "code", scope: "openid email profile", redirect_uri: `${env.PUBLIC_BASE}/access/callback`,
      state, nonce, code_challenge: b64url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier))), code_challenge_method: "S256" });
    headers.set("Location", `${oidc.authorization_endpoint}?${q}`);
    return new Response(null, { status: 302, headers });
  } catch (e) { return authError(e); }
}

async function callback(req: Request, env: McpEnv): Promise<Response> {
  const oauth = env.OAUTH_PROVIDER!;
  try {
    const u = new URL(req.url);
    const { request: original, data, headers } = await oauth.finishUpstream<{ verifier: string; nonce: string }>(req);
    const code = u.searchParams.get("code");
    if (u.searchParams.get("error") || !code) {
      headers.set("Location", authorizationErrorRedirect(original, "access_denied"));
      return new Response(null, { status: 302, headers });
    }
    const oidc = await discovery(env);
    const r = await fetch(oidc.token_endpoint, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded", accept: "application/json" },
      body: new URLSearchParams({ grant_type: "authorization_code", code, redirect_uri: `${env.PUBLIC_BASE}/access/callback`, client_id: env.ACCESS_CLIENT_ID!,
        client_secret: env.ACCESS_CLIENT_SECRET!, code_verifier: data.verifier }) });
    const tok = await r.json().catch(() => ({})) as { id_token?: string };
    if (!r.ok || !tok.id_token) return page("Sign-in failed", `<h1>Sign-in failed</h1><p>Cloudflare Access did not complete the sign-in (HTTP ${r.status}). Start again from the app.</p>`, 502);
    const claims = await verifyIdToken(tok.id_token, oidc, env.ACCESS_CLIENT_ID!, data.nonce);
    const email = String(claims.email ?? "").trim().toLowerCase();
    if (!email) return page("Sign-in failed", `<h1>Sign-in failed</h1><p>The sign-in did not say which email address it was for.</p>`, 400);
    const { redirectTo } = await oauth.completeAuthorization({ request: original, userId: email, metadata: {}, scope: original.scope, props: { email } });
    headers.set("Location", redirectTo);
    return new Response(null, { status: 302, headers });
  } catch (e) {
    if (e instanceof IdTokenError) return page("Sign-in failed", `<h1>Sign-in failed</h1><p>The sign-in could not be verified (${esc(e.message)}). Start again from the app.</p>`, 400);
    return authError(e);
  }
}

interface Oidc { issuer: string; authorization_endpoint: string; token_endpoint: string; jwks_uri: string }
let oidcCache: { key: string; at: number; v: Oidc } | null = null;
async function discovery(env: McpEnv): Promise<Oidc> {
  const key = `${env.ACCESS_TEAM_DOMAIN}/${env.ACCESS_CLIENT_ID}`;
  if (oidcCache && oidcCache.key === key && Date.now() - oidcCache.at < 3600_000) return oidcCache.v;
  // A team domain, or (local tests only) a full origin such as http://127.0.0.1:8790 for a stand-in OIDC server.
  const origin = env.ACCESS_TEAM_DOMAIN!.includes("://") ? env.ACCESS_TEAM_DOMAIN! : `https://${env.ACCESS_TEAM_DOMAIN}`;
  const r = await fetch(`${origin}/cdn-cgi/access/sso/oidc/${env.ACCESS_CLIENT_ID}/.well-known/openid-configuration`);
  if (!r.ok) throw new Error(`Access OIDC discovery failed: HTTP ${r.status}`);
  const v = await r.json() as Oidc;
  oidcCache = { key, at: Date.now(), v };
  return v;
}

class IdTokenError extends Error {}
let jwksCache: { uri: string; at: number; keys: JsonWebKey[] } | null = null;
async function verifyIdToken(jwt: string, oidc: Oidc, aud: string, nonce: string): Promise<Record<string, unknown>> {
  const parts = jwt.split(".");
  if (parts.length !== 3) throw new IdTokenError("malformed token");
  const header = JSON.parse(new TextDecoder().decode(fromB64url(parts[0]))) as { alg?: string; kid?: string };
  if (header.alg !== "RS256") throw new IdTokenError(`unexpected algorithm ${header.alg}`);
  const keyFor = async (fresh: boolean) => {
    if (fresh || !jwksCache || jwksCache.uri !== oidc.jwks_uri || Date.now() - jwksCache.at > 3600_000) {
      const r = await fetch(oidc.jwks_uri);
      if (!r.ok) throw new IdTokenError(`signing keys unavailable (HTTP ${r.status})`);
      jwksCache = { uri: oidc.jwks_uri, at: Date.now(), keys: ((await r.json()) as { keys: JsonWebKey[] }).keys };
    }
    return jwksCache.keys.find((k) => (k as { kid?: string }).kid === header.kid);
  };
  const jwk = (await keyFor(false)) ?? (await keyFor(true));
  if (!jwk) throw new IdTokenError("unknown signing key");
  const key = await crypto.subtle.importKey("jwk", jwk, { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"]);
  const ok = await crypto.subtle.verify("RSASSA-PKCS1-v1_5", key, fromB64url(parts[2]), new TextEncoder().encode(`${parts[0]}.${parts[1]}`));
  if (!ok) throw new IdTokenError("bad signature");
  const c = JSON.parse(new TextDecoder().decode(fromB64url(parts[1]))) as Record<string, unknown>;
  const now = Date.now() / 1000;
  if (c.iss !== oidc.issuer) throw new IdTokenError("wrong issuer");
  if (!(Array.isArray(c.aud) ? c.aud.includes(aud) : c.aud === aud)) throw new IdTokenError("wrong audience");
  if (typeof c.exp !== "number" || c.exp < now - 60) throw new IdTokenError("expired");
  if (c.nonce !== nonce) throw new IdTokenError("wrong nonce");
  // Grants are matched on the email, so an address the identity provider says it has not verified is refused (D2D-05).
  // A token without the claim is accepted: Access vouches for the identity providers it allows.
  if (c.email_verified === false || c.email_verified === "false") throw new IdTokenError("email not verified");
  // An audience list naming other parties must name this client as the one it was issued to.
  if (Array.isArray(c.aud) && c.aud.length > 1 && c.azp !== aud) throw new IdTokenError("wrong authorized party");
  return c;
}

// ------------------------------------------------------------------ MCP (streamable HTTP, JSON responses, stateless)

const PROTOCOLS = ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"];
const TOOLS = [
  {
    name: "status",
    title: "What is shared with me",
    description: "List the drive2disk folders shared with the signed-in person (read-only or writable), when that access ends, and which machines hold it now.",
    inputSchema: { type: "object", properties: {}, additionalProperties: false },
    annotations: { readOnlyHint: true },
  },
  {
    name: "connect_this_machine",
    title: "Connect a machine",
    description: "Connect a Linux machine (a Claude Code cloud sandbox, an Amp orb, a server) to the signed-in person's shared folders without any secret passing through this conversation. Call it without arguments for the steps: run `curl -fsSL <service>/get | sh` on the machine (as root or with sudo); with no token there it prints a pairing ID such as K7QX-2M4P. Then call this tool with that ID as `pairing`: it does not approve anything, it returns a link for the person to open and approve in their own browser (optionally `folders`: titles from status, ticked on that page to start with). Once they have approved it, the machine connects by itself within a few seconds; only if it was restarted meanwhile, run the same command again within 15 minutes. The ID is not a secret: it only lets in the machine that made it. Never ask the person to paste a token into the chat.",
    inputSchema: { type: "object", properties: {
      pairing: { type: "string", description: "The pairing ID the machine printed, e.g. K7QX-2M4P." },
      folders: { type: "array", items: { type: "string" }, description: "Folders to tick to start with on the approval page (titles from status). The person decides." },
    }, additionalProperties: false },
  },
];

type Rpc = { jsonrpc: "2.0"; id?: string | number | null; method?: string; params?: any };

async function mcp(req: Request, email: string, be: McpBackend): Promise<Response> {
  const base = new URL(req.url).origin;
  if (req.method !== "POST") return new Response(null, { status: 405, headers: { allow: "POST" } });
  let body: Rpc | Rpc[];
  try { body = await req.json(); } catch { return Response.json({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "Parse error" } }, { status: 400 }); }
  const msgs = Array.isArray(body) ? body : [body];
  const out = (await Promise.all(msgs.map((m) => one(m, base, email, be)))).filter((x) => x !== null);
  if (!out.length) return new Response(null, { status: 202 });
  return Response.json(Array.isArray(body) ? out : out[0], { headers: { "cache-control": "no-store" } });
}

async function one(m: Rpc, base: string, email: string, be: McpBackend): Promise<object | null> {
  if (!m || typeof m !== "object" || m.id === undefined || m.id === null) return null;   // a notification, or a response
  const ok = (result: object) => ({ jsonrpc: "2.0", id: m.id, result });
  const err = (code: number, message: string) => ({ jsonrpc: "2.0", id: m.id, error: { code, message } });
  try {
    switch (m.method) {
      case "initialize": {
        const asked = m.params?.protocolVersion;
        return ok({ protocolVersion: PROTOCOLS.includes(asked) ? asked : PROTOCOLS[PROTOCOLS.length - 1], capabilities: { tools: { listChanged: false } },
          serverInfo: { name: "drive2disk", title: "drive2disk", version: "1.0.0" },
          instructions: `Signed in as ${email}. drive2disk mounts Google Drive folders and shared spaces on Linux machines. Use status to see what is shared, and connect_this_machine to get the command that connects a machine. On a connected machine the folders are under ~/drive; \`drive2disk skill\` there prints a guide to working with them (what works, what does not), and \`drive2disk skill --install\` adds it as a Claude Code skill.` });
      }
      case "ping": return ok({});
      case "tools/list": return ok({ tools: TOOLS });
      case "tools/call": {
        const name = m.params?.name, args = m.params?.arguments ?? {};
        if (name === "status") return ok(text(statusText(email, await be.mine(email), await be.envTokens(email))));
        if (name === "connect_this_machine") {
          if (typeof args.pairing === "string" && args.pairing.trim()) {
            // An agent never approves: it hands the person a link to approve in their own browser (an agent can be told
            // which ID to approve by text it reads, so the person must see the machine and choose).
            const id = normPairId(args.pairing);
            if (!id) return ok({ ...text("That is not a pairing ID (it looks like K7QX-2M4P). Copy the ID the machine printed."), isError: true });
            return ok(text(approveLinkText(base, id, args.folders)));
          }
          return ok(text(setupText(base, email, await be.mine(email), await be.envTokens(email))));
        }
        return err(-32602, `Unknown tool: ${String(name)}`);
      }
      default: return err(-32601, `Method not found: ${String(m.method)}`);
    }
  } catch (e) {
    return err(-32603, `Internal error: ${e instanceof Error ? e.message : String(e)}`);
  }
}

const text = (t: string) => ({ content: [{ type: "text", text: t }] });

function setupText(base: string, email: string, gs: Grant[], envs: EnvToken[]): string {
  if (!gs.length) return `Signed in as ${email}. No folders are shared with this account. Ask the drive2disk admin to share folders with this email address.`;
  const host = new URL(base).host, live = envs.filter((e) => e.status === "active");
  return [
    `Signed in as ${email}. To connect this machine (nothing secret goes through this conversation):`,
    "",
    `1. On the machine, as root or a user with sudo, run (it holds no token):`,
    "",
    `   curl -fsSL ${base}/get | sh`,
    "",
    `   With no token there, it prints a pairing ID such as K7QX-2M4P and ends (exit code 3), leaving a waiter on the machine. The machine's own secret is never shown to you or the agent: the machine sends it only to the service.`,
    `2. Call connect_this_machine with pairing set to that ID: it gives you a link for the person to open and approve in their own browser (you cannot approve it). Pass folders to tick some of: ${gs.flatMap((g) => g.folders.map((f) => f.title)).join(", ")}.`,
    `3. Once they approve it, the machine connects by itself within a few seconds, and the folders appear under ~/drive (\`drive2disk status\`, \`drive2disk search <words>\`). Nothing needs to be run again. If the machine was restarted meanwhile, run the same command again within 15 minutes of the approval.`,
    "",
    `On the approval page the person chooses whether the machine stays connected: ticked, it stays connected until they or the admin end it, renewed every 3 days (by itself, unless a space it writes to is mounted: then by running sudo drive2disk reconnect); unticked (the default), one session of at most 24 hours.`,
    `For machines that must connect with nobody there (setup scripts, scheduled jobs), the person can instead create an environment token at ${base}/me and put it in the environment's settings themselves: a Claude Code cloud network secret for host ${host} (header Authorization, prefix Bearer), or an Amp orb's DRIVE2DISK_TOKEN. The same command then connects without pairing.`,
    live.length ? `Environment tokens already made: ${live.map((e) => `"${e.name}" (${e.machines.length} machine${e.machines.length === 1 ? "" : "s"})`).join(", ")}.` : "",
    "Never ask the person to paste a token into the chat.",
  ].filter((l, i, a) => l !== "" || a[i - 1] !== "").join("\n");
}

/** What connect_this_machine says for a pairing ID: the link for the person to approve it in their own browser. */
function approveLinkText(base: string, id: string, folders: unknown): string {
  const fs = (Array.isArray(folders) ? folders : typeof folders === "string" ? folders.split(",") : []).map((x) => String(x).trim()).filter(Boolean).slice(0, 20);
  const link = `${base}/me?pair=${encodeURIComponent(id)}${fs.map((f) => `&f=${encodeURIComponent(f)}`).join("")}`;
  return [
    `Not approved yet: only the person can approve a machine, in their own browser. Ask them to open this link:`,
    "",
    `   ${link}`,
    "",
    `The page shows pairing ${id}, the machine's name and the network it asked from, so they can check it is the machine they expect. They choose the folders${fs.length ? ` (${fs.join(", ")} are ticked to start with)` : ""} and whether the machine stays connected:`,
    `- "Keep this machine connected" ticked: it stays connected until they or the admin end it, renewed every 3 days (by itself, unless a space it writes to is mounted: then by running sudo drive2disk reconnect); they end it on their drive2disk page or the admin page.`,
    `- Unticked (the default): one session of at most 24 hours, then pair again.`,
    `Once they approve it, the machine connects by itself within a few seconds: check with \`ls ~/drive\` or \`drive2disk status\`. Only if it does not (the machine was restarted), run the same command again within 15 minutes of the approval: curl -fsSL ${base}/get | sh`,
  ].join("\n");
}

function statusText(email: string, gs: Grant[], envs: EnvToken[] = []): string {
  if (!gs.length) return `Signed in as ${email}. No folders are shared with this account. Ask the drive2disk admin to share folders with this email address.`;
  return [`Signed in as ${email}.`, ...gs.map((g) => {
    const fs = g.folders.map((f) => `  - ${f.title} (${f.kind === "space" ? "shared space" : "Drive folder"}, ${f.write ? "read and write" : "read-only"})`);
    const ms = g.machines.length ? g.machines.map((x) => `  - ${x.label ?? "machine"} ${x.session}: connected ${x.issued_at ?? "?"}, last seen ${x.seen_at ?? "not yet"}, holds ${x.folders.join(", ") || "nothing now"}${x.expires_at ? (x.renews === false ? `, ends ${x.expires_at} (one session, not renewed)` : `, renews before ${x.expires_at}`) : ""}`) : ["  - none yet"];
    const es = envs.filter((e) => e.grant === g.id).map((e) => `  - "${e.name}": ${e.status}, ${e.machines.length} machine${e.machines.length === 1 ? "" : "s"}, last used ${e.last_used_at ?? "never"}`);
    return [`\n"${g.name}" (grant ${g.id})${g.ends_at ? `, ends ${g.ends_at}` : ""}`, "Folders:", ...fs, "Machines:", ...ms, ...(es.length ? ["Environment tokens:", ...es] : [])].join("\n");
  })].join("\n");
}

// ------------------------------------------------------------------ /me: the signed-in person's own page

/** A signed cookie value (HMAC-SHA256, key derived from the Access client secret): payload.mac, both base64url. */
async function macKey(env: McpEnv) {
  const k = await crypto.subtle.importKey("raw", new TextEncoder().encode(env.ACCESS_CLIENT_SECRET!), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const d = await crypto.subtle.sign("HMAC", k, new TextEncoder().encode("drive2disk /me cookie v1"));
  return crypto.subtle.importKey("raw", d, { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
}
async function seal(env: McpEnv, v: object) {
  const p = b64url(new TextEncoder().encode(JSON.stringify(v)));
  return `${p}.${b64url(await crypto.subtle.sign("HMAC", await macKey(env), new TextEncoder().encode(p)))}`;
}
async function unseal<T extends { exp: number }>(env: McpEnv, raw: string | undefined): Promise<T | null> {
  if (!raw) return null;
  const [p, m] = raw.split(".");
  if (!p || !m) return null;
  try {
    if (!(await crypto.subtle.verify("HMAC", await macKey(env), fromB64url(m), new TextEncoder().encode(p)))) return null;
    const v = JSON.parse(new TextDecoder().decode(fromB64url(p))) as T;
    return v.exp > Date.now() ? v : null;
  } catch { return null; }
}
const cookieOf = (req: Request, name: string) => (req.headers.get("cookie") ?? "").split(/;\s*/).find((c) => c.startsWith(name + "="))?.slice(name.length + 1);
const SESSION = "__Host-d2d-me", LOGIN = "__Host-d2d-login";
const ME_HOURS = 8;
/** Where a sign-out is recorded, by a hash of the email (the cookie itself cannot be taken back: D2D-04). */
async function outKey(email: string) {
  return "me-out:" + b64url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(email)));
}
/** The signed-in person: a sealed session cookie with an email, issued after their last sign-out. */
async function meSession(env: McpEnv, req: Request): Promise<{ email: string; exp: number; iat?: number; qa?: boolean } | null> {
  const s = await unseal<{ email?: unknown; exp: number; iat?: number; qa?: boolean }>(env, cookieOf(req, SESSION));
  if (!s || typeof s.email !== "string" || !s.email) return null;
  const out = Number(await env.OAUTH_KV!.get(await outKey(s.email)) ?? 0);
  if (out && (s.iat ?? 0) <= out) return null;
  return { email: s.email, exp: s.exp, iat: s.iat, ...(s.qa === true ? { qa: true } : {}) };
}
const setCookie = (name: string, v: string, maxAge: number, sameSite = "Strict") => `${name}=${v}; Path=/; Secure; HttpOnly; SameSite=${sameSite}; Max-Age=${maxAge}`;

async function me(req: Request, env: McpEnv, be: McpBackend, meRoute?: MeRoute<McpEnv>): Promise<Response> {
  const u = new URL(req.url), base = env.PUBLIC_BASE;
  try {
    if (u.pathname === "/me/callback") return await meCallback(req, env);
    if (meRoute) {
      const r = await meRoute(req, env, async (email, flags) =>
        setCookie(SESSION, await seal(env, { email, ...(flags.qa ? { qa: true } : {}), iat: Date.now(), exp: Date.now() + ME_HOURS * 3600_000 }), ME_HOURS * 3600));
      if (r) return r;
    }
    const sess = await meSession(env, req);
    if (u.pathname === "/me" && req.method === "GET") {
      const target = meTarget(u);
      if (!sess) return await meLogin(env, target.path);
      let pending: { info?: PairInfo; error?: string; f: string[] } | undefined;
      if (target.pair) { const r = await be.pairInfo(sess.email, target.pair); pending = r.ok ? { info: r, f: target.f } : { error: `${r.error} ${r.next}`, f: [] }; }
      else if (u.searchParams.has("pair")) pending = { error: "That is not a pairing ID (it looks like K7QX-2M4P). Copy the ID the machine printed.", f: [] };
      const admin = !sess.qa && await be.isAdmin(sess.email).catch(() => false);
      return page("drive2disk: your access", mePage(base, sess.email, await be.mine(sess.email), await be.envTokens(sess.email), !!sess.qa, pending, admin), 200,
        new Headers({ "cache-control": "no-store", "x-frame-options": "DENY", "content-security-policy": ME_CSP, "referrer-policy": "no-referrer" }),
        { wide: true, right: `${admin ? `<a class="sm-link" href="/admin">Admin page</a>` : ""}<span class="mut small who">Signed in as <strong>${esc(sess.email)}</strong></span><form method="post" action="/me/logout"><button class="sm">Sign out</button></form>` });
    }
    if (u.pathname === "/me/signed-out" && req.method === "GET")
      return page("drive2disk: signed out", `<h1>Signed out</h1><p>You are signed out of this page on every browser.</p><p><a class="btn" href="/me">Sign in again</a></p>`, 200,
        new Headers({ "cache-control": "no-store", "x-frame-options": "DENY", "content-security-policy": ME_CSP }));
    // The page's actions: signed in, and sent by this page (same origin; the cookie is SameSite=Strict too).
    if (req.method !== "POST") return new Response("method not allowed", { status: 405 });
    if (req.headers.get("origin") !== new URL(base).origin) return Response.json({ error: "Open this page from the service itself." }, { status: 403 });
    if (u.pathname === "/me/logout") {
      // Every cookie issued to this email until now stops working, in this browser and any other (KV may take up to a
      // minute to reach other locations).
      if (sess) await env.OAUTH_KV!.put(await outKey(sess.email), String(Date.now()), { expirationTtl: ME_HOURS * 3600 + 120 });
      return new Response(null, { status: 303, headers: { location: "/me/signed-out", "set-cookie": setCookie(SESSION, "", 0) } });
    }
    if (!sess) return Response.json({ error: "Signed out: reload the page to sign in again." }, { status: 401 });
    const body = await req.json().catch(() => ({})) as { grant?: string; label?: string; pairing?: string; folders?: string[]; keep?: boolean; token?: string; session?: string };
    const answer = (r: Result<object>) => Response.json(r.ok ? r : { error: `${r.error} ${r.next}`.trim(), code: r.code }, { status: r.ok ? 200 : 400, headers: { "cache-control": "no-store" } });
    if (u.pathname === "/me/api/env") return answer(await be.createEnv(sess.email, body.grant, String(body.label ?? "")));
    if (u.pathname === "/me/api/code") return answer(await be.enrol(sess.email, body.grant));
    if (u.pathname === "/me/api/pair") return answer(await be.pair(sess.email, String(body.pairing ?? ""),
      { grant: body.grant, folders: Array.isArray(body.folders) ? body.folders.map(String) : undefined, keep: body.keep === true }));
    // End one of the person's own machines (a session of their grant or environment token).
    if (u.pathname === "/me/api/end") return answer(await be.endMachine(sess.email, String(body.token ?? ""), String(body.session ?? "")));
    // Token ids are plain (letters, digits, - and _): anything else is no token of theirs (D2D-13: no 500 on a bad %).
    let m = /^\/me\/api\/env\/([A-Za-z0-9_-]{1,64})\/refresh$/.exec(u.pathname);
    if (m) return answer(await be.refreshEnv(sess.email, m[1]));
    m = /^\/me\/api\/env\/([A-Za-z0-9_-]{1,64})\/revoke$/.exec(u.pathname);
    if (m) return answer(await be.revokeEnv(sess.email, m[1]));
    return new Response("not found", { status: 404 });
  } catch (e) {
    if (e instanceof IdTokenError) return page("Sign-in failed", `<h1>Sign-in failed</h1><p>The sign-in could not be verified (${esc(e.message)}). <a href="/me">Try again</a>.</p>`, 400);
    throw e;
  }
}

/** Where /me should land after sign-in: /me itself, or the approval of one pairing ID (rebuilt from its parts, so the
 *  address is always this page's own). */
function meTarget(u: URL): { path: string; pair: string | null; f: string[] } {
  const pair = normPairId(u.searchParams.get("pair"));
  const f = pair ? u.searchParams.getAll("f").map((x) => x.slice(0, 120)).slice(0, 20) : [];
  return { path: pair ? `/me?pair=${encodeURIComponent(pair)}${f.map((x) => `&f=${encodeURIComponent(x)}`).join("")}` : "/me", pair, f };
}

async function meLogin(env: McpEnv, next = "/me"): Promise<Response> {
  const state = random(16), nonce = random(16), verifier = random();
  const oidc = await discovery(env);
  const q = new URLSearchParams({ client_id: env.ACCESS_CLIENT_ID!, response_type: "code", scope: "openid email profile", redirect_uri: `${env.PUBLIC_BASE}/me/callback`,
    state, nonce, code_challenge: b64url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier))), code_challenge_method: "S256" });
  // Lax: the cookie must come back on the top-level redirect from Access.
  return new Response(null, { status: 302, headers: { location: `${oidc.authorization_endpoint}?${q}`, "set-cookie": setCookie(LOGIN, await seal(env, { state, nonce, verifier, next, exp: Date.now() + 600_000 }), 600, "Lax"), "cache-control": "no-store" } });
}

async function meCallback(req: Request, env: McpEnv): Promise<Response> {
  const u = new URL(req.url);
  const login = await unseal<{ state: string; nonce: string; verifier: string; next?: string; exp: number }>(env, cookieOf(req, LOGIN));
  const code = u.searchParams.get("code");
  if (!login || !code || u.searchParams.get("state") !== login.state)
    return page("Sign-in failed", `<h1>Sign-in failed</h1><p>This sign-in expired or was started in another browser. <a href="/me">Start again</a>.</p>`, 400);
  const oidc = await discovery(env);
  const r = await fetch(oidc.token_endpoint, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded", accept: "application/json" },
    body: new URLSearchParams({ grant_type: "authorization_code", code, redirect_uri: `${env.PUBLIC_BASE}/me/callback`, client_id: env.ACCESS_CLIENT_ID!, client_secret: env.ACCESS_CLIENT_SECRET!, code_verifier: login.verifier }) });
  const tok = await r.json().catch(() => ({})) as { id_token?: string };
  if (!r.ok || !tok.id_token) return page("Sign-in failed", `<h1>Sign-in failed</h1><p>Cloudflare Access did not complete the sign-in (HTTP ${r.status}). <a href="/me">Start again</a>.</p>`, 502);
  const claims = await verifyIdToken(tok.id_token, oidc, env.ACCESS_CLIENT_ID!, login.nonce);
  const email = String(claims.email ?? "").trim().toLowerCase();
  if (!email) return page("Sign-in failed", `<h1>Sign-in failed</h1><p>The sign-in did not say which email address it was for.</p>`, 400);
  const h = new Headers({ location: login.next === "/admin" ? "/admin" : meTarget(new URL(login.next ?? "/me", env.PUBLIC_BASE)).path, "cache-control": "no-store" });
  h.append("set-cookie", setCookie(SESSION, await seal(env, { email, iat: Date.now(), exp: Date.now() + ME_HOURS * 3600_000 }), ME_HOURS * 3600));
  h.append("set-cookie", setCookie(LOGIN, "", 0, "Lax"));
  return new Response(null, { status: 303, headers: h });
}



