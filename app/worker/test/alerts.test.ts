/** Alerts (src/alerts.ts): signing and verification, the URL guard, conditions, and the fire / digest / deliver /
 *  retry / auto-disable state machine against a fake clock, a fake DNS and a fake receiver.
 *  bun test test/alerts.test.ts */
import { expect, test } from "bun:test";
import { Database } from "bun:sqlite";
import { Alerts, checkUrl, conditions, category, DISABLE_AFTER, hostBlocked, ipBlocked, MAX_ATTEMPTS, newSecret, resolveCheck, RETRY_MS, sign, verify, type Resolver } from "../src/alerts";
import type { FolderRow } from "../src/folders";

function sqlStorage(): SqlStorage {
  const db = new Database(":memory:");
  return { exec(q: string, ...b: unknown[]) {
    const rows = db.query(q).all(...(b.map((x) => (x === undefined ? null : x)) as any[])) as Record<string, unknown>[];
    return { toArray: () => rows, one: () => rows[0], [Symbol.iterator]: () => rows[Symbol.iterator]() };
  } } as unknown as SqlStorage;
}
const H = (o: Record<string, string>) => new Headers(o);

// ------------------------------------------------------------------ signing

test("signature matches the Standard Webhooks reference vector", async () => {
  // From the Standard Webhooks specification's reference libraries.
  const s = await sign("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw", "msg_p5jXN8AQM9LWM0D4loKWxJek", 1614265330, '{"test": 2432232314}');
  expect(s).toBe("v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE=");
});

test("verify accepts a good delivery and refuses tampering, replay, a wrong secret", async () => {
  const sec = newSecret(), other = newSecret(), body = '{"a":1}', now = 1_765_000_000_000, ts = Math.floor(now / 1000);
  expect(sec).toMatch(/^whsec_[A-Za-z0-9+/]{43}=$/);
  const sig = await sign(sec, "msg_1", ts, body);
  const hd = (o: Partial<Record<string, string>> = {}) => H({ "webhook-id": "msg_1", "webhook-timestamp": String(ts), "webhook-signature": sig, ...o } as Record<string, string>);
  expect(await verify(sec, hd(), body, now)).toBe(true);
  // During a rotation two signatures are sent; either secret verifies.
  expect(await verify(other, hd({ "webhook-signature": `${sig} ${await sign(other, "msg_1", ts, body)}` }), body, now)).toBe(true);
  await expect(verify(sec, hd(), '{"a":2}', now)).rejects.toThrow("no matching signature");
  await expect(verify(sec, hd({ "webhook-id": "msg_2" }), body, now)).rejects.toThrow("no matching signature");
  await expect(verify(other, hd(), body, now)).rejects.toThrow("no matching signature");
  await expect(verify(sec, hd(), body, now + 6 * 60_000)).rejects.toThrow("timestamp");
  await expect(verify(sec, hd({ "webhook-signature": "v1,!!!" }), body, now)).rejects.toThrow();
  await expect(verify(sec, H({}), body, now)).rejects.toThrow("missing");
});

// ------------------------------------------------------------------ the URL guard

