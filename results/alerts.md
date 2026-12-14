# Alerts: email and signed webhooks for sync failures

14 Dec 2026. Branch `drivesearch-alerts`. Design written before the code; the "As built" section at the end says
what was built and how it was tested. Tags: **[tested]** by unit or local tests; **[untested]** not run;
**[proven]** shown on a deployed service (nothing here is: this branch is not deployed).

## 1. What is worth an alert

The service already knows each folder's state (`ds_folders`: `queued`, `syncing`, `ready`, `error`, `removing`,
with `last_error`, `errors`, `job_started_at`) and the access ledger (`ac_creds`, `dead` rows waiting for Archil to
delete them). An alert is a **condition** computed from those rows on every alarm, not a log line. Built now:

| Condition | True when | Held for before it fires | Why |
|---|---|---|---|
| `google.reconnect_needed` | a Drive folder failed with Google's `invalid_grant` ("Google access expired or was removed") | 5 min | Every Drive folder stops syncing. The fix is one click (Connect Google). External Testing projects end consent every 7 days, so this one will happen. |
| `folder.sync_failing` | a Drive folder is in `error` | 15 min | The service retries with backoff (1, 2, 4 … 30 min); one failed round that the next round fixes is not worth a message. 15 min of `error` is two or three failed rounds. |
| `folder.stuck` | a folder has been `queued`/`syncing` for 3 h (since `job_started_at`, or `created_at` for a first sync) | none (the 3 h is the hold) | The 2,041-file folder took 7.3 min; 3 h means no progress, not a big folder. |
| `folder.removal_stuck` | a folder or space is being removed and the removal has an error | 30 min | Its disk and store are left behind, and are billed. |
| `access.cleanup_stuck` | credentials of ended machines or revoked tokens are still waiting for Archil to delete them | 30 min | **Security**: a machine the admin ended still has a working Archil credential. The reconciler normally deletes these in seconds. |

Each failing folder's reason is reported as a **category**, never the raw `last_error` (an rclone or extraction
error can carry a file name or path): "Google access expired or was removed", "the Drive folder was deleted or is no
longer shared", "Archil storage or VM error", "copying from Drive failed", "reading file text failed", or "sync
failed". Archil disk and credential errors surface through these two rows: as the category of a failing folder, and
as `access.cleanup_stuck`.

Left out for now, with the reason:

- **Machines that stopped checking in.** The service sees `seen_at` per session, but laptops sleep and sandboxes are
  thrown away. Without a per-machine "this one should always be up" flag it would alert every evening. Later: an
  "always on" tick per machine on the admin page, then alert on it after 30 min of silence.
- **Write-back (beta) failures.** The beta has its own status on each space; alert on it when it leaves beta.
- **The Worker itself being down.** An alert from inside the thing that is down cannot be sent. That needs an outside
  check (for example a health check on `/r/build` from Cloudflare or any uptime service).
- **Disk usage / quota.** Archil does not give the service a quota figure to compare against.

## 2. No noise

- **State changes only.** Each condition is a row (`al_conditions`) with `first_seen`, `fired_at`, `resolved`. A
  message goes out when a condition **fires** (held long enough) and when a fired one **resolves**. Nothing is sent
  while it stays the same, however many alarms run.
- **Quiet period.** The hold times above. A condition that clears before its hold ends never sends anything.
- **Dedupe.** One condition per folder per kind. Folders failing because Google's access ended are always folded into
  one `google.reconnect_needed` ("6 Drive folders") instead of six alerts with one cause.
- **Heartbeat.** While anyone is on the list, conditions are looked at at least every 5 minutes, even when no folder
  needs the alarm (every folder in error waiting for Google, for example).
- **One digest, not a storm.** Changes are gathered and sent at most once every 5 minutes, as one email per
  recipient and one delivery per webhook, listing every change. A condition that fired and resolved inside one
  window is sent as both, in order, so nothing is hidden.
- **Resolved messages.** "Recovered: <folder> is syncing again" in the next digest.
- **Flapping.** A condition that resolves and comes back starts its hold again, so it can fire at most once per hold.

## 3. Where the admin sets it up

A new **Alerts** section on the admin page (`/admin`, tab "Alerts"):

