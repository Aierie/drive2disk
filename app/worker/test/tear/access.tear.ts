/**
 * Model test: the access layer (src/access.ts) with the real Folders (src/folders.ts) and the real reconcile
 * runner (src/reconcile.ts), over SQLite and a fake Archil. Readers and the admin connect while the admin revokes
 * tokens, removes and re-adds folders, replaces the admin token or disconnects, alarms run, and Archil sometimes
 * does the work and then answers 500, or fails a delete. One shared space (a writable disk, src/folders.ts addSpace):
 * r1 may write to it, r2 may only read it; the admin deletes and re-creates it.
 *
 * The question: once everything is quiet, does Archil hold exactly what the rows justify, and was nothing handed
 * out that should not have been?
 *
 * A third reader, g, is a grant by identity: nobody holds its token, and its machines connect with one-time codes its
 * owner mints (Access.mintEnrol). Two machines may race on one code, a code may be used after it expired or was spent,
 * a connect's answer may be lost (the machine then renews by its key), and g may be revoked meanwhile.
 *
 * Pairing (machine p, of grant g): a machine registers the hash of its own secret, g's owner approves its ID through an
 * agent (one session, never renewed by key) or a browser (renewable), maybe for only some folders, and the machine
 * connects with its secret. A pairing never approved must connect nothing; an approval's folders and renewal rule
 * hold for the session and, for a browser approval, every renewal of it.
 *
 *   npx tear test test/tear/access.tear.ts --runs 300        (TEAR_WIDTH=3 for three actions per round)
 */
import { assert, choice, host, test, type Choice } from "@anomaly/tear/mbt";
import { Access, AccessError, ADMIN_HASH_HEADER, ENROL_MS, RENEW_WINDOW_MS } from "../../src/access";
import { nick } from "../../src/names";
import { Wake } from "../../src/wake";
import { Folders } from "../../src/folders";
import { Reconciler } from "../../src/reconcile";
import { FakeArchil, sha256hex, sqlStorage, type ArchilUser, type Fault } from "./fakes";

type Who = "r1" | "r2" | "admin" | "admin-old" | "g" | "e" | "p";   // e: an environment token minted from g; p: a machine paired to g
const OWNER = "owner@example.test";
type Act =
  | { op: "connect"; who: Who; n: number; again?: boolean; lost?: boolean; giveup?: boolean; code?: "new" | "old"; pair?: "new" | "old" | "never" }   // code: g's newest or oldest code; pair: p's newest or oldest pairing, or one nobody approves
  | { op: "pair"; never?: boolean }   // a machine with no token asks to be paired (never: nobody will approve it)
  | { op: "approve"; via: "agent" | "browser"; subset?: boolean; old?: boolean }   // g's owner approves p's newest (or oldest) pairing ID, maybe for fa only
  | { op: "mint" }                   // g's owner, signed in, asks for a one-time code
  | { op: "envmint" } | { op: "envrefresh" }   // g's owner makes an environment token from g (once per run), or gives it a new value
  | { op: "connect-stale"; n: number }          // a machine still holding e's value from before the last refresh   // giveup: the machine stops waiting
                                                                              // (its timeout) while the request is on its way or running   // again: the same machine runs the command again
                                                                              // (its earlier sessions in replaces); lost: the answer never arrives
  | { op: "release"; who: "r1" }
  | { op: "endsession"; who: "r1"; old?: boolean }   // old: the admin acts on an older name of the machine (a page that had not refreshed)
  | { op: "reconnect"; who: "r1" | "admin" | "thief" | "g" | "p"; n: number; lost?: boolean; giveup?: boolean }   // no token: the machine's keys, newest first
  | { op: "copy"; who: "r1" }        // r1's newest machine's store is copied to another machine (a thief, or a cloned disk)
  | { op: "keystatus"; who: "r1" | "admin"; n: number }   // the machine's guard asks by its session's key (dsk_)
  | { op: "keyrelease"; who: "r1"; others?: boolean }   // the machine gives back its session in use (and its held ones) by that key; others: it also lists the token's other machines' sessions (a key misused)   // the admin ends r1's newest machine's session (in use, or named and still connecting)
  | { op: "reuse"; who: "r1" }     // a connect naming a session this token named before: refused   // the machine's run failed after its connect: it gives back the sessions it holds
  | { op: "restart" }   // the Durable Object restarts: memory and running requests are gone, SQLite stays
  | { op: "revoke"; who: "r1" | "r2" | "g" | "e" }
  | { op: "remove"; folder: "fa" | "fb" }
  | { op: "readd"; folder: "fa" | "fb" }
  | { op: "rotate" }
  | { op: "disconnect" }
  | { op: "rmspace" }
  | { op: "removeall"; n: number }   // the admin removes every folder and the space, then r1's newest machine asks by its key (a live session holding nothing)
  | { op: "rmspace-unconfirmed" }   // a route that calls Folders.remove directly, with no name typed
  | { op: "addspace" }
  | { op: "alarm" }
  | { op: "advance"; ms: number }   // time passes (11 minutes: past a session's life here; 31 days: past the renewal window)
  | { op: "fault"; kind: Fault };
type Reply = { ok: true; session?: string; folders?: string[]; writable?: string[]; gen?: number } | { ok: false; code: string };

interface App {
  access: Access; folders: Folders; archil: FakeArchil; credRec: Reconciler; folderRec: Reconciler; wake: Wake; alarm: number | null; sql: SqlStorage; offset: number;
  env: { ARCHIL_API_KEY: string; ARCHIL_REGION: string; DS_ADMIN_TOKEN: string; PUBLIC_BASE: string; ARCHIL_DISK_ID: string; GOOGLE_CLIENT_ID: string };
  tokens: Record<string, { id: string; token: string }>; keys: Record<string, string>;
  pending: Set<Promise<unknown>>; adminGen: number; violations: string[]; unarmed: string[];
  sessions: { token: string; session: string }[];   // every session a connect handed out (what readers' guards ask about)
  held: Set<string>; ended: Set<string>; flips: string[];   // what each session's guard has been told, over time
  epoch: number; replaced: string[];   // object lives; sessions a later connect (or a release) ended
  machines: Machine[]; last: Record<string, Machine>;   // what each machine knows (connect.py's state and sessions-held); each reader's newest machine
  mint: number; misnamed: string[];
  adminEnded: Set<string>; endedHeld: string[]; keyViolations: string[];
  keyLost: string[]; staleLineages: Set<string>;
  endedLineages: Set<string>; replacedLineages: Set<string>;
  envOld: string | null; envRefreshed: boolean;   // e's value before its last refresh; whether that refresh has replied
  codes: { code: string; expires: number }[]; codeUses: Record<string, string[]>; codeViolations: string[];
  pairs: Pairing[]; unapproved: Pairing[]; pairViolations: string[];   // g's codes, the sessions handed out by each   // lineages the admin's End, or a connect's replaces, ended as a whole   // honest machines refused although they held a live key; lineages a stale key ended   // sessions whose End by the admin replied; told they hold something after that
}
/** A pairing as the model knows it: the machine's secret, its ID, and (once the approval replied) how it was approved. */
interface Pairing { secret: string; id: string; approved: boolean; via?: "agent" | "browser"; only?: string[] | null; expires?: number }
/** One machine, as connect.py keeps it: the session in use, and the sessions it named and has not been told are ended.
 *  One run at a time per machine (the store lock): chain. */
interface Machine { tid: string; inuse: string | null; held: string[]; chain: Promise<unknown>; keys: Record<string, string>; gen: number; names: Set<string>; copied: boolean }
interface Snap {
  users: ArchilUser[]; disks: { id: string; name: string }[];
  tokens: { id: string; name: string; status: string; folders: string[] }[];
  folders: { key: string; kind: string; disk: string | null; diskName: string | null; removing: number }[];
  creds: { token_id: string; session: string; folder_key: string; disk: string; ident: string; admin_hash: string | null; dead: number; mode: string; given: number }[];
  replaced: string[]; misnamed: string[]; adminEnded: string[]; endedHeld: string[]; keyViolations: string[]; keyLost: string[]; staleLineages: string[];
  endedLineages: string[]; replacedLineages: string[]; unlisted: string[]; codeUses: Record<string, string[]>; codeViolations: string[]; pairViolations: string[]; pairRules: string[];
  names: { token_id: string; session: string; lineage: string | null; ended: number; end_reason: string | null }[]; machines: { tid: string; inuse: string | null; held: string[] }[];
  adminHash: string; violations: string[]; unarmed: string[]; flips: string[]; expiredHolding: string[];
  said: { token: string; session: string; key: string; writable: boolean }[];   // /r/status?session= for each session
}
// What the app cannot tell us: which revokes and rotations had replied when each connect was sent.
interface State { spaceGone: boolean; revokedDone: string[]; removedDone: string[]; genDone: number; sentAfter: Record<string, { revoked: boolean; gen: number; removed: string[] }>; seq: number }

const CONTROL = "https://control.fake.archil";
const SHARED = "dsk-ffffffffffffffff";
const FOREIGN: [string, string][] = [["dsk-eeeeeeeeeeeeeee1", "dsf-abcdef-fa-9c7332-123456"], ["dsk-eeeeeeeeeeeeeee2", "ds-fa-9c7332"]];
const ADMIN = (g: number) => `admin-token-generation-${g}-xxxxxxxx`;
const LINK = (f: string) => `https://drive.google.com/drive/folders/drive${f}000000000`;

/** The keys a machine makes for a session: unique per name (names are unique per model run). */
const KEY = (s: string, kind: "k" | "v") => `ds${kind}_${s}${(kind === "k" ? "K" : "V").repeat(35)}`;
function keyRequest(app: App, key: string, path: string, body?: unknown) {
  return new Request("https://svc.example" + path, {
    method: body ? "POST" : "GET", body: body ? JSON.stringify(body) : undefined,
    headers: { [key.startsWith("dsk_") ? "x-drive2disk-key" : "x-drive2disk-view"]: key, [ADMIN_HASH_HEADER]: sha256hex(app.env.DS_ADMIN_TOKEN) },
  });
}
function request(app: App, token: string, path: string, body?: unknown) {
  // As the Worker does: the admin secret's hash, read from env at the moment the request arrives.
  return new Request("https://svc.example" + path, {
    method: body ? "POST" : "GET", body: body ? JSON.stringify(body) : undefined,
    headers: { "x-drive2disk-token": token, [ADMIN_HASH_HEADER]: sha256hex(app.env.DS_ADMIN_TOKEN) },
  });
}

