/**
 * Alerts, end to end on this machine: the Worker under `wrangler dev --local` with a send_email binding (simulated by
 * wrangler: nothing leaves the machine), a webhook receiver on 127.0.0.1 that checks every delivery with
 * test/alerts-verify.mjs (the admin guide's snippet), and the admin API.
 *
 *   node test/alerts-local.mjs [outdir]
 *
 * The receiver over http on 127.0.0.1 and holds of 0 s are allowed only by DS_ALERT_LOCAL_TEST=1 with a localhost
 * PUBLIC_BASE (src/alerts.ts local()). Prints statuses and booleans; no token or secret is printed or saved.
 */
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { randomBytes } from "node:crypto";
import { readFileSync, writeFileSync, mkdirSync, rmSync } from "node:fs";
import { verifyDrive2diskWebhook, handled } from "./alerts-verify.mjs";
import { createRequire } from "node:module";

const OUT = process.argv[2] ?? "test/out/alerts-local";
rmSync(`${OUT}/state`, { recursive: true, force: true });   // every run starts from empty local storage
mkdirSync(OUT, { recursive: true });
const PORT = 8797, RPORT = 8798, W = `http://127.0.0.1:${PORT}`, HOOK = `http://127.0.0.1:${RPORT}/hook/path-that-is-secret`;
const ADMIN = "local-admin-" + randomBytes(16).toString("hex");
const checks = []; let failed = 0;
const check = (name, ok, extra) => { checks.push({ name, ok: !!ok, ...(extra !== undefined ? { got: extra } : {}) }); if (!ok) failed++; console.log(`${ok ? "PASS" : "FAIL"} ${name}${extra !== undefined && !ok ? ` (got ${JSON.stringify(extra)})` : ""}`); };

// ---------------------------------------------------------------- the receiver
let secrets = [], answer = { status: 200 };
const got = [];          // { ok, error?, type, events, sigCount, path }
const hits = { redirectTarget: 0 };
const recv = createServer(async (req, res) => {
  let body = ""; for await (const c of req) body += c;
  if (req.url === "/landed") { hits.redirectTarget++; res.end("x"); return; }
  const h = Object.fromEntries(Object.entries(req.headers).map(([k, v]) => [k, String(v)]));
  const rec = { path: req.url, sigCount: (h["webhook-signature"] ?? "").split(" ").length, ua: h["user-agent"] };
  const results = secrets.map((s) => { try { return verifyDrive2diskWebhook(s, h, body); } catch (e) { return { error: e.message }; } });
  const good = results.find((r) => r.payload);
  if (good) { Object.assign(rec, { ok: true, type: good.payload.type, events: good.payload.data.events, payload: good.payload, body, verifiedBy: results.map((r) => !!r.payload) }); handled(good.id); }
  else Object.assign(rec, { ok: false, error: results.map((r) => r.error).join("; ") });
  got.push(rec);
  res.statusCode = answer.status; if (answer.location) res.setHeader("location", answer.location);
  res.end("receiver page text that must never be stored");
});
await new Promise((r) => recv.listen(RPORT, "127.0.0.1", r));

