# drive2disk: crisis runbooks

These cover the deployed Worker `archil-spike-d` (one Durable Object, `SpikeD`) and what it depends on:
- Archil (control API and disks);
- Google (one OAuth client, and the grant behind it);
- Cloudflare (account, API token, Worker secrets).

Each step is tagged:
- **[measured]**: it was done on the deployed service, with a timing, and the evidence is in `results/`;
- **[reasoned]**: it follows from the code but was never run;
- **[untested]**: it depends on another service's console or behaviour that was not tried.

Shell blocks run in `app/worker`. Set the base URL and the admin token **from your password manager, never
from chat or a ticket**:

```bash
BASE=https://archil-spike-d.example.workers.dev
```

```bash
read -rs ADMIN && export ADMIN
```

## First five minutes, whatever broke

1. **Look at the ledger.** It is the source of truth for what should exist:
   ```bash
   curl -fsS -H "x-drive2disk-token: $ADMIN" "$BASE/admin/api/ledger" | python3 -m json.tool | less
   ```
   - `creds`: every Archil user the service has or is creating. `pending` means a create's answer has not been
     seen yet. `dead` means it is waiting to be deleted, and `why` says why.
   - `folders`: every folder disk.
   - `alarm` and `due`: when the next retry runs. `alarm` must be set and must not be later than `due`. If
     `due` is set and `alarm` is null, that is a bug: see "Durable Object stuck".
   - `disconnecting`: a Google disconnect is still in progress.
2. **Look at the admin page** (`$BASE/admin`). It shows token states, folder states and errors in plain words.
3. **Readers' side.** The reader's `drive2disk search` prints the folder's sync state and the time of the last
   check. A reader whose access ended sees "ACCESS ENDED", and one whose folder was removed is told so.
   [measured: R5 and A8 in `results/tear.md`]
4. **Logs.** Run `npx wrangler tail archil-spike-d`, or use Workers Observability in the dashboard. The code logs
   no token values [reasoned: its only explicit log line is an alarm error message, cut to 300 characters].

The design lets most incidents fix themselves:
- the service never deletes anything outside a reconcile, and a reconcile retries every 30 s until the rows and
  Archil agree [measured: 18–33 s with Archil deletes failing];
- an hourly audit deletes service-named Archil users with no row, and this instance's tagged disks with no row.

So the usual job is to change the rows (revoke, remove, replace) and watch them drain.

## Credential leaks

### A reader token leaked (`dsr_…`)
- **Exposure:** read-only access to the folders that token names, from any machine, until it ends.
- **Do:**
  1. On the admin page, **Revoke** the token. [measured: Revoked shows 0.7 s after the click]
  2. Still-open sessions lose access. The first failed read came 0.1 s after the revoke, and there were no good
     reads after it [measured R5]. An earlier measurement put Archil ending open mounts at up to ~30 s
     [measured A2, `results/access.md`].
  3. A new connect with the token is refused at once, even while Archil is failing [measured: deployed fault
     runs].
  4. If the reader still needs access, give them a **new** token, with an end date.
  5. Machines do not keep the token (since keys, 2026-12-12): each keeps per-session keys in the store
     `sudo drive2disk store` prints (`sessions-held.json`, root's; `view-key`, the person's, status only). A key
     follows its token's rules, so revoked, they open nothing [measured: race `keys`, 403 revoked]. A machine set
     up before keys keeps `token` and `guard-token` there until its next run deletes them. The token itself is only
     in the pasted command: shell history, chat, notes.
- **Check:** in the ledger, no `creds` row for that token remains after the next reconcile, normally within
  seconds. If rows stay `dead`, see "Archil outage". Until those rows are gone, the Archil users exist and
  copied mount credentials may still work.
- **Prevent:** give tokens an end date. The end date is also written onto each Archil user (`expiresAt`), so
  Archil itself ends the access even if this service is down. A token with no end date has no such backstop.

