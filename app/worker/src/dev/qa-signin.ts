/**
 * QA ONLY: a second way to be signed in at /me, for an agent testing the service on its own. It is part of the test
 * build (src/dev/index.ts) and is not in the production Worker (src/index.ts).
 *
 * Why it exists: approving a machine's pairing happens only in a browser signed in through Cloudflare Access, which an
 * agent cannot complete by itself. With this module an agent can sign in as a QA identity and drive /me with a real
 * browser, so the person's own path is tested end to end.
 *
 * How it is fenced off:
 *  - It is off unless the Worker has a DS_QA_KEY secret of at least 32 characters. With no key (the normal state),
 *    POST /me/qa-signin answers 404, the same as any route that does not exist.
 *  - The caller must send that key in x-qa-key. The comparison is constant time, over SHA-256 digests.
 *  - Only addresses ending in @qa.drive2disk.invalid can be signed in. That domain cannot exist (RFC 2606), so no real
 *    person's grants can be reached: a QA identity sees only grants the admin made for that exact address.
 *  - The cookie it sets carries qa: true, and /me shows a QA banner while it is used.
 *  - Each sign-in is logged (the address only, never the key).
 *
 * Delete the secret when QA is done (`wrangler secret delete DS_QA_KEY`): the route goes back to 404.
 */

export const QA_DOMAIN = "@qa.drive2disk.invalid";
const QA_EMAIL_RE = /^[a-z0-9][a-z0-9._-]{0,40}@qa\.drive2disk\.invalid$/;

export interface QaEnv { DS_QA_KEY?: string; PUBLIC_BASE: string }

async function digest(s: string): Promise<Uint8Array> {
  return new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)));
}
async function sameKey(given: string, key: string): Promise<boolean> {
  const [a, b] = await Promise.all([digest(given), digest(key)]);
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a[i] ^ b[i];
  return d === 0;
}

/** POST /me/qa-signin {email}: a /me session for a QA identity, or 404 when QA sign-in is off or the key is wrong.
 *  Anything else under /me: null (not this route's). */
export async function qaSignin(req: Request, env: QaEnv, session: (email: string, flags: { qa?: boolean }) => Promise<string>): Promise<Response | null> {
  const mine = new URL(req.url).pathname === "/me/qa-signin";
  if (!mine) return null;
  const notFound = () => new Response("not found", { status: 404 });
  const key = env.DS_QA_KEY ?? "";
  if (key.length < 32 || req.method !== "POST") return notFound();
  if (!(await sameKey(req.headers.get("x-qa-key") ?? "", key))) return notFound();
  const body = (await req.json().catch(() => ({}))) as { email?: unknown };
  const email = String(body.email ?? "").trim().toLowerCase();
  if (!QA_EMAIL_RE.test(email))
    return Response.json({ error: `Only QA identities can be signed in here (an address ending in ${QA_DOMAIN}).` }, { status: 400 });
  console.log(JSON.stringify({ event: "qa-signin", email }));
  return new Response(JSON.stringify({ ok: true, email, qa: true, page: new URL("/me", env.PUBLIC_BASE).toString() }), {
    status: 200, headers: { "content-type": "application/json", "cache-control": "no-store", "set-cookie": await session(email, { qa: true }) },
  });
}
