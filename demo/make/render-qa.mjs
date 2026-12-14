// Renders record-qa.py's take as one video: the machine's terminal on the left, the browser (the admin's page and the
// person's /me page, recorded by qa-browser.mjs) on the right, a caption per part. Terminal commands are replayed at
// the speed they really ran (each shows how long it took); browser steps play their own recordings at real speed;
// the waits between steps are not replayed. 1920x1080 MP4, plus a PNG still per part at 2x.
//   node demo/make/render-qa.mjs <OUT of record-qa.py> <dest dir>
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
const { chromium } = createRequire(path.resolve("app/worker/package.json"))("playwright");

const [IN, DEST] = process.argv.slice(2).map((p) => path.resolve(p));
fs.mkdirSync(DEST, { recursive: true });
const WORK = path.join(IN, "render"); fs.mkdirSync(WORK, { recursive: true });
const W = 1920, H = 1080;
const scrub = (t) => String(t ?? "").replace(new RegExp(`${process.env.D2D_OWNER_NAME || "Owner"} \(signed in\)`, "g"), "Maya (signed in)")
  .replace(/[A-Za-z0-9._%+-]+@(?!qa\b)[A-Za-z0-9.-]+\.[a-z]{2,}/g, "<email>").replace(/\bid [A-Za-z0-9_-]{6,}\.\.\./g, "id …");
const checks = JSON.parse(fs.readFileSync(path.join(IN, "checks.json"), "utf8"));

// Which part each event belongs to: machine steps carry it; browser steps by their order in the flow.
const seen = {};
const BROWSER_PART = { "admin-share#1": "A", "qa-signin#1": "C", "me-approve#1": "C", "me-view#1": "E", "admin-view#1": "E", "me-end#1": "F",
  "me-approve#2": "G", "me-view#2": "G", "admin-end#1": "I" };
const evs = JSON.parse(fs.readFileSync(path.join(IN, "transcript.json"), "utf8")).map((e) => {
  if (e.pane === "machine") return { ...e, part: e.step[0], out: scrub(e.out), display: scrub(e.display) };
  seen[e.step] = (seen[e.step] ?? 0) + 1;
  const dir = path.join(IN, e.dir);
  const video = fs.existsSync(dir) ? fs.readdirSync(dir).find((f) => f.endsWith(".webm")) : null;
  const shots = fs.existsSync(dir) ? fs.readdirSync(dir).filter((f) => f.endsWith(".png") && f !== "error.png").sort() : [];
  return { ...e, part: BROWSER_PART[`${e.step}#${seen[e.step]}`] ?? "?", video: video && path.join(dir, video), still: shots.length ? path.join(dir, shots.at(-1)) : null };
}).sort((a, b) => a.start - b.start);

const CAPTIONS = {
  A: ["A · The admin shares by email", "Reports (read-only) and team-notes (writable) for tester@qa…. With an email, no command is shown: the person signs in and approves their own machines."],
  B: ["B · A new machine asks to be paired", "No token anywhere. It prints a pairing ID and a link to the person's /me page, and leaves a waiter behind. An agent can pass the link on, but only the person can approve it."],
  C: ["C · The person approves, in their browser", "Signed in (here through the test-only QA route, which stands in for Cloudflare Access). The page shows the machine, where it asked from, and a warning. Keep connected: ticked."],
  D: ["D · The machine uses the folders", "It connected by itself once approved: nothing run again. Reports is read-only, team-notes takes a write (then removed). Search works."],
  E: ["E · Both pages show the machine", "The person sees it under their access, \"keeps itself connected\". The admin sees it under the grant."],
  F: ["F · The person ends it", "End at /me. The machine says who ended it, and the guard takes the writable space away."],
  G: ["G · Paired again, for one session", "At a terminal the command waits for the approval, then mounts. Approved with keep unticked: one session of at most 24 hours."],
  H: ["H · A crash", "rclone is killed. The guard mounts the folders again by itself."],
  I: ["I · The admin ends it", "End on the admin page. The machine says the admin ended it."],
  "?": ["", ""],
};

