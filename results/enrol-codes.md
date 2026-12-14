# Grants by identity and one-time enrolment codes

Commits on `drivesearch-e2e`: db4afb7 (service and reader), c84c448 (model test).
This is the token layer underneath the planned Access sign-in and MCP. Nothing here has been deployed.

## What changed

- **A grant is a token row with an owner.** `createToken({ owner: email, ... })` stores the hash of a random value
  that is then dropped. It returns no token and no command, so nobody holds anything that opens it. Revoke, End, the
  per-token machine limit and the ledger work on it unchanged. `[tested]` (model setup throws if a grant comes back
  with a token or command)
- **One-time codes (`dse_`, table `ac_enrol`).** `mintEnrol(email, grant?)` makes a code that can connect for 15
  minutes, and returns the usual one command with the code in place of the token. It refuses when the email has no
  active grant, and when it has several and none was named.
- **The code is spent at the connect's commit, not before.** `who()` resolves an unexpired, unused code to its grant
  without spending it, because the reader asks `/r/status` before `/r/connect`. Only status and connect accept a code;
  release refuses it (`enrol-code`). The connect's synchronous commit spends the code
  (`UPDATE … WHERE used_session IS NULL AND expires_at > now`). A second connect that got that far with the same code
  hands out nothing and is told `enrol-used`.
- **A code limits connecting only.** The session's life and renewals come from the grant, exactly as for a token.
- **Reader** (`reader/connect.py`):
  - A machine whose code connect was handed out but whose answer was lost runs the same command again. It is told
    `enrol-used` (with the grant's id) and renews with the keys it recorded for that grant instead.
  - Release with a code falls back to each session's own key.

## Checks

| Check | Result |
|---|---|
| `tsc --noEmit` | clean `[tested]` |
| `npm run lint:reader` (lint + reader-cut) | 49/49 pass `[tested]` |
| Access model, existing moves, after the service change | 300/300 `[tested]` |
| Access model with the code moves added (full mix) | 100/100 `[tested]` |
| Access model, `TEAR_FOCUS_CODES=1` (only g's moves) | 300/300 `[tested]` |

The model's new reader `g` is a grant. Its moves:

- mint a code;
- connect with the newest or the oldest code, including two machines racing on one code, a lost answer, a give-up,
  and a machine enrolling again;
- renew by key, revoke g, and time past a code's end;
- restarts and lost Archil creates.

New invariants:

- `one-session-per-code`;
- `code-limits-connecting-only`: an expired code hands out nothing, and a session made with a code lasts a session's
  life.

The existing invariants (revoke, holders, lineages, keys, alarms) now also cover g.

### Plants: each new invariant fails when the rule is broken

These were temporary edits to `src/access.ts`, restored after each run, with `TEAR_FOCUS_CODES=1` and 300 runs.

| Plant | Caught by | Runs to failure |
|---|---|---|
| The commit never marks the code used | `one-session-per-code` | 2 |
| The session's end set to the code's end | `code-limits-connecting-only` | 2 |
| Expiry ignored in `who()` and at commit | `code-limits-connecting-only` | 5 |

## Not tested

- ~~Nothing deployed~~: since done; see "Live" below.
- `[untested]` **Reader recovery not run on a machine:** the `enrol-used` → renew-by-key path was not run on a real
  machine, and reader-cut has no case for it yet.
- `[untested]` **No admin page control for grants yet** (Access sign-in and MCP: see "Live" below).

## Live: sign-in through Access and /mcp (13 Dec 2026)

Deployed builds 3b23880, then 1cb25f3 with the reader fix. Sources: `src/mcp.ts`, `test/mcp/local-e2e.mjs`.

**Setup** `[tested]`:
- an Access for SaaS (OIDC) app with one-time-PIN sign-in and an allow-everyone policy (grants decide what an email
  reaches);
- the KV namespace `OAUTH_KV`;
- three Worker secrets, piped from the API response, never displayed.

**Local**: everything passed, see `raw/mcp-local-20261213/results.json` `[tested]`. This ran `wrangler dev` with a
stand-in OIDC app and a DCR client.

**Live, by probe** `[tested]`:
- `/get`, `/admin`, `/v2/admin` and the admin API are unchanged, and `/r/status` without a token is still 401;
- `/mcp` gives 401 with resource metadata;
- DCR registration works;
- the consent page names the client and warns about local apps;
- Allow redirects to the real Access authorization endpoint with PKCE (S256), the right callback and
  `openid email profile`.

**Live, by the person** `[tested]`:
- they added the connector and signed in with an Access one-time PIN;
- in a Claude Code cloud session, `status` returned their grant: two folders, read-only and writable;
- `connect_this_machine` returned a one-time command.

**Bug found and fixed.**
- First run in the cloud sandbox: the native connect spent the code, the native mount failed (no mount server
  reachable from a cloud sandbox), and the s3 fallback connected again with the same code. The service refused it
  (`enrol-used`) and nothing was mounted.
- The fix: once a code has a session in a run, later attempts go by the machine's keys. lint:reader 49/49.
- Second run, with a new code `[tested]`:
  - both folders mounted over rclone/S3, one read-only and the space writable;
  - `drive2disk status` and `drive2disk search` worked;
  - MCP `status` listed the machine, holding both folders, with the earlier attempt gone.

**Not tested** `[untested]`:
- claude.ai chat (not Claude Code);
- a machine on the native route connecting with a code;
- the code path for two machines racing over the network (covered by the model only);
- the admin page has no grant UI yet.