test("the URL guard refuses non-HTTPS, odd ports, credentials, internal names and addresses", () => {
  const ok = ["https://hooks.example.com/x/y?z=1", "https://alerts.acme.io", "https://8.8.8.8/hook", "https://[2606:4700::1111]/h", "https://hooks.example.com:443/a"];
  const bad = ["http://hooks.example.com/", "ftp://x.com", "https://hooks.example.com:8443/", "https://u:p@hooks.example.com/", "https://localhost/", "https://a.localhost/",
    "https://127.0.0.1/", "https://2130706433/", "https://0x7f.1/", "https://10.1.2.3/", "https://172.16.0.1/", "https://192.168.1.1/", "https://169.254.169.254/latest/meta-data",
    "https://100.64.0.1/", "https://0.0.0.0/", "https://[::1]/", "https://[::ffff:127.0.0.1]/", "https://[::ffff:a9fe:a9fe]/", "https://[fd00::1]/", "https://[fe80::1]/", "https://[::]/",
    "https://metadata.google.internal/", "https://metadata/", "https://intranet/", "https://db.internal/", "https://nas.local/", "https://router.home.arpa/", "https://x.corp/",
    "https://archil-spike-d.example.workers.dev/admin/api/state", "not a url", "https://224.0.0.1/", "https://[ff02::1]/", "https://[64:ff9b::a00:1]/"];
  for (const u of ok) expect([u, checkUrl(u, { ownHost: "archil-spike-d.example.workers.dev" }).ok]).toEqual([u, true]);
  for (const u of bad) expect([u, checkUrl(u, { ownHost: "archil-spike-d.example.workers.dev" }).ok]).toEqual([u, false]);
  // Local tests may use a receiver on this machine over http; nothing else is loosened.
  expect(checkUrl("http://127.0.0.1:8792/hook", { local: true }).ok).toBe(true);
  expect(checkUrl("http://10.0.0.1/hook", { local: true }).ok).toBe(false);
  expect(checkUrl("http://127.0.0.1:8792/hook").ok).toBe(false);
  // Its own address is refused in every mode, also when a local test loosens the rest.
  expect(checkUrl("http://127.0.0.1:8797/admin/api/state", { local: true, ownHost: "127.0.0.1:8797" }).ok).toBe(false);
  expect(checkUrl("https://d2d.example.workers.dev/x", { ownHost: "d2d.example.workers.dev" }).ok).toBe(false);
});

test("ipBlocked and hostBlocked", () => {
  for (const ip of ["10.0.0.1", "127.1.2.3", "169.254.1.1", "192.0.2.5", "198.18.3.4", "255.255.255.255", "::1", "fc12::5", "fe80::1", "2001:db8::1", "::ffff:10.0.0.1", "::ffff:192.168.0.1"]) expect([ip, ipBlocked(ip)]).not.toEqual([ip, null]);
  for (const ip of ["1.1.1.1", "8.8.4.4", "2606:4700:4700::1111", "::ffff:8.8.8.8", "172.32.0.1", "100.128.0.1"]) expect([ip, ipBlocked(ip)]).toEqual([ip, null]);
  expect(hostBlocked("hooks.slack.com")).toBeNull();
  expect(hostBlocked("HOOKS.EXAMPLE.COM.")).toBeNull();
  expect(hostBlocked("svc.cluster.local")).not.toBeNull();
});

test("resolveCheck refuses names that resolve or point to internal addresses, and fails closed", async () => {
  const dns: Record<string, { A?: string[]; AAAA?: string[]; CNAME?: string; status?: number }> = {
    "good.example.com": { A: ["93.184.216.34"], AAAA: ["2606:2800:220:1::1"] },
    "rebind.example.com": { A: ["93.184.216.34", "10.0.0.7"] },
    "meta.example.com": { A: ["169.254.169.254"] },
    "v6.example.com": { AAAA: ["fd00::1"] },
    "alias.example.com": { CNAME: "db.internal", A: ["93.184.216.34"] },
    "gone.example.com": { status: 3 },
  };
  const resolve: Resolver = async (h, t) => {
    if (h === "broken.example.com") throw new Error("down");
    const d = dns[h] ?? {};
    const answers = [...(d.CNAME ? [{ type: 5, data: d.CNAME + "." }] : []), ...((t === "A" ? d.A : d.AAAA) ?? []).map((x) => ({ type: t === "A" ? 1 : 28, data: x }))];
    return { status: d.status ?? 0, answers };
  };
  expect(await resolveCheck("good.example.com", resolve)).toBeNull();
  for (const h of ["rebind.example.com", "meta.example.com", "v6.example.com", "alias.example.com", "gone.example.com", "broken.example.com", "nothing.example.com"])
    expect([h, await resolveCheck(h, resolve)]).not.toEqual([h, null]);
});

// ------------------------------------------------------------------ conditions

const T0 = Date.parse("2026-12-14T09:00:00Z");
function folder(p: Partial<FolderRow>): FolderRow {
  return { key: "board-packs-a1b2c3", drive_id: "1AbCdEfGhIjKlMnOpQrStUvWxYz_secretid", title: "Board packs", link: null, autosync: 1, interval_sec: 60, created_at: new Date(T0 - 86400_000).toISOString(),
    state: "ready", phase: null, detail: null, job_started_at: null, first_ready_at: null, first_ready_ms: null, last_ok_at: null, verified_at: null, last_check_at: null,
    last_error: null, removing: 0, dirty_seq: 1, done_seq: 1, gate: null, lease_until: 0, inflight: null, summary: null, errors: 0, next_try: 0, fail_since: null, disk_id: "dsk-1", mirrored_at: null,
    disk_name: null, disk_name_at: null, wanted: 0, kind: "drive", ...p };
}

