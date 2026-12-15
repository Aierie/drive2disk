# Deploy the service

Deploy your own drive2disk: one Cloudflare Worker with its Durable Object, connected to your Archil account and a
Google OAuth client. Every setting is listed in the [settings reference](../reference/settings.md).

**[not verified]** A fresh deployment of this repository to new accounts (new Google client, Archil key, KV
namespace) has not been run. The service was deployed over the existing Worker
([`results/production-check.md`](../../results/production-check.md)); report what differs.

## What you need

The Worker lives in `app/worker`. It needs four things outside itself:

- a **Cloudflare** account to run the Worker and its Durable Object (the one object that holds all state);
- an **Archil** account and API key: every Drive folder and every space gets its own Archil disk;
- a **Google OAuth client** that may read Drive (`drive.readonly`);
- optional: a **Cloudflare Access for SaaS (OIDC) app**, so people can sign in with their email instead of holding a
  token. Without it, `/me` and the MCP server are off and everything else works.

The Worker keeps the name `archil-spike-d` from the project's first spike (see the
[glossary](../reference/glossary.md#names-kept-from-the-first-spike)); its address is
`https://archil-spike-d.<your subdomain>.workers.dev` unless you route it elsewhere. These pages write it as
`https://drive2disk.example.workers.dev`.

## 1. Fill in the configuration

Create the working disk in Archil first; the service creates every other disk itself. Then, in
`app/worker/wrangler.jsonc`, set `ARCHIL_DISK_ID` to that disk's ID, `ARCHIL_REGION` to its region and `PUBLIC_BASE`
to the service's address. The file also carries two bindings with placeholders:

- `kv_namespaces` (`OAUTH_KV`, used by sign-in): create a KV namespace and put its ID in place of
  `<kv-namespace-id>`, or remove the line if you will not [set up sign-in](set-up-sign-in.md);
- `send_email` (`ALERT_EMAIL`) and `DS_ALERT_FROM`: see [Set up alerts](set-up-alerts.md#2-make-email-work).

**[not verified]** Which of these a first deploy refuses when left as placeholders was not tried.

To keep your IDs
out of the tracked file, copy `wrangler.jsonc` to `wrangler.local.jsonc` (ignored by git) and fill that in instead.
`npm run deploy` reads it when `WRANGLER_CONFIG=wrangler.local.jsonc` is set (step 5); `wrangler` commands take
`--config wrangler.local.jsonc`.

## 2. Make the admin token

Make one, store it on the Worker, and print it once, so you can save it in your password manager. Run this in
`app/worker`, logged in to Cloudflare. It is the same command the admin page shows under "Lost or leaked the
admin token?":

```bash
T=$(node -e "process.stdout.write(require('crypto').randomBytes(24).toString('base64url'))") && printf %s "$T" | npx wrangler secret put DS_ADMIN_TOKEN && echo "New admin token: $T"
```

Running it again replaces the token. The old one stops working, and machines mounted with it lose their folders. Reader
tokens and grants you gave keep working. On production the replacement took effect within 3.1 s (A10 in
[`RUNBOOKS.md`](../../app/worker/RUNBOOKS.md)).

## 3. Store the Archil key

```bash
npx wrangler secret put ARCHIL_API_KEY
```

The service creates one disk per folder and per space by
itself, named `dsf-<instance tag>-…`.

## 4. Make the Google OAuth client

Follow [Set up the Google OAuth client](set-up-google-oauth.md). It ends with `GOOGLE_CLIENT_ID` and
`GOOGLE_CLIENT_SECRET` stored on the Worker.

## 5. Deploy

```bash
cd app/worker && npm ci
```

```bash
npm run deploy
```

`npm run deploy` builds the extraction code, runs the reader's checks, deploys, and then waits until both the front end
and the Durable Object run the new version. It prints `deploy: live after …` when they do, and exits 1 with
`deploy: NOT LIVE after …` if they do not within about 3 minutes.

Then open `https://drive2disk.example.workers.dev/admin` and paste the admin token. The page keeps it only in that
browser tab.

`npm run deploy` deploys `src/index.ts` only, never the test build (`src/dev/`). With a local configuration:
`WRANGLER_CONFIG=wrangler.local.jsonc npm run deploy`.

## Next

- [Add folders and spaces](add-folders-and-spaces.md), starting with **Connect Google**.
- Optional: [set up sign-in](set-up-sign-in.md) so people can connect machines without holding a token, and
  [set up alerts](set-up-alerts.md).
- Then walk the [tutorial](../tutorials/first-folder-first-machine.md) once to see every part work.
