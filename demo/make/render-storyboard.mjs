// Renders the terminal captures that record-storyboard.py recorded: for each capture in OUT/transcript.json, an MP4 at
// 1920x1080 that replays its commands at real speed (each command's output appears after the time it really took,
// shown beside the prompt), and PNG stills at 2x: one after each command and one of the end state. No captions:
// the edit adds its own. The page captures (05a, 10a) are converted from record-page.mjs's webm here too.
//   node demo/make/render-storyboard.mjs <OUT> <dest dir>
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
const { chromium } = createRequire(path.resolve("app/worker/package.json"))("playwright");

const [IN, DEST] = process.argv.slice(2);
fs.mkdirSync(DEST, { recursive: true });
const WORK = path.join(IN, "render"); fs.mkdirSync(WORK, { recursive: true });
const T = JSON.parse(fs.readFileSync(path.join(IN, "transcript.json"), "utf8"));
const W = 1920, H = 1080;
const PANES = { laptop: "Maya's laptop", workstation: "Maya's workstation" };
const only = process.env.ONLY ? process.env.ONLY.split(",") : null;

const captures = [...new Set(T.map((e) => e.capture))].filter((c) => !only || only.includes(c));
const html = (panes) => `<!doctype html><html><head><meta charset="utf-8"><style>
  html,body{margin:0;height:100%;background:#0b1020;font:21px/1.38 "DejaVu Sans Mono",Menlo,monospace;color:#d6deeb}
  .wrap{display:flex;gap:18px;padding:28px;height:${H - 56}px;box-sizing:border-box}
  .pane{flex:1;display:flex;flex-direction:column;background:#111830;border-radius:12px;border:1px solid #243052;overflow:hidden;min-width:0}
  .bar{display:flex;align-items:center;gap:8px;padding:10px 16px;background:#18213f;color:#9aa7c7;font:600 17px Inter,system-ui,sans-serif}
  .dot{width:12px;height:12px;border-radius:50%;background:#3a4670}
  .t{flex:1;overflow:hidden;padding:14px 18px;white-space:pre-wrap;word-break:break-word;display:flex;flex-direction:column;justify-content:flex-end}
  .p{color:#7fdbca} .c{color:#fff} .o{color:#c5cfe6} .d{color:#637099;font-size:17px}
  .cur{display:inline-block;width:11px;height:22px;background:#d6deeb;vertical-align:-4px;animation:b 1s steps(1) infinite}
  @keyframes b{50%{opacity:0}}
</style></head><body><div class="wrap">${panes.map((p) => `<div class="pane"><div class="bar"><span class="dot"></span><span class="dot"></span><span class="dot"></span>&nbsp;${PANES[p]} · Ubuntu 24.04 · user u</div><div class="t" id="${p}"><div class="log"></div></div></div>`).join("")}</div></body></html>`;

async function play(page, evs, opts) {
  // In the page: append prompt+command, wait the real duration with a live timer, then the output.
  for (const [i, e] of evs.entries()) {
    const dur = e.end - e.start;
    await page.evaluate(({ e, i, typing }) => {
      const t = document.querySelector(`#${e.machine} .log`);
      const line = document.createElement("div");
      line.innerHTML = `<span class="p">u@${e.machine}:~$ </span><span class="c"></span><span class="cur"></span>`;
      t.appendChild(line);
      line.dataset.i = i;
      const c = line.querySelector(".c");
      if (!typing) c.textContent = e.display;
      return null;
    }, { e, i, typing: opts.video });
    if (opts.video) {
      const chars = [...e.display];
      const per = Math.min(45, 1600 / Math.max(chars.length, 1));
      for (let k = 0; k < chars.length; k += 3) {
        await page.evaluate(({ i, s }) => { document.querySelector(`[data-i="${i}"] .c`).textContent += s; }, { i, s: chars.slice(k, k + 3).join("") });
        await page.waitForTimeout(per * 3);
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
    if (opts.still) await opts.still(i);
    if (opts.video) await page.waitForTimeout(i === evs.length - 1 ? 3500 : 1600);
  }
}

const made = [];
for (const cap of captures) {
  const evs = T.filter((e) => e.capture === cap);
  const panes = [...new Set(evs.map((e) => e.machine))].sort((a, b) => (a === "laptop" ? -1 : 1));
  const browser = await chromium.launch();
  // Video, real speed.
  const vctx = await browser.newContext({ viewport: { width: W, height: H }, recordVideo: { dir: WORK, size: { width: W, height: H } } });
  const vp = await vctx.newPage();
  await vp.setContent(html(panes)); await vp.waitForTimeout(1200);
  await play(vp, evs, { video: true });
  const video = vp.video(); await vctx.close();
  const webm = await video.path();
  execFileSync("ffmpeg", ["-loglevel", "error", "-y", "-i", webm, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-preset", "medium",
    "-movflags", "+faststart", path.join(DEST, `${cap}.mp4`)]);
  // Stills at 2x: after each command, and the end state.
  const sctx = await browser.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: 2 });
  const sp = await sctx.newPage();
  await sp.setContent(html(panes)); await sp.waitForTimeout(300);
  await play(sp, evs, { video: false, still: async (i) => { if (evs.length > 1) await sp.screenshot({ path: path.join(DEST, `${cap}-step${i + 1}.png`) }); } });
  await sp.screenshot({ path: path.join(DEST, `${cap}.png`) });
  await sctx.close(); await browser.close();
  made.push(cap);
  console.log("rendered", cap, evs.length, "commands");
}
// Page captures: webm (record-page.mjs) to mp4, trimmed to the scene's markers.
for (const [scene, cap] of [["add", "05a-add-folder"], ["end", "10a-end-button"]]) {
  if (only && !only.includes(cap)) continue;
  const webm = path.join(IN, `${scene}.webm`), meta = path.join(IN, `${scene}.json`);
  if (!fs.existsSync(webm)) continue;
  const m = JSON.parse(fs.readFileSync(meta, "utf8")).markers ?? {};
  const from = Math.max(0, (m.start ?? 0) - 0.5), to = (m.end ?? 0) + 0.5;
  execFileSync("ffmpeg", ["-loglevel", "error", "-y", "-ss", from.toFixed(2), "-i", webm, ...(m.end ? ["-t", (to - from).toFixed(2)] : []),
    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-movflags", "+faststart", path.join(DEST, `${cap}.mp4`)]);
  for (const f of fs.readdirSync(IN).filter((f) => f.startsWith(`${scene}-`) && f.endsWith(".png")))
    fs.copyFileSync(path.join(IN, f), path.join(DEST, `${cap}-${f.slice(scene.length + 1)}`));
  made.push(cap);
  console.log("converted", cap);
}
fs.writeFileSync(path.join(WORK, "made.json"), JSON.stringify(made));
