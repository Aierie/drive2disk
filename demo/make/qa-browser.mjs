// QA recordings, the browser half: one step per call, each recorded as its own video (OUT/browser/<n>-<step>/) with a
// still per moment and a JSON record of when it ran and what the page said. record-qa.py calls it between the
// machine's terminal steps. The person is a QA identity signed in through the QA-only route (src/qa-signin.ts); the
// admin signs in on the admin page with the admin token, typed into its password field (never shown).
//   node demo/make/qa-browser.mjs <OUT> <n> <step> [args...]
//   steps: qa-signin <email> | admin-share <name> <email> <folder,...> [writable,...] | admin-view | admin-end <label>
//          me-approve <pairing-id> <keep 0|1> | me-view | me-end <label>
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";
const { chromium } = createRequire(path.resolve("app/worker/package.json"))("playwright");

const [OUT, N, STEP, ...ARGS] = process.argv.slice(2);
const BASE = process.env.BASE ?? "https://archil-spike-d.example.workers.dev";
const SECRETS = path.resolve("app/worker/.secrets");
const STATE = path.join(OUT, "browser-state.json");          // the QA identity's /me cookie: scratch only, never committed
const dir = path.join(OUT, "browser", `${N}-${STEP}`);
fs.mkdirSync(dir, { recursive: true });
const rec = { step: STEP, n: Number(N), args: ARGS, start: Date.now() / 1000, shots: [], said: [] };
const pause = (ms) => new Promise((r) => setTimeout(r, ms));

const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 }, deviceScaleFactor: 2,
  ...(fs.existsSync(STATE) ? { storageState: STATE } : {}), ...(STEP === "qa-signin" ? {} : { recordVideo: { dir, size: { width: 1280, height: 860 } } }) });
// Recordings show only synthetic people: every email but the QA address becomes <email>, the signed-in owner's
// grant name becomes the demo persona's. Rewritten in the DOM before paint, so neither video nor screenshot shows it.
await ctx.addInitScript(() => {
  const EMAIL = /[A-Za-z0-9._%+-]+@(?!qa\.drive2disk\.invalid\b)[A-Za-z0-9.-]+\.[a-z]{2,}/g;
  const fix = (t) => t.replace(EMAIL, "<email>").replace(new RegExp(`${process.env.D2D_OWNER_NAME || "Owner"} \(signed in\)`, "g"), "Maya (signed in)")
    .split(location.host).join("drive2disk.example.workers.dev");      // the service's real address, as in the terminal
  const walk = (root) => {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) { const v = fix(n.nodeValue); if (v !== n.nodeValue) n.nodeValue = v; }
    if (root.querySelectorAll) for (const el of root.querySelectorAll("input,textarea,[title]")) {
      if ("value" in el && typeof el.value === "string" && fix(el.value) !== el.value) el.value = fix(el.value);
      if (el.title && fix(el.title) !== el.title) el.title = fix(el.title);
    }
  };
  new MutationObserver((ms) => { for (const m of ms) walk(m.target.nodeType === 3 ? m.target.parentNode ?? document : m.target); })
    .observe(document, { subtree: true, childList: true, characterData: true });
  document.addEventListener("DOMContentLoaded", () => walk(document.body));
});
const page = await ctx.newPage();
page.on("dialog", (d) => { rec.said.push(`dialog: ${d.message()}`); d.accept(); });
const shot = async (name) => { const f = path.join(dir, `${name}.png`); await page.screenshot({ path: f }); rec.shots.push({ name, at: Date.now() / 1000, file: f }); };
const status = async (sel) => (await page.locator(sel).first().innerText().catch(() => ""))?.trim() ?? "";

async function adminSignIn() {
  await page.goto(`${BASE}/admin`);
  await page.fill("#adminTok", fs.readFileSync(path.join(SECRETS, "ds-admin-token"), "utf8").trim());
  await page.click("#loginForm button");
  await page.waitForSelector("#tabs a[href='#sec-tokens']", { state: "visible" });
  await page.click("#tabs a[href='#sec-tokens']");          // the page remembers the last tab: always open People & access
  await page.waitForSelector("#tokForm", { state: "visible" });
  await pause(1500);
}