// ---------------------------------------------------------------- the Worker, with a send_email binding
// A copy of wrangler.jsonc beside it (same relative paths), plus the binding. Whole-line comments only are dropped.
const cfgPath = "wrangler.alerts-test.json";
const cfg = JSON.parse(readFileSync("wrangler.jsonc", "utf8").split("\n").filter((l) => !/^\s*\/\//.test(l)).join("\n"));
cfg.send_email = [{ name: "ALERT_EMAIL" }];
writeFileSync(cfgPath, JSON.stringify(cfg, null, 2));
const vars = { PUBLIC_BASE: W, DS_ADMIN_TOKEN: ADMIN, ARCHIL_API_KEY: "unused", DS_DEV_SEED: "1", DS_ALERT_LOCAL_TEST: "1", DS_ALERT_HOLD_S: "0", DS_ALERT_FROM: "drive2disk <alerts@alerts.example.com>" };
const dev = spawn("npx", ["wrangler", "dev", "src/dev/index.ts", "--config", cfgPath, "--local", "--port", String(PORT), "--ip", "127.0.0.1", "--persist-to", `${OUT}/state`, ...Object.entries(vars).flatMap(([k, v]) => ["--var", `${k}:${v}`])], { stdio: ["ignore", "pipe", "pipe"], detached: true });
let devlog = ""; dev.stdout.on("data", (d) => devlog += d); dev.stderr.on("data", (d) => devlog += d);
const stop = () => { try { process.kill(-dev.pid, "SIGTERM"); } catch {} recv.closeAllConnections?.(); recv.close(); rmSync(cfgPath, { force: true }); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const until = async (f, ms = 60_000) => { const t = Date.now(); while (Date.now() - t < ms) { const v = await f(); if (v) return v; await sleep(500); } return null; };
for (let i = 0; ; i++) { try { await fetch(`${W}/get`); break; } catch { if (i > 180) { stop(); writeFileSync(`${OUT}/wrangler-dev.log`, devlog); throw new Error("wrangler dev did not start"); } await sleep(1000); } }

const api = async (method, path, body, tok = ADMIN) => {
  const r = await fetch(W + path, { method, headers: { "content-type": "application/json", ...(tok ? { "x-drive2disk-token": tok } : {}) }, body: body ? JSON.stringify(body) : undefined });
  return [r.status, await r.json().catch(() => null)];
};

try {
  // The page and the API's door.
  const page = await (await fetch(`${W}/admin`)).text();
  check("admin page has the Alerts section and a test button", page.includes('id="sec-alerts"') && page.includes("Send a test"));
  check("alerts API refuses a call without the admin token", (await api("GET", "/admin/api/alerts", null, ""))[0] === 401);
  check("alerts API refuses a wrong token", (await api("GET", "/admin/api/alerts", null, "wrong-token-1234567890"))[0] === 401);
  let [, v] = await api("GET", "/admin/api/alerts");
  check("email is configured (binding + sender)", v?.email?.problem === null, v?.email);

  // Configuration.
  let [s, r] = await api("POST", "/admin/api/alerts/emails", { emails: "ops@example.com\nSecond@Example.com" });
  check("emails saved, normalised", s === 200 && JSON.stringify(r.emails) === '["ops@example.com","second@example.com"]', r);
  [s, r] = await api("POST", "/admin/api/alerts/emails", { emails: ["nope"] });
  check("a bad email is refused", s === 400, r);
  for (const bad of ["https://169.254.169.254/latest/meta-data/", "http://10.0.0.1/hook", "https://localhost/hook", "http://example.com/hook", "https://user:pw@hooks.example.com/", `${W}/admin/api/state`, "https://hooks.example.com:8443/x"]) {
    [s, r] = await api("POST", "/admin/api/alerts/webhooks", { url: bad });
    check(`webhook refused: ${bad.replace(/\/\/[^@]*@/, "//…@")}`, s === 400 && r?.code === "webhook-url", [s, r?.error]);
  }
  [s, r] = await api("POST", "/admin/api/alerts/webhooks", { url: HOOK });
  check("webhook added; secret shown once in the answer", s === 200 && /^whsec_/.test(r?.secret ?? "") && /^wh_[0-9a-f]{16}$/.test(r?.id ?? ""), [s, r?.id]);
  const hookId = r.id; secrets = [r.secret];
  [, v] = await api("GET", "/admin/api/alerts");
  const vtext = JSON.stringify(v);
  check("the state API shows the host only: no secret, no path", !vtext.includes("whsec_") && !vtext.includes(secrets[0].slice(6, 20)) && !vtext.includes("path-that-is-secret") && vtext.includes("127.0.0.1:8798/…"));

  // Send a test.
  [s, r] = await api("POST", "/admin/api/alerts/test");
  check("test: both emails sent (simulated by wrangler) and the webhook answered 200", s === 200 && r.results.length === 3 && r.results.every((x) => x.ok), r?.results);
  let d = await until(() => got.find((g) => g.type === "alerts.test"), 10_000);
  check("receiver: the test delivery verifies with the secret", d?.ok === true && d?.ua === "drive2disk-alerts/1", d && { ok: d.ok, error: d.error });

  // A folder fails: one digest; then it recovers: one resolved message.
  [s, r] = await api("POST", "/admin/api/dev/seed", { items: [{ title: "Synthetic failing folder", error: "rclone exit 1: synthetic-private-file.txt: HTTP 500" }] });
  check("seeded a failing folder (local only)", s === 200 && r.keys.length === 1, [s, r]);
  const key = r.keys[0];
  d = await until(() => got.find((g) => g.type === "alerts.digest" && g.events?.some((e) => e.status === "firing")), 90_000);
  const fe = d?.events?.find((e) => e.type === "folder.sync_failing");
  check("receiver: a signed digest says the folder keeps failing", d?.ok && fe?.folder === "Synthetic failing folder" && fe?.state === "error" && fe?.reason === "copying from Drive failed", d?.events ?? d?.error);
  check("the payload has no raw error, file name, Drive ID or folder key", d && !/synthetic-private-file|rclone|demo-|HTTP 500/.test(d.body) && !d.body.includes(key));
  check("the payload links the admin page", d?.payload?.data?.admin_url === `${W}/admin`);
  const digests = () => got.filter((g) => g.type === "alerts.digest").length;
  const n1 = digests();
  await sleep(8000);
  check("no repeat while the folder stays failing", digests() === n1, digests());
  [, v] = await api("GET", "/admin/api/alerts");
  check("the page lists it as an open problem", v.open.length === 1 && v.open[0].kind === "folder.sync_failing", v.open);

  // The admin page in a real browser: the section renders from the API, and Send a test works. Any page error fails.
  {
    const { chromium } = createRequire(import.meta.url)("playwright");
    const browser = await chromium.launch();
    try {
      const pg = await browser.newPage({ viewport: { width: 1280, height: 900 } });
      const errors = []; pg.on("pageerror", (e) => errors.push(e.message)); pg.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
      await pg.goto(`${W}/admin`);
      await pg.waitForSelector("#login:not(.hidden)");
      errors.length = 0;   // before sign-in the page probes /admin/api/state without a token: that 401 is expected
      await pg.fill("#adminTok", ADMIN); await pg.click("#loginForm button");
      await pg.waitForSelector("#alHooks code", { timeout: 15_000 });
      const ui = await pg.evaluate(() => ({ emails: document.getElementById("alEmails").value, hook: document.querySelector("#alHooks code")?.textContent, open: document.getElementById("alOpen").textContent, note: document.getElementById("alEmailNote").textContent }));
      check("browser: emails, webhook host, open problem and sender shown", ui.emails === "ops@example.com\nsecond@example.com" && ui.hook === "127.0.0.1:8798/…" && /Sync keeps failing/.test(ui.open) && /Sent from/.test(ui.note), ui);
      await pg.click("#alTest");
      await pg.waitForFunction(() => /Test sent/.test(document.getElementById("alTestOut").textContent), null, { timeout: 15_000 });
      const out = await pg.textContent("#alTestOut");
      check("browser: Send a test lists each result", /ops@example\.com: sent/.test(out) && /webhook 127\.0\.0\.1:8798\/…: HTTP 200/.test(out), out);
      await pg.locator("#sec-alerts").scrollIntoViewIfNeeded();
      await pg.screenshot({ path: `${OUT}/admin-alerts.png`, fullPage: true });
      check("browser: no page errors", errors.length === 0, errors);
    } finally { await browser.close(); }
  }
  [s] = await api("POST", "/admin/api/dev/seed", { items: [{ key, error: null }] });
  d = await until(() => got.find((g) => g.type === "alerts.digest" && g.events?.some((e) => e.status === "resolved")), 60_000);
  check("receiver: a signed 'recovered' message", d?.ok && d.events[0].message.startsWith("Recovered"), d?.events ?? d?.error);
  [, v] = await api("GET", "/admin/api/alerts");
  check("no open problem after recovery", v.open.length === 0, v.open);

  // Rotation: two signatures for a day, each verifies.
  [s, r] = await api("POST", `/admin/api/alerts/webhooks/${hookId}/rotate`);
  check("rotate answers a new secret once", s === 200 && /^whsec_/.test(r.secret) && r.secret !== secrets[0]);
  secrets = [secrets[0], r.secret];
  const before = got.length;
  await api("POST", "/admin/api/alerts/test");
  d = await until(() => got.length > before && got.at(-1));
  check("after rotation: two signatures, old and new secret both verify", d?.sigCount === 2 && d?.verifiedBy?.every(Boolean), d && { sigs: d.sigCount, by: d.verifiedBy });

  // A forged delivery (wrong secret) is caught by the snippet.
  let forged = null; try { verifyDrive2diskWebhook("whsec_" + randomBytes(32).toString("base64"), { "webhook-id": "msg_x", "webhook-timestamp": String(Math.floor(Date.now() / 1000)), "webhook-signature": "v1,AAAA" }, "{}"); } catch (e) { forged = e.message; }
  check("the receiver snippet refuses a forged delivery", forged === "bad signature", forged);

  // Failures: 500 and a redirect; the redirect is not followed and nothing of the answer is stored.
  answer = { status: 500 };
  [s, r] = await api("POST", "/admin/api/alerts/test");
  check("a 500 from the receiver is reported", r.results.find((x) => x.target.startsWith("webhook"))?.detail === "HTTP 500", r.results);
  answer = { status: 302, location: `http://127.0.0.1:${RPORT}/landed` };
  [s, r] = await api("POST", "/admin/api/alerts/test");
  await sleep(500);
  check("a redirect is a failure and is not followed", r.results.find((x) => x.target.startsWith("webhook"))?.detail === "HTTP 302 (redirects are not followed)" && hits.redirectTarget === 0, [r.results, hits]);
  [, v] = await api("GET", "/admin/api/alerts");
  check("tests do not count towards turning the webhook off; the receiver's body is not stored", v.webhooks[0].enabled && v.webhooks[0].fails === 0 && !JSON.stringify(v).includes("receiver page text"), v.webhooks[0]);
  answer = { status: 200 };

  // Off, on, remove.
  check("turn off", (await api("POST", `/admin/api/alerts/webhooks/${hookId}/disable`))[1]?.enabled === false);
  check("turn on", (await api("POST", `/admin/api/alerts/webhooks/${hookId}/enable`))[1]?.enabled === true);
  check("remove", (await api("POST", `/admin/api/alerts/webhooks/${hookId}/remove`))[1]?.removed === true);
  check("unknown webhook id: 404", (await api("POST", `/admin/api/alerts/webhooks/wh_0000000000000000/rotate`))[0] === 404);
  [, v] = await api("GET", "/admin/api/alerts");
  check("no webhooks left", v.webhooks.length === 0);
  // The emails, as wrangler's simulator wrote them (nothing is sent from a local run).
  const texts = [...devlog.matchAll(/Text: (\S+\.txt)/g)].map((m) => { try { return readFileSync(m[1], "utf8"); } catch { return ""; } });
  check("emails written by the simulator: test, failing and recovered", texts.some((t) => t.includes("Test alert from drive2disk")) && texts.some((t) => t.includes('"Synthetic failing folder" keeps failing to sync: copying from Drive failed')) && texts.some((t) => t.includes('Recovered: "Synthetic failing folder" syncs again')), texts.length);
  check("every email links the admin page and holds no raw error or file name", texts.length > 0 && texts.every((t) => t.includes(`Admin page: ${W}/admin`) && !/synthetic-private-file|rclone|HTTP 500/.test(t)));
  check("every delivery the receiver got verified", got.every((g) => g.ok), got.filter((g) => !g.ok).map((g) => g.error));
  check("the Worker's log carries no secret and no webhook path", !devlog.includes("whsec_") && !secrets.some((x) => devlog.includes(x.slice(6))) && !devlog.includes("path-that-is-secret"));
} catch (e) {
  check(`no exception: ${e.message}`, false);
} finally {
  stop();
  writeFileSync(`${OUT}/wrangler-dev.log`, devlog.replaceAll(ADMIN, "<admin-token>").replace(/whsec_[A-Za-z0-9+/=]+/g, "whsec_<redacted>"));
  writeFileSync(`${OUT}/checks.json`, JSON.stringify({ passed: checks.filter((c) => c.ok).length, failed, checks }, null, 2));
  console.log(`\n${checks.length - failed}/${checks.length} passed`);
  process.exit(failed ? 1 : 0);
}
