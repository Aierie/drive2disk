/**
 * Write-back (beta): the planner (src/writeback-plan.ts), as cases and as a model.
 *
 * The model: a space's disk and a Drive folder change at random (people write, delete, rename, make folders, write a
 * file for a while; in Drive people edit, move, rename and trash our files, and add files of their own that the app
 * cannot see under drive.file). Each round lists both sides, plans, and applies the plan the way src/writeback.ts
 * does, with faults: an upload whose answer is lost (the file is in Drive, the row is not written) and a file that
 * changes while it goes up. Checked every round, then once everything is quiet:
 *   - nothing that is not ours is touched; nothing is made outside the destination; no folder is trashed;
 *   - no file is sent while it is still being written; no file still on the disk is trashed;
 *   - deletions over the guard wait for the admin;
 *   - once quiet, our files in Drive are exactly the space's files, path for path and byte for byte.
 *
 *   bun test test/writeback.test.ts
 *   WB_PLANNER=/path/to/a/copy.ts bun test test/writeback.test.ts     (run the model against a changed planner)
 *   WB_RUNS=2000 bun test test/writeback.test.ts                      (more runs)
 */
import { expect, test } from "bun:test";
import type { DiskListing, DriveItem, Plan, PlanInput, WbFile, WbLimits, WbOp } from "../src/writeback-plan";

const M = await import(process.env.WB_PLANNER ?? "../src/writeback-plan.ts") as typeof import("../src/writeback-plan");
const { planWriteback, pathTag, parentOf, baseOf, WB_LIMITS } = M;
type Planner = (i: PlanInput) => Plan;

const SPACE = "notes-a1b2c3", ROOT = "root0000000001";
const L: WbLimits = { ...WB_LIMITS, maxFileBytes: 1000, maxRoundBytes: 5000, maxRoundUploads: 6, massDeleteMin: 4, massDeleteFraction: 0.5 };
const md5 = (s: string) => { let h = 2166136261; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); } return (h >>> 0).toString(16).padStart(8, "0"); };

// ------------------------------------------------------------------ cases

const T0 = 1_800_000_000_000;
const item = (id: string, path: string, parent: string, o: Partial<DriveItem> = {}): DriveItem =>
  ({ id, name: baseOf(path), parents: [parent], folder: false, mime: "application/octet-stream", md5: md5(path), size: 10, props: { d2dSpace: SPACE, d2dPath: pathTag(path) }, ...o });
const base = (o: Partial<PlanInput> = {}): PlanInput => ({ space: SPACE, rootId: ROOT, disk: { now: T0, files: [], dirs: [], other: [] }, drive: [], files: [], dirs: { "": ROOT }, limits: L, allowDeletes: false, ...o });
const kinds = (p: Plan) => p.ops.map((o) => `${o.op} ${"path" in o ? o.path : ""}`.trim());
const old = T0 - 3600_000;

test("a new file: its folders first, in depth order, then the upload", () => {
  const p = planWriteback(base({ disk: { now: T0, files: [{ path: "a/b/c.txt", size: 5, mtimeMs: old }], dirs: ["a", "a/b", "empty"], other: [] } }));
  expect(kinds(p)).toEqual(["mkdir a", "mkdir empty", "mkdir a/b", "upload a/b/c.txt"]);
  expect((p.ops[3] as any).id).toBeNull();
});

test("nothing changed: nothing to do", () => {
  const f: WbFile = { path: "x.txt", id: "f1", size: 10, mtimeMs: old, md5: md5("x.txt") };
  const p = planWriteback(base({ disk: { now: T0, files: [{ path: "x.txt", size: 10, mtimeMs: old }], dirs: [], other: [] }, drive: [item("f1", "x.txt", ROOT)], files: [f] }));
  expect(p.ops).toEqual([]);
});

