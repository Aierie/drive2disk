# Evidence

Each row is a claim this repository makes, the figure, how it was checked and where. Failures and untested items are
in the same table as passes. An agent drafted this page from the write-ups in `results/`; the owner checked it.

**Where it ran:** *model* = a model test (`@anomaly/tear`: the real code on a virtual clock with a fake Archil, many
randomized runs); *local* = on a development machine (`wrangler dev --local`, unit tests, scripts); *deployed* = on
the deployed Worker with real Google Drive and fresh Archil sandboxes (Ubuntu 24.04). All documents were synthetic.

## Product claims

| # | Claim | Figure | How checked | Where | Write-up | Date | Status |
|---|---|---|---|---|---|---|---|
| 1 | An agent working on the disk is as accurate as one using a Google Drive connector, at lower cost | 36/36 vs 36/36 correct; median 50 s vs 57.5 s; 114k vs 212k token equivalents per task; faster on 29 of 36, cheaper on 35 | 36 finance tasks on a synthetic corpus, same model and prompt on both arms, graded by the bench's grader (`drive2disk/eval/grade_answers.py`) | cloud agents, deployed | `drive2disk/README.md`; `results/drivesearch-e2e.md` §3 | 11–12 Dec | pass; one company's corpus, each task run once |
| 2 | One click from a Drive folder to searchable text | 8 files ready 11 s after the click (video); 2,041 files in 437.8 s, of which extraction about 33 s | timed on the admin page and in the store record | deployed | `demo/README.md`; `results/drivesearch-e2e.md` §1 | 11–13 Dec | pass |
| 3 | A Drive edit becomes searchable without anyone acting | 26–56 s | edit in Drive, poll search | deployed | `results/drivesearch-e2e.md` §1 | 11 Dec | pass |
| 4 | Search finds documents by number and total, including poor scans | 412 of 412 invoices | recall script over the store (`drive2disk/eval/recall.py`) | exec VM | `results/drivesearch-e2e.md` §3 | 11 Dec | pass |
| 5 | Search speed | 70–240 ms from an exec VM; 554 ms over 2,041 files from a mounted laptop | timed runs | deployed | `results/drivesearch-e2e.md`; `demo/README.md` | 11–13 Dec | pass; speed on a large space is unknown (row 25) |
| 6 | Ten file types are extracted and found, including OCR of a HEIC photo, MSG, DXF, Docs, Sheets and Slides | 4 runs, every type found by its marker | `app/worker/test/e2e/filetypes.py` (synthetic files with random markers) | deployed | `results/filetypes.md` | 13 Dec | pass; run 1 found two status bugs, fixed before run 4 |
| 7 | One command mounts a machine's folders | 9.8 s and 9.5 s (two machines in the video) | recorded runs on fresh sandboxes | deployed | `demo/README.md` | 13 Dec | pass |
| 8 | A note in a shared space reaches another machine | 10.1 s | recorded | deployed | `demo/README.md` | 13 Dec | pass |
| 9 | Ending one machine cuts it and leaves the others working | cut 10.5 s after End and the other machine wrote 10.7 s after (P12); 14.3 s in the demo video; 12.4 s on 15 Dec | end-to-end check P12 on two sandboxes, repeated per release | deployed | `results/tear.md`; `demo/README.md`; `results/factcheck-qa.md` | 11–14 Dec | pass |
| 10 | What the product tells people is true at the moments they look | run 5: 730 printed lines checked, 0 false, 11 of 11 timed promises kept; 450 lines have no rule and are listed | `test/e2e/journey.py` | deployed | `results/journey.md` (run 5, 12 Dec; row 22 has the 14 Dec run on `14afce6`) | 12 Dec | pass after fixes; runs 1 and 4 found 7 false statements, fixed in two builds |
| 11 | The person's and the admin's flows, by browser | 27 of 27 checks (run 12) | `demo/make/record-qa.py`, `qa-browser.mjs` | deployed | `results/qa-e2e.md` | 14 Dec | pass |
| 12 | Pairing: a machine with no token is approved by its owner in a browser | reader checks 52/52; production runs as written up | `test/reader-cut.py`; recorded runs | local, deployed | `results/pairing.md` | 14 Dec | pass |
| 13 | After approval, the waiting command connects by itself; two runs at once make one pairing | model 200/200 on the fixed code; production 7/10 on the first run (see finding 4), then fixed | `test/tear/pair.tear.ts`; `qa-pair-race.py` | model, deployed | `results/connect-waits.md`; `results/tear.md` pass 12 | 14 Dec | pass after fixes; the model found two waiters at once |
| 14 | After a restart, lost mounts are reported and the guard mounts them again | status, search and the guard's remount each checked | `test/reader-cut.py`; a real container restart | local, deployed | `results/reboot-remount.md` | 13 Dec | pass; found from a real restart that nothing noticed |
| 15 | Alerts: email and signed webhooks | 11 claims, each checked: delivery, DKIM/DMARC pass, signature verifies, forged deliveries refused, internal addresses refused, rotation drops nothing | `demo/make/qa-alert-failure.py`, a test receiver (`app/worker/mailcatch/`) | deployed | `results/alerts-prod.md` | 14 Dec | pass |
| 16 | A folder that keeps failing alerts after 15 min, once | before the fix: about 31 min, then alternating "keeps failing" and "syncs again"; after: 15 min, no false recovery | a real Drive trash on production; model `test/tear/alerts.tear.ts` 300/300 | deployed, model | `results/tear.md` pass 13 | 14 Dec | **failed on production**, fixed and re-checked; a digest subject that counts removals as "recovered" is open |