const html = `<!doctype html><html><head><meta charset="utf-8"><style>
  html,body{margin:0;height:100%;background:#0b1020;font:17px/1.34 "DejaVu Sans Mono",Menlo,monospace;color:#d6deeb}
  .cap{height:118px;box-sizing:border-box;padding:20px 34px 0;font-family:Inter,system-ui,sans-serif}
  .cap h1{margin:0;font-size:30px;color:#fff;font-weight:700} .cap p{margin:6px 0 0;font-size:19px;color:#9aa7c7;max-width:1820px}
  .wrap{display:flex;gap:18px;padding:0 28px 28px;height:${H - 118}px;box-sizing:border-box}
  .pane{display:flex;flex-direction:column;background:#111830;border-radius:12px;border:1px solid #243052;overflow:hidden;min-width:0}
  #machine{flex:0.9} #browser{flex:1.1;background:#f6f6f7;border-color:#c9cbd3}
  .bar{display:flex;align-items:center;gap:8px;padding:10px 16px;background:#18213f;color:#9aa7c7;font:600 16px Inter,system-ui,sans-serif}
  #browser .bar{background:#e4e5ea;color:#3d4150}
  .dot{width:12px;height:12px;border-radius:50%;background:#3a4670} #browser .dot{background:#b9bcc8}
  .t{flex:1;overflow:hidden;padding:12px 16px;white-space:pre-wrap;word-break:break-word;display:flex;flex-direction:column;justify-content:flex-end}
  .p{color:#7fdbca} .c{color:#fff} .o{color:#c5cfe6} .d{color:#637099;font-size:14px}
  .cur{display:inline-block;width:9px;height:18px;background:#d6deeb;vertical-align:-4px;animation:b 1s steps(1) infinite}
  @keyframes b{50%{opacity:0}}
  .view{flex:1;position:relative;background:#fafafa} .view video,.view img{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;background:#fafafa}
  .note{position:absolute;left:24px;right:24px;bottom:24px;background:#fff7d6;border:2px solid #c2410c;border-radius:8px;padding:12px 16px;color:#3b2a06;font:600 18px Inter,system-ui,sans-serif}
  .card{position:fixed;inset:0;background:#0b1020;display:flex;flex-direction:column;align-items:center;justify-content:center;font-family:Inter,system-ui,sans-serif;text-align:center}
  .card h1{font-size:52px;color:#fff;margin:0 0 18px} .card p{font-size:23px;color:#9aa7c7;margin:6px;max-width:1400px}
  .card li{font-size:21px;color:#c5cfe6;text-align:left;margin:4px 0} .card .ok{color:#7fdbca} .card .no{color:#ff7a90}
</style></head><body>
<div class="cap"><h1 id="h"></h1><p id="s"></p></div>
<div class="wrap">
 <div class="pane" id="machine"><div class="bar"><span class="dot"></span><span class="dot"></span><span class="dot"></span>&nbsp;qa-sandbox · a fresh Archil sandbox, Ubuntu 24.04 · user u</div><div class="t"><div class="log"></div></div></div>
 <div class="pane" id="browser"><div class="bar"><span class="dot"></span><span class="dot"></span><span class="dot"></span>&nbsp;<span id="who">Browser</span></div><div class="view" id="view"></div></div>
</div>
<div class="card" id="card"><h1>drive2disk: the person's and the admin's flows</h1><p>Sharing by email, pairing approved in the person's browser, using the folders, ending, pairing again, a crash, the admin's End.</p><p style="color:#637099;font-size:19px;margin-top:28px">Recorded live on 13 Dec 2026 against the deployed service. Real output, real durations. Service address scrubbed; the QA person is synthetic.</p></div>
</body></html>`;
fs.writeFileSync(path.join(WORK, "index.html"), html);

const WHO = { "admin-share": "The admin's page", "admin-view": "The admin's page", "admin-end": "The admin's page", "qa-signin": "The person's browser",
  "me-approve": "The person's browser · /me", "me-view": "The person's browser · /me", "me-end": "The person's browser · /me" };