test("changed on the disk: a new revision of the same Drive file; still being written: wait", () => {
  const f: WbFile = { path: "x.txt", id: "f1", size: 10, mtimeMs: old, md5: md5("x.txt") };
  const changed = planWriteback(base({ disk: { now: T0, files: [{ path: "x.txt", size: 11, mtimeMs: T0 - 120_000 }], dirs: [], other: [] }, drive: [item("f1", "x.txt", ROOT)], files: [f] }));
  expect(changed.ops).toEqual([{ op: "upload", path: "x.txt", size: 11, mtimeMs: T0 - 120_000, id: "f1", conflict: false }]);
  const busy = planWriteback(base({ disk: { now: T0, files: [{ path: "x.txt", size: 11, mtimeMs: T0 - 5_000 }], dirs: [], other: [] }, drive: [item("f1", "x.txt", ROOT)], files: [f] }));
  expect(busy.ops).toEqual([]);
  expect(busy.waiting).toEqual(["x.txt"]);
  // A clock a little ahead on the writer's side is still "being written".
  const ahead = planWriteback(base({ disk: { now: T0, files: [{ path: "x.txt", size: 11, mtimeMs: T0 + 3_000 }], dirs: [], other: [] }, drive: [item("f1", "x.txt", ROOT)], files: [f] }));
  expect(ahead.waiting).toEqual(["x.txt"]);
});

test("edited in Drive: overwritten from the space and counted; trashed or deleted in Drive: sent again as a new file", () => {
  const f: WbFile = { path: "x.txt", id: "f1", size: 10, mtimeMs: old, md5: "aaaa" };
  const ed = planWriteback(base({ disk: { now: T0, files: [{ path: "x.txt", size: 10, mtimeMs: old }], dirs: [], other: [] }, drive: [item("f1", "x.txt", ROOT, { md5: "bbbb" })], files: [f] }));
  expect(ed.ops).toEqual([{ op: "upload", path: "x.txt", size: 10, mtimeMs: old, id: "f1", conflict: true }]);
  expect(ed.conflicts).toBe(1);
  const gone = planWriteback(base({ disk: { now: T0, files: [{ path: "x.txt", size: 10, mtimeMs: old }], dirs: [], other: [] }, drive: [], files: [f] }));
  expect(gone.ops).toEqual([{ op: "upload", path: "x.txt", size: 10, mtimeMs: old, id: null, conflict: false }]);
});

test("moved or renamed in Drive: put back", () => {
  const f: WbFile = { path: "d/x.txt", id: "f1", size: 10, mtimeMs: old, md5: md5("d/x.txt") };
  const p = planWriteback(base({ disk: { now: T0, files: [{ path: "d/x.txt", size: 10, mtimeMs: old }], dirs: ["d"], other: [] },
    drive: [item("D", "d", ROOT, { folder: true, mime: "application/vnd.google-apps.folder" }), item("f1", "renamed.txt", ROOT, { md5: md5("d/x.txt") })], files: [f], dirs: { "": ROOT, d: "D" } }));
  expect(p.ops).toEqual([{ op: "move", id: "f1", path: "d/x.txt", folder: false }]);
});

test("deleted from the space: to Drive's trash; many at once: held until the admin allows them", () => {
  const files: WbFile[] = ["a", "b", "c", "d", "e", "f"].map((n, i) => ({ path: n, id: `f${i}`, size: 10, mtimeMs: old, md5: md5(n) }));
  const drive = files.map((f) => item(f.id, f.path, ROOT));
  const keep = files.slice(0, 5).map((f) => ({ path: f.path, size: 10, mtimeMs: old }));
  const one = planWriteback(base({ disk: { now: T0, files: keep, dirs: [], other: [] }, drive, files }));
  expect(one.ops).toEqual([{ op: "trash", id: "f5", path: "f" }]);
  const most = planWriteback(base({ disk: { now: T0, files: keep.slice(0, 1), dirs: [], other: [] }, drive, files }));
  expect(most.ops).toEqual([]);
  expect(most.held).toBe(5);
  expect(planWriteback(base({ disk: { now: T0, files: keep.slice(0, 1), dirs: [], other: [] }, drive, files, allowDeletes: true })).ops.length).toBe(5);
  // An empty listing is held even for one file: it looks like a disk that is not there.
  const emptied = planWriteback(base({ disk: { now: T0, files: [], dirs: [], other: [] }, drive: drive.slice(0, 1), files: files.slice(0, 1) }));
  expect(emptied.ops).toEqual([]);
  expect(emptied.held).toBe(1);
});

