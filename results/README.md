# Results

Write-ups of the test passes, copied from the development repository. Each page says what was asked, how it was
checked, what failed, and what was not tested. Only pages that the code, `SPEC.md`, `docs/` or `EVIDENCE.md` cite
are included.

| Page | Subject |
|---|---|
| `tear.md` | The model-test passes (1–13): each bug found, its root cause, the fix and the re-check. Start here. |
| `production-check.md` | This repository deployed to production and checked end to end (14 Dec). |
| `factcheck-qa.md` | The docs' and the pitch video's claims checked, and the video's flows run on production, including an agent connecting a machine that the owner approves (15 Dec). |
| `dev-routes-refactor.md` | Splitting the production Worker from the test build (14 Dec). |
| `qa-e2e.md` | The person's and the admin's flows, by browser, on the deployed service. |
| `journey.md` | Whether what the product prints to people is true when they read it. |
| `access.md`, `enrol-codes.md`, `pairing.md`, `connect-waits.md`, `reboot-remount.md` | Access: tokens, grants by identity, pairing, the waiting connect command, remounting after a restart. |
| `alerts.md`, `alerts-prod.md` | Alerts: design and local tests; email and signed webhooks on the deployed service. |
| `owasp-review.md` | A security review by a separate agent, and what was fixed. |
| `drivesearch-e2e.md`, `drivesearch-native.md`, `filetypes.md` | The pipeline end to end: one click per folder, Google-native files, ten file types. |
| `readpath.md`, `readpath-bench-plan.md` | Read-path benchmark (native client, rclone, per-file fetch) and its plan, written before it ran. |
| `writeback-beta.md`, `oneuse-swap.md` | The write-back beta; a spike on one-use tokens and live credential swap. |
| `gaps.md` | The gap log from syncing a real cloud drive into an Archil disk. |
| `d.md`, `d-review.md`, `h.md` | The spikes the service and the CAD handlers grew from. |

Notes for reading them:

- Links into `raw/` and `demo/footage/`, and mentions of pages not listed above, point at material that stays in the
  development repository (see the end of `EVIDENCE.md`).
- Commit IDs and branch names (`drivesearch-e2e`, `simpler`) refer to the development repository. Paths were
  updated to this repository's layout (`app/worker/`).
- "The reviewer" and "a separate agent" mean an agent that reviewed the code apart from the one that wrote it.
- Hosts are written as `drive2disk.example.workers.dev`, and Drive and disk IDs as `<drive-id>` and `dsk-<disk-id>`.
