// Records one scene of the real admin page as video (Playwright, 1280x720), with a visible pointer and a caption bar.
// Secrets never reach a frame: the folder-link field, the admin-token field and the shown-once command are blurred
// before anything is typed into them. Writes <out>/<scene>.webm and <out>/<scene>.json (markers in seconds from the
// start of the video, so the assembly can trim the login away).
//   DEMO_OUT=dir ADMIN_TOKEN_FILE=file node record-page.mjs folders <folder title>
//   ... record-page.mjs token <name> <title[:w],...> <cmdfile>
//   ... record-page.mjs end <token id> <session>
//   ... record-page.mjs add <title> <link file>        (a folder not on the service yet: paste its link, wait for ready)
// DEMO_W/DEMO_H set the size (default 1280x720); DEMO_CAPTIONS=0 leaves the caption bar out (the edit adds its own);
// DEMO_STILLS=1 also saves <scene>-<name>.png stills at 2x.
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";
const { chromium } = createRequire(path.resolve("app/worker/package.json"))("playwright");

const BASE = process.env.BASE ?? "https://archil-spike-d.example.workers.dev";
const OUT = process.env.DEMO_OUT ?? "demo-out";
const [scene, ...args] = process.argv.slice(2);
fs.mkdirSync(OUT, { recursive: true });

const W = Number(process.env.DEMO_W ?? 1280), H = Number(process.env.DEMO_H ?? 720);
const CAPTIONS = process.env.DEMO_CAPTIONS !== "0", STILLS = process.env.DEMO_STILLS === "1";
const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: STILLS ? 2 : 1, recordVideo: { dir: OUT, size: { width: W, height: H } } });
await ctx.addInitScript(() => {
  const css = `#link, #adminTok, #onceCmd { filter: blur(10px) !important; }
    #demo-cap { position: fixed; left: 0; right: 0; bottom: 0; z-index: 99999; background: rgba(17,24,39,.92); color: #fff;
      font: 600 24px/1.35 Inter, system-ui, sans-serif; padding: 16px 40px; text-align: center; transition: opacity .3s; }
    #demo-cap:empty { opacity: 0; }
    #demo-ptr { position: fixed; z-index: 100000; width: 22px; height: 22px; margin: -11px 0 0 -11px; border-radius: 50%;
      background: rgba(37,99,235,.35); border: 2px solid #2563eb; left: 640px; top: 360px; pointer-events: none;
      transition: left .7s ease-in-out, top .7s ease-in-out, transform .15s; }
    #demo-ptr.down { transform: scale(.6); background: rgba(37,99,235,.7); }`;
  addEventListener("DOMContentLoaded", () => {
    const s = document.createElement("style"); s.textContent = css; document.head.appendChild(s);
    const c = document.createElement("div"); c.id = "demo-cap"; document.body.appendChild(c);
    const p = document.createElement("div"); p.id = "demo-ptr"; document.body.appendChild(p);
  });
});
const page = await ctx.newPage();
const V0 = Date.now();
const markers = {};
const mark = (k) => { markers[k] = (Date.now() - V0) / 1000; };
page.on("dialog", (d) => d.accept());
const wait = (ms) => page.waitForTimeout(ms);
const caption = (t) => CAPTIONS ? page.evaluate((t) => { const c = document.getElementById("demo-cap"); if (c) c.textContent = t; }, t) : Promise.resolve();
const still = async (name) => { if (STILLS) { await page.evaluate(() => { const p = document.getElementById("demo-ptr"); if (p) p.style.opacity = "0"; }); await page.screenshot({ path: path.join(OUT, `${scene}-${name}.png`) }); await page.evaluate(() => { const p = document.getElementById("demo-ptr"); if (p) p.style.opacity = "1"; }); } };
async function point(loc) {
  // The page re-renders its rows on a timer, so the element can be replaced between scrolling and measuring: retry.
  let b = null;
  for (let i = 0; i < 20 && !b; i++) { await loc.scrollIntoViewIfNeeded(); b = await loc.boundingBox(); if (!b) await wait(100); }
  if (!b) throw new Error("element not visible");
  await page.evaluate(([x, y]) => { const p = document.getElementById("demo-ptr"); p.style.left = x + "px"; p.style.top = y + "px"; }, [b.x + b.width / 2, b.y + b.height / 2]);
  await wait(800);
}
async function press(loc) {
  await point(loc);
  await page.evaluate(() => document.getElementById("demo-ptr").classList.add("down"));
  await wait(150); await loc.click(); await wait(150);
  await page.evaluate(() => document.getElementById("demo-ptr").classList.remove("down"));
}
async function smooth(loc, block = "start") {
  await loc.evaluate((e, block) => e.scrollIntoView({ behavior: "smooth", block }), block);
  await wait(1200);
}
const card = (title) => page.locator(".card[data-key]", { has: page.locator(".title", { hasText: new RegExp(`^${title.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}$`) }) });

await page.goto(`${BASE}/admin`);
await page.locator("#adminTok").fill(fs.readFileSync(process.env.ADMIN_TOKEN_FILE, "utf8").trim());
await page.locator("#loginForm button").click();
await page.waitForSelector("#folders .card, #folders p");
await wait(800);