test("refused: too large, links and other non-files, a copy that became a Google Docs file; ignored: lock and swap files", () => {
  const f: WbFile = { path: "doc.docx", id: "g1", size: 10, mtimeMs: old, md5: null };
  const p = planWriteback(base({
    disk: { now: T0, files: [{ path: "big.bin", size: 5000, mtimeMs: old }, { path: "doc.docx", size: 12, mtimeMs: old }, { path: "~$doc.docx", size: 1, mtimeMs: old }, { path: ".x.swp", size: 1, mtimeMs: old }],
      dirs: [], other: [{ path: "link", why: "a symbolic link (links are not copied)" }] },
    drive: [item("g1", "doc.docx", ROOT, { mime: "application/vnd.google-apps.document", md5: null })], files: [f] }));
  expect(p.ops).toEqual([]);
  expect(p.refused.map((r) => r.path).sort()).toEqual(["big.bin", "doc.docx", "link"]);
});

test("never touches what is not ours: another space's files, untagged files, the destination itself", () => {
  const theirs = item("o1", "x.txt", ROOT, { props: { d2dSpace: "other-ffffff", d2dPath: pathTag("x.txt") } });
  const untagged = item("o2", "y.txt", ROOT, { props: {} });
  const root = item(ROOT, "dest", "myroot", { folder: true, props: { d2dSpace: SPACE, d2dRoot: "1" } });
  const p = planWriteback(base({ disk: { now: T0, files: [], dirs: [], other: [] }, drive: [theirs, untagged, root] }));
  expect(p.ops).toEqual([]);
  for (const o of planWriteback(base({ disk: { now: T0, files: [{ path: "x.txt", size: 3, mtimeMs: old }], dirs: [], other: [] }, drive: [theirs, untagged, root] })).ops)
    expect("id" in o ? o.id : null).not.toBeOneOf(["o1", "o2", ROOT]);
});

test("an upload whose answer was lost: its file is taken back by its path tag, never duplicated; a folder too", () => {
  const p = planWriteback(base({ disk: { now: T0, files: [{ path: "d/x.txt", size: 10, mtimeMs: old }], dirs: ["d"], other: [] },
    drive: [item("D", "d", ROOT, { folder: true, mime: "application/vnd.google-apps.folder" }), item("f9", "d/x.txt", "D", { props: { d2dSpace: SPACE, d2dPath: pathTag("d/x.txt"), d2dSize: "10", d2dMtime: String(old) } })] }));
  expect(kinds(p)).toEqual(["adopt d", "adopt d/x.txt", "upload d/x.txt"]);
  expect((p.ops[2] as any).id).toBe("f9");                         // its bytes are sent again, into the same file
  // Lost, and then the file was deleted from the space: ours, unclaimed, so trashed.
  const q = planWriteback(base({ disk: { now: T0, files: [{ path: "y", size: 1, mtimeMs: old }], dirs: [], other: [] }, drive: [item("f9", "gone.txt", ROOT, { props: { d2dSpace: SPACE, d2dPath: pathTag("gone.txt") } })] }));
  expect(q.ops.filter((o) => o.op === "trash").map((o: any) => o.id)).toEqual(["f9"]);
});

test("a folder trashed in Drive: made again, and its files sent again", () => {
  const f: WbFile = { path: "d/x.txt", id: "f1", size: 10, mtimeMs: old, md5: md5("d/x.txt") };
  const p = planWriteback(base({ disk: { now: T0, files: [{ path: "d/x.txt", size: 10, mtimeMs: old }], dirs: ["d"], other: [] }, drive: [], files: [f], dirs: { "": ROOT, d: "D" } }));
  expect(kinds(p)).toEqual(["mkdir d", "upload d/x.txt"]);
});