test("categories never carry the raw error", () => {
  expect(category("rclone exit 1: Failed to copy: Q3 secret plan.docx: googleapi 500")).toBe("copying from Drive failed");
  expect(category("S3 PUT spike-d/store/board-packs/service.json: HTTP 503 after 4 tries")).toBe("Archil storage or VM error");
  expect(category("rclone exit 2: Q3 secret plan.docx: file not found")).toBe("copying from Drive failed");
  expect(category("extraction failed: Traceback in Q3 secret plan.docx")).toBe("reading file text failed");
  expect(category("Google access expired or was removed: connect Google again")).toBe("Google access expired or was removed");
  expect(category("The folder is in the Drive trash. Nothing on the disk was changed; restore it to resume syncing.")).toBe("the Drive folder is in the Drive trash (restore it to resume syncing)");
  expect(category("weird")).toBe("sync failed");
});

test("conditions: failing, stuck, removal, Google folded into one, credentials, spaces ignored", () => {
  const rows = [
    folder({ key: "a", title: "A", state: "error", last_error: "rclone exit 2: x.docx" }),
    folder({ key: "b", title: "B", state: "error", last_error: "Google access expired or was removed: connect Google again" }),
    folder({ key: "c", title: "C", state: "error", last_error: "invalid_grant" }),
    folder({ key: "d", title: "D", state: "syncing", job_started_at: new Date(T0 - 4 * 3600_000).toISOString() }),
    folder({ key: "e", title: "E", state: "syncing", job_started_at: new Date(T0 - 3600_000).toISOString() }),
    folder({ key: "f", title: "F", state: "error", removing: 1, last_error: "removal failed: x" }),
    folder({ key: "g", title: "G", state: "error", kind: "space", last_error: "x" }),
  ];
  const c = conditions(rows, 2, T0);
  expect(c.map((x) => `${x.id} ${x.kind}`).sort()).toEqual(["access:cleanup access.cleanup_stuck", "folder:a:failing folder.sync_failing", "folder:d:stuck folder.stuck", "folder:f:removal folder.removal_stuck", "google google.reconnect_needed"]);
  expect(c.find((x) => x.id === "google")!.subject).toBe("2 Drive folders");
});

// ------------------------------------------------------------------ the state machine

function rig(opts: { email?: boolean; from?: string } = {}) {
  let now = T0;
  const kv = new Map<string, unknown>();
  let rows: FolderRow[] = [folder({})], dead = 0;
  const sent: { from: string; to: string; subject: string; text: string }[] = [];
  const posts: { url: string; init: RequestInit; headers: Headers; body: string }[] = [];
  let answer = 200, emailFail: string | null = null, dnsDown = false;
  const env: any = { PUBLIC_BASE: "https://d2d.example.workers.dev" };
  if (opts.email !== false) { env.ALERT_EMAIL = { send: async (m: any) => { if (emailFail) throw Object.assign(new Error("x"), { code: emailFail }); sent.push(m); return { messageId: "m" }; } }; env.DS_ALERT_FROM = opts.from ?? "drive2disk <alerts@alerts.example.com>"; }
  const a = new Alerts({
    sql: sqlStorage(), env, rows: () => rows, deadCreds: () => dead,
    kvGet: (k) => kv.get(k) as any, kvSet: (k, v) => kv.set(k, structuredClone(v)), wake: () => {}, now: () => now,
    resolve: async (_h, t) => { if (dnsDown) throw new Error("resolver down"); return { status: 0, answers: t === "A" ? [{ type: 1, data: "93.184.216.34" }] : [] }; },
    fetch: (async (url: string, init: RequestInit) => { posts.push({ url, init, headers: new Headers(init.headers as any), body: String(init.body) }); return new Response("internal page text", { status: answer }); }) as any,
  });
  return { a, sent, posts, kv,
    at: (ms: number) => { now = T0 + ms; }, now: () => now,
    set: (r: FolderRow[]) => { rows = r; }, dead: (n: number) => { dead = n; },
    answer: (n: number) => { answer = n; }, dns: (down: boolean) => { dnsDown = down; }, emailFail: (c: string | null) => { emailFail = c; } };
}