const rec = { scene, ok: false };
try {
  if (scene === "folders") {
    const title = args[0];
    const c = card(title);
    const link = await c.locator("a", { hasText: "Open in Drive" }).getAttribute("href");
    // Off camera (trimmed): take the folder away, so adding it is a real first sync.
    await c.locator("details.menu > summary").click();
    await c.locator("button[data-rm]").click();
    for (let i = 0; i < 120 && (await card(title).count()); i++) await wait(1000);
    await page.evaluate(() => scrollTo(0, 0)); await wait(1500);
    mark("start");
    await caption("An admin pastes a Google Drive folder link and clicks once.");
    await point(page.locator("#link"));
    await page.locator("#link").pressSequentially(link, { delay: 12 });
    await press(page.locator("#addForm button"));
    const t0 = Date.now();
    let fresh = card(title);
    for (let i = 0; i < 60 && !(await fresh.count()); i++) await wait(500);
    await smooth(fresh, "center");
    await caption("It is copied onto an Archil disk and its text is read, OCR included. Nothing else to click.");
    for (let i = 0; i < 240; i++) {
      const st = await fresh.getAttribute("data-state").catch(() => null);
      if (st === "ready" || /Ready/.test(await fresh.locator(".badge").first().textContent().catch(() => ""))) break;
      await wait(500);
    }
    rec.readyAfterS = (Date.now() - t0) / 1000;
    mark("ready");
    await caption(`Ready ${rec.readyAfterS.toFixed(0)} s after the click: files counted, anything skipped listed, kept in sync every minute.`);
    await wait(4500);
    await smooth(card("corpus").first(), "start");
    await caption("A bigger one: 2,041 files of PDFs, scans and phone photos, all searchable, in sync with Drive.");
    await wait(5000);
    mark("end");
  } else if (scene === "add") {
    const [title, linkFile] = args;
    const link = fs.readFileSync(linkFile, "utf8").trim();
    await page.evaluate(() => scrollTo(0, 0)); await wait(1500);
    mark("start");
    await point(page.locator("#link"));
    await page.locator("#link").pressSequentially(link, { delay: 12 });
    await press(page.locator("#addForm button"));
    const t0 = Date.now();
    let fresh = card(title);
    for (let i = 0; i < 60 && !(await fresh.count()); i++) await wait(500);
    await smooth(fresh, "center");
    for (let i = 0; i < 600; i++) {
      const st = await fresh.getAttribute("data-state").catch(() => null);
      if (st === "ready" || /Ready/.test(await fresh.locator(".badge").first().textContent().catch(() => ""))) break;
      if (i === 20) await still("syncing");
      await wait(500);
    }
    rec.readyAfterS = (Date.now() - t0) / 1000;
    mark("ready");
    await wait(2500);
    await still("ready");
    rec.card = (await fresh.innerText()).slice(0, 600);
    await wait(2000);
    mark("end");
  } else if (scene === "token") {
    const [name, titles, cmdFile] = args;
    await smooth(page.locator("#tokName"), "center");
    mark("start");
    await caption("Each person gets a reader token: pick their folders. A shared space can be writable.");
    await point(page.locator("#tokName"));
    await page.locator("#tokName").pressSequentially(name, { delay: 60 });
    for (const raw of titles.split(",")) {
      const [t, w] = raw.split(":");
      const use = page.locator("#tokFolders label", { has: page.locator("input.use"), hasText: new RegExp(`^${t}( \\(space\\))?$`) }).locator("input.use").first();
      await press(use);
      if (w === "w") await press(page.locator(`#tokFolders input.wr[value="${await use.getAttribute("value")}"]`));
    }
    await press(page.locator("#tokForm button.primary"));
    await page.waitForSelector("#once:not(.hidden)");
    fs.writeFileSync(cmdFile, (await page.locator("#onceCmd").textContent()).trim(), { mode: 0o600 });
    await smooth(page.locator("#once"), "center");
    await caption("One command, shown once. Pasted on any Linux machine, it mounts those folders. The program keeps no copy of the token: the machine renews with its own keys.");
    await wait(5000);
    await press(page.locator("#closeOnce"));
    await wait(800);
    mark("end");
  } else if (scene === "end") {
    const [tokenId, session] = args;
    const row = page.locator(`tr[data-token="${tokenId}"]`);
    await page.waitForSelector(`tr.machine[data-session="${session}"]`, { timeout: 60_000 });
    await smooth(row, "center");
    mark("start");
    await caption("One token, two machines, each listed. The laptop is lost: End just that machine.");
    await wait(3500);
    await still("before");
    await press(page.locator(`tr.machine[data-session="${session}"] button[data-endsession]`));
    rec.endClickedAt = new Date().toISOString();
    for (let i = 0; i < 60 && (await page.locator(`tr.machine[data-session="${session}"]`).count()); i++) await wait(500);
    await caption("Ended. The token and its other machine keep working.");
    await wait(2500);
    await still("after");
    await wait(1500);
    mark("end");
  }
  rec.ok = true;
} catch (e) {
  rec.error = String(e).slice(0, 300);
} finally {
  rec.markers = markers; rec.v0 = V0;
  const video = page.video();
  await ctx.close();
  await browser.close();
  const src = await video.path();
  fs.renameSync(src, path.join(OUT, `${scene}.webm`));
  fs.writeFileSync(path.join(OUT, `${scene}.json`), JSON.stringify(rec, null, 1));
  console.log(JSON.stringify(rec));
}
