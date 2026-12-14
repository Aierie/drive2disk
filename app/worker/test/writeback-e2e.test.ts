/**
 * Write-back (beta), end to end on this machine: the real Writeback class (src/writeback.ts) with the real VM scripts
 * (vm/wb-list.py, vm/wb-upload.py run by python3 here, standing in for an Archil exec), against a fake Drive on
 * 127.0.0.1 that speaks the parts of the Drive v3 API the beta uses: generateIds, files create/get/patch/list with
 * appProperties, and resumable uploads (308 between chunks, a status query after a 503).
 *
 * Synthetic files only; no network beyond 127.0.0.1. The fake Drive behaves as drive.file does: files.list shows only
 * what the app made, so a file a person adds in Drive is invisible to the app (and must stay untouched).
 *
 *   bun test test/writeback-e2e.test.ts
 */
import { afterAll, beforeAll, expect, test } from "bun:test";
import { createHash } from "node:crypto";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { Writeback, WB_SCOPE, type WbSpace } from "../src/writeback";
import { renderAdminPage } from "../src/access-page";
import { sqlStorage } from "./tear/fakes";

const ACCESS = "test-access-token-not-real";
const FOLDER = "application/vnd.google-apps.folder";

// ------------------------------------------------------------------ the fake Drive

interface Item { id: string; name: string; parents: string[]; mimeType: string; appProperties: Record<string, string>; trashed: boolean; content: Buffer; byApp: boolean; revisions: number }
class FakeDrive {
  items = new Map<string, Item>();
  sessions = new Map<string, { meta: any; id: string | null; size: number; got: Buffer[]; received: number }>();
  seq = 0;
  calls: string[] = [];
  authSeen = new Set<string>();
  failChunkOnce = new Set<string>();     // file names whose first chunk PUT answers 503 once
  base = "";
  md5 = (b: Buffer) => createHash("md5").update(b).digest("hex");
  trashedDeep(it: Item): boolean { for (let x: Item | undefined = it, n = 0; x && n < 50; x = this.items.get(x.parents[0]), n++) if (x.trashed) return true; return false; }
  json(it: Item) {
    return { id: it.id, name: it.name, parents: it.parents, mimeType: it.mimeType, trashed: it.trashed, appProperties: it.appProperties,
      ...(it.mimeType === FOLDER ? {} : { md5Checksum: this.md5(it.content), size: String(it.content.length) }) };
  }
  add(meta: any, content = Buffer.alloc(0), byApp = true): Item {
    const id = meta.id ?? `id${String(++this.seq).padStart(12, "0")}`;
    const it: Item = { id, name: meta.name, parents: meta.parents ?? ["myroot"], mimeType: meta.mimeType ?? "application/octet-stream", appProperties: meta.appProperties ?? {}, trashed: false, content, byApp, revisions: 1 };
    this.items.set(id, it);
    return it;
  }
  async handle(req: IncomingMessage, res: ServerResponse) {
    const u = new URL(req.url!, this.base);
    const chunks: Buffer[] = [];
    for await (const c of req) chunks.push(c as Buffer);
    const body = Buffer.concat(chunks);
    this.authSeen.add(String(req.headers.authorization ?? ""));
    this.calls.push(`${req.method} ${u.pathname}`);
    const send = (status: number, j?: unknown, h: Record<string, string> = {}) => { res.writeHead(status, { "content-type": "application/json", ...h }); res.end(j === undefined ? "" : JSON.stringify(j)); };
    const err = (status: number, reason = "notFound") => send(status, { error: { code: status, message: reason, errors: [{ reason }] } });
    let m: RegExpExecArray | null;
    if (req.method === "GET" && u.pathname === "/drive/v3/files/generateIds") return send(200, { ids: [`gen${String(++this.seq).padStart(12, "0")}`] });
    if (req.method === "POST" && u.pathname === "/drive/v3/files") {
      const meta = JSON.parse(body.toString());
      if (meta.id && this.items.has(meta.id)) return err(409, "alreadyExists");
      return send(200, { id: this.add(meta).id });
    }
    if (req.method === "GET" && u.pathname === "/drive/v3/files") {
      const q = u.searchParams.get("q") ?? "";
      const space = /value='([^']*)'/.exec(q)?.[1];
      const all = [...this.items.values()].filter((it) => it.byApp && it.appProperties.d2dSpace === space && !this.trashedDeep(it));
      const from = Number(u.searchParams.get("pageToken") ?? 0), PAGE = 3;     // small pages: the paging loop is used
      return send(200, { files: all.slice(from, from + PAGE).map((it) => this.json(it)), ...(from + PAGE < all.length ? { nextPageToken: String(from + PAGE) } : {}) });
    }
    if ((m = /^\/drive\/v3\/files\/([^/]+)$/.exec(u.pathname))) {
      const it = this.items.get(m[1]);
      if (!it || !it.byApp) return err(404);
      if (req.method === "GET") return send(200, this.json(it));
      if (req.method === "PATCH") {
        const meta = body.length ? JSON.parse(body.toString()) : {};
        if (meta.name !== undefined) it.name = meta.name;
        if (meta.trashed !== undefined) it.trashed = meta.trashed;
        const add = u.searchParams.get("addParents"), rm = u.searchParams.get("removeParents");
        if (add || rm) it.parents = [...it.parents.filter((p) => !(rm ?? "").split(",").includes(p)), ...(add ? [add] : [])].filter((p, i, a) => a.indexOf(p) === i);
        return send(200, { id: it.id });
      }
    }
    if (req.method === "POST" && u.pathname === "/upload/drive/v3/files" || (m = /^\/upload\/drive\/v3\/files\/([^/]+)$/.exec(u.pathname)) && req.method === "PATCH") {
      const id = m?.[1] ?? null;
      if (id && !this.items.get(id)?.byApp) return err(404);
      const s = `s${++this.seq}`;
      this.sessions.set(s, { meta: JSON.parse(body.toString()), id, size: Number(req.headers["x-upload-content-length"]), got: [], received: 0 });
      return send(200, {}, { location: `${this.base}/upload/session/${s}?upload_id=secret-${s}` });
    }
    if (req.method === "PUT" && (m = /^\/upload\/session\/(\w+)$/.exec(u.pathname))) {
      const ss = this.sessions.get(m[1]);
      if (!ss) return err(404);
      const range = String(req.headers["content-range"] ?? "");
      const finish = () => {
        const content = Buffer.concat(ss.got);
        let it: Item;
        if (ss.id) { it = this.items.get(ss.id)!; it.content = content; it.revisions++; Object.assign(it.appProperties, ss.meta.appProperties ?? {}); }
        else it = this.add({ ...ss.meta, mimeType: "application/octet-stream" }, content);
        this.sessions.delete(m![1]);
        return send(200, { id: it.id, md5Checksum: this.md5(content), size: String(content.length) });
      };
      const more = () => (ss.received ? send(308, undefined, { range: `bytes=0-${ss.received - 1}` }) : send(308));
      if (/^bytes \*\//.test(range)) return ss.received === ss.size ? finish() : more();     // a status query
      if (!range && ss.size === 0) return finish();
      const r = /^bytes (\d+)-(\d+)\/(\d+)$/.exec(range);
      if (!r || Number(r[1]) !== ss.received) return err(400, "badRange");
      const name = ss.meta.name ?? this.items.get(ss.id ?? "")?.name;
      if (this.failChunkOnce.has(name)) { this.failChunkOnce.delete(name); return err(503, "backendError"); }
      ss.got.push(body); ss.received += body.length;
      return ss.received === ss.size ? finish() : more();
    }
    return err(404, "noRoute");
  }
  /** Our file at a path under the destination (not trashed), or undefined. */
  at(root: string, path: string): Item | undefined {
    let parent = root;
    const segs = path.split("/");
    for (let i = 0; i < segs.length; i++) {
      const hit = [...this.items.values()].find((it) => it.byApp && !it.trashed && it.parents[0] === parent && it.name === segs[i] && (i < segs.length - 1 ? it.mimeType === FOLDER : true));
      if (!hit) return undefined;
      parent = hit.id;
    }
    return this.items.get(parent);
  }
}

