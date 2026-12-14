# The connect command waits for the approval and connects by itself (14 Dec 2026)

**Asked:** after the person approves a pairing in their browser, the machine should connect without anyone running
the command again (the "Alex" flow: share, the agent runs the command, Alex approves at /me, done).

## What changed (`reader/connect.py`)
- When a run shows a pairing ID, it starts a **waiter**: the same program, as root, in its own session, so it
  outlives the run. The waiter asks the service every 3 seconds (`GET /r/status` with the pairing secret) and, once
  the pairing is approved, carries on exactly as a run that was given it: connects, mounts, starts the guard, deletes
  the pairing secret. What it says goes to `pairing.log` in the home's store; how it ended, to `pairing.exit`.
- **At a terminal** the run shows the waiter's log as it comes (`Waiting for the approval...`, `Approved.
  Connecting...`, the mounts) and ends with the waiter's exit code. Ctrl-C stops watching only.
- **Not at a terminal** (an agent's tool, a script) the run ends at once with exit code 3, as before, so the agent
  gets the link to pass on. The waiter stays behind.
- A run while a waiter waits shows the same pairing ID, sends nothing, and starts no second waiter.
- If the pairing is not approved within its 10 minutes, the waiter ends (exit 3) and says to run the command again;
  it never starts a pairing nobody can see.
- Whether a waiter runs is told by a lock file it holds for its whole run (`pairing.lock`), not by the process list:
  a lock cannot be faked by naming a process, and goes with the process however it ends.
- The guard's own unattended runs never start a waiter.

The service's text changed with it: the MCP tool `connect_this_machine`, the approval message at `/me`, and the
`pair-pending` refusal no longer say to run the command again (only if the machine was restarted meanwhile).
`docs/connecting-a-machine.md` and `docs/troubleshooting.md` describe the waiter.

## Evidence
- **[tested]** QA run 11 on a fresh Archil sandbox against the deployed service (version 542e0762): **27 of 27
  checks held.** New checks in `demo/make/record-qa.py`:
  - not at a terminal: the command ends at once with exit 3 and says the machine connects by itself; a waiter runs;
  - a second run while it waits shows the same pairing ID (exit 3);
  - after the person approves (keep ticked), the folders appear under `~/drive` **6 s later** with nothing run again
    (4 s in runs 8 and 9); the waiter's log says it connected; the waiter is gone and the pairing secret deleted;
  - at a terminal (`script` gives the run one): the command shows `Waiting for the approval...`, and **6 s** after the
    person approves (keep unticked) it has mounted and ended with exit 0; `/me` shows one session with its end;
  - a second run at a terminal while the waiter waits shows the same pairing and keeps watching (stopped by `timeout`
    after 8 s, exit 124).
  - Every earlier check still holds: read-only and writable folders, the person's End (machine says so in 1 s,
    writable space cut in 10 s), the guard's remount after rclone is killed (21 s), the admin's End (at once; reading
    stops 31 s later).
- **[tested]** 63 reader cases (`test/reader-cut.py`), two of them new: the waiter asks until approved and goes on
  with the answer, or ends without pairing on its own; a run while a waiter waits sends nothing. `lint-reader` clean.
- **[tested]** Locally, with a stub service: a run at a terminal starts the waiter; a second run at a terminal says
  it is waiting and keeps watching.
- Footage: `demo/footage/qa/` was run 11, and is now run 12 (pass 12, 27/27); parts B, D and G show the waiting.
- `DS_QA_KEY` was set for the runs and deleted after; the QA route answers 404 again.

## What went wrong on the way
- **Run 8:** the run at a terminal ended at once with exit 1 while its waiter was running, because it looked for its
  own waiter in the process list and did not find it. Fixed: it now watches the waiter it started as its own child
  process. Why the process list missed it was not found.
- **Runs 9 and 10:** the "second run at a terminal" check failed, but the check itself was wrong: it read only the
  last 600 characters of the output, and the line it looks for comes first. Fixed in the recorder (run 11 passes).
  The switch to a lock file happened in between, so whether the process-list check would also have passed is
  **[untested]**.
- The deploy gate caught a reader case that started a real waiter; waiters are now started through one function the
  cases replace.

## Pass 12: two runs at once, and the service's trouble
A model of the waiter (`test/tear/pair.tear.ts`, `tear.md` pass 12) found that two runs at once each paired, leaving
two waiters and an ID shown that nothing would collect. The reviewer traced it, and two more faults behind it: a second
waiter that later renewed by key or paired unseen, and a waiter ended by the service's trouble or its expiry with
exit 1. Now one run at a time decides (it holds `pairing.lock` and hands it to the waiter), and the waiter outlasts
trouble. On production, three runs at once on a fresh machine gave one ID and one waiter, and the folders appeared
8 s after the approval: 10/10. That run also found the installer failing two of three runs at once on apt's lock
(exit 100, said nothing); `get.sh` now waits for the lock. QA run 12: 27/27.

## Not tested
- **[untested]** A pairing left unapproved for its full 10 minutes on a real machine (the waiter's ending is covered by
  a reader case and the model's expiry move only).
- **[untested]** A machine restarted while its waiter waits (the documented fallback is to run the command again).
- **[untested]** An agent's own tool running the command (Claude Code, Amp): the QA run stands in for it with a
  command that is not at a terminal.
