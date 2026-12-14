/**
 * Write-back (beta): the planner. Pure, no imports, no I/O, so the model test (test/writeback.test.ts) can run it,
 * and a copy of it with a planted bug, against a fake disk and a fake Drive.
 *
 * One space, one Drive folder (the destination, fixed when write-back was turned on). One way: the space is the
 * truth and the Drive folder is its copy. Given what is on the space's disk now, what Drive holds of ours, and what
 * we last sent (the manifest), the planner says what to do this round:
 *   mkdir   a folder for a directory of the space that has none in Drive yet;
 *   move    put one of our items back where the space says it is (someone moved or renamed it in Drive);
 *   upload  a file that is new, or changed on the disk, or whose Drive copy was edited or removed in Drive;
 *   trash   one of our files whose path is gone from the space (Drive's trash keeps it 30 days), or one of ours that no
 *           row claims (an upload whose answer was lost, for a file deleted since);
 *   forget  a manifest row whose file is gone from both sides.
 * and what it will not do: files still being written (waiting), files it refuses (with the reason), uploads over this
 * round's budget (deferred), and deletions it holds back (a listing that lost most of the space looks like an
 * unmounted disk, not like a person deleting files).
 *
 * What the planner never does: touch an item that is not ours (with drive.file Google does not even show those),
 * delete a folder (it may hold files people added in Drive, which we cannot see), or write outside the destination.
 */

export interface WbLimits {
  /** A file whose mtime is younger than this (by the VM's clock at the listing) is still being written: wait. */
  quietMs: number;
  /** Larger files are refused: one exec has about 4 minutes to send them. */
  maxFileBytes: number;
  /** Uploads past this many bytes or files in one round wait for the next round. */
  maxRoundBytes: number;
  maxRoundUploads: number;
  /** Deletions are held when at least this many, and more than this fraction of the files we sent, would go at once. */
  massDeleteMin: number;
  massDeleteFraction: number;
}

export const WB_LIMITS: WbLimits = {
  quietMs: 60_000,
  maxFileBytes: 2 * 1024 ** 3,
  maxRoundBytes: 4 * 1024 ** 3,
  maxRoundUploads: 400,
  massDeleteMin: 10,
  massDeleteFraction: 0.25,
};

/** What the lister saw on the space's disk. Paths are relative, "/"-separated, never "" (the root). */
export interface DiskListing {
  /** The VM's clock when it listed (ms). The quiet window is measured against this, not the Durable Object's clock. */
  now: number;
  files: { path: string; size: number; mtimeMs: number }[];
  dirs: string[];
  /** Entries that are not regular files or directories (links, sockets, devices), or names that are not UTF-8. */
  other: { path: string; why: string }[];
}

/** One item Drive lists as ours for this space (files.list on the appProperty d2dSpace, not trashed). */
export interface DriveItem {
  id: string;
  name: string;
  parents: string[];
  folder: boolean;
  mime: string;
  md5: string | null;
  size: number | null;
  /** Our appProperties: d2dSpace, d2dPath (pathTag of the space path), d2dSize, d2dMtime. */
  props: Record<string, string>;
}

/** What we last sent for one file. md5 is the md5Checksum Drive reported after our upload. */
export interface WbFile { path: string; id: string; size: number; mtimeMs: number; md5: string | null }

export interface PlanInput {
  space: string;
  rootId: string;
  disk: DiskListing;
  drive: DriveItem[];
  files: WbFile[];
  /** Folder of each space directory we made: path -> Drive ID. "" is the destination itself. */
  dirs: Record<string, string>;
  limits: WbLimits;
  /** The admin allowed the held deletions for one round. */
  allowDeletes: boolean;
}

export type WbOp =
  | { op: "mkdir"; path: string }
  | { op: "move"; id: string; path: string; folder: boolean }
  | { op: "upload"; path: string; size: number; mtimeMs: number; id: string | null; conflict: boolean }
  | { op: "trash"; id: string; path: string }
  | { op: "forget"; path: string }
  | { op: "adopt"; path: string; id: string; folder: boolean; size?: number; mtimeMs?: number; md5?: string | null };