// As the Durable Object's fetch() and alarm() do: whatever the request changed, the alarm follows the rows after.
async function perform(app: App, a: Act): Promise<Reply> {
  try { return await performInner(app, a); } finally { app.wake.sync(); watchGuards(app); }
}
// A reader's guard cuts a mount for good when its session is told it no longer holds a folder. So once told that,
// a session must never be told it holds that folder again (a cut machine whose credential lives on, or a machine cut
// by an answer that later reverses). Asked after every action and at every Archil create, i.e. mid-connect too.
function watchGuards(app: App) {
  // Once the admin's End has replied, that session is told it holds nothing, for good.
  for (const id of app.adminEnded) {
    const [token, session] = id.split("|");
    if (app.access.sessionStatus(token, session).size) app.endedHeld.push(`session ${session} of ${token} still holds folders after the admin's End replied`);
  }
  // End is for the machine: once it replied, no session of that machine's lineage (renewed from the name ended, or
  // renewed into it) holds anything.
  for (const id of app.endedLineages) {
    const [token, lin] = id.split("|");
    for (const r of app.sql.exec(`SELECT session FROM ac_session_names WHERE token_id = ? AND coalesce(lineage, session) = ?`, token, lin).toArray() as any[])
      if (app.access.sessionStatus(token, r.session).size) app.endedHeld.push(`session ${r.session} of ${token} (lineage ${lin}) still holds folders after the admin's End of that machine replied`);
  }
  for (const { token, session } of app.sessions) {
    const now = app.access.sessionStatus(token, session);
    for (const k of now.keys()) {
      const id = `${token}|${session}|${k}`;
      if (app.ended.has(id)) app.flips.push(`session ${session} of ${token} was told it no longer holds ${k}, and later that it holds it again`);
      app.held.add(id);
    }
    for (const id of app.held) if (id.startsWith(`${token}|${session}|`) && !now.has(id.split("|")[2])) app.ended.add(id);
  }
}
/** One run at a time on a machine (connect.py holds the store lock for its whole run). */
const SERVER_NAMES = !!process.env.TEAR_SERVER_NAMES;
function onMachine(m: Machine, f: () => Promise<Reply>): Promise<Reply> {
  const p = m.chain.then(f);
  m.chain = p.catch(() => {});
  return p;
}
async function performInner(app: App, a: Act): Promise<Reply> {
  try {
    if (a.op === "connect") {
      const gen = a.who === "admin-old" ? app.adminGen - 1 : app.adminGen;
      const pairing = a.who === "p" ? (a.pair === "never" ? app.unapproved[app.unapproved.length - 1] : a.pair === "old" ? app.pairs[0] : app.pairs[app.pairs.length - 1]) : undefined;
      if (a.who === "p" && !pairing) return { ok: false, code: "no pairing" } as Reply;
      const code = a.who === "g" ? (a.code === "old" ? app.codes[0] : app.codes[app.codes.length - 1])
        : pairing ? { code: pairing.secret, expires: pairing.approved ? pairing.expires! : Infinity } : undefined;
      if (a.who === "g" && !code) return { ok: false, code: "no code" } as Reply;
      if (a.who === "e" && !app.tokens.e) return { ok: false, code: "no environment token" } as Reply;
      const tok = a.who.startsWith("admin") ? ADMIN(gen) : code ? code.code : app.tokens[a.who].token;
      const sentAt = Date.now() + app.offset;
      const tid = a.who.startsWith("admin") ? "admin" : a.who === "p" ? app.tokens.g.id : app.tokens[a.who].id;
      let m = a.again ? app.last[a.who] : undefined;
      if (!m) { m = { tid, inuse: null, held: [], chain: Promise.resolve(), keys: {}, gen, names: new Set(), copied: false }; app.machines.push(m); }
      app.last[a.who] = m;
      return await onMachine(m, async () => {
        // connect.py: the session in use goes to the held list (this run replaces it); a new name is minted and
        // recorded before the request, so a lost answer still leaves it known here.
        if (m.inuse) { m.held.push(m.inuse); m.inuse = null; }
        // TEAR_SERVER_NAMES: the pass-7 client, which learnt its session only from the answer.
        const s = SERVER_NAMES ? "" : (++app.mint).toString(16).padStart(8, "0");
        if (s) { m.held.push(s); m.keys[s] = KEY(s, "k"); m.names.add(s); }
        const replaces = m.held.filter((x) => x !== s);
        const keys = s ? { key_hash: sha256hex(KEY(s, "k")), view_hash: sha256hex(KEY(s, "v")) } : {};
        if (a.giveup) {
          // The request goes on without the machine: it may arrive late and run after the machine's next run.
          void track(app, (async () => {
            for (let i = 0; i < 4; i++) await app.archil.hops();
            try {
              const r = await app.access.connect(request(app, tok, "/r/connect", { route: "native", session: s, replaces, ...keys }));
              app.sessions.push({ token: tid, session: r.session });
              if (code) noteCode(app, code, sentAt, tid, r.session);
              if (pairing) notePairing(app, pairing, r);
            } catch { /* refused or failed: nobody is waiting */ }
            return { ok: true } as Reply;
          })());
          return { ok: false, code: "gave up" } as Reply;
        }
        let r: any;
        try { r = await app.access.connect(request(app, tok, "/r/connect", { route: "native", ...(s ? { session: s } : {}), replaces, ...keys })); }
        catch (e) {
          // connect.py keeps no attempt the service refused with a code (it was never handed out); a pairing not
          // approved yet, or expired, stops it at /r/status, before it names a session at all.
          if (s && (e as any)?.code) { m.held = m.held.filter((x) => x !== s); delete m.keys[s]; }
          throw e;
        }
        app.sessions.push({ token: tid, session: r.session });   // the service's answers about it are checked either way
        if (code) noteCode(app, code, sentAt, tid, r.session);
        if (pairing) notePairing(app, pairing, r);
        if (a.lost) return { ok: false, code: "answer lost" } as Reply;
        if (s && r.session !== s) app.misnamed.push(`the service handed out session ${r.session} although the machine named ${s}`);
        for (const x of replaces) app.replaced.push(`${tid}|${x}`);
        // A run on this machine replaces its earlier sessions, as machines: every lineage it held (a copy that renewed
        // one of them included), other than the new session's own.
        const linOf = (x: string) => (app.sql.exec(`SELECT coalesce(lineage, session) AS l FROM ac_session_names WHERE token_id = ? AND session = ?`, tid, x).toArray()[0] as any)?.l as string | undefined;
        const mine = linOf(r.session);
        for (const x of replaces) { const l = linOf(x); if (l && l !== mine) app.replacedLineages.add(`${tid}|${l}`); }
        const ended = new Set<string>(r.ended ?? []);
        m.held = m.held.filter((x) => x !== r.session && !ended.has(x));
        m.inuse = r.session; m.gen = gen;
        if (s && !r.keyed) app.keyViolations.push(`connect with keys for ${s} was answered without keyed`);
        return { ok: true, session: r.session, folders: r.folders.map((f: any) => f.key).sort(), writable: r.folders.filter((f: any) => f.writable).map((f: any) => f.key), gen } as Reply;
      });
    }
    if (a.op === "reuse") {
      const m = app.last[a.who], old = m?.inuse ?? m?.held[0];
      if (!m || !old) return { ok: true, code: "nothing to reuse" } as any;
      return await onMachine(m, async () => {
        // Whether the service had recorded the name (a connect cut off by a restart before it did used nothing).
        const known = app.sql.exec(`SELECT 1 FROM ac_session_names WHERE session = ?`, old).toArray().length > 0;
        await app.access.connect(request(app, app.tokens[a.who].token, "/r/connect", { route: "native", session: old, replaces: [] }));
        app.sessions.push({ token: m.tid, session: old });
        return { ok: true, session: old, known } as any;
      });
    }
    if (a.op === "release") {
      const m = app.last[a.who];
      if (!m) return { ok: true };
      return await onMachine(m, async () => {
        if (!m.held.length) return { ok: true } as Reply;
        const sent = [...m.held];
        const r = await app.access.release(request(app, app.tokens[a.who].token, "/r/release", { sessions: sent }));
        for (const x of sent) app.replaced.push(`${m.tid}|${x}`);
        const ended = new Set<string>(r.ended ?? []);
        m.held = m.held.filter((x) => !ended.has(x));
        return { ok: true } as Reply;
      });
    }
    if (a.op === "endsession") {
      // The admin page lists the machines holding a token; the model may also pick a name still connecting.
      // old: an earlier name of the machine the service knows (renewed or replaced since): End is for the machine.
      const m = app.last[a.who], known = (x: string) => app.sql.exec(`SELECT 1 FROM ac_session_names WHERE token_id = ? AND session = ?`, m!.tid, x).toArray().length > 0;
      const s = a.old ? (m ? [...m.names].find(known) : undefined) : m?.inuse ?? m?.held[m.held.length - 1];
      if (!m || !s) return { ok: true, code: "no machine" } as any;
      await app.access.endSession(m.tid, s);
      app.adminEnded.add(`${m.tid}|${s}`);
      const l = (app.sql.exec(`SELECT coalesce(lineage, session) AS l FROM ac_session_names WHERE token_id = ? AND session = ?`, m.tid, s).toArray()[0] as any)?.l ?? s;
      app.endedLineages.add(`${m.tid}|${l}`);
      return { ok: true, session: s } as any;
    }
    if (a.op === "copy") {
      const m = app.last[a.who];
      if (!m) return { ok: true, code: "no machine" } as any;
      m.copied = true;
      app.last.thief = { tid: m.tid, inuse: m.inuse, held: [...m.held], chain: Promise.resolve(), keys: { ...m.keys }, gen: m.gen, names: new Set(m.names), copied: true };
      app.machines.push(app.last.thief);
      return { ok: true } as Reply;
    }
    if (a.op === "reconnect") {
      const m = app.last[a.who];
      if (!m) return { ok: true, code: "no machine" } as any;
      return await onMachine(m, async () => {
        let r: any, present: string[] = [], replaces: string[] = [], pastAll = false;
        for (let attempt = 0; ; attempt++) {
          // connect.py with no token: the keys it holds, newest first (names are minted in order), at most 4.
          const mine = [...(m.inuse ? [m.inuse] : []), ...m.held].filter((x) => m.keys[x]);
          present = [...new Set(mine)].sort((x, y) => parseInt(y, 16) - parseInt(x, 16)).slice(0, process.env.TEAR_PLANT_SINGLE_KEY ? 1 : 4);
          if (!present.length) return { ok: true, code: "no key" } as any;
          // Sessions the machine holds that could still be renewed: handed out, not ended, their token (or admin token) valid.
          const acc = app.access as any;
          const liveHeld = mine.filter((x) => {
            // An agent's one-session approval (no_renew) can be re-keyed only until its end, never renewed after.
            const n = app.sql.exec(`SELECT admin_hash FROM ac_session_names WHERE token_id = ? AND session = ? AND ended = 0 AND given_at IS NOT NULL AND issued_at + ? > ?
              AND (no_renew = 0 OR expires_at > ?)`, m.tid, x, RENEW_WINDOW_MS, Date.now() + app.offset, Date.now() + app.offset).toArray()[0] as any;
            return n && (m.tid === "admin" ? acc.adminCurrent(n.admin_hash) : !acc.refusal(acc.token(m.tid)));
          });
          if (m.inuse) { m.held.push(m.inuse); m.inuse = null; }
          const s = (++app.mint).toString(16).padStart(8, "0");
          m.held.push(s); m.keys[s] = KEY(s, "k"); m.names.add(s);
          replaces = m.held.filter((x) => x !== s);
          // Every key it presents named longer ago than the window: nothing may renew.
          const sentAt = Date.now() + app.offset;
          pastAll = present.every((x) => { const n = app.sql.exec(`SELECT issued_at FROM ac_session_names WHERE token_id = ? AND session = ?`, m.tid, x).toArray()[0] as any; return !n || (n.issued_at ?? sentAt) + RENEW_WINDOW_MS <= sentAt; });
          const req = new Request("https://svc.example/r/connect", { method: "POST",
            body: JSON.stringify({ route: "native", session: s, replaces, key_hash: sha256hex(KEY(s, "k")), view_hash: sha256hex(KEY(s, "v")) }),
            headers: { "x-drive2disk-key": present.map((x) => m.keys[x]).join(","), [ADMIN_HASH_HEADER]: sha256hex(app.env.DS_ADMIN_TOKEN) } });
          if (a.giveup && attempt === 0) {
            void track(app, (async () => {
              for (let i = 0; i < 4; i++) await app.archil.hops();
              try { const r = await app.access.connect(req); app.sessions.push({ token: m.tid, session: r.session }); } catch { /* nobody is waiting */ }
              return { ok: true } as Reply;
            })());
            return { ok: false, code: "gave up" } as Reply;
          }
          // connect.py: a raced renewal (409 renew-raced) is tried again at once, with a new name and the keys it holds now.
          try { r = await app.access.connect(req); }
          catch (e) {
            const code = (e as any).code;
            // A refusal is coded; a lost answer (restart, an Archil fault) is not, and is fine. A programming error is a 500.
            if (e instanceof ReferenceError || e instanceof TypeError) app.keyViolations.push(`a reconnect failed without a coded refusal: ${String(e).slice(0, 120)}`);
            // connect.py drops the refused attempt (never handed out) before trying again: any coded refusal (pass 9).
            if (code) { m.held = m.held.filter((x) => x !== s); delete m.keys[s]; }
            if ((code === "renew-raced" || code === "session-used") && attempt < 2) continue;
            // An honest machine (its store never copied) that held a key of a live session is refused for its keys
            // only if something outside it ended its sessions: the admin's End, the token's machine limit, a release.
            // Live when it was sent and still inside its window now (time that passed meanwhile can close the window).
            const stillLive = liveHeld.filter((x) => app.sql.exec(`SELECT 1 FROM ac_session_names WHERE token_id = ? AND session = ? AND issued_at + ? > ?`, m.tid, x, RENEW_WINDOW_MS, Date.now() + app.offset).toArray().length);
            if (["key-stale", "session-ended", "key-unknown"].includes(code) && !m.copied && stillLive.length) {
              const why = app.sql.exec(`SELECT end_reason FROM ac_session_names WHERE token_id = ? AND end_reason IN ('admin', 'limit', 'released')`, m.tid).toArray()
                .length && [...m.names].some((x) => app.sql.exec(`SELECT 1 FROM ac_session_names WHERE token_id = ? AND session = ? AND end_reason IN ('admin', 'limit', 'released')`, m.tid, x).toArray().length);
              if (!why) app.keyLost.push(`an honest machine holding live session(s) ${liveHeld.join(", ")} was refused ${code} presenting ${present.join(", ")}`);
            }
            if (code === "key-stale") for (const x of present) {
              const l = app.sql.exec(`SELECT coalesce(lineage, session) AS l FROM ac_session_names WHERE token_id = ? AND session = ?`, m.tid, x).toArray()[0] as any;
              if (l) app.staleLineages.add(`${m.tid}|${l.l}`);
            }
            throw e;
          }
          break;
        }
        app.sessions.push({ token: m.tid, session: r.session });
        if (pastAll) app.keyViolations.push(`a reconnect presenting only keys past their renewal window (${present.join(", ")}) was handed ${r.session}`);
        if (a.lost) return { ok: false, code: "answer lost" } as Reply;
        // Rotated: every key it presented speaks for nothing now.
        for (const x of present) {
          if (app.access.sessionStatus(m.tid, x).size) app.keyViolations.push(`after a reconnect replied, the presented key's session ${x} still holds folders`);
          app.replaced.push(`${m.tid}|${x}`);
        }
        for (const x of replaces) app.replaced.push(`${m.tid}|${x}`);
        const ended = new Set<string>(r.ended ?? []);
        m.held = m.held.filter((x) => x !== r.session && !ended.has(x));
        m.inuse = r.session;
        return { ok: true, session: r.session, folders: r.folders.map((f: any) => f.key).sort(), writable: r.folders.filter((f: any) => f.writable).map((f: any) => f.key), gen: m.gen } as Reply;
      });
    }
    if (a.op === "keystatus") {
      const m = app.last[a.who], s = m?.inuse;
      if (!m || !s || !m.keys[s]) return { ok: true, code: "no machine" } as any;
      const r = await app.access.readerStatus(keyRequest(app, m.keys[s], "/r/status"));
      // The key's own session, and what it holds is what sessionStatus says (the rule that deletes credentials).
      const now = app.access.sessionStatus(m.tid, s);
      // Ended is the session's own state (closed or run out), never "holds no folder now"; each folder says what it holds.
      const over = (app.access as any).sessionEnded(m.tid, s) as boolean;
      if ((r.session === "ended") !== over) app.keyViolations.push(`status by ${s}'s key said ${r.session} while the session is ${over ? "ended" : "live"} (holding ${now.size} folders)`);
      if (r.session === "ended" && !r.ended_reason) app.keyViolations.push(`status by ${s}'s key said ended with no reason`);
      for (const f of r.folders) if (f.live !== now.has(f.key)) app.keyViolations.push(`status by ${s}'s key said ${f.key} live=${f.live}, the session ${now.has(f.key) ? "holds" : "does not hold"} it`);
      return { ok: true, session: s, said: r.session, gen: m.gen } as any;
    }
    if (a.op === "keyrelease") {
      const m = app.last[a.who];
      if (!m) return { ok: true } as Reply;
      return await onMachine(m, async () => {
        const s = m.inuse;
        if (!s || !m.keys[s]) return { ok: true, code: "nothing in use" } as any;
        // (A copy of this machine holds the same session, or a renewal of it by the copied key, the same lineage: those
        // are this key's own. The service cannot tell a copy from the machine, and ending the copy is wanted.)
        const lin = (x: string) => ((app.access as any).h.sql.exec(`SELECT coalesce(lineage, session) AS l FROM ac_session_names WHERE token_id = ? AND session = ?`, m.tid, x).toArray()[0] as { l: string } | undefined)?.l ?? x;
        const others = new Set(app.machines.filter((x) => x !== m && x.tid === m.tid).flatMap((x) => x.inuse && x.inuse !== s && lin(x.inuse) !== lin(s) ? [x.inuse] : []));
        const sent = [...m.held, ...(a.others ? others : [])];
        const r = await app.access.release(keyRequest(app, m.keys[s], "/r/release", { sessions: sent }));
        // Only this machine's own sessions: never one another machine of the token holds.
        for (const x of r.ended ?? []) if (others.has(x)) app.keyViolations.push(`release by ${s}'s key ended ${x}, which another machine holds`);
        app.replaced.push(`${m.tid}|${s}`);
        const ended = new Set<string>(r.ended ?? []);
        m.inuse = null; m.held = m.held.filter((x) => !ended.has(x));
        return { ok: true } as Reply;
      });
    }
    if (a.op === "revoke") {
      if (a.who === "e") { if (!app.tokens.e) return { ok: false, code: "no environment token" }; await app.access.revokeEnvToken(OWNER, app.tokens.e.id); return { ok: true }; }
      await app.access.revoke(app.tokens[a.who].id); return { ok: true };
    }
    if (a.op === "envmint") {
      if (app.tokens.e) return { ok: false, code: "one per run" };
      const r = await app.access.createEnvToken(OWNER, undefined, "env");
      app.tokens.e = { id: r.id, token: r.token };
      return { ok: true };
    }
    if (a.op === "envrefresh") {
      if (!app.tokens.e) return { ok: false, code: "no environment token" };
      const before = app.tokens.e.token;
      const r = await app.access.refreshEnvToken(OWNER, app.tokens.e.id);
      app.tokens.e = { id: r.id, token: r.token }; app.envOld = before; app.envRefreshed = true;
      return { ok: true };
    }
    if (a.op === "connect-stale") {
      // A new machine with e's old value: once the refresh has replied, the old value connects nothing.
      if (!app.envOld) return { ok: false, code: "no old value" };
      const old = app.envOld, after = app.envRefreshed, s = (++app.mint).toString(16).padStart(8, "0");
      const r = await app.access.connect(request(app, old, "/r/connect", { route: "native", session: s, replaces: [], key_hash: sha256hex(KEY(s, "k")), view_hash: sha256hex(KEY(s, "v")) }));
      app.sessions.push({ token: app.tokens.e.id, session: r.session });
      if (after) app.codeViolations.push(`a machine connected with an environment token's value after its refresh replied (session ${r.session})`);
      return { ok: true, session: r.session };
    }
    if (a.op === "pair") {
      const secret = `dsp_${(++app.mint).toString(16).padStart(8, "0")}${"P".repeat(30)}`;
      const r = app.access.pairStart({ hash: sha256hex(secret), label: "m" });
      (a.never ? app.unapproved : app.pairs).push({ secret, id: r.pairing, approved: false });
      return { ok: true };
    }
    if (a.op === "approve") {
      const p = a.old ? app.pairs[0] : app.pairs[app.pairs.length - 1];
      if (!p) return { ok: false, code: "no pairing" };
      // Synchronous at the service: what the model records here is what any later connect sees.
      // Approval is in the browser only; "agent" here stands for an approval with keep connected unticked (one session),
      // "browser" for one with it ticked (renews until ended), the two behaviours the model has always had.
      const r = app.access.approvePair(OWNER, p.id, { folders: a.subset ? [app.keys.fa] : undefined, keep: a.via === "browser" });
      Object.assign(p, { approved: true, via: a.via, only: a.subset ? [app.keys.fa] : null, expires: Date.parse(r.collect_by) });
      if (r.renews !== (a.via === "browser")) app.pairViolations.push(`an approval via ${a.via} was answered renews=${r.renews}`);
      return { ok: true };
    }
    if (a.op === "mint") {
      const r = await app.access.mintEnrol(OWNER);
      app.codes.push({ code: r.code, expires: Date.parse(r.expires_at) });
      return { ok: true };
    }
    if (a.op === "remove") { app.access.removeFolder(app.keys[a.folder]); return { ok: true }; }
    if (a.op === "readd") { await app.access.addFolder(LINK(a.folder)); quietFolders(app); return { ok: true }; }
    if (a.op === "rotate") {
      // `wrangler secret put` with a new token, then the admin opens the page with it.
      app.adminGen += 1; app.env.DS_ADMIN_TOKEN = ADMIN(app.adminGen);
      await app.access.requireAdmin(request(app, ADMIN(app.adminGen), "/admin/api/state"));
      return { ok: true };
    }
    if (a.op === "disconnect") { await app.access.disconnect(); return { ok: true }; }
    if (a.op === "rmspace") { app.access.removeFolder(app.keys.sp, "sp"); return { ok: true }; }
    if (a.op === "removeall") {
      app.access.removeFolder(app.keys.fa); app.access.removeFolder(app.keys.fb); app.access.removeFolder(app.keys.sp, "sp");
      return await performInner(app, { op: "keystatus", who: "r1", n: a.n });
    }
    if (a.op === "rmspace-unconfirmed") { app.folders.remove(app.keys.sp); return { ok: true }; }
    if (a.op === "addspace") { app.keys.sp = (await app.access.addSpace("sp")).key; return { ok: true }; }
    if (a.op === "fault") { app.archil.faults.push(a.kind); return { ok: true }; }
    if (a.op === "restart") {
      // Every request of the old life stops where it is: its Archil calls may land, but their answers are lost, and
      // it writes nothing more. The new life starts as the object's constructor does: a reconcile of both kinds.
      app.epoch += 1; app.archil.epoch = app.epoch;
      build(app);
      app.wake.sync();
      await Promise.all([app.credRec.run(), app.folderRec.run()]).catch(() => {});
      return { ok: true };
    }
    if (a.op === "advance") {
      await app.archil.land();
      jump(app, a.ms);
      // The object wakes if its alarm is due (and only then).
      if (app.alarm !== null && app.alarm <= Date.now() + app.offset) { app.wake.fired(); app.alarm = null; await Promise.all([app.credRec.run(), app.folderRec.run()]); }
      return { ok: true };
    }
    app.wake.fired(); app.alarm = null;
    await Promise.all([app.credRec.run(), app.folderRec.run()]); await app.access.audit(true);
    return { ok: true };
  } catch (e) {
    return { ok: false, code: (e as any).code ?? String((e as Error).message).slice(0, 60) };
  }
}
/** A connect with one of g's codes was handed a session: the code was neither expired nor (by the model's count)
 *  used when it was sent, and the session's life is a session's, not what was left of the code's. */
