/**
 * Sign-in and /mcp, end to end on this machine: the Worker under `wrangler dev --local`, a stand-in for the Access
 * for SaaS OIDC app (fake-oidc below), and an MCP client that registers itself (DCR), signs in with PKCE, consents,
 * and calls the tools. Also: the site's own routes still answer, and an id_token signed by another key is refused.
 *
 *   node test/mcp/local-e2e.mjs [outdir]
 *
 * Prints booleans, statuses and lengths only: no token, code or cookie value is printed.
 */
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { createHash, generateKeyPairSync, randomBytes, createSign } from "node:crypto";
import { writeFileSync, mkdirSync } from "node:fs";

const OUT = process.argv[2] ?? "test/out/mcp-local";
mkdirSync(OUT, { recursive: true });
const W = "http://127.0.0.1:8799", O = "http://127.0.0.1:8790", CID = "test-client", CSECRET = "test-secret-" + randomBytes(8).toString("hex");
const EMAIL = "someone@example.test", CB = "http://127.0.0.1:8791/cb";
const b64u = (b) => Buffer.from(b).toString("base64url");
const log = []; const say = (k, v) => { log.push([k, v]); console.log(`${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`); };

// ---------------------------------------------------------------- the stand-in Access OIDC app
const good = generateKeyPairSync("rsa", { modulusLength: 2048 }), evil = generateKeyPairSync("rsa", { modulusLength: 2048 });
const jwk = { ...good.publicKey.export({ format: "jwk" }), kid: "k1", alg: "RS256", use: "sig" };
const ISS = `${O}/cdn-cgi/access/sso/oidc/${CID}`;
const codes = new Map(); let signWith = good;
function idToken(claims) {
  const h = b64u(JSON.stringify({ alg: "RS256", kid: "k1", typ: "JWT" })), p = b64u(JSON.stringify(claims));
  const s = createSign("RSA-SHA256").update(`${h}.${p}`).sign(signWith.privateKey);
  return `${h}.${p}.${b64u(s)}`;
}
const oidc = createServer(async (req, res) => {
  const u = new URL(req.url, O);
  if (u.pathname === `/cdn-cgi/access/sso/oidc/${CID}/.well-known/openid-configuration`)
    return res.end(JSON.stringify({ issuer: ISS, authorization_endpoint: `${ISS}/authorization`, token_endpoint: `${ISS}/token`, jwks_uri: `${ISS}/jwks` }));
  if (u.pathname === `/cdn-cgi/access/sso/oidc/${CID}/jwks`) return res.end(JSON.stringify({ keys: [jwk] }));
  if (u.pathname === `/cdn-cgi/access/sso/oidc/${CID}/authorization`) {
    // The person signs in (one-time PIN) as EMAIL.
    const back = u.searchParams.get("redirect_uri");
    const ok = u.searchParams.get("client_id") === CID && [`${W}/access/callback`, `${W}/me/callback`].includes(back) && u.searchParams.get("code_challenge_method") === "S256";
    if (!ok) { res.statusCode = 400; return res.end("bad authorization request"); }
    const code = randomBytes(16).toString("hex");
    codes.set(code, { nonce: u.searchParams.get("nonce"), challenge: u.searchParams.get("code_challenge") });
    codes.get(code).back = back;
    res.statusCode = 302; res.setHeader("location", `${back}?code=${code}&state=${encodeURIComponent(u.searchParams.get("state"))}`); return res.end();
  }
  if (u.pathname === `/cdn-cgi/access/sso/oidc/${CID}/token` && req.method === "POST") {
    let body = ""; for await (const c of req) body += c;
    const f = new URLSearchParams(body), c = codes.get(f.get("code")); codes.delete(f.get("code"));
    const pkce = c && createHash("sha256").update(f.get("code_verifier") ?? "").digest("base64url") === c.challenge;
    if (!c || f.get("client_secret") !== CSECRET || f.get("client_id") !== CID || !pkce) { res.statusCode = 400; return res.end(JSON.stringify({ error: "invalid_grant" })); }
    const now = Math.floor(Date.now() / 1000);
    return res.end(JSON.stringify({ access_token: "x", token_type: "Bearer", id_token: idToken({ iss: ISS, aud: [CID], sub: "u1", email: EMAIL, nonce: c.nonce, iat: now, exp: now + 300 }) }));
  }
  res.statusCode = 404; res.end();
});
await new Promise((r) => oidc.listen(8790, "127.0.0.1", r));

