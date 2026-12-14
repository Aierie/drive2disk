# End-to-end QA: the person's and the admin's flows (13 Dec 2026)

Run against the deployed service (version 13343c71, code fc4451a, with the write-back beta's gate on and no space using it) from a fresh Archil sandbox (Ubuntu 24.04, a
person `u` with sudo, host name `qa-sandbox`), with a headless browser as the admin and as the person.

- Recorder: [`demo/make/record-qa.py`](../demo/make/record-qa.py).
- Browser steps: [`demo/make/qa-browser.mjs`](../demo/make/qa-browser.mjs).
- Renderer: [`demo/make/render-qa.mjs`](../demo/make/render-qa.mjs).
- Footage: [`demo/footage/qa/`](../demo/footage/qa/): `qa-flows.mp4`, a still per part (`qa-A.png` … `qa-I.png`), and
  every browser screenshot (`qa-browser-*.png`).

**Run 12 on 14 Dec 2026 (version 3bfafebc, pass 12: one run at a time decides whether to pair): 27 of 27 checks
held** (`raw/pass12-20261214/prod-qa-run12/`). Timings as in run 11: folders 6 s after the approval, the waiting
terminal mounted 6 s after it, the remount 21 s, the admin's End stopping reads after 31 s. The footage in `demo/footage/qa/`
is now run 12's. See `tear.md`, pass 12.

**Re-recorded on 14 Dec 2026 (run 11, version 542e0762): the machine connects by itself once approved.** 27 of 27
checks held; its footage was replaced by run 12's. See [`connect-waits.md`](connect-waits.md) for the new
checks and timings. The run 7 notes below are kept for the record.

**Re-recorded on 14 Dec 2026 with the restyled pages (run 7, version 7f8d8d88, build 39f8a9d).** This run first showed `/me`
in the admin page's look, with one "Connect a machine" panel and the approval card (see
[`ui-restyle.md`](ui-restyle.md)). Its footage has since been replaced (now run 12's).
- **[tested]** 21 of 21 checks held. Timings:
  - the person's End: the machine said so 1 s later, and the writable space was cut 10 s later;
  - the guard remounted both folders 21 s after rclone was killed;
  - the admin's End: the machine said so at once, and the read-only folder stopped reading 31 s later.
- **Cleanup:** the QA grant was revoked and the sandbox deleted.
- **`DS_QA_KEY`:** set for the run and deleted after it. The route answers 404 again.
- **Fixed on the way:** run 6 (also 21 of 21, not kept) showed the admin page's "Their email" box unstyled. The shared input rule left out `type=email`.
- **Renderer:** the browser pane's letterbox is now the page's background colour instead of white.

The table below is run 5's, on the earlier pages.

**How the person signed in.** The person is synthetic, `tester@qa.drive2disk.invalid`. They signed in through the
test-only QA route (`POST /me/qa-signin`, commit 60d86ee), not through Cloudflare Access. That route answers 404
unless the `DS_QA_KEY` secret is set and the request carries it. It only signs in addresses ending in
`@qa.drive2disk.invalid`, and the `/me` page then shows a yellow "QA sign-in" banner. Everything after sign-in is the
same code a person signed in through Access uses.

**Redaction in the recordings.** The admin page lists every grant. A script in the browser rewrites, before the page
paints, every email except the QA address to `<email>`, and the owner's grant name to the demo persona "Maya (signed
in)". Partial Drive file IDs in search output are scrubbed, and so is the service address. The files searched are the
synthetic Reports corpus.

## Result: 21 of 21 checks held (run 5, the recorded one; run 4 on the previous deploy also held 21 of 21)