## Access model and security

| # | Claim | Figure | How checked | Where | Write-up | Date | Status |
|---|---|---|---|---|---|---|---|
| 17 | Revocation, End and sync keep their invariants under concurrency | 300/300 runs each for access, sync and the reader on the current code; bugs found in earlier passes listed per pass | `test/tear/*.tear.ts`, with planted bugs each model must catch | model | `results/tear.md`; `results/dev-routes-refactor.md` | 11–14 Dec | pass; 13 passes, each with the bugs it found |
| 18 | Races against the deployed service | as listed per pass | `app/worker/test/deployed-races.mjs` against a fault-injecting deploy | deployed | `results/tear.md`; `results/dev-routes-refactor.md` | 11–13 Dec | pass for the passes listed; since 14 Dec the fault scenarios need a separate test Worker, not yet set up |
| 19 | An OWASP review found nothing critical or high | 17 findings: 2 medium, 7 low, 8 info; 11 fixed, 1 partly fixed, 3 open (info), 2 accepted or left as is | a separate agent's read-only review against OWASP Top 10, API Top 10, ASVS, LLM Top 10 | code, local, a few unauthenticated requests to production | `results/owasp-review.md` | 13 Dec | open items listed there |
| 20 | Test-only routes are not in the production Worker | 14 markers absent from the production bundle, present in the test build; every production route answers as before (locally, `/oauth/token` and `/oauth/register` went from 403 to 404 because the local run has no Access settings); on production every test route answers 404 or issues nothing | `npm run check:bundle`; `test/surface.mjs`; requests to production | local, deployed | `results/dev-routes-refactor.md`; `results/production-check.md` | 14 Dec | pass |
| 21 | Machines never hold the Google grant; Archil credentials expire after 3 days | by design; checked in the model and end to end with shortened lives | `access.tear.ts`; `deployed-races.mjs` | model, deployed | `results/tear.md` step 4 | 12 Dec | pass for shortened lives; **a real 3-day expiry was not run** |
| 22 | This repository, deployed as it is, does what it set out to do | folder ready 16 s after Add; mounted in 10.7 s; search 0.6 s over 2,041 files incl. OCR (2,042 with the space); note across machines 10.1 s; End cuts one machine, the other keeps writing; journey 678 true, 0 false, 11/11 promises; webhook delivered and verified | `demo/make/record-machines.py`, `test/e2e/journey.py`, the alerts test | deployed (build `14afce6`) | `results/production-check.md` | 14 Dec | pass; a fresh deploy to a new account is untested |

## Not verified

| # | Item | Status |
|---|---|---|
| 23 | A real 3-day expiry (only shortened lives were run end to end) | [not verified] |
| 24 | Disconnecting Google on a deployed service (it ends every grant of the OAuth client) | model only |
| 25 | Two people saving the same file at once; search over a large space | [not verified] |
| 26 | Linux other than Ubuntu 24.04; macOS | not supported or not tested |
| 27 | Write-back from a space to Drive (beta: `DS_BETA_WRITEBACK=1` is set in the committed configuration; nothing is copied until the admin turns it on for a space) | local tests only; the live path is untested (`results/writeback-beta.md`) |
| 28 | A fresh deployment of this repository to a new account (new Google client, Archil key, KV namespace) | [not verified]; it was deployed over the existing Worker (`results/production-check.md`) |
| 29 | The full browser QA (27 checks) on the current build | ran on the build before `14afce6` (`results/qa-e2e.md`). On 15 Dec the pitch video's flows were run on production, including pairing approved and ended at `/me` with a real sign-in (`results/factcheck-qa.md`) |
| 30 | Google's app verification: the Google app is in Testing mode, so consent lasts 7 days; users beyond test users need Google's verification of a restricted scope | not done |

`SPEC.md` ("Not verified") and each write-up's own "Not tested" section have the full lists.

## Raw evidence

The write-ups cite logs, transcripts and run reports under `results/raw/` and footage under `demo/footage/`. Those
were left out of this repository for size (about 220 MB) and because they record account-specific details. They are
kept in the private development repository and are available on request.