### A token with write access to a shared space leaked
- **Exposure:** everything a reader token can read, and also **write, overwrite and delete** every file in the
  spaces ticked "can write" for it. Archil keeps no version history, and this service keeps no copy.
- **Do:**
  1. **Revoke** the token at once, as for a reader token. The service deletes the token's Archil users within
     seconds (none left 8 s after a revoke [measured, P3]), and from then on the revoked machine can neither
     change the space nor see what others write:
     - its writes: in P3 the last one to reach the space was written 0.1 s after the revoke, and none of the
       ~640 it made over the next 11 minutes arrived [measured, P3]. But in a later run all six rclone writes
       made 0–6 s after the revoke reached the space, while in another the same uploads got 403 [measured, 2
       runs, `results/raw/spaces-20261211/pass5/gc3`, `gc4`]. **Assume a revoked writer can still change the
       space for several seconds after the revoke**; the window is not bounded by a measurement;
     - new files others write: it read one file written 0.1 s after the revoke and none of the next 200
       [measured, P4];
     - files it already had open or cached: reads stopped between 0.1 s and 44 s after a revoke [measured, R5].
     What the revoked machine's person sees: with the native Archil client, saves fail ("Permission denied")
     within about a second [measured, S6 and P3 re-scored]; with the rclone route, saves *succeed* into rclone's
     cache and are then refused by Archil (403) or, for a few seconds, still land [measured, gc3, gc4]. The
     reader's guard (`drive2disk guard`, started by the one command when a writable space is mounted) checks
     every 15 s and unmounts the space, leaving a notice file in its place, so an honest user is told. A hostile
     user can stop the guard; that only stops the warning, not the cut-off, which the service enforces.
  2. Then look at the space's files from a machine you trust (the admin's command mounts every space). Restore
     what you can from people's own copies; nothing else holds them.
- **Prevent:**
  - Give "can write" only where it is needed; read-only is the default in the token form.
  - Give write tokens an end date.
  - Keep your own copy of a space that matters (for example a nightly `rsync` from the admin's mount to storage
    you control). The service does not back spaces up.

### Archil mount credentials or S3 keys copied off a reader's machine
These belong to one session of one reader token. If you know which machine they came from and the token itself
did not leak, **End** that machine instead: on the admin page, under the token, each machine is listed by its
newest session (also one whose 3 days ran out but whose key can still renew it: "access ran out …; it can renew with
its key until …"; since pass 9) (`sudo drive2disk status` on the machine does not show it; the state file in the store, `session`,
does), with when it connected and when its guard last checked. End ends the machine, not one session: every
session of its line, including one renewed since the page was drawn (since pass 9). It deletes their Archil users
before it answers [measured P12: 0.2 s, credentials left 0], cuts a writable space on that machine with a notice naming the
admin [measured P12: 10.0 s], and leaves the token's other machines working [measured P12]. The machine can
connect again by running the command, so if the person or the machine is not trusted, revoke the token instead.
Otherwise revoke that token, as above. Revoking deletes every Archil user made for it, in every session.
[measured]
Even if nobody acts, they stop working by themselves: every Archil user is made with an expiry 3 days after its
session started, kept by Archil's own clock, and the service deletes them 5 minutes before that [measured on a
faults deploy with a 3-minute life: writes stopped reaching the space 0.5–2.5 s before Archil's expiry, M2;
production: P17].

### A machine's keys were copied (a copied store, a cloned disk), or a notice says so
- **Exposure:** that machine's access (its token's folders, and write to its spaces), renewable without the token
  by `sudo drive2disk reconnect`, until the copy and the machine collide or the token is revoked. Each session
  lasts 3 days, and a key renews only within 30 days of the start of the session it belongs to, so a copy nobody
  renews is useless after 3 days. One that keeps renewing (each renewal starts a new 30 days) is caught when the
  machine renews by key, when the machine's guard sees that its session was renewed from elsewhere (it then
  reconnects once by itself, which presents the old key and ends the copy's line; since pass 9), or when the owner
  runs the token command again (that ends every session of the machine's earlier line, the copy's included; since
  pass 9). Until one of those, or an End or revoke, nothing bounds it.