// ------------------------------------------------------------------ the host: python3 here instead of an Archil exec

const drive = new FakeDrive();
const server = createServer((req, res) => { drive.handle(req, res).catch((e) => { res.writeHead(500); res.end(String(e)); }); });
let dir = "", vmtmp = "", mount = "";
const cmds: { cmd: string; access: string | null; out?: string }[] = [];
const space: WbSpace = { key: "team-notes-a1b2c3", title: "Team notes", kind: "space", removing: 0, disk_id: "dsk-0123456789abcdef", created_at: "2026-12-01T00:00:00.000Z" };
let scope: string | null = WB_SCOPE;
let wb: Writeback;

beforeAll(async () => {
  await new Promise<void>((ok) => server.listen(0, "127.0.0.1", ok));
  drive.base = `http://127.0.0.1:${(server.address() as any).port}`;
  dir = mkdtempSync(join(tmpdir(), "wb-e2e-"));
  mount = join(dir, "space"); vmtmp = join(dir, "vmtmp");
  mkdirSync(mount); mkdirSync(vmtmp);
  wb = new Writeback({
    sql: sqlStorage(),
    space: (k) => (k === space.key ? space : undefined),
    grantScope: () => scope,
    token: async () => ACCESS,
    consentLink: async () => "https://consent.invalid/wb",
    exec: async (_disk, cmd, access) => {
      cmds.push({ cmd, access });
      // The exec VM's /tmp is its own: here a scratch folder. The real exec adds the token by its egress policy, so
      // the command itself never carries it (checked below), and the scripts send a dummy bearer.
      const p = Bun.spawn(["bash", "-c", cmd.replace(/\/tmp\/(wb-(list|upload)\.py)/g, `${vmtmp}/$1`)], { env: { PATH: process.env.PATH ?? "/usr/bin:/bin", WB_CHUNK: String(256 * 1024) }, stdout: "pipe", stderr: "pipe" });
      const [stdout, stderr] = [await new Response(p.stdout).text(), await new Response(p.stderr).text()];
      cmds[cmds.length - 1].out = stdout + stderr;
      return { exitCode: await p.exited, stdout, stderr };
    },
    wake: () => {},
    driveBase: drive.base,
    fetch: (i, init) => fetch(i, init),
    mount,
    limits: { quietMs: 2_000 },
  });
});
afterAll(() => { server.close(); rmSync(dir, { recursive: true, force: true }); });

