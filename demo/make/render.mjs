// Builds demo/drive2disk-demo.mp4 from the recorded footage (record-machines.py's OUT folder): page clips trimmed to
// their markers, the terminal transcript replayed, and the cards below. Every replayed command shows its real duration.
//   node demo/make/render.mjs <footage dir> [out.mp4]
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
const { chromium } = createRequire(path.resolve("app/worker/package.json"))("playwright");

const IN = process.argv[2];
const OUTFILE = process.argv[3] ?? "demo/drive2disk-demo.mp4";
const WORK = path.join(IN, "render");
fs.mkdirSync(WORK, { recursive: true });
const T = JSON.parse(fs.readFileSync(path.join(IN, "transcript.json"), "utf8"));
const meta = (s) => JSON.parse(fs.readFileSync(path.join(IN, `${s}.json`), "utf8"));
const ev = (scene, machine) => T.filter((e) => e.scene === scene && (!machine || e.machine === machine));
const find = (pred) => { const e = T.find(pred); if (!e) throw new Error("missing event"); return e; };
const secs = (e) => e.end - e.start;
const folders = meta("folders");
const endClick = Date.parse(JSON.parse(fs.readFileSync(path.join(IN, "end-click.json"), "utf8")).endClickedAt) / 1000;
const cutEv = find((e) => e.scene === "end" && e.machine === "laptop" && e.display.startsWith("until"));
const cutAfter = cutEv.end - endClick;
const shareEv = find((e) => e.scene === "share" && e.machine === "workstation" && e.display.startsWith("until"));
const connectEv = find((e) => e.scene === "connect" && e.display.startsWith("curl"));
const searchEv = find((e) => e.scene === "search" && e.display.startsWith("drive2disk search"));
const day = new Date(T[0].start * 1000).toISOString().slice(0, 10);

const LAPTOP = { machine: "laptop", title: "Maya's laptop", sub: "Archil sandbox · Ubuntu 24.04 · user u", prompt: "u@laptop:~$" };
const WS = { machine: "workstation", title: "Maya's workstation", sub: "Archil sandbox · Ubuntu 24.04 · user u", prompt: "u@workstation:~$" };

const scenes = [
  { kind: "card", name: "title", seconds: 6.5, html: `
      <div class="kicker">drive2disk · Archil holiday hackathon</div>
      <h1>Your Google Drive,<br>as a folder every agent can grep.</h1>
      <h2>One click to sync it. One command to mount it. One button to take it back.</h2>
      <p class="small">Recorded live on ${day}: the deployed service, a real Google Drive, two fresh Archil sandboxes. Tokens are blurred.</p>` },
  { kind: "card", name: "moves", seconds: 9, stagger: 0.6, html: `
      <div class="kicker">What it does</div>
      <div class="moves">
        <div class="move"><div class="n">1</div><div class="t">One click</div><div class="d">Paste a Drive folder link. It is copied onto an Archil disk, its text read (scans and photos by OCR), and kept in sync every minute.</div></div>
        <div class="move"><div class="n">2</div><div class="t">One command</div><div class="d">Any Linux machine mounts the folders a person may see. Agents use plain tools: ls, cat, grep, drive2disk. Teams share writable spaces.</div></div>
        <div class="move"><div class="n">3</div><div class="t">One button</div><div class="d">Every machine is listed. End one, and only that machine loses access, with a notice saying why. The program keeps no copy of the token: each machine renews with its own key.</div></div>
      </div>` },
  { kind: "clip", name: "folders", from: folders.markers.start - 0.3, to: folders.markers.end },
  { kind: "clip", name: "token", from: meta("token").markers.start - 0.3, to: meta("token").markers.end },
  { kind: "terminal", name: "search", panes: [LAPTOP], stamp: "replayed from the recorded session",
    highlight: ["IMG_9852.jpg", "897074", "text=ocr", "running."],
    events: [
      { ...connectEv, maxWait: 3, caption: `Maya pastes the command on her laptop. ${secs(connectEv).toFixed(0)} s later both folders are mounted.` },
      { ...ev("connect", "laptop")[1], caption: "Drive folders appear as plain folders under ~/drive." },
      { ...ev("search", "laptop")[0], maxOut: 16, truncated: "  … (status goes on: every Drive item accounted for)", pause: 2.2, caption: "Status says how fresh it is: in sync with Drive as of seconds ago." },
      { ...searchEv, maxOut: 26, pause: 2.5, caption: `Invoice 897074 is only a phone photo, read by OCR; the bank statement shows it paid. 2,041 files searched in ${(secs(searchEv) * 1000).toFixed(0)} ms.` },
    ], hold: 3.5 },
  { kind: "terminal", name: "share", panes: [LAPTOP, WS],
    events: [
      { ...ev("share", "workstation")[0], maxWait: 2.5, maxOut: 9, caption: "Same command on her workstation: the same folders, the same shared space." },
      { ...ev("share", "laptop")[0], caption: "The laptop writes a note into the shared space…" },
      { ...shareEv, maxWait: 3, caption: `…and the workstation reads it ${secs(shareEv).toFixed(0)} s later, through the Archil disk.` },
    ], hold: 3 },
  { kind: "clip", name: "end", from: meta("end").markers.start - 0.3, to: meta("end").markers.end },
  { kind: "terminal", name: "after-end", panes: [LAPTOP, WS],
    events: [
      { ...cutEv, maxWait: 3, caption: `The admin clicked End. The laptop's guard took the space away ${cutAfter.toFixed(0)} s later.` },
      { ...ev("end", "laptop")[1], pause: 5, caption: "In its place, a notice that says why and what to do. A save there now fails instead of going nowhere." },
      { ...ev("end", "laptop")[2], pause: 1.5 },
      { ...ev("end", "workstation")[0], caption: "The workstation, on the same token, keeps working." },
    ], hold: 3.5 },
  { kind: "card", name: "numbers", seconds: 11, stagger: 0.5, html: `
      <div class="kicker">Measured (results/drivesearch-e2e.md)</div>
      <h2 style="margin-bottom:8px">36 finance look-up tasks, same model and prompt, one run each</h2>
      <table class="num">
        <tr><th></th><th>Correct</th><th>Median time</th><th>Tokens per task</th></tr>
        <tr><td>Agent on the Archil disk (this)</td><td class="win">36 / 36</td><td class="win">50 s</td><td class="win">114k <span class="bar" style="width:${114 / 2.12 * 1.6}px"></span></td></tr>
        <tr><td>Agent with a Google Drive connector</td><td>36 / 36</td><td>57.5 s</td><td>212k <span class="bar" style="width:${212 / 2.12 * 1.6}px;background:#64748b"></span></td></tr>
      </table>
      <p>About half the tokens; faster on 29 of 36 tasks, cheaper on 35.</p>
      <p class="small">Also measured: 2,041 files ready 7 min 18 s after the click (a small folder: ${folders.readyAfterS.toFixed(0)} s in this video); a Drive edit searchable in 26–56 s; 412 of 412 invoices found by number and total, scans included.</p>` },
  { kind: "card", name: "how", seconds: 10, stagger: 0.35, html: `
      <div class="kicker">How it works</div>
      <div class="arch">
        <div class="box"><b>Google Drive</b>read-only grant, change feed read once a minute</div>
        <div class="arr">→</div>
        <div class="box"><b>Cloudflare Durable Object</b>schedules each folder; runs rclone and text extraction (OCR) in Archil exec VMs; keeps the access ledger</div>
        <div class="arr">→</div>
        <div class="box"><b>Archil disk</b>one searchable store per folder, plus shared writable spaces</div>
      </div>
      <p style="margin-top:28px">Each machine mounts with its own Archil credentials, made for its session and expiring after 3 days. The machine keeps only a key to renew; End or revoke deletes its credentials, and a guard on the machine cuts writable spaces with a notice.</p>` },
  { kind: "card", name: "close", seconds: 6, html: `
      <h1>Drive in. Folders out.<br>Access you can take back.</h1>
      <h2>drive2disk on Archil</h2>
      <p class="small">Built for the Archil holiday hackathon. Everything shown ran on ${day} against the deployed service.</p>` },
];

