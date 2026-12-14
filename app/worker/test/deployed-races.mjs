#!/usr/bin/env node
/**
 * The Tear model's races, run against the deployed Worker and real Archil (Cloudflare's runtime has its own
 * timing: Durable Object input/output gates, alarms, restarts on deploy, isolates with an old secret).
 *
 * Each scenario fires real requests at chosen offsets, records when each was sent and answered, and then checks
 * the same invariants as test/tear/access.tear.ts, on real state:
 *   - no connect sent after a revoke (or a folder removal) had replied is handed that token's (or folder's) access;
 *   - once quiet: Archil's users on every folder disk are exactly the ledger's rows (by nickname), every row is
 *     justified, nothing is pending, every `dsf-` disk belongs to exactly one folder, and the alarm follows the rows.
 *
 *   NODE_USE_ENV_PROXY=1 node test/deployed-races.mjs <scenario> [trials]
 *     scenarios: check | revoke | remove | burst | faults | restart | names | endsession | keys | rotate | all
 *   env: BASE (default: wrangler.jsonc PUBLIC_BASE), ADMIN_TOKEN_FILE (default .secrets/ds-admin-token),
 *        OUT (directory for the JSON record; default: none), FOLDER (title of the folder used by `remove`),
 *        REDEPLOY (the shell command that redeploys the Worker at BASE, for the scenarios that restart it)
 *
 * The scenarios that inject faults or shorten sessions (faults, restart, and the ones that set session-ms) need the
 * test build (src/dev/index.ts) deployed at BASE with DS_TEST_FAULTS=1: the production Worker has no fault route. Run
 * them against a separate test Worker, never the production one.
 *
 * Never prints a token: reader tokens live in memory only and are revoked at the end of each trial; the admin
 * token is read from its file. Folder keys are written with their hash part masked.
 */
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { execFileSync } from "node:child_process";

const HERE = new URL("..", import.meta.url).pathname;
const BASE = process.env.BASE ?? /"PUBLIC_BASE":\s*"([^"]+)"/.exec(readFileSync(HERE + "wrangler.jsonc", "utf8"))[1];
const ADMIN = readFileSync(process.env.ADMIN_TOKEN_FILE ?? HERE + ".secrets/ds-admin-token", "utf8").trim();
const CONTROL = "https://control.green.us-east-1.aws.prod.archil.com";
const t0 = Date.now();
const ms = () => Date.now() - t0;
const sleep = (n) => new Promise((r) => setTimeout(r, n));
/** Restarts the Worker at BASE by redeploying it (REDEPLOY). There is no default: this script never deploys production. */
function redeploy() {
  if (!process.env.REDEPLOY) throw new Error("set REDEPLOY to the command that redeploys the test Worker at BASE (src/dev/index.ts, DS_TEST_FAULTS=1)");
  execFileSync("sh", ["-c", process.env.REDEPLOY], { cwd: HERE, stdio: "ignore" });
}
const mask = (s) => String(s).replace(/-[0-9a-f]{6}\b/g, "-xxxxxx");
const NICK = /^(?:(admin)|r-([0-9a-f]{8}-[0-9a-f]{3}))-([0-9a-f]{8})$/;   // src/names.ts nick.parse
const record = { base: BASE, started: new Date().toISOString(), scenarios: {} };
let failures = 0;
const log = (...a) => console.log(`[${(ms() / 1000).toFixed(1).padStart(6)}s]`, ...a.map((x) => (typeof x === "string" ? mask(x) : mask(JSON.stringify(x)))));
function fail(scn, what) { failures++; (record.scenarios[scn].failures ??= []).push(mask(what)); log(`FAIL ${scn}: ${what}`); }

