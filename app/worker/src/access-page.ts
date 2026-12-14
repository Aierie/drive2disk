import { UI_CSS } from "./ui-style";

/** The admin page. Static HTML: the admin token is pasted once, kept in this tab (sessionStorage) and sent in an
 *  Authorization header with every call; it is never put in a URL.
 *  The e2e scripts (test/access-e2e.mjs, demo/make/record-page.mjs) drive this page by its ids, classes, data-*
 *  attributes, button labels and native confirm dialogs: keep those when restyling. */
export function renderAdminPage(base: string): string {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>drive2disk admin</title>
<style>
${UI_CSS}
 .badge.beta{height:18px;padding:0 7px;font-size:11px;vertical-align:1px;color:var(--info);background:var(--info-bg);border-color:color-mix(in srgb,var(--info) 25%,transparent)} .badge.beta::before{display:none}
 /* Sign-in with Google, admins */
 a.btn{display:flex;align-items:center;justify-content:center;gap:8px;height:36px;padding:0 14px;border-radius:6px;border:1px solid var(--pri);background:var(--pri);color:var(--pri-fg);font-size:13.5px;font-weight:500;text-decoration:none;margin-top:20px}
 a.btn:hover{background:color-mix(in srgb,var(--pri) 86%,var(--bg))}
 .login-card .or{margin:14px 0 0;text-align:center}
 .login-card #loginForm{margin-top:10px}
 .sub{margin-top:28px} #adminForm{border-radius:0 0 var(--r) var(--r)}
 #admins td:nth-child(2),#admins td:nth-child(3){white-space:nowrap;color:var(--mut)}
 .top-r #whoami strong{color:var(--fg);font-weight:500}
 /* Token form, one-time command, messages */
 .field-l{display:block;font-size:13px;font-weight:500;margin:0 0 8px}
 .field-h{font-size:12.5px;color:var(--mut);font-weight:400;margin-left:8px}
 .cmdrow{flex-wrap:nowrap} .cmdrow .cmdwrap{flex:1;min-width:0;margin:0}
 .panel-d{margin:0;border-top:1px solid var(--bd);padding:12px 16px} .panel-d p{margin:10px 0;max-width:80ch}
 #tokFolders{min-height:30px}
 .once{border:1px solid color-mix(in srgb,var(--ok) 45%,var(--bd));background:var(--panel);border-radius:var(--r);padding:16px;margin:12px 0;box-shadow:0 0 0 4px var(--ok-bg)}
 .once .title::before{content:"";display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--ok);margin-right:8px;vertical-align:1px}
 .once p{margin:6px 0 0}
 .msg{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:var(--z-toast);max-width:min(640px,calc(100vw - 32px));padding:12px 16px;border-radius:var(--r);background:var(--pri);color:var(--pri-fg);font-size:13.5px;box-shadow:0 8px 30px rgba(0,0,0,.18)}

 /* Login */
 #login{min-height:calc(100vh - 160px);display:grid;place-items:center}
 .login-card{width:100%;max-width:400px;padding:28px}
 .login-card h1{font-size:20px;font-weight:600;margin:14px 0 4px}
 .login-card form{margin-top:20px;display:grid;gap:10px}
 .login-card input{width:100%}
 .login-card #lost{margin-top:18px;border-top:1px solid var(--bd);padding-top:14px}
 .login-card #lost p{margin:8px 0}

 /* Alerts */
 #alEmails{width:100%;font:inherit;padding:8px 10px;border:1px solid var(--bd);border-radius:6px;background:var(--bg);color:var(--fg);resize:vertical}
 .al-open{margin:0 0 12px;padding:10px 14px} .al-open li{margin:4px 0}
 #alTestOut ul{margin:8px 0 0;padding-left:18px} .ok-t{color:var(--ok)} .err-t{color:var(--err,#b42318)}
 @media (max-width:640px){.top-in,main{padding-left:16px;padding-right:16px}.grid{grid-template-columns:1fr}.sec-h,.page-h{flex-direction:column;align-items:flex-start}.cmdrow{flex-wrap:wrap}.tbl table{min-width:640px}}
</style></head><body>
<header class="top">
 <div class="top-in">
  <div class="brand"><span class="mark" aria-hidden="true"><svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2"><circle cx="7" cy="7" r="4.5"/><path d="M10.5 10.5 14 14"/></svg></span>drive2disk</div>
  <div class="top-r" id="topActions"><span class="small mut" id="whoami"></span><button id="signOut" class="sm">Sign out</button></div>
 </div>
 <nav class="tabs hidden" id="tabs" aria-label="Sections"><a href="#sec-folders" class="on">Folders</a><a href="#sec-spaces">Spaces</a><a href="#sec-tokens">People &amp; access</a><a href="#sec-alerts">Alerts</a></nav>
</header>
<main>
<div id="msg" class="msg hidden" role="alert"></div>

<section id="login" class="hidden">
 <div class="panel login-card">
  <span class="mark" aria-hidden="true" style="width:32px;height:32px;border-radius:8px"><svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2"><circle cx="7" cy="7" r="4.5"/><path d="M10.5 10.5 14 14"/></svg></span>
  <h1>Sign in</h1>
  <a class="btn google" id="googleSignIn" href="/admin/signin"><svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="7" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M8 8h4.5A4.5 4.5 0 1 1 11 4.6" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>Sign in with Google</a>
  <p class="small mut or">or</p>
  <form id="loginForm"><input type="password" id="adminTok" placeholder="Admin token" autocomplete="off" aria-label="Admin token"><button>Sign in with the token</button></form>
  <details id="lost"><summary class="small">Lost or leaked the admin token?</summary>
   <p class="small">Run this in the service's folder. It prints a new admin token; the old one stops within seconds, and machines mounted with it lose their folders. Access you gave others keeps working. If it leaked, revoke any access you did not create.</p>
   <code class="cmd">T=$(node -e "process.stdout.write(require('crypto').randomBytes(24).toString('base64url'))") &amp;&amp; printf %s "$T" | npx wrangler secret put DS_ADMIN_TOKEN &amp;&amp; echo "New admin token: $T"</code>
  </details>
 </div>