test("the round's budget: the rest waits for the next round, at least one goes", () => {
  const files = Array.from({ length: 8 }, (_, i) => ({ path: `f${i}`, size: 900, mtimeMs: old }));
  const p = planWriteback(base({ disk: { now: T0, files, dirs: [], other: [] } }));
  expect(p.ops.length).toBe(5);
  expect(p.deferred).toBe(3);
});

// ------------------------------------------------------------------ the model

interface DItem { id: string; name: string; parents: string[]; folder: boolean; content: string | null; props: Record<string, string>; trashed: boolean; ours: boolean }
interface World {
  now: number; disk: Map<string, { content: string; mtime: number }>; emptyDirs: Set<string>;
  drive: Map<string, DItem>; files: Map<string, WbFile>; dirs: Map<string, string>; seq: number;
  humanSnap: Map<string, string>; violations: string[]; trace: string[];
}

/** How often each thing happened, over all runs of the model (printed, so a model that stopped exercising a path shows). */
const COVER: Record<string, number> = {};
const cover = (k: string, n = 1) => { COVER[k] = (COVER[k] ?? 0) + n; };

function rng(seed: number) { let s = seed >>> 0 || 1; return () => { s ^= s << 13; s >>>= 0; s ^= s >>> 17; s ^= s << 5; s >>>= 0; return s / 2 ** 32; }; }

function newWorld(): World {
  const w: World = { now: T0, disk: new Map(), emptyDirs: new Set(), drive: new Map(), files: new Map(), dirs: new Map([["", ROOT]]), seq: 0, humanSnap: new Map(), violations: [], trace: [] };
  w.drive.set(ROOT, { id: ROOT, name: "dest", parents: ["myroot"], folder: true, content: null, props: { d2dSpace: SPACE, d2dRoot: "1" }, trashed: false, ours: true });
  return w;
}
const snap = (d: DItem) => JSON.stringify([d.name, d.parents, d.content, d.trashed, d.props]);
function trashedDeep(w: World, d: DItem): boolean {
  for (let x: DItem | undefined = d, n = 0; x && n < 50; x = w.drive.get(x.parents[0]), n++) if (x.trashed) return true;
  return false;
}
function underRoot(w: World, d: DItem): boolean {
  for (let x: DItem | undefined = d, n = 0; x && n < 50; x = w.drive.get(x.parents[0]), n++) if (x.id === ROOT) return true;
  return false;
}
function listing(w: World): DiskListing {
  const dirs = new Set(w.emptyDirs);
  for (const p of w.disk.keys()) for (let d = parentOf(p); d; d = parentOf(d)) dirs.add(d);
  return { now: w.now, files: [...w.disk].map(([path, f]) => ({ path, size: f.content.length, mtimeMs: f.mtime })), dirs: [...dirs], other: [] };
}
function driveListing(w: World): DriveItem[] {
  // drive.file: only what the app made; the files.list query asks for this space's tag, not trashed.
  return [...w.drive.values()].filter((d) => d.ours && d.props.d2dSpace === SPACE && !trashedDeep(w, d)).map((d) => ({
    id: d.id, name: d.name, parents: d.parents, folder: d.folder, mime: d.folder ? "application/vnd.google-apps.folder" : "application/octet-stream",
    md5: d.folder ? null : md5(d.content ?? ""), size: d.folder ? null : (d.content ?? "").length, props: d.props }));
}

const NAMES = ["a.txt", "b.md", "c.bin", "notes", "d"];
function randPath(r: () => number): string {
  const depth = Math.floor(r() * 3);
  const segs = Array.from({ length: depth }, () => ["x", "y", "z"][Math.floor(r() * 3)]);
  return [...segs, NAMES[Math.floor(r() * NAMES.length)]].join("/");
}

