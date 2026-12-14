// Renders record-pairing.py's take as one video: the machine's terminal on the left, the agent's drive2disk MCP calls
// on the right, a caption per step. Commands are replayed at the speed they really ran (each shows how long it took);
// the gaps between steps are not replayed. 1920x1080 MP4 plus a PNG still per step at 2x.
//   node demo/make/render-pairing.mjs <OUT of record-pairing.py> <dest dir>
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
const { chromium } = createRequire(path.resolve("app/worker/package.json"))("playwright");

const [IN, DEST] = process.argv.slice(2);
fs.mkdirSync(DEST, { recursive: true });
const WORK = path.join(IN, "render"); fs.mkdirSync(WORK, { recursive: true });
const W = 1920, H = 1080;
// The grant is named after the signed-in person: shown as the demo's persona. Partial Drive IDs go too.
const scrub = (t) => t.replace(new RegExp(`${process.env.D2D_OWNER_NAME || "Owner"} \(signed in\)`, "g"), "Maya (signed in)").replace(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}/g, "<email>")
  .replace(/\bid [A-Za-z0-9_-]{6,}\.\.\./g, "id …").replace(/\bgrant [0-9a-f-]{8,}/g, "grant …");
const term = JSON.parse(fs.readFileSync(path.join(IN, "transcript.json"), "utf8")).map((e) => ({ ...e, out: scrub(e.out), display: scrub(e.display) }));
const agent = ["agent.json", "agent-status.json"].map((f) => JSON.parse(fs.readFileSync(path.join(IN, f), "utf8")))
  .map((a) => ({ ...a, answer: scrub(a.answer), start: a.at }));
const evs = [...term, ...agent].sort((a, b) => a.start - b.start);

const CAPTIONS = {
  "1-ask": ["1 · The machine asks", "No token anywhere. The one command makes a secret, keeps it where only root can read it, and sends the service only its hash. It gets a pairing ID."],
  "2-approve": ["2 · The agent approves", "Through the person's drive2disk MCP connector, with Reports only. The agent's transcript holds the ID, which opens nothing without the machine's secret."],
  "3-collect": ["3 · The machine collects", "The same command again. The secret works once. Reports is mounted read-only, for one session of at most 24 hours, never renewed."],
  "4-status": ["4 · What the agent sees afterwards", "The machine is listed under the person's folders: what it holds, and when its one session ends."],
};

const html = `<!doctype html><html><head><meta charset="utf-8"><style>
  html,body{margin:0;height:100%;background:#0b1020;font:19px/1.36 "DejaVu Sans Mono",Menlo,monospace;color:#d6deeb}
  .cap{height:118px;box-sizing:border-box;padding:22px 34px 0;font-family:Inter,system-ui,sans-serif}
  .cap h1{margin:0;font-size:30px;color:#fff;font-weight:700} .cap p{margin:6px 0 0;font-size:20px;color:#9aa7c7;max-width:1700px}
  .wrap{display:flex;gap:18px;padding:0 28px 28px;height:${H - 118}px;box-sizing:border-box}
  .pane{display:flex;flex-direction:column;background:#111830;border-radius:12px;border:1px solid #243052;overflow:hidden;min-width:0}
  #machine{flex:1.15} #agent{flex:0.85;background:#14122a;border-color:#3a2f66}
  .bar{display:flex;align-items:center;gap:8px;padding:10px 16px;background:#18213f;color:#9aa7c7;font:600 16px Inter,system-ui,sans-serif}
  #agent .bar{background:#221c45;color:#c4b5fd}
  .dot{width:12px;height:12px;border-radius:50%;background:#3a4670}
  .t{flex:1;overflow:hidden;padding:12px 16px;white-space:pre-wrap;word-break:break-word;display:flex;flex-direction:column;justify-content:flex-end}
  .p{color:#7fdbca} .c{color:#fff} .o{color:#c5cfe6} .d{color:#637099;font-size:15px}
  .call{color:#c4b5fd;margin-top:10px} .ans{color:#e9e4ff;background:#1d1838;border-left:3px solid #8b5cf6;padding:8px 12px;margin:6px 0 4px;border-radius:4px}
  .who{color:#8b7fc7;font:600 14px Inter,system-ui,sans-serif;margin-top:12px}
  .cur{display:inline-block;width:10px;height:20px;background:#d6deeb;vertical-align:-4px;animation:b 1s steps(1) infinite}
  @keyframes b{50%{opacity:0}}
  .card{position:fixed;inset:0;background:#0b1020;display:flex;flex-direction:column;align-items:center;justify-content:center;font-family:Inter,system-ui,sans-serif;text-align:center}
  .card h1{font-size:56px;color:#fff;margin:0 0 18px} .card p{font-size:24px;color:#9aa7c7;margin:6px;max-width:1300px}
</style></head><body>
<div class="cap"><h1 id="h"></h1><p id="s"></p></div>
<div class="wrap">
 <div class="pane" id="machine"><div class="bar"><span class="dot"></span><span class="dot"></span><span class="dot"></span>&nbsp;agent-sandbox · a fresh Archil sandbox, Ubuntu 24.04 · user u</div><div class="t"><div class="log"></div></div></div>
 <div class="pane" id="agent"><div class="bar"><span class="dot"></span><span class="dot"></span><span class="dot"></span>&nbsp;The agent · drive2disk MCP server, signed in as the person</div><div class="t"><div class="log"></div></div></div>
</div>
<div class="card" id="card"><h1>Pairing a machine with drive2disk</h1><p>A machine with no token gets a pairing ID. The signed-in person's agent approves it. The machine mounts what was approved.</p><p style="color:#637099;font-size:19px;margin-top:28px">Recorded live on 13 Dec 2026 against the deployed service. Real output, real durations. Service address and IDs scrubbed.</p></div>
</body></html>`;