test("a failing folder fires after its hold, once, as one digest per target; then resolves", async () => {
  const r = rig();
  r.a.setEmails(["ops@example.com", "Two@Example.com"]);
  const { secret } = await r.a.addWebhook("https://hooks.example.com/T000/secret-path");
  r.set([folder({ state: "error", last_error: "S3 PUT spike-d/store/Q3 secret plan.docx: HTTP 503" })]);
  await r.a.run();
  expect(r.sent.length + r.posts.length).toBe(0);                     // held
  expect(r.a.view().waiting.length).toBe(1);
  r.at(14 * 60_000); await r.a.run();
  expect(r.sent.length + r.posts.length).toBe(0);
  r.at(15 * 60_000); await r.a.run();
  expect(r.sent.map((m) => m.to).sort()).toEqual(["ops@example.com", "two@example.com"]);
  expect(r.posts.length).toBe(1);
  const p = r.posts[0];
  expect(p.init.redirect).toBe("manual");
  expect(await verify(secret, p.headers, p.body, r.now())).toBe(true);
  const j = JSON.parse(p.body);
  expect(j.type).toBe("alerts.digest");
  expect(j.data.events[0]).toMatchObject({ type: "folder.sync_failing", status: "firing", folder: "Board packs", state: "error", reason: "Archil storage or VM error" });
  expect(j.data.admin_url).toBe("https://d2d.example.workers.dev/admin");
  // Nothing from Drive but the title, no raw error, no secret.
  for (const leak of ["secretid", "Q3 secret plan", "rclone", "whsec_", "dsk-1", "board-packs-a1b2c3"]) expect(p.body.includes(leak) || r.sent[0].text.includes(leak)).toBe(false);
  expect(r.sent[0].subject).toContain("Board packs");
  // Same condition, many alarms later: nothing more.
  for (let i = 16; i < 40; i++) { r.at(i * 60_000); await r.a.run(); }
  expect(r.posts.length).toBe(1);
  expect(r.a.view().open.length).toBe(1);
  // Recovers: one "resolved" message (5 min after the last digest).
  r.set([folder({ state: "ready" })]);
  r.at(41 * 60_000); await r.a.run();
  expect(r.posts.length).toBe(2);
  expect(JSON.parse(r.posts[1].body).data.events[0]).toMatchObject({ status: "resolved", state: "ok" });
  expect(r.a.view().open.length).toBe(0);
});

test("a failing folder that is removed ends as \"no longer watched\", not \"syncs again\"", async () => {
  const r = rig();
  r.a.setEmails(["ops@example.com"]);
  r.set([folder({ state: "error", last_error: "The folder is in the Drive trash. Nothing on the disk was changed; restore it to resume syncing." })]);
  await r.a.run(); r.at(15 * 60_000); await r.a.run();
  expect(r.sent.length).toBe(1);
  expect(r.sent[0].text).toContain("is in the Drive trash");
  r.set([folder({ state: "error", removing: 1, last_error: null })]);          // being removed: not "syncs again"
  r.at(21 * 60_000); await r.a.run();
  expect(r.sent.length).toBe(2);
  expect(r.sent[1].text).toContain('No longer watched: "Board packs" was removed from drive2disk.');
  expect(r.sent[1].text).not.toContain("syncs again");
});

