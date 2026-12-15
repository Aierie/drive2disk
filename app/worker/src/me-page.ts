/** The pages people see at this service (sign-in steps, /me, signed out), in the admin page's look (src/ui-style.ts).
 *  test/mcp/local-e2e.mjs, demo/make/qa-browser.mjs and demo/make/record-qa.py drive /me by its ids, data-*
 *  attributes, button labels, the "Machines" heading and native confirm dialogs: keep those when restyling.
 *  No Worker imports here, so the page can be rendered with made-up data outside the Worker. */
import { MARK_SVG, UI_CSS } from "./ui-style";
import type { EnvToken, PairInfo } from "./mcp";

export const esc = (v: string) => v.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

export interface Grant {
  id: string; name: string; ends_at: string | null; shared_by?: string | null;
  folders: { key: string; title: string; kind: string; write: boolean }[];
  machines: { session: string; label: string | null; issued_at: string | null; seen_at: string | null; expires_at: string | null; folders: string[]; renews?: boolean }[];
}

/** Every page here wears the admin page's look (src/ui-style.ts). A narrow card for sign-in steps; /me is wide and
 *  carries its own Sign out in the header. */
const PAGE_CSS = `
 [hidden]{display:none!important}
 main.narrow{min-height:calc(100vh - 57px);display:grid;place-items:center;padding-top:28px;padding-bottom:56px}
 .sheet{padding:28px;width:100%;max-width:460px} .sheet .mark{width:32px;height:32px;border-radius:8px}
 .sheet h1{font-size:20px;font-weight:600;margin:14px 0 8px} .sheet p{margin:10px 0;color:var(--mut)} .sheet strong{color:var(--fg)}
 .sheet form{margin-top:20px} .sheet form .row{gap:8px}
 a.btn{display:inline-flex;align-items:center;height:36px;padding:0 14px;border-radius:6px;border:1px solid var(--pri);background:var(--pri);color:var(--pri-fg);font-size:13.5px;font-weight:500;text-decoration:none}
 .warn,.banner{background:var(--warn-bg);border:1px solid color-mix(in srgb,var(--warn) 35%,var(--bd));color:var(--fg)!important;padding:10px 12px;border-radius:6px;font-size:13.5px}
 .banner{margin:0 0 20px;font-weight:500}
 .page-h p{margin:4px 0 0;font-size:13.5px}
 .strong{font-weight:500;white-space:nowrap}
 .grant tbody td:nth-child(5){white-space:nowrap;color:var(--mut);font-variant-numeric:tabular-nums}
 .mono{font-family:ui-monospace,"SF Mono",SFMono-Regular,Menlo,Consolas,monospace;letter-spacing:.02em}
 .grant .folders{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:8px;margin:0 0 8px}
 .fold{display:flex;flex-direction:column;gap:2px;padding:10px 14px;border:1px solid var(--bd);border-radius:var(--r);background:var(--panel);box-shadow:var(--shadow)}
 .part{margin-top:24px} .part h3{font-size:14px;font-weight:600;margin:0 0 10px}
 .part .help{margin:-4px 0 10px;color:var(--mut);font-size:13.5px;max-width:80ch}
 .part .empty{margin-top:0;padding:20px 16px}
 .part form.create{margin-top:10px}
 .part .row .small{max-width:80ch}
 .field-l{display:block;font-size:13px;font-weight:500;margin:0 0 8px} .field-l.gap{margin-top:16px}
 .field-h{font-size:12.5px;color:var(--mut);font-weight:400;margin-left:8px}
 #connect .panel-b{padding:12px 16px} #connect .cmdwrap{margin:0} #connect input[name=pair]{width:200px;font-family:ui-monospace,"SF Mono",SFMono-Regular,Menlo,Consolas,monospace;text-transform:uppercase}
 label.opt{display:flex;gap:10px;align-items:flex-start;margin:12px 0 0;cursor:pointer;font-size:13.5px;max-width:80ch}
 label.opt input{margin-top:3px} label.opt>span{display:flex;flex-direction:column;gap:2px}
 .approve{margin:0 0 8px;border-color:color-mix(in srgb,var(--info) 55%,var(--bd));box-shadow:0 0 0 4px var(--info-bg)}
 .approve h2{font-size:16px;font-weight:600;margin:0 0 10px}
 .approve dl{margin:0 0 12px} .approve .note{margin:0;font-size:13.5px;color:var(--mut);max-width:80ch} .approve .note strong{color:var(--fg)}
 .approve form{border-top:1px solid var(--bd);padding:16px} .approve form .row{margin-top:14px}
 .approve.bad{border-color:color-mix(in srgb,var(--bad) 45%,var(--bd));box-shadow:0 0 0 4px var(--bad-bg)}
 .approve p.ok{margin:0;color:var(--fg)}
 .once{border:1px solid color-mix(in srgb,var(--ok) 45%,var(--bd));background:var(--panel);border-radius:var(--r);padding:16px;margin:24px 0 12px;box-shadow:0 0 0 4px var(--ok-bg)}
 .once .title{font-weight:600;margin:0 0 10px}
 .once .title::before{content:"";display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--ok);margin-right:8px;vertical-align:1px}
 .once p{margin:10px 0 0;font-size:13.5px} .once ul{margin:6px 0 0;padding-left:20px;font-size:13.5px} .once li{margin:4px 0}
 .cmdrow{flex-wrap:nowrap} input.code{font:12.5px/1.6 ui-monospace,"SF Mono",SFMono-Regular,Menlo,Consolas,monospace;background:var(--code);color:var(--code-fg);border-color:var(--bd)}
 .msg{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:var(--z-toast);max-width:min(640px,calc(100vw - 32px));margin:0;padding:12px 16px;border-radius:var(--r);background:var(--pri);color:var(--pri-fg);font-size:13.5px;box-shadow:0 8px 30px rgba(0,0,0,.18);cursor:pointer}
 .msg:empty{display:none}
 .top-r form{margin:0} .top-r .sm-link{font-size:13px;font-weight:500;margin-right:4px}
 @media (max-width:640px){.top-in,main{padding-left:16px;padding-right:16px}.sec-h,.page-h{flex-direction:column;align-items:flex-start}.cmdrow{flex-wrap:wrap}.tbl table{min-width:640px}.top-r .who{display:none}}
`;