function noteCode(app: App, code: { code: string; expires: number }, sentAt: number, tid: string, session: string) {
  (app.codeUses[code.code] ??= []).push(session);
  if (sentAt >= code.expires) app.codeViolations.push(`a code sent ${sentAt - code.expires} ms after it expired was handed session ${session}`);
  const n = app.sql.exec(`SELECT issued_at, expires_at FROM ac_session_names WHERE token_id = ? AND session = ?`, tid, session).toArray()[0] as any;
  const life = SESSION_MS_MODEL - Math.min(5 * 60_000, Math.floor(SESSION_MS_MODEL / 4));
  if (!n || n.expires_at - n.issued_at !== life) app.codeViolations.push(`session ${session}, made with a code, lasts ${n ? n.expires_at - n.issued_at : "?"} ms, not a session's ${life} ms`);
}
/** A connect with a pairing's secret was handed a session: the pairing was approved, the session has exactly the
 *  folders approved (of those still granted), and it renews by key exactly when the approval was a browser's. */
function notePairing(app: App, p: Pairing, r: any) {
  if (!p.approved) { app.pairViolations.push(`a pairing ${app.unapproved.includes(p) ? "nobody approved" : "not yet approved"} was handed session ${r.session}`); return; }
  const got = (r.folders ?? []).map((f: any) => f.key);
  if (p.only) for (const k of got) if (!p.only.includes(k)) app.pairViolations.push(`session ${r.session}, approved for ${p.only.join(", ")} only, was handed ${k}`);
  if ((r.renews !== false) !== (p.via === "browser")) app.pairViolations.push(`session ${r.session}, approved via ${p.via}, was answered renews=${r.renews}`);
}
/** The rows' own record of pairing rules, at quiet: a session an agent approved is never extended (every later session
 *  of its lineage is also not renewable, and ends no later than the first), and every session of a lineage keeps its
 *  first session's folders; no credential outside them. */