const OLD = Date.now() / 1000 - 3600;
function put(rel: string, content: string | Buffer, mtimeSec = OLD) {
  const p = join(mount, rel);
  mkdirSync(join(p, ".."), { recursive: true });
  writeFileSync(p, content);
  utimesSync(p, mtimeSec, mtimeSec);
}
async function round() { wb.syncNow(space.key); await wb.settle(space.key); return wb.view()[0]; }
const dest = () => wb.row(space.key)!.dest_id!;
const bytes = (n: number, seed: number) => { const b = Buffer.alloc(n); for (let i = 0; i < n; i++) b[i] = (i * 31 + seed * 7) & 255; return b; };

// ------------------------------------------------------------------ the scenario, in order

test("without a drive.file grant, turning on answers a consent link and calls Drive for nothing", async () => {
  scope = null;
  expect(await wb.enable(space.key)).toEqual({ consent: "https://consent.invalid/wb" });
  expect(drive.calls).toEqual([]);
  scope = `${WB_SCOPE} https://www.googleapis.com/auth/drive.readonly`;
  await expect(wb.enable(space.key)).rejects.toThrow(/more than drive.file/);
  expect(drive.calls).toEqual([]);
  scope = WB_SCOPE;
});

test("turning on makes the destination under an ID chosen first; the first round copies the space", async () => {
  put("a.txt", "alpha\n");
  put("dir/b.bin", bytes(700 * 1024, 1));              // 3 chunks of 256 KiB: 308 twice, then 200
  put("dir/deeper/c.md", "# synthetic\n");
  put("~$lock.docx", "x");                              // an editor's lock file: ignored
  mkdirSync(join(mount, "empty"));
  symlinkSync("a.txt", join(mount, "link"));
  put("bad-name", "a plain name");
  writeFileSync(Buffer.concat([Buffer.from(mount + "/bad-"), Buffer.from([0xff]), Buffer.from(".txt")]), "y");
  put("busy.log", "still being written", Date.now() / 1000);
  drive.failChunkOnce.add("b.bin");

  const r = await wb.enable(space.key);
  expect(r.dest?.id).toMatch(/^gen/);
  expect(drive.items.get(r.dest!.id)?.mimeType).toBe(FOLDER);
  await wb.settle(space.key);
  const v = wb.view()[0];
  expect(v.lastError).toBeNull();
  expect(drive.at(dest(), "a.txt")?.content.toString()).toBe("alpha\n");
  expect(drive.md5(drive.at(dest(), "dir/b.bin")!.content)).toBe(drive.md5(bytes(700 * 1024, 1)));
  expect(drive.at(dest(), "dir/deeper/c.md")?.content.toString()).toBe("# synthetic\n");
  expect(drive.at(dest(), "empty")?.mimeType).toBe(FOLDER);
  expect(drive.at(dest(), "~$lock.docx")).toBeUndefined();
  expect(drive.at(dest(), "busy.log")).toBeUndefined();
  expect(v.stats.waiting).toBe(1);
  expect(v.stats.refused.map((x: any) => x.why).join(" | ")).toMatch(/symbolic link.*not valid UTF-8|not valid UTF-8.*symbolic link/);
  expect(v.stats.created).toBe(4);                      // a.txt, b.bin, c.md, the plain bad-name
  expect(v.filesInDrive).toBe(4);
  expect(drive.failChunkOnce.size).toBe(0);            // the 503 on b.bin's first chunk happened, and was resumed
});