const browser = await chromium.launch();
const segs = [];
for (const s of scenes) {
  const seg = path.join(WORK, `${String(segs.length).padStart(2, "0")}-${s.name}.mp4`);
  let src, from = 0, to = null;
  if (s.kind === "clip") {
    src = path.join(IN, `${s.name}.webm`); from = Math.max(0, s.from); to = s.to;
  } else {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 720 }, recordVideo: { dir: WORK, size: { width: 1280, height: 720 } } });
    await ctx.addInitScript((scene) => { window.SCENE = scene; }, s);
    const page = await ctx.newPage();
    const t0 = Date.now();
    await page.goto("file://" + path.resolve("demo/make/scenes.html"));
    const lead = (Date.now() - t0) / 1000;
    await page.waitForFunction(() => window.DONE === true, null, { timeout: 600_000, polling: 200 });
    const video = page.video(); await ctx.close();
    src = path.join(WORK, `${s.name}.webm`); fs.renameSync(await video.path(), src);
    from = lead + 0.15;
  }
  const dur = (to ?? Number(execFileSync("ffprobe", ["-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src]).toString())) - from;
  execFileSync("ffmpeg", ["-loglevel", "error", "-y", "-ss", from.toFixed(2), "-i", src, "-t", dur.toFixed(2),
    "-vf", `fps=30,scale=1280:720,format=yuv420p,fade=t=in:st=0:d=0.35,fade=t=out:st=${(dur - 0.35).toFixed(2)}:d=0.35`,
    "-c:v", "libx264", "-preset", "medium", "-crf", "24", "-an", seg]);
  segs.push(seg);
  console.log(`${s.name}: ${dur.toFixed(1)} s`);
}
await browser.close();
fs.writeFileSync(path.join(WORK, "list.txt"), segs.map((f) => `file '${path.resolve(f)}'`).join("\n"));
execFileSync("ffmpeg", ["-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", path.join(WORK, "list.txt"), "-c", "copy", "-movflags", "+faststart", OUTFILE]);
const total = Number(execFileSync("ffprobe", ["-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", OUTFILE]).toString());
console.log(`wrote ${OUTFILE}: ${total.toFixed(1)} s, ${(fs.statSync(OUTFILE).size / 1e6).toFixed(1)} MB`);
