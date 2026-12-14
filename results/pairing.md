# Machine pairing

Branch `drivesearch-e2e`. A machine with no token asks to be paired, and the signed-in owner of a grant approves it,
through the MCP server (an agent) or at `/me` (a browser). What crosses an agent's transcript is a pairing ID, which
opens nothing without a secret that never leaves the machine.

## How it works

1. **The machine asks.** `curl -fsSL <base>/get | sh` with no token (and no network secret for the host):
   - the reader makes a random secret `dsp_…`, keeps it in root's `pairing.json` (mode 600);
   - it sends only its SHA-256 and the host name to `POST /r/pair` (no auth);
   - the service stores a pending row (`ac_pair`) and answers with an ID such as `K7QX-2M4P` (8 characters from 31,
     no 0/O/1/I/L), valid 10 minutes for approval;
   - the reader prints the ID and how to approve it, and exits 3.
2. **The owner approves.** As the email Cloudflare Access signed in:
   - MCP: `connect_this_machine` with `pairing` (and optionally `folders`, titles or keys; `grant` when the person has
     several);
   - `/me`: an "Approve a machine" form per grant, with folder checkboxes and "keep this machine connected".
   The approval turns the pending row into an enrolment code (`ac_enrol`) whose value only the machine holds, with the
   chosen folders (`folders`), whether it renews (`renews`) and how it was approved (`via`). The answer names the
   machine and how long ago it asked, so a stranger's ID stands out.
3. **The machine collects.** The same command again, within 15 minutes of the approval:
   - the reader presents its secret; until approval, `/r/status` answers `pair-pending` (the reader shows the ID again,
     exit 3); after 10 minutes unapproved, `pair-expired` (the reader starts a new pairing);
   - once approved, the secret acts exactly as a one-time code: spent at the connect's commit, and from then on the
     machine's own keys stand in for it (the native-then-S3 fallback included);
   - `pairing.json` is deleted once a session is handed out.

## Rules

| | Approved by an agent (MCP) | Approved in a browser (/me) |
|---|---|---|
| Session life | at most 24 h (`AGENT_SESSION_MS`) | 72 h, as before |
| Renewed by the machine's key | re-keyed only while it lasts (another route, new credentials), never past its first end; after that `pair-again` | yes, 30-day window, as before |
| Folders | the subset chosen, or all of the grant's | the same, kept by every renewal |
| When it runs out | the reader asks for a new pairing (attended runs only); the guard does not renew it and writes a RENEW-SOON note saying so | the guard renews it as before |

- The folder subset is kept on the session row (`ac_session_names.folders`) and inherited by renewals, so a renewal
  never widens a machine's access to the whole grant.
- `no_renew` sessions drop off the admin page and `/me` once they run out (nothing can renew them).
- The guard's own renewal runs with `DRIVE2DISK_UNATTENDED=1`: it never starts a pairing nobody is there to approve.

## Smaller fixes in the same change

- **`reader/get.sh` no longer passes the token to package managers.** As root, it copies `DRIVE2DISK_TOKEN` into a
  shell variable, unsets it, and gives it only to the Python program. (review by a separate agent, risk 3.)
- **`/echo` is served only when `DS_DEV_ROUTES=1`.** On production it told a sandbox the length of an injected header
  and whether it matched the stand-in token. (review by a separate agent, risk 7.)

## Checks

| Check | Result |
|---|---|
| `tsc --noEmit` | clean `[tested]` |
| `npm run lint:reader` (lint + reader-cut) | 52/52 pass `[tested]` |
| Access model, `TEAR_FOCUS_PAIR=1` (pairing moves only) | 100/100 `[tested]` |
| Access model, full mix with pairing moves | 300/300, before and after the re-key rule `[tested]` |
| Access model, `TEAR_FOCUS_PAIR=1`, after the re-key rule | 200/200 `[tested]` |
| Local end to end (`test/mcp/local-e2e.mjs`, wrangler dev + stand-in OIDC) | all expected `[tested]` |

Reader cases added (`test/reader-cut.py`):

- no token anywhere: only the hash leaves (`/r/status`, then `/r/pair`), the secret is in a 600 file and is in no
  request, the ID and both ways to approve are shown, exit 3;
- the next run presents the secret: `pair-pending` shows the ID again and keeps the file (exit 3); `pair-expired`
  drops it and starts a new pairing with a new secret;
- a held session with `renews: false`: an attended run asks for a new pairing; an unattended (guard) run does not, and
  fails with the reason.

Model moves added (`test/tear/access.tear.ts`, machine `p` of grant `g`): pair; pair one that is never approved;
approve the newest or oldest via agent or browser, for all folders or `fa` only; connect with the newest, oldest or
never-approved pairing, with lost answers and repeated runs; renew by key. New invariants:

- `pairing-as-approved`: a session is handed out only for an approved pairing, with no folder outside the approved
  subset, and `renews` matches the approval (`agent` never);