export interface Plan {
  ops: WbOp[];
  refused: { path: string; why: string }[];
  waiting: string[];
  deferred: number;
  /** Deletions held back this round (0: none). */
  held: number;
  /** Folders Drive lists as ours that no row and no directory of the space claims (left in place: folders are never
   *  deleted). Unclaimed files are trashed instead (see below). */
  unmanaged: number;
  conflicts: number;
}

/** The tag a space path gets in Drive (appProperty d2dPath): FNV-1a 64, 16 hex digits. It fits the 124-byte
 *  appProperty limit whatever the path's length, and lets a lost upload's file be found again by its path. */
export function pathTag(path: string): string {
  let h = 0xcbf29ce484222325n;
  for (const b of new TextEncoder().encode(path)) { h ^= BigInt(b); h = (h * 0x100000001b3n) & 0xffffffffffffffffn; }
  return h.toString(16).padStart(16, "0");
}

export const parentOf = (p: string) => (p.includes("/") ? p.slice(0, p.lastIndexOf("/")) : "");
export const baseOf = (p: string) => p.slice(p.lastIndexOf("/") + 1);
const depth = (p: string) => (p ? p.split("/").length : 0);
/** Files nobody wants copied: lock files, editors' swap files, partial downloads. Skipped without a word. */
export function ignored(path: string): boolean {
  const b = baseOf(path);
  return path === ".archil" || path.startsWith(".archil/") || /^~\$/.test(b) || /^\.~lock\..*#$/.test(b) || /^\..*\.sw[px]$/.test(b)
    || /\.(partial|part|crdownload)$/.test(b) || b === ".DS_Store";
}

