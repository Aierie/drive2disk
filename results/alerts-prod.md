# Alerts on the deployed service: email and signed webhooks (14 Dec 2026)

The alerts built on `drivesearch-alerts` (design and local tests: `results/alerts.md`) were merged into
`drivesearch-e2e` and deployed with email turned on. A test receiver, `drive2disk-mailcatch`
(`app/worker/mailcatch/`), took the mail and the webhook deliveries, so the proof needs no one's inbox.
Evidence: `results/raw/alerts-prod-20261214/` (`checks.txt`, the receiver's records, the first test's answer). The
service's host is written as `drive2disk.example.workers.dev`, the receiver's as `mailcatch.example.workers.dev`.

## Setup

| Step | How | Result |
|---|---|---|
| Sending domain | `aierie.dev` onboarded for Cloudflare Email Sending (by the owner, with `cf`) | enabled; Cloudflare added the `cf-bounce` MX and SPF, DKIM on `cf-bounce._domainkey`, DMARC `p=reject` [checked through the API] |
| Email Routing | turned on for `aierie.dev` (owner, `cf email-routing enable`); rule `qa-inbox@aierie.dev` → Worker `drive2disk-mailcatch` (`wrangler email routing rules create`) | rule enabled [checked] |
| Service | `wrangler.jsonc`: `send_email` binding `ALERT_EMAIL`, `DS_ALERT_FROM = drive2disk <alerts@aierie.dev>`; deployed through `npm run deploy` (reader gate passed) | live after 40 s, version b82250c1, build 4b2e58b; `GET /admin/api/alerts` says email has no problem [ran-deployed] |
| Receiver | `drive2disk-mailcatch`: keeps mail (sender, subject, the first `Authentication-Results` field, start of the text) and webhook deliveries (checked as Standard Webhooks) for 24 h; read only with its key. Secrets `READ_KEY`, `HOOK_SECRET` set with `wrangler secret put`, never printed | tested locally first (good, bad and double signatures; an email through `wrangler dev`'s email handler; reads without or with a wrong key refused) [ran-local], then deployed |

Before the merge was deployed it passed on `drivesearch-e2e`: `tsc`, `gen-docs --check`, `bun test` 44/44,
`reader-cut.py` 64/64, `test/alerts-local.mjs` 43/43, `test/mcp/local-e2e.mjs` exit 0 [ran-local].

## What was proved on the deployed service

| Claim | Evidence | Tag |
|---|---|---|
| "Send a test" reaches an email address | the test answered `sent`; the mail was at the receiver 5 s later, subject "drive2disk: test alert", from `drive2disk <alerts@aierie.dev>` | [ran-deployed] |
| The mail authenticates as aierie.dev | Cloudflare's MX wrote `dkim=pass header.d=aierie.dev`, `dmarc=pass header.from=aierie.dev policy.dmarc=reject`, `spf=pass smtp.mailfrom=…@cf-bounce.aierie.dev` (the HELO check is `spf=none`, for Cloudflare's own sending host) | [ran-deployed] |
| The mail says only what it should | the test text, the admin page's link and why the reader gets it; no token, key, file name or Drive ID | [ran-deployed] |
| A webhook delivery is signed and verifies | HTTP 200; the receiver checked HMAC-SHA256 over id.timestamp.body against the secret shown once at creation; user agent `drive2disk-alerts/1`; payload: event type, folder title, state, reason, time, admin link | [ran-deployed] |
| A forged delivery is refused by a receiver that checks | no headers → 401; a made-up signature → 401 | [ran-deployed] |
| An admin cannot point a webhook at an internal service | refused: plain http, the metadata address, `localhost`, a private address, a metadata name, the service's own host, port 8443, credentials in the URL | [ran-deployed] |
| The DNS check runs for real | refused: `localtest.me` (loopback), `10.0.0.1.nip.io` (private), `169-254-169-254.sslip.io` (metadata), a name that does not resolve. This was [untested] in `results/alerts.md` (fake resolver only) | [ran-deployed] |
| The alerts API needs the admin token | the test without it → 401 | [ran-deployed] |
| Rotation drops nothing | after rotate, a delivery carried 2 signatures and verified against the receiver's old secret; with the receiver switched to the new secret, the next one verified too | [ran-deployed] |
| The secret is shown once and never logged here | the create and rotate answers were handed to `wrangler secret put` unprinted; the state API carries no secret (`GET /admin/api/alerts`) | [ran-deployed] |
| A Worker can deliver to another Worker's workers.dev address on the same account | the webhook to `drive2disk-mailcatch` answered 200 | [ran-deployed] |

## A real sync failure (14 Dec, pass 13)