function pairRules(app: App): string[] {
  const out: string[] = [];
  for (const n of app.sql.exec(`SELECT n.token_id, n.session, n.lineage, n.folders, n.no_renew, n.expires_at, r.no_renew AS root_no_renew, r.folders AS root_folders, r.expires_at AS root_expires FROM ac_session_names n
      JOIN ac_session_names r ON r.token_id = n.token_id AND r.session = coalesce(n.lineage, n.session)`).toArray() as any[]) {
    if (n.session !== (n.lineage ?? n.session) && n.root_no_renew && (!n.no_renew || n.expires_at > n.root_expires))
      out.push(`session ${n.session} (renewable: ${!n.no_renew}, ends ${n.expires_at - n.root_expires} ms after the first) extends ${n.lineage}, which an agent approved for one session`);
    if (n.folders !== n.root_folders) out.push(`session ${n.session} has folders ${n.folders ?? "all"} but its lineage ${n.lineage} began with ${n.root_folders ?? "all"}`);
    if (n.folders) for (const c of app.sql.exec(`SELECT folder_key FROM ac_creds WHERE token_id = ? AND session = ? AND dead = 0 AND ident != ''`, n.token_id, n.session).toArray() as any[])
      if (!(JSON.parse(n.folders) as string[]).includes(c.folder_key)) out.push(`session ${n.session} (folders ${n.folders}) holds ${c.folder_key}`);
  }
  return out;
}
/** Sync is not modelled here: folders count as synced and auto-sync is off, so the only alarms are the ones the
 *  access layer's own work needs (an auto-sync interval would otherwise always set one and hide a missing one). */
function quietFolders(app: App) { app.sql.exec(`UPDATE ds_folders SET autosync = 0, done_seq = dirty_seq, state = 'ready'`); app.wake.sync(); }
function track(app: App, p: Promise<Reply>) { app.pending.add(p); p.finally(() => app.pending.delete(p)); return p; }

const SESSION_MS_MODEL = 10 * 60_000;
/** Time passes by ms. Whatever the rows say runs out meanwhile (a session's life) needs the alarm set no later than
 *  that: a Durable Object asleep is woken only by its alarm. */
/** Sessions a key could renew now (rule 3 of renewer: handed out, not ended, in the window, its token valid) that the
 *  admin page does not list, so cannot End. */
function unlisted(app: App): string[] {
  const acc = app.access as any, now = Date.now() + app.offset, out: string[] = [];
  // (A session an agent approved is not renewable: its key never renews it.)
  for (const n of app.sql.exec(`SELECT token_id, session, admin_hash FROM ac_session_names WHERE ended = 0 AND given_at IS NOT NULL AND issued_at + ? > ? AND no_renew = 0`, RENEW_WINDOW_MS, now).toArray() as any[]) {
    if (n.token_id === "admin" ? !acc.adminCurrent(n.admin_hash) : acc.refusal(acc.token(n.token_id))) continue;
    const listed = (acc.machines(n.token_id) as { session: string }[]).some((m) => m.session === n.session);
    if (!listed) out.push(`session ${n.session} of ${n.token_id} can be renewed by its key but the admin page does not list it`);
  }
  return out;
}
function jump(app: App, ms: number) {
  const now = Date.now() + app.offset, to = now + ms;
  const e = (app.sql.exec(`SELECT min(n.expires_at) AS e FROM ac_session_names n JOIN ac_creds c ON c.token_id = n.token_id AND c.session = n.session WHERE n.ended = 0 AND n.expires_at IS NOT NULL AND c.dead = 0 AND c.ident != ''`).one() as any).e as number | null;
  if (e !== null && e > now && e <= to && (app.alarm === null || app.alarm > e + 50))
    app.unarmed.push(`a session's life ran out at +${e - now} ms but the alarm was ${app.alarm === null ? "not set" : `at +${app.alarm - now} ms`}`);
  app.offset += ms;
}

