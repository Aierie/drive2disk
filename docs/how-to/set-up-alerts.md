# Set up alerts

The service can tell you when something needs you, by email, by webhook, or both. The design and its reasons are in
[`results/alerts.md`](../../results/alerts.md). What each alert says, when it is sent, the webhook rules and a
delivery's exact form are in the [alerts reference](../reference/alerts.md).

## 1. Turn alerts on

1. On the admin page, open **Alerts**.
2. Type the email addresses, one per line (at most 10), and press **Save addresses**.
3. Optional: paste a webhook URL and press **Add webhook**. Copy the **signing secret**: it is shown once.
4. Press **Send a test**. The page shows, for each address and webhook, whether it got through.

**Open problems** at the top of the section lists what is failing now.

## 2. Make email work

Alert email goes through Cloudflare Email Service's `send_email` binding. It needs **no API key and no secret**: the
binding is the permission. Until it is set up, the Alerts section says **Email is not configured** and says what is
missing, and each address's test result says the same. An email alert is never dropped without a word.

1. In the Cloudflare dashboard, onboard a sending domain for Email Service (for example `alerts.example.com`).
2. On the **Workers Free** plan, Cloudflare only sends to **verified destination addresses**: verify each alert
   address in the dashboard. On **Workers Paid**, any address works.
3. Add the binding and the sender to `wrangler.jsonc`, then deploy:

   ```jsonc
   "send_email": [{ "name": "ALERT_EMAIL" }],
   "vars": { "DS_ALERT_FROM": "drive2disk <alerts@alerts.example.com>" }
   ```

An address Cloudflare will not send to shows its error on the page, for example `not sent: E_RECIPIENT_NOT_ALLOWED`.
Under `wrangler dev`, the binding is simulated: emails are written to local files, not sent.

## 3. Check every delivery on the receiver

**Check the signature before you trust anything in the body.** Anyone who learns the URL can post to it; only the
service holds the secret. The signature covers `webhook-id`, `webhook-timestamp` and the raw body. Refuse a timestamp
more than 5 minutes from your clock (replay). Use the `webhook-id` to recognise a delivery you have already handled.

In Node.js (the same file the service's own tests use, `app/worker/test/alerts-verify.mjs`):

```js
import { createHmac, timingSafeEqual } from "node:crypto";

const seen = new Map(); // webhook-id -> when it was handled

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
```

Pass the **raw** body, before any JSON parsing. Answer `401` when it throws. Answer `2xx` to a duplicate and do
nothing. Call `handled(id)` once you have acted. Any Standard Webhooks library (`standardwebhooks` for Python, Go,
Ruby, PHP, Java and others) verifies these deliveries too: give it the secret as shown.

## Rotate a webhook secret

Press **Rotate secret** on the webhook. The new secret is shown once. For the next 24 hours every delivery carries two
signatures, one with the old secret and one with the new, so the receiver keeps working whichever it holds. Put the
new secret in the receiver within that day; then the old one is deleted. If a secret leaked, rotate, update the
receiver at once, and **Remove** and add the webhook again if the old secret must stop at once.