- `pairing-rules-kept`: at quiet, every later session of a lineage an agent approved is also not renewable and ends no
  later than the first; every session of a lineage has the first session's folders; no credential lies outside them.

Plants (each restored afterwards, `diff` clean):

| Plant | Caught by | Runs to catch |
|---|---|---|
| `renewer()` renews agent sessions (before the re-key rule) | `pairing-rules-kept` | 29 |
| ...and the `pair-again` refusal removed too | `machine-keeps-a-key` | 29 |
| the folder subset ignored at connect | `pairing-as-approved` | 34 |
| a renewal forgets the subset | `pairing-rules-kept` | 310 (not caught in 200) |
| an agent approval made renewable | `pairing-as-approved` | 6 |
| a re-key of an agent session extends its end (after the re-key rule) | `pairing-rules-kept` | 29 |
| a re-key of an agent session becomes renewable (after the re-key rule) | `pairing-rules-kept` | 29 |
| a code made at pairStart (connects before approval) | `pairing-as-approved` | 3 |

A first attempt at the last plant (skipping the `pair-pending` check) changed only the error the machine got (`unknown`),
not what it could do: it was not a bypass, and the model correctly passed it.

Local end to end: `POST /r/pair` 200 with a well-formed ID and 600 s; the secret at `/r/status` 401 `pair-pending`
with the same ID; a malformed hash 400; `connect_this_machine` lists `pairing` in its input schema; approving with no
grant answers `isError` "No folders are shared" through MCP and 400 `no-grant` at `/me/api/pair`.
`[untested]` locally: the setup text's pairing steps (the stand-in user has no grant, so the tool answers "no folders").

## Live (this Claude Code cloud sandbox, `archil-spike-d`)

Run as root in a separate home and store, so the sandbox's existing mount was not touched. The approvals went through the
person's MCP connector in this session (`connect_this_machine`), as the agent.

Attempt 1 (build 73b0289) found a bug:

- **First run failed** `[tested]`: a machine's first run has no store yet, and saving `pairing.json` raised
  `FileNotFoundError` after the service had issued an ID. Fixed in 3de7676 (the reader makes the store first). The
  reader-cut case now starts with no store, and fails without the fix.

Attempt 2 (build 3de7676) found another:

- the ID was printed, the secret saved 600 root; a second run before approval showed the ID again (exit 3) `[tested]`;
- **folders lost**: the connector's tool list was from before pairing (it declared only `grant`), and it passed `pairing`
  and `folders` through anyway, but `folders` as text. The service ignored it and approved every folder. Fixed in
  47e43a2 (a JSON list or comma-separated text is accepted);
- **collect failed**: native connect spent the pairing, the native mount failed (sandboxes cannot reach Archil's mount
  servers), and the S3 attempt in the same run, by the machine's key, was refused as a renewal (`pair-again`). The
  reader gave the session back (MCP status listed only the old machine afterwards). Fixed in 47e43a2: an agent's session
  may be re-keyed while it lasts, never extended.

Attempt 3 (build 47e43a2) `[tested]`:

- the test store still held attempt 2's keys (that session was given back); the run asked for a new pairing (ERAQ-7RK3);
- `connect_this_machine` with `folders: ["Reports"]` answered "Approved … for machine "vm" (it asked 3 s ago) … Reports";
- the next run mounted Reports only, read-only, over rclone/S3 (native failed first, then the re-key): 12 files;
  `touch` refused with "Read-only file system"; `pairing.json` gone;
- `drive2disk status`: "Renewal: none; this machine was approved for one session, which runs out in 23 h 54 min";
- MCP `status`: "holds Reports, ends 2026-12-14T15:56Z (one session, not renewed)";
- running the command again while connected: "approved for one session, which its key does not renew", a new pairing
  ID, exit 3, and the mount kept (still 12 files);
- the admin's End on that session: credentials deleted in 103 ms; reads stopped between 16 and 21 s after (S3 cut,
  in line with `results/access.md` A2); the test home was then unmounted and removed.

Seen on the way, not caused by pairing: the container restarted at 15:09 UTC. Both rclone mounts of the sandbox's
earlier session and its guard were gone. `drive2disk status` (which restarted the guard) still said "Access: active"
and the links under `~/drive` led to empty folders. `[tested]` that this happens; not fixed here.

## What was not tested

- `[untested]` A pairing approved at `/me` in a real browser (the form is covered only by the local page check).
- `[untested]` An agent session running out after 24 h on production, and the guard's RENEW-SOON note for it.
- `[untested]` The connector re-reading the tool list (it still has the pre-pairing schema; the arguments worked anyway).
- `[untested]` Prompt injection: an agent approving an ID it was fed. The approval names the machine and its age; sandbox
  host names are generic, so that helps little there.
- `[untested]` `POST /r/pair` under load from strangers. Pending rows are capped at 500 (the oldest go first) and pruned a
  day after they expire; there is no per-address rate limit.