async function play(page, opts) {
  let part = null;
  for (const [i, e] of evs.entries()) {
    if (e.part !== part) {
      if (opts.still && part) await opts.still(part);
      part = e.part;
      await page.evaluate(([h, s]) => { document.getElementById("h").textContent = h; document.getElementById("s").textContent = s; }, CAPTIONS[part] ?? ["", ""]);
      if (opts.video) await page.waitForTimeout(2800);
    }
    if (e.pane === "browser") {
      await page.evaluate(({ who, src, still, note, video }) => {
        document.getElementById("who").textContent = who;
        const v = document.getElementById("view"); v.innerHTML = "";
        if (video && src) { const el = document.createElement("video"); el.src = src; el.muted = true; v.appendChild(el); }
        else if (still) { const el = document.createElement("img"); el.src = still; v.appendChild(el); }
        if (note) { const n = document.createElement("div"); n.className = "note"; n.textContent = note; v.appendChild(n); }
      }, { who: WHO[e.step] ?? "Browser", src: e.video && "file://" + e.video, still: e.still && "file://" + e.still, video: !!opts.video,
           note: e.step === "qa-signin" ? "QA sign-in: the test-only route signs in tester@qa… (stands in for Cloudflare Access). Off in production use." : null });
      if (opts.video) {
        if (e.video) await page.evaluate(() => new Promise((res) => { const el = document.querySelector("#view video"); el.onended = res; el.onerror = res; el.play().catch(res); setTimeout(res, 60000); }));
        else await page.waitForTimeout(3500);
        if (e.still) await page.evaluate((s) => { const v = document.getElementById("view"); const img = document.createElement("img"); img.src = s; v.prepend(img); v.querySelector("video")?.remove(); }, "file://" + e.still);
        await page.waitForTimeout(1500);
      }
      continue;
    }
    const dur = e.end - e.start;
    await page.evaluate(({ e, i, typing }) => {
      const t = document.querySelector("#machine .log");
      const line = document.createElement("div");
      line.innerHTML = `<span class="p">u@qa-sandbox:~$ </span><span class="c"></span><span class="cur"></span>`;
      line.dataset.i = i; t.appendChild(line);
      if (!typing) line.querySelector(".c").textContent = e.display;
    }, { e, i, typing: !!opts.video });
    if (opts.video) {
      const chars = [...e.display];
      for (let k = 0; k < chars.length; k += 3) {
        await page.evaluate(({ i, s }) => { document.querySelector(`[data-i="${i}"] .c`).textContent += s; }, { i, s: chars.slice(k, k + 3).join("") });
        await page.waitForTimeout(Math.min(45, 1400 / Math.max(chars.length, 1)) * 3);
      }
      await page.waitForTimeout(400);
      const t0 = Date.now();
      while ((Date.now() - t0) / 1000 < dur) {
        await page.evaluate(({ i, s }) => {
          const l = document.querySelector(`[data-i="${i}"]`); let d = l.querySelector(".d");
          if (!d) { d = document.createElement("span"); d.className = "d"; l.appendChild(d); }
          d.textContent = `  … ${s.toFixed(0)} s`;
        }, { i, s: (Date.now() - t0) / 1000 });
        await page.waitForTimeout(250);
      }
    }
    await page.evaluate(({ e, i, dur }) => {
      const l = document.querySelector(`[data-i="${i}"]`);
      l.querySelector(".cur")?.remove();
      let d = l.querySelector(".d"); if (!d) { d = document.createElement("span"); d.className = "d"; l.appendChild(d); }
      d.textContent = `   (${dur < 10 ? dur.toFixed(1) : dur.toFixed(0)} s` + (e.exit ? `, exit ${e.exit}` : "") + ")";
      if (e.out) { const o = document.createElement("div"); o.className = "o"; o.textContent = e.out; l.after(o); }
    }, { e, i, dur });
    if (opts.video) await page.waitForTimeout(Math.min(4500, 1500 + e.out.length * 6));
  }
  if (opts.still && part) await opts.still(part);
}

const summary = `<h1>What QA checked</h1><ul>${checks.map((c) => `<li class="${c.ok ? "ok" : "no"}">${c.ok ? "✓" : "✗"} ${c.check.replace(/[<>&]/g, "")}</li>`).join("")}</ul>`;
const browser = await chromium.launch({ args: ["--allow-file-access-from-files", "--autoplay-policy=no-user-gesture-required"] });
const vctx = await browser.newContext({ viewport: { width: W, height: H }, recordVideo: { dir: WORK, size: { width: W, height: H } } });
const vp = await vctx.newPage();
await vp.goto("file://" + path.join(WORK, "index.html")); await vp.waitForTimeout(5500);
await vp.evaluate(() => document.getElementById("card").remove());
await play(vp, { video: true });
await vp.waitForTimeout(2000);
await vp.evaluate((s) => { const c = document.createElement("div"); c.className = "card"; c.innerHTML = s; document.body.appendChild(c); }, summary);
await vp.waitForTimeout(9000);
const video = vp.video(); await vctx.close();
execFileSync("ffmpeg", ["-loglevel", "error", "-y", "-i", await video.path(), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-preset", "medium",
  "-movflags", "+faststart", path.join(DEST, "qa-flows.mp4")]);
const sctx = await browser.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: 2 });
const sp = await sctx.newPage();
await sp.goto("file://" + path.join(WORK, "index.html")); await sp.evaluate(() => document.getElementById("card").remove());
await play(sp, { video: false, still: async (part) => { await sp.waitForTimeout(300); await sp.screenshot({ path: path.join(DEST, `qa-${part}.png`) }); } });
await sctx.close(); await browser.close();
// Every browser screenshot as taken (already redacted in the page by qa-browser.mjs), named by step.
for (const e of evs.filter((x) => x.pane === "browser")) {
  const dir = path.join(IN, e.dir);
  for (const f of fs.existsSync(dir) ? fs.readdirSync(dir).filter((f) => f.endsWith(".png")) : [])
    fs.copyFileSync(path.join(dir, f), path.join(DEST, `qa-browser-${path.basename(e.dir)}-${f}`));
}
console.log("rendered", evs.length, "events;", checks.filter((c) => c.ok).length, "/", checks.length, "checks held");