export function page(title: string, body: string, status = 200, headers = new Headers(), shell: { wide?: boolean; right?: string } = {}) {
  headers.set("content-type", "text/html; charset=utf-8");
  const main = shell.wide ? `<main>${body}</main>` : `<main class="narrow"><div class="panel sheet"><span class="mark" aria-hidden="true">${MARK_SVG.replace(/"12"/g, '"16"')}</span>${body}</div></main>`;
  return new Response(`<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${esc(title)}</title>
<style>${UI_CSS}${PAGE_CSS}</style></head><body>
<header class="top"><div class="top-in"><div class="brand"><span class="mark" aria-hidden="true">${MARK_SVG}</span>drive2disk</div>${shell.right ? `<div class="top-r">${shell.right}</div>` : ""}</div></header>
${main}</body></html>`, { status, headers });
}

type Machine = Grant["machines"][number];
const when = (iso?: string | null) => esc((iso ?? "").replace("T", " ").slice(0, 16)) + " UTC";
/** One machine as a table row, with End (the person ends it themselves; tok is the grant or environment token). */
function machineRow(tok: string, via: string, m: Machine): string {
  const life = m.renews === false ? `one session, ends ${when(m.expires_at)}` : "keeps itself connected";
  const seen = m.seen_at ? when(m.seen_at) : "not yet";
  return `<tr><td class="strong">${esc(m.label ?? "unnamed")}</td><td>${esc(via)}</td><td>${esc(m.folders.join(", "))}</td><td>${life}</td><td>${seen}</td>
<td><button class="danger sm" data-end-token="${esc(tok)}" data-end-session="${esc(m.session)}" data-name="${esc(m.label ?? "unnamed")}">End</button></td></tr>`;
}