async function play(page, opts) {
  let step = null;
  for (const [i, e] of evs.entries()) {
    if (e.step !== step) {
      step = e.step;
      await page.evaluate(([h, s]) => { document.getElementById("h").textContent = h; document.getElementById("s").textContent = s; }, CAPTIONS[step]);
      if (opts.video) await page.waitForTimeout(2600);
    }
    if (e.pane === "agent") {
      const call = `${e.tool}(${JSON.stringify(e.input)})`;
      await page.evaluate(({ i, call }) => {
        const t = document.querySelector("#agent .log");
        const w = document.createElement("div"); w.className = "who"; w.textContent = "Claude calls a tool"; t.appendChild(w);
        const c = document.createElement("div"); c.className = "call"; c.dataset.i = i; t.appendChild(c);
      }, { i, call });
      if (opts.video) {
        for (let k = 0; k <= call.length; k += 3) {
          await page.evaluate(({ i, s }) => { document.querySelector(`[data-i="${i}"]`).textContent = s; }, { i, s: call.slice(0, k) });
          await page.waitForTimeout(40);
        }
        await page.waitForTimeout(700);
      }
      await page.evaluate(({ i, call, ans }) => {
        const c = document.querySelector(`[data-i="${i}"]`); c.textContent = call;
        const a = document.createElement("div"); a.className = "ans"; a.textContent = ans; c.after(a);
      }, { i, call, ans: e.answer });
      if (opts.still) await opts.still(e.step);
      if (opts.video) await page.waitForTimeout(Math.min(9000, 2500 + e.answer.length * 18));
      continue;
    }
    const dur = e.end - e.start;
    await page.evaluate(({ e, i, typing }) => {
      const t = document.querySelector("#machine .log");
      const line = document.createElement("div");
      line.innerHTML = `<span class="p">u@agent-sandbox:~$ </span><span class="c"></span><span class="cur"></span>`;
      line.dataset.i = i; t.appendChild(line);
      if (!typing) line.querySelector(".c").textContent = e.display;
    }, { e, i, typing: opts.video });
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
    const nextStep = evs[i + 1]?.step;
    if (opts.still && nextStep !== e.step) await opts.still(e.step);
    if (opts.video) await page.waitForTimeout(nextStep !== e.step ? 4200 : Math.min(4500, 1500 + e.out.length * 6));
  }
}

const browser = await chromium.launch();
const vctx = await browser.newContext({ viewport: { width: W, height: H }, recordVideo: { dir: WORK, size: { width: W, height: H } } });
const vp = await vctx.newPage();
await vp.setContent(html); await vp.waitForTimeout(5500);
await vp.evaluate(() => document.getElementById("card").remove());
await play(vp, { video: true });
await vp.waitForTimeout(2500);
await vp.evaluate(() => {
  const c = document.createElement("div"); c.className = "card";
  c.innerHTML = "<h1>Afterwards</h1><p>The recording's session was ended from the admin page's API (91 ms) and the sandbox deleted.</p><p>Approved in a browser at /me instead, the person can choose to keep the machine connected (renewed by its key).</p>";
  document.body.appendChild(c);
});
await vp.waitForTimeout(6000);
const video = vp.video(); await vctx.close();
execFileSync("ffmpeg", ["-loglevel", "error", "-y", "-i", await video.path(), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-preset", "medium",
  "-movflags", "+faststart", path.join(DEST, "pairing.mp4")]);
const sctx = await browser.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: 2 });
const sp = await sctx.newPage();
await sp.setContent(html); await sp.evaluate(() => document.getElementById("card").remove());
await play(sp, { video: false, still: async (step) => { await sp.screenshot({ path: path.join(DEST, `pairing-${step}.png`) }); } });
await sctx.close(); await browser.close();
console.log("rendered", evs.length, "events");