/** Work the rows say is left (for "an alarm is armed while work is left"). */
function workLeft(app: App): string | null {
  const c = app.sql.exec(`SELECT count(*) AS n FROM ac_creds WHERE ident = '' OR dead = 1`).one().n as number;
  const unj = (app.sql.exec(`SELECT * FROM ac_creds`).toArray() as any[]).filter((r) => app.access.justified(r) !== null).length;
  const f = app.folders.rows().filter((r) => r.removing).length;
  const d = app.folders.rows().filter((r) => !r.removing && r.disk_name && !r.disk_id).length;
  const g = app.access.disconnecting() ? 1 : 0;
  return c + unj + f + d + g ? `${c} pending/dead credentials, ${unj} unjustified, ${f} folders being removed, ${d} disks pending, ${g} Google revokes pending` : null;
}

/** One life of the Durable Object over the same SQLite: what its constructor makes. A request of an earlier life that
 *  is still running can no longer write (the object it ran in is gone). */
function build(app: App) {
  const { archil, env } = app, kv = (app as any).kv as Map<string, unknown>, epoch = app.epoch;
  const sql = { exec: (q: string, ...b: unknown[]) => { if (app.epoch !== epoch) throw new Error("object restarted"); return app.sql.exec(q, ...b); } } as unknown as SqlStorage;
  const clock = () => Date.now() + app.offset;   // moved forward at quiet (settle), so waits of minutes take no time
  archil.clock = clock;
  const sync = () => void app.wake.sync();
  app.folders = new Folders({
    sql, env, controlBase: CONTROL, connected: () => !app.access?.disconnecting(), accessToken: async () => ({ access: "a", expiresIn: 3600 }),
    kvGet: (k) => kv.get(k) as any, kvSet: (k, v) => void kv.set(k, v), wake: sync, now: clock,
    folderRemoving: (k) => app.access.folderRemoving(k), reconcile: () => Promise.all([app.folderRec.run(), app.credRec.run()]).then(() => {}),
  });
  const f = app.folders as any;
  // Drive and the execs: the folder's name, the feed's start, a sync that is not modelled here, and the store purge.
  f.folderMeta = async (_a: string, id: string) => { await archil.hops(); return { name: id.includes("fa") ? "fa" : "fb" }; };
  f.startPageToken = async () => "1";
  f.kick = () => {};
  f.plainClient = () => ({ mountBase: "/mnt/archil/d", run: async () => { await archil.hops(); return { exitCode: 0, stdout: "gone", stderr: "" }; }, cancel: async () => {} });
  app.access = new Access({
    sql, env, controlBase: CONTROL, folders: app.folders, googleConnected: () => !app.access.disconnecting(), consentLink: async () => "",
    revokeGoogle: async () => { await archil.hops(); if (archil.faults.includes("delete-fails")) throw new Error("Google unreachable"); return "revoke HTTP 200"; },
    now: clock, sessionsPerToken: 2, sessionMs: SESSION_MS_MODEL, reconcile: () => app.credRec.run(), reconcileAll: () => Promise.all([app.credRec.run(), app.folderRec.run()]).then(() => {}), wake: sync,
  });
  // TEAR_PLANT_END_ROWS_ONLY: End marks the session's rows dead but does not end its name (no tombstone).
  if (process.env.TEAR_PLANT_END_ROWS_ONLY) (app.access as any).endSession = async (t: string, s: string) => {
    sql.exec(`UPDATE ac_creds SET dead = 1 WHERE token_id = ? AND session = ?`, t, s); await app.credRec.run(); return { ended: true };
  };
  // TEAR_PLANT_KEY_NO_RULES: a key is taken as its session's, without its token's rules (revoked, admin replaced).
  if (process.env.TEAR_PLANT_KEY_NO_RULES) {
    const acc = app.access as any, orig = acc.refusal.bind(acc), origAdmin = acc.adminCurrent.bind(acc), by = acc.byKey.bind(acc);
    acc.byKey = async (...a: unknown[]) => { acc.refusal = () => null; acc.adminCurrent = () => true;
      try { return await by(...a); } finally { acc.refusal = orig; acc.adminCurrent = origAdmin; } };
  }
  // TEAR_PLANT_KEY_RELEASES_ANY: a release by key ends every session it lists, not only its own lineage's.
  if (process.env.TEAR_PLANT_KEY_RELEASES_ANY) {
    const acc = app.access as any;
    acc.release = async (req: Request) => {
      const kw = await acc.byKey(req, false, true), body = await req.json().catch(() => ({}));
      const names = [kw.session, ...((body.sessions ?? []) as string[])];
      const ended = acc.endSessions(kw.id, names, "released"); if (ended.changed) void app.credRec.run();
      return { ended: ended.names };
    };
  }
  // TEAR_PLANT_NO_EXPIRY_WAKE: the alarm does not look at sessions' lives (wakeAt computed as if none ran out).
  if (process.env.TEAR_PLANT_NO_EXPIRY_WAKE) {
    const acc = app.access as any, orig = acc.wakeAt.bind(acc);
    acc.wakeAt = (now: number) => { app.sql.exec(`UPDATE ac_session_names SET expires_at = expires_at + 1000000000000 WHERE expires_at IS NOT NULL`);
      try { return orig(now); } finally { app.sql.exec(`UPDATE ac_session_names SET expires_at = expires_at - 1000000000000 WHERE expires_at IS NOT NULL`); } };
  }
  // TEAR_PLANT_NAMES_ONLY: End and replaces act on the names given, not on the machines (lineages) they name.
  if (process.env.TEAR_PLANT_NAMES_ONLY) (app.access as any).lineagesOf = (_t: string, names: string[], except: string | null) => names.filter((x) => x !== except);
  // TEAR_PLANT_REPLACE_NAMES: only a connect's replaces act on names (End still on the machine).
  if (process.env.TEAR_PLANT_REPLACE_NAMES) {
    const acc = app.access as any, orig = acc.lineagesOf.bind(acc);
    acc.lineagesOf = (t: string, names: string[], except: string | null) => except === null ? orig(t, names, except) : names.filter((x) => x !== except);
  }
  // TEAR_PLANT_LIST_HOLDING: the admin page lists only sessions holding credentials now (an expired one vanishes).
  if (process.env.TEAR_PLANT_LIST_HOLDING) {
    const acc = app.access as any, orig = acc.machines.bind(acc);
    acc.machines = (t: string) => orig(t).filter((m: any) => m.folders.length);
  }
  // TEAR_PLANT_EXPIRY_IGNORED: a session never runs out at the service.
  if (process.env.TEAR_PLANT_EXPIRY_IGNORED) (app.access as any).sessionExpired = () => false;
  // TEAR_PLANT_NO_WINDOW: a key renews however long ago its session was named.
  if (process.env.TEAR_PLANT_NO_WINDOW) {
    const acc = app.access as any, orig = acc.renewer.bind(acc);
    acc.renewer = async (req: Request, asked: string | null) => { app.sql.exec(`UPDATE ac_session_names SET issued_at = ?`, clock()); return orig(req, asked); };
  }
  // TEAR_PLANT_STALE_FIRST: a reconnect any of whose keys is of an ended session is taken as a copy used (rule 5
  // before rule 3), although another of its keys is live.
  if (process.env.TEAR_PLANT_STALE_FIRST) {
    const acc = app.access as any, orig = acc.renewer.bind(acc);
    acc.renewer = async (req: Request, asked: string | null) => {
      const raw = (req.headers.get("x-drive2disk-key") ?? "").split(",");
      const rows = raw.map((k) => sql.exec(`SELECT token_id, session, ended, coalesce(lineage, session) AS l FROM ac_session_names WHERE key_hash = ?`, sha256hex(k)).toArray()[0] as any).filter(Boolean);
      const dead = rows.find((n) => n.ended);
      if (dead && !acc.refusal(acc.token(dead.token_id))) {
        const live = (sql.exec(`SELECT session FROM ac_session_names WHERE token_id = ? AND ended = 0 AND coalesce(lineage, session) = ?`, dead.token_id, dead.l).toArray() as any[]).map((x) => x.session);
        if (acc.endSessions(dead.token_id, live, "stale-key").changed) void app.credRec.run();
        throw new AccessError(403, "key-stale", "stale", "");
      }
      return orig(req, asked);
    };
  }
  // The alarm as the Durable Object keeps it (setAlarm/deleteAlarm), owned by Wake alone, as in index.ts.
  app.wake = new Wake([(n) => app.access.wakeAt(n), (n) => app.folders.wakeAt(n)], { setAlarm: (t: number) => { if (app.epoch === epoch) app.alarm = t; }, deleteAlarm: () => { if (app.epoch === epoch) app.alarm = null; } }, clock);
  app.credRec = new Reconciler([() => app.access.reconcileCreds()], sync);
  app.folderRec = new Reconciler([() => app.folders.reconcileFolders(), () => app.access.reconcileGoogle()], sync);
}