try {
  if (STEP === "qa-signin") {
    const r = await ctx.request.post(`${BASE}/me/qa-signin`, { headers: { "x-qa-key": fs.readFileSync(path.join(SECRETS, "qa-key"), "utf8").trim() }, data: { email: ARGS[0] } });
    rec.said.push(`qa-signin: HTTP ${r.status()}`);
    if (!r.ok()) throw new Error(`QA sign-in refused: HTTP ${r.status()}`);
  } else if (STEP === "admin-share") {
    const [name, email, folders, writable = ""] = ARGS;
    await adminSignIn();
    await shot("1-admin");
    await page.fill("#tokName", name);
    await page.fill("#tokOwner", email);
    for (const t of folders.split(",")) await page.locator("#tokFolders label", { hasText: t }).locator("input.use").check();
    for (const t of writable.split(",").filter(Boolean)) {
      const key = await page.locator("#tokFolders label", { hasText: t }).locator("input.use").getAttribute("value");
      await page.locator(`#tokFolders input.wr[value="${key}"]`).check().catch(() => rec.said.push(`no write box for ${t}`));
    }
    await shot("2-filled");
    await page.click("#tokForm button.primary");
    await pause(2500);
    rec.said.push(await status("#msg"));
    await shot("3-shared");
  } else if (STEP === "admin-view") {
    await adminSignIn();
    await page.locator("#sec-tokens").scrollIntoViewIfNeeded();
    await pause(800);
    await shot("1-machines");
  } else if (STEP === "admin-end") {
    await adminSignIn();
    const row = page.locator("tr.machine", { hasText: ARGS[0] }).first();
    await row.scrollIntoViewIfNeeded();
    await shot("1-before");
    await row.locator("button[data-endsession]").click();
    await pause(3000);
    rec.said.push(await status("#msg"));
    await shot("2-ended");
  } else if (STEP === "me-approve") {
    const [id, keep] = ARGS;
    await page.goto(`${BASE}/me?pair=${encodeURIComponent(id)}`);
    await page.waitForSelector("#approve");
    await pause(800);
    rec.said.push(await status("#approve"));
    await shot("1-card");
    const form = page.locator("#approve form").first();
    if (keep === "1") await form.locator("input[name=keep]").check();
    await shot("2-chosen");
    await form.locator("button").click();
    await page.waitForFunction(() => /Approved/.test(document.getElementById("approve")?.textContent ?? "") || (document.getElementById("say")?.textContent ?? "").length > 0, null, { timeout: 15000 });
    await pause(800);
    rec.said.push(await status("#approve"));
    await shot("3-approved");
  } else if (STEP === "me-view") {
    await page.goto(`${BASE}/me`);
    const m = page.locator("h3", { hasText: "Machines" }).first();
    if (await m.count()) await m.scrollIntoViewIfNeeded();
    await pause(800);
    rec.said.push(await status((await m.count()) ? "table" : "main, body"));
    await shot("1-machines");
  } else if (STEP === "me-end") {
    await page.goto(`${BASE}/me`);
    const btn = /^[0-9a-f]{8}$/.test(ARGS[0]) ? page.locator(`button[data-end-session="${ARGS[0]}"]`)
      : page.locator("tr", { hasText: ARGS[0] }).locator("button[data-end-session]").first();
    await btn.scrollIntoViewIfNeeded();
    await shot("1-before");
    await btn.click();
    await page.waitForLoadState("load");
    await pause(2000);
    await shot("2-ended");
    rec.said.push(await status("body"));
  } else throw new Error(`unknown step ${STEP}`);
  rec.ok = true;
} catch (e) {
  rec.ok = false; rec.error = String(e?.message ?? e).slice(0, 400);
  await shot("error").catch(() => {});
} finally {
  if (STEP === "qa-signin" || rec.ok) await ctx.storageState({ path: STATE }).catch(() => {});
  await ctx.close(); await browser.close();
  rec.end = Date.now() / 1000;
  const v = fs.readdirSync(dir).find((f) => f.endsWith(".webm"));
  if (v) rec.video = path.join(dir, v);
  fs.writeFileSync(path.join(dir, "step.json"), JSON.stringify(rec, null, 1));
  console.log(JSON.stringify({ step: STEP, ok: rec.ok, error: rec.error, said: rec.said.map((x) => x.slice(0, 300)) }));
  process.exit(rec.ok ? 0 : 1);
}