/** People change the disk and Drive. */
function people(w: World, r: () => number) {
  const n = 1 + Math.floor(r() * 3);
  for (let i = 0; i < n; i++) {
    const k = r(), paths = [...w.disk.keys()];
    if (k < 0.3) {                                                    // write a file (new or changed); a path that is a directory is left alone
      const p = randPath(r);
      if ([...w.disk.keys()].some((q) => q.startsWith(p + "/")) || [...w.disk.keys()].some((q) => p.startsWith(q + "/")) || w.emptyDirs.has(p)) continue;
      w.disk.set(p, { content: `v${w.seq++}-${"#".repeat(Math.floor(r() * 30))}`, mtime: w.now - Math.floor(r() * 3 * L.quietMs) });
      w.trace.push(`disk write ${p}`);
    } else if (k < 0.42 && paths.length) {                           // delete one
      const p = paths[Math.floor(r() * paths.length)]; w.disk.delete(p); w.trace.push(`disk rm ${p}`);
    } else if (k < 0.5 && paths.length > 3) {                         // delete most (a person clearing out, or a lost disk)
      for (const p of paths.slice(1)) w.disk.delete(p); w.trace.push("disk rm most");
    } else if (k < 0.6 && paths.length) {                             // rename (mv keeps the mtime)
      const p = paths[Math.floor(r() * paths.length)], q = randPath(r);
      if (w.disk.has(q) || [...w.disk.keys()].some((x) => x.startsWith(q + "/") || q.startsWith(x + "/")) || w.emptyDirs.has(q)) continue;
      w.disk.set(q, w.disk.get(p)!); w.disk.delete(p); w.trace.push(`disk mv ${p} ${q}`);
    } else if (k < 0.65) {                                            // an empty directory
      const d = ["x", "y", "e"][Math.floor(r() * 3)];
      if (!w.disk.has(d)) { w.emptyDirs.add(d); w.trace.push(`disk mkdir ${d}`); }
    } else if (k < 0.72 && paths.length) {                            // a file being written now
      const p = paths[Math.floor(r() * paths.length)]; w.disk.set(p, { content: w.disk.get(p)!.content + "+", mtime: w.now - Math.floor(r() * 5000) }); w.trace.push(`disk busy ${p}`);
    } else {
      const ours = [...w.drive.values()].filter((d) => d.ours && d.id !== ROOT && !trashedDeep(w, d));
      const d = ours[Math.floor(r() * ours.length)];
      const kk = r();
      if (kk < 0.25 || !d) {                                          // someone adds their own file in Drive (invisible to the app)
        const id = `h${w.seq++}`, parent = r() < 0.5 ? ROOT : [...w.dirs.values()][Math.floor(r() * w.dirs.size)];
        const it: DItem = { id, name: NAMES[Math.floor(r() * NAMES.length)], parents: [parent], folder: false, content: "human", props: {}, trashed: false, ours: false };
        w.drive.set(id, it); w.humanSnap.set(id, snap(it)); w.trace.push(`drive human add ${id}`);
      } else if (kk < 0.5 && !d.folder) { d.content = (d.content ?? "") + "-edited-in-drive"; w.trace.push(`drive edit ${d.id}`); }
      else if (kk < 0.65) { d.trashed = true; w.trace.push(`drive trash ${d.id}`); }
      else if (kk < 0.8) { d.name = d.name + " (renamed)"; w.trace.push(`drive rename ${d.id}`); }
      else { d.parents = [ROOT]; w.trace.push(`drive move ${d.id} to root`); }
    }
  }
}

