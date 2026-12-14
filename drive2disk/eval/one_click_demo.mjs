// One-click demo in a real browser (Playwright/Chromium) against the deployed page.
// usage: node one_click_demo.mjs LOGIN_URL OUT_DIR LINK_A [LINK_B] [--b-after SECONDS]
// Paste link A, click once; optionally paste link B and click while A is still syncing; then wait (no further input)
// until every card reads "ready". Prints one JSON line per event; screenshots go to OUT_DIR.
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright");
import fs from "node:fs";

const [login, out, linkA, linkB] = process.argv.slice(2);
const bAfter = Number((process.argv.find((a) => a.startsWith("--b-after=")) ?? "--b-after=20").split("=")[1]);
fs.mkdirSync(out, { recursive: true });
const proxy = process.env.HTTPS_PROXY || process.env.https_proxy;
const browser = await chromium.launch(proxy ? { proxy: { server: proxy } } : {});
const ctx = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width: 1000, height: 1100 }, deviceScaleFactor: 1 });
const page = await ctx.newPage();
const T0 = Date.now();
const log = (o) => console.log(JSON.stringify({ t: +((Date.now() - T0) / 1000).toFixed(1), at: new Date().toISOString(), ...o }));
let shot = 0;
const snap = async (name) => { const f = `${out}/${String(++shot).padStart(2, "0")}-${name}.png`; await page.screenshot({ path: f, fullPage: true }); return f; };

await page.goto(login, { waitUntil: "load" });
log({ ev: "signed-in", url: page.url().replace(/\?.*/, "") });

async function addFolder(link, label) {
  await page.fill('input[name="link"]', link);
  const t = Date.now();
  await Promise.all([page.waitForNavigation({ waitUntil: "load" }), page.click('button.primary')]);
  log({ ev: "clicked", folder: label, url: page.url().replace(/[?&]m=.*/, ""), navMs: Date.now() - t });
  return t;
}

const clicks = {};
clicks.A = await addFolder(linkA, "A");
await page.waitForTimeout(1500);
await snap("after-click-A");

const ready = {};
const deadline = Date.now() + 40 * 60_000;
let lastStates = "";
let bDone = !linkB;
while (Date.now() < deadline) {
  if (!bDone && Date.now() - clicks.A > bAfter * 1000) {
    const st = await page.$$eval(".card", (cs) => cs.map((c) => c.dataset.state));
    log({ ev: "states-before-B", states: st });
    clicks.B = await addFolder(linkB, "B");
    bDone = true;
    await page.waitForTimeout(1500);
    await snap("after-click-B-while-A-syncing");
  }
  const cards = await page.$$eval(".card", (cs) => cs.map((c) => ({ id: c.id, state: c.dataset.state, badge: c.querySelector(".badge")?.textContent, text: c.querySelector(".small")?.textContent ?? "" })));
  const s = JSON.stringify(cards.map((c) => [c.id, c.state, c.badge, c.text.replace(/\d+(\.\d+)? (s|min)\b/g, "")]));
  if (s !== lastStates) { log({ ev: "cards", cards }); lastStates = s; }
  for (const c of cards) if (c.state === "ready" && !ready[c.id]) { ready[c.id] = Date.now(); log({ ev: "ready", card: c.id }); await snap(`ready-${c.id}`); }
  if (bDone && cards.length >= (linkB ? 2 : 1) && cards.every((c) => c.state === "ready")) break;
  if (cards.some((c) => c.state === "error")) { log({ ev: "error-card", cards }); await snap("error"); }
  await page.waitForTimeout(2000);
}
await snap("final");
log({ ev: "done", clicks: Object.fromEntries(Object.entries(clicks).map(([k, v]) => [k, new Date(v).toISOString()])),
  ready: Object.fromEntries(Object.entries(ready).map(([k, v]) => [k, new Date(v).toISOString()])) });
await browser.close();