</section>

<div id="app" class="hidden">
 <section class="blk" id="sec-folders">
  <div class="sec-h"><div><h2>Drive folders</h2><p>Read-only copies, synced about every minute.</p></div><div id="google" class="row"></div></div>
  <form id="addForm" class="row"><input class="wide" type="text" id="link" placeholder="https://drive.google.com/drive/folders/…" autocomplete="off" aria-label="Drive folder link"><button class="primary">Add folder</button></form>
  <div id="folders" class="mut grid">Loading…</div>
 </section>

 <section class="blk" id="sec-spaces">
  <div class="sec-h"><div><h2>Shared spaces</h2><p>Writable folders that live here, not in Drive.</p></div></div>
  <form id="spaceForm" class="row"><input class="wide" type="text" id="spaceName" placeholder="Space name" autocomplete="off" aria-label="Space name"><button class="primary">Create space</button></form>
  <div id="spaces" class="mut grid"></div>
 </section>

 <section class="blk" id="sec-tokens">
  <div class="sec-h"><div><h2>People &amp; access</h2></div></div>
  <form id="tokForm" class="panel">
   <div class="panel-b">
    <label class="field-l" for="tokName">Name</label>
    <div class="row"><input class="wide" type="text" id="tokName" placeholder="Who or what is it for?" autocomplete="off"></div>
    <label class="field-l" for="tokOwner" style="margin-top:12px">Their email <span class="field-h">optional. With it, they sign in at /me and connect their own machines. Without it, you get a command to run on the machine.</span></label>
    <div class="row"><input class="wide" type="email" id="tokOwner" autocomplete="off"></div>
    <div style="margin:16px 0 0"><div class="field-l">Can use</div><div id="tokFolders"></div></div>
   </div>
   <div class="panel-f"><label class="small mut" for="tokEnds">Expires (optional)</label><input type="datetime-local" id="tokEnds"><span style="flex:1"></span><button class="primary">Give access</button></div>
  </form>
  <div id="once" class="once hidden">
   <div class="title">Command for <span id="onceName"></span></div>
   <p class="small mut">Shown once. Run it as root on a Linux machine; the folders appear under <code>~/drive</code>.</p>
   <div class="cmdwrap"><code class="cmd" id="onceCmd"></code></div>
   <div class="row" style="margin-top:12px"><button id="copyOnce" class="primary">Copy command</button><button id="closeOnce">Done</button></div>
  </div>
  <div id="activeView"><div class="panel tbl" style="margin-top:12px"><table><thead><tr><th>Name</th><th>Can use</th><th>Machines</th><th>Last used</th><th></th></tr></thead><tbody id="tokens"></tbody></table></div>
  <div class="tblnote hidden" id="revNote"><a href="#sec-tokens" id="revLink"></a></div></div>
  <div id="revokedView" class="hidden">
   <div class="sec-h" style="margin:4px 0 0"><div><h2 style="font-size:14px">Revoked and expired access</h2></div><a href="#sec-tokens" id="revBack" class="small">← Back to active access</a></div>
   <div class="panel tbl" style="margin-top:10px"><table><thead><tr><th>Name</th><th>Created</th><th>Last used</th><th>Ended</th></tr></thead><tbody id="revTokens"></tbody></table></div>
  </div>
  <div id="adminsBlk" class="sub">
   <div class="sec-h"><div><h2 style="font-size:14px">Admins</h2><p>They sign in with Google and can do everything on this page.</p></div></div>
   <div class="panel"><div class="tbl"><table><thead><tr><th>Email</th><th>Added</th><th>By</th><th></th></tr></thead><tbody id="admins"></tbody></table></div>
   <form id="adminForm" class="panel-f"><input class="wide" type="email" id="adminEmail" placeholder="Email" autocomplete="off" aria-label="New admin's email"><button class="primary">Add admin</button></form></div>
  </div>
 </section>

 <section class="blk" id="sec-alerts">
  <div class="sec-h"><div><h2>Alerts</h2><p>Email and webhooks when a sync keeps failing, Google needs connecting again, or ended access is not removed. Only changes are sent: the problem, then its recovery.</p></div><button id="alTest" class="sm">Send a test</button></div>
  <div id="alOpen"></div>
  <div class="panel">
   <div class="panel-b">
    <label class="field-l" for="alEmails">Email <span class="field-h">one address per line, at most 10</span></label>
    <p id="alEmailNote" class="small mut" style="margin:0 0 8px"></p>
    <textarea id="alEmails" rows="3" autocomplete="off" spellcheck="false"></textarea>
    <div id="alEmailStatus" class="small mut"></div>
   </div>
   <div class="panel-f"><span style="flex:1"></span><button id="alSaveEmails" class="primary">Save addresses</button></div>
  </div>
  <div class="panel" style="margin-top:12px"><div class="tbl"><table><thead><tr><th>Webhook</th><th>Status</th><th>Last delivery</th><th></th></tr></thead><tbody id="alHooks"></tbody></table></div>
   <form id="alHookForm" class="panel-f"><input class="wide" type="text" inputmode="url" id="alHookUrl" placeholder="https://hooks.example.com/…" autocomplete="off" aria-label="Webhook URL"><button class="primary">Add webhook</button></form></div>
  <div id="alSecret" class="once hidden">
   <div class="title">Signing secret for <span id="alSecretHost"></span></div>
   <p class="small mut">Shown once. Give it to the receiver, which checks every delivery's signature with it (admin guide, Alerts).</p>
   <div class="cmdwrap"><code class="cmd" id="alSecretVal"></code></div>
   <div class="row" style="margin-top:12px"><button id="alSecretCopy" class="primary">Copy secret</button><button id="alSecretDone">Done</button></div>
  </div>
  <div id="alTestOut" class="small" style="margin-top:12px"></div>
 </section>