- **What the service does by itself:** each reconnect rotates the key: the session it renews ends with the
  answer, so only the newest key works. When the machine and the copy both reconnect, the second one presents a key
  that has already rotated. The service then ends every live session of that machine's line, everywhere, and
  answers `key-stale`. If both reconnect at the same moment, one is told to try again (`renew-raced`) and its
  retry finds the copy the same way [measured: race `rotate`, fa8eb98, both orders; Archil clean at the first
  look]. The machine's notice then says "a copy of this machine's key was used elsewhere" (or "access was renewed
  from another place", if the copy renewed first). On production, the first machine's space was cut 11 s after
  the copy's attempt [measured once: P16].
- **Do:** if the machine's owner did not renew it from elsewhere, treat the token as leaked to whoever has the
  copy. Revoke it (above) and give the person a new command. If only that machine's access is in doubt, **End**
  the machine on the admin page instead: End ends every session of that machine's line, the copy's renewals
  included, and is final for renewal (a reconnect afterwards is refused `session-ended`) [ran-model; deployment:
  pass 9 races].

### The admin token leaked (`DS_ADMIN_TOKEN`)
- **Exposure:** it opens the admin page and reads every folder. The holder can create reader tokens, add or
  remove folders, and press Disconnect.
- **Do:**
  1. Replace it with the admin page's own command: "Replace the admin token". Run it in `app/worker`,
     logged in to Cloudflare. It puts a new random secret and prints it once: save it straight into the password
     manager.
     - **[measured A10]:** the new token works at once. The old one is refused, and every reader session made
       with the old admin token is deleted at Archil, within 3.1 s.
  2. **Review the token list.** Revoke every token you do not recognise, or that was created or last used while
     the old token was exposed (the columns are Created and Last used).
  3. **Review the folder list.** Remove any folder you did not add. A folder can only come from what the
     connected Google account can see.
  4. If the admin page says Google is disconnected and you did not do that, reconnect.
- **Do not** paste the new token into chat or a ticket. Only the replacement command shows it.

### The Archil API key leaked (`ARCHIL_API_KEY`)
- **Exposure: total for Archil.** The holder can read every disk (all synced Drive text), create users, and
  delete disks.
- **Do:**
  1. Create a new key in Archil's console. [untested: whether Archil allows two live keys during a rotation]
  2. Put the new key, then revoke the old one in Archil's console. There is a gap between the two in which the
     service cannot reach Archil. Reconciles fail and retry every 30 s, and nothing is lost [reasoned].
     ```bash
     read -rs K && printf %s "$K" | npx wrangler secret put ARCHIL_API_KEY; unset K
     ```
  3. Replace the key everywhere else it is stored: any development environment or CI that holds the same key.
  4. **List what exists at Archil, and compare it with the ledger.**
     - The audit deletes only users named by this service (`admin-…`, `r-…`) with no row, and disks named
       `dsf-<this instance's tag>-…` with no row.
     - An attacker's users or disks under other names are **not** touched: list every disk and every disk's
       `authorizedUsers`, and delete by hand what you cannot account for.
     - The disk named in `ARCHIL_DISK_ID` is the bench disk (outside the ledger).
  5. If data on a disk may have been changed (the key allows writes), remove the folder and add it again. That
     rebuilds the disk from Drive, and Drive is the original.
- **Note:** a key leak does not expose Google. The Drive grant lives in the Durable Object, not at Archil.

### The Google grant or client secret leaked
- **Exposure:**
  - The **refresh token** lives only in the Durable Object's storage. Reaching it needs code running in the
    Worker, which means a Cloudflare compromise: see the next section. It grants `drive.readonly` on the
    connected account.
  - The **client secret** (`GOOGLE_CLIENT_SECRET`) alone gives no data, but with it someone can pose as this
    app on a consent screen.