/** A folder as a pill to tick, the way the admin page shows them. */
const folderChk = (f: Grant["folders"][number], checked: boolean, mode = true) =>
  `<label class="chk"><input type="checkbox" name="f" value="${esc(f.key)}"${checked ? " checked" : ""}> ${esc(f.title)}${mode ? ` <span class="mut">${f.write ? "read and write" : "read-only"}</span>` : ""}</label>`;
const keepOpt = (help: string) => `<label class="opt"><input type="checkbox" name="keep"><span><strong>Keep this machine connected</strong><span class="mut small">${help}</span></span></label>`;

/** The approval card for /me?pair=ID: the machine waiting, where it asked from, and a form per grant. */
function approveCard(gs: Grant[], p: { info?: PairInfo; error?: string; f: string[] }): string {
  if (p.error) return `<section id="approve" class="panel panel-b approve bad"><h2>Approve a machine</h2><p class="error"><strong>${esc(p.error)}</strong></p></section>`;
  const i = p.info!, ago = i.asked_s_ago < 90 ? `${i.asked_s_ago} second${i.asked_s_ago === 1 ? "" : "s"}` : `${Math.round(i.asked_s_ago / 60)} minutes`;
  const from = i.network || i.country ? `${esc(i.network ?? "an unknown network")}${i.country ? ` (${esc(i.country)})` : ""}` : "an unknown network";
  const want = p.f.map((x) => x.trim().toLowerCase());
  const forms = gs.map((g) => {
    const ticked = (k: string, t: string) => !want.length || want.includes(k.toLowerCase()) || want.includes(t.trim().toLowerCase());
    return `<form data-pair="${esc(g.id)}" class="approve-form"><input type="hidden" name="pairing" value="${esc(i.pairing)}">
${gs.length > 1 ? `<p class="field-l">With ${esc(g.name)}</p>` : `<p class="field-l">Folders it may use</p>`}
<div>${g.folders.map((f) => folderChk(f, ticked(f.key, f.title))).join("")}</div>
${keepOpt("Until you or an admin end it, renewed every 3 days (by itself, unless a space it writes to is mounted: then by running sudo drive2disk reconnect). Unticked, it disconnects within 24 hours and must be paired again.")}
<div class="row"><button class="primary">Approve ${esc(i.pairing)}</button></div></form>`;
  }).join("");
  return `<section id="approve" class="panel approve"><div class="panel-b"><h2>Approve this machine?</h2>
<dl><dt>Pairing</dt><dd><strong class="mono">${esc(i.pairing)}</strong></dd><dt>Machine</dt><dd><strong>${esc(i.machine ?? "unnamed")}</strong></dd><dt>Asked</dt><dd>${ago} ago from <strong>${from}</strong></dd></dl>
<p class="note"><strong>Only approve a machine you just started yourself.</strong> The machine names itself, so the name proves nothing. Anything running as root on it, an agent included, can read the folders you choose.</p></div>
${forms}</section>`;
}

/** How a machine gets here: one command on it, then its link. Shown only when no machine is waiting on this page, so
 *  there is one place to approve a machine: the card that the link (or the pairing ID typed here) opens. */
function connectPanel(base: string): string {
  return `<section class="blk" id="connect"><div class="sec-h"><div><h2>Connect a machine</h2><p>Run this on the machine, then open the link it prints.</p></div></div>
<div class="panel"><div class="panel-b"><div class="cmdwrap"><code class="cmd">curl -fsSL ${esc(base)}/get | sh</code></div></div>
<form method="get" action="/me" class="panel-f"><label class="small mut" for="pairId">Only have the pairing ID?</label><input type="text" id="pairId" name="pair" placeholder="K7QX-2M4P" maxlength="12" required autocomplete="off"><button>Continue</button></form></div></section>`;
}