</div>
</main>

<script>
const BASE = ${JSON.stringify(base)};
const $ = (id) => document.getElementById(id);
const ICON_SPACE = '<span class="ico" aria-hidden="true" title="You can write here"><svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M3 13h3l7-7-3-3-7 7z"/><path d="M9 4l3 3"/></svg></span>';
const DOTS = '<svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><circle cx="3.5" cy="8" r="1.3"/><circle cx="8" cy="8" r="1.3"/><circle cx="12.5" cy="8" r="1.3"/></svg>';
let OPEN_MENU = null, VIEW = "active";
const h = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const when = (t) => t ? new Date(t).toLocaleString() : "never";
const ago = (t) => { if (!t) return "never"; const s = (Date.now() - Date.parse(t)) / 1000; return s < 90 ? Math.round(s) + " s ago" : s < 5400 ? Math.round(s / 60) + " min ago" : s < 172800 ? (s / 3600).toFixed(1) + " h ago" : Math.round(s / 86400) + " days ago"; };
let TOK = sessionStorage.getItem("dsAdmin") || "", STATE = null, timer = null;
// SSO: signed in with Google (the /me sign-in cookie) as someone on the admin list; no token in this tab.
let SSO = false;
function say(text) { const m = $("msg"); m.textContent = text || ""; m.classList.toggle("hidden", !text); }
async function api(method, path, body) {
  const r = await fetch(path, { method, headers: { "x-drive2disk-token": TOK, "content-type": "application/json" }, body: body ? JSON.stringify(body) : undefined, cache: "no-store" });
  const j = await r.json().catch(() => ({ error: "The service answered HTTP " + r.status + ".", next: "Reload the page; if it keeps failing, try again in a minute." }));
  if ((r.status === 401 && j.code === "not-admin") || j.code === "not-admin-email") { const was = TOK || SSO; TOK = ""; SSO = false; sessionStorage.removeItem("dsAdmin"); if (was) show(); }
  if (!r.ok) throw new Error((j.error || "Failed.") + (j.next ? " " + j.next : ""));
  return j;
}
function show() {
  const IN = !!TOK || SSO;
  $("login").classList.toggle("hidden", IN); $("app").classList.toggle("hidden", !IN);
  $("tabs").classList.toggle("hidden", !IN); $("topActions").classList.toggle("hidden", !IN);
  if (IN) { refresh(); clearInterval(timer); timer = setInterval(refresh, 3000); } else clearInterval(timer);
}
$("loginForm").onsubmit = async (e) => {
  e.preventDefault(); TOK = $("adminTok").value.trim(); $("adminTok").value = "";
  try { await api("GET", "/admin/api/state"); sessionStorage.setItem("dsAdmin", TOK); say(""); show(); }
  catch (err) { TOK = ""; say(err.message); show(); }
};
$("signOut").onclick = () => {
  if (SSO) { const f = document.createElement("form"); f.method = "post"; f.action = "/me/logout"; document.body.appendChild(f); f.submit(); return; }
  TOK = ""; sessionStorage.removeItem("dsAdmin"); show();
};
$("adminForm").onsubmit = async (e) => {
  e.preventDefault(); const email = $("adminEmail").value.trim(); if (!email) return;
  try { const r = await api("POST", "/admin/api/admins", { email }); $("adminEmail").value = ""; say(r.added ? email + " is an admin now. They sign in with Google on this page." : email + " was already an admin."); refresh(); }
  catch (err) { say(err.message); }
};
function renderAdmins(s) {
  const me = s.me && s.me.email;
  $("whoami").innerHTML = me ? "Signed in as <strong>" + h(me) + "</strong>" : "Admin token";
  $("admins").innerHTML = (s.admins || []).length ? s.admins.map((a) => '<tr><td>' + h(a.email) + (a.email === me ? ' <span class="small mut">(you)</span>' : "") + '</td><td title="' + h(when(a.added_at)) + '">' + h(ago(a.added_at)) + '</td><td>' + h(a.added_by) + '</td><td><button class="danger sm" data-rmadmin="' + h(a.email) + '">Remove</button></td></tr>').join("")
    : '<tr><td colspan="4" class="mut" style="text-align:center;padding:20px">No admins yet: only the admin token opens this page.</td></tr>';
}
const dur = (sec) => sec < 90 ? Math.round(sec) + " s" : sec < 5400 ? Math.round(sec / 60) + " min" : (sec / 3600).toFixed(1) + " h";
// The running update, from the same progress object an agent reads in service.json (drive2disk.py status, INDEXING).
const phase = (f) => {
  if (f.state === "queued") return "Starting…";
  const pr = f.progress || {}, ex = pr.extract, el = f.jobStartedAt ? dur((Date.now() - Date.parse(f.jobStartedAt)) / 1000) : "";
  let p = { checking: "Checking the folder", listing: "Listing files", copying: "Copying from Drive", extracting: "Reading file text", publishing: "Publishing" }[f.phase];
  if (!p) return "";
  if (f.phase === "copying" && pr.copied != null) p += ": " + pr.copied + " files copied" + (pr.drive_files != null ? " (" + pr.drive_files + " in the folder)" : "");
  else if (f.phase === "copying" && pr.drive_files != null) p += " (" + pr.drive_files + " files)";
  if (f.phase === "extracting" && ex && ex.files) {
    p += ": " + ex.done + " of " + ex.files + " files, " + ex.pending + " to go" + (ex.waiting ? ", " + ex.waiting + " waiting for a tool" : "")
      + (ex.updated_at && Date.now() - Date.parse(ex.updated_at) > 90000 ? ", last report " + dur((Date.now() - Date.parse(ex.updated_at)) / 1000) + " ago"
        : ex.eta_s ? ", about " + dur(ex.eta_s) + " left" : "");
  }
  return p + (el ? " · " + el + " so far" : "") + (pr.note ? " · " + pr.note : "");
};
const plural = (n, one) => Number(n).toLocaleString() + " " + one + (n === 1 ? "" : "s");
// Who can open a folder: the names of the active tokens that list it (the API gives only a count).
const shared = (key, n) => {
  const ns = ((STATE && STATE.tokens) || []).filter((t) => t.status === "active" && t.folders.some((f) => f.key === key)).map((t) => t.name);
  if (!ns.length) return n ? "Shared with " + plural(n, "person") : "Not shared yet";
  return "Shared with " + (ns.length <= 2 ? ns.join(" and ") : ns.slice(0, 2).join(", ") + " and " + (ns.length - 2) + " more");
};
// One fact per line. The counts come from the last finished sync (drive2disk.py indexing(), as status --json gives them).
function facts(f) {
  const s = f.summary || {}, ix = s.indexing, L = ['<div class="lead">' + h(shared(f.key, f.readers)) + '</div>'];
  if (f.summary) { L.push(h(plural(s.driveFiles ?? s.files ?? 0, "file"))); if (s.skipped) L.push(h(s.skipped + " skipped")); }
  if (ix) {
    const not = ix.files - ix.indexed, why = [ix.not_extracted ? ix.not_extracted + " not read yet" : "", ix.behind ? ix.behind + " behind Drive" : "",
      ix.waiting ? ix.waiting + " waiting for a tool" : ""].filter(Boolean).join(", ");
    L.push(not ? '<span title="' + h(why) + '">' + h(not + " indexing") + '</span>' : "All indexed");
    if (ix.no_text) L.push(h(ix.no_text + " with no text"));
  } else if (f.summary) { const n = Math.max(0, (s.files ?? 0) - (s.skipped ?? 0)); L.push(n === (s.driveFiles ?? s.files ?? 0) ? "All searchable" : h(n.toLocaleString() + " searchable")); }
  L.push(f.inSyncAsOf ? '<span title="' + h(when(f.inSyncAsOf)) + '">Synced ' + h(ago(f.inSyncAsOf)) + '</span>' : "Not synced yet");
  return '<div class="facts">' + L.map((x) => x.startsWith("<div") ? x : '<div>' + x + '</div>').join("") + '</div>';
}
const menu = (key, items) => items ? '<details class="menu" data-menu="' + h(key) + '"><summary aria-label="More actions" title="More actions">' + DOTS + '</summary><div class="menu-b">' + items + '</div></details>' : "";
function folderCard(f) {
  const s = f.summary || {}, labels = { ready: "Ready", syncing: "Syncing", queued: "Starting", error: "Needs attention", removing: "Removing" };
  let label = labels[f.state] || f.state; if (f.state === "ready" && f.pendingChanges) label = "Ready · updating";
  let b = "";
  if (f.state === "syncing" || f.state === "queued") b += '<div class="small phase">' + h(phase(f)) + '</div>';
  if (f.state === "error") b += '<div class="small error">' + h(f.lastError) + '</div>';
  b += facts(f);
  if (s.skippedList && s.skippedList.length) b += '<details><summary>Skipped files and why</summary><ul>' + s.skippedList.map((x) => '<li><code>' + h(x.path) + '</code>: ' + h(x.reason) + '</li>').join("") + '</ul></details>';
  const items = (f.link && f.link.indexOf('https://drive.google.com/') === 0 ? '<a href="' + h(f.link) + '" target="_blank" rel="noopener">Open in Drive</a>' : "")
    + (f.state === "removing" ? "" : '<button class="danger" data-rm="' + h(f.key) + '" data-title="' + h(f.title) + '">Remove folder…</button>');
  return '<div class="card" data-key="' + h(f.key) + '" data-state="' + h(f.state) + '"><div class="card-h"><div class="title">' + h(f.title) + '</div><div class="card-act"><span class="badge ' + h(f.state) + '">' + h(label) + '</span>' + menu(f.key, items) + '</div></div><div class="card-b">' + b + '</div></div>';
}
// Write-back to Drive (beta; STATE.writeback is null when the deploy has it off): the space copied one way to one
// Drive folder, fixed the first time it is turned on.
function wbBlock(f) {
  const w = (STATE.writeback || []).find((x) => x.key === f.key);
  if (!w || !w.enabled) return w && w.dest ? '<div class="small mut wb">Write-back to Drive (beta) is off. It writes only to <a href="' + h(w.dest.link) + '" target="_blank" rel="noopener">' + h(w.dest.name) + '</a>.</div>' : "";
  const s = w.stats || {}, L = [];
  L.push('<span class="lead">Write-back to Drive</span> <span class="badge beta">beta</span> to <a href="' + h(w.dest.link) + '" target="_blank" rel="noopener">' + h(w.dest.name) + '</a>');
  L.push(w.running ? "Copying now" : w.lastOkAt ? '<span title="' + h(when(w.lastOkAt)) + '">Last copied ' + h(ago(w.lastOkAt)) + '</span>' : "Not copied yet");
  L.push(h(plural(w.filesInDrive, "file")) + " in Drive · " + h(plural(w.totals.files, "file")) + " sent since it was turned on");
  if (s.at) L.push("Last round: " + h([s.created + " new", s.updated + " updated", s.trashed + " to Drive's trash", s.moved ? s.moved + " moved back" : "", s.conflicts ? s.conflicts + " edited in Drive and overwritten" : "", s.waiting ? s.waiting + " still being written" : "", s.deferred ? s.deferred + " next round" : ""].filter(Boolean).join(", ")));
  if (s.refusedCount) L.push('<details><summary>' + h(plural(s.refusedCount, "file")) + ' not copied, and why</summary><ul>' + s.refused.map((x) => '<li><code>' + h(x.path) + '</code>: ' + h(x.why) + '</li>').join("") + '</ul></details>');
  if (s.held) L.push('<span class="error">' + h(plural(s.held, "deletion")) + ' held back: that many at once looks like a lost disk, not a person.</span> <button class="sm" data-wb="allow-deletes" data-key="' + h(f.key) + '">Allow them once</button>');
  if (w.lastError) L.push('<span class="error">' + h(w.lastError) + '</span>');
  if (w.grant !== "ok") L.push('<span class="error">' + (w.grant === "missing" ? "Google write-back access is missing: turn write-back on again." : "Google granted more than drive.file: reconnect.") + '</span>');
  return '<div class="facts wb" style="margin-top:8px">' + L.map((x) => '<div>' + x + '</div>').join("") + '<div><button class="sm" data-wb="now" data-key="' + h(f.key) + '">Copy to Drive now</button></div></div>';
}
function spaceCard(f) {
  const going = f.state === "removing", w = (STATE.writeback || []).find((x) => x.key === f.key);
  const b = '<div class="facts"><div class="lead">' + h(shared(f.key, f.readers)) + '</div><div title="' + h(when(f.createdAt)) + '">Created ' + h(new Date(f.createdAt).toLocaleDateString()) + '</div></div>' + (going ? "" : wbBlock(f));
  const wbItem = going || !STATE.writeback ? "" : w && w.enabled ? '<button data-wb="off" data-key="' + h(f.key) + '">Turn off write-back</button>'
    : '<button data-wb="on" data-key="' + h(f.key) + '" data-title="' + h(f.title) + '" data-dest="' + h(w && w.dest ? w.dest.name : "") + '">Write back to Drive (beta)…</button>';
  const items = going ? "" : wbItem + '<button class="danger" data-rmspace="' + h(f.key) + '" data-title="' + h(f.title) + '">Delete space…</button>';
  return '<div class="card" data-key="' + h(f.key) + '" data-state="' + h(f.state) + '"><div class="card-h"><div class="card-t">' + ICON_SPACE + '<div class="title">' + h(f.title) + '</div></div><div class="card-act"><span class="badge ' + (going ? "removing" : "ready") + '">' + (going ? "Deleting" : "Ready") + '</span>' + menu(f.key, items) + '</div></div><div class="card-b">' + b + '</div></div>';
}
function tokenRow(t) {
  const n = (t.sessions || []).length;
  return '<tr data-token="' + h(t.id) + '"><td>' + h(t.name) + (t.owner ? '<div class="small mut">shared with ' + h(t.owner) + (t.created_by ? " by " + h(t.created_by) : "") + '</div>' : "") + (t.ends_at ? '<div class="small mut">expires ' + h(when(t.ends_at)) + '</div>' : "") + '</td><td>'
    + (t.folders.length ? t.folders.map((f) => h(f.title) + (f.write ? ' <span class="small mut">(can write)</span>' : "")).join(", ") : '<span class="mut">Nothing left</span>') + '</td><td>' + (n ? plural(n, "machine") : "None yet") + '</td><td>' + h(t.last_used_at ? ago(t.last_used_at) : "never")
    + '</td><td><button class="danger sm" data-revoke="' + h(t.id) + '" data-name="' + h(t.name) + '">Revoke</button></td></tr>'
    + (t.sessions || []).map((m) => machineRow(t.id, t.name, m)).join("");
}
function oldRow(t) {
  const st = t.status === "revoked" ? "Revoked " + when(t.revoked_at) : "Expired " + when(t.ends_at);
  return '<tr data-token="' + h(t.id) + '"><td>' + h(t.name) + '</td><td>' + h(when(t.created_at)) + '</td><td>' + h(t.last_used_at ? ago(t.last_used_at) : "never") + '</td><td><span class="badge ' + h(t.status) + '">' + h(st) + '</span></td></tr>';
}
function setView(v) {
  VIEW = v; $("activeView").classList.toggle("hidden", v !== "active"); $("revokedView").classList.toggle("hidden", v === "active");
  $("tokForm").classList.toggle("hidden", v !== "active"); if (v !== "active") $("once").classList.add("hidden");
  refresh().then(() => { $("sec-tokens").scrollIntoView({ block: "start" }); spy(); });
}
// One line per machine of the token: holding it now, or ran out and still able to renew with its key. End stops that
// machine (every session of it) only: the token and its other machines keep working.
function machineRow(id, name, m) {
  return '<tr class="machine" data-session="' + h(m.session) + '"><td colspan="4" class="small mut">Machine ' + h(m.session) + (m.label ? ' (' + h(m.label) + ')' : '') + ' · connected ' + h(when(m.issued_at))
    + ' · seen ' + h(m.seen_at ? ago(m.seen_at) : "never") + ' · '
    + (m.expired ? 'access ran out ' + h(when(m.expires_at)) + ', can renew until ' + h(when(m.renew_until))
      : h(m.folders.join(", ")) + (m.writable.length ? ' (can write: ' + h(m.writable.join(", ")) + ')' : ""))
    + '</td><td><button class="danger sm" data-endsession="' + h(m.session) + '" data-token="' + h(id) + '" data-name="' + h(name) + '">End</button></td></tr>';
}
async function refresh() {
  try {
    const s = STATE = await api("GET", "/admin/api/state");
    renderAdmins(s);
    $("google").innerHTML = s.connected
      ? '<span class="small mut">Google</span><span class="badge ready">Connected</span><button class="danger sm" id="disc">Disconnect</button>'
      : '<span class="small mut">Google</span><span class="badge removing">Not connected</span><button class="primary sm" id="conn">Connect Google</button>';
    if ($("disc")) $("disc").onclick = disconnect; if ($("conn")) $("conn").onclick = connect;
    const drive = s.folders.filter((f) => f.kind !== "space"), spaces = s.folders.filter((f) => f.kind === "space");
    $("folders").innerHTML = drive.length ? drive.map(folderCard).join("") : '<div class="empty" style="grid-column:1/-1"><p>' + (s.connected ? "No folders yet." : "No folders yet. Connect Google to add one.") + '</p></div>';
    $("folders").classList.toggle("mut", !drive.length);
    $("spaces").classList.toggle("mut", !spaces.length);
    $("spaces").innerHTML = spaces.length ? spaces.map(spaceCard).join("") : '<div class="empty" style="grid-column:1/-1"><p>No spaces yet. Name one above to create it.</p></div>';
    const ticked = new Set([...document.querySelectorAll("#tokFolders input.use:checked")].map((x) => x.value));
    const wticked = new Set([...document.querySelectorAll("#tokFolders input.wr:checked")].map((x) => x.value));
    const avail = s.folders.filter((f) => f.state !== "removing");
    const want = avail.map((f) => f.key).join(",");
    if ($("tokFolders").dataset.keys !== want) {
      $("tokFolders").dataset.keys = want;
      $("tokFolders").innerHTML = avail.length ? avail.map((f) => (f.kind === "space" ? '<span class="pair">' : "") + '<label class="chk"><input type="checkbox" class="use" value="' + h(f.key) + '"' + (ticked.has(f.key) ? " checked" : "") + '>' + h(f.title) + (f.kind === "space" ? ' <span class="small mut">(space)</span>' : "") + '</label>'
        + (f.kind === "space" ? '<label class="chk wrl small"><input type="checkbox" class="wr" value="' + h(f.key) + '"' + (wticked.has(f.key) ? " checked" : "") + '>can write</label></span>' : "")).join("") : '<span class="mut small">Add a folder or a space first.</span>';
    }
    const live = s.tokens.filter((t) => t.status === "active"), old = s.tokens.filter((t) => t.status !== "active");
    $("tokens").innerHTML = (live.length ? live.map(tokenRow).join("") : '<tr><td colspan="5" class="mut" style="text-align:center;padding:28px">Nobody has access right now.</td></tr>')
      + ((s.adminSessions || []).length ? '<tr class="group"><td colspan="5">Admin token</td></tr>' + s.adminSessions.map((m) => machineRow("admin", "the admin token", m)).join("") : "");
    $("revNote").classList.toggle("hidden", !old.length); $("revLink").textContent = "Revoked and expired access (" + old.length.toLocaleString() + ") →";
    if (VIEW === "revoked") $("revTokens").innerHTML = old.length ? old.map(oldRow).join("") : '<tr><td colspan="4" class="mut" style="text-align:center;padding:28px">None.</td></tr>';
    refreshAlerts();
    if (OPEN_MENU) { const d = document.querySelector('details.menu[data-menu="' + CSS.escape(OPEN_MENU) + '"]'); if (d) d.open = true; else OPEN_MENU = null; }
  } catch (e) { if (TOK) say(e.message); }
}
// ---------------------------------------------------------------- Alerts
const AL_KIND = { "google.reconnect_needed": "Google needs connecting again", "folder.sync_failing": "Sync keeps failing", "folder.stuck": "Sync not finishing", "folder.removal_stuck": "Removal keeps failing", "access.cleanup_stuck": "Ended access not removed yet" };
async function refreshAlerts() {
  let a; try { a = await api("GET", "/admin/api/alerts"); } catch { return; }
  $("alEmailNote").textContent = a.email.problem || ("Sent from " + a.email.from + ".");
  $("alEmailNote").className = "small " + (a.email.problem ? "err-t" : "mut");
  const list = a.email.recipients.map((r) => r.address).join("\\n");
  if (document.activeElement !== $("alEmails") && $("alEmails").dataset.saved !== list) { $("alEmails").value = list; $("alEmails").dataset.saved = list; }
  $("alEmailStatus").innerHTML = a.email.recipients.filter((r) => r.last).map((r) => h(r.address) + ": " + (r.last.ok ? '<span class="ok-t">sent</span>' : '<span class="err-t">' + h(r.last.detail) + '</span>') + " · " + h(ago(r.last.at))).join("<br>");
  $("alHooks").innerHTML = a.webhooks.length ? a.webhooks.map((w) => '<tr><td><code>' + h(w.host) + '</code>' + (w.old_secret_until ? '<div class="small mut">old secret also signs until ' + h(when(w.old_secret_until)) + '</div>' : "") + '</td><td>'
      + (w.enabled ? (w.fails ? '<span class="badge error">Failing (' + w.fails + ')</span>' : '<span class="badge ready">On</span>') : w.disabled_at ? '<span class="badge error">Turned off after failures</span>' : '<span class="badge queued">Off</span>')
      + '</td><td class="small">' + (w.last_attempt_at ? h(ago(w.last_attempt_at)) + ": " + h(w.last_result || "") : "never") + '</td><td style="white-space:nowrap">'
      + '<button class="sm" data-alhook="' + h(w.id) + '" data-alact="rotate" data-host="' + h(w.host) + '">Rotate secret</button> '
      + '<button class="sm" data-alhook="' + h(w.id) + '" data-alact="' + (w.enabled ? "disable" : "enable") + '">' + (w.enabled ? "Turn off" : "Turn on") + '</button> '
      + '<button class="danger sm" data-alhook="' + h(w.id) + '" data-alact="remove" data-host="' + h(w.host) + '">Remove</button></td></tr>').join("")
    : '<tr><td colspan="4" class="mut" style="text-align:center;padding:20px">No webhooks.</td></tr>';
  const off = a.webhooks.filter((w) => w.disabled_at && !w.enabled);
  $("alOpen").innerHTML = (a.open.length || off.length) ? '<div class="panel al-open"><strong>Open problems</strong><ul>' + a.open.map((o) => '<li><span class="badge error">' + h(AL_KIND[o.kind] || o.kind) + '</span> ' + h(o.subject) + ': ' + h(o.reason) + ' <span class="small mut">since ' + h(ago(o.since)) + '</span></li>').join("")
    + off.map((w) => '<li><span class="badge error">Webhook turned off</span> ' + h(w.host) + ' after repeated failed deliveries. Fix the receiver, then Turn on.</li>').join("") + '</ul></div>' : "";
}
$("alSaveEmails").onclick = async () => {
  try { const r = await api("POST", "/admin/api/alerts/emails", { emails: $("alEmails").value }); $("alEmails").dataset.saved = ""; $("alEmails").blur(); say(r.emails.length ? "Alert emails saved (" + r.emails.length + ")." : "No alert emails."); refreshAlerts(); } catch (err) { say(err.message); }
};
$("alHookForm").onsubmit = async (e) => {
  e.preventDefault();
  try { const r = await api("POST", "/admin/api/alerts/webhooks", { url: $("alHookUrl").value.trim() }); $("alHookUrl").value = ""; showSecret(r.host, r.secret); refreshAlerts(); } catch (err) { say(err.message); }
};
function showSecret(host, secret) { $("alSecretHost").textContent = host; $("alSecretVal").textContent = secret; $("alSecret").classList.remove("hidden"); }
$("alSecretDone").onclick = () => { $("alSecret").classList.add("hidden"); $("alSecretVal").textContent = ""; };
$("alSecretCopy").onclick = async () => { try { await navigator.clipboard.writeText($("alSecretVal").textContent); $("alSecretCopy").textContent = "Copied"; setTimeout(() => $("alSecretCopy").textContent = "Copy secret", 1500); } catch { say("Copy failed. Select the secret and copy it by hand."); } };
$("alTest").onclick = async () => {
  $("alTestOut").textContent = "Sending…";
  try { const r = await api("POST", "/admin/api/alerts/test"); $("alTestOut").innerHTML = "Test sent:<ul>" + r.results.map((x) => '<li>' + h(x.target) + ': ' + (x.ok ? '<span class="ok-t">' + h(x.detail) + '</span>' : '<span class="err-t">' + h(x.detail) + '</span>') + '</li>').join("") + "</ul>"; refreshAlerts(); }
  catch (err) { $("alTestOut").textContent = err.message; }
};
document.addEventListener("click", async (e) => {
  const b = e.target.closest && e.target.closest("[data-alhook]"); if (!b) return;
  const id = b.dataset.alhook, act = b.dataset.alact;
  if (act === "rotate" && !confirm("Make a new signing secret for " + b.dataset.host + "? The old one keeps signing for 24 hours, so put the new one in the receiver within that time.")) return;
  if (act === "remove" && !confirm("Remove the webhook " + b.dataset.host + "? Its secret is deleted.")) return;
  try { const r = await api("POST", "/admin/api/alerts/webhooks/" + encodeURIComponent(id) + "/" + act); if (r.secret) showSecret(b.dataset.host, r.secret); refreshAlerts(); } catch (err) { say(err.message); }
});
async function connect() { try { const r = await api("POST", "/admin/api/connect"); location.href = r.url; } catch (e) { say(e.message); } }
async function disconnect() {
  if (!confirm("Disconnect Google? Every Drive folder copy is deleted, and access that covered only Drive folders stops working. Spaces are kept. Drive itself is not touched.")) return;
  try { const r = await api("POST", "/admin/api/disconnect"); say("Google disconnected. " + r.foldersRemoving + " Drive folders are being deleted. Access that covered only Drive folders was deleted. Spaces are kept."); refresh(); } catch (e) { say(e.message); }
}
$("addForm").onsubmit = async (e) => {
  e.preventDefault(); const link = $("link").value.trim(); if (!link) return say("Paste a Drive folder link first.");
  try { const r = await api("POST", "/admin/api/folders", { link }); if (r.consent) { location.href = r.consent; return; }
    $("link").value = ""; say(r.existed ? "That folder is already added." : ""); refresh(); } catch (err) { say(err.message); }
};
$("spaceForm").onsubmit = async (e) => {
  e.preventDefault(); const name = $("spaceName").value.trim(); if (!name) return say("Name the space first.");
  try { const r = await api("POST", "/admin/api/spaces", { name }); $("spaceName").value = ""; say(r.existed ? "A space with that name already exists." : ""); refresh(); } catch (err) { say(err.message); }
};
document.addEventListener("toggle", (e) => {
  const d = e.target; if (!d.classList || !d.classList.contains("menu")) return;
  if (d.open) { OPEN_MENU = d.dataset.menu; document.querySelectorAll("details.menu[open]").forEach((x) => { if (x !== d) x.open = false; }); }
  else if (OPEN_MENU === d.dataset.menu && !d.isConnected) return; else if (OPEN_MENU === d.dataset.menu) OPEN_MENU = null;
}, true);
const closeMenus = () => { OPEN_MENU = null; document.querySelectorAll("details.menu[open]").forEach((x) => x.open = false); };
addEventListener("keydown", (e) => { if (e.key === "Escape") closeMenus(); });
$("revLink").onclick = (e) => { e.preventDefault(); setView("revoked"); };
$("revBack").onclick = (e) => { e.preventDefault(); setView("active"); };
document.addEventListener("click", async (e) => {
  const ra = e.target.closest && e.target.closest("[data-rmadmin]");
  if (ra) {
    const email = ra.dataset.rmadmin, self = STATE && STATE.me && STATE.me.email === email;
    if (!confirm("Remove " + email + " as an admin?" + (self ? " That is you: you lose this page at once." : " They lose this page at once; folders shared with them stay shared."))) return;
    try { await api("POST", "/admin/api/admins/remove", { email }); say(email + " is no longer an admin."); refresh(); } catch (err) { say(err.message); }
    return;
  }
  const t = e.target;
  if (!(t.closest && t.closest("details.menu"))) closeMenus();
  if (t.dataset && (t.dataset.rm || t.dataset.rmspace || t.dataset.wb)) closeMenus();
  if (t.dataset && t.dataset.wb) {
    const a = t.dataset.wb, key = t.dataset.key;
    if (a === "on" && !confirm(t.dataset.dest ? 'Turn write-back on again? The space "' + t.dataset.title + '" is copied to its Drive folder "' + t.dataset.dest + '" again, one way, every 10 minutes.'
      : 'Write back "' + t.dataset.title + '" to Drive (beta)? A new folder is made in your My Drive and the space is copied there, one way, every 10 minutes: files deleted from the space go to the Drive trash, and changes made in Drive are overwritten. The folder cannot be changed later; for another one, make a new space. Google asks for access to the files this app makes (drive.file), nothing else.')) return;
    if (a === "off" && !confirm("Turn off write-back? The Drive folder and its files stay as they are. Turning it on again goes on in the same folder.")) return;
    try { const r = await api("POST", "/admin/api/spaces/" + encodeURIComponent(key) + "/writeback", { action: a }); if (r.consent) { location.href = r.consent; return; }
      say(a === "on" ? "Write-back is on." : a === "off" ? "Write-back is off." : "Copying to Drive now."); refresh(); } catch (err) { say(err.message); }
  }
  if (t.dataset && t.dataset.rmspace) {
    const typed = prompt('Delete the space "' + t.dataset.title + '"? Its files are deleted for good. Type the space name to confirm.');
    if (typed === null) return;
    if (typed !== t.dataset.title) return say("The name did not match. Nothing was deleted.");
    try { await api("POST", "/admin/api/folders/" + encodeURIComponent(t.dataset.rmspace) + "/remove", { confirm: typed }); refresh(); } catch (err) { say(err.message); }
  }
  if (t.dataset && t.dataset.rm) {
    if (!confirm('Remove "' + t.dataset.title + '"? Its copy is deleted and everyone loses access to it. Drive is not touched.')) return;
    try { await api("POST", "/admin/api/folders/" + encodeURIComponent(t.dataset.rm) + "/remove"); refresh(); } catch (err) { say(err.message); }
  }
  if (t.dataset && t.dataset.endsession) {
    if (!confirm('End machine ' + t.dataset.endsession + ' of "' + t.dataset.name + '"? It loses access within about a minute. Other machines keep working, and this one can reconnect by running the command again.')) return;
    try { const r = await api("POST", "/admin/api/tokens/" + encodeURIComponent(t.dataset.token) + "/sessions/" + encodeURIComponent(t.dataset.endsession) + "/end"); say('Ended machine ' + t.dataset.endsession + (r.credentialsLeft ? " (its access is being removed)." : ".")); refresh(); } catch (err) { say(err.message); }
  }
  if (t.dataset && t.dataset.revoke) {
    if (!confirm('Revoke "' + t.dataset.name + '"? Every machine using it loses access within about a minute. This cannot be undone.')) return;
    try { await api("POST", "/admin/api/tokens/" + encodeURIComponent(t.dataset.revoke) + "/revoke"); say('Revoked "' + t.dataset.name + '".'); refresh(); } catch (err) { say(err.message); }
  }
});
$("tokForm").onsubmit = async (e) => {
  e.preventDefault();
  const folders = [...document.querySelectorAll("#tokFolders input.use:checked")].map((x) => x.value);
  const write = [...document.querySelectorAll("#tokFolders input.wr:checked")].map((x) => x.value).filter((k) => folders.includes(k));
  const ends = $("tokEnds").value ? new Date($("tokEnds").value).toISOString() : null;
  try {
    const owner = $("tokOwner").value.trim();
    const r = await api("POST", "/admin/api/tokens", { name: $("tokName").value, folders, write, ends, ...(owner ? { owner } : {}) });
    if (r.owner) say("Shared with " + r.owner + ". They sign in at " + location.origin + "/me to connect their machines.");
    else { $("onceName").textContent = r.name; $("onceCmd").textContent = r.command; $("once").classList.remove("hidden"); }
    $("tokOwner").value = ""; $("tokName").value = ""; $("tokEnds").value = ""; document.querySelectorAll("#tokFolders input").forEach((x) => x.checked = false); if (!r.owner) say(""); refresh();
  } catch (err) { say(err.message); }
};
async function copy(text, btn) { try { await navigator.clipboard.writeText(text); btn.textContent = "Copied"; setTimeout(() => btn.textContent = "Copy command", 1500); } catch { say("Copy failed. Select the command and copy it by hand."); } }
$("copyOnce").onclick = () => copy($("onceCmd").textContent, $("copyOnce"));
$("closeOnce").onclick = () => { $("once").classList.add("hidden"); $("onceCmd").textContent = ""; };
const q = new URLSearchParams(location.search); if (q.get("m")) say(q.get("m")); if (location.search) history.replaceState(null, "", "/admin");
// Underline the section in view.
const tabs = [...document.querySelectorAll("#tabs a")];
const spy = () => { let cur = tabs[0]; for (const a of tabs) { const el = document.querySelector(a.getAttribute("href")); if (el && el.getBoundingClientRect().top < 140) cur = a; } tabs.forEach((a) => a.classList.toggle("on", a === cur)); };
addEventListener("scroll", spy, { passive: true });
// No token in this tab: maybe signed in with Google as an admin (the sign-in cookie goes with the request).
if (TOK) show();
else fetch("/admin/api/state", { cache: "no-store" }).then(async (r) => {
  const j = await r.json().catch(() => ({}));
  if (r.ok) SSO = true; else if (j.code === "not-admin-email") say(j.error + " " + (j.next || ""));
  show();
}, () => show());
</script></body></html>`;
}