- **Do (refresh token suspected):** press **Disconnect** on the admin page.
  - It revokes the grant at Google first, then removes every folder disk and every reader credential.
  - **Warning (gap 46):** Google ends the app's **whole** grant for that Google account: every token this OAuth
    client holds for the account, including other connections to the same account (a test driver's token got
    `invalid_grant` afterwards) [measured, `results/gaps.md`]. That is why the service never disconnects on its
    own and why no other route does it.
  - Alternative: the account owner removes the app at their Google account's "Third-party access" page. A revoked
    grant answers `invalid_grant` [measured, gap 46]. The folder then shows "Google access expired or was
    removed: connect Google again" [reasoned from `src/folders.ts`].
- **Do (client secret):** in Google Cloud Console, open the OAuth client, add a new secret, put it, then disable
  the old secret [untested in this project].
  ```bash
  read -rs S && printf %s "$S" | npx wrangler secret put GOOGLE_CLIENT_SECRET; unset S
  ```
  Existing refresh tokens keep working across a secret change [reasoned from Google's documentation, not tried
  here].

### The Cloudflare API token or account leaked
- **Exposure: everything.** Secrets cannot be read back through the API, but whoever can deploy can deploy code
  that reads them, and reads the Durable Object, including the Google refresh token and the token hashes.
- **Do, in order:**
  1. Roll or delete the token (Cloudflare dashboard: My Profile, API Tokens). For an account compromise, also
     reset the password and 2FA, and review the members.
  2. Check what is deployed. Redeploy from a commit you trust:
     ```bash
     npx wrangler deployments list
     ```
     ```bash
     npm run -s deploy
     ```
     The running object kept its old variables for over 5 minutes after one deploy [measured]; expect the same of
     secrets after a deploy or a `wrangler secret put` [reasoned: they are in the same env], so a leaked value can
     stay usable that long. Deploy only the production entry (`src/index.ts`, as `wrangler.jsonc` names it), never the
     test build (`src/dev/index.ts`).
  3. Rotate **every** Worker secret: `DS_ADMIN_TOKEN` (the admin page command), `ARCHIL_API_KEY`,
     `GOOGLE_CLIENT_SECRET` and `MS_CLIENT_SECRET`, and delete any old test secret still set (`D_ADMIN_KEY`,
     `GOOGLE_API_KEY`, `DS_QA_KEY`): the production Worker reads none of them. Follow the sections above.
  4. Disconnect Google and connect again: the refresh token may have been read. Read the gap-46 warning first.
  5. Revoke every reader token and issue new ones. The stored hashes are SHA-256 of 32 random characters, so
     they cannot be reversed, but planted code could have logged tokens as they arrived.

### A test secret leaked (`D_ADMIN_KEY`, `DS_QA_KEY`)
These keys open routes that only the test build (`src/dev/index.ts`) has. The production Worker contains none of
those routes (`npm run check:bundle` shows it), so on production the keys open nothing.
- **Check:** `curl -s -o /dev/null -w "%{http_code}\n" -H "x-admin-key: x" $BASE/ds/folders` prints 404, and so does
  `POST $BASE/me/qa-signin`.
- Delete the secret from the production Worker if it is still set (`wrangler secret delete D_ADMIN_KEY`), and rotate it
  on any test Worker that uses it.

## Failures

### Archil outage, or deletes failing
- **What happens** [measured: deployed fault runs]:
  - A revoke answers at once, reports how many credentials it could not delete yet, and the token is refused for
    new connects at once.
  - The rows stay `dead`. The alarm retries every 30 s, and the leftovers were gone 18–33 s after Archil
    recovered.
  - A restart or a deploy in the middle loses nothing: Archil was clean 20 s after a deploy, from the rows alone.
- **Risk while it lasts:** if Archil's data plane is up but its control API is down, a revoked reader's
  **already-open** mount can keep reading until the delete goes through. Tokens with an end date are capped by
  Archil's own `expiresAt`.
