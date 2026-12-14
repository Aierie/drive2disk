# OWASP security review (13 Dec 2026)

A read-only review by a separate agent, against OWASP Top 10 2021, API Security Top 10 2023, ASVS 4.0.3 and the LLM
Top 10 2025, of `app/worker/` at commit `0fa3e9e`. The reviewer read the Worker, the admin page, `/me` and OIDC,
MCP, the access model and the reader. It sent a few unauthenticated, non-destructive requests to the live service,
and probed a local `wrangler dev --local` with a stand-in OIDC server. It changed nothing and printed no secrets.
I checked its main claims in the code before fixing them.

**Verdict: nothing critical or high.** The core access model held up: object- and function-level authorization,
hashed high-entropy tokens, single-use codes, the commit-time recheck, CSRF on `/me`, cookie flags, PKCE on the MCP
OAuth, and nonce and state checks.

## Findings and what was done

| ID | Finding | Severity | Status |
|---|---|---|---|
| D2D-01 | An MCP OAuth grant (lasting 30 days, open client registration, no revocation) can approve pairings | medium | **Fixed** (1a74d43): only a person approves a machine, at `/me?pair=…` in their own browser. `connect_this_machine` with a pairing ID returns that link and approves nothing. Checked by local e2e (`agent_gets_link`) and on production (`results/qa-e2e.md`). |
| D2D-02 | The pairing cap per source counted exact IPs, so rotating IPv6 addresses could fill the global cap of 500 | medium | **Fixed** (f97ae0d): an IPv6 /64 or an IPv4 address is one source (5 waiting); a /48 or /24 is one network (20 waiting); a missing address is one source; global bound 10,000. Reviewer's probe after the fix: 200×5, then 429 for the whole /64. |
| D2D-03 | The root reader used the server's `key`, `disk` and `s3.*` values in root paths and in rclone.conf without checking them | low | **Fixed** (f97ae0d): `grant_problem()` refuses any value that is not a plain name; Drive titles and search output lose terminal controls; printed commands are shell-quoted. A reader test plant that drops the key check is caught. |
| D2D-04 | The `/me` cookie still worked after logout | low | **Fixed** (f97ae0d): logout is recorded server-side, and cookies issued before it are refused. Reviewer's probe: 401 after logout. |
| D2D-05 | The id_token's `email` was trusted without `email_verified` | low | **Fixed** (f97ae0d): `email_verified: false` is refused, and so is a multi-audience token for another client. |
| D2D-06 | A `javascript:` folder link could be stored on the admin page | low | **Fixed** (f97ae0d): the link is built from the folder ID; the page links only to `https://drive.google.com/`. |
| D2D-07 | Under sudo without `secure_path`, root inherited the caller's `PATH` | low | **Fixed** (f97ae0d): root's `PATH` is fixed. |
| D2D-08 | `/bench/run` (a shell in an Archil exec VM) was reachable in production | low | **Fixed** (f97ae0d): only with `DS_DEV_ROUTES=1`. |
| D2D-09 | Google OAuth `state` not bound to the admin's browser | low | **Partly fixed** (f97ae0d): PKCE for Google and Microsoft consent. The state is still not bound to a browser: several flows open the consent link elsewhere, and a state can only be made with the admin token. `[untested]` PKCE against Google itself (it takes effect at the next Connect Google). |
| D2D-10 | Drive-controlled folder titles reach agent context (prompt injection) | info | **Accepted risk**, documented in `docs/security-model.md`; the damage an injected agent can do is now smaller, since it cannot approve machines. |
| D2D-11 | Text injection in `/admin?m=` and the escaped callback error | info | Escaped; left as is. |
| D2D-12 | Security headers | info | **Fixed** (f97ae0d): `nosniff` on every response, a strict CSP on `/me`, `base-uri 'none'` and `form-action 'self'` on the admin page. The admin CSP still allows inline script. |
| D2D-13 | A malformed `%` gave a 500 | info | **Fixed** (f97ae0d): environment token IDs are checked before use. |
| D2D-13 | Shell commands printed unescaped; raw terminal controls | info | **Fixed** with D2D-03. |
| D2D-13 | Unbounded rows per signed-in person (environment tokens, open client registration) | info | **Open.** |
| D2D-13 | `/r/status?session=` can refresh another session's "last seen" | info | **Open.** |
| D2D-13 | A leaked pairing ID can be approved first by another account | info | **Open, made smaller:** approving now needs a signed-in person in a browser, and the machine now says whose access it got (`Access: shared with you as "…" (you approved this machine)`). |

## Found later, outside the review

- **Archil's default disk user** (QA and the Archil spike, `results/oneuse-swap.md`): every disk Archil creates comes
  with a token user `<disk name>-default` that is read-write and never expires. Both production disks checked had it.
  Fixed in the working tree: deleted when a disk is created, and by the hourly audit on older disks.
- **A paired machine that was ended could not pair again** (QA, `results/qa-e2e.md`): it told the person to run an
  admin command they never had. Fixed in the working tree. This was a usability bug, not a security one.

## Evidence after the fixes

- tsc clean. The reader suite passes, including the D2D-03 case and its plant. Local e2e (`test/mcp/local-e2e.mjs`)
  exit 0.
- The access tear model passed 300/300 (3,600 steps) on the OWASP fixes, and 300/300 again on browser-only approval.

## Not tested

- The live OAuth and MCP flows as a phishing exercise; Google consent with PKCE.
- D2D-02 on production (the reviewer did not flood production, and neither did I).
- Whether any identity provider behind Access can assert an unverified email.
- The internals of `workers-oauth-provider` (token storage, refresh rotation).
- OWASP documents were applied from knowledge, not fetched.
