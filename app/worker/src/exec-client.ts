// The Archil exec client: async start + long-poll, the 202 hand-off, cancel, conditional mounts and checkoutPaths, and
// per-call timing. It began as Spike C's client (spikes/c-exec in the hackathon repository).
//
// Wire facts used here, with sources:
//  [docs] POST /api/exec  {disks:{key:{disk,conditional?,readOnly?,subdirectory?}}, command, baseImage?, network?}
//         https://docs.archil.com/api-reference/serverless-execution/exec-multi.md
//  [sdk]  The same request also takes `timeoutSeconds` (default 300) and `async` (answer 202 at once), and a
//         synchronous request "waits up to 4.5 minutes for the result, then answers 202 with the exec's ID".
//         GET /api/exec/{execId}?wait=<s> long-polls the status; POST /api/exec/{execId}/cancel cancels.
//         ExecMount also takes conditional, checkoutPaths, queueMs.
//         Source: node_modules/@archildata/api-types/index.d.ts (0.0.111, shipped with disk@1.19.2) and
//         disk/dist/src-*.mjs completedExec(), which polls with wait=60 and >= 1 s between polls.

export type MountMode = "conditional" | "shared" | "checkout" | "readonly";

export interface ExecClientOptions {
  apiKey: string;
  controlBase: string; // https://control.green.us-east-1.aws.prod.archil.com
  diskId: string;
  mode: MountMode;
  /** checkoutPaths for mode "checkout", relative to the disk root (e.g. ["spike-c"]). */
  checkoutPaths?: string[];
  baseImage?: string;
  /** Egress policy (Developer plan+). Used for credential brokering of the Drive token. */
  network?: unknown;
  /** More disks in the same exec, each at /mnt/archil/<name> (e.g. a folder's own disk at /mnt/archil/f). */
  extraDisks?: Record<string, { disk: string; conditional?: boolean; readOnly?: boolean }>;
  fetch?: typeof fetch;
}

export interface ExecTiming { totalMs: number; queueMs: number; executeMs: number }
export interface ExecResult { exitCode: number; stdout: string; stderr: string; timing?: ExecTiming; execId?: string; clientMs: number }
export interface ExecStatus { execId: string; status: "running" | "stopping" | "completed" | "failed"; exitCode?: number;
  stdout?: string; stderr?: string; error?: string; executeMs?: number }

export class ExecHttpError extends Error {
  constructor(message: string, readonly status: number, readonly code?: string) { super(message); this.name = "ExecHttpError"; }
}

export interface ExecStats { calls: number; httpRequests: number; executeMs: number; queueMs: number; clientMs: number; log: string[] }

export class ExecClient {
  readonly mountBase: string;
  readonly stats: ExecStats = { calls: 0, httpRequests: 0, executeMs: 0, queueMs: 0, clientMs: 0, log: [] };
  private readonly f: typeof fetch;

  constructor(private readonly o: ExecClientOptions) {
    if (!o.apiKey) throw new Error("blocked: Worker has no ARCHIL_API_KEY secret (exec needs the Archil API key)");
    if (!/^dsk-[0-9a-f]{16}$/.test(o.diskId)) throw new Error("ExecClient: ARCHIL_DISK_ID must be dsk-<16 hex>");
    this.mountBase = o.mode === "shared" ? "/mnt/archil" : "/mnt/archil/d";
    this.f = o.fetch ?? ((...a) => fetch(...a));
  }

  private body(command: string, extra: Record<string, unknown>) {
    if (new TextEncoder().encode(command).length > 100 * 1024) throw new Error("exec: command exceeds 100 KiB [docs limit]");
    const vm = { ...(this.o.baseImage ? { baseImage: this.o.baseImage } : {}), ...(this.o.network ? { network: this.o.network } : {}) };
    if (this.o.mode === "shared") return { url: `/api/disks/${this.o.diskId}/exec`, json: { command, ...vm, ...extra } };
    const mount: Record<string, unknown> = { disk: this.o.diskId };
    if (this.o.mode === "conditional") mount.conditional = true;
    if (this.o.mode === "readonly") mount.readOnly = true;
    if (this.o.mode === "checkout") mount.checkoutPaths = this.o.checkoutPaths ?? [];
    return { url: "/api/exec", json: { disks: { d: mount, ...(this.o.extraDisks ?? {}) }, command, ...vm, ...extra } };
  }