test("a retry keeps a failing folder's condition: the hold runs from the first failure, and no \"syncs again\" while it retries", async () => {
  const r = rig();
  r.a.setEmails(["ops@example.com"]);
  const trash = "The folder is in the Drive trash. Nothing on the disk was changed; restore it to resume syncing.";
  const failing = (n: number, state: "error" | "syncing") => folder({ state, errors: n, last_error: trash, fail_since: T0 - 60_000 });
  // The first failure was a minute before this pass: the hold ends 15 min after it, not after the pass.
  r.set([failing(1, "error")]); await r.a.run();
  expect(r.a.view().waiting[0]).toMatchObject({ since: new Date(T0 - 60_000).toISOString(), fires_at: new Date(T0 + 14 * 60_000).toISOString() });
  // Retries (state "syncing" for their run) at +1, +3, +7 min: the condition and its hold stay.
  for (const [m, n] of [[1, 1], [1.1, 2], [3, 2], [3.1, 3], [7, 3], [7.1, 4]] as const) {
    r.at(m * 60_000); r.set([failing(n, m % 1 ? "error" : "syncing")]); await r.a.run();
    expect(r.a.view().waiting[0]?.fires_at).toBe(new Date(T0 + 14 * 60_000).toISOString());
  }
  r.at(14 * 60_000); r.set([failing(4, "error")]); await r.a.run();
  expect(r.sent.length).toBe(1);
  expect(r.sent[0].text).toContain("keeps failing to sync");
  expect(r.sent[0].text).toContain("since 2026-12-14 08:59 UTC");
  // The next retry, after it fired: nothing (it was "Recovered: ... syncs again." before pass 13).
  r.at(30 * 60_000); r.set([failing(5, "syncing")]); await r.a.run();
  r.at(36 * 60_000); r.set([failing(5, "syncing")]); await r.a.run();
  expect(r.sent.length).toBe(1);
  expect(r.a.view().open.length).toBe(1);
  // A finished sync: "syncs again".
  r.at(40 * 60_000); r.set([folder({ state: "ready" })]); await r.a.run();
  r.at(46 * 60_000); await r.a.run();
  expect(r.sent.length).toBe(2);
  expect(r.sent[1].text).toContain("syncs again");
});

test("a new run of failures after a recovery no pass saw: the old incident resolves, the new one holds again", async () => {
  const r = rig();
  r.a.setEmails(["ops@example.com"]);
  const run = (since: number, n: number) => folder({ state: "error", errors: n, last_error: "rclone exit 2", fail_since: since });
  r.set([run(T0, 1)]); await r.a.run();
  r.at(15 * 60_000); r.set([run(T0, 4)]); await r.a.run();
  expect(r.sent.length).toBe(1);
  // Between two passes the folder synced (errors 0, fail_since cleared) and failed again (a new fail_since).
  r.at(20 * 60_000); r.set([run(T0 + 19 * 60_000, 1)]); await r.a.run();
  r.at(25 * 60_000); await r.a.run();
  expect(r.sent.length).toBe(2);
  expect(r.sent[1].text).toContain("syncs again");
  expect(r.a.view().waiting[0]).toMatchObject({ since: new Date(T0 + 19 * 60_000).toISOString(), fires_at: new Date(T0 + 34 * 60_000).toISOString() });
  r.at(34 * 60_000); await r.a.run();
  expect(r.sent.length).toBe(3);
  expect(r.sent[2].text).toContain("keeps failing");
});

test("a stuck sync that ends in a failure is not \"finished syncing\"", async () => {
  const r = rig();
  r.a.setEmails(["ops@example.com"]);
  r.set([folder({ state: "syncing", job_started_at: new Date(T0 - 4 * 3600_000).toISOString() })]);
  await r.a.run();
  expect(r.sent.length).toBe(1);
  expect(r.sent[0].text).toContain("without finishing");
  r.at(10 * 60_000); r.set([folder({ state: "error", errors: 1, last_error: "rclone exit 2", fail_since: T0 + 9 * 60_000 })]); await r.a.run();
  r.at(16 * 60_000); await r.a.run();
  expect(r.sent.map((m) => m.text).join("\n")).not.toContain("finished syncing");
  r.at(24 * 60_000); await r.a.run();
  expect(r.sent.at(-1)!.text).toContain("keeps failing");
});