| Part | Check | Evidence |
|---|---|---|
| A | The admin shares by email; no command is shown | "Shared with tester@qa…. They sign in at …/me to approve their machines." |
| B | A machine with no token gets a pairing ID and the `/me?pair=` link | exit 3; "Approve it in your browser: …/me?pair=… (… only you can approve it)" |
| C | QA sign-in | HTTP 200 |
| C | The person approves with "keep connected" ticked | The card showed the ID, `qa-sandbox`, "asked 1 second ago from Amazon.com, Inc. (US)" and the warning; then "Approved 2NDV-6GNJ … it renews itself until you or the admin end it" |
| D | The same command mounts what was approved | exit 0, "Mounted 2 folders … (rclone over S3)" |
| D | Both folders under `~/drive` | `Reports`, `team-notes` |
| D | Reports is read-only | `touch: … Read-only file system` |
| D | team-notes is writable | a file written, read back and removed |
| E | The person's page lists the machine as "keeps itself connected" | `/me` Machines table |
| E | The admin page shows it under the grant | admin page, People & access |
| F | The person ends the machine from `/me` | End, confirmed |
| F | The machine says who ended it | `Access: shared with you as "QA tester" (you approved this machine), still active, but not on this machine.` then "ACCESS ENDED: the person this machine was approved for ended its access on their drive2disk page" (1 s after the End) |
| F | The writable space is taken away | 10 s after the End, `team-notes` was a notice file, and `ACCESS-ENDED.txt` named it |
| G | The ended machine asks for a new pairing | exit 3, "You ended this machine's access on your drive2disk page." and a new ID |
| G | The person approves with keep unticked | "Approved CBQ8-5NBY … one session of at most 24 hours" |
| G | It mounts again | exit 0 |
| G | The person's page shows one session and when it ends | "one session, ends …" with the date and time |
| H | After `pkill -9 rclone`, the guard mounts both folders again by itself | Readable again after 21 s; before that, `Transport endpoint is not connected` |
| I | The admin ends the machine on the admin page | "End machine e487676d of "QA tester"?" confirmed |
| I | The machine says the admin ended it | "ACCESS ENDED: the admin ended this machine's access" (first check) |
| I | The read-only folder stops reading | 31 s after the End: `ls: reading directory '…/Reports': Input/output error` |

**Cleanup.** The QA grant was revoked through the admin API and the sandbox deleted (both logged at 119–120 s).

## What QA found, and what was done

1. **A machine shared by email could not pair again after an End** (run 1). On the next run it tried its key, was
   refused, and told the person to "run the one command from the admin page", which they never had. **Fixed** in
   ef495ab: such a machine starts a new pairing. The service's refusal texts name who ended the machine and give the
   right next step for each kind of access. A reader test was added; with the fix disabled it fails. Run 4, part G,
   shows the fix live.
2. **The machine called every grant a "reader token".** **Fixed** in ef495ab: it now says `Access: shared with you as
   "QA tester" (you approved this machine)`, `environment token "…"` or `reader token "…"`.
3. **Archil's default disk user**, found by the Archil spike, not by QA: see [`oneuse-swap.md`](oneuse-swap.md).
   **Fixed** in ef495ab.
4. **My own checks passed things they had not shown** (run 2). A crash check matched an error message as "output",
   and an End check credited an error left over from the crash. Both now need positive evidence (`BOTH-READABLE`,
   `STOPPED`), and the End check runs only after the remount was shown. Run 3 then failed the admin End honestly:
   the remount had re-keyed the session, and the admin page had opened on another tab. Both were test-script
   problems, fixed before run 4.
5. **The admin page's "can write" box wrapped away from its space** (seen in the recording). Fixed in b4217ea: the
   pair stays together.
6. **"asked 1 seconds ago"** on the approval card. Fixed in b4217ea.
7. **After an End, `drive2disk status` said `Access: … active.` right above `ACCESS ENDED`.** "Active" meant the
   grant. Fixed in b4217ea: `still active, but not on this machine` (run 5, part F).
8. **The recordings showed the service's real address** in page text (the "Shared with" message, the `/me` command).
   The terminal was scrubbed but the pages were not. Found before committing any footage; the in-page redaction now
   covers it, and runs 1–4's browser footage was deleted.

## Not tested here

- **Sign-in through Cloudflare Access.** The QA route stood in for it. Access sign-in itself was tested earlier
  (`results/pairing.md`).
- **An agent handing over the link on production.** Tested locally only (`test/mcp/local-e2e.mjs`,
  `agent_gets_link`).
- **A machine kept connected renewing itself over days.** Renewal needs the session to approach its end (3 days).
  The rolling 30-day window is checked by the tear model, not live.
- **A one-session machine running out after 24 hours.**
- **Archil's native client.** This run mounted with rclone over S3 only.
- **A second machine on the same grant, and two people on one space.**