The failure is real Drive state, not a planted fault: a synced folder (synthetic, made for this test, one synthetic
text file) put in the Drive trash. Every sync refuses a trashed folder, so it fails at once and on every retry.
Method and tooling: `demo/make/qa-alert-failure.py` (`add`, `watch`, `timeline`, `remove`). Raw logs, hosts
redacted: `raw/pass13-20261214/prod-before/` and `prod-after/`.

**Before the fix (version 1e0d69dc).** Folder 1 was trashed at 08:49:30 UTC and went to "error" at 08:51:16.

| Time (UTC) | What happened |
|---|---|
| 08:51:16 | "error": "The folder is in the Drive trash. Nothing on the disk was changed; restore it to resume syncing." |
| 09:09 | the alert still "waiting", `since` 09:08:44, fires at 09:23:44: the 15-minute hold had restarted at each retry (1, 2, 4, 8 min) |
| 09:23:44 | "keeps failing to sync: the Drive folder is in the Drive trash (restore it to resume syncing)", 32 min after the failure began; mail (DKIM, DMARC and SPF pass) and a verified webhook, to the test inbox, the owner's Gmail and the receiver |
| 09:24:44 | the next retry: **"Recovered: … syncs again."** queued while the folder was still in the trash; delivered at 09:28:46 to all three |

This is pass 13 in `results/tear.md`: "failing" was read from what the job was doing (a retry is "syncing"), not
from how its syncs ended. Fix `d1a8c40`, deployed as **ed2b83f1** at about 09:38.

**After the fix (version ed2b83f1).** Folder 2 was added at 09:40:03 (ready in 11 s) and trashed at about 09:40:20.

| Time (UTC) | What happened | Tag |
|---|---|---|
| 09:40:42 | first failure; the alert waits with `since` 09:40:42, fires at 09:55:42 | [ran-deployed] |
| 09:41 to 09:55 | retries at the 1-, 2-, 4- and 8-minute back-off; the polled "fires at" stayed 09:55:42 (`timeline.json`: no change between 09:40:54 and 09:55:56) | [ran-deployed] |
| 09:55:43 | "keeps failing", `since` 09:40:42: 15 min after the failure began; verified webhook and mail | [ran-deployed] |
| 09:57:42 | a retry after the alert (the folder's last job start): no "syncs again"; the alert still open at 10:12:44 | [ran-deployed] |
| folder 1 | its condition from before the deploy fired again at 09:39:46; its retry at 09:54:45 sent no "syncs again"; still open at 10:12:44 | [ran-deployed] |
| 10:13:13 | both folders removed from drive2disk; at 10:13:43 a verified webhook for each: "No longer watched: … was removed from drive2disk."; one digest mail at about 10:14 with both lines (`prod-after/removal/`) | [ran-deployed] |

**Found, not fixed:** that digest's subject is "drive2disk: 2 recovered" (`alerts.ts` counts every resolved event as
"recovered"), while its lines say "No longer watched". A removed folder did not recover; the subject should count
removals apart.

Folder 1 failed before `fail_since` existed, so its `since` stays the first pass's time (09:24:45) until it syncs;
folder 2 shows the new behaviour. The retry times after 09:41 are the back-off's, read from the code and the
folders' last job start (09:54:45, 09:57:42), not observed one by one: the poll every 30 s does not catch a retry's
few seconds of "syncing".

## Not tested

- A real sync failure on the deployed service: now [ran-deployed] (above), "keeps failing" and "No longer
  watched". **[untested]** "syncs again" after a real recovery on the deployed service: this connector cannot
  restore a folder from the Drive trash (the model and the unit tests cover it).
- The 15-minute hold in real time: [ran-deployed] (above). **[untested]** The 5- and 30-minute holds and the 3-hour
  stuck check in real time.
- Mail to Gmail: the owner confirmed the test alert arrived. **[untested]** Spam placement and how Gmail or Outlook
  judge it; the authentication results above are Cloudflare's own MX's.
- **[untested]** Auto-disable after 10 failed deliveries and its email, on the deployed service (unit and local only).
- **[untested]** The Worker's logs on the deployed service were not read for secrets; the local e2e checks the log.
- **[untested]** The admin page's Alerts section in a browser on the deployed service (the local e2e drives it in
  Chromium).

## Left in place

- `qa-inbox@aierie.dev` on the alert list and the receiver's webhook stay, so a real failure is caught too. Remove
  them on the admin page (Alerts) when the receiver is no longer wanted; the receiver keeps what it gets for 24 h.
- The receiver's read key is in `app/worker/.secrets/mailcatch-read-key` (not committed).
