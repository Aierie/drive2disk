// The people part of drive2disk, recorded: an admin signs in with Gmail, shares folders with a colleague by email,
// makes another colleague an admin, and that admin shares onward; the colleagues sign in at /me. Non-technical
// people, a browser each, no command, no token.
//
//   node demo/make/record-people.mjs OUT            (from the repository root; about 2 minutes)
//
// Everything runs on this machine. Google sign-in is vercel-labs/emulate's Google emulator (npx emulate), standing in
// for Google behind Cloudflare Access: the live service signs people in through Access with Google as its login
// method. A small shim serves the emulator's OIDC discovery at the path Access uses, so the service's own sign-in code
// (src/mcp.ts) runs unchanged. The service is `wrangler dev --local` with DS_DEV_SEED=1, which lets the admin token
// add folders that look synced (no Drive, no Archil). The people and their Gmail addresses are made up.
//
// Writes OUT/scenes/*.webm (one per scene), OUT/people.mp4 (captioned), OUT/stills/*.png, OUT/checks.json.
import { spawn, execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright");

const OUT = path.resolve(process.argv[2] ?? "demo/out/people");
const SVC = path.resolve("app/worker");
fs.rmSync(OUT, { recursive: true, force: true });
for (const d of ["scenes", "stills", "tmp"]) fs.mkdirSync(path.join(OUT, d), { recursive: true });

const EMU = 4000, SHIM = 8790, PORT = 8799, W = `http://localhost:${PORT}`, EMU_URL = `http://localhost:${EMU}`;
const CID = "drive2disk-demo.apps.googleusercontent.com", CSECRET = "demo-" + randomBytes(8).toString("hex");
const ADMIN = "local-admin-" + randomBytes(16).toString("hex");
const P = {
  maya: { email: "maya@example.com", name: "Maya Lindqvist" },
  sam: { email: "sam@example.com", name: "Sam Okafor" },
  priya: { email: "priya@example.com", name: "Priya Raman" },
  alex: { email: "alex@example.com", name: "Alex Moreau" },
};
const checks = [];
const check = (name, ok, got = "") => { checks.push({ name, ok: !!ok, got: String(got).slice(0, 200) }); console.log(`${ok ? "PASS" : "FAIL"} ${name} ${String(got).slice(0, 120)}`); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const procs = [];
const start = (cmd, args, opts = {}) => { const p = spawn(cmd, args, { stdio: ["ignore", "pipe", "pipe"], detached: true, ...opts }); let log = ""; p.stdout.on("data", (d) => log += d); p.stderr.on("data", (d) => log += d); procs.push(p); return { p, log: () => log }; };
const stopAll = () => { for (const p of procs) try { process.kill(-p.pid, "SIGTERM"); } catch {} };
process.on("exit", stopAll);
const waitFor = async (url, what) => { for (let i = 0; i < 120; i++) { try { await fetch(url); return; } catch { await sleep(1000); } } throw new Error(`${what} did not start`); };

// ------------------------------------------------------------------ the Google emulator, the shim, the service
const seed = path.join(OUT, "tmp", "emulate.yaml");
fs.writeFileSync(seed, `google:
  users:
${Object.values(P).map((u) => `    - email: ${u.email}\n      name: ${u.name}`).join("\n")}
  oauth_clients:
    - client_id: ${CID}
      name: drive2disk
      client_secret: ${CSECRET}
      redirect_uris:
        - ${W}/me/callback
`);
const emu = start("npx", ["-y", "emulate@0.15.0", "--service", "google", "--seed", seed, "--port", String(EMU)], { cwd: path.join(OUT, "tmp") });
await waitFor(`${EMU_URL}/.well-known/openid-configuration`, "the Google emulator");

const shim = http.createServer(async (req, res) => {
  if (req.url === `/cdn-cgi/access/sso/oidc/${CID}/.well-known/openid-configuration`) {
    const d = await (await fetch(`${EMU_URL}/.well-known/openid-configuration`)).text();
    res.writeHead(200, { "content-type": "application/json" }); return res.end(d);
  }
  res.writeHead(404); res.end();
}).listen(SHIM);

const persist = path.join(OUT, "tmp", "state");
const vars = { PUBLIC_BASE: W, ACCESS_TEAM_DOMAIN: `http://localhost:${SHIM}`, ACCESS_CLIENT_ID: CID, ACCESS_CLIENT_SECRET: CSECRET,
  DS_ADMIN_TOKEN: ADMIN, ARCHIL_API_KEY: "unused", DS_DEV_SEED: "1" };
const dev = start("npx", ["wrangler", "dev", "src/dev/index.ts", "--local", "--port", String(PORT), "--ip", "127.0.0.1", "--persist-to", persist,
  ...Object.entries(vars).flatMap(([k, v]) => ["--var", `${k}:${v}`])], { cwd: SVC });
await waitFor(`${W}/get`, "wrangler dev");

// The one step done with the admin token, by whoever set the service up: folders to share, and Maya as the first admin.
const api = async (method, p, body) => { const r = await fetch(W + p, { method, headers: { "x-drive2disk-token": ADMIN, "content-type": "application/json" }, body: body ? JSON.stringify(body) : undefined }); return [r.status, await r.json().catch(() => ({}))]; };
const [ss] = await api("POST", "/admin/api/dev/seed", { items: [
  { title: "Client projects", files: 412 }, { title: "Site photos 2026", files: 1890 }, { title: "Contracts", files: 96 }, { title: "Team notes", kind: "space" }] });
const [sa] = await api("POST", "/admin/api/admins", { email: P.maya.email });
check("set-up: folders seeded and Maya added as the first admin (admin token)", ss === 200 && sa === 200, `${ss} ${sa}`);

// ------------------------------------------------------------------ the browser
const browser = await chromium.launch();
const VW = 1280, VH = 800;
const scenes = [];
const ctxs = {};
async function person(who) {
  if (!ctxs[who]) ctxs[who] = await browser.newContext({ viewport: { width: VW, height: VH }, recordVideo: { dir: path.join(OUT, "tmp", who), size: { width: VW, height: VH } } });
  return ctxs[who];
}
/** One scene: a fresh page in that person's browser (cookies kept), its own video, a caption. */
async function scene(id, who, caption, sub, fn) {
  const ctx = await person(who), page = await ctx.newPage();
  page.on("dialog", (d) => d.accept());
  const t0 = Date.now(); page.__t0 = t0; page.__cuts = [];
  try { await fn(page); } catch (e) { check(`${id}: ran without error`, false, e.message); }
  await sleep(1200);
  await page.screenshot({ path: path.join(OUT, "stills", `${id}.png`) });
  const v = page.video(); await page.close();
  const f = path.join(OUT, "scenes", `${id}.webm`); await v.saveAs(f);
  scenes.push({ id, who, caption, sub, file: f, secs: (Date.now() - t0) / 1000, cuts: page.__cuts });
}
const type = async (page, sel, text) => { await page.click(sel); await page.type(sel, text, { delay: 45 }); };
const pause = (ms = 900) => sleep(ms);
/** Go to Google (go() starts it), pick this person in the emulator's account chooser, come back signed in.
 *  The emulator's pages are cut from the video: the time spent away is noted and removed when the scene is captioned. */
async function pickGoogle(page, who, go) {
  const left = Date.now();
  await go();
  await page.waitForURL((u) => u.port === String(EMU), { timeout: 15000 });
  await pause(600);
  await page.getByText(P[who].email, { exact: true }).first().click();
  await page.waitForURL((u) => u.port === String(PORT), { timeout: 20000 });
  await page.waitForLoadState("load"); await sleep(400);
  if (page.__cuts) page.__cuts.push({ from: (left - page.__t0) / 1000 + 0.15, to: (Date.now() - page.__t0) / 1000, email: P[who].email });
}
const toast = async (page) => (await page.locator("#msg").innerText().catch(() => "")).trim();

await scene("1-maya-signs-in", "maya", "Maya signs in with her Gmail", "The admin page: Sign in with Google. No token, no command.", async (page) => {
  await page.goto(`${W}/admin`); await pause(1500);
  await pickGoogle(page, "maya", () => page.click("#googleSignIn"));
  await page.waitForSelector("#tabs a[href='#sec-tokens']", { state: "visible" });
  await pause(1200);
  await page.click("#tabs a[href='#sec-tokens']"); await pause(800);
  check("Maya is on the admin page, signed in with Google", (await page.locator("#whoami").innerText()).includes(P.maya.email), await page.locator("#whoami").innerText());
});

await scene("2-maya-shares-with-sam", "maya", "She shares two folders with Sam, by email", "Sam gets nothing to install or paste: just a page to sign in to.", async (page) => {
  await page.goto(`${W}/admin#sec-tokens`); await page.waitForSelector("#tokForm", { state: "visible" }); await pause(900);
  await page.click("#tabs a[href='#sec-tokens']"); await pause(500);
  await type(page, "#tokName", "Sam (site team)");
  await type(page, "#tokOwner", P.sam.email);
  for (const t of ["Client projects", "Site photos 2026"]) { await page.locator("#tokFolders label", { hasText: t }).locator("input.use").check(); await pause(500); }
  await pause(600);
  await page.click("#tokForm button.primary");
  await page.waitForFunction(() => !document.getElementById("msg").classList.contains("hidden"), null, { timeout: 10000 });
  const t = await toast(page);
  check("the grant for Sam is made, with no command shown", /Shared with/.test(t) && !/curl/.test(t), t);
  await pause(1800);
});

await scene("3-maya-makes-priya-admin", "maya", "And makes Priya an admin", "Admins sign in with Google too, and can share and add admins themselves.", async (page) => {
  await page.goto(`${W}/admin#sec-tokens`); await page.waitForSelector("#adminForm", { state: "visible" });
  await page.click("#tabs a[href='#sec-tokens']"); await pause(400);
  await page.locator("#adminsBlk").scrollIntoViewIfNeeded(); await pause(900);
  await type(page, "#adminEmail", P.priya.email); await pause(400);
  await page.click("#adminForm button.primary");
  await page.waitForFunction((e) => document.getElementById("admins").innerText.includes(e), P.priya.email, { timeout: 10000 });
  check("Priya is on the admin list", (await page.locator("#admins").innerText()).includes(P.priya.email), "");
  await page.locator("#adminsBlk").scrollIntoViewIfNeeded(); await pause(1500);
});

await scene("4-sam-signs-in", "sam", "Sam signs in at /me with his Gmail", "He sees what Maya shared with him, and how to connect a machine.", async (page) => {
  await pickGoogle(page, "sam", () => page.goto(`${W}/me`));
  await page.waitForSelector("text=Your access"); await pause(1500);
  const txt = await page.locator("main").innerText();
  check("Sam's /me shows the two folders Maya shared, and that Maya shared them", txt.includes("Client projects") && txt.includes("Site photos 2026") && !txt.includes("Contracts") && txt.includes(`Shared with you by ${P.maya.email}`), "");
  await page.mouse.wheel(0, 230); await pause(1800);
});

await scene("5-priya-shares-with-alex", "priya", "Priya, now an admin, shares Contracts with Alex", "She signed in with Google; nobody handed her a token.", async (page) => {
  await page.goto(`${W}/admin`); await pause(1000);
  await pickGoogle(page, "priya", () => page.click("#googleSignIn"));
  await page.waitForSelector("#tabs a[href='#sec-tokens']", { state: "visible" }); await pause(600);
  await page.click("#tabs a[href='#sec-tokens']"); await pause(700);
  await type(page, "#tokName", "Alex (legal)");
  await type(page, "#tokOwner", P.alex.email);
  await page.locator("#tokFolders label", { hasText: "Contracts" }).locator("input.use").check(); await pause(600);
  await page.click("#tokForm button.primary");
  await page.waitForFunction(() => !document.getElementById("msg").classList.contains("hidden"), null, { timeout: 10000 });
  check("Priya (signed in with Google) can share", /Shared with/.test(await toast(page)), await toast(page));
  await pause(1200);
  await page.locator("#adminsBlk").scrollIntoViewIfNeeded(); await pause(1600);
  check("the admin list says Maya added Priya", (await page.locator("#admins").innerText()).includes(P.maya.email), "");
});

await scene("6-alex-signs-in", "alex", "Alex signs in and sees Contracts", "Each person sees only what was shared with them.", async (page) => {
  await pickGoogle(page, "alex", () => page.goto(`${W}/me`));
  await page.waitForSelector("text=Your access"); await pause(1500);
  const txt = await page.locator("main").innerText();
  check("Alex's /me shows Contracts only, shared by Priya", txt.includes("Contracts") && !txt.includes("Client projects") && txt.includes(`Shared with you by ${P.priya.email}`), "");
  await pause(1200);
});

// Someone not on the list: signed in, but the admin page stays shut.
{
  const ctx = await browser.newContext(), page = await ctx.newPage();
  await page.goto(`${W}/admin`); await pickGoogle(page, "sam", () => page.click("#googleSignIn"));
  await page.waitForSelector("#login:not(.hidden)"); await sleep(800);
  check("Sam (not an admin) is kept out of the admin page", /is not an admin/.test(await toast(page)), await toast(page));
  await ctx.close();
}
await browser.close();
for (const c of Object.values(ctxs)) await c.close().catch(() => {});

// ------------------------------------------------------------------ captioned video
const DARK = 60;
/** Mean brightness of each frame (30 a second), as [seconds, 0–255]. */
function lumaOf(file, pre = "") {
  const out = execFileSync("ffmpeg", ["-loglevel", "error", "-i", file, "-vf", `${pre ? pre + "," : ""}fps=30,signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-`, "-f", "null", "-"], { maxBuffer: 64 << 20 }).toString();
  const r = []; let t = 0;
  for (const line of out.split("\n")) {
    const m = line.match(/pts_time:([\d.]+)/); if (m) t = +m[1];
    const y = line.match(/YAVG=([\d.]+)/); if (y) r.push([t, +y[1]]);
  }
  return r;
}
const FONT = "/usr/share/fonts/opentype/inter/Inter-SemiBold.otf", FONT2 = "/usr/share/fonts/opentype/inter/Inter-Regular.otf";
const parts = [];
const card = (name, l1, l2, secs) => {
  const a = path.join(OUT, "tmp", `${name}-1.txt`), b = path.join(OUT, "tmp", `${name}-2.txt`); fs.writeFileSync(a, l1); fs.writeFileSync(b, l2);
  const f = path.join(OUT, "tmp", `${name}.mp4`);
  execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-f", "lavfi", "-i", `color=c=0x0b1020:s=${VW}x${VH + 120}:d=${secs}:r=30`, "-vf",
    `drawtext=fontfile=${FONT}:textfile=${a}:fontcolor=white:fontsize=46:x=(w-text_w)/2:y=h/2-60,drawtext=fontfile=${FONT2}:textfile=${b}:fontcolor=0x9aa7c7:fontsize=24:x=(w-text_w)/2:y=h/2+10`,
    "-c:v", "libx264", "-pix_fmt", "yuv420p", f]);
  parts.push(f);
};
card("00-title", "Share with Gmail, no tokens", "Google's sign-in pages are cut. Recorded locally, with a Google emulator standing in for Google.", 3.5);
for (const s of scenes) {
  const a = path.join(OUT, "tmp", `${s.id}-c.txt`), b = path.join(OUT, "tmp", `${s.id}-s.txt`); fs.writeFileSync(a, s.caption); fs.writeFileSync(b, s.sub);
  const f = path.join(OUT, "tmp", `${s.id}.mp4`);
  // Cut the time spent on the emulator's pages; where each cut was, show a chip for two seconds.
  // The browser's video runs a little behind the clock, so each cut is widened to cover every dark frame near it
  // (the emulator's pages are dark; drive2disk's are light).
  let vf = "fps=30", chips = "", gone = 0;
  if (s.cuts.length) {
    const luma = lumaOf(s.file);
    for (const c of s.cuts) {
      const near = luma.filter(([t, y]) => y < DARK && t > c.from - 1 && t < c.to + 3);
      if (near.length) { c.from = Math.min(c.from, near[0][0] - 0.1); c.to = Math.max(c.to, near.at(-1)[0] + 0.25); }
    }
    vf += `,select='not(${s.cuts.map((c) => `between(t,${c.from.toFixed(2)},${c.to.toFixed(2)})`).join("+")})',setpts=N/30/TB`;
    s.cuts.forEach((c, i) => {
      const at = c.from - gone; gone += c.to - c.from;
      const t = path.join(OUT, "tmp", `${s.id}-chip${i}.txt`); fs.writeFileSync(t, `Signed in with Google as ${c.email}`);
      const on = `enable='between(t,${at.toFixed(2)},${(at + 2.2).toFixed(2)})'`;
      chips += `,drawbox=x=(iw-560)/2:y=ih-84:w=560:h=46:color=0x0b1020@0.92:t=fill:${on},drawtext=fontfile=${FONT}:textfile=${t}:fontcolor=white:fontsize=19:x=(w-text_w)/2:y=h-70:${on}`;
    });
  }
  execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-i", s.file, "-vf",
    `${vf}${chips},pad=${VW}:${VH + 120}:0:120:color=0x0b1020,drawtext=fontfile=${FONT}:textfile=${a}:fontcolor=white:fontsize=34:x=32:y=26,drawtext=fontfile=${FONT2}:textfile=${b}:fontcolor=0x9aa7c7:fontsize=21:x=32:y=74,fps=30`,
    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", f]);
  parts.push(f);
}
// No frame of the emulator's pages is left in any scene.
for (const s of scenes.filter((x) => x.cuts.length)) {
  const left = lumaOf(path.join(OUT, "tmp", `${s.id}.mp4`), `crop=${VW}:${VH}:0:120`).filter(([, y]) => y < DARK);
  check(`${s.id}: the Google emulator's pages are cut from the video`, left.length === 0, left.length ? `${left.length} dark frames, first at ${left[0][0]}s` : "");
}
const list = path.join(OUT, "tmp", "list.txt");
fs.writeFileSync(list, parts.map((f) => `file '${f}'`).join("\n"));
execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", list, "-c", "copy", path.join(OUT, "people.mp4")]);

fs.writeFileSync(path.join(OUT, "checks.json"), JSON.stringify(checks, null, 1));
const held = checks.filter((c) => c.ok).length;
console.log(`checks: ${held}/${checks.length} held; video ${path.join(OUT, "people.mp4")}`);
shim.close(); stopAll();
process.exit(held === checks.length ? 0 : 1);
