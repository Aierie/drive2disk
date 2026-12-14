// Screenshot of the admin page and its text, signed in with the admin token (read from ADMIN_TOKEN_FILE, never printed).
// Usage: node test/e2e/admin-shot.mjs OUT.png [TEXT]   (writes OUT.png and OUT.txt; with TEXT, only the folder card holding it)
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright");   // the machine-wide install (NODE_PATH)
import { readFileSync, writeFileSync } from "node:fs";
const out = process.argv[2], base = process.env.BASE || "https://archil-spike-d.example.workers.dev";
const tok = readFileSync(process.env.ADMIN_TOKEN_FILE || new URL("../../.secrets/ds-admin-token", import.meta.url), "utf8").trim();
const br = await chromium.launch();
const page = await br.newPage({ viewport: { width: 1200, height: 1400 }, deviceScaleFactor: 1 });
await page.addInitScript((t) => sessionStorage.setItem("dsAdmin", t), tok);
await page.goto(base + "/admin", { waitUntil: "networkidle" });
await page.waitForTimeout(3500);
const card = process.argv[3] ? page.locator(".card", { hasText: process.argv[3] }).first() : null;
if (card) await card.screenshot({ path: out }); else await page.screenshot({ path: out, fullPage: true });
writeFileSync(out.replace(/\.png$/, ".txt"), (await (card ?? page.locator("body")).innerText()).split(tok).join("<secret>"));
await br.close();