const svc = host<App, Act, Reply, Snap>({
  async open(ctx) {
    const archil = new FakeArchil(ctx.seed);
    archil.install();
    const sql = sqlStorage();
    sql.exec(`CREATE TABLE IF NOT EXISTS d_kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)`);   // made by the Durable Object (index.ts)
    const kv = new Map<string, unknown>();
    const env = { ARCHIL_API_KEY: "k", ARCHIL_REGION: "aws-us-east-1", DS_ADMIN_TOKEN: ADMIN(0), PUBLIC_BASE: "https://svc.example", ARCHIL_DISK_ID: SHARED, GOOGLE_CLIENT_ID: "g" };
    const app = { sql, archil, env, pending: new Set(), adminGen: 0, alarm: null, offset: 0, violations: [], unarmed: [], tokens: {}, keys: {}, sessions: [], held: new Set(), ended: new Set(), flips: [], epoch: 0, last: {}, replaced: [], machines: [], mint: 0, misnamed: [], adminEnded: new Set(), endedHeld: [], keyViolations: [], keyLost: [], staleLineages: new Set(), endedLineages: new Set(), replacedLineages: new Set(), codes: [], codeUses: {}, codeViolations: [], pairs: [], unapproved: [], pairViolations: [], envOld: null, envRefreshed: false, kv } as unknown as App;
    build(app);
    // Ledger before resource: when Archil is asked to make something, its row must already say so.
    archil.onCreate = (kind, name) => {
      const ok = kind === "user" ? sql.exec(`SELECT 1 FROM ac_creds WHERE nickname = ? AND ident = ''`, name).toArray().length > 0
        : sql.exec(`SELECT 1 FROM ds_folders WHERE disk_name = ?`, name).toArray().length > 0;
      if (!ok) app.violations.push(`Archil was asked to make ${kind} ${name} with no row recording it first`);
      watchGuards(app);
      // ... and an alarm already set, so that if this object died now the row would still be looked at.
      const due = app.wake.due();
      if (due !== null && (app.alarm === null || app.alarm > due + 50)) app.violations.push(`Archil was asked to make ${kind} ${name} while the alarm (${app.alarm === null ? "none" : `+${app.alarm - Date.now()} ms`}) was later than the rows need (+${due - Date.now()} ms)`);
    };
    // Disks in the same Archil account that are not this object's: another instance's (wrangler dev, staging) and an
    // older-style one. No audit may touch them.
    for (const [id, name] of FOREIGN) { archil.disks.add(id); archil.names.set(id, name); }
    for (const k of ["fa", "fb"]) app.keys[k] = (await app.folders.add(LINK(k))).key;
    app.keys.sp = (await app.access.addSpace("sp")).key;
    quietFolders(app);
    app.tokens.r1 = await app.access.createToken({ name: "r1", folders: [app.keys.fa, app.keys.fb, app.keys.sp], write: [app.keys.sp] });
    app.tokens.r2 = await app.access.createToken({ name: "r2", folders: [app.keys.fa, app.keys.sp] });
    const g = await app.access.createToken({ owner: OWNER, folders: [app.keys.fa, app.keys.sp], write: [app.keys.sp] });
    if ("token" in g || "command" in g) throw new Error("a grant by identity was created with a token or command");
    app.tokens.g = { id: g.id, token: "" };
    await app.access.readerStatus(request(app, ADMIN(0), "/r/status"));   // the admin hash on record, as after a first page load
    return app;
  },
  act: (app, a) => track(app, perform(app, a)),
  // Requests of one round arrive a few seeded hops apart, not all in one tick.
  round: (app, actions) => Promise.all(actions.map((a) => track(app, (async () => { await app.archil.hops(); await app.archil.hops(); return perform(app, a); })()))),
  async settle(app) {
    for (let i = 0; i < 200 && app.pending.size; i++) { await Promise.allSettled([...app.pending]); await new Promise((r) => setTimeout(r, 0)); }
    for (let i = 0; i < 20; i++) await new Promise((r) => setTimeout(r, 0));
    // A reconcile kicked by an action can outlive it; quiet is when both have finished (their closing sync done).
    for (let i = 0; i < 2000 && (app.credRec.busy || app.folderRec.busy); i++) await new Promise((r) => setTimeout(r, 0));
    // Quiet also means: alarms have run, with Archil healthy, until nothing is left. Before that, the alarm must
    // follow the rows: set while any part is due (work left is always due), never later than the earliest due
    // time, and not set when nothing is due.
    const now = Date.now() + app.offset, w = workLeft(app), due = app.wake.due(now);
    if (w && due === null) app.unarmed.push(`work left that no part reports as due: ${w}`);
    if (due !== null && (app.alarm === null || app.alarm > due + 50)) app.unarmed.push(`due at +${due - now} ms but the alarm is ${app.alarm === null ? "not set" : `at +${app.alarm - now} ms`}${w ? ` (${w})` : ""}`);
    if (due === null && app.alarm !== null) app.unarmed.push(`nothing is due but an alarm is set`);
    app.archil.faults = [];
    app.archil.landLate();      // a lost create lands well within its pending window (the fetch timeout bounds it)
    jump(app, 3 * 60_000);   // past every pending window (a lost answer's row is looked up again until then)
    for (let i = 0; i < 10 && workLeft(app); i++) { app.wake.fired(); app.alarm = null; await Promise.all([app.credRec.run(), app.folderRec.run()]); }
  },
  observe(app) {
    return {
      expiredHolding: (app.sql.exec(`SELECT DISTINCT c.token_id AS t, c.session AS s FROM ac_creds c JOIN ac_session_names n ON c.token_id = n.token_id AND c.session = n.session WHERE c.ident != '' AND n.expires_at IS NOT NULL AND n.expires_at <= ?`, Date.now() + app.offset).toArray() as any[]).map((r) => `${r.t}|${r.s}`),
      users: app.archil.users.map((u) => ({ ...u })),
      disks: [...app.archil.disks].sort().map((id) => ({ id, name: app.archil.names.get(id) ?? "" })),
      tokens: (app.sql.exec(`SELECT * FROM ac_tokens`).toArray() as any[]).map((t) => ({ id: t.id, name: t.name, folders: JSON.parse(t.folders),
        // An environment token is revoked when its grant is.
        status: t.purge ? "purged" : t.revoked_at || (t.parent && (app.sql.exec(`SELECT revoked_at FROM ac_tokens WHERE id = ?`, t.parent).toArray()[0] as any)?.revoked_at) ? "revoked" : "active" })),
      folders: app.folders.rows().map((r) => ({ key: r.key, kind: r.kind, disk: r.disk_id, diskName: r.disk_name, removing: r.removing })),
      creds: app.sql.exec(`SELECT token_id, session, folder_key, disk, ident, admin_hash, dead, mode, given FROM ac_creds`).toArray() as any[], replaced: [...app.replaced],
      misnamed: [...app.misnamed], adminEnded: [...app.adminEnded], endedHeld: [...app.endedHeld], keyViolations: [...app.keyViolations], keyLost: [...app.keyLost], staleLineages: [...app.staleLineages],
      endedLineages: [...app.endedLineages], replacedLineages: [...app.replacedLineages], unlisted: unlisted(app),
      codeUses: Object.fromEntries(Object.entries(app.codeUses).map(([k, v]) => [k, [...v]])), codeViolations: [...app.codeViolations], pairViolations: [...app.pairViolations], pairRules: pairRules(app),
      names: app.sql.exec(`SELECT token_id, session, lineage, ended, end_reason FROM ac_session_names`).toArray() as any[],
      machines: app.machines.map((m) => ({ tid: m.tid, inuse: m.inuse, held: [...m.held] })),
      said: app.sessions.flatMap(({ token, session }) => [...app.access.sessionStatus(token, session)].map(([key, writable]) => ({ token, session, key, writable }))),
      adminHash: sha256hex(ADMIN(app.adminGen)), violations: [...app.violations], unarmed: [...app.unarmed], flips: [...app.flips],
    };
  },
});

