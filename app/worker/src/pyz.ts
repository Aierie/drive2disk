/**
 * drive2disk.pyz on the disk. The pyz (CLI, handlers, index, Google adapter; built by drive2disk/tools/build_pyz.py
 * before every deploy, see package.json) is too big for a 100 KiB exec command, so the Worker writes it over Archil's
 * S3 API under a content-addressed name, once per new build, and extract.sh copies it into each store.
 */
import PYZ from "../../../drive2disk/dist/drive2disk.pyz";
import { s3BaseFor } from "./exec-client";

export interface PyzEnv { ARCHIL_API_KEY: string; ARCHIL_DISK_ID: string }

let cached: { rel: string; sha: string } | undefined;

async function digest(): Promise<string> {
  const h = new Uint8Array(await crypto.subtle.digest("SHA-256", PYZ));
  return [...h].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** The pyz's path relative to the disk root, written if this build is not on the disk yet (kv remembers it). */
export async function ensurePyz(env: PyzEnv, controlBase: string, toolsDir: string,
  kvGet: <T>(k: string) => T | undefined, kvSet: (k: string, v: unknown) => void): Promise<string> {
  if (!cached) {
    const sha = await digest();
    cached = { sha, rel: `${toolsDir.replace(/\/$/, "")}/drive2disk-${sha.slice(0, 16)}.pyz` };
  }
  if (kvGet<string>("pyz:rel") === cached.rel) return cached.rel;
  const url = `${s3BaseFor(controlBase)}/${env.ARCHIL_DISK_ID}/${cached.rel.split("/").map(encodeURIComponent).join("/")}`;
  for (let i = 0; ; i++) {
    const r = await fetch(url, { method: "PUT", headers: { authorization: `Bearer ${env.ARCHIL_API_KEY}`, "content-type": "application/zip" }, body: PYZ });
    if (r.ok) break;
    if (i >= 3 || (r.status !== 409 && r.status < 500)) throw new Error(`S3 PUT drive2disk.pyz: HTTP ${r.status}`);
    await new Promise((ok) => setTimeout(ok, 250 * 4 ** i));
  }
  kvSet("pyz:rel", cached.rel);
  return cached.rel;
}

export const PYZ_BYTES = PYZ.byteLength;

/** The bundled pyz itself (for copying into a store that no sync has touched since this build). */
export function pyzBody(): ArrayBuffer { return PYZ; }

/** The first 16 hex digits of the bundled pyz's SHA-256: the name it gets on the disk (drive2disk-<this>.pyz). */
export async function pyzSha16(): Promise<string> {
  return (cached?.sha ?? await digest()).slice(0, 16);
}
