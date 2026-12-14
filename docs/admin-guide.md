# Admin guide

For the person who deploys drive2disk, connects Google, adds folders and decides who gets them.

The service address in these pages is `https://drive2disk.example.workers.dev`. Use your own.

Contents:

1. [What you set up once](#1-what-you-set-up-once)
2. [Connect Google](#2-connect-google)
3. [Add a Drive folder](#3-add-a-drive-folder)
4. [Create a shared space](#4-create-a-shared-space)
5. [Give a person or an agent access: reader tokens](#5-give-a-person-or-an-agent-access-reader-tokens)
6. [The admin token on your own machine](#6-the-admin-token-on-your-own-machine)
7. [Sign in by identity (Access, MCP and /me)](#7-sign-in-by-identity-access-mcp-and-me)
8. [Environment tokens for unattended machines](#8-environment-tokens-for-unattended-machines)
9. [The admin page: machines, End, Revoke, Remove](#9-the-admin-page-machines-end-revoke-remove)
10. [A laptop was lost or stolen](#10-a-laptop-was-lost-or-stolen)
11. [When something breaks](#11-when-something-breaks)
12. [Alerts: email and webhooks](#12-alerts-email-and-webhooks)

---

## 1. What you set up once

The Worker lives in `app/worker`. It needs four things outside itself:

- a **Cloudflare** account to run the Worker and its Durable Object (the one object that holds all state);
- an **Archil** account and API key: every Drive folder and every space gets its own Archil disk;
- a **Google OAuth client** that may read Drive (`drive.readonly`);
- optional: a **Cloudflare Access for SaaS (OIDC) app**, so people can sign in with their email instead of holding a
  token. Without it, `/me` and the MCP server are off and everything else works.

### Settings by name

Never put a value in chat, a ticket or a commit. Secrets go in with `npx wrangler secret put <NAME>`, which reads the
value from your terminal.

| Name | Kind | What it is |
|---|---|---|
| `PUBLIC_BASE` | variable (`wrangler.jsonc`) | The service's address. It goes into every command and every sign-in redirect. |
| `ARCHIL_REGION` | variable | The Archil region, for example `aws-us-east-1`. |
| `ARCHIL_DISK_ID` | variable | The working disk, where syncs and text extraction run before each folder is copied to its own disk. |
| `OAUTH_KV` | KV binding | Storage for sign-ins and MCP clients. |
| `ARCHIL_API_KEY` | secret | Archil's API key. It opens every disk: guard it like a root password. |
| `DS_ADMIN_TOKEN` | secret | The admin token: opens the admin page and every folder. At least 20 characters. |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | secrets | The Google OAuth client. |
| `ACCESS_TEAM_DOMAIN`, `ACCESS_CLIENT_ID`, `ACCESS_CLIENT_SECRET` | secrets | The Access for SaaS app. All three and `OAUTH_KV` must be set, or sign-in stays off. |
| `ALERT_EMAIL` | `send_email` binding | Optional: alert emails through Cloudflare Email Service. No API key. See [Alerts](#12-alerts-email-and-webhooks). |
| `DS_ALERT_FROM` | variable | Optional: the alert sender, on your onboarded Email Service domain. |

The production Worker (`src/index.ts`) has no test switches. Fault injection, demo seeding, QA sign-in and the
evaluation routes are in a separate test build (`src/dev/index.ts`) that local tests run with `wrangler dev`; deploy it,
if ever, only as a separate Worker. The full list of routes is in the [HTTP routes reference](reference/http-routes.md),
and the test build's extra routes in [dev-routes.md](reference/dev-routes.md).

### The admin token

Make one, store it on the Worker, and print it once, so you can save it in your password manager. Run this in
`app/worker`, logged in to Cloudflare. It is the same command the admin page shows under "Lost or leaked the
admin token?":

```bash
T=$(node -e "process.stdout.write(require('crypto').randomBytes(24).toString('base64url'))") && printf %s "$T" | npx wrangler secret put DS_ADMIN_TOKEN && echo "New admin token: $T"
```

Running it again replaces the token. The old one stops working, and machines mounted with it lose their folders. Reader
tokens and grants you gave keep working. On production the replacement took effect within 3.1 s (A10 in
[`RUNBOOKS.md`](../app/worker/RUNBOOKS.md)).

### Google

Make a **Web application** OAuth client whose redirect URI is exactly:

```text
https://drive2disk.example.workers.dev/oauth/google/callback
```

Give it the scope `https://www.googleapis.com/auth/drive.readonly`. [`SETUP-google.md`](../app/worker/SETUP-google.md)
walks through it, with both Google project types:

- **External, in Testing**: Google ends the consent after 7 days, and you must connect Google again each week.
- **Personal**: one Google account only, no 7-day limit (Google's documentation, quoted in `SETUP-google.md`).

Then store the client:

```bash
npx wrangler secret put GOOGLE_CLIENT_ID
```

```bash
npx wrangler secret put GOOGLE_CLIENT_SECRET
```

### Archil

```bash
npx wrangler secret put ARCHIL_API_KEY
```

Set `ARCHIL_REGION` and `ARCHIL_DISK_ID` in `wrangler.jsonc`. The service creates one disk per folder and per space by
itself, named `dsf-<instance tag>-…`.

### Deploy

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

---

## 2. Connect Google

1. On the admin page, under **Drive folders**, press **Connect Google**.
2. Google shows its consent screen. Sign in with the account whose Drive you want to share, and allow it.
3. Google sends you back to the admin page. The badge next to "Google" says **Connected**.

You can also skip step 1: paste a folder link first (next section). If Google is not connected, the page takes you
through the consent and then adds the folder.

What the service keeps: Google's refresh token, in the Durable Object's storage only. It never goes to a machine.

---

## 3. Add a Drive folder

1. In Google Drive, open the folder, press **Share**, then **Copy link**.
2. On the admin page, paste the link into the field under **Drive folders** and press **Add folder**.
3. A card appears. Its badge goes from **Starting** to **Syncing**, then **Ready**.

While it syncs, the card says which step it is on: "Checking the folder", "Listing files", "Copying from Drive",
"Reading file text" (with "N of M files, K to go" and the time left), then "Publishing".

### What "Ready" and "in sync" mean

- **Ready**: the first copy is done, the text of every file has been read, and the result has been published to the
  folder's own disk, which machines mount. Before that, a machine that connects gets an empty folder and is told
  "first sync not finished yet: empty for now".
- **Ready · updating**: ready, and a change in Drive is being copied now. Machines keep the last finished copy until
  the new one is published.
- **Needs attention**: the last sync failed. The card says why. "Google access expired or was removed: connect Google
  again" means the Google consent ended: press **Connect Google**.
- **Synced … ago** on the card, and **in sync with Drive as of &lt;time&gt;** in every search and status on a machine:
  every change made in Drive before that time is in the copy. The service reads Drive's change feed about once a
  minute for all folders, and copies only the folders a change touched.

The card also lists: who the folder is shared with, how many files, how many were **skipped** (open "Skipped files and
why": for example Google Forms, which Drive cannot export), whether everything is **indexed**, and how many files have
**no text**.

Measured:

| What | Figure | Source |
|---|---|---|
| A folder of 8 files, from the click to Ready | 11 s | [`demo/README.md`](../demo/README.md) |
| A folder of 2,041 files, from the click to Ready | 437.8 s, almost all of it copying from Drive | `results/drivesearch-e2e.md`, section 1 |
| A Drive edit becoming searchable, with auto-sync alone | 26–56 s | `results/drivesearch-e2e.md`, section 1 |

What a folder copy contains: the whole folder as the connected Google account sees it. **Drive's per-file sharing is
not copied.** Anyone you give the folder to sees every file in it.

---

## 4. Create a shared space

A space is a writable folder that lives only on an Archil disk. Nothing in Drive is behind it, and nothing syncs it.

1. Under **Shared spaces**, type a name (for example `team-notes`) and press **Create space**.
2. The card shows **Ready** at once.
3. Give it to people with a token (next section). Tick **can write** for those who may change it.

Several machines may write a space at once. If two people save the same file, the last save wins (Archil's documented
behaviour; not measured here). A note written on one machine was read on another 10.1 s later in the demo
([`demo/README.md`](../demo/README.md)).

**There is no backup and no undo.** The space's disk is the only copy of its files. To delete a space, open its menu,
choose **Delete space…** and type its exact name. The service refuses a deletion without the name.

---

## 5. Give a person or an agent access: reader tokens

A **reader token** is a secret starting `dsr_` that names some folders and spaces. Its holder can connect up to 25
machines with it.

1. Under **People & access**, type a **Name** that says who or what it is for, for example `Maya`.
2. Under **Can use**, tick each folder and space. For a space, also tick **can write** if they may change it. Drive
   folders are always read-only: the service refuses write access to them ("Drive folders are read-only.").
3. Optional: set **Expires**. The token stops working then, and the end date is also written onto the Archil
   credentials, so Archil ends access even if the service is down.
4. Press **Give access**. The page shows the command **once**:

   ```text
   curl -fsSL https://drive2disk.example.workers.dev/get | DRIVE2DISK_TOKEN='dsr_…' sh
   ```

5. Press **Copy command** and send it to the person by a private channel. Then press **Done**. The page cannot show it
   again; if it is lost, revoke the token and make a new one.

What the token carries:

| | Drive folder | Space, not ticked "can write" | Space, ticked "can write" |
|---|---|---|---|
| Read | yes | yes | yes |
| Write | never | no ("Read-only file system") | yes |

Rules worth knowing:

- **One token per person.** A token holds at most 25 machines. The 26th connect ends the oldest machine's access, and
  that machine is told "the token was used on too many machines".
- **Running the command again on the same machine** replaces that machine's earlier session. It does not use up
  another of the 25.
- **The token stays in the machine's shell history**, inside the pasted command. The program itself keeps no copy.
  An end date bounds how long a leaked history line is useful.
- **Removing a folder later** takes it from every token at once.

To let people connect without holding a token at all, use [identity grants](#7-sign-in-by-identity-access-mcp-and-me).

---

## 6. The admin token on your own machine

The admin token also works in the one command:

```text
curl -fsSL https://drive2disk.example.workers.dev/get | DRIVE2DISK_TOKEN='<admin token>' sh
```

It mounts every Drive folder (read-only) and every space (writable). Machines connected this way are listed on the
admin page under **Admin token**, and replacing the admin token ends them all. Use it to look after spaces, for example
to check a space's files from a machine you trust after a writer's access was taken back.

---

## 7. Sign in by identity (Access, MCP and /me)

A **grant** is a set of folders given to an **email address**. Nobody holds a token for it. The person proves who they
are by signing in through Cloudflare Access, and then:

- approves a machine's **pairing ID** at `/me` in their own browser (an agent with the drive2disk MCP server can only
  hand them the link; it cannot approve), and ends their own machines there;
- gets a **one-time command** for their own computer at `/me`;
- makes **environment tokens** for unattended machines at `/me`.

How each of these looks on the machine is in [Connecting a machine](connecting-a-machine.md).

### Set up Access (once)

1. In Cloudflare Zero Trust, create an **Access for SaaS** application of type **OIDC**.
2. Give it two redirect URIs, exactly:
   - `https://drive2disk.example.workers.dev/access/callback` (MCP clients);
   - `https://drive2disk.example.workers.dev/me/callback` (the `/me` page).
3. Allow the scopes `openid`, `email` and `profile`, and choose how people sign in (the live test used a one-time PIN
   sent to the email, `results/enrol-codes.md`).
4. Its policy decides who may sign in at all. What each email may reach is decided by your grants, so the live test
   allowed everyone.
5. Create the KV namespace for `OAUTH_KV` and bind it in `wrangler.jsonc`.
6. Store the three values:

   ```bash
   npx wrangler secret put ACCESS_TEAM_DOMAIN
   ```

   ```bash
   npx wrangler secret put ACCESS_CLIENT_ID
   ```

   ```bash
   npx wrangler secret put ACCESS_CLIENT_SECRET
   ```

7. Deploy. `https://drive2disk.example.workers.dev/me` now sends you to the Access sign-in.

### Let people sign in with Google

Access offers a one-time code sent by email until you add Google as a login method. With Google added, people (and
admins) click **Sign in with Google** and use their Gmail or Google Workspace account. You do this once, in two
consoles; no secret passes through drive2disk.

1. **Google Cloud console**, in a project of your own (a separate one from the Drive connection is simplest):
   1. *APIs & Services → OAuth consent screen*: user type **External**, an app name such as "drive2disk sign-in",
      your support email. Scopes: none beyond the defaults (`openid`, `email`, `profile`). Then **Publish app**: with
      only these scopes Google asks for no review, and while it stays in *Testing* only the test users you list can
      sign in.
   2. *APIs & Services → Credentials → Create credentials → OAuth client ID*, type **Web application**:
      - Authorized JavaScript origins: `https://<your-team>.cloudflareaccess.com`
      - Authorized redirect URIs: `https://<your-team>.cloudflareaccess.com/cdn-cgi/access/callback`

      Keep the page with the client ID and client secret open.
2. **Cloudflare Zero Trust**: *Settings → Authentication → Login methods → Add new → Google*. Paste the client ID
   and the client secret there (never into a chat or a file), save, and press **Test**.
3. *Access → Applications → drive2disk → Authentication* (or *Login methods*): tick **Google** next to the one-time
   PIN. With both ticked, the sign-in page shows a choice; with only Google ticked, it goes straight to Google.

`<your-team>` is your Zero Trust team name (*Settings → Custom Pages*, or the address of any Access sign-in page).

### Admins who sign in with Google

The admin token opens the admin page; so can people on the **admin list**, who sign in with Google instead.

- Add one under **People & access → Admins** (type their email, **Add admin**). They open
  `https://drive2disk.example.workers.dev/admin`, press **Sign in with Google**, and get the same page you have:
  they add folders, share them, and add or remove admins. `/me` shows them an **Admin page** link.
- **Remove** takes effect on their next click. Folders shared with them stay shared: revoke their grant for that.
- The list is checked on every call to the admin API, against the email Access signed in. A change (a POST) must come
  from the admin page itself (its `Origin`); the sign-in cookie is also `SameSite=Strict`. A sign-in made by the
  test-only QA route is never an admin.
- Keep the admin token as the way back in: the list can be emptied, the token cannot.

People add the MCP server to their agent as a remote MCP server at `https://drive2disk.example.workers.dev/mcp`. The
client shows a consent page ("Allow … to use drive2disk for you?"), then the Access sign-in. Its two tools are in the
[MCP tools reference](reference/mcp-tools.md).

### Create a grant

On the admin page, **People & access**: type a name, **their email** (the address they sign in with, for example
their Gmail), tick what they can use, and press **Give access**. No command is shown: nothing exists that a person
could paste. They open `https://drive2disk.example.workers.dev/me`, sign in, and approve their own machines.

The same through the admin API (folder keys are in `GET /admin/api/state`, under `folders`):

```bash
read -rs ADMIN && export ADMIN
```

```bash
curl -fsS -X POST -H "x-drive2disk-token: $ADMIN" -H "content-type: application/json" \
  -d '{"name": "Maya (signed in)", "owner": "maya@example.com", "folders": ["<key of Reports>", "<key of team-notes>"], "write": ["<key of team-notes>"]}' \
  https://drive2disk.example.workers.dev/admin/api/tokens
```

- `folders` are the folders and spaces it may read; `write` lists spaces it may write (only spaces; a Drive folder in
  `write` is refused).
- Add `"ends": "2027-01-31T18:00:00Z"` for an end date.
- The email is stored in lower case. One email may have several grants; the person then picks one (the MCP tool's
  `grant` argument, or the section of `/me`).

The grant then appears on the admin page under **People & access** like any token, with its machines, **Revoke** and
**End**.

---

## 8. Environment tokens for unattended machines

Some machines connect with nobody there: a cloud agent's setup script, a scheduled job. For these, **the person who
owns a grant** makes an **environment token** at `/me`:

1. They sign in at `https://drive2disk.example.workers.dev/me`.
2. In the grant's section, under **Environment tokens**, they type which environment it is for (for example
   `claude-cloud`) and press **Create environment token**. The value is shown once.
3. They put it in the environment's own settings, never in a chat:
   - a **Claude Code cloud environment**: a network secret for host `drive2disk.example.workers.dev`, header
     `Authorization`, prefix `Bearer`. The environment's proxy adds it to requests, and the sandbox never holds it;
   - an **Amp orb** or another sandbox: a secret environment variable `DRIVE2DISK_TOKEN`.
4. In that environment, `curl -fsSL https://drive2disk.example.workers.dev/get | sh` connects with no pairing. Nothing
   in that command is secret.

What you, the admin, see and control:

- The environment token is a token of its own, named `<grant name> · <label>`, with the grant's folders, write rights
  and end date. It is listed under **People & access** with its machines.
- It is refused whenever its grant is: revoking the grant also stops every environment token made from it.
- The owner can **Refresh** it at `/me` (a new value; the old one stops at once, and machines already connected keep
  their sessions until those run out or are ended) or **Revoke** it (every machine it connected loses access).

---

## 9. The admin page: machines, End, Revoke, Remove

The page refreshes itself every 3 seconds.

### The machines list

Under **People & access**, each token or grant has one row: **Name** (and when it expires), **Can use** (with "(can
write)" next to writable spaces), **Machines**, **Last used**, and **Revoke**. Under it, one line per machine:

```text
Machine 2e901d56 (agent-sandbox) · connected 13/12/2026, 17:00:23 · seen 12 s ago · Reports, team-notes (can write: team-notes)    [End]
```

- `2e901d56` is the machine's **session**: `drive2disk status` on that machine prints the same 8 characters.
- `(agent-sandbox)` is the machine's host name, as it reported it.
- **seen** is when the machine's guard last asked the service about it. A healthy machine checks every 15 s.
- A machine whose 3 days ran out but which can still renew with its key shows "access ran out …, can renew until …".
  It is still listed so you can End it.

Revoked and expired tokens move to **Revoked and expired access (N) →**, kept for the record.

### End one machine

Press **End** on the machine's line. The page asks:

> End machine 2e901d56 of "Maya"? It loses access within about a minute. Other machines keep working, and this one
> can reconnect by running the command again.

What happens, in order:

```mermaid
sequenceDiagram
  participant A as Admin page
  participant S as Service
  participant R as Archil
  participant M as The ended machine
  A->>S: End machine 2e901d56
  S->>S: end every session of that machine's line, for good
  S->>R: delete its Archil credentials
  S-->>A: done (credentials left: 0)
  Note over M: the guard asks every 15 s
  M->>S: status of my session?
  S-->>M: ended, reason: admin
  M->>M: unmount each writable space, put a notice in its place
  R--xM: reads of read-only folders now fail ("Permission denied")
```

| Step | Measured | Source |
|---|---|---|
| End answers, with the machine's Archil credentials already deleted | 0.1–0.2 s, 0 credentials left | `results/tear.md`, P12 (several production runs) |
| A writable space on the ended machine replaced by the notice | 9.5–10.5 s after End on production; 14.3 s in the demo | `results/tear.md` P12; [`demo/README.md`](../demo/README.md) |
| The token's other machine still writing | 10.0–10.7 s after End | `results/tear.md` P12 |
| Reads of a read-only folder stopping (rclone route) | 16–21 s after End | `results/pairing.md` |
| Archil cutting an open native mount after its user is deleted | 0.1–30.2 s | `results/access.md`, A2 |

On the machine, `drive2disk status` then says:

```text
ACCESS ENDED: the admin ended this machine's access (the token itself may still work). If you should still have access, run the one command from the admin page again.
```

and its key can no longer renew it. **End is not a ban:** whoever still has the token can run the command again and
connect. To stop a person, revoke their token.

### Revoke a token or grant

Press **Revoke**. The page asks:

> Revoke "Maya"? Every machine using it loses access within about a minute. This cannot be undone.

- The token can never connect again, and every machine of it loses access.
- Measured: the row showed Revoked 0.7 s after the click; on an open mount the first failed read came 0.1 s after the
  revoke, and reads stopped between 0.1 s and 44 s after (R5, quoted in [`RUNBOOKS.md`](../app/worker/RUNBOOKS.md)).
- **Writes:** with Archil's own client, saves fail within about a second. With the rclone route, saves made in the
  first seconds after a revoke may still reach the space (two runs, opposite results; `RUNBOOKS.md`). Assume a revoked
  writer can still change a space for several seconds.

### Remove a folder

Open the folder card's menu and choose **Remove folder…**. The page asks:

> Remove "Reports"? Its copy is deleted and everyone loses access to it. Drive is not touched.

- Every token loses the folder at once. Machines are told "removed by the admin, no longer available", and a writable
  space is replaced by a notice. Their other folders keep working.
- Adding the same Drive link again builds a new copy, **with no readers**: tick it again in the tokens that should
  have it. Measured on a small folder: removed in 3 s, Ready again 44 s after it was added back (A8 and A1 in
  `RUNBOOKS.md`).
- Deleting a space works the same way, but its files are gone for good.

### Disconnect Google

**Disconnect** next to "Google" deletes every Drive folder copy. The page asks:

> Disconnect Google? Every Drive folder copy is deleted, and access that covered only Drive folders stops working.
> Spaces are kept. Drive itself is not touched.

Google then ends **every** grant this OAuth client holds for that Google account, not only this one (gap 46 in
`results/gaps.md`). Never press it to fix one folder: remove and add that folder instead. Disconnect has not been run
on the deployed service; its order (Google first, then the disks) is checked in the model only.

---

## 10. A laptop was lost or stolen

What is on the laptop: the session's Archil credentials (root's), the machine's keys, and the folders' mounts. Not the
Google grant. A reader token only if the person pasted one: it is then in the shell history.

1. **End the machine.** On the admin page, find it under the person's token or grant by its host name, its session
   (the person may have it from `drive2disk status`) or **seen**. Press **End**. Its credentials are deleted at once
   and its keys can never renew it again.
2. **If it was connected with a reader token, revoke that token** and give the person a new one. The token in the
   laptop's shell history could connect it again: End does not stop that. If it was connected by pairing, a one-time
   code or an environment token injected by a proxy, there is no reusable token on it, and End is enough.
3. **If the person used an MCP client on that laptop**, it may still be signed in as them, and could approve a new
   pairing for their grants. The service has no control to sign an MCP client out (see the
   [security model](security-model.md#known-limits)). Revoking the person's grants stops it from approving anything;
   make new grants afterwards.
4. **If it could write a space**, look at the space from a machine you trust (your admin command mounts every space).
   Restore what you can from people's own copies: nothing else holds them.
5. If you do nothing, the laptop's access still ends by itself: every Archil credential expires 3 days after its
   session started, on Archil's own clock. A copy of its keys can renew only within 30 days of its session's start, and
   only until the laptop itself or an End catches it ([`RUNBOOKS.md`](../app/worker/RUNBOOKS.md), "A machine's keys
   were copied").

---

## 11. When something breaks

[`app/worker/RUNBOOKS.md`](../app/worker/RUNBOOKS.md) has the crisis runbooks: a leaked reader, admin,
Archil, Google or Cloudflare credential, an Archil outage, a stuck sync, a deleted space. Start there with "First five
minutes, whatever broke".

Messages people see on their machines, and what each means, are in [Troubleshooting](troubleshooting.md).
Turn on [alerts](#12-alerts-email-and-webhooks) so that a sync that keeps failing reaches you without opening the page.

---

## 12. Alerts: email and webhooks

The service can tell you when something needs you, by email, by webhook, or both. The design and its reasons are in
[`results/alerts.md`](../results/alerts.md).

### What you are told about

| Alert | Sent when | Typical fix |
|---|---|---|
| Google needs connecting again | Drive folders fail because Google's access ended, for 5 min (one alert for all of them) | **Connect Google** on the admin page. An External project in Testing ends it every 7 days. |
| Sync keeps failing | a Drive folder's syncs have kept failing for 15 min since the first failure (retries in between do not restart the wait) | Read the card. "The Drive folder was deleted or is no longer shared" means fix it in Drive; an Archil error usually clears on its own. |
| Sync not finishing | a folder has been syncing for 3 h | `RUNBOOKS.md`, "a stuck sync". |
| Removal keeps failing | a removed folder or space has not been deleted for 30 min | Its disk is left behind; see `RUNBOOKS.md`. |
| Ended access not removed yet | credentials of an ended machine or revoked token are still at Archil after 30 min | **Security**: that machine may still read. Check Archil's status; the service retries by itself. |
| A webhook was turned off | a webhook failed 10 deliveries in a row | Fix the receiver, then **Turn on**. |

Each problem is sent **once** when it starts and once when it is **recovered** (a folder or space that was removed is reported as "No longer watched" instead). Nothing is sent while it stays the
same, and a problem that clears within its waiting time is never sent. Changes are sent together, at most every 5
minutes. Alerts carry the folder's title, the state, a fixed reason, the times, and a link to the admin page. They
never carry a token, key, secret, Drive ID, file name or the raw error. Machines that stop checking in are **not**
alerted on yet (laptops sleep).

### Set it up

1. On the admin page, open **Alerts**.
2. Type the email addresses, one per line (at most 10), and press **Save addresses**.
3. Optional: paste a webhook URL and press **Add webhook**. Copy the **signing secret**: it is shown once.
4. Press **Send a test**. The page shows, for each address and webhook, whether it got through.

**Open problems** at the top of the section lists what is failing now.

### Email: what the deployment needs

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

### Webhooks

A webhook is an HTTPS address that receives each alert as a signed JSON `POST`, following
[Standard Webhooks](https://www.standardwebhooks.com/). The rules:

- **HTTPS on port 443 only**, with no user name or password in the URL.
- **Public addresses only.** Refused: `localhost`, names without a domain, `.local`, `.internal`, `.lan`, `.corp`,
  `.home.arpa` and other internal names, cloud metadata names and addresses (`169.254.169.254`), private, loopback,
  link-local, CGNAT and other reserved IPv4 and IPv6 ranges, and the service's own address. The name's DNS answers
  are checked when you add it **and before every delivery**.
- **Redirects are not followed**: a 3xx counts as a failure.
- Each attempt waits at most 10 s. The answer's body is never read or stored, only its status.
- A failed delivery is tried again after 1 min, 5 min, 30 min, 2 h and 6 h (6 tries), then dropped. After 10 failed
  tries in a row the webhook is **turned off**, and you are told by email, on the other webhooks and on the page.
  When the service itself cannot check the address (its DNS lookup fails), nothing is sent; the try is repeated
  later and does not count towards turning the webhook off.
- The page shows each webhook by its host only, never its path (the path is often itself a secret).
- At most 5 webhooks.

What a delivery looks like:

```text
POST /your/path HTTP/1.1
content-type: application/json
user-agent: drive2disk-alerts/1
webhook-id: msg_6f1c…              the same on every retry of one message
webhook-timestamp: 1765706400
webhook-signature: v1,K5o…=        two of them, space-separated, for 24 h after a rotation
```

```json
{"type": "alerts.digest", "timestamp": "2026-12-14T10:00:00.000Z",
 "data": {"service": "https://drive2disk.example.workers.dev", "admin_url": "https://drive2disk.example.workers.dev/admin",
  "events": [{"type": "folder.sync_failing", "status": "firing", "subject": "Board packs", "folder": "Board packs",
              "state": "error", "reason": "Archil storage or VM error", "since": "2026-12-14T09:44:00.000Z",
              "at": "2026-12-14T10:00:00.000Z", "message": "\"Board packs\" keeps failing to sync: Archil storage or VM error."}]}}
```

`type` is `alerts.digest`, `alerts.test` (from **Send a test**) or `webhook.disabled`. Each event's `status` is
`firing` or `resolved`, and `message` is one line for a person (for a chat channel, post `message`).

### Check every delivery on the receiver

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

### Rotate a secret

Press **Rotate secret** on the webhook. The new secret is shown once. For the next 24 hours every delivery carries two
signatures, one with the old secret and one with the new, so the receiver keeps working whichever it holds. Put the
new secret in the receiver within that day; then the old one is deleted. If a secret leaked, rotate, update the
receiver at once, and **Remove** and add the webhook again if the old secret must stop at once.

### Who can change alerts

The same people who can use the rest of the admin page (the admin token, or an admin signed in with Google). The
secret is stored in the service's Durable Object storage, because signing needs it. It is shown only when the webhook
is made or rotated, and never appears in logs, errors or the page.

