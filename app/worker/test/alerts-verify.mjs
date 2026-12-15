// How a receiver checks a drive2disk alert (Standard Webhooks). Node 18+, no dependencies.
// docs/how-to/set-up-alerts.md quotes this file; test/alerts-local.mjs uses it to check real deliveries.
import { createHmac, timingSafeEqual } from "node:crypto";

const seen = new Map(); // webhook-id -> when it was handled

/** secret: the whsec_... value shown once on the admin page. headers: lower-case names. body: the raw request body
 *  as a string, before any JSON parsing. Throws on a forged or stale delivery. Returns { payload, duplicate }:
 *  answer 2xx to a duplicate and do nothing (the same id comes again only when an earlier answer was lost). Call
 *  handled(id) once you have acted on it. */
export function verifyDrive2diskWebhook(secret, headers, body, now = Date.now()) {
  const id = headers["webhook-id"], ts = headers["webhook-timestamp"], sigs = headers["webhook-signature"];
  if (!id || !ts || !sigs) throw new Error("missing webhook headers");
  if (!/^\d+$/.test(ts) || Math.abs(now / 1000 - Number(ts)) > 300) throw new Error("timestamp more than 5 minutes off");
  const key = Buffer.from(secret.replace(/^whsec_/, ""), "base64");
  const want = createHmac("sha256", key).update(`${id}.${ts}.${body}`).digest();
  const ok = sigs.split(" ").some((s) => {
    const [v, sig] = s.split(",");
    const got = Buffer.from(sig ?? "", "base64");
    return v === "v1" && got.length === want.length && timingSafeEqual(got, want);
  });
  if (!ok) throw new Error("bad signature");
  for (const [k, t] of seen) if (now - t > 600_000) seen.delete(k);
  return { payload: JSON.parse(body), duplicate: seen.has(id), id };
}
export const handled = (id, now = Date.now()) => seen.set(id, now);