// ---------------------------------------------------------------- the Worker
const vars = { PUBLIC_BASE: W, ACCESS_TEAM_DOMAIN: O, ACCESS_CLIENT_ID: CID, ACCESS_CLIENT_SECRET: CSECRET, DS_ADMIN_TOKEN: "local-admin-" + randomBytes(16).toString("hex"), ARCHIL_API_KEY: "unused", DS_QA_KEY: "local-qa-" + randomBytes(24).toString("hex") };
const dev = spawn("npx", ["wrangler", "dev", "src/dev/index.ts", "--local", "--port", "8799", "--ip", "127.0.0.1", ...Object.entries(vars).flatMap(([k, v]) => ["--var", `${k}:${v}`])], { stdio: ["ignore", "pipe", "pipe"], detached: true });
let devlog = ""; dev.stdout.on("data", (d) => devlog += d); dev.stderr.on("data", (d) => devlog += d);
const stop = () => { try { process.kill(-dev.pid, "SIGTERM"); } catch {} oidc.closeAllConnections?.(); oidc.close(); writeFileSync(`${OUT}/wrangler-dev.log`, devlog.replace(/(test-secret|local-admin|local-qa)-[0-9a-f]+/g, "$1-<redacted>")); };
for (let i = 0; ; i++) { try { await fetch(`${W}/get`); break; } catch { if (i > 120) { stop(); throw new Error("wrangler dev did not start"); } await new Promise((r) => setTimeout(r, 1000)); } }