- **Do:** watch `creds` drain in the ledger. Nothing to run. If it is urgent and one reader must be cut now,
  delete that reader's Archil users in Archil's console, by the nicknames the ledger shows. The reconcile then
  finds them gone.

### Archil answer lost on a create
A connect may fail with 500 while Archil did make the user.
- The row was written first, with the nickname, so the reconcile finds the user again by name and deletes it.
- Archil lists a new user up to ~350 ms late [measured], so a pending row is looked up again for 2 minutes
  before it is given up [measured: the fix for the only deployed-only bug].
- Every Archil call gives up after 30 s, so a create cannot land after those 2 minutes.
- A disk create is idempotent by name [measured], so a disk whose answer was lost is adopted by creating it
  again. A removal waits out the same 2 minutes before it trusts that a disk never landed [model: Tear pass 4].
- The hourly audit is the last backstop.

Nothing to do.

### Durable Object stuck, or running old code
- **After a deploy**, the running object keeps the old code and the old variables (and, we expect, secrets [reasoned]) for a while:
  about 140 s once, 300–330 s another time [measured: the fault route answered 400 until 00:06:44 after a
  deploy at 00:01:16, while the deployed version had no fault flag]. Do not wait a fixed time: open `$BASE/admin/api/ledger`
  (admin token) until its `build` is the commit you deployed (`npm run deploy` sets it; `-dirty` if the tree had
  changes) and `faults` is false, before judging a fix or trusting a rotation.
- **Alarm missing:** `due` set with `alarm` null in the ledger should be impossible. The alarm is re-derived
  from rows after every request and every alarm. Any admin request (opening the ledger counts) re-arms it. If it
  stays null, capture the ledger output (redact nothing: it holds no secrets, only hashes and names), then
  redeploy: the first request after a restart re-derives the alarm.
- **Errors in a loop:** a past-due retry runs at most every 30 s, never every second. Faster repeats in the logs
  are a bug: capture them.

### Sync stuck, or a folder in error
- On the admin page, the folder card shows the state and the last error in plain words. "Google access expired
  or was removed: connect Google again" means the grant ended (`invalid_grant`): press Connect Google.
- While the Google OAuth app is in "Testing", Google ends its refresh tokens after **7 days** [docs, gap 1 in
  `results/gaps.md`]. Expect this weekly until the app is published, or use a Personal-mode project.
- A manual Sync is remembered across restarts (`wanted`) [reasoned].
- A large folder: syncs of 20,000 files needed the raised CPU limit in `wrangler.jsonc` (`limits.cpu_ms`). Do
  not lower it.
- If one folder is wedged, **Remove** it and **Add** it again from the same Drive link. The disk is rebuilt from
  Drive [measured A8/A1: removal in 3 s, ready again in 44 s for a small folder].

### A shared space deleted by mistake, or its files wiped
- **There is no undo.** Deleting a space deletes its Archil disk, and the files exist nowhere else. The page asks
  for the space's name to be typed, and the server refuses a deletion without it (the check is in
  `Folders.remove` itself, so every route, development ones included, needs the name).
- **Do:** stop further damage (revoke the token that did it, if it was a person with write access), then restore
  from your own copies into a new space.