/** One round, applied as src/writeback.ts applies it (folders, adopts, moves, forgets in order; uploads before trashes). */
function round(w: World, plan: Planner, r: () => number, allowDeletes: boolean, faults: boolean): number {
  const disk = listing(w);
  const before = new Map([...w.drive].map(([id, d]) => [id, snap(d)]));
  const p = plan({ space: SPACE, rootId: ROOT, disk, drive: driveListing(w), files: [...w.files.values()], dirs: Object.fromEntries(w.dirs), limits: L, allowDeletes });
  const onDisk = new Map(disk.files.map((f) => [f.path, f]));
  const v = (s: string) => w.violations.push(s);
  const trashes = p.ops.filter((o) => o.op === "trash").length;
  if (!allowDeletes && trashes >= L.massDeleteMin && trashes > L.massDeleteFraction * w.files.size) v(`round trashed ${trashes} of ${w.files.size} without the admin`);
  if (p.held) cover("held deletions");
  if (p.waiting.length) cover("waiting (being written)");
  if (p.deferred) cover("deferred (budget)");
  for (const o of p.ops) cover(o.op === "upload" ? (o.conflict ? "upload over a Drive edit" : o.id ? "upload update" : "upload new") : o.op === "adopt" ? `adopt ${o.folder ? "folder" : "file"}` : o.op);
  const ordered = [...p.ops.filter((o) => o.op !== "trash"), ...p.ops.filter((o) => o.op === "trash")];
  let changed = 0;
  for (const op of ordered) {
    if (op.op === "adopt") {
      if (op.folder) w.dirs.set(op.path, op.id);
      else w.files.set(op.path, { path: op.path, id: op.id, size: op.size ?? -1, mtimeMs: op.mtimeMs ?? -1, md5: op.md5 ?? null });
    } else if (op.op === "mkdir") {
      const parent = w.dirs.get(parentOf(op.path)); if (!parent) continue;
      const id = `F${w.seq++}`;
      w.drive.set(id, { id, name: baseOf(op.path), parents: [parent], folder: true, content: null, props: { d2dSpace: SPACE, d2dPath: pathTag(op.path) }, trashed: false, ours: true });
      changed++;
      if (faults && r() < 0.08) { cover("fault: folder answer lost"); continue; }            // made in Drive, no row
      w.dirs.set(op.path, id);
    } else if (op.op === "move") {
      const d = w.drive.get(op.id), parent = w.dirs.get(parentOf(op.path));
      if (!d || !parent) continue;
      if (!d.ours) v(`moved an item that is not ours: ${op.id}`);
      d.parents = [parent]; d.name = baseOf(op.path); changed++;
    } else if (op.op === "forget") w.files.delete(op.path);
    else if (op.op === "upload") {
      const f = onDisk.get(op.path)!;
      if (!f) { v(`uploaded ${op.path}, which the listing did not have`); continue; }
      if (disk.now - f.mtimeMs < L.quietMs && f.mtimeMs - disk.now < 600_000) v(`uploaded ${op.path} while it was being written`);
      const now = w.disk.get(op.path);
      if (!now || now.content.length !== op.size || now.mtime !== op.mtimeMs) continue;     // the uploader's stat: changed since the listing
      const props = { d2dSpace: SPACE, d2dPath: pathTag(op.path), d2dSize: String(op.size), d2dMtime: String(op.mtimeMs) };
      let id = op.id;
      if (!id && !w.dirs.get(parentOf(op.path))) continue;                                   // as Writeback.upload: no folder, no file
      const torn = faults && r() < 0.05;
      if (torn) cover("fault: torn upload");
      const content = torn ? now.content.slice(0, 3) + "<torn>" : now.content;
      if (id) { const d = w.drive.get(id); if (!d || !d.ours) { v(`updated ${id}, not ours or gone`); continue; } d.content = content; d.props = props; }
      else { id = `f${w.seq++}`; w.drive.set(id, { id, name: baseOf(op.path), parents: [w.dirs.get(parentOf(op.path))!], folder: false, content, props, trashed: false, ours: true }); }
      changed++;
      if (faults && r() < 0.08) { cover("fault: answer lost"); continue; }                   // the answer was lost: no row
      w.files.set(op.path, { path: op.path, id, size: torn ? -1 : op.size, mtimeMs: torn ? -1 : op.mtimeMs, md5: md5(content) });
    } else if (op.op === "trash") {
      const d = w.drive.get(op.id);
      if (!d) continue;
      if (!d.ours) v(`trashed an item that is not ours: ${op.id}`);
      if (d.folder) v(`trashed a folder: ${op.id}`);
      const path = [...w.files.values()].find((f) => f.id === op.id)?.path;
      if (path && onDisk.has(path)) v(`trashed ${path}, which is still on the disk`);
      d.trashed = true; changed++;
      if (path) w.files.delete(path);
    }
  }
  for (const [id, d] of w.drive) {
    if (!d.ours && w.humanSnap.get(id) !== snap(d)) v(`a file people added in Drive was changed: ${id}`);
    if (d.ours && d.id !== ROOT && !before.has(id) && !underRoot(w, d)) v(`made ${id} outside the destination`);
  }
  if (snap(w.drive.get(ROOT)!) !== before.get(ROOT)) v("the destination itself was changed");
  return changed;
}