export function planWriteback(inp: PlanInput): Plan {
  const L = inp.limits, now = inp.disk.now;
  const ours = inp.drive.filter((d) => d.props.d2dSpace === inp.space && d.id !== inp.rootId);
  const byId = new Map(ours.map((d) => [d.id, d]));
  const ops: WbOp[] = [];
  const plan: Plan = { ops, refused: [], waiting: [], deferred: 0, held: 0, unmanaged: 0, conflicts: 0 };

  // ---- folders. A folder of ours that Drive no longer lists (trashed or deleted there) is made again when the space
  // still has the directory. Folders are never deleted.
  const dirs = new Map<string, string>([["", inp.rootId]]);
  for (const [p, id] of Object.entries(inp.dirs)) if (p && byId.get(id)?.folder) dirs.set(p, id);
  const diskDirs = new Set<string>();
  const files = inp.disk.files.filter((f) => !ignored(f.path));
  for (const d of inp.disk.dirs) if (!ignored(d)) diskDirs.add(d);
  for (const f of files) for (let p = parentOf(f.path); p; p = parentOf(p)) diskDirs.add(p);
  const claimed = new Set<string>([...dirs.values()]);
  const adoptable = (folder: boolean) => {
    const m = new Map<string, DriveItem>();
    for (const d of ours) if (d.folder === folder && !claimed.has(d.id) && d.props.d2dPath && !m.has(d.props.d2dPath)) m.set(d.props.d2dPath, d);
    return m;
  };
  const folderTags = adoptable(true);
  const sortedDirs = [...diskDirs].sort((a, b) => depth(a) - depth(b) || (a < b ? -1 : 1));
  for (const p of sortedDirs) {
    if (dirs.has(p)) continue;
    const a = folderTags.get(pathTag(p));
    if (a) { dirs.set(p, a.id); claimed.add(a.id); folderTags.delete(pathTag(p)); ops.push({ op: "adopt", path: p, id: a.id, folder: true }); }
    else ops.push({ op: "mkdir", path: p });
  }
  // A folder of ours that someone moved or renamed in Drive goes back (its parent is made first, above).
  for (const p of sortedDirs) {
    const id = dirs.get(p), d = id ? byId.get(id) : undefined;
    if (!d) continue;
    const parent = dirs.get(parentOf(p));
    if (d.name !== baseOf(p) || (parent !== undefined && d.parents[0] !== parent)) ops.push({ op: "move", id: d.id, path: p, folder: true });
  }

  // ---- files.
  const manifest = new Map(inp.files.map((f) => [f.path, f]));
  for (const f of inp.files) claimed.add(f.id);
  const fileTags = adoptable(false);
  for (const o of inp.disk.other) plan.refused.push({ path: o.path, why: o.why });
  const uploads: Extract<WbOp, { op: "upload" }>[] = [];
  const moves: WbOp[] = [];
  const onDisk = new Set<string>();
  for (const f of files) {
    onDisk.add(f.path);
    if (f.size > L.maxFileBytes) { plan.refused.push({ path: f.path, why: `larger than the beta's limit of ${Math.round(L.maxFileBytes / 1024 ** 2)} MiB` }); continue; }
    let m = manifest.get(f.path);
    if (!m) {
      // An upload whose answer was lost left its file in Drive, tagged with this path: take it back instead of a duplicate.
      // Its bytes are not trusted (the file may have changed while it went up, and the result that would have said so
      // was lost): it is sent again, as a new revision of the same Drive file.
      const a = fileTags.get(pathTag(f.path));
      if (a) {
        fileTags.delete(pathTag(f.path)); claimed.add(a.id);
        m = { path: f.path, id: a.id, size: -1, mtimeMs: -1, md5: a.md5 };
        ops.push({ op: "adopt", path: f.path, id: a.id, folder: false, size: m.size, mtimeMs: m.mtimeMs, md5: m.md5 });
      }
    }
    const d = m ? byId.get(m.id) : undefined;
    if (d && d.mime.startsWith("application/vnd.google-apps.")) { plan.refused.push({ path: f.path, why: "its Drive copy became a Google Docs file; bytes cannot be written over it" }); continue; }
    const same = !!m && !!d && m.size === f.size && m.mtimeMs === f.mtimeMs;
    const editedInDrive = !!m && !!d && (d.md5 ?? null) !== (m.md5 ?? null);
    if (same && !editedInDrive) {
      const parent = dirs.get(parentOf(f.path));
      if (d!.name !== baseOf(f.path) || (parent !== undefined && d!.parents[0] !== parent)) moves.push({ op: "move", id: d!.id, path: f.path, folder: false });
      continue;
    }
    const age = now - f.mtimeMs;
    if (age < L.quietMs && -age < 10 * 60_000) { plan.waiting.push(f.path); continue; }
    if (d) {
      const parent = dirs.get(parentOf(f.path));
      if (d.name !== baseOf(f.path) || (parent !== undefined && d.parents[0] !== parent)) moves.push({ op: "move", id: d.id, path: f.path, folder: false });
    }
    uploads.push({ op: "upload", path: f.path, size: f.size, mtimeMs: f.mtimeMs, id: d ? d.id : null, conflict: editedInDrive });
  }
  ops.push(...moves);

  // Budget: in path order, at least one upload per round.
  uploads.sort((a, b) => (a.path < b.path ? -1 : 1));
  let bytes = 0, n = 0;
  for (const u of uploads) {
    if (n > 0 && (n >= L.maxRoundUploads || bytes + u.size > L.maxRoundBytes)) { plan.deferred++; continue; }
    bytes += u.size; n++;
    if (u.conflict) plan.conflicts++;
    ops.push(u);
  }

  // ---- deletions: our files whose path the space no longer has.
  const trash: WbOp[] = [];
  for (const m of inp.files) {
    if (onDisk.has(m.path)) continue;
    if (byId.has(m.id)) trash.push({ op: "trash", id: m.id, path: m.path });
    else ops.push({ op: "forget", path: m.path });
  }
  // A file of ours for this space that no row and no path on the disk claims: an upload whose answer was lost, for a
  // file deleted since. It is ours (the tag), so it goes the way a deletion goes. Folders never do.
  for (const d of ours) if (!d.folder && !claimed.has(d.id)) trash.push({ op: "trash", id: d.id, path: `(unrecorded upload ${d.props.d2dPath ?? d.id})` });
  const tooMany = trash.length >= L.massDeleteMin && trash.length > L.massDeleteFraction * inp.files.length;
  const emptied = trash.length > 0 && files.length === 0;
  if (!inp.allowDeletes && (tooMany || emptied)) plan.held = trash.length;
  else ops.push(...trash);

  for (const d of ours) if (d.folder && !claimed.has(d.id)) plan.unmanaged++;
  return plan;
}