test("a condition that clears before its hold sends nothing; changes inside one window are one digest", async () => {
  const r = rig();
  r.a.setEmails(["ops@example.com"]);
  r.set([folder({ state: "error", last_error: "x" })]);
  await r.a.run(); r.at(10 * 60_000); r.set([folder({})]); await r.a.run();
  r.at(60 * 60_000); await r.a.run();
  expect(r.sent.length).toBe(0);
  // Two folders fail and Google is lost at once: one email.
  r.set([folder({ key: "a", title: "A", state: "error", last_error: "extraction failed" }), folder({ key: "b", title: "B", state: "error", last_error: "invalid_grant" }), folder({ key: "c", title: "C", state: "error", last_error: "invalid_grant" })]);
  r.at(61 * 60_000); await r.a.run();
  r.at(66 * 60_000); await r.a.run();                                  // Google's hold (5 min) ends first
  r.at(76 * 60_000); await r.a.run();                                  // folder A's (15 min)
  expect(r.sent.length).toBe(2);
  expect(r.sent[0].text).toContain("Connect Google");
  expect(r.sent[0].text).toContain("2 Drive folders");
  expect(r.sent[1].text).toContain('"A" keeps failing to sync: reading file text failed');
});

test("webhook retries back off, are bounded, and the webhook is turned off after repeated failures (and the admin told)", async () => {
  const r = rig();
  r.a.setEmails(["ops@example.com"]);
  await r.a.addWebhook("https://hooks.example.com/h");
  r.answer(500);
  r.dead(3);
  let t = 0;
  r.at(t); await r.a.run();
  t = 31 * 60_000; r.at(t); await r.a.run();                           // fires; first attempt fails
  expect(r.posts.length).toBe(1);
  const id = r.posts[0].headers.get("webhook-id");
  r.at(t + RETRY_MS[0] - 1000); await r.a.run();                       // not before it is due
  expect(r.posts.length).toBe(1);
  for (const d of RETRY_MS) { t += d; r.at(t); await r.a.run(); }
  expect(r.posts.length).toBe(MAX_ATTEMPTS);
  expect(new Set(r.posts.map((p) => p.headers.get("webhook-id")))).toEqual(new Set([id]));   // one id across retries
  expect(r.posts[1].headers.get("webhook-timestamp")).not.toBe(r.posts[0].headers.get("webhook-timestamp"));
  t += 24 * 3600_000; r.at(t); await r.a.run();
  expect(r.posts.length).toBe(MAX_ATTEMPTS);                           // gave up
  expect(r.a.view().webhooks[0].last_result).toContain("gave up");
  // More failing messages until DISABLE_AFTER attempts in a row.
  r.dead(0); t += 60 * 60_000; r.at(t); await r.a.run();              // resolves: a second message
  for (let i = 0; i < 10; i++) { t += 7 * 3600_000; r.at(t); await r.a.run(); }
  const w = r.a.view().webhooks[0];
  expect(r.posts.length).toBe(DISABLE_AFTER);
  expect(w.enabled).toBe(false);
  expect(w.disabled_at).not.toBeNull();
  expect(r.sent.some((m) => /webhook was turned off/.test(m.subject) && m.text.includes("hooks.example.com/…"))).toBe(true);
  // Turned on again: counted from zero.
  r.a.setEnabled(w.id, true);
  expect(r.a.view().webhooks[0]).toMatchObject({ enabled: true, fails: 0 });
});

test("a redirect is a failure and is not followed; the answer's body is never stored", async () => {
  const r = rig({ email: false });
  await r.a.addWebhook("https://hooks.example.com/h");
  r.answer(302);
  const res = await r.a.test();
  expect(res.results[0]).toMatchObject({ ok: false, detail: "HTTP 302 (redirects are not followed)" });
  expect(JSON.stringify(r.a.view())).not.toContain("internal page text");
});

test("email not configured is said, never silent; binding errors are shown per address", async () => {
  const off = rig({ email: false });
  off.a.setEmails(["ops@example.com"]);
  expect(off.a.view().email.problem).toContain("Email is not configured");
  const t = await off.a.test();
  expect(t.results[0]).toMatchObject({ target: "ops@example.com", ok: false });
  expect(t.results[0].detail).toContain("Email is not configured");
  expect(off.a.view().email.recipients[0].last.detail).toContain("Email is not configured");
  const noFrom = rig({ from: "" });
  expect(noFrom.a.emailProblem()).toContain("DS_ALERT_FROM");
  const on = rig();
  on.a.setEmails("a@example.com, b@example.com");
  on.emailFail("E_RECIPIENT_NOT_ALLOWED");
  const t2 = await on.a.test();
  expect(t2.results.map((x) => x.detail)).toEqual(["not sent: E_RECIPIENT_NOT_ALLOWED", "not sent: E_RECIPIENT_NOT_ALLOWED"]);
  on.emailFail(null);
  expect((await on.a.test()).results.every((x) => x.ok)).toBe(true);
  expect(() => on.a.setEmails(["not-an-email"])).toThrow();
  expect(() => on.a.setEmails(Array.from({ length: 11 }, (_, i) => `p${i}@example.com`))).toThrow();
});