- **Disconnecting Google does not touch spaces**: their rows, disks and tokens stay. A token that had only Drive
  folders is deleted [model: `disconnect-keeps-spaces`; Disconnect itself has not been run on the deployed
  Worker, by the owner's rule].

### Leaked Archil users or disks (cost, or exposure)
- Users: the hourly audit deletes users whose nicknames this service makes (`admin-…`, `r-…`) and that have no
  row.
- Disks: it deletes `dsf-<instance tag>-…` disks with no row. The instance tag is minted once per Durable Object
  (kv `ds:instance`), so a development copy of the Worker on the same Archil key never deletes production's
  disks, nor production a development copy's [model only: not run against real Archil].
- Older disks named `ds-…`, and anything not named by this service, are never deleted automatically: review them
  by hand.

### Google changed, or quota
- Sync errors at Google (quota, 5xx) are retried by the next tick.
- The revoke at disconnect forgets the grant only after Google answers 200 or 400. A 5xx or 429 keeps it and
  retries [model only].

## Things to know before an incident

- **Disconnect is only on the admin page**, behind the admin token. It ends the app's whole grant for that Google account (gap 46).
  Never press it to "fix" one folder.
- **Test routes are not in production.** Fault injection, demo seeding, QA sign-in and the evaluation routes (`/ds/*`,
  `/bench/run`) are in the test build only ([dev-routes.md](../../docs/reference/dev-routes.md)); production answers
  404. Race tests that inject faults (`test/deployed-races.mjs`) run against a separate test Worker, never this one.
- **A token keeps at most 25 machines (sessions).** The 26th connect ends the oldest session's access. On a
  writable space, that machine's guard unmounts the space and its notice says the token was used on too many
  machines. Give each person their own token rather than sharing one across a team.
- **Writers have a guard.** `drive2disk guard` runs as root on each machine with a writable space and takes the
  space away (its link in `~/drive` becomes a notice) when that machine may no longer write it. `drive2disk
  status` says whether it runs (as the person: from the guard's record of its last check, `guard.status`);
  `sudo drive2disk status` also restarts it. Each run of the one command ends the guard it finds and starts one
  of the copy it installed; any guard not of that copy (an older version's, two at once) is ended by the next
  `sudo drive2disk status` or run. A guard whose program is replaced stops; it never restarts itself. If someone says their saves "vanished", ask for
  `~/drive/ACCESS-ENDED.txt` and `guard.log` in the folder `sudo drive2disk store` prints (run by that person: sudo tells it whose home is meant). Files rclone had not confirmed as
  uploaded are copied to `~/drive-unsaved` (never uploaded on their own; some may have reached the space after all,
  so compare first). If that copy failed, the notice names the cache folder under `/var/lib/drive2disk/`.
- **Where the reader keeps things** (since 2026-12-12). Root's state, session keys, logs, rclone caches and mount
  points: `/var/lib/drive2disk/<uid>-<hash of the home's path>/`, printed by `drive2disk store`. It is root's and
  closed (0700); the person, and no other local user, may pass through it (an ACL entry) to their mounts, state and
  key. **No token is stored** by the program [measured P13]; the pasted command itself, which holds the token, may
  still be in the person's shell history (the token works until it is revoked or ends): `sessions-held.json` (root's, 0600) lists every session the machine
  named and the service has not said ended, the one in use included, each with its two keys (`dsk_`, root's: the
  guard's checks and giving the session back; `dsv_`, a copy of which is `view-key`, the person's, 0600: their
  `drive2disk status`, which can only ask about this session). The service keeps only the keys' hashes. A key
  speaks for its one session under its token's rules: revoked, ended or (admin) replaced, it is refused.
  **Copying a store, or cloning a machine's disk, copies its keys**: treat the clone as a copy of that machine's
  access and End the session on the admin page if it should not have it. A machine set up before keys moves to
  them the next time the command runs, even with no token (`curl … /get | sudo sh`): root's old copy
  (`guard-token`, never the person's `token`) is used once, then both are deleted [measured P14].
  In the home: `~/drive/<folder>` is a link to the mount point; `~/drive/README.md`, notices and `~/drive-unsaved`
  are written as the person. Root reads nothing from the home.
- **Whose home** the command and `sudo drive2disk` act for: the person who ran sudo (`SUDO_UID`), never `HOME`;
  run by root itself, root's home (an admin setting up another person's home as root sets `DRIVE2DISK_HOME`, in a
  root shell that is not under sudo, e.g. `su -`; under sudo, `sudo -i` included, `DRIVE2DISK_HOME`,
  `DRIVE2DISK_STORE`, `DRIVE2DISK_ROUTE` and `DRIVE2DISK_GUARD_EVERY` are refused, not ignored).
  Only the token (when given) passes through sudo, and Python runs isolated (`-I`), so nothing in the person's home (a Python
  user site, a `.curlrc`) is loaded by root. A home that other users may write is refused.
- **A machine set up before 2026-12-12** (state in `~/.config/drive2disk`, mounts inside `~/drive`): the command
  refuses and lists what to undo by hand (`umount -l …`, `kill …`), found from the mount table (mounts root made at
  `<a home>/drive/<name>`) and root's own processes (a guard holding a lock in `~/.config/drive2disk`); a user's
  process named like one is ignored.
  It no longer reads or changes anything in the old folder; delete it once the mounts are gone.
- **Renewing without the token** (since 2026-12-12): `sudo drive2disk reconnect`, or the one command with no
  token (`curl -fsSL <service>/get | sudo sh`), renews the machine's access with the keys it holds. It presents up
  to 4 keys: the one the service says is still live first (it asks about every key it holds), then the newest, so
  attempts whose answers were lost cannot push the working key out (since pass 9). Each renewal ends the session
  it renews, so a key works once. If the service cannot be reached, or answers that it is busy, before anything
  is taken down, nothing is. If an earlier request from the same machine is still being answered (`renew-raced`),
  it waits 2, 4 and 6 s and tries again; after three such answers it says so, and the mounts are already down:
  run it again a minute later. An attempt the service refused with any coded answer is dropped at once (it was never
  handed out); one with no answer, or a proxy's error page, is kept. **A renewal that fails for now** (the service
  unreachable or failing, three `renew-raced`, a mount failure) keeps the session it can still renew, with nothing
  mounted, and the guard tries again every hour; `drive2disk status` says "Renewal: the last one failed …"
  [reader tests; since pass 9: before, the machine was left with no session named and no guard].
  Refused for good (the token revoked or ended, the session ended by the admin, a copied key used, every key
  presented more than 30 days old): "This machine's access cannot be renewed: …". The person then needs a new
  command.
