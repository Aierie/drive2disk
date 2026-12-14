// Remove one folder through the deployed page (Playwright/Chromium): click its Remove button, accept the
// confirm dialog, then wait until its card is gone. Prints one JSON line per event; screenshots go to OUT_DIR.
// usage: node remove_demo.mjs LOGIN_URL OUT_DIR FOLDER_KEY
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright");
import fs from "node:fs";

const [login, out, key] = process.argv.slice(2);
fs.mkdirSync(out, { recursive: true });
const proxy = process.env.HTTPS_PROXY || process.env.https_proxy;
const browser = await chromium.launch(proxy ? { proxy: { server: proxy } } : {});
const ctx = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width: 1000, height: 1100 }, deviceScaleFactor: 1 });
const page = await ctx.newPage();
const T0 = Date.now();
const log = (o) => console.log(JSON.stringify({ t: +((Date.now() - T0) / 1000).toFixed(1), at: new Date().toISOString(), ...o }));
const cards = () => page.$$eval(".card", (cs) => cs.map((c) => ({ id: c.id, state: c.dataset.state, badge: c.querySelector(".badge")?.textContent })));

await page.goto(login, { waitUntil: "load" });
await page.waitForTimeout(2500);
log({ ev: "before", cards: await cards() });
await page.screenshot({ path: `${out}/r1-before-remove.png`, fullPage: true });
page.once("dialog", (d) => { log({ ev: "confirm", message: d.message() }); d.accept(); });
await Promise.all([page.waitForNavigation({ waitUntil: "load" }), page.click(`#f-${key} form[action$="/remove"] button`)]);
log({ ev: "clicked-remove", key });
await page.waitForTimeout(1500);
await page.screenshot({ path: `${out}/r2-removing.png`, fullPage: true });
let last = "";
const deadline = Date.now() + 10 * 60_000;
while (Date.now() < deadline) {
  const c = await cards();
  const s = JSON.stringify(c);
  if (s !== last) { log({ ev: "cards", cards: c }); last = s; }
  if (!c.some((x) => x.id === `f-${key}`)) break;
  await page.waitForTimeout(2000);
}
await page.screenshot({ path: `${out}/r3-after-remove.png`, fullPage: true });
log({ ev: "done", gone: !(await cards()).some((x) => x.id === `f-${key}`) });
await browser.close();