test("rotation: both secrets sign for the overlap, then only the new one; secrets never in the view", async () => {
  const r = rig({ email: false });
  const { id, secret: old } = await r.a.addWebhook("https://hooks.example.com/h");
  const { secret: fresh } = r.a.rotate(id);
  expect(fresh).not.toBe(old);
  await r.a.test();
  const p = r.posts.at(-1)!;
  expect(p.headers.get("webhook-signature")!.split(" ").length).toBe(2);
  expect(await verify(old, p.headers, p.body, r.now())).toBe(true);
  expect(await verify(fresh, p.headers, p.body, r.now())).toBe(true);
  r.at(25 * 3600_000); await r.a.run(); await r.a.test();
  const q = r.posts.at(-1)!;
  expect(q.headers.get("webhook-signature")!.split(" ").length).toBe(1);
  await expect(verify(old, q.headers, q.body, r.now())).rejects.toThrow();
  expect(await verify(fresh, q.headers, q.body, r.now())).toBe(true);
  const v = JSON.stringify(r.a.view());
  for (const s of [old, fresh, "/h"]) expect(v.includes(s.slice(6) || s)).toBe(false);
  expect(v).toContain("hooks.example.com");
});

test("adding a webhook refuses bad URLs, duplicates and more than five", async () => {
  const r = rig();
  await expect(r.a.addWebhook("http://hooks.example.com/")).rejects.toThrow("https");
  await expect(r.a.addWebhook("https://169.254.169.254/")).rejects.toThrow("not allowed");
  await expect(r.a.addWebhook("https://d2d.example.workers.dev/admin/api/state")).rejects.toThrow("own address");
  await r.a.addWebhook("https://hooks.example.com/1");
  await expect(r.a.addWebhook("https://hooks.example.com/1")).rejects.toThrow("already");
  for (let i = 2; i <= 5; i++) await r.a.addWebhook(`https://hooks.example.com/${i}`);
  await expect(r.a.addWebhook("https://hooks.example.com/6")).rejects.toThrow("At most");
});

test("wakeAt: a hold ending, a digest due, a retry due", async () => {
  const r = rig();
  expect(r.a.wakeAt(r.now())).toBeNull();                             // nobody to tell: no alarm of its own
  r.a.setEmails(["ops@example.com"]);
  r.set([folder({ state: "error", last_error: "x" })]);
  await r.a.run();
  expect(r.a.wakeAt(r.now())).toBe(T0 + 5 * 60_000);                  // the heartbeat, while anyone is on the list
  r.at(12 * 60_000); await r.a.run();
  expect(r.a.wakeAt(r.now())).toBe(T0 + 15 * 60_000);                 // the hold ends before the next heartbeat
  r.emailFail("E_RATE_LIMIT_EXCEEDED");
  r.at(15 * 60_000); await r.a.run();
  expect(r.a.wakeAt(r.now())).toBe(T0 + 15 * 60_000 + RETRY_MS[0]);   // a transient email error is retried
});

test("the DNS check failing on our side is retried (fails closed) but does not count towards turning the webhook off", async () => {
  const r = rig({ email: false });
  await r.a.addWebhook("https://hooks.example.com/h");
  r.dns(true);
  r.dead(1);
  let t = 31 * 60_000; await r.a.run(); r.at(t); await r.a.run();
  for (const d of RETRY_MS) { t += d; r.at(t); await r.a.run(); }
  const w = r.a.view().webhooks[0];
  expect(r.posts.length).toBe(0);                                      // nothing was sent unchecked
  expect(w).toMatchObject({ enabled: true, fails: 0 });
  expect(w.last_result).toContain("could not be checked");
});