export function mePage(base: string, email: string, gs: Grant[], envs: EnvToken[], qa = false, pending?: { info?: PairInfo; error?: string; f: string[] }, admin = false): string {
  const host = new URL(base).host;
  const grants = gs.map((g) => {
    const es = envs.filter((e) => e.grant === g.id);
    const rows = es.map((e) => `<tr><td class="strong">${esc(e.name)}</td><td><span class="badge ${esc(e.status)}">${esc(e.status)}</span></td><td>${e.machines.length}</td><td>${e.last_used_at ? when(e.last_used_at) : "never"}</td>
<td>${e.status === "active" ? `<button class="sm" data-refresh="${esc(e.id)}">Refresh</button> <button class="danger sm" data-revoke="${esc(e.id)}" data-name="${esc(e.name)}">Revoke</button>` : ""}</td></tr>`).join("");
    const ms = [...g.machines.map((m) => machineRow(g.id, "you", m)), ...es.flatMap((e) => e.machines.map((m) => machineRow(e.id, `token "${e.name}"`, m)))];
    return `<section class="blk grant">
<div class="sec-h"><div><h2>${esc(g.name)}</h2><p>Shared with you by ${g.shared_by ? `<strong>${esc(g.shared_by)}</strong>` : "the drive2disk admin"}${g.ends_at ? ` until ${esc(g.ends_at)}` : ""}.</p></div></div>
<div class="folders">${g.folders.map((f) => `<div class="fold"><span class="title">${esc(f.title)}</span><span class="mut small">${f.kind === "space" ? "shared space" : "Drive folder"} · ${f.write ? "read and write" : "read-only"}</span></div>`).join("")}</div>
<div class="part"><h3>Machines</h3>
${ms.length ? `<div class="panel tbl"><table><thead><tr><th>Machine</th><th>Connected by</th><th>Folders</th><th>Access</th><th>Last seen</th><th></th></tr></thead><tbody>${ms.join("")}</tbody></table></div>` : `<div class="empty"><p>None connected.</p></div>`}</div>
<div class="part"><h3>Environment tokens</h3><p class="help">For a cloud sandbox or an agent: put the token in the environment's secrets, and machines started there connect themselves.</p>
${es.length ? `<div class="panel tbl"><table><thead><tr><th>Name</th><th>Status</th><th>Machines</th><th>Last used</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>` : ""}
<form data-create="${esc(g.id)}" class="row create"><input type="text" class="wide" name="label" placeholder="Which environment, e.g. claude-cloud" maxlength="60" required aria-label="Environment name"> <button class="primary">Create environment token</button></form></div>
<div class="part"><h3>Your own computer</h3>
<div class="row"><button data-code="${esc(g.id)}">One-time command</button><span class="mut small">Works once, within 15 minutes; the machine then stays connected. Paste it into a terminal, not a chat.</span></div></div>
</section>`;
  }).join("");
  return `<div class="page-h"><div><h1>Your access</h1></div></div>
${qa ? `<p class="qa banner">QA sign-in: this session was made by the test-only QA route, not by Cloudflare Access.</p>` : ""}
${pending && gs.length ? approveCard(gs, pending) : gs.length ? connectPanel(base) : ""}
${gs.length ? grants : (admin ? `<div class="empty"><p>No folders are shared with you yet. You are an admin: <a href="/admin">open the admin page</a> to add folders and share them, with yourself too.</p></div>` : `<div class="empty"><p>No folders are shared with this account. Ask the drive2disk admin to share folders with this email address.</p></div>`)}
<div id="once" class="once" hidden><p class="title">Your new token: shown once</p>
<div class="row cmdrow"><input id="tok" class="code wide" type="text" readonly aria-label="New token"> <button id="copy">Copy</button></div>
<p>Put it in the environment's settings yourself, never in a chat:</p>
<ul><li><strong>Claude Code cloud environment</strong>: add a network secret for host <code>${esc(host)}</code>, header <code>Authorization</code>, prefix <code>Bearer</code>. The proxy adds it to requests; the sandbox never holds it.</li>
<li><strong>Amp orb or another sandbox</strong>: a secret environment variable <code>DRIVE2DISK_TOKEN</code>.</li></ul>
<p>Then, in a session there, Claude (or you) runs <code>curl -fsSL ${esc(base)}/get | sh</code>. Nothing in that command is secret.</p></div>
<div id="cmd" class="once" hidden><p class="title">One-time command: shown once</p><div class="row cmdrow"><input id="cmdv" class="code wide" type="text" readonly aria-label="One-time command"> <button id="copycmd">Copy</button></div>
<p>Run it in a terminal on your own computer; it asks for sudo.</p></div>
<p id="say" class="msg" role="status" title="Click to dismiss"></p>
<script>
const say = (m) => document.getElementById("say").textContent = m;
document.getElementById("say").onclick = () => say("");
async function post(path, body) {
  const r = await fetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body || {}) });
  const j = await r.json().catch(() => ({ error: "The service did not answer." }));
  if (!r.ok) throw new Error(j.error || ("HTTP " + r.status));
  return j;
}
function show(token) { document.getElementById("once").hidden = false; const t = document.getElementById("tok"); t.value = token; t.select(); document.getElementById("once").scrollIntoView(); }
document.getElementById("copy").onclick = () => { navigator.clipboard.writeText(document.getElementById("tok").value); say("Copied."); };
for (const f of document.querySelectorAll("form[data-create]")) f.onsubmit = async (e) => {
  e.preventDefault();
  try { const r = await post("/me/api/env", { grant: f.dataset.create, label: f.label.value }); show(r.token); say('Created "' + r.name + '". Reload the page when it is saved.'); } catch (err) { say(err.message); }
};
for (const f of document.querySelectorAll("form[data-pair]")) f.onsubmit = async (e) => {
  e.preventDefault();
  const folders = [...f.querySelectorAll("input[name=f]:checked")].map((x) => x.value);
  try { const r = await post("/me/api/pair", { grant: f.dataset.pair, pairing: f.pairing.value, folders, keep: f.keep.checked });
    const msg = 'Approved ' + r.pairing + ' for "' + (r.machine || "unnamed") + '" (' + r.folders.join(", ") + (r.renews ? "; it stays connected until you or the admin end it, renewed every 3 days: by itself, or by running sudo drive2disk reconnect while a space it writes to is mounted" : "; one session of at most " + r.session_hours + " hours") + "). It connects by itself in a few seconds; if it was restarted, run the command on it again before " + r.collect_by.replace("T", " ").slice(0, 16) + " UTC.";
    const card = document.getElementById("approve"); card.innerHTML = '<div class="panel-b"><h2>Approved</h2><p class="ok"></p></div>'; card.querySelector("p").textContent = msg; history.replaceState(null, "", "/me"); }
  catch (err) { say(err.message); }
};
document.getElementById("copycmd").onclick = () => { navigator.clipboard.writeText(document.getElementById("cmdv").value); say("Copied."); };
for (const b of document.querySelectorAll("button[data-code]")) b.onclick = async () => {
  try { const r = await post("/me/api/code", { grant: b.dataset.code }); document.getElementById("cmd").hidden = false; const c = document.getElementById("cmdv"); c.value = r.command; c.select(); say("Works until " + r.expires_at + "."); } catch (err) { say(err.message); }
};
for (const b of document.querySelectorAll("button[data-refresh]")) b.onclick = async () => {
  if (!confirm("Give this token a new value? The old value stops working at once; machines already connected keep running.")) return;
  try { const r = await post("/me/api/env/" + encodeURIComponent(b.dataset.refresh) + "/refresh"); show(r.token); say('New value for "' + r.name + '": update the environment secret.'); } catch (err) { say(err.message); }
};
for (const b of document.querySelectorAll("button[data-end-session]")) b.onclick = async () => {
  if (!confirm('End "' + b.dataset.name + '"? It loses access at once and must be paired again to come back.')) return;
  try { await post("/me/api/end", { token: b.dataset.endToken, session: b.dataset.endSession }); say("Ended."); location.reload(); } catch (err) { say(err.message); }
};
for (const b of document.querySelectorAll("button[data-revoke]")) b.onclick = async () => {
  if (!confirm('Revoke "' + b.dataset.name + '"? Every machine it connected loses access.')) return;
  try { await post("/me/api/env/" + encodeURIComponent(b.dataset.revoke) + "/revoke"); say("Revoked."); location.reload(); } catch (err) { say(err.message); }
};
</script>`;
}