// ---------------------------------------------------------------- an MCP client
const jar = new Map();
const keep = (res) => { for (const c of res.headers.getSetCookie?.() ?? []) { const [kv] = c.split(";"); const i = kv.indexOf("="); jar.set(kv.slice(0, i), kv.slice(i + 1)); } };
const cookie = () => [...jar].map(([k, v]) => `${k}=${v}`).join("; ");
const go = async (url, init = {}) => { const r = await fetch(url, { redirect: "manual", ...init, headers: { ...(init.headers ?? {}), cookie: cookie() } }); keep(r); return r; };
const results = {};
try {
  // The site, unchanged.
  results.get_sh = (await fetch(`${W}/get`)).status;
  results.admin_page = (await fetch(`${W}/admin`)).status;
  const st = await fetch(`${W}/r/status`); results.reader_status_without_token = [st.status, (await st.json().catch(() => ({}))).code];

  const un = await fetch(`${W}/mcp`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "initialize", params: {} }) });
  const wa = un.headers.get("www-authenticate") ?? "";
  results.mcp_unauthenticated = [un.status, /resource_metadata="/.test(wa)];
  const prm = await (await fetch(wa.match(/resource_metadata="([^"]+)"/)[1])).json();
  results.resource_metadata = { resource: prm.resource, authorization_servers: prm.authorization_servers, scopes: prm.scopes_supported };
  const as = await (await fetch(`${prm.authorization_servers[0]}/.well-known/oauth-authorization-server`)).json();
  results.as_endpoints = { authorize: as.authorization_endpoint, token: as.token_endpoint, register: as.registration_endpoint, pkce: as.code_challenge_methods_supported };
  const reg = await (await fetch(as.registration_endpoint, { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ client_name: "Local test client", redirect_uris: [CB], token_endpoint_auth_method: "none", grant_types: ["authorization_code", "refresh_token"], response_types: ["code"] }) })).json();
  results.registered = !!reg.client_id;

  async function signIn(label) {
    jar.clear();
    const verifier = b64u(randomBytes(32)), challenge = createHash("sha256").update(verifier).digest("base64url"), state = b64u(randomBytes(8));
    const q = new URLSearchParams({ response_type: "code", client_id: reg.client_id, redirect_uri: CB, scope: "drive2disk", state, code_challenge: challenge, code_challenge_method: "S256", resource: prm.resource });
    const consent = await go(`${as.authorization_endpoint}?${q}`);
    const html = await consent.text();
    const handle = html.match(/name="handle" value="([^"]+)"/)?.[1];
    const r = { consent_status: consent.status, consent_shows_client: html.includes("Local test client"), consent_shows_redirect_host: html.includes("127.0.0.1"), consent_warns_local_app: /app on your computer/.test(html), frame_denied: consent.headers.get("x-frame-options") };
    const approve = await go(as.authorization_endpoint, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" }, body: new URLSearchParams({ handle, decision: "approve" }) });
    const toAccess = approve.headers.get("location") ?? "";
    r.approve_redirects_to_access = approve.status === 302 && toAccess.startsWith(`${ISS}/authorization`);
    const back = await go(toAccess);                                   // the stand-in signs the person in
    const cb = await go(back.headers.get("location"));                 // /access/callback
    const toClient = cb.headers.get("location") ?? "";
    r.callback_status = cb.status;
    r.callback_redirects_to_client = toClient.startsWith(CB);
    if (!r.callback_redirects_to_client) { r.callback_body = (await cb.text()).replace(/<style>[\s\S]*?<\/style>/, "").replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").slice(0, 200); return { r }; }
    const cu = new URL(toClient);
    r.state_returned = cu.searchParams.get("state") === state;
    const tok = await (await fetch(as.token_endpoint, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ grant_type: "authorization_code", code: cu.searchParams.get("code"), redirect_uri: CB, client_id: reg.client_id, code_verifier: verifier, resource: prm.resource }) })).json();
    r.access_token = !!tok.access_token; r.refresh_token = !!tok.refresh_token; r.scope = tok.scope;
    return { r, tok };
  }

  const first = await signIn("good");
  results.sign_in = first.r;
  const rpc = async (id, method, params) => {
    const res = await fetch(`${W}/mcp`, { method: "POST", headers: { "content-type": "application/json", accept: "application/json, text/event-stream", authorization: `Bearer ${first.tok.access_token}` }, body: JSON.stringify({ jsonrpc: "2.0", id, method, params }) });
    return [res.status, await res.json().catch(() => null)];
  };
  const [is, init] = await rpc(1, "initialize", { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "t", version: "0" } });
  results.initialize = [is, init?.result?.protocolVersion, init?.result?.serverInfo?.name, (init?.result?.instructions ?? "").includes(EMAIL)];
  const note = await fetch(`${W}/mcp`, { method: "POST", headers: { "content-type": "application/json", authorization: `Bearer ${first.tok.access_token}` }, body: JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }) });
  results.notification = note.status;
  const [ls, list] = await rpc(2, "tools/list", {});
  results.tools = [ls, (list?.result?.tools ?? []).map((t) => t.name)];
  const [ss, status] = await rpc(3, "tools/call", { name: "status", arguments: {} });
  results.status_tool = [ss, status?.result?.content?.[0]?.text];
  const [cs, conn] = await rpc(4, "tools/call", { name: "connect_this_machine", arguments: {} });
  const ct = conn?.result?.content?.[0]?.text ?? "";
  results.connect_tool = { status: cs, holds_no_secret: !/ds[erkvp]_[A-Za-z0-9_-]{8,}/.test(ct), text: ct };

  // Pairing: a machine registers only its secret's hash and gets an ID; its secret then says "not approved yet".
  const secret = "dsp_" + randomBytes(24).toString("base64url");
  const pr = await fetch(`${W}/r/pair`, { method: "POST", headers: { "content-type": "application/json", "user-agent": "drive2disk/1" }, body: JSON.stringify({ hash: createHash("sha256").update(secret).digest("hex"), label: "e2e" }) });
  const pj = await pr.json().catch(() => ({}));
  const pend = await fetch(`${W}/r/status`, { headers: { "x-drive2disk-token": secret, "user-agent": "drive2disk/1" } });
  const pendj = await pend.json().catch(() => ({}));
  const badHash = await fetch(`${W}/r/pair`, { method: "POST", headers: { "content-type": "application/json", "user-agent": "drive2disk/1" }, body: JSON.stringify({ hash: "x" }) });
  // At most 5 machines from one network may wait at once; past that, asking is refused (nobody's pairing is pushed out).
  // A fresh test address each run (198.18.0.0/15): local storage keeps the last run's pairings for 10 minutes.
  const ip = `198.${18 + (randomBytes(1)[0] & 1)}.${randomBytes(1)[0]}.${randomBytes(1)[0]}`;
  const more = [];
  for (let i = 0; i < 6; i++) {
    const r = await fetch(`${W}/r/pair`, { method: "POST", headers: { "content-type": "application/json", "user-agent": "drive2disk/1", "cf-connecting-ip": ip }, body: JSON.stringify({ hash: createHash("sha256").update("dsp_" + randomBytes(24).toString("base64url")).digest("hex"), label: "flood" }) });
    more.push([r.status, (await r.json().catch(() => ({}))).code ?? "ok"]);
  }
  const still = await fetch(`${W}/r/status`, { headers: { "x-drive2disk-token": secret, "user-agent": "drive2disk/1" } });
  results.pair_limit = { from_one_network: more, first_pairing_still_waiting: (await still.json().catch(() => ({}))).code };
  const [aps, ap] = await rpc(5, "tools/call", { name: "connect_this_machine", arguments: { pairing: pj.pairing } });
  results.pairing = { start: [pr.status, /^[2-9A-HJ-NP-Z]{4}-[2-9A-HJ-NP-Z]{4}$/.test(pj.pairing ?? ""), pj.expires_in_s], pending: [pend.status, pendj.code, pendj.pairing === pj.pairing],
    bad_hash: badHash.status, tool_schema_has_pairing: !!(list?.result?.tools ?? []).find((t) => t.name === "connect_this_machine")?.inputSchema?.properties?.pairing,
    // The agent cannot approve: the tool hands back the person's approval link (browser-only approval).
    agent_gets_link: [aps, ap?.result?.isError !== true, (ap?.result?.content?.[0]?.text ?? "").includes(`/me?pair=${pj.pairing}`), /^Not approved yet/.test(ap?.result?.content?.[0]?.text ?? "")],
    setup_mentions_pairing: /pairing ID/.test(ct) };

  // /me?pair=ID while signed out: the sign-in comes back to the approval of that ID.
  jar.clear();
  const p1 = await go(`${W}/me?pair=${pj.pairing}`);
  const p2 = await go(p1.headers.get("location") ?? "");
  const p3 = await go(p2.headers.get("location"));                  // /me/callback
  results.me_pair_link = { first: p1.status, back_to: p3.headers.get("location"), keeps_id: p3.headers.get("location") === `/me?pair=${pj.pairing}` };
  const pEnd = await go(`${W}/me/api/end`, { method: "POST", headers: { "content-type": "application/json", origin: W }, body: JSON.stringify({ token: "nottheirs123", session: "abcd0123" }) });
  results.me_pair_link.end_someone_elses = [pEnd.status, (await pEnd.json().catch(() => ({}))).code];
  // /me: the person's own page, signed in through the same (stand-in) Access app.
  jar.clear();
  const m1 = await go(`${W}/me`);
  const toAccessMe = m1.headers.get("location") ?? "";
  const m2 = await go(toAccessMe);
  const m3 = await go(m2.headers.get("location"));                  // /me/callback
  const m4 = await go(`${W}/me`);
  const mePage = await m4.text();
  results.me = { first: m1.status, to_access: toAccessMe.startsWith(`${ISS}/authorization`) && toAccessMe.includes(encodeURIComponent(`${W}/me/callback`)),
    callback: m3.status, page: m4.status, shows_email: mePage.includes(EMAIL), says_no_folders: /No folders are shared/.test(mePage), frame_denied: m4.headers.get("x-frame-options") };
  // Admins by email: the /me sign-in opens the admin page only for someone on the admin list (src/access.ts).
  {
    const tokH = { "x-drive2disk-token": vars.DS_ADMIN_TOKEN, "content-type": "application/json" };
    const st = async (init = {}) => { const r = await go(`${W}/admin/api/state`, init); return [r.status, (await r.json().catch(() => ({})))]; };
    const [s0, j0] = await st();
    const spoof = await fetch(`${W}/admin/api/state`, { headers: { "x-d2d-admin-email": EMAIL } });          // no cookie, header from the client
    const add = await fetch(`${W}/admin/api/admins`, { method: "POST", headers: tokH, body: JSON.stringify({ email: EMAIL.toUpperCase() }) });
    const [s1, j1] = await st();
    const noOrigin = await go(`${W}/admin/api/admins`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ email: "x@example.com" }) });
    const withOrigin = await go(`${W}/admin/api/admins`, { method: "POST", headers: { "content-type": "application/json", origin: W }, body: JSON.stringify({ email: "colleague@example.com" }) });
    const listed = (await (await go(`${W}/admin/api/admins`)).json()).admins ?? [];
    const meAdmin = await (await go(`${W}/me`)).text();
    const rm = await fetch(`${W}/admin/api/admins/remove`, { method: "POST", headers: tokH, body: JSON.stringify({ email: EMAIL }) });
    const [s2, j2] = await st();
    const signin = await go(`${W}/admin/signin`);
    const sa = await go(signin.headers.get("location")); const sb = await go(sa.headers.get("location"));   // Access, then /me/callback
    results.admins_by_email = {
      not_on_list: [s0, j0.code], spoofed_header_without_cookie: spoof.status, token_adds: add.status,
      on_list: [s1, j1.me?.email === EMAIL, Array.isArray(j1.admins)], post_without_origin: noOrigin.status,
      post_with_origin: [withOrigin.status, (await withOrigin.json().catch(() => ({}))).added],
      added_by_email: listed.find((a) => a.email === "colleague@example.com")?.added_by === EMAIL,
      me_links_admin_page: meAdmin.includes('href="/admin"'),
      after_removal: [s2, j2.code], signin_goes_to_access: signin.status === 302 && (signin.headers.get("location") ?? "").startsWith(`${ISS}/authorization`),
      signin_comes_back_to_admin: [sb.status, sb.headers.get("location")],
    };
  }
  const noOrigin = await go(`${W}/me/api/env`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ label: "x" }) });
  const withOrigin = await go(`${W}/me/api/env`, { method: "POST", headers: { "content-type": "application/json", origin: W }, body: JSON.stringify({ label: "x" }) });
  results.me_api = { without_origin: noOrigin.status, with_origin: [withOrigin.status, (await withOrigin.json().catch(() => ({}))).code] };
  const mePair = await go(`${W}/me/api/pair`, { method: "POST", headers: { "content-type": "application/json", origin: W }, body: JSON.stringify({ pairing: pj.pairing }) });
  results.me_api.pair = [mePair.status, (await mePair.json().catch(() => ({}))).code];
  results.me.has_approve_form = /name="pair"/.test(mePage) || /No folders are shared/.test(mePage);   // the "Connect a machine" pairing-ID box
  // QA sign-in (src/qa-signin.ts): the wrong key is a 404 like no route; only @qa.drive2disk.invalid; the page says QA.
  const qa = (key, email) => fetch(`${W}/me/qa-signin`, { method: "POST", headers: { "content-type": "application/json", "x-qa-key": key }, body: JSON.stringify({ email }) });
  const qWrong = await qa("wrong-key-of-enough-length-000000000000", "a@qa.drive2disk.invalid");
  const qReal = await qa(vars.DS_QA_KEY, EMAIL);
  const qOk = await qa(vars.DS_QA_KEY, "tester@qa.drive2disk.invalid");
  const qCookie = (qOk.headers.get("set-cookie") ?? "").split(";")[0];
  const qPage = await fetch(`${W}/me`, { headers: { cookie: qCookie }, redirect: "manual" });
  await fetch(`${W}/admin/api/admins`, { method: "POST", headers: { "x-drive2disk-token": vars.DS_ADMIN_TOKEN, "content-type": "application/json" }, body: JSON.stringify({ email: "tester@qa.drive2disk.invalid" }) });
  results.qa_session_never_admin = (await fetch(`${W}/admin/api/state`, { headers: { cookie: qCookie } })).status;
  const qText = await qPage.text();
  for (let i = 0; i < 20 && !/"event":"qa-signin"/.test(devlog); i++) await new Promise((r) => setTimeout(r, 250));   // the log line arrives a little later
  results.qa_signin = { wrong_key: qWrong.status, real_person_email: qReal.status, qa_email: [qOk.status, !!qCookie], page: qPage.status,
    banner: /QA sign-in: this session was made by the test-only QA route/.test(qText), shows_qa_email: qText.includes("tester@qa.drive2disk.invalid"),
    logged: /"event":"qa-signin"/.test(devlog),
    page_script_parses: (() => { try { new Function(qText.split("<script>")[1].split("</script>")[0]); return true; } catch (e) { return String(e).slice(0, 120); } })() };
  const signedOut = await fetch(`${W}/me/api/env`, { method: "POST", headers: { "content-type": "application/json", origin: W }, body: "{}" });
  results.me_api.without_session = signedOut.status;
  const bad = await fetch(`${W}/mcp`, { method: "POST", headers: { "content-type": "application/json", authorization: "Bearer not-a-token" }, body: JSON.stringify({ jsonrpc: "2.0", id: 9, method: "tools/list" }) });
  results.mcp_bad_token = bad.status;

  signWith = evil;                                                  // an id_token signed by someone else's key
  const forged = await signIn("forged");
  results.forged_id_token = { callback_status: forged.r.callback_status, redirected_to_client: forged.r.callback_redirects_to_client, says: forged.r.callback_body?.match(/Sign-in failed.*?\)/)?.[0] };
} finally {
  stop();
  writeFileSync(`${OUT}/results.json`, JSON.stringify(results, null, 2));
}
console.log(JSON.stringify(results, null, 2));
process.exit(0);