- **Email**: a list of addresses (at most 10), saved with one button. The page says whether email can be sent from
  this deployment ("Email is not configured: …" with the exact step if not).
- **Webhooks**: add a URL; the signing secret is shown **once**. Each webhook shows its host (not its path, which
  often is itself a secret), on/off, the last delivery and its HTTP status, and "Disabled after N failed
  deliveries" if it was turned off. Buttons: Rotate secret, Turn off/on, Remove.
- **Send a test**: sends a test message to every address and webhook now and shows each result.
- **Open problems**: the conditions that are firing now.

## 4. Email: Cloudflare's `send_email` binding, no API key

What a Worker can use today (Cloudflare docs, read 14 Dec 2026):

| Option | Setup | Credentials | Recipients |
|---|---|---|---|
| Cloudflare Email Service: `send_email` binding, `env.ALERT_EMAIL.send({ from, to, subject, text })` | Onboard a sending domain in the Cloudflare dashboard; add the binding to `wrangler.jsonc` | **None.** The binding is the permission | Workers Free: only verified destination addresses of the account. Workers Paid: any address. |
| A provider API (Resend, Postmark, SendGrid, Mailgun …) | Account, domain DNS, an API key | An API key in a Worker secret, sent on every call | Any address |

Chosen: **the binding**. It needs no secret, so there is no key to leak, rotate or put into `wrangler secret put`.
What the owner does once (nothing here is done by this branch: it changes the Cloudflare account):

1. In the Cloudflare dashboard, onboard a sending domain for Email Service (e.g. `alerts.<your domain>`).
2. On the Workers Free plan, verify each recipient address (Email → destination addresses). On Workers Paid, skip.
3. Add to `wrangler.jsonc`: `"send_email": [{ "name": "ALERT_EMAIL" }]` and the variable
   `"DS_ALERT_FROM": "drive2disk <alerts@alerts.your-domain>"`, then deploy.

**No secret is needed.** Until both the binding and `DS_ALERT_FROM` exist, the Alerts section says "Email is not
configured", the test button answers the same for each address, and a digest records that error on the page; it never
fails silently. Errors from the binding (e.g. `E_RECIPIENT_NOT_ALLOWED`, an unverified address on the Free plan) are
shown against that address. Under `wrangler dev`, the binding is simulated: emails are written to local files, not
sent.

## 5. Webhooks