test("the token never reaches the VM: commands do not carry it, the scripts send a dummy bearer", () => {
  for (const c of cmds) expect(c.cmd.includes(ACCESS)).toBe(false);
  expect(cmds.some((c) => c.access === ACCESS)).toBe(true);           // the upload exec's egress policy gets it
  expect(cmds.find((c) => c.cmd.includes("wb-list.py"))?.access).toBeNull();   // the listing exec gets nothing
  for (const c of cmds) expect(c.out ?? "").not.toMatch(/upload_id|secret-s\d/);   // a session URI is never printed
  expect([...drive.authSeen].sort()).toEqual([`Bearer ${ACCESS}`, "Bearer dummy-not-a-token"].sort());
});

test("a person's own file in the destination is never touched; changes, deletions and edits in Drive are carried", async () => {
  const human = drive.add({ name: "a.txt", parents: [dest()], appProperties: {} }, Buffer.from("made in Drive by a person"), false);
  put("busy.log", "done now", OLD);                     // finished: goes this round
  put("a.txt", "alpha, edited on the space\n", OLD + 60);
  rmSync(join(mount, "dir/deeper/c.md"));
  const ours = drive.at(dest(), "dir/b.bin")!;
  ours.content = Buffer.from("edited in Drive");       // someone uploaded a new version in Drive
  const aId = drive.at(dest(), "a.txt")!.id;
  const v = await round();
  expect(v.lastError).toBeNull();
  expect(drive.items.get(aId)!.content.toString()).toBe("alpha, edited on the space\n");   // same file, new revision
  expect(drive.items.get(aId)!.revisions).toBe(2);
  expect(drive.md5(ours.content)).toBe(drive.md5(bytes(700 * 1024, 1)));                 // the space wins
  expect(v.stats.conflicts).toBe(1);
  expect(drive.at(dest(), "dir/deeper/c.md")).toBeUndefined();
  expect([...drive.items.values()].find((it) => it.name === "c.md")?.trashed).toBe(true);  // in Drive's trash, not deleted
  expect(drive.at(dest(), "busy.log")?.content.toString()).toBe("done now");
  expect(human.content.toString()).toBe("made in Drive by a person");
  expect(human.trashed).toBe(false);
  expect(drive.items.get(dest())!.trashed).toBe(false);
});

