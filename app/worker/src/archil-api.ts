import { ARCHIL_TIMEOUT_MS } from "./wake";

/** Archil control API calls made by the Worker (disks and disk users). The API key never leaves the Worker. */
/** The signature of archilApi: production uses it as is; a test build may wrap it (src/dev/faults.ts). */
export type ArchilCall = (apiKey: string, controlBase: string, method: string, path: string, body?: unknown) => Promise<any>;

export async function archilApi(apiKey: string, controlBase: string, method: string, path: string, body?: unknown): Promise<any> {
  for (let attempt = 0; ; attempt++) {
    const res = await fetch(controlBase + path, {
      method, body: body === undefined ? undefined : JSON.stringify(body),
      // A bound on every call: a hung create would otherwise keep its pending row in flight for good, and a create
      // could land after its pending window (PENDING_MS) had ended.
      signal: AbortSignal.timeout(ARCHIL_TIMEOUT_MS),
      headers: { authorization: `Bearer ${apiKey}`, "content-type": "application/json", accept: "application/json" },
    });
    const text = await res.text();
    let j: any; try { j = JSON.parse(text); } catch { j = undefined; }
    // A 5xx on a POST may mean "done, answer lost": retrying would make a second, unrecorded resource. The ledger
    // (ac_creds, ds_folders.disk_name) finds it by name instead. 429 means not done, so it is retried.
    if ((res.status === 429 || (res.status >= 500 && method !== "POST")) && attempt < 3) { await new Promise((ok) => setTimeout(ok, 500 * 2 ** attempt)); continue; }
    if (!res.ok || j?.success === false) {
      const err = new Error(`Archil ${method} ${path.replace(/\?.*$/, "")}: HTTP ${res.status} ${j?.error ?? j?.message ?? text.slice(0, 200)}`) as Error & { status?: number };
      err.status = res.status;
      throw err;
    }
    return j?.data ?? j;
  }
}