- **Sessions last 3 days** (since 2026-12-12). A session is held for 72 h minus 5 minutes from its connect (never
  past its token's end date), and its Archil users expire at 72 h by Archil's own clock. When the time comes, the
  service deletes them and the session ends as `expired`, whether or not the machine is on [measured on faults
  deploys with 60 s, 3 min and 10 min lives: rows and Archil users gone 1 s after the expiry, across a redeploy too;
  production `f1b2297` and `101b995`: P17 checked the 72 h values at connect; P18, a real 72 h run, is untested]. On the machine:
  - 12 h before, `~/drive/RENEW-SOON.txt` says when and what to run. A machine with no space it writes to renews by
    itself then (at most once an hour; `guard.log` says so). A machine that writes to a space does not, because a
    renewal remounts the space and could cut a save in half: the person runs `sudo drive2disk reconnect`.
  - 10 minutes before, the guard takes writable spaces away with a notice ("renewed every 3 days and was about to
    run out … Nothing is lost") and copies files rclone had not confirmed to `~/drive-unsaved` [measured M3: cut
    59 s before the end with the threshold set to 60 s; 303 writes, none lost]. If the service cannot be reached,
    the guard goes by the expiry it last heard, on the machine's clock.
  - `drive2disk status` says when access runs out, and whether the machine renews by itself (only while its guard
    runs: `sudo drive2disk status` starts it, on every machine holding a session or a renewal still to retry);
    if the session was ended it says `ACCESS ENDED:` and why, exit 4; after the expiry it says
    `EXPIRED` and exits 4. A renewal by key works
    for 30 days from the session's start, so after a weekend away, `sudo drive2disk reconnect` is enough.
  - A reader from before this change has no expiry logic: its guard sees the session end at the expiry and cuts
    the space within seconds [measured M4: 2.8 s after], but its notice gives the wrong reason ("the token was used
    on too many machines, or the admin ended it"). It updates itself the next time the command runs.
  - **Deploying this change**, every session that already exists is given 72 h from the deploy: they all run out
    together. Deploy it early in a working week, and tell people to run `sudo drive2disk reconnect` (or the one
    command) within 3 days.
  - Test deploys can shorten the life (`{"kind":"session-ms","n":<ms>}` on the fault route); with faults off it
    answers 403 [P17].
- **Running the command again** on a machine ends that machine's earlier sessions at the service (passed as
  replaced), so re-runs do not use up the token's 25 sessions. The machine names each session itself and records
  it before it asks, so a session whose answer was lost (a timeout) is ended by the next run too. A run that fails
  after connecting gives its session back (`/r/release`); sessions of a token used before on the machine are given
  back each with its own key (or, from before keys, with the token kept with it). If the service cannot be reached, they stay in `sessions-held.json` for the next run. From
  the moment a run has taken the old mounts down, its state names no folder and no session, so a run that fails
  leaves nothing for the guard to cut. One run, or guard check, or guard start, at a time per home (a lock).
- **Who can save in a space.** A person who is not root and may write a space gets the rclone route: every file
  shows as theirs, and other local users are locked out of their mount. With Archil's own client, only root can
  save in a space on that machine (the client keeps each file's owner and has no option to map it) [measured];
  the command says so when that happens.
- **Archil's lists lag, both ways [measured].** A new user is listed 67–347 ms after its create answered;
  a deleted user is sometimes still listed for up to ~2 s after its delete answered 200 (one race run: listed at a re-read 1 s later, gone at 2 s). A user you see in
  the Archil console with no ledger row may be one of these: look again a few seconds later before treating it
  as a leak. The hourly audit deletes real ones.
- **No secret goes into chat, logs, tickets, commits or evidence files.**
  - Secrets enter only through `wrangler secret put` (or the replacement command on the admin page).
  - Redact token values in any output you share.
- **What each secret opens:**

  | Secret | Opens | Rotate with |
  |---|---|---|
  | `DS_ADMIN_TOKEN` | admin page; all folders | admin page command |
  | reader token `dsr_…` | its folders read-only; spaces ticked "can write" read-write | Revoke on the admin page |
  | `ARCHIL_API_KEY` | every Archil disk, read and write (shared spaces included) | Archil console, then `wrangler secret put` |
  | `GOOGLE_CLIENT_SECRET` | posing as the app on consent | Google Cloud Console, then `wrangler secret put` |
  | Google refresh token (in DO storage) | `drive.readonly` on the connected account | Disconnect, then connect |
  | Cloudflare API token | deploys, so everything | Cloudflare dashboard |
  | `D_ADMIN_KEY`, `DS_QA_KEY` | nothing on production (test-build routes only) | delete from production; rotate on the test Worker |

## Not covered or never rehearsed
- Archil key rotation, Google client-secret rotation and Cloudflare token rolling: [untested]. These are the
  other services' consoles.
- A write token whose end date passes while a space is mounted: the session's life is capped at the token's end
  date, so the guard cuts the space 10 minutes before it, as for an expiry [reasoned from the code; untested
  on the deployment].
- A real 3-day session running out on production (P18): [untested]. The 3-day values were checked at connect, and
  the expiry itself only with shortened lives on a faults deploy.
- What Archil does when two people save the same file at the same moment: documented as last-write-wins, not
  measured here.
- Disconnect (A9) has never been run on the refactored Worker, by the owner's rule. Its order (Google first,
  then stores) is [model only].
- Restoring a Durable Object's storage: there is no backup. Its state can be rebuilt (connect Google, add the
  folders again, issue new tokens), and Drive stays the original for all Drive text. **Shared spaces are the
  exception**: their disks are the only copy, and a lost Durable Object loses which disk was which space (the disk
  names carry the space's name, so they can be found and mounted with the Archil API key).