test("renamed or moved in Drive: put back; a folder trashed in Drive: made again with its files", async () => {
  drive.at(dest(), "a.txt")!.name = "renamed by someone.txt";
  const deeper = drive.at(dest(), "dir/deeper")!;
  deeper.trashed = true;
  put("dir/deeper/d.txt", "new under a trashed folder");
  const v = await round();
  expect(v.lastError).toBeNull();
  expect(drive.at(dest(), "a.txt")?.content.toString()).toBe("alpha, edited on the space\n");
  expect(drive.at(dest(), "dir/deeper/d.txt")?.content.toString()).toBe("new under a trashed folder");
  expect(drive.at(dest(), "dir/deeper")!.id).not.toBe(deeper.id);
});

test("off and on again: the same destination; no second folder, no second ID", async () => {
  const before = dest(), gens = drive.calls.filter((c) => c.endsWith("/generateIds")).length;
  wb.disable(space.key);
  expect(() => wb.syncNow(space.key)).toThrow(/Turn write-back on first/);
  const r = await wb.enable(space.key);
  await wb.settle(space.key);
  expect(r.dest!.id).toBe(before);
  expect(drive.calls.filter((c) => c.endsWith("/generateIds")).length).toBe(gens);
  expect([...drive.items.values()].filter((it) => it.appProperties.d2dRoot === "1").length).toBe(1);
});

test("the destination in Drive's trash: the round stops and says so, and writes nowhere else", async () => {
  drive.items.get(dest())!.trashed = true;
  const n = drive.items.size;
  put("after-trash.txt", "x");
  const v = await round();
  expect(v.lastError).toMatch(/in Drive's trash/);
  expect(drive.items.size).toBe(n);
  drive.items.get(dest())!.trashed = false;
  const v2 = await round();
  expect(v2.lastError).toBeNull();
  expect(drive.at(dest(), "after-trash.txt")?.content.toString()).toBe("x");
});

test("most of the space gone at once: deletions held until the admin allows them", async () => {
  for (let i = 0; i < 12; i++) put(`many/f${i}.txt`, `file ${i}`);
  expect((await round()).lastError).toBeNull();
  rmSync(join(mount, "many"), { recursive: true });
  for (const f of ["a.txt", "busy.log", "after-trash.txt", "bad-name", "dir"]) rmSync(join(mount, f), { recursive: true, force: true });
  const v = await round();
  expect(v.stats.held).toBeGreaterThanOrEqual(12);
  expect(drive.at(dest(), "many/f0.txt")).toBeDefined();
  wb.syncNow(space.key, true); await wb.settle(space.key);
  const v2 = wb.view()[0];
  expect(v2.stats.held).toBe(0);
  expect(drive.at(dest(), "many/f0.txt")).toBeUndefined();
  expect(drive.at(dest(), "many")?.mimeType).toBe(FOLDER);                 // folders stay
});

test("a space being deleted: write-back stops, its rows go, Drive is not touched", async () => {
  put("last.txt", "last");
  const before = JSON.stringify([...drive.items.values()].map((it) => [it.id, it.trashed, it.content.length]));
  space.removing = 1;
  expect(() => wb.syncNow(space.key)).toThrow(/No such space/);
  (wb as any).set(space.key, { last_run_ms: 0 });         // due: the alarm's next tick runs a round
  await wb.tick();
  expect(wb.rows().length).toBe(0);
  expect(JSON.stringify([...drive.items.values()].map((it) => [it.id, it.trashed, it.content.length]))).toBe(before);
});

test("the admin page's script still parses with the write-back block in it", () => {
  const html = renderAdminPage("https://example.invalid");
  const js = /<script>([\s\S]*)<\/script>/.exec(html)![1];
  expect(() => new Function(js)).not.toThrow();
  expect(js).toContain("function wbBlock(f)");
});