  private async call(method: string, path: string, json?: unknown, signal?: AbortSignal): Promise<{ status: number; data: any }> {
    for (let attempt = 0; ; attempt++) {
      this.stats.httpRequests++;
      const res = await this.f(this.o.controlBase + path, {
        method,
        headers: { authorization: `Bearer ${this.o.apiKey}`, "content-type": "application/json", accept: "application/json" },
        body: json === undefined ? undefined : JSON.stringify(json),
        signal,
      });
      const text = await res.text();
      let parsed: any;
      try { parsed = JSON.parse(text); } catch { parsed = undefined; }
      // 429 = refused before running, so retrying is safe even for POST /exec. Nothing else is retried
      // for POST: a lost response could mean the command ran, and a sync manifest is not free to repeat
      // blindly (it is idempotent, but rename/remove are not).
      if (res.status === 429 && attempt < 4) {
        const ra = Number(res.headers.get("retry-after")) || 2 ** attempt;
        this.stats.log.push(`429 on ${path}, retry in ${ra}s`);
        await new Promise((r) => setTimeout(r, ra * 1000));
        continue;
      }
      if (!res.ok || parsed?.success !== true) {
        throw new ExecHttpError(`${method} ${path}: HTTP ${res.status} ${parsed?.code ?? ""} ${parsed?.error ?? text.slice(0, 300)}`.trim(),
          res.status, parsed?.code);
      }
      return { status: res.status, data: parsed.data };
    }
  }

  /** Synchronous exec (one HTTP request when the command ends within ~4.5 min; polls after a 202). */
  async run(command: string, opts: { timeoutSeconds?: number; signal?: AbortSignal } = {}): Promise<ExecResult> {
    const t0 = Date.now();
    this.stats.calls++;
    const { url, json } = this.body(command, opts.timeoutSeconds ? { timeoutSeconds: opts.timeoutSeconds } : {});
    const { data } = await this.call("POST", url, json, opts.signal);
    let r: ExecResult;
    if (data && typeof data.execId === "string" && data.exitCode === undefined) {
      r = await this.waitFor(data.execId, t0);
    } else {
      r = { exitCode: Number(data.exitCode), stdout: String(data.stdout ?? ""), stderr: String(data.stderr ?? ""), timing: data.timing, clientMs: Date.now() - t0 };
    }
    this.account(r);
    return r;
  }

  /** Async start: returns the execId immediately, so the DO can persist it before waiting. */
  async start(command: string, opts: { timeoutSeconds?: number } = {}): Promise<string> {
    this.stats.calls++;
    const { url, json } = this.body(command, { async: true, ...(opts.timeoutSeconds ? { timeoutSeconds: opts.timeoutSeconds } : {}) });
    const { data } = await this.call("POST", url, json);
    if (typeof data?.execId !== "string") throw new Error(`exec start: no execId in ${JSON.stringify(data).slice(0, 200)}`);
    return data.execId;
  }

  async status(execId: string, waitSeconds = 60): Promise<ExecStatus> {
    const { data } = await this.call("GET", `/api/exec/${encodeURIComponent(execId)}?wait=${waitSeconds}`);
    return data as ExecStatus;
  }

  async cancel(execId: string): Promise<ExecStatus> {
    const { data } = await this.call("POST", `/api/exec/${encodeURIComponent(execId)}/cancel`);
    return data as ExecStatus;
  }

  /** Long-poll until the exec ends (each poll <= 60 s, >= 1 s apart, like the SDK). */
  async waitFor(execId: string, t0 = Date.now(), maxMs = 360_000): Promise<ExecResult> {
    for (;;) {
      const polled = Date.now();
      const s = await this.status(execId, 60);
      if (s.status === "completed") {
        const totalMs = Date.now() - t0;
        return { exitCode: Number(s.exitCode), stdout: s.stdout ?? "", stderr: s.stderr ?? "", execId, clientMs: totalMs,
                 timing: { totalMs, executeMs: s.executeMs ?? 0, queueMs: Math.max(0, totalMs - (s.executeMs ?? 0)) } };
      }
      if (s.status === "failed") {
        // Timed out / cancelled / could not run: the result has no stdout per the schema, so the caller
        // must re-derive progress from the disk (the sync script is idempotent for exactly this reason).
        return { exitCode: -1, stdout: s.stdout ?? "", stderr: `exec failed: ${s.error ?? "unknown"}`, execId, clientMs: Date.now() - t0 };
      }
      if (Date.now() - t0 > maxMs) throw new Error(`exec ${execId} still ${s.status} after ${maxMs} ms`);
      const pause = 1000 - (Date.now() - polled);
      if (pause > 0) await new Promise((r) => setTimeout(r, pause));
    }
  }

  account(r: ExecResult) {
    this.stats.clientMs += r.clientMs;
    if (r.timing) { this.stats.executeMs += r.timing.executeMs ?? 0; this.stats.queueMs += r.timing.queueMs ?? 0; }
  }
}

export function controlBaseFor(region: string): string {
  const m: Record<string, string> = {
    "aws-us-east-1": "https://control.green.us-east-1.aws.prod.archil.com",
    "aws-us-west-2": "https://control.green.us-west-2.aws.prod.archil.com",
    "aws-eu-west-1": "https://control.green.eu-west-1.aws.prod.archil.com",
    "gcp-us-central1": "https://control.blue.us-central1.gcp.prod.archil.com",
  };
  const u = m[region];
  if (!u) throw new Error(`unknown ARCHIL_REGION ${region}`);
  return u;
}
/** [docs] S3 endpoint = control host with `control.` -> `s3.`; it accepts the API key as a bearer token. */
export function s3BaseFor(controlBase: string): string {
  return controlBase.replace("://control.", "://s3.");
}