Modelled on [Standard Webhooks](https://www.standardwebhooks.com/):

```text
POST <url>
content-type: application/json
user-agent: drive2disk-alerts/1
webhook-id: msg_<random>            same id on every retry of one message: receivers dedupe on it
webhook-timestamp: <unix seconds>   of this attempt
webhook-signature: v1,<base64 HMAC-SHA256(key, "<id>.<timestamp>.<body>")>   (two, space-separated, during a rotation)
```

The key is the base64 part of the secret `whsec_<base64 of 32 random bytes>`, decoded, as the spec says. Body:

```json
{"type":"alerts.digest","timestamp":"2026-12-14T10:00:00.000Z","data":{
  "service":"https://drive2disk.example.workers.dev","admin_url":"https://drive2disk.example.workers.dev/admin",
  "events":[{"type":"folder.sync_failing","status":"firing","folder":"Board packs","state":"error",
             "reason":"Archil storage or VM error","since":"2026-12-14T09:44:00.000Z","at":"2026-12-14T09:59:00.000Z"}]}}
```

Types: `alerts.digest`, `alerts.test`, `webhook.disabled` (to the other webhooks and the emails).

### Threat model

| Threat | How it is handled |
|---|---|
| **Forged deliveries** (anyone who learns the URL posts fake alerts) | Every delivery is signed with a per-webhook secret only the service and the receiver hold. The receiver checks the HMAC in constant time (snippet in the admin guide). |
| **Replay** (a captured delivery sent again later) | The timestamp is signed; receivers refuse anything more than 5 minutes old and remember `webhook-id`s they have seen for that long. |
| **SSRF / an admin pointing it at an internal service** | HTTPS only, port 443 only, no user:password in the URL. Refused hostnames: `localhost` and `*.localhost`, single-label names, `*.local`, `*.internal`, `*.lan`, `*.home.arpa`, `*.intranet`, `*.corp`, `metadata*`, and this service's own host. Refused IP literals (v4 and v6, including v4-mapped v6): private, loopback, link-local (incl. `169.254.169.254` metadata), CGNAT, multicast, reserved, unspecified, ULA `fc00::/7`, `fe80::/10`. The name is resolved over DNS-over-HTTPS (A and AAAA, following CNAMEs) when the webhook is added **and before every delivery**, and refused if any answer is such an address. Redirects are not followed (`redirect: "manual"`; a 3xx is a failure). The response body is never read into storage, the page or logs: only the status code, so the hook cannot be used to read an internal page. Residual: DNS rebinding between the check and the fetch; a Worker's `fetch` leaves from Cloudflare's network, not the owner's, and Cloudflare refuses Worker fetches to IP addresses, so an internal address is not reachable from there anyway. |
| **Secret leakage in logs** | The secret is returned once (create and rotate) and never again: the state API, page, logs and errors carry neither it nor the URL's path or query (only the host). Delivery errors are recorded as "HTTP 500", "timeout", "refused: …". No `console.log` of a URL, header or body. |
| **Secret at rest** | Stored in the Durable Object's SQLite (encrypted at rest by Cloudflare), next to Google's refresh token, because HMAC needs the key itself; a hash would not do. Rotation keeps the old secret for 24 h and signs with both, so receivers can switch without dropping a message; then the old one is deleted. |
| **Payload leakage** (alerts go to Slack, chat bridges, third parties) | The payload holds event type, folder title, state, a fixed reason category, times and the admin page's link. Never a token, key, Drive file ID, folder ID, file name or raw error. |
| **A slow or hostile receiver ties up the service** | 10 s timeout per attempt, response not read. Bounded retries: 6 attempts, at +1 min, 5 min, 30 min, 2 h, 6 h, then the message is dropped and the drop is shown. After 10 failed attempts in a row the webhook is turned off and the admin is told (page banner, emails, the other webhooks). |
| **A webhook URL as a way in** | Adding, rotating, testing and removing need the admin token or an admin sign-in, like the rest of `/admin/api/*`. At most 5 webhooks. |

## 6. How it fits the code

- `src/alerts.ts`: conditions from rows, the hold / digest / outbox state machine, email and webhook senders, the
  URL guard, Standard Webhooks signing. Pure functions (`sign`, `verify`, `checkUrl`, `conditions`) are unit-tested
  with `bun test`.
- The alarm (`src/index.ts`) calls `alerts.run()` after the folder tick; `alerts.wakeAt()` is one more source for
  `src/wake.ts`, so a hold ending or a retry falling due wakes the object even when no folder needs it.
- Tables `al_conditions`, `al_webhooks`, `al_outbox`, and `d_kv` keys `al:*`. No existing name is changed.

## As built (14 Dec 2026)

Commits on `drivesearch-alerts`, not deployed.

| Part | Where |
|---|---|
| Conditions, holds, digest, outbox, retries, auto-disable, email and webhook senders, URL guard, DNS check, signing | `app/worker/src/alerts.ts` |
| Alarm, wake source, routes `GET /admin/api/alerts`, `POST /admin/api/alerts/{emails,webhooks,test}`, `POST /admin/api/alerts/webhooks/:id/{rotate,enable,disable,remove}` | `src/index.ts`, rows in `src/routes.ts`, `docs/reference/http-routes.md` |
| Alerts section on the admin page (tab "Alerts") | `src/access-page.ts` |
| Admin guide, section 12, with the receiver snippet | `docs/admin-guide.md` |
| Receiver snippet as a file (the guide quotes it; the e2e runs it) | `test/alerts-verify.mjs` |

### Tests

| What | Result |
|---|---|
| Unit, `bun test test/alerts.test.ts`: the Standard Webhooks reference vector; verify (tamper, other id, wrong secret, stale timestamp, garbage, missing headers, two signatures); 37 URLs through the guard (decimal and hex IPv4, v4-mapped v6, NAT64, metadata, own host, ports, credentials, internal TLDs); ipBlocked / hostBlocked; DNS check (private answer among public ones, CNAME to an internal name, NXDOMAIN, resolver down: all refused); error categories hide file names; conditions; hold, single fire, no repeat, resolve; clears-before-hold sends nothing; Google folding; retry schedule, one id across retries, give-up, auto-disable after 10 and the email about it; redirect is a failure and the body is not stored; email not configured / binding errors / bad and too many addresses; rotation overlap and expiry; limits; wakeAt; a DNS check that cannot run (resolver down) sends nothing, is retried, and does not count towards turning the webhook off | **[tested]** 16 tests, pass |
| Local e2e, `node test/alerts-local.mjs`: `wrangler dev --local` with a `send_email` binding (wrangler's simulator) and a receiver on 127.0.0.1 checking every delivery with the guide's snippet. Auth refused without or with a wrong token; 7 bad webhook URLs refused through the API (metadata, private, localhost, http, credentials, own address, port 8443); secret shown once and never in the state API; test to 2 emails + 1 webhook; a seeded failing folder sends one signed digest (no raw error, file name, Drive ID or key in it), nothing more for 8 s, a "recovered" message after; rotation sends two signatures that both verify; 500 and 302 reported, redirect not followed, tests do not count towards disabling; off/on/remove/404; the simulator's email files say the right things and hold no raw error; the Worker log holds no secret or webhook path; the admin page in Chromium renders the section, "Send a test" lists each result, and there are no page errors | **[tested]** 43/43 |
| Whole `bun test` (names, write-back, migrate, alerts) | **[tested]** 44 pass. The write-back suite's "admin page script still parses" check caught a bug in this work (an unescaped newline in the page's script); fixed, and the e2e now drives the page in a browser so this cannot pass unnoticed again |
| `tear test test/tear/sync.tear.ts --runs 300` (`folders.ts` changed: the local-only seed) | **[tested]** 300/300 |
| `node test/mcp/local-e2e.mjs` (existing; it prints results and asserts nothing) | ran, exit 0, every value as before (sign-in, tools, pairing, forged token refused) |
| `npx tsc --noEmit`, `gen-docs.mjs --check` | pass |
| A real email through Cloudflare Email Service | **[ran-deployed]** 14 Dec: DKIM, DMARC and SPF pass for aierie.dev; see `results/alerts-prod.md` |
| DNS-over-HTTPS check against the real resolver (`cloudflare-dns.com`) | **[ran-deployed]** 14 Dec: names resolving to loopback, private and metadata addresses, and one that does not resolve, refused; see `results/alerts-prod.md` |
| Delivery to a real public HTTPS receiver from a deployed Worker | **[ran-deployed]** 14 Dec: signed delivery verified, rotation overlap verified; see `results/alerts-prod.md` |
| Holds of 5, 15 and 30 minutes and the 3 h stuck check in real time | **[untested]** in real time; tested with a fake clock |
| `test/access-e2e.mjs` (drives the admin page on a deployed service) | **[untested]**: not run (needs a deploy). The page's existing ids are unchanged; one tab and one section were added |

### What needs the owner

- **No secret is needed.** Email uses the `send_email` binding (no API key).
- To turn email on: onboard a sending domain for Email Service in the Cloudflare dashboard; on Workers Free, verify
  each alert address; add `"send_email": [{ "name": "ALERT_EMAIL" }]` and the variable `DS_ALERT_FROM` to
  `wrangler.jsonc`; deploy. Until then the page says "Email is not configured" and why. This branch does not add the
  binding to `wrangler.jsonc`: a deploy of it before the domain is onboarded would make every email fail with
  `E_SENDER_DOMAIN_NOT_AVAILABLE` instead of saying "not configured".
- Webhooks need nothing from the owner beyond deploying.
- Deploying is for the session that owns `archil-spike-d`; nothing was deployed from here.

### Open questions

1. **Machines that stop checking in.** Worth it only with an "always on" flag per machine (servers, CI). Should that
   flag exist?
2. **Reminders.** A problem that stays open is sent once. Should it be re-sent, for example daily, while it lasts?
3. **Hold times.** 5 / 15 / 30 min and 3 h are guesses from the measured sync times. Make them settings?
4. **Rotating twice inside 24 h** drops the first old secret at once (only one old secret is kept). Fine for a
   rotation; for a leak the guide says Remove and add again.
5. **Email recipients** are any 10 addresses an admin types, sent from the owner's domain. On Workers Paid that is
   any address. Should the list be limited to the admin list's emails?