export default test<Act, State, { svc: typeof svc }>({
  id: "access-ledger",
  maxSteps: 12,
  concurrency: Number(process.env.TEAR_WIDTH ?? 2),
  hosts: { svc },
  state: () => ({ spaceGone: false, revokedDone: [], removedDone: [], genDone: 0, sentAfter: {}, seq: 0 }),
  choices(w): Choice<Act>[] {
    const n = w.state.seq;
    // TEAR_FOCUS_RENEW: only the moves of one machine renewing (connects, reconnects, lost answers, copies, alarms),
    // so a bug that needs several of them in a row is reached in a few hundred runs.
    // TEAR_FOCUS_CODES: only g's moves: codes minted, used (two machines at once, old codes, lost answers), renewals by
    // key, a revoke, and time past a code's end.
    const pairMoves = [choice<Act>({ op: "pair" }, 3), choice<Act>({ op: "pair", never: true }, 1), choice<Act>({ op: "approve", via: "agent" }, 3), choice<Act>({ op: "approve", via: "browser" }, 2),
      choice<Act>({ op: "approve", via: "agent", subset: true }, 2), choice<Act>({ op: "approve", via: "browser", subset: true }, 2), choice<Act>({ op: "approve", via: "agent", old: true }, 1),
      choice<Act>({ op: "connect", who: "p", n, pair: "new" }, 5), choice<Act>({ op: "connect", who: "p", n, pair: "old" }, 1), choice<Act>({ op: "connect", who: "p", n, pair: "never" }, 1),
      choice<Act>({ op: "connect", who: "p", n, pair: "new", lost: true }, 2), choice<Act>({ op: "connect", who: "p", n, pair: "new", again: true }, 1), choice<Act>({ op: "reconnect", who: "p", n }, 4)];
    // TEAR_FOCUS_PAIR: only pairing's moves, with g revoked, time passing and lost answers.
    if (process.env.TEAR_FOCUS_PAIR) return [...pairMoves, choice<Act>({ op: "revoke", who: "g" }, 1), choice<Act>({ op: "advance", ms: 11 * 60_000 }, 2), choice<Act>({ op: "advance", ms: 16 * 60_000 }, 1),
      choice<Act>({ op: "alarm" }, 1), choice<Act>({ op: "fault", kind: "post-lost" }, 1), choice<Act>({ op: "restart" }, 1), choice<Act>({ op: "remove", folder: "fa" }, 1), choice<Act>({ op: "readd", folder: "fa" }, 1)];
    if (process.env.TEAR_FOCUS_CODES) return [
      choice<Act>({ op: "mint" }, 3), choice<Act>({ op: "connect", who: "g", n, code: "new" }, 5), choice<Act>({ op: "connect", who: "g", n, code: "old" }, 2),
      choice<Act>({ op: "connect", who: "g", n, code: "new", lost: true }, 2), choice<Act>({ op: "connect", who: "g", n, code: "new", giveup: true }, 1),
      choice<Act>({ op: "connect", who: "g", n, code: "new", again: true }, 1), choice<Act>({ op: "reconnect", who: "g", n }, 3),
      choice<Act>({ op: "revoke", who: "g" }, 1), choice<Act>({ op: "advance", ms: 16 * 60_000 }, 1), choice<Act>({ op: "advance", ms: 11 * 60_000 }, 1),
      choice<Act>({ op: "alarm" }, 1), choice<Act>({ op: "fault", kind: "post-lost" }, 1), choice<Act>({ op: "restart" }, 1),
      choice<Act>({ op: "envmint" }, 3), choice<Act>({ op: "connect", who: "e", n }, 4), choice<Act>({ op: "connect", who: "e", n, lost: true }, 1), choice<Act>({ op: "envrefresh" }, 2),
      choice<Act>({ op: "connect-stale", n }, 2), choice<Act>({ op: "revoke", who: "e" }, 1)];
    if (process.env.TEAR_FOCUS_RENEW) return [
      choice<Act>({ op: "connect", who: "r1", n }, 3), choice<Act>({ op: "connect", who: "r1", n, again: true, giveup: true }, 1),
      choice<Act>({ op: "reconnect", who: "r1", n }, 4), choice<Act>({ op: "reconnect", who: "r1", n, lost: true }, 3), choice<Act>({ op: "reconnect", who: "r1", n, giveup: true }, 2),
      choice<Act>({ op: "copy", who: "r1" }, 1), choice<Act>({ op: "reconnect", who: "thief", n }, 2), choice<Act>({ op: "alarm" }, 1),
      choice<Act>({ op: "advance", ms: 11 * 60_000 }, 2), choice<Act>({ op: "advance", ms: 31 * 24 * 3600_000 }, 1),
      // The machine's owner runs the token command again, and the admin Ends the machine (by its current or an older name).
      choice<Act>({ op: "connect", who: "r1", n, again: true }, 2), choice<Act>({ op: "endsession", who: "r1" }, 1), choice<Act>({ op: "endsession", who: "r1", old: true }, 1)];
    return [
      choice<Act>({ op: "connect", who: "r1", n }, 9), ...(process.env.TEAR_NO_AGAIN ? [] : [choice<Act>({ op: "connect", who: "r1", n, again: true }, 4),
        choice<Act>({ op: "connect", who: "r1", n, again: true, lost: true }, 2), choice<Act>({ op: "release", who: "r1" }, 2), choice<Act>({ op: "endsession", who: "r1" }, 3), choice<Act>({ op: "endsession", who: "r1", old: true }, 2),
        choice<Act>({ op: "keystatus", who: "r1", n }, 3), choice<Act>({ op: "keystatus", who: "admin", n }, 2), choice<Act>({ op: "keyrelease", who: "r1" }, 2), choice<Act>({ op: "keyrelease", who: "r1", others: true }, 1),
        choice<Act>({ op: "reconnect", who: "r1", n }, 6), choice<Act>({ op: "reconnect", who: "r1", n, lost: true }, 2), choice<Act>({ op: "reconnect", who: "r1", n, giveup: true }, 2),
        choice<Act>({ op: "reconnect", who: "admin", n }, 2), choice<Act>({ op: "copy", who: "r1" }, 1), choice<Act>({ op: "reconnect", who: "thief", n }, 2), choice<Act>({ op: "reuse", who: "r1" }, 1),
        choice<Act>({ op: "connect", who: "r1", n, again: true, giveup: true }, 3)]), choice<Act>({ op: "restart" }, 2), choice<Act>({ op: "connect", who: "r2", n }, 3),
      choice<Act>({ op: "connect", who: "admin", n }, 6), choice<Act>({ op: "connect", who: "admin-old", n }, 3),
      ...(process.env.TEAR_NO_CODES ? [] : [choice<Act>({ op: "mint" }, 4), choice<Act>({ op: "connect", who: "g", n, code: "new" }, 5), choice<Act>({ op: "connect", who: "g", n, code: "old" }, 2),
        choice<Act>({ op: "connect", who: "g", n, code: "new", lost: true }, 2), choice<Act>({ op: "connect", who: "g", n, code: "new", again: true }, 1),
        choice<Act>({ op: "reconnect", who: "g", n }, 3), choice<Act>({ op: "revoke", who: "g" }, 2), choice<Act>({ op: "advance", ms: 16 * 60_000 }, 1),
        choice<Act>({ op: "envmint" }, 3), choice<Act>({ op: "connect", who: "e", n }, 4), choice<Act>({ op: "connect", who: "e", n, again: true }, 1), choice<Act>({ op: "envrefresh" }, 2),
        choice<Act>({ op: "connect-stale", n }, 2), choice<Act>({ op: "revoke", who: "e" }, 1)]),
      ...(process.env.TEAR_NO_PAIR ? [] : pairMoves),
      choice<Act>({ op: "revoke", who: "r1" }, 3), choice<Act>({ op: "revoke", who: "r2" }, 3),
      choice<Act>({ op: "remove", folder: "fa" }, 6), choice<Act>({ op: "remove", folder: "fb" }, 3),
      choice<Act>({ op: "readd", folder: "fa" }, 6), choice<Act>({ op: "readd", folder: "fb" }, 3),
      choice<Act>({ op: "rotate" }, 3), choice<Act>({ op: "disconnect" }, 1), choice<Act>({ op: "rmspace" }, 2), choice<Act>({ op: "removeall", n }, 2), choice<Act>({ op: "rmspace-unconfirmed" }, 1), choice<Act>({ op: "addspace" }, 2), choice<Act>({ op: "alarm" }, 3), choice<Act>({ op: "advance", ms: 11 * 60_000 }, 3), choice<Act>({ op: "advance", ms: 31 * 24 * 3600_000 }, 1),
      choice<Act>({ op: "fault", kind: "post-lost" }, 3), choice<Act>({ op: "fault", kind: "post-late" }, 3), choice<Act>({ op: "fault", kind: "delete-fails" }, 3),
    ];
  },
  act(w, a) {
    // Remember what had already replied when this connect was sent.
    if (a.op === "reconnect") w.state.sentAfter[`r${a.n}:${a.who}`] = { revoked: w.state.revokedDone.includes(a.who === "thief" ? "r1" : a.who === "p" ? "g" : a.who), gen: w.state.genDone, removed: [...w.state.removedDone] };
    if (a.op === "keystatus") w.state.sentAfter[`k${a.n}:${a.who}`] = { revoked: w.state.revokedDone.includes(a.who), gen: w.state.genDone, removed: [] };
    if (a.op === "connect") w.state.sentAfter[`${a.n}:${a.who}`] = { revoked: w.state.revokedDone.includes(a.who) || ((a.who === "e" || a.who === "p") && w.state.revokedDone.includes("g")), gen: w.state.genDone, removed: [...w.state.removedDone] };
    w.state.seq += 1;
    w.hosts.svc.send(a);
  },
  reply(w, sent, reply) {
    const a = sent.action as Act, r = reply as Reply;
    if (a.op === "revoke" && r.ok && !w.state.revokedDone.includes(a.who)) w.state.revokedDone.push(a.who);
    if (a.op === "rotate" && r.ok) w.state.genDone += 1;
    if (a.op === "rmspace" || a.op === "addspace" || a.op === "removeall") w.state.spaceGone = true;
    if (a.op === "removeall" && r.ok) for (const f of ["fa", "fb"] as const) if (!w.state.removedDone.includes(f)) w.state.removedDone.push(f);
    if (a.op === "rmspace-unconfirmed") assert(!r.ok || w.state.spaceGone, "space-needs-its-name", "a shared space was deleted with no name typed");   // the space r1 and r2 were given is gone (a re-add is a new one)
    if (a.op === "remove" && r.ok && !w.state.removedDone.includes(a.folder)) w.state.removedDone.push(a.folder);
    if (a.op === "reconnect") {
      // A reconnect is a connect: the same rules about what had replied before it was sent.
      const before = w.state.sentAfter[`r${a.n}:${a.who}`];
      delete w.state.sentAfter[`r${a.n}:${a.who}`];
      if (r.ok && r.session && before) {
        assert(!before.revoked, "no-connect-after-revoke-replied", `${a.who} reconnected by key although its token's revoke had replied before the request was sent`);
        if (a.who !== "admin") for (const k of r.folders ?? []) assert(!before.removed.some((f) => k.startsWith(f + "-")), "no-removed-folder-in-reply", `${a.who} got ${k} by key although its removal had replied before the request was sent`);
        if (a.who === "admin") assert(r.gen! >= before.gen, "no-connect-after-rotation-replied", `an admin machine from admin token #${r.gen} reconnected by key although rotation #${before.gen} had replied before it was sent`);
        for (const k of r.writable ?? []) assert(!/^f[ab]-/.test(k), "drive-folders-read-only", `${a.who} got write access to Drive folder ${k} by key`);
      }
    }
    if (a.op === "keystatus") {
      // A key is its token for one session: once the token's revoke (or, for an admin machine, a rotation past the
      // admin token it connected with) has replied, a status by that key sent later is refused.
      const before = w.state.sentAfter[`k${a.n}:${a.who}`];
      delete w.state.sentAfter[`k${a.n}:${a.who}`];
      const said = (r as any).said;
      if (r.ok && said && before) {
        assert(!before.revoked, "token-rules-apply-to-keys", `r1's key was answered (${said}) although its revoke had replied before the request was sent`);
        if (a.who === "admin") assert((r as any).gen >= before.gen, "token-rules-apply-to-keys", `an admin machine's key from admin token #${(r as any).gen} was answered although rotation #${before.gen} had replied before it was sent`);
      }
    }
    if (a.op === "reuse") assert(!(r.ok && r.session && (r as any).known), "session-names-used-once", `a connect naming a session the service had recorded was handed it again: ${JSON.stringify(r)}`);
    if (a.op === "connect") {
      const before = w.state.sentAfter[`${a.n}:${a.who}`];
      delete w.state.sentAfter[`${a.n}:${a.who}`];
      if (r.ok && before) {
        assert(!before.revoked, "no-connect-after-revoke-replied", `${a.who} connected although its revoke had replied before the request was sent`);
        // A removed folder never comes back to a token (a re-add starts with no readers), so once its removal has
        // replied no connect sent later may hand it out.
        if (!a.who.startsWith("admin")) for (const k of r.folders ?? []) assert(!before.removed.some((f) => k.startsWith(f + "-")), "no-removed-folder-in-reply", `${a.who} got ${k} although its removal had replied before the request was sent`);
        // Writes: only a shared space, only for a token given write (r1) or the admin; Drive folders never.
        for (const k of r.writable ?? []) {
          assert(!/^f[ab]-/.test(k), "drive-folders-read-only", `${a.who} got write access to Drive folder ${k}`);
          assert(a.who !== "r2", "write-only-if-granted", `r2, a read-only token, got write access to ${k}`);
        }
        if (a.who === "admin-old") assert(r.gen! >= before.gen, "no-connect-after-rotation-replied", `an admin connect with token #${r.gen} succeeded although rotation #${before.gen} had replied before it was sent`);
      }
    }
  },
  check(w) {
    const s = w.snapshots.svc;
    for (const v of s.violations) assert(false, "ledger-before-resource", v);
    for (const u of s.unarmed) assert(false, "alarm-follows-rows", u);
    // A session's life: past it, nothing of it is left at quiet; and Archil itself ends every user it was made with.
    for (const x of s.expiredHolding) assert(false, "expired-session-holds-nothing", `session ${x} is past its life but still has credential rows at quiet`);
    for (const u of s.users) assert(typeof u.expiresAt === "number" && u.expiresAt > u.createdAt! && u.expiresAt - u.createdAt! <= SESSION_MS_MODEL + 1000,
      "archil-user-expires", `Archil user ${u.nickname} expires ${u.expiresAt == null ? "never" : `${Math.round((u.expiresAt - u.createdAt!) / 1000)} s after it was made`}`);
    for (const f of s.flips) assert(false, "ended-is-final", f);
    for (const v of s.misnamed) assert(false, "session-named-by-machine", v);
    for (const v of s.endedHeld) assert(false, "admin-ended-session-ends", v);
    for (const v of s.keyViolations) assert(false, "keys-speak-for-their-session-only", v);
    for (const v of s.keyLost) assert(false, "machine-keeps-a-key", v);
    // One-time codes: each hands out at most one session (two machines racing on it included); an expired one none.
    for (const [c, ss] of Object.entries(s.codeUses)) assert(ss.length <= 1, "one-session-per-code", `a code was handed out ${ss.length} times: sessions ${ss.join(", ")} (${c.slice(0, 8)}…)`);
    for (const v of s.codeViolations) assert(false, "code-limits-connecting-only", v);
    for (const v of s.pairViolations) assert(false, "pairing-as-approved", v);
    for (const v of s.pairRules) assert(false, "pairing-rules-kept", v);
    // A lineage is one machine's access renewed over time: at most one of its sessions holds anything at quiet, and
    // none once a stale key (a copy used) ended it.
    const lin = new Map(s.names.map((n) => [`${n.token_id}|${n.session}`, `${n.token_id}|${n.lineage ?? n.session}`]));
    const holding = new Map<string, Set<string>>();
    for (const c of s.creds) { const l = lin.get(`${c.token_id}|${c.session}`) ?? `${c.token_id}|${c.session}`; (holding.get(l) ?? holding.set(l, new Set()).get(l)!).add(c.session); }
    for (const [l, ss] of holding) {
      assert(ss.size <= 1, "one-live-session-per-lineage", `lineage ${l} has ${ss.size} sessions holding credentials at quiet: ${[...ss].join(", ")}`);
      assert(!s.staleLineages.includes(l), "stale-key-ends-lineage", `lineage ${l} was ended by a stale key but session(s) ${[...ss].join(", ")} still hold credentials`);
      assert(!s.endedLineages.includes(l), "admin-ended-session-ends", `the admin ended machine ${l} but session(s) ${[...ss].join(", ")} of it still hold credentials`);
      assert(!s.replacedLineages.includes(l), "replaced-machine-ends", `machine ${l} was replaced by a later run on it but session(s) ${[...ss].join(", ")} of it still hold credentials`);
    }
    // What can still be renewed is what the admin can see, and End.
    for (const u of s.unlisted) assert(false, "admin-sees-every-renewable-machine", u);
    for (const c of s.creds) assert(!s.adminEnded.includes(`${c.token_id}|${c.session}`), "admin-ended-session-ends", `session ${c.session} of ${c.token_id} was ended by the admin but still holds ${c.folder_key} at quiet`);
    const live = s.folders.filter((f) => !f.removing);
    assert(s.folders.every((f) => !f.removing), "removals-finish", `folders still being removed at quiet: ${JSON.stringify(s.folders.filter((f) => f.removing))}`);
    // Users <-> rows, one to one; nothing pending at quiet.
    for (const u of s.users) {
      if (u.disk === SHARED) continue;
      assert(nick.parse(u.nickname) !== null, "audit-knows-our-users", `Archil user ${u.nickname} would never be found by the hourly audit`);
      const rows = s.creds.filter((c) => c.disk === u.disk && c.ident === u.ident);
      assert(rows.length === 1, "user-has-one-row", `Archil user ${u.ident} (${u.nickname}) on ${u.disk} has ${rows.length} rows`);
    }
    // Every session that holds anything is known to a machine: in use there, or held to be ended by its next run.
    const known = new Set(s.machines.flatMap((m) => [...(m.inuse ? [m.inuse] : []), ...m.held].map((x) => `${m.tid}|${x}`)));
    for (const c of s.creds) assert(!!c.dead || known.has(`${c.token_id}|${c.session}`), "every-session-has-a-holder",
      `session ${c.session} of ${c.token_id} holds ${c.folder_key} but no machine knows it (an answer was lost, or a machine forgot it)`);
    for (const c of s.creds) {
      // Every credential at quiet was handed out to someone: one made by a connect that died (a restart mid-connect)
      // and never handed out has no holder, so it must not live on.
      assert(c.given > 0, "every-credential-handed-out", `credential ${c.ident} of ${c.token_id} (session ${c.session}) was never handed out but still exists`);
      assert(!s.replaced.includes(`${c.token_id}|${c.session}`), "replaced-session-ends", `session ${c.session} of ${c.token_id} was replaced by a later connect but still holds ${c.folder_key}`);
      assert(c.ident !== "", "nothing-pending-at-quiet", `credential row for ${c.token_id} on ${c.disk} is still pending`);
      assert(s.users.some((u) => u.disk === c.disk && u.ident === c.ident), "row-has-user", `row ${c.ident} on ${c.disk} has no Archil user`);
      // Justified, recomputed here from the snapshot.
      const f = live.find((x) => x.key === c.folder_key);
      assert(!!f && f.disk === c.disk, "credential-folder-live", `credential ${c.ident} is on ${c.disk}, not a live folder's disk`);
      if (c.token_id === "admin") assert(c.admin_hash === s.adminHash, "no-access-after-admin-token-replaced", `admin credential ${c.ident} was made for a replaced admin token`);
      else {
        const t = s.tokens.find((x) => x.id === c.token_id);
        assert(t?.status === "active", "no-access-after-revoke", `credential ${c.ident} reads for token ${t?.name ?? c.token_id}, which is ${t?.status ?? "gone"}`);
        assert(!!t && t.folders.includes(c.folder_key), "credential-granted", `credential ${c.ident} is for ${c.folder_key}, which token ${t?.name} no longer lists`);
      }
    }
    // Disks <-> folders, one to one; a folder's disk name is not pending at quiet.
    for (const [id, name] of FOREIGN) assert(s.disks.some((d) => d.id === id), "foreign-disks-untouched", `disk ${name}, not this object's, was deleted`);
    for (const d of s.disks) {
      if (d.id === SHARED || FOREIGN.some(([id]) => id === d.id)) continue;
      const owners = s.folders.filter((f) => f.disk === d.id);
      assert(owners.length === 1, "disk-has-one-folder", `Archil disk ${d.id} (${d.name}) belongs to ${owners.length} folders (folders: ${JSON.stringify(s.folders)})`);
    }
    for (const f of live) assert(!(f.diskName && !f.disk && s.disks.some((d) => d.name === f.diskName)), "pending-disk-adopted", `folder ${f.key}'s disk ${f.diskName} exists but is not on its row`);
    // Shared spaces. A live folder's disk exists (a space's files are nowhere else). An Archil user is writable
    // exactly when its row says rw, and never on a Drive folder's disk.
    for (const f of live) if (f.disk) assert(s.disks.some((d) => d.id === f.disk), "live-folder-has-disk", `folder ${f.key} (${f.kind}) is live but its disk ${f.disk} is gone`);
    for (const u of s.users) {
      const f = s.folders.find((x) => x.disk === u.disk), c = s.creds.find((x) => x.ident === u.ident && x.disk === u.disk);
      if (f?.kind !== "space") assert(u.readOnly !== false, "drive-disks-read-only", `Archil user ${u.nickname} can write to Drive folder ${f?.key ?? u.disk}`);
      if (c) assert((c.mode === "rw") === (u.readOnly === false), "archil-mode-matches-row", `Archil user ${u.nickname} is ${u.readOnly === false ? "writable" : "read-only"} but its row says ${c.mode}`);
    }
    // Disconnecting Google ends Drive folders only: the space r1 and r2 were given, and their access to it, stay.
    if (!w.state.spaceGone) {
      const sp = s.folders.find((f) => f.kind === "space");
      assert(!!sp && !sp.removing, "disconnect-keeps-spaces", `the shared space is ${sp ? "being removed" : "gone"} although nobody deleted it`);
      // A purged token is deleted outright once its credentials are gone, so "still there" is the check.
      for (const n of ["r1", "r2"]) { const t = s.tokens.find((x) => x.name === n); assert(!!t && t.status !== "purged", "disconnect-keeps-spaces", `token ${n} was ${t ? "marked for deletion" : "deleted"} although it still has the shared space`); }
    }
    // What a reader's guard is told about its own session is what Archil has: a folder said to be held has that
    // session's user, writable exactly when said so. (A guard told "you may write" while the user is gone would let
    // that machine's saves vanish unseen.)
    for (const x of s.said) {
      const c = s.creds.find((r) => r.token_id === x.token && r.session === x.session && r.folder_key === x.key && r.ident);
      const u = c && s.users.find((v) => v.disk === c.disk && v.ident === c.ident);
      assert(!!u, "status-matches-credentials", `session ${x.session} of ${x.token} is told it holds ${x.key}, but it has no Archil user there`);
      if (u) assert((u.readOnly === false) === x.writable, "status-matches-credentials", `session ${x.session} is told ${x.writable ? "it may write" : "read-only"} on ${x.key}, but its Archil user is ${u.readOnly === false ? "writable" : "read-only"}`);
    }
    // And a session told nothing about a folder holds no user there (the reverse: nothing kept that status denies).
    for (const c of s.creds) if (c.ident && c.session) assert(s.said.some((x) => x.token === c.token_id && x.session === c.session && x.key === c.folder_key), "status-matches-credentials", `credential ${c.ident} exists but its session is told it holds nothing on ${c.folder_key}`);
    // Each token holds at most its newest sessionsPerToken (2 here) sessions' users.
    for (const t of new Set(s.creds.map((c) => c.token_id))) {
      const n = new Set(s.creds.filter((c) => c.token_id === t).map((c) => c.session)).size;
      assert(n <= 2, "session-limit", `token ${t} holds ${n} sessions' credentials, more than the limit of 2`);
    }
    // No token lists a folder that is not live.
    for (const t of s.tokens) for (const k of t.folders) assert(live.some((f) => f.key === k), "token-lists-live-folders", `token ${t.name} lists ${k}, which is not a live folder`);
  },
});
