/**
 * Every name this service gives to something outside SQLite, made and recognised in one place.
 *
 * The audits find leaked Archil users and disks by their names, and the routes accept keys by pattern. When the
 * maker and the recogniser were written separately they drifted apart: the audit's pattern for reader users
 * could never match one (a token id contains a dash). Here each name has one definition, `make` and `parse` are
 * built from it, and test/names.test.ts checks that every made name parses back.
 */

const HEX = (n: number) => crypto.randomUUID().replace(/-/g, "").slice(0, n);

/** A reader token's id: 12 characters of a UUID (so it contains one dash). */
export const tokenId = () => crypto.randomUUID().slice(0, 12);
export const TOKEN_ID = "[0-9a-f]{8}-[0-9a-f]{3}";
export const TOKEN_ID_RE = new RegExp(`^${TOKEN_ID}$`);

/** A connect session: 8 hex. The reader mints its own (and records it before asking, so a session whose answer is
 *  lost is still known to the machine that asked); the service mints one only for a client that sent none. */
export const sessionId = () => HEX(8);
export const SESSION_RE = /^[0-9a-f]{8}$/;
/** A machine's per-session keys: dsk_ (root's: status, release, and in step 3 reconnect) and dsv_ (the person's: status
 *  only). The service keeps only their sha256 (KEY_HASH_RE). */
export const SESSION_KEY_RE = /^ds[kv]_[A-Za-z0-9_-]{43}$/;
export const KEY_HASH_RE = /^[0-9a-f]{64}$/;

/** An Archil user made by connect(): `admin-<session>` or `r-<token id>-<session>`. */
export const nick = {
  make: (tokenId: string, session: string) => `${tokenId === "admin" ? "admin" : `r-${tokenId}`}-${session}`,
  parse(s: string): { tokenId: string; session: string } | null {
    const m = /^(?:(admin)|r-([0-9a-f]{8}-[0-9a-f]{3}))-([0-9a-f]{8})$/.exec(s);
    return m ? { tokenId: m[1] ?? m[2], session: m[3] } : null;
  },
};

/** A folder's key: slug (at most 32) + "-" + 6 hex of the Drive id's hash, + "-<as>" (tests, at most 12). */
export const FOLDER_KEY_RE = /^[a-z0-9][a-z0-9-]*$/;   // a slug cut at 32 may end in "-", so "--" occurs
export const FOLDER_KEY_MAX = 32 + 1 + 6 + 1 + 12;
/** For routes: a path segment that can be a folder key (folderKey.valid() is still checked). */
export const FOLDER_KEY_SEGMENT = `[a-z0-9-]{1,${FOLDER_KEY_MAX}}`;
export const folderKey = {
  make(title: string, idHash6: string, as = ""): string {
    const slug = title.toLowerCase().normalize("NFKD").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 32) || "folder";   // as before: existing keys stay what they were
    return `${slug}-${idHash6}${as ? `-${as}` : ""}`;
  },
  valid: (k: string) => k.length <= FOLDER_KEY_MAX && FOLDER_KEY_RE.test(k),
};

/** A shared space (a plain writable disk, no Drive): its name as the admin typed it, and its key, a folder key
 *  with a random 6-hex part instead of the Drive id's hash. */
export const spaceName = {
  clean: (s: string) => s.replace(/[\u0000-\u001f\u007f/\\]/g, " ").replace(/\s+/g, " ").trim().slice(0, 60),
};
export const spaceKey = { make: (name: string) => folderKey.make(name, HEX(6)) };

/** A folder's own Archil disk: `dsf-<instance>-<key cut to 42>-<6 hex>`, written to the row before the create.
 *  <instance> is minted once per Durable Object (instanceTag), so the orphan audit only ever claims disks this
 *  object made: a second instance on the same Archil key (wrangler dev, a staging deploy, a reset object) has
 *  another tag. The `dsf-` prefix keeps the older `ds-<key>` disks out of it too: those are known by their rows. */
export const diskName = {
  make: (key: string, instance: string) => `dsf-${instance}-${key.slice(0, 42)}-${HEX(6)}`,
  parse(s: string): { instance: string; keyPrefix: string } | null {
    const m = /^dsf-([0-9a-f]{6})-([a-z0-9-]{1,42})-([0-9a-f]{6})$/.exec(s);
    return m ? { instance: m[1], keyPrefix: m[2] } : null;
  },
};
export const instanceTag = () => HEX(6);
