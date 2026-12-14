// Drives the real admin page in a browser, one task per run, and records what a person would do: clicks, typing,
// seconds, and a screenshot. Usage:
//   ADMIN_TOKEN_FILE=... OUT=dir node test/access-e2e.mjs <task> [args]
// Tasks: a1 <link> | a2 <link> | a3 | a5 <name> <folder titles,> [ends-in-minutes] <cmdfile> | a6 | a7 <name> | a8 <title> | login-check | lost
//        s1 <space name> (create a shared space) | s7 <space name> (delete it, typing its name)
//        a9 <token name> <session> (End that one machine from its row)
//        In a5, a title ending in ":w" is a shared space ticked with "can write".
// Token values never reach the screenshots: token fields are masked, and the typed admin token is a password field.
// Commands shown once (they contain a token) are written to <cmdfile> with mode 600, never printed.
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright");
import fs from "node:fs";

const BASE = process.env.BASE ?? "https://archil-spike-d.example.workers.dev";
const OUT = process.env.OUT ?? "out";
const [task, ...args] = process.argv.slice(2);
fs.mkdirSync(OUT, { recursive: true });
const rec = { task, args: task === "a1" || task === "a2" ? ["<folder link>"] : args.filter((a) => !a.includes("/")), steps: [], clicks: 0, typed: 0 };
const step = (s) => { rec.steps.push(`${((Date.now() - T0) / 1000).toFixed(1)}s ${s}`); };
const T0 = Date.now();

const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: 1100, height: 900 }, deviceScaleFactor: 2, permissions: ["clipboard-read", "clipboard-write"] });
const page = await ctx.newPage();
page.on("dialog", (d) => {
  (rec.dialogs ??= []).push(d.message());
  if (d.type() === "prompt") { step(`prompt: "${d.message()}" -> typed the name`); rec.typed++; d.accept(PROMPT); return; }
  step(`confirm dialog: "${d.message()}" -> OK`); rec.clicks++; d.accept();
});
let PROMPT = "";
const masks = () => [page.locator("#onceCmd"), page.locator("#adminTok"), page.locator("#link")];
const shot = async (name, opts = {}) => { await page.screenshot({ path: `${OUT}/${task}-${name}.png`, fullPage: true, mask: masks(), ...opts }); step(`screenshot ${task}-${name}.png`); };
const click = async (loc, what) => { await loc.click(); rec.clicks++; step(`click ${what}`); };
const type = async (loc, text, what) => { await loc.fill(text); rec.typed++; step(`type ${what}`); };
const card = (title) => page.locator(".card[data-key]", { has: page.locator(".title", { hasText: new RegExp(`^${title.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}$`) }) });

async function login(tokenFile = process.env.ADMIN_TOKEN_FILE) {
  await page.goto(`${BASE}/admin`); step("open /admin");
  await type(page.locator("#adminTok"), fs.readFileSync(tokenFile, "utf8").trim(), "admin token (password field)");
  await click(page.locator("#loginForm button"), "Open");
  await page.waitForFunction(() => !document.getElementById("app").classList.contains("hidden") || !document.getElementById("msg").classList.contains("hidden"));
  const err = (await page.locator("#msg:not(.hidden)").count()) ? await page.locator("#msg").textContent() : null;
  if (err && !(await page.locator("#app:not(.hidden)").count())) { step(`page says: ${err}`); return false; }
  await page.waitForSelector("#folders .card, #folders p"); step("page loaded");
  return true;
}

async function addFolder(link) {
  await type(page.locator("#link"), link, "folder link");
  const t = Date.now();
  await click(page.locator("#addForm button"), "Add folder");
  const before = new Set(await page.locator(".card[data-key]").evaluateAll((els) => els.map((e) => e.dataset.key)));
  let key = null;
  for (let i = 0; i < 900 && !key; i++) {
    await page.waitForTimeout(1000);
    const now = await page.locator(".card[data-key]").evaluateAll((els) => els.map((e) => e.dataset.key));
    key = now.find((k) => !before.has(k)) ?? null;
  }
  if (!key) throw new Error("no new folder card");
  step(`card appeared (${((Date.now() - t) / 1000).toFixed(1)} s after the click)`);
  await shot("syncing");
  const states = [];
  for (let i = 0; i < 1200; i++) {
    const st = await page.locator(`.card[data-key="${key}"]`).getAttribute("data-state");
    const ph = (await page.locator(`.card[data-key="${key}"] .phase`).first().textContent().catch(() => "")) ?? "";
    const label = `${st}${ph && st !== "ready" ? ": " + ph.replace(/\d+ s$/, "").trim() : ""}`;
    if (states.at(-1) !== label) { states.push(label); step(`card: ${label}`); }
    if (st === "ready" || st === "error") break;
    await page.waitForTimeout(1000);
  }
  rec.secondsToReady = (Date.now() - t) / 1000;
  rec.result = states.at(-1);
  await shot("ready");
}

