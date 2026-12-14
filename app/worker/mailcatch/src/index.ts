/**
 * drive2disk-mailcatch: the receiving end of the alert proof (results/alerts-prod.md).
 *  - email(): Email Routing hands it mail sent to the QA address. It keeps the sender, recipient, subject, the FIRST
 *    Authentication-Results field (added by Cloudflare's MX, authserv-id mx.cloudflare.net) and the start of the text.
 *  - POST /hook: a drive2disk webhook delivery, checked as Standard Webhooks (HMAC-SHA256 over id.timestamp.body
 *    with HOOK_SECRET, timestamp within 5 minutes). Kept with the result of the check; answers 401 when it fails.
 *  - GET /mail, GET /hooks: what it holds, only with "Authorization: Bearer <READ_KEY>".
 * Everything is deleted after 24 hours. It never logs a header, a body or a secret.
 */
import { DurableObject } from "cloudflare:workers";

interface Env { BOX: DurableObjectNamespace<Box>; READ_KEY?: string; HOOK_SECRET?: string }
type Item = { at: number; [k: string]: unknown };
const DAY = 86_400_000;

export class Box extends DurableObject<Env> {
  async put(kind: "mail" | "hook", item: Item): Promise<void> {
    await this.ctx.storage.put(`${kind}:${String(item.at).padStart(15, "0")}:${crypto.randomUUID()}`, item);
    if (!(await this.ctx.storage.getAlarm())) await this.ctx.storage.setAlarm(Date.now() + DAY);
  }
  async list(kind: "mail" | "hook"): Promise<Item[]> {
    return [...(await this.ctx.storage.list<Item>({ prefix: `${kind}:` })).values()].filter((i) => Date.now() - i.at < DAY);
  }
  async alarm(): Promise<void> {
    const old = [...(await this.ctx.storage.list<Item>()).entries()].filter(([, i]) => Date.now() - i.at >= DAY).map(([k]) => k);
    if (old.length) await this.ctx.storage.delete(old);
    if ((await this.ctx.storage.list({ limit: 1 })).size) await this.ctx.storage.setAlarm(Date.now() + DAY);
  }
}

const box = (env: Env) => env.BOX.get(env.BOX.idFromName("box"));
const json = (o: unknown, status = 200) => new Response(JSON.stringify(o, null, 1), { status, headers: { "content-type": "application/json" } });

/** Header fields of a raw message, unfolded, in order. */
function headerFields(raw: string): [string, string][] {
  const head = raw.split(/\r?\n\r?\n/, 1)[0].replace(/\r?\n[ \t]+/g, " ");
  return head.split(/\r?\n/).map((l) => { const i = l.indexOf(":"); return [l.slice(0, i).trim().toLowerCase(), l.slice(i + 1).trim()] as [string, string]; }).filter(([k]) => k);
}

/** The first text/plain part's start (or the body's), decoded from quoted-printable or base64 when marked. */
function textStart(raw: string): string {
  const parts = raw.split(/\r?\n--[^\r\n]+\r?\n/);
  const pick = parts.find((p) => /content-type:\s*text\/plain/i.test(p.split(/\r?\n\r?\n/, 1)[0])) ?? raw;
  const [h, ...b] = pick.split(/\r?\n\r?\n/);
  let body = b.join("\n\n");
  if (/content-transfer-encoding:\s*base64/i.test(h)) { try { body = atob(body.replace(/\s+/g, "")); body = new TextDecoder().decode(Uint8Array.from(body, (c) => c.charCodeAt(0))); } catch { /* keep as is */ } }
  else if (/content-transfer-encoding:\s*quoted-printable/i.test(h)) {
    const bin = body.replace(/=\r?\n/g, "").replace(/=([0-9A-F]{2})/gi, (_, x) => String.fromCharCode(parseInt(x, 16)));
    body = new TextDecoder().decode(Uint8Array.from(bin, (c) => c.charCodeAt(0) & 255));
  }
  return body.slice(0, 4000);
}

function sameKey(a: string, b: string): boolean {
  const x = new TextEncoder().encode(a), y = new TextEncoder().encode(b);
  if (x.length !== y.length) return false;
  let d = 0; for (let i = 0; i < x.length; i++) d |= x[i] ^ y[i];
  return d === 0;
}

async function verifyHook(secret: string, h: Headers, body: string): Promise<string | null> {
  const id = h.get("webhook-id"), ts = h.get("webhook-timestamp"), sigs = h.get("webhook-signature");
  if (!id || !ts || !sigs) return "missing webhook headers";
  if (!/^\d+$/.test(ts) || Math.abs(Date.now() / 1000 - Number(ts)) > 300) return "timestamp more than 5 minutes off";
  const raw = Uint8Array.from(atob(secret.replace(/^whsec_/, "")), (c) => c.charCodeAt(0));
  const key = await crypto.subtle.importKey("raw", raw, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const want = btoa(String.fromCharCode(...new Uint8Array(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(`${id}.${ts}.${body}`)))));
  return sigs.split(" ").some((s) => { const [v, sig] = s.split(","); return v === "v1" && sameKey(sig ?? "", want); }) ? null : "bad signature";
}

export default {
  async email(message: ForwardableEmailMessage, env: Env): Promise<void> {
    const raw = (await new Response(message.raw).text()).slice(0, 512_000);
    const fields = headerFields(raw);
    const get = (n: string) => fields.find(([k]) => k === n)?.[1] ?? null;
    await box(env).put("mail", {
      at: Date.now(), from: message.from, to: message.to, size: message.rawSize,
      subject: get("subject"), header_from: get("from"), date: get("date"),
      authentication_results: get("authentication-results"),            // the first field: Cloudflare's MX adds it on top
      dkim_signing_domains: fields.filter(([k]) => k === "dkim-signature").map(([, v]) => /(?:^|;)\s*d=([^;\s]+)/.exec(v)?.[1] ?? null),
      text: textStart(raw),
    });
  },
  async fetch(req: Request, env: Env): Promise<Response> {
    const u = new URL(req.url);
    if (u.pathname === "/hook" && req.method === "POST") {
      if (!env.HOOK_SECRET) return json({ error: "receiver not configured" }, 503);
      const body = (await req.text()).slice(0, 256_000);
      const problem = await verifyHook(env.HOOK_SECRET, req.headers, body);
      let payload: unknown = null; try { payload = JSON.parse(body); } catch { /* recorded as null */ }
      await box(env).put("hook", { at: Date.now(), verified: !problem, problem, id: req.headers.get("webhook-id"),
        signatures: (req.headers.get("webhook-signature") ?? "").split(" ").filter(Boolean).length, user_agent: req.headers.get("user-agent"), payload });
      return problem ? json({ error: problem }, 401) : json({ ok: true });
    }
    if ((u.pathname === "/mail" || u.pathname === "/hooks") && req.method === "GET") {
      const auth = req.headers.get("authorization") ?? "";
      if (!env.READ_KEY || !sameKey(auth, `Bearer ${env.READ_KEY}`)) return json({ error: "unauthorized" }, 401);
      return json(await box(env).list(u.pathname === "/mail" ? "mail" : "hook"));
    }
    return new Response("Not found", { status: 404 });
  },
} satisfies ExportedHandler<Env>;
