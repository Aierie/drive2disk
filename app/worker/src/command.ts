// Builds the exec command that ships vm/rc.sh and runs one subcommand, and parses its JSON-lines output.
// Injection strategy (as Spike C): the command contains constant shell plus base64 literals in single
// quotes; env values are restricted to a safe alphabet. Nothing from a provider is parsed as shell.

const B64_RE = /^[A-Za-z0-9+/=]*$/;
const ENV_VAL_RE = /^[A-Za-z0-9+/=._:-]*$/;

export function b64(input: string | Uint8Array): string {
  const bytes = typeof input === "string" ? new TextEncoder().encode(input) : input;
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}
export function unb64Text(s: string): string {
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return new TextDecoder().decode(out);
}
function q64(s: string): string {
  if (!B64_RE.test(s)) throw new Error("internal: non-base64 literal");
  return `'${s}'`;
}

export type RcEnv = Record<string, string>;

export function buildCommand(script: string, sub: string, args: string[], env: RcEnv): string {
  if (!/^[a-z]+$/.test(sub)) throw new Error("bad subcommand");
  const envs = Object.entries(env).map(([k, v]) => {
    if (!/^[A-Z_0-9]+$/.test(k) || !ENV_VAL_RE.test(v)) throw new Error(`bad env ${k}`);
    return `${k}='${v}'`;
  });
  const cmd = `printf '%s' ${q64(b64(script))} | base64 -d > /tmp/rc.sh && ${envs.join(" ")} bash /tmp/rc.sh ${sub} ${args.map((a) => q64(b64(a))).join(" ")}`;
  if (new TextEncoder().encode(cmd).length > 100 * 1024) throw new Error("exec: command exceeds 100 KiB");
  return cmd;
}

/** NUL-separated constant flags for EXTRA_B64. */
export function extra(flags: string[]): string {
  return b64(flags.map((f) => f + "\0").join(""));
}

export interface RcEvent { event?: string; msg?: string; object?: string; level?: string; size?: number; [k: string]: unknown }
export interface LsEntry { Path: string; Size: number; ModTime: string; Hashes?: { sha256?: string } }

export function parseEvents(stdout: string): RcEvent[] {
  const out: RcEvent[] = [];
  for (const l of stdout.split("\n")) {
    if (!l.trim()) continue;
    try { out.push(JSON.parse(l)); } catch { out.push({ event: "raw", raw: l }); }
  }
  return out;
}

export interface SyncSummary {
  rclone?: { exit: number; killed: number; ms: number; partials: number };
  copied: string[]; deleted: string[]; moved: { from: string; to: string }[]; errors: string[];
  combined: Record<string, string[]>; hashes: Map<string, { size: number; sha256?: string }>;
  error?: string; duplicates?: string[]; calls?: Record<string, number>; stats?: Record<string, unknown>; leak?: Record<string, unknown>;
}

/** Provider URLs in errors can carry account ids and signed download parameters: keep only the host. */
export function redactUrls(x: string): string {
  return x.replace(/(https?:\/\/[A-Za-z0-9.-]+)\/[^\s"]*/g, "$1/{redacted}");
}

export function summarize(ev: RcEvent[]): SyncSummary {
  const s: SyncSummary = { copied: [], deleted: [], moved: [], errors: [], combined: {}, hashes: new Map() };
  for (const e of ev) {
    if (e.event === "rclone") s.rclone = e as any;
    else if (e.event === "calls") s.calls = e.by as Record<string, number>;
    else if (e.event === "leak") s.leak = e as Record<string, unknown>;
    else if (e.event === "stats") s.stats = e as Record<string, unknown>;
    else if (e.event === "error") s.error = redactUrls(unb64Text(String(e.err ?? "")));
    else if (e.event === "c") (s.combined[String(e.s)] ??= []).push(unb64Text(String(e.p)));
    else if (e.event === "hashes") for (const f of (e.files as LsEntry[]) ?? []) s.hashes.set(f.Path, { size: f.Size, sha256: f.Hashes?.sha256 });
    else if (typeof e.msg === "string" && e.object !== undefined) {
      if (e.msg.startsWith("Copied")) s.copied.push(String(e.object));
      else if (e.msg === "Deleted") s.deleted.push(String(e.object));
      else if (e.msg.startsWith("Moved")) s.moved.push({ from: String(e.object), to: e.msg.replace(/^Moved \([^)]*\) to: /, "") });
      // Review fix: also "Duplicate directory found in source - ignoring"; and list each path once (rclone retries 3 times).
      else if (e.msg.startsWith("Duplicate object found") || e.msg.startsWith("Duplicate directory found")) { if (!(s.duplicates ??= []).includes(String(e.object))) s.duplicates.push(String(e.object)); }
      else if (e.level === "error") s.errors.push(redactUrls(`${e.object}: ${e.msg}`));
    } else if (e.level === "error" || e.level === "critical") s.errors.push(redactUrls(String(e.msg)));
  }
  return s;
}

/** Google's Drive quota units per call (developers.google.com/workspace/drive/api/guides/limits, read 9 Dec 2026,
 *  as relayed by the planner): metadata get 5, list 100, alt=media 200, export 200, getStartPageToken 5. */
export function driveUnits(calls: Record<string, number> | undefined): { units: number; byKind: Record<string, number> } {
  const byKind: Record<string, number> = {};
  let units = 0;
  for (const [k, n] of Object.entries(calls ?? {})) {
    let kind = "other", u = 0;
    if (!/googleapis\.com|google\.com/.test(k)) { kind = "non-google"; }
    else if (/\/export/.test(k) || /docs\.google\.com/.test(k)) { kind = "files.export"; u = 200; }
    else if (/alt=media/.test(k)) { kind = "files.get(alt=media)"; u = 200; }
    else if (/\/changes\/startPageToken/.test(k)) { kind = "changes.getStartPageToken"; u = 5; }
    else if (/\/changes/.test(k)) { kind = "changes.list"; u = 100; }
    else if (/^GET \S+ \/drive\/v3\/files$/.test(k)) { kind = "files.list"; u = 100; }
    else if (/^GET \S+ \/drive\/v3\/files\/\{id\}$/.test(k)) { kind = "files.get"; u = 5; }
    else if (/\/drive\/v3\/about/.test(k)) { kind = "about.get"; u = 5; }
    else if (/\/drive\/v3\/drives/.test(k)) { kind = "drives.list"; u = 100; }
    byKind[kind] = (byKind[kind] ?? 0) + n;
    units += u * n;
  }
  return { units, byKind };
}