async function call(path, { token = ADMIN, body, method } = {}) {
  const sent = ms();
  const res = await fetch(BASE + path, {
    method: method ?? (body === undefined ? "GET" : "POST"),
    headers: { "x-drive2disk-token": token, "content-type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body),
  });
  const j = await res.json().catch(() => ({}));
  return { status: res.status, ok: res.ok, j, sent, replied: ms() };
}
// GET for reads (state, ledger); every action is a POST, with an empty body when it takes none.
const admin = (p, body) => call(`/admin/api/${p}`, { body: body ?? (/^(state|ledger)$/.test(p) ? undefined : {}) });
async function archil(path) {
  const r = await fetch(CONTROL + path, { headers: { accept: "application/json" } });
  if (!r.ok) throw new Error(`Archil ${path.replace(/dsk-\w+/, "dsk-…")}: HTTP ${r.status}`);
  const j = await r.json();
  return j?.data ?? j;
}

// ------------------------------------------------------------------ the quiet-state check

/** Wait until the ledger says nothing is left to do, then compare it with Archil. Returns seconds to quiet. */
async function checkQuiet(scn, { maxS = 150 } = {}) {
  let L, waited = 0;
  for (; waited < maxS; waited += 3) {
    L = (await admin("ledger")).j;
    const sessions = {}; for (const c of L.creds) (sessions[c.token] ??= new Set()).add(c.session);
    const over = Object.values(sessions).filter((x) => x.size > 25).length;   // the oldest sessions are still being ended
    const busy = over + L.creds.filter((c) => c.pending || c.dead || c.why).length + L.folders.filter((f) => f.removing || (f.disk_name && !f.disk_id)).length + (L.disconnecting ? 1 : 0);
    if (!busy) break;
    await sleep(3000);
  }
  const s = record.scenarios[scn];
  s.quietAfterS = waited;
  if (waited >= maxS) fail(scn, `not quiet after ${maxS} s: ${JSON.stringify(L.creds.filter((c) => c.pending || c.dead || c.why).slice(0, 5))} folders ${JSON.stringify(L.folders.filter((f) => f.removing))}`);
  // Users <-> rows, per live folder disk.
  for (const f of L.folders.filter((x) => x.disk_id && !x.removing)) {
    let d = await archil(`/api/disks/${f.disk_id}`);
    const rows = L.creds.filter((c) => c.disk === f.disk_id).map((c) => c.nickname).sort();
    let ours = (d.authorizedUsers ?? []).filter((u) => NICK.test(u.nickname ?? "")).map((u) => u.nickname).sort();
    // Archil sometimes still lists a user for a moment after its DELETE answered 200 (seen up to ~0.7 s on these
    // races; the trace on a faults deploy shows the 200). A user with no row is a leak only if it stays listed.
    // And the other way: a user created a moment ago is listed 67-347 ms after its create answered (measured), so a
    // row whose user is not listed is a fault only if it stays unlisted.
    for (let i = 0; (ours.some((n) => !rows.includes(n)) || rows.some((n) => !ours.includes(n))) && i < 10; i++) {
      const late = ours.some((n) => !rows.includes(n)) ? "deletedStillListedS" : "createdNotYetListedS";
      await sleep(1000);
      d = await archil(`/api/disks/${f.disk_id}`);
      ours = (d.authorizedUsers ?? []).filter((u) => NICK.test(u.nickname ?? "")).map((u) => u.nickname).sort();
      s[late] = Math.max(s[late] ?? 0, i + 1);
    }
    if (JSON.stringify(ours) !== JSON.stringify(rows)) fail(scn, `folder ${f.key}: Archil users ${JSON.stringify(ours)} but ledger rows ${JSON.stringify(rows)}`);
    const strangers = (d.authorizedUsers ?? []).filter((u) => !NICK.test(u.nickname ?? "") && !/-default$/.test(u.nickname ?? ""));
    if (strangers.length) fail(scn, `folder ${f.key}: users with names this service does not make: ${strangers.map((u) => u.nickname).join(", ")}`);
  }
  // Rows on a disk that is not a live folder's, and dsf- disks without exactly one folder.
  for (const c of L.creds) if (!L.folders.some((f) => f.disk_id === c.disk && !f.removing)) fail(scn, `ledger row ${c.nickname} is on a disk no live folder has`);
  // One disk per folder, from the ledger alone: the account's other disks are not listed (only the disks the
  // service's own ledger names are looked at).
  const byDisk = new Map();
  for (const f of L.folders.filter((x) => x.disk_id && !x.removing)) byDisk.set(f.disk_id, (byDisk.get(f.disk_id) ?? 0) + 1);
  for (const [d, n] of byDisk) if (n !== 1) fail(scn, `one Archil disk belongs to ${n} live folders`);
  // The alarm follows the rows (read in the same request as the rows). While an alarm handler runs, Cloudflare has
  // already consumed the alarm that woke it and the next is set when it ends: read again once it has ended.
  for (let i = 0; L.alarmRunning && i < 60; i++) { await sleep(1000); L = (await admin("ledger")).j; s.waitedForAlarmHandlerS = i + 1; }
  if (L.alarmRunning) fail(scn, "an alarm handler was still running 60 s later");
  if (L.due !== null && (L.alarm === null || L.alarm > L.due + 2000)) fail(scn, `due at ${L.due} but the alarm is ${L.alarm}`);
  if (L.due === null && L.alarm !== null) fail(scn, `nothing is due but an alarm is set (${L.alarm})`);
  s.ledger = { creds: L.creds.length, folders: L.folders.map((f) => ({ key: mask(f.key), disk: !!f.disk_id })), alarmIn: L.alarm && Math.round((L.alarm - L.now) / 1000), dueIn: L.due && Math.round((L.due - L.now) / 1000) };
  log(`${scn}: quiet after ${waited} s; ${L.creds.length} credentials, alarm in ${s.ledger.alarmIn} s (due in ${s.ledger.dueIn} s)`);
  return L;
}

async function liveFolders() { return (await admin("ledger")).j.folders.filter((f) => !f.removing); }
async function newToken(name, folders) {
  const r = await admin("tokens", { name, folders });
  if (!r.ok) throw new Error(`token create: ${r.status} ${JSON.stringify(r.j)}`);
  return r.j;   // { id, token, ... }: the token stays in memory
}
async function usersOf(tokenId, disks) {
  let n = 0;
  for (const d of disks) n += ((await archil(`/api/disks/${d}`)).authorizedUsers ?? []).filter((u) => (u.nickname ?? "").startsWith(`r-${tokenId}-`)).length;
  return n;
}

// ------------------------------------------------------------------ scenarios

/** A revoke lands at a random point around a connect. */
async function revoke(trials) {
  const scn = "revoke"; record.scenarios[scn] = { trials: [] };
  const folders = (await liveFolders()).map((f) => f.key);
  if (!folders.length) return fail(scn, "no live folder to grant");
  for (let i = 0; i < trials; i++) {
    const t = await newToken(`race-revoke-${i}`, folders);
    // off < 0: the connect is sent |off| ms after the revoke; off > 0: the revoke is sent off ms after the connect.
    // A connect takes about 0.6 s, so off above that lets it finish first (and then be cut).
    const off = Math.round(-600 + Math.random() * 2100);
    const c = (async () => { if (off < 0) await sleep(-off); return call("/r/connect", { token: t.token, body: { route: "native" } }); })();
    const r = (async () => { if (off > 0) await sleep(off); return admin(`tokens/${t.id}/revoke`); })();
    const [cr, rr] = await Promise.all([c, r]);
    const tr = { offsetMs: off, connect: { status: cr.status, code: cr.j.code, sent: cr.sent, replied: cr.replied, folders: cr.j.folders?.length ?? 0 }, revoke: { status: rr.status, sent: rr.sent, replied: rr.replied, left: rr.j.credentialsLeft } };
    if (!rr.ok) fail(scn, `trial ${i}: the revoke itself failed: ${rr.status} ${JSON.stringify(rr.j)}`);
    if (cr.ok && rr.replied < cr.sent) fail(scn, `trial ${i}: connect sent at ${cr.sent} ms got access although the revoke replied at ${rr.replied} ms`);
    // Archil: none of the token's users left, soon after the revoke replied.
    const disks = (await admin("ledger")).j.folders.filter((f) => f.disk_id).map((f) => f.disk_id);
    let left = await usersOf(t.id, disks), w = 0;
    while (left && w < 60) { await sleep(2000); w += 2; left = await usersOf(t.id, disks); }
    tr.archilUsersLeftAfterS = w; tr.archilUsersLeft = left;
    if (left) fail(scn, `trial ${i}: ${left} Archil users of the revoked token still exist after ${w} s`);
    record.scenarios[scn].trials.push(tr);
    log(`revoke ${i}: offset ${off} ms, connect ${cr.status}${cr.j.code ? ` (${cr.j.code})` : ""}, revoke left ${rr.j.credentialsLeft}, Archil clean after ${w} s`);
  }
  await checkQuiet(scn);
}

/** A folder removal lands at a random point of a connect. The folder is added again after each trial. */
async function remove(trials) {
  const scn = "remove"; record.scenarios[scn] = { trials: [] };
  const title = process.env.FOLDER;
  const st = (await admin("state")).j;
  const f0 = st.folders.find((f) => f.title === title);
  if (!title || !f0?.link) return fail(scn, `set FOLDER to the title of a live folder (found: ${st.folders.map((f) => f.title).join(", ")})`);
  const link = f0.link;
  for (let i = 0; i < trials; i++) {
    let f = (await admin("state")).j.folders.find((x) => x.title === title);
    for (let w = 0; !f && w < 60; w += 3) { await sleep(3000); const a = await admin("folders", { link }); if (a.ok) f = (await admin("state")).j.folders.find((x) => x.title === title); }
    if (!f) { fail(scn, `trial ${i}: could not add the folder again`); break; }
    const t = await newToken(`race-remove-${i}`, [f.key]);
    const off = Math.round(-300 + Math.random() * 900);
    const c = (async () => { if (off < 0) await sleep(-off); return call("/r/connect", { token: t.token, body: { route: "native" } }); })();
    const r = (async () => { if (off > 0) await sleep(off); return admin(`folders/${f.key}/remove`); })();
    const [cr, rr] = await Promise.all([c, r]);
    const got = (cr.j.folders ?? []).some((x) => x.key === f.key);
    if (!rr.ok) fail(scn, `trial ${i}: the removal itself failed: ${rr.status} ${JSON.stringify(rr.j)}`);
    if (got && rr.ok && rr.replied < cr.sent) fail(scn, `trial ${i}: connect sent at ${cr.sent} ms was given the folder although its removal replied at ${rr.replied} ms`);
    const L = await checkQuiet(scn);
    if (L.folders.some((x) => x.key === f.key)) fail(scn, `trial ${i}: folder row still there after quiet`);
    record.scenarios[scn].trials.push({ offsetMs: off, connect: { status: cr.status, sent: cr.sent, replied: cr.replied, gotFolder: got }, remove: { status: rr.status, sent: rr.sent, replied: rr.replied } });
    await admin(`tokens/${t.id}/revoke`);
    log(`remove ${i}: offset ${off} ms, connect ${cr.status} (folder ${got ? "given" : "not given"}), removal ${rr.status}`);
    // Back again for the next trial (and at the end).
    for (let w = 0; w < 90; w += 3) { const a = await admin("folders", { link }); if (a.ok) break; await sleep(3000); }
  }
  await checkQuiet(scn);
}

/** 30 machines connect with one token at once: at most 25 sessions stay, and Archil agrees with the ledger. */
async function burst() {
  const scn = "burst"; record.scenarios[scn] = {};
  const folders = (await liveFolders()).map((f) => f.key);
  const t = await newToken("race-burst", folders);
  const rs = await Promise.all(Array.from({ length: 30 }, () => call("/r/connect", { token: t.token, body: { route: "native" } })));
  const ok = rs.filter((r) => r.ok).length;
  const L = await checkQuiet(scn);
  const sessions = new Set(L.creds.filter((c) => c.token === t.id).map((c) => c.session)).size;
  record.scenarios[scn] = { ...record.scenarios[scn], connectsOk: ok, statuses: [...new Set(rs.map((r) => r.status))], sessionsKept: sessions };
  if (sessions > 25) fail(scn, `${sessions} sessions kept (limit 25)`);
  await admin(`tokens/${t.id}/revoke`);
  log(`burst: ${ok}/30 connects answered ok, ${sessions} sessions kept`);
  await checkQuiet(scn);
}

/** Archil fails: deletes answer 503 (the revoke must leave rows that the alarm retries), and a user create whose
 *  answer is lost (the connect fails; the reconcile finds the user by its nickname and deletes it). */
async function faults() {
  const scn = "faults"; record.scenarios[scn] = {};
  const folders = (await liveFolders()).map((f) => f.key);
  const t = await newToken("race-faults", folders);
  const c = await call("/r/connect", { token: t.token, body: { route: "native" } });
  if (!c.ok) return fail(scn, `connect before the fault: ${c.status} ${JSON.stringify(c.j)}`);
  const inj = await admin("test/fault", { kind: "delete-fails", n: 1000 });
  if (!inj.ok) return fail(scn, `fault injection refused: ${inj.status} ${JSON.stringify(inj.j)} (BASE must be the test build with DS_TEST_FAULTS:1)`);
  const r = await admin(`tokens/${t.id}/revoke`);
  const L1 = (await admin("ledger")).j;
  record.scenarios[scn].revokeWhileDeletesFail = { status: r.status, credentialsLeft: r.j.credentialsLeft, alarmIn: L1.alarm && Math.round((L1.alarm - L1.now) / 1000) };
  if (!(r.j.credentialsLeft > 0)) fail(scn, `deletes were failing but the revoke reports ${r.j.credentialsLeft} credentials left`);
  if (L1.alarm === null) fail(scn, "deletes failed and rows are left, but no alarm is set");
  // A new connect with the revoked token is refused at once, even while its old users still exist at Archil.
  const again = await call("/r/connect", { token: t.token, body: { route: "native" } });
  if (again.ok) fail(scn, "a revoked token connected while its old users were still being deleted");
  await admin("test/fault", { kind: "clear" });
  log(`faults: revoke with failing deletes left ${r.j.credentialsLeft}, alarm in ${record.scenarios[scn].revokeWhileDeletesFail.alarmIn} s; waiting for the alarm`);
  await checkQuiet(scn, { maxS: 120 });
  // Lost answer on a user create.
  const t2 = await newToken("race-lost", folders);
  await admin("test/fault", { kind: "post-lost", n: 1 });
  const c2 = await call("/r/connect", { token: t2.token, body: { route: "native" } });
  record.scenarios[scn].lostAnswer = { connectStatus: c2.status };
  await admin("test/fault", { kind: "clear" });
  const L2 = await checkQuiet(scn, { maxS: 200 });
  if (L2.creds.some((x) => x.token === t2.id) && !c2.ok) fail(scn, "a failed connect left a credential row");
  await admin(`tokens/${t2.id}/revoke`);
  await checkQuiet(scn);
}

/** The object restarts (a deploy) while a revoke's deletes keep failing: after the restart the work is finished
 *  from the rows alone (the constructor's reconcile, or the alarm). */
async function restart() {
  const scn = "restart"; record.scenarios[scn] = {};
  const folders = (await liveFolders()).map((f) => f.key);
  const t = await newToken("race-restart", folders);
  const c = await call("/r/connect", { token: t.token, body: { route: "native" } });
  if (!c.ok) return fail(scn, `connect: ${c.status}`);
  const inj = await admin("test/fault", { kind: "delete-fails", n: 100000 });
  if (!inj.ok) return fail(scn, `fault injection refused: ${inj.status}`);
  const r = await admin(`tokens/${t.id}/revoke`);
  record.scenarios[scn].leftBeforeRestart = r.j.credentialsLeft;
  log(`restart: revoke left ${r.j.credentialsLeft} with deletes failing; deploying (the fault lives in memory, so it ends with the object)`);
  const d0 = ms();
  redeploy();
  record.scenarios[scn].deployS = Math.round((ms() - d0) / 1000);
  // The old object can live on for minutes after a deploy; poll until the work is done.
  const disks = (await admin("ledger")).j.folders.filter((f) => f.disk_id).map((f) => f.disk_id);
  let left = await usersOf(t.id, disks), w = 0;
  while (left && w < 400) { await sleep(5000); w += 5; left = await usersOf(t.id, disks); }
  record.scenarios[scn].archilCleanAfterDeployS = left ? null : w;
  if (left) fail(scn, `${left} users of the revoked token still at Archil ${w} s after the deploy`);
  log(`restart: Archil clean ${w} s after the deploy finished`);
  await checkQuiet(scn);
}

/** Sessions named by the machine (pass 8): a name is used once; a name ended before its connect arrives (a release,
 *  or a later run's replaces) is refused when it does arrive; a connect the machine gave up on while it ran ends
 *  with the replaces of the next. At quiet the token holds only the session in use, then nothing once released. */
async function names() {
  const scn = "names"; record.scenarios[scn] = {};
  const S = () => Array.from(crypto.getRandomValues(new Uint8Array(4)), (b) => b.toString(16).padStart(2, "0")).join("");
  const folders = (await liveFolders()).map((f) => f.key);
  const t = await newToken("race-names", folders);
  const con = (body) => call("/r/connect", { token: t.token, body: { route: "native", ...body } });
  const rel = (sessions) => call("/r/release", { token: t.token, body: { sessions } });
  const out = record.scenarios[scn];
  const [s1, s2, s3, s4] = [S(), S(), S(), S()];
  const c1 = await con({ session: s1 });
  out.first = { status: c1.status, named: c1.j.session === s1 };
  if (!c1.ok || c1.j.session !== s1) fail(scn, `connect naming its session: ${c1.status}, handed ${c1.j.session === s1 ? "that name" : "another"}`);
  const again = await con({ session: s1 });
  out.reused = { status: again.status, code: again.j.code };
  if (again.status !== 409) fail(scn, `a name used before was accepted again (${again.status})`);
  const r2 = await rel([s2]);
  const late = await con({ session: s2 });
  out.releasedFirst = { release: r2.status, ended: r2.j.ended, connect: late.status, code: late.j.code };
  if (late.status !== 409) fail(scn, `a connect whose name was released before it arrived was answered ${late.status}`);
  // The machine gives up on s3 while it runs (its timeout); its next run replaces s1 and s3 at once.
  const ac = new AbortController();
  const gaveUp = fetch(BASE + "/r/connect", { method: "POST", signal: ac.signal, headers: { "x-drive2disk-token": t.token, "content-type": "application/json" },
    body: JSON.stringify({ route: "native", session: s3 }) }).catch(() => null);
  await sleep(300); ac.abort(); await gaveUp;
  const c4 = await con({ session: s4, replaces: [s1, s3] });
  out.replacing = { status: c4.status, ended: c4.j.ended };
  if (!c4.ok || !(c4.j.ended ?? []).includes(s1) || !(c4.j.ended ?? []).includes(s3)) fail(scn, `the replacing connect: ${c4.status}, ended ${JSON.stringify(c4.j.ended)}`);
  let L = await checkQuiet(scn);
  const held = [...new Set(L.creds.filter((c) => c.token === t.id).map((c) => c.session))];
  out.heldAfterReplace = held.map((x) => (x === s4 ? "in use" : "OTHER"));
  if (held.length !== 1 || held[0] !== s4) fail(scn, `after the replace the token holds ${held.length} sessions${held.some((x) => x !== s4) ? " (one not in use)" : ""}`);
  if ((await usersOf(t.id, (await liveFolders()).map((f) => f.disk_id).filter(Boolean))) !== held.length * folders.length) fail(scn, "Archil's users of the token do not match its sessions");
  const r4 = await rel([s4]);
  out.releaseInUse = { status: r4.status, ended: r4.j.ended };
  L = await checkQuiet(scn);
  const left = L.creds.filter((c) => c.token === t.id).length;
  out.credentialsAfterRelease = left;
  if (left) fail(scn, `${left} credentials of the token left after releasing its last session`);
  await admin(`tokens/${t.id}/revoke`);
  log(`names: reuse ${again.status}, released-then-arrived ${late.status}, replace ended ${(c4.j.ended ?? []).length}, left after release ${left}`);
  await checkQuiet(scn);
}

/** The admin ends one machine's session: the token's other machine keeps working; the ended one is told why; an End
 *  that lands while that session's connect is still running leaves it nothing at quiet. */
async function endsession(trials) {
  const scn = "endsession"; record.scenarios[scn] = { trials: [] };
  const S = () => Array.from(crypto.getRandomValues(new Uint8Array(4)), (b) => b.toString(16).padStart(2, "0")).join("");
  const folders = (await liveFolders()).map((f) => f.key);
  const disks = () => liveFolders().then((fs) => fs.map((f) => f.disk_id).filter(Boolean));
  const t = await newToken("race-endsession", folders), other = await newToken("race-endsession-other", folders);
  const con = (session) => call("/r/connect", { token: t.token, body: { route: "native", session } });
  const status = (session) => call(`/r/status?session=${session}`, { token: t.token });
  const usersNamed = async (session) => { let n = 0; for (const d of await disks()) n += ((await archil(`/api/disks/${d}`)).authorizedUsers ?? []).filter((u) => u.nickname === `r-${t.id}-${session}`).length; return n; };
  const out = record.scenarios[scn];
  const [s1, s2] = [S(), S()];
  const c1 = await con(s1), c2 = await con(s2);
  if (!c1.ok || !c2.ok) return fail(scn, `the two connects: ${c1.status} ${c2.status}`);
  const st0 = (await admin("state")).j.tokens.find((x) => x.id === t.id);
  out.listedBefore = (st0?.sessions ?? []).length;
  if (out.listedBefore !== 2) fail(scn, `the admin page lists ${out.listedBefore} machines for the token, not 2`);
  const unknown = await admin(`tokens/${t.id}/sessions/${S()}/end`), foreign = await admin(`tokens/${other.id}/sessions/${s2}/end`);
  out.refused = { unknown: unknown.status, otherToken: foreign.status };
  if (unknown.status !== 404 || foreign.status !== 404) fail(scn, `End of an unknown session: ${unknown.status}; of another token's session: ${foreign.status} (want 404, 404)`);
  const e1 = await admin(`tokens/${t.id}/sessions/${s1}/end`);
  const [a1, a2] = [await status(s1), await status(s2)];
  out.end = { status: e1.status, sessions: e1.j.sessions, credentialsLeft: e1.j.credentialsLeft, ms: e1.j.ms, ended: { session: a1.j.session, reason: a1.j.ended_reason }, other: a2.j.session };
  if (!e1.ok) fail(scn, `End: ${e1.status} ${JSON.stringify(e1.j)}`);
  if (e1.ok && e1.j.sessions !== 1) fail(scn, `End of one machine ended ${e1.j.sessions} sessions, not 1`);
  if (a1.j.session !== "ended" || a1.j.ended_reason !== "admin") fail(scn, `the ended machine is told ${a1.j.session} (${a1.j.ended_reason})`);
  if (a2.j.session !== "live") fail(scn, `the token's other machine is told ${a2.j.session}`);
  let w = 0, left = await usersNamed(s1);
  while (left && w < 60) { await sleep(2000); w += 2; left = await usersNamed(s1); }
  out.end.archilCleanAfterS = left ? null : w;
  if (left) fail(scn, `${left} Archil users of the ended session still exist after ${w} s`);
  // Archil lists a new user up to ~0.4 s after its create answered (seen in keys and here): re-read before judging.
  let keep = await usersNamed(s2); out.otherUsersReads = [keep];
  for (let r = 0; keep !== folders.length && r < 5; r++) { await sleep(1000); keep = await usersNamed(s2); out.otherUsersReads.push(keep); }
  out.otherUsers = keep;
  if (keep !== folders.length) fail(scn, `the other machine holds ${keep} Archil users, not ${folders.length}`);
  const st1 = (await admin("state")).j.tokens.find((x) => x.id === t.id);
  out.listedAfter = (st1?.sessions ?? []).map((m) => (m.session === s2 ? "other" : "ENDED"));
  if (out.listedAfter.length !== 1 || out.listedAfter[0] !== "other") fail(scn, `after End the page lists ${JSON.stringify(out.listedAfter)}`);
  // An End landing around a connect of that very session (the name is recorded at the connect's start).
  for (let i = 0; i < trials; i++) {
    const s = S(), off = Math.round(Math.random() * 900);
    const c = con(s);
    const e = (async () => { await sleep(off); return admin(`tokens/${t.id}/sessions/${s}/end`); })();
    const [cr, er] = await Promise.all([c, e]);
    const L = await checkQuiet(scn);
    const held = L.creds.filter((x) => x.token === t.id && x.session === s).length;
    const told = await status(s);
    const tr = { offsetMs: off, connect: { status: cr.status, code: cr.j.code, sent: cr.sent, replied: cr.replied }, end: { status: er.status, sent: er.sent, replied: er.replied }, heldAtQuiet: held, told: told.j.session };
    if (er.ok && held) fail(scn, `trial ${i}: End replied but the session holds ${held} credentials at quiet`);
    if (er.ok && told.j.session !== "ended") fail(scn, `trial ${i}: End replied but the session is told ${told.j.session}`);
    if (!er.ok && er.status !== 404) fail(scn, `trial ${i}: End failed: ${er.status} ${JSON.stringify(er.j)}`);
    if (er.ok && !cr.ok && cr.j.code !== "session-ended") fail(scn, `trial ${i}: the connect cut by End was refused as ${cr.j.code}, not session-ended`);
    let ww = 0, ul = er.ok ? await usersNamed(s) : 0;
    while (ul && ww < 60) { await sleep(2000); ww += 2; ul = await usersNamed(s); }
    tr.archilUsersLeft = ul;
    if (ul) fail(scn, `trial ${i}: ${ul} Archil users of the ended session still exist after ${ww} s`);
    out.trials.push(tr);
    log(`endsession ${i}: offset ${off} ms, connect ${cr.status}${cr.j.code ? ` (${cr.j.code})` : ""}, End ${er.status}, held at quiet ${held}, told ${told.j.session}`);
  }
  await admin(`tokens/${t.id}/revoke`); await admin(`tokens/${other.id}/revoke`);
  log(`endsession: End ${e1.status} in ${e1.j.ms} ms, Archil clean after ${w} s, other machine ${a2.j.session} with ${keep} users`);
  await checkQuiet(scn);
}

/** Per-session keys: a key answers for its own session only, under its token's rules. */
async function keys() {
  const scn = "keys"; record.scenarios[scn] = {};
  const { createHash, randomBytes } = await import("node:crypto");
  const S = () => randomBytes(4).toString("hex"), K = (p) => p + randomBytes(32).toString("base64url"), H = (k) => createHash("sha256").update(k).digest("hex");
  const folders = (await liveFolders()).map((f) => f.key);
  const t = await newToken("race-keys", folders);
  const out = record.scenarios[scn];
  const byKey = (path, key, body) => {
    const sent = ms();
    return fetch(BASE + path, { method: body ? "POST" : "GET", headers: { [key.startsWith("dsv_") ? "x-drive2disk-view" : "x-drive2disk-key"]: key, "content-type": "application/json" },
      body: body ? JSON.stringify(body) : undefined }).then(async (r) => ({ status: r.status, j: await r.json().catch(() => ({})), sent, replied: ms() }));
  };
  const m = [1, 2].map(() => ({ s: S(), k: K("dsk_"), v: K("dsv_") }));
  const cs = [];
  for (const x of m) cs.push(await call("/r/connect", { token: t.token, body: { route: "native", session: x.s, key_hash: H(x.k), view_hash: H(x.v), label: "race" } }));
  out.connect = cs.map((c) => ({ status: c.status, keyed: c.j.keyed }));
  if (cs.some((c) => !c.ok || c.j.keyed !== true)) fail(scn, `keyed connects: ${JSON.stringify(out.connect)}`);
  const plain = await call("/r/connect", { token: t.token, body: { route: "native", session: S() } });
  out.unkeyedConnect = { status: plain.status, keyed: plain.j.keyed };
  if (!plain.ok || plain.j.keyed !== false) fail(scn, `a connect with no keys: ${plain.status}, keyed ${plain.j.keyed}`);
  const bad = await call("/r/connect", { token: t.token, body: { route: "native", session: S(), key_hash: "nothex", view_hash: H(K("dsv_")) } });
  out.malformedKeys = bad.status;
  if (bad.status !== 400) fail(scn, `malformed key hashes answered ${bad.status}`);
  const st = await byKey("/r/status", m[0].k), sv = await byKey("/r/status", m[0].v);
  out.status = { key: st.status, session: st.j.session, keys: st.j.keys, tokenId: st.j.token_id === t.id, view: sv.status, viewSession: sv.j.session };
  if (st.status !== 200 || st.j.session !== "live" || st.j.keys !== 1 || st.j.token_id !== t.id || sv.status !== 200 || sv.j.session !== "live") fail(scn, `status by key: ${JSON.stringify(out.status)}`);
  const wrong = await byKey("/r/status", K("dsk_")), shape = await byKey("/r/status", "dsk_short"), viewRelease = await byKey("/r/release", m[0].v, { sessions: [] });
  out.refused = { unknownKey: [wrong.status, wrong.j.code], malformed: [shape.status, shape.j.code], releaseByViewKey: [viewRelease.status, viewRelease.j.code] };
  if (wrong.status !== 401 || wrong.j.code !== "key-unknown" || shape.status !== 401 || viewRelease.status !== 401) fail(scn, `refusals: ${JSON.stringify(out.refused)}`);
  // Release by m0's key, naming m1's session too: only m0's ends.
  const rel = await byKey("/r/release", m[0].k, { sessions: [m[1].s] });
  out.release = { status: rel.status, endedOwn: (rel.j.ended ?? []).includes(m[0].s), endedOther: (rel.j.ended ?? []).includes(m[1].s) };
  if (rel.status !== 200 || !out.release.endedOwn || out.release.endedOther) fail(scn, `release by key: ${JSON.stringify(out.release)}`);
  const [a0, a1] = [await byKey("/r/status", m[0].k), await byKey("/r/status", m[1].k)];
  out.after = { own: [a0.status, a0.j.session, a0.j.ended_reason], other: [a1.status, a1.j.session] };
  if (a0.j.session !== "ended" || a0.j.ended_reason !== "released" || a1.j.session !== "live") fail(scn, `after release: ${JSON.stringify(out.after)}`);
  const L = await checkQuiet(scn);
  const live = [...new Set(L.creds.filter((c) => c.token === t.id).map((c) => c.session))];
  out.liveAfterRelease = live.map((x) => (x === m[1].s ? "other" : x === m[0].s ? "RELEASED" : "unkeyed"));
  if (live.includes(m[0].s) || !live.includes(m[1].s)) fail(scn, `sessions holding credentials after the release: ${JSON.stringify(out.liveAfterRelease)}`);
  const rv = await admin(`tokens/${t.id}/revoke`);
  const [r1, rk] = [await byKey("/r/status", m[1].k), await byKey("/r/release", m[1].k, { sessions: [] })];
  out.afterRevoke = { revoke: rv.status, status: [r1.status, r1.j.code], release: [rk.status, rk.j.code] };
  if (r1.status !== 403 || r1.j.code !== "revoked" || rk.status !== 403 || rk.j.code !== "revoked") fail(scn, `after revoke: ${JSON.stringify(out.afterRevoke)}`);
  log(`keys: ${JSON.stringify(out)}`);
  await checkQuiet(scn);
}

/** Reconnect by key: rotation, a lost answer, two at once, a copied (old) key, and a revoke landing around it. */
async function rotate(trials) {
  const scn = "rotate"; record.scenarios[scn] = { trials: [] };
  const { createHash, randomBytes } = await import("node:crypto");
  const S = () => randomBytes(4).toString("hex"), K = (p) => p + randomBytes(32).toString("base64url"), H = (k) => createHash("sha256").update(k).digest("hex");
  const fresh = () => { const x = { s: S(), k: K("dsk_"), v: K("dsv_") }; return x; };
  const body = (x, replaces = []) => ({ route: "native", session: x.s, key_hash: H(x.k), view_hash: H(x.v), replaces });
  const byKeys = (keys, b, signal) => { const sent = ms(); return fetch(BASE + "/r/connect", { method: "POST", signal, headers: { "x-drive2disk-key": keys.join(","), "content-type": "application/json" }, body: JSON.stringify(b) })
    .then(async (r) => ({ status: r.status, j: await r.json().catch(() => ({})), sent, replied: ms() })); };
  const status = (k) => fetch(BASE + "/r/status", { headers: { "x-drive2disk-key": k } }).then(async (r) => ({ status: r.status, j: await r.json().catch(() => ({})) }));
  const folders = (await liveFolders()).map((f) => f.key);
  const disks = async () => (await liveFolders()).map((f) => f.disk_id).filter(Boolean);
  const usersNamed = async (tid, ss) => { let n = 0; for (const d of await disks()) n += ((await archil(`/api/disks/${d}`)).authorizedUsers ?? []).filter((u) => ss.some((x) => u.nickname === `r-${tid}-${x}`)).length; return n; };
  const out = record.scenarios[scn];
  const t = await newToken("race-rotate", folders);
  const m0 = fresh(), c0 = await call("/r/connect", { token: t.token, body: body(m0) });
  if (!c0.ok) return fail(scn, `first connect ${c0.status}`);
  // 1. Rotation: the old key's session ends with the answer.
  const m1 = fresh(), r1 = await byKeys([m0.k], body(m1));
  const [s0, s1] = [await status(m0.k), await status(m1.k)];
  out.rotation = { status: r1.status, endedOld: (r1.j.ended ?? []).includes(m0.s), old: [s0.j.session, s0.j.ended_reason], new: s1.j.session, tokenSent: false };
  if (r1.status !== 200 || !out.rotation.endedOld || s0.j.session !== "ended" || s0.j.ended_reason !== "renewed" || s1.j.session !== "live") fail(scn, `rotation: ${JSON.stringify(out.rotation)}`);
  // 2. A reconnect given up at 300 ms (the answer lost or the request cut); the next presents both keys.
  const m2 = fresh(), ac = new AbortController();
  const lost = byKeys([m1.k], body(m2), ac.signal).catch(() => null);
  await sleep(300); ac.abort(); await lost;
  await sleep(1500);
  const m3 = fresh(), r3 = await byKeys([m2.k, m1.k], body(m3, [m1.s, m2.s]));
  out.afterLost = { status: r3.status, code: r3.j.code };
  if (r3.status !== 200) fail(scn, `the reconnect after a lost one, presenting both keys: ${r3.status} ${r3.j.code}`);
  let L = await checkQuiet(scn);
  let live = [...new Set(L.creds.filter((c) => c.token === t.id).map((c) => c.session))];
  out.liveAfterLost = live.map((x) => (x === m3.s ? "newest" : "OTHER"));
  if (live.length !== 1 || live[0] !== m3.s) fail(scn, `after the lost reconnect and the next: ${JSON.stringify(out.liveAfterLost)}`);
  // 3. Two reconnects with the same key at once: exactly one is handed out.
  const [m4, m5] = [fresh(), fresh()];
  const two = await Promise.all([byKeys([m3.k], body(m4)), byKeys([m3.k], body(m5))]);
  out.twoAtOnce = two.map((r) => [r.status, r.j.code]);
  if (two.filter((r) => r.status === 200).length !== 1) fail(scn, `two reconnects with one key: ${JSON.stringify(out.twoAtOnce)}`);
  const winner = two[0].status === 200 ? m4 : m5;
  L = await checkQuiet(scn);
  live = [...new Set(L.creds.filter((c) => c.token === t.id).map((c) => c.session))];
  if (live.length !== 1 || live[0] !== winner.s) fail(scn, `after two at once the token holds ${live.length} sessions`);
  // 4. A copy's old key (m0, rotated long ago), with a fresh name: the lineage ends everywhere.
  const m6 = fresh(), r6 = await byKeys([m0.k], body(m6));
  const sw = await status(winner.k);
  out.staleKey = { status: r6.status, code: r6.j.code, winnerTold: [sw.j.session, sw.j.ended_reason] };
  if (r6.status !== 403 || r6.j.code !== "key-stale" || sw.j.session !== "ended" || sw.j.ended_reason !== "stale-key") fail(scn, `stale key: ${JSON.stringify(out.staleKey)}`);
  let w = 0, left = await usersNamed(t.id, [winner.s]);
  while (left && w < 60) { await sleep(2000); w += 2; left = await usersNamed(t.id, [winner.s]); }
  out.staleKey.archilCleanAfterS = left ? null : w;
  if (left) fail(scn, `${left} Archil users of the lineage left ${w} s after the stale key`);
  const again = await byKeys([winner.k], body(fresh()));
  out.afterStale = [again.status, again.j.code];
  if (again.status !== 403 || again.j.code !== "session-ended") fail(scn, `the ended lineage's newest key afterwards: ${again.status} ${again.j.code}`);
  // 4b. A machine and its copy reconnect at once with the same key (a new lineage); the loser tries again as
  // connect.py does, presenting its refused attempt's key and the old one. An attempt never handed out speaks for
  // nothing, so this finds the copy: 403 key-stale, and the winner's session ends.
  const mc = fresh(), cc = await call("/r/connect", { token: t.token, body: body(mc) });
  if (!cc.ok) fail(scn, `copy race: connect ${cc.status}`);
  else {
    const [ma, mb] = [fresh(), fresh()];
    const pair = await Promise.all([byKeys([mc.k], body(ma)), byKeys([mc.k], body(mb))]);
    out.copyRace = { first: pair.map((r) => [r.status, r.j.code]) };
    const won = pair.findIndex((r) => r.status === 200), [win, lose] = won === 0 ? [ma, mb] : [mb, ma];
    if (won < 0 || pair[1 - won].status === 200) fail(scn, `copy race, two at once: ${JSON.stringify(out.copyRace.first)}`);
    else {
      const retry = await byKeys([lose.k, mc.k], body(fresh(), [mc.s, lose.s]));
      const sw2 = await status(win.k);
      out.copyRace.retry = [retry.status, retry.j.code];
      out.copyRace.winnerTold = [sw2.j.session, sw2.j.ended_reason];
      if (retry.status !== 403 || retry.j.code !== "key-stale" || sw2.j.session !== "ended" || sw2.j.ended_reason !== "stale-key") fail(scn, `copy race, the loser's retry: ${JSON.stringify(out.copyRace)}`);
      let w2 = 0, l2 = await usersNamed(t.id, [win.s]);
      while (l2 && w2 < 60) { await sleep(2000); w2 += 2; l2 = await usersNamed(t.id, [win.s]); }
      out.copyRace.archilCleanAfterS = l2 ? null : w2;
      if (l2) fail(scn, `copy race: ${l2} Archil users of the lineage left ${w2} s after`);
    }
  }
  await admin(`tokens/${t.id}/revoke`);
  // 5. A revoke landing around a reconnect.
  for (let i = 0; i < trials; i++) {
    const tt = await newToken(`race-rotate-${i}`, folders), a = fresh();
    const ca = await call("/r/connect", { token: tt.token, body: body(a) });
    if (!ca.ok) { fail(scn, `trial ${i}: connect ${ca.status}`); continue; }
    const off = Math.round(-600 + Math.random() * 2100), b = fresh();
    const rc = (async () => { if (off < 0) await sleep(-off); return byKeys([a.k], body(b)); })();
    const rv = (async () => { if (off > 0) await sleep(off); return admin(`tokens/${tt.id}/revoke`); })();
    const [cr, rr] = await Promise.all([rc, rv]);
    const tr = { offsetMs: off, reconnect: [cr.status, cr.j.code, cr.sent, cr.replied], revoke: [rr.status, rr.sent, rr.replied] };
    if (cr.status === 200 && rr.replied < cr.sent) fail(scn, `trial ${i}: a reconnect sent at ${cr.sent} ms was handed out although the revoke replied at ${rr.replied} ms`);
    let ww = 0, ul = await usersNamed(tt.id, [a.s, b.s]);
    while (ul && ww < 60) { await sleep(2000); ww += 2; ul = await usersNamed(tt.id, [a.s, b.s]); }
    tr.archilUsersLeft = ul;
    if (ul) fail(scn, `trial ${i}: ${ul} Archil users left ${ww} s after the revoke`);
    out.trials.push(tr);
    log(`rotate ${i}: offset ${off} ms, reconnect ${cr.status}${cr.j.code ? ` (${cr.j.code})` : ""}, Archil clean after ${ww} s`);
  }
  log(`rotate: ${JSON.stringify({ ...out, trials: undefined })}`);
  await checkQuiet(scn);
}

/** A session's life (step 4), with the test fault session-ms. Two sessions (native and s3) named with a 60 s life:
 *  the ledger's expiry is the life minus its margin (15 s), the alarm is set no later than it, status by key counts
 *  down; within 30 s after it the rows are gone and Archil holds none of the token's users; status by key says
 *  ended / expired; a reconnect by key then (inside the window) gets a new session. With across: the life is 10 min
 *  and the Worker is redeployed (faults on) in between, so the expiry (7.5 min) falls after the new version serves:
 *  the alarm and the rows carry it across. */
async function expiry(across = false) {
  const scn = across ? "expiry-restart" : "expiry"; record.scenarios[scn] = {};
  const out = record.scenarios[scn];
  const { createHash, randomBytes } = await import("node:crypto");
  const S = () => randomBytes(4).toString("hex"), K = (p) => p + randomBytes(32).toString("base64url"), H = (k) => createHash("sha256").update(k).digest("hex");
  const life = across ? 600_000 : 60_000, marginMs = Math.min(300_000, Math.floor(life / 4));
  const set = await admin("test/fault", { kind: "session-ms", n: life });
  if (!set.ok || set.j.sessionMs !== life) return fail(scn, `session-ms refused: ${set.status} ${JSON.stringify(set.j)}`);
  try {
    const folders = (await liveFolders()).map((f) => f.key);
    const t = await newToken(`race-${scn}`, folders);
    const disks = (await admin("ledger")).j.folders.filter((f) => f.disk_id && !f.removing).map((f) => f.disk_id);
    const ms_ = [];
    for (const route of across ? ["native"] : ["native", "s3"]) {
      const m = { s: S(), k: K("dsk_"), v: K("dsv_"), route };
      const sentAt = Date.now();
      const c = await call("/r/connect", { token: t.token, body: { route, session: m.s, key_hash: H(m.k), view_hash: H(m.v), replaces: ms_.map((x) => x.s) } });
      if (!c.ok) return fail(scn, `connect ${route}: ${c.status} ${c.j.code}`);
      m.sentAt = sentAt; m.expiresAt = Date.parse(c.j.expires_at); m.expiresIn = c.j.expires_in_s; ms_.push(m);
    }
    // Only the newest is live (the first was replaced); the s3 one is the one that expires here. Both routes' users
    // were made with an expiry: what Archil shows of it, if anything, is recorded.
    const m = ms_[ms_.length - 1];
    const L = (await admin("ledger")).j;
    const E = L.expiries?.[m.s];
    out.life = { life, ledgerE: E ? E - m.sentAt : null, expected: life - marginMs, expiresInS: m.expiresIn, alarmBeforeE: L.alarm !== null && L.alarm <= E + 1000, alarmVsE: L.alarm - E };
    if (!E || Math.abs(E - m.sentAt - (life - marginMs)) > 5000) fail(scn, `the ledger's expiry is ${E ? E - m.sentAt : "missing"} ms after the connect, not about ${life - marginMs}`);
    if (!(L.alarm !== null && L.alarm <= E + 1000)) fail(scn, `the alarm (${L.alarm === null ? "none" : `${L.alarm - E} ms after E`}) is later than the session's expiry`);
    const seen = [];
    for (const d of disks) for (const u of ((await archil(`/api/disks/${d}`)).authorizedUsers ?? []).filter((u) => (u.nickname ?? "").startsWith(`r-${t.id}-`))) seen.push({ type: u.type, expiresAt: u.expiresAt ?? null, fields: Object.keys(u).sort() });
    out.archilUsers = seen.map((u) => ({ type: u.type, expiresInS: u.expiresAt ? Math.round((Date.parse(u.expiresAt) - m.sentAt) / 1000) : null, fields: u.fields }));
    const st0 = await fetch(BASE + "/r/status", { headers: { "x-drive2disk-key": m.k } }).then((r) => r.json());
    out.statusBefore = { session: st0.session, expiresInS: st0.expires_in_s, renewUntil: st0.renew_until ? Math.round((Date.parse(st0.renew_until) - m.sentAt) / 86400_000) : null };
    if (st0.session !== "live" || !(st0.expires_in_s > 0)) fail(scn, `status before the end: ${JSON.stringify(out.statusBefore)}`);
    if (across) {
      const d0 = ms();
      redeploy();
      out.deployS = Math.round((ms() - d0) / 1000);
      out.deployEndedBeforeE = Date.now() < E;
      log(`${scn}: deployed in ${out.deployS} s; ${Math.round((E - Date.now()) / 1000)} s to the expiry`);
    }
    while (Date.now() < E) await sleep(1000);
    // Within 30 s of E: no rows of the session, no Archil user of the token.
    let gone = null, clean = null;
    for (let w = 0; w <= 60 && (gone === null || clean === null); w += 2) {
      const L2 = (await admin("ledger")).j;
      if (gone === null && !L2.creds.some((c) => c.token === t.id && c.session === m.s)) gone = Math.round((Date.now() - E) / 1000);
      if (clean === null && !(await usersOf(t.id, disks))) clean = Math.round((Date.now() - E) / 1000);
      if (gone === null || clean === null) await sleep(2000);
    }
    out.afterE = { rowsGoneS: gone, archilCleanS: clean };
    if (gone === null || gone > 30) fail(scn, `the session's rows ${gone === null ? "are still there 60 s" : `went ${gone} s`} after its expiry`);
    if (clean === null || clean > 30) fail(scn, `the token's Archil users ${clean === null ? "are still there 60 s" : `went ${clean} s`} after the expiry`);
    const st1 = await fetch(BASE + "/r/status", { headers: { "x-drive2disk-key": m.k } }).then((r) => r.json());
    out.statusAfter = { session: st1.session, reason: st1.ended_reason, expiresInS: st1.expires_in_s };
    if (st1.session !== "ended" || st1.ended_reason !== "expired") fail(scn, `status after the expiry: ${JSON.stringify(out.statusAfter)}`);
    // Renewing an expired session inside the window: a new session.
    const n = { s: S(), k: K("dsk_"), v: K("dsv_") };
    const r = await fetch(BASE + "/r/connect", { method: "POST", headers: { "x-drive2disk-key": m.k, "content-type": "application/json" },
      body: JSON.stringify({ route: "native", session: n.s, key_hash: H(n.k), view_hash: H(n.v), replaces: [m.s] }) }).then(async (x) => ({ status: x.status, j: await x.json().catch(() => ({})) }));
    out.renewAfterExpiry = { status: r.status, code: r.j.code ?? null, newExpiresInS: r.j.expires_in_s ?? null };
    if (r.status !== 200) fail(scn, `a reconnect by the expired session's key: ${r.status} ${r.j.code}`);
    await admin(`tokens/${t.id}/revoke`);
    log(`${scn}: ${JSON.stringify(out)}`);
  } finally {
    await admin("test/fault", { kind: "session-ms", n: 0 });
  }
  await checkQuiet(scn);
}

/** Pass 9: a machine is its lineage. (1) A copy renews the machine's session; the admin Ends the machine by the
 *  name the page showed before (the old one): the copy's renewal ends too. (2) A copy renews; the owner runs the token
 *  command again, replacing the old name: the copy's renewal ends. (3) A session whose life ran out (faults: 60 s) is
 *  still listed while its key can renew it, and End makes it final. Archil is checked after each. */
async function lineage() {
  const scn = "lineage"; record.scenarios[scn] = {};
  const out = record.scenarios[scn];
  const { createHash, randomBytes } = await import("node:crypto");
  const S = () => randomBytes(4).toString("hex"), K = (p) => p + randomBytes(32).toString("base64url"), H = (k) => createHash("sha256").update(k).digest("hex");
  const mk = () => ({ s: S(), k: K("dsk_"), v: K("dsv_") });
  const body = (m, replaces = []) => ({ route: "native", session: m.s, key_hash: H(m.k), view_hash: H(m.v), replaces });
  const byKey = (keys, m, replaces = []) => fetch(BASE + "/r/connect", { method: "POST", headers: { "x-drive2disk-key": keys.join(","), "content-type": "application/json" }, body: JSON.stringify(body(m, replaces)) })
    .then(async (x) => ({ status: x.status, j: await x.json().catch(() => ({})) }));
  const status = (m) => fetch(BASE + "/r/status", { headers: { "x-drive2disk-key": m.k } }).then((r) => r.json());
  const listed = async (tid) => ((await admin("state")).j.tokens.find((x) => x.id === tid)?.sessions ?? []);
  const folders = (await liveFolders()).map((x) => x.key);
  const disks = (await admin("ledger")).j.folders.filter((x) => x.disk_id && !x.removing).map((x) => x.disk_id);
  const t = await newToken("race-lineage", folders);
  try {
    // (1) End by the old name.
    const a1 = mk(), a2 = mk();
    const c1 = await call("/r/connect", { token: t.token, body: body(a1) });
    const r2 = await byKey([a1.k], a2);
    const shown = (await listed(t.id)).map((m) => m.session);
    const e = await admin(`tokens/${t.id}/sessions/${a1.s}/end`);
    const st2 = await status(a2);
    out.endOld = { connect: c1.status, copyRenewed: r2.status, listedAfterRenewal: shown.includes(a2.s) && !shown.includes(a1.s), end: e.status, endedSessions: e.j.sessions ?? null,
      credentialsLeft: e.j.credentialsLeft ?? null, renewedNow: [st2.session, st2.ended_reason ?? null], archilUsers: await usersOf(t.id, disks), renewAgain: (await byKey([a2.k], mk())).status };
    if (c1.status !== 200 || r2.status !== 200) fail(scn, `setup: connect ${c1.status}, renewal ${r2.status}`);
    if (st2.session !== "ended" || st2.ended_reason !== "admin") fail(scn, `End by the old name left the renewed session ${JSON.stringify(out.endOld.renewedNow)}`);
    if (out.endOld.archilUsers) fail(scn, `${out.endOld.archilUsers} Archil users left after End of the machine`);
    if (out.endOld.renewAgain === 200) fail(scn, "the ended machine's newest key renewed again");
    // (2) The owner's token run replaces the old name; the copy's renewal ends with it.
    const b1 = mk(), b2 = mk(), b3 = mk();
    await call("/r/connect", { token: t.token, body: body(b1) });
    const rb = await byKey([b1.k], b2);
    const c3 = await call("/r/connect", { token: t.token, body: body(b3, [b1.s]) });
    await sleep(1500);
    const sb2 = await status(b2), sb3 = await status(b3);
    out.replaceOld = { copyRenewed: rb.status, ownerRun: c3.status, copy: [sb2.session, sb2.ended_reason ?? null], owner: sb3.session,
      archilUsers: await usersOf(t.id, disks), ownerOnly: (await listed(t.id)).map((m) => m.session).join() === b3.s };
    if (sb2.session !== "ended") fail(scn, `the owner's token run did not end the copy's renewal: ${JSON.stringify(out.replaceOld.copy)}`);
    if (sb3.session !== "live" || !out.replaceOld.ownerOnly) fail(scn, `after the owner's run: ${JSON.stringify(out.replaceOld)}`);
    // (3) Expired but renewable: listed, endable (needs faults: a short life).
    const f = await admin("test/fault", { kind: "session-ms", n: 60_000 });
    if (f.ok) {
      try {
        const d1 = mk();
        await call("/r/connect", { token: t.token, body: body(d1, [b3.s]) });
        const E = (await admin("ledger")).j.expiries?.[d1.s];
        while (Date.now() < E + 3000) await sleep(1000);
        let row = null;
        for (let i = 0; i < 15 && !row?.expired; i++) { row = (await listed(t.id)).find((m) => m.session === d1.s) ?? null; if (!row?.expired) await sleep(2000); }
        const e3 = await admin(`tokens/${t.id}/sessions/${d1.s}/end`);
        const again = await byKey([d1.k], mk());
        out.expired = { listed: !!row, expiredFlag: row?.expired ?? null, renewUntilD: row?.renew_until ? Math.round((Date.parse(row.renew_until) - Date.now()) / 86400_000) : null, end: e3.status, renewAfterEnd: [again.status, again.j.code ?? null] };
        if (!row || !row.expired) fail(scn, `an expired, renewable session is not listed as such: ${JSON.stringify(row)}`);
        if (again.status === 200) fail(scn, "an expired session the admin Ended still renewed");
      } finally { await admin("test/fault", { kind: "session-ms", n: 0 }); }
    } else out.expired = `skipped: faults off (${f.status})`;
    log(`${scn}: ${JSON.stringify(out)}`);
  } finally {
    await admin(`tokens/${t.id}/revoke`);
  }
  await checkQuiet(scn);
}

/** P17, safe on production (no fault needed): a session's life as deployed. The ledger holds it until connect + 72 h
 *  - 5 min, Archil's users expire at connect + 72 h, the reply and status say so, and the session-ms fault answers 403
 *  (faults off). The token is revoked at the end. */
async function life() {
  const scn = "life"; record.scenarios[scn] = {};
  const out = record.scenarios[scn];
  const { createHash, randomBytes } = await import("node:crypto");
  const K = (p) => p + randomBytes(32).toString("base64url"), H = (k) => createHash("sha256").update(k).digest("hex");
  const LIFE = 72 * 3600_000, MARGIN = 300_000, WINDOW = 30 * 86400_000;
  const f = await admin("test/fault", { kind: "session-ms", n: 60_000 });
  out.faultSessionMs = f.status;
  if (f.status !== 403) fail(scn, `the session-ms fault answered ${f.status}, not 403`);
  const folders = (await liveFolders()).map((x) => x.key);
  const t = await newToken("race-life", folders);
  try {
    const disks = (await admin("ledger")).j.folders.filter((x) => x.disk_id && !x.removing).map((x) => x.disk_id);
    const m = { s: randomBytes(4).toString("hex"), k: K("dsk_"), v: K("dsv_") };
    const sentAt = Date.now();
    const c = await call("/r/connect", { token: t.token, body: { route: "native", session: m.s, key_hash: H(m.k), view_hash: H(m.v), replaces: [] } });
    const repliedAt = Date.now();
    if (!c.ok) return fail(scn, `connect: ${c.status} ${c.j.code}`);
    const L = (await admin("ledger")).j, E = L.expiries?.[m.s];
    out.ledger = { expiresAfterConnectS: E ? Math.round((E - sentAt) / 1000) : null, expectedS: (LIFE - MARGIN) / 1000, sessionMs: L.sessionMs ?? null,
      alarmBeforeE: L.alarm !== null && L.alarm <= E + 1000 };
    if (!E || E < sentAt + LIFE - MARGIN - 2000 || E > repliedAt + LIFE - MARGIN + 2000) fail(scn, `the ledger's expiry is ${out.ledger.expiresAfterConnectS} s after the connect, not ${(LIFE - MARGIN) / 1000}`);
    if (!out.ledger.alarmBeforeE) fail(scn, "the alarm is later than the session's expiry");
    out.reply = { expiresInS: c.j.expires_in_s, renewUntilD: c.j.renew_until ? +((Date.parse(c.j.renew_until) - sentAt) / 86400_000).toFixed(2) : null, endsAt: c.j.ends_at ?? null };
    if (!(Math.abs(c.j.expires_in_s - (LIFE - MARGIN) / 1000) <= 10)) fail(scn, `the reply's expires_in_s is ${c.j.expires_in_s}`);
    if (!c.j.renew_until || Math.abs(Date.parse(c.j.renew_until) - sentAt - WINDOW) > 10_000) fail(scn, `the reply's renew_until is ${out.reply.renewUntilD} d after the connect`);
    const seen = [];
    for (const d of disks) for (const u of ((await archil(`/api/disks/${d}`)).authorizedUsers ?? []).filter((u) => (u.nickname ?? "").startsWith(`r-${t.id}-`))) seen.push(u);
    out.archilUsers = seen.map((u) => ({ type: u.type, expiresAfterConnectS: u.expiresAt ? Math.round((Date.parse(u.expiresAt) - sentAt) / 1000) : null, createdToExpiresS: u.expiresAt && u.createdAt ? Math.round((Date.parse(u.expiresAt) - Date.parse(u.createdAt)) / 1000) : null }));
    if (!seen.length) fail(scn, "no Archil user of the token is listed");
    for (const u of seen) if (!u.expiresAt || Math.abs(Date.parse(u.expiresAt) - sentAt - LIFE) > 15_000) fail(scn, `an Archil user expires ${u.expiresAt ? Math.round((Date.parse(u.expiresAt) - sentAt) / 1000) + " s" : "never"} after the connect, not ${LIFE / 1000} s`);
    const st = await fetch(BASE + "/r/status", { headers: { "x-drive2disk-key": m.k } }).then((r) => r.json());
    out.status = { session: st.session, expiresInS: st.expires_in_s };
    if (st.session !== "live" || Math.abs(st.expires_in_s - (LIFE - MARGIN) / 1000) > 30) fail(scn, `status: ${JSON.stringify(out.status)}`);
    log(`${scn}: ${JSON.stringify(out)}`);
  } finally {
    await admin(`tokens/${t.id}/revoke`);
  }
  await checkQuiet(scn);
}

/** P18, a real life on production, in two halves 72 h apart. canary: one session connected and left alone; its token
 *  id, session, expiry and key go to CANARY_FILE (0600, never committed). canary-check (after the expiry): no rows of
 *  it, no Archil user of its token, status expired; then the token is revoked. Service-side only: what happens on a
 *  machine at the expiry was run with short lives (M2-M4). */
async function canary() {
  const scn = "canary"; record.scenarios[scn] = {};
  const { createHash, randomBytes } = await import("node:crypto");
  const K = (p) => p + randomBytes(32).toString("base64url"), H = (k) => createHash("sha256").update(k).digest("hex");
  const t = await newToken("canary-p18", (await liveFolders()).map((x) => x.key));
  const m = { s: randomBytes(4).toString("hex"), k: K("dsk_"), v: K("dsv_") };
  const sentAt = Date.now();
  const c = await call("/r/connect", { token: t.token, body: { route: "native", session: m.s, key_hash: H(m.k), view_hash: H(m.v), replaces: [] } });
  if (!c.ok) { await admin(`tokens/${t.id}/revoke`); return fail(scn, `connect: ${c.status} ${c.j.code}`); }
  const L = (await admin("ledger")).j, E = L.expiries?.[m.s];
  const disks = L.folders.filter((x) => x.disk_id && !x.removing).map((x) => x.disk_id);
  let archilExpiry = null;
  for (const d of disks) for (const u of ((await archil(`/api/disks/${d}`)).authorizedUsers ?? []).filter((u) => (u.nickname ?? "").startsWith(`r-${t.id}-`))) archilExpiry = u.expiresAt ?? archilExpiry;
  writeFileSync(process.env.CANARY_FILE, JSON.stringify({ tokenId: t.id, session: m.s, key: m.k, sentAt, E, archilExpiry, build: L.build }), { mode: 0o600 });
  record.scenarios[scn] = { build: L.build, sentAt: new Date(sentAt).toISOString(), serviceExpiry: E ? new Date(E).toISOString() : null, archilExpiry, users: await usersOf(t.id, disks) };
  log(`${scn}: ${JSON.stringify(record.scenarios[scn])}`);
}
async function canaryCheck() {
  const scn = "canary-check"; record.scenarios[scn] = {};
  const out = record.scenarios[scn];
  // The file may be gone (a new container): the token id, session and expiry then come from the environment, and
  // the status by key is skipped.
  let c;
  try { c = JSON.parse(readFileSync(process.env.CANARY_FILE, "utf8")); }
  catch { c = { tokenId: process.env.CANARY_TOKEN, session: process.env.CANARY_SESSION, E: Date.parse(process.env.CANARY_E), key: null }; }
  if (!c.tokenId || !c.E) return fail(scn, "no canary file and no CANARY_TOKEN / CANARY_E");
  out.checkedAfterExpiryS = Math.round((Date.now() - c.E) / 1000);
  if (Date.now() < c.E) return fail(scn, `too early: the expiry is in ${-out.checkedAfterExpiryS} s`);
  const L = (await admin("ledger")).j;
  const disks = L.folders.filter((x) => x.disk_id && !x.removing).map((x) => x.disk_id);
  out.build = L.build;
  out.rowsLeft = L.creds.filter((x) => x.token === c.tokenId).length;
  out.archilUsersLeft = await usersOf(c.tokenId, disks);
  const st = c.key ? await fetch(BASE + "/r/status", { headers: { "x-drive2disk-key": c.key } }).then((r) => r.json()) : { session: "ended", ended_reason: "expired", skipped: true };
  out.status = { session: st.session, reason: st.ended_reason ?? null, ...(st.skipped ? { skipped: "no key: the canary file was gone" } : {}) };
  if (out.rowsLeft) fail(scn, `${out.rowsLeft} rows of the canary's token are left after its expiry`);
  if (out.archilUsersLeft) fail(scn, `${out.archilUsersLeft} Archil users of the canary's token are left after its expiry`);
  if (st.session !== "ended" || st.ended_reason !== "expired") fail(scn, `status after the expiry: ${JSON.stringify(out.status)}`);
  await admin(`tokens/${c.tokenId}/revoke`);
  log(`${scn}: ${JSON.stringify(out)}`);
  await checkQuiet(scn);
}

const which = process.argv[2] ?? "check", trials = Number(process.argv[3] ?? 5);
const run = { check: async () => { record.scenarios.check = {}; await checkQuiet("check"); }, revoke: () => revoke(trials), remove: () => remove(trials), burst, faults, restart, names, endsession: () => endsession(trials), keys, rotate: () => rotate(trials), expiry: () => expiry(false), "expiry-restart": () => expiry(true), life, canary, "canary-check": canaryCheck, lineage,
  all: async () => { record.scenarios.check = {}; await checkQuiet("check"); await revoke(trials); await burst(); await faults(); await names(); await endsession(trials); await keys(); await rotate(trials); await remove(Math.max(1, Math.round(trials / 2))); } };
if (!run[which]) { console.error(`unknown scenario ${which}`); process.exit(2); }
try { await run[which](); } catch (e) { failures++; record.error = mask(e.message); log(`ERROR ${e.message}`); }
record.failures = failures; record.finished = new Date().toISOString();
if (process.env.OUT) { mkdirSync(process.env.OUT, { recursive: true }); writeFileSync(`${process.env.OUT}/${which}-${Date.now()}.json`, JSON.stringify(record, null, 1)); }
log(failures ? `${failures} FAILURE(S)` : "all checks passed");
process.exit(failures ? 1 : 0);