/** Quiet: nobody changes anything, time passes; a few rounds (the admin allows held deletions) bring Drive to the disk. */
function quiesce(w: World, plan: Planner, r: () => number) {
  w.now += L.quietMs + 1;
  for (let i = 0; i < 8; i++) if (!round(w, plan, r, true, false)) break;
  const want = new Map([...w.disk].map(([p, f]) => [p, f.content]));
  const got = new Map<string, string>();
  for (const d of w.drive.values()) {
    if (!d.ours || d.folder || trashedDeep(w, d)) continue;
    const segs: string[] = [];
    let x: DItem | undefined = d, ok = false;
    for (let n = 0; x && n < 50; n++) { if (x.id === ROOT) { ok = true; break; } segs.unshift(x.name); x = w.drive.get(x.parents[0]); }
    const p = ok ? segs.join("/") : `(outside) ${d.id}`;
    if (got.has(p)) w.violations.push(`two files of ours at ${p}`);
    got.set(p, d.content ?? "");
  }
  for (const [p, c] of want) if (got.get(p) !== c) w.violations.push(`after quiet, ${p}: Drive has ${JSON.stringify(got.get(p))}, the space ${JSON.stringify(c)}`);
  for (const p of got.keys()) if (!want.has(p)) w.violations.push(`after quiet, Drive still has ${p}, which the space does not`);
}

function runModel(plan: Planner, runs: number, seed0 = 1): { failed: number; first?: { seed: number; violations: string[]; trace: string[] } } {
  let failed = 0, first: { seed: number; violations: string[]; trace: string[] } | undefined;
  for (let s = 0; s < runs; s++) {
    const r = rng(seed0 + s * 7919), w = newWorld();
    for (let step = 0; step < 14; step++) {
      people(w, r);
      round(w, plan, r, r() < 0.15, true);
      w.now += Math.floor(r() * 2 * L.quietMs);
    }
    quiesce(w, plan, r);
    if (w.violations.length) { failed++; first ??= { seed: seed0 + s * 7919, violations: w.violations.slice(0, 5), trace: w.trace.slice(-30) }; }
  }
  return { failed, first };
}

const RUNS = Number(process.env.WB_RUNS ?? 500);

test(`model: ${RUNS} random runs keep every rule, and end with Drive equal to the space`, () => {
  for (const k of Object.keys(COVER)) delete COVER[k];
  const res = runModel(planWriteback, RUNS);
  if (res.first) console.log(JSON.stringify(res.first, null, 1));
  console.log("model coverage:", JSON.stringify(COVER));
  expect(res.failed).toBe(0);
});

test("the model catches a planner that leaves edits made in Drive in place (a mutant)", () => {
  const mutant: Planner = (i) => { const p = planWriteback(i); return { ...p, ops: p.ops.filter((o: WbOp) => !(o.op === "upload" && o.conflict)) }; };
  expect(runModel(mutant, 200).failed).toBeGreaterThan(0);
});

test("the model catches a planner that ignores the deletion guard (a mutant)", () => {
  const mutant: Planner = (i) => planWriteback({ ...i, allowDeletes: true });
  expect(runModel(mutant, 200).failed).toBeGreaterThan(0);
});
