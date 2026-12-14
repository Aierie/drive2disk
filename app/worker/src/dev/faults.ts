/** Test faults: Archil failing the way the Tear model's fake does, for the race tests against a test deploy
 *  (test/deployed-races.mjs). In memory, so a restart of the object ends them. Part of the test build only. */
import type { ArchilCall } from "../archil-api";

export type ArchilFault = "delete-fails" | "post-lost";
const faults = new Map<ArchilFault, number>();

export function setArchilFault(kind: ArchilFault | "clear", n = 1) { if (kind === "clear") faults.clear(); else faults.set(kind, n); }
function take(kind: ArchilFault) { const n = faults.get(kind) ?? 0; if (n > 0) faults.set(kind, n - 1); return n > 0; }
const faultError = (status: number, msg: string) => Object.assign(new Error(`Archil (test fault): ${msg}`), { status });

/** The Archil call, failing on demand: "delete-fails" fails the next n DELETEs before they are sent; "post-lost" lets
 *  the next n user creates succeed at Archil and then loses the answer. */
export function faultyArchil(inner: ArchilCall): ArchilCall {
  return async (apiKey, controlBase, method, path, body) => {
    if (method === "DELETE" && take("delete-fails")) throw faultError(503, "delete failed");
    const lost = method === "POST" && /\/users$/.test(path) && take("post-lost");
    const r = await inner(apiKey, controlBase, method, path, body);
    if (lost) throw faultError(500, "the user was created but the answer is lost");
    return r;
  };
}