try {
  if (task === "lost") {
    // A10 without the admin token: the login screen alone must show how to replace it.
    await page.goto(`${BASE}/admin`); step("open /admin");
    await click(page.locator("#lost summary"), "Lost or leaked the admin token?");
    rec.command = await page.locator("#lost code").textContent();
    rec.visible = await page.locator("#lost code").isVisible();
    await shot("shown");
  } else if (task === "login-check") {
    const ok = await login();
    rec.result = ok ? "opened" : await page.locator("#msg").textContent();
    await shot("login");
  } else {
    if (!(await login())) throw new Error("admin token refused");
    if (task === "a1" || task === "a2") {
      const g = await page.locator("#google .badge").textContent();
      step(`Google: ${g}`);
      rec.google = g;
      await addFolder(args[0]);
    } else if (task === "a3") {
      await shot("folders");
      const sum = card(args[0] ?? "ac-alpha").locator("details summary", { hasText: "Skipped files and why" });
      if (await sum.count()) { await click(sum.first(), `Skipped files and why (${args[0] ?? "ac-alpha"})`); }
      rec.cards = await page.locator(".card[data-key]").evaluateAll((els) => els.map((e) => e.innerText.replace(/\s+/g, " ").slice(0, 400)));
      await card(args[0] ?? "ac-alpha").screenshot({ path: `${OUT}/a3-skipped.png` }); step("screenshot a3-skipped.png");
    } else if (task === "a5") {
      const [name, titles, endsMin, cmdFile] = args.length === 4 ? args : [args[0], args[1], null, args[2]];
      await type(page.locator("#tokName"), name, "token name");
      for (const raw of titles.split(",")) {
        const [t, w] = raw.split(":");
        const use = page.locator("#tokFolders label", { has: page.locator("input.use"), hasText: new RegExp(`^${t}( \\(space\\))?$`) }).locator("input.use");
        await click(use, `tick ${t}`);
        if (w === "w") await click(page.locator(`#tokFolders input.wr[value="${await use.getAttribute("value")}"]`), `tick "can write" for ${t}`);
      }
      if (endsMin) {
        const d = new Date(Date.now() + Number(endsMin) * 60_000);
        const local = new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
        await type(page.locator("#tokEnds"), local, `end date (${endsMin} min from now)`);
      }
      await click(page.locator("#tokForm button.primary"), "Create reader token");
      await page.waitForSelector("#once:not(.hidden)");
      const cmd = await page.locator("#onceCmd").textContent();
      fs.writeFileSync(cmdFile, cmd, { mode: 0o600 });
      rec.commandShape = cmd.replace(/'dsr_[^']+'/, "'<token>'");
      step("token and command shown once (masked in the screenshot), saved to a mode-600 file");
      await shot("shown-once");
      await click(page.locator("#copyOnce"), "Copy command");
      await click(page.locator("#closeOnce"), "I have copied it");
      rec.goneAfterClose = !(await page.locator("#onceCmd").textContent());
      await page.reload(); step("reload");
      await page.waitForSelector("#tokens tr");
      rec.commandAfterReload = await page.locator("#onceCmd").textContent();
    } else if (task === "a6") {
      rec.rows = await page.locator("#tokens tr").evaluateAll((els) => els.map((e) => e.innerText.replace(/\s+/g, " ")));
      await page.locator("#tokens").scrollIntoViewIfNeeded();
      await shot("tokens");
    } else if (task === "a7") {
      const row = page.locator("#tokens tr", { has: page.locator("td", { hasText: new RegExp(`^${args[0]}`) }) });
      const t = Date.now();
      await click(row.locator("button[data-revoke]"), `Revoke "${args[0]}"`);
      // The active list drops the token; the revoked view lists it.
      await page.waitForFunction((n) => ![...document.querySelectorAll("#tokens tr[data-token]")].some((r) => r.innerText.startsWith(n)), args[0]);
      await click(page.locator("#revLink"), "Revoked and expired access");
      await page.waitForFunction((n) => [...document.querySelectorAll("#revTokens tr")].some((r) => r.innerText.startsWith(n) && /Revoked/.test(r.innerText)), args[0]);
      rec.revokedAt = new Date().toISOString();
      rec.secondsToRevoked = (Date.now() - t) / 1000;
      step(`row shows Revoked (${rec.secondsToRevoked.toFixed(1)} s after the click)`);
      await shot("revoked");
    } else if (task === "s1") {
      await type(page.locator("#spaceName"), args[0], "space name");
      const t = Date.now();
      await click(page.locator("#spaceForm button"), "Create space");
      await page.waitForFunction((n) => [...document.querySelectorAll("#spaces .card")].some((c) => c.querySelector(".title")?.textContent === n), args[0], { timeout: 60_000 });
      rec.secondsToCard = (Date.now() - t) / 1000;
      step(`space card shown (${rec.secondsToCard.toFixed(1)} s after the click)`);
      await page.locator("#spaces").scrollIntoViewIfNeeded();
      await shot("created");
    } else if (task === "s7") {
      PROMPT = args[0];
      const t = Date.now();
      await click(card(args[0]).locator("details.menu > summary"), `More actions on "${args[0]}"`);
      await click(card(args[0]).locator("button[data-rmspace]"), `Delete space "${args[0]}"`);
      for (let i = 0; i < 300 && (await card(args[0]).count()); i++) await page.waitForTimeout(1000);
      rec.removedAt = new Date().toISOString();
      rec.secondsToGone = (Date.now() - t) / 1000;
      step(`card gone (${rec.secondsToGone.toFixed(1)} s after the click)`);
      await shot("deleted");
    } else if (task === "a9") {
      const sel = `tr.machine[data-session="${args[1]}"]`;
      await page.waitForSelector(sel, { timeout: 60_000 });
      rec.rowBefore = (await page.locator(sel).innerText()).replace(/\s+/g, " ");
      const t = Date.now();
      await click(page.locator(`${sel} button[data-endsession]`), `End machine ${args[1]} of "${args[0]}"`);
      for (let i = 0; i < 120 && (await page.locator(sel).count()); i++) await page.waitForTimeout(500);
      rec.endedAt = new Date().toISOString();
      rec.secondsToGone = (Date.now() - t) / 1000;
      rec.said = await page.locator("#msg").textContent().catch(() => null);
      step(`machine row gone (${rec.secondsToGone.toFixed(1)} s after the click)`);
      rec.rows = await page.locator("#tokens tr").evaluateAll((els) => els.map((e) => e.innerText.replace(/\s+/g, " ")));
      await shot("ended");
    } else if (task === "a8") {
      const t = Date.now();
      await click(card(args[0]).locator("details.menu > summary"), `More actions on "${args[0]}"`);
      await click(card(args[0]).locator("button[data-rm]"), `Remove folder "${args[0]}"`);
      for (let i = 0; i < 300 && (await card(args[0]).count()); i++) await page.waitForTimeout(1000);
      rec.removedAt = new Date().toISOString();
      rec.secondsToGone = (Date.now() - t) / 1000;
      step(`card gone (${rec.secondsToGone.toFixed(1)} s after the click)`);
      rec.rows = await page.locator("#tokens tr").evaluateAll((els) => els.map((e) => e.innerText.replace(/\s+/g, " ")));
      await shot("removed");
    }
  }
  rec.ok = true;
} catch (e) {
  rec.ok = false; rec.error = String(e).slice(0, 400);
  await shot("error").catch(() => {});
}
rec.seconds = (Date.now() - T0) / 1000;
fs.writeFileSync(`${OUT}/${task}.json`, JSON.stringify(rec, null, 1));
console.log(JSON.stringify(rec));
await browser.close();
