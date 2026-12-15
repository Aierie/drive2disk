# drive2disk: expected behaviour and failure modes

This is the contract. Each behaviour says what must be true and names the check that verifies it. The checks live
in the repository and can be rerun (see "How to verify"). A behaviour with no check is marked **[not verified]**.

## Words

- **Admin**: the person who connects the Google account and runs the admin page (one admin token).
- **Drive folder**: a Google Drive folder the admin added. It is copied onto an Archil disk and kept in sync. It is
  always **read-only** for everyone else.
- **Shared space**: a plain folder on an Archil disk, with no Drive behind it. A token may be allowed to write it.
- **Reader token**: what the admin creates for a person or agent: a set of Drive folders and spaces, with write
  access to some spaces and an optional end date. It is shown once, as one command.
- **Machine**: one run of that command on one Linux computer. The service knows it as a **session**, and the
  machine proves it with its own **key**. A machine that renews keeps its identity (its *lineage*) across sessions.
- **Guard**: a background check on the machine (root, every 15 s) that watches writable spaces and the session's
  life.

## 1. Folders and sync

1.1 Adding a Drive folder (paste its link) creates one Archil disk for it. The first copy starts at once, and the
    page shows it syncing, then ready. *Checked by:* `access-e2e.mjs` a1; journey (re-add).
1.2 Changes made in Drive reach the disk without anyone acting. The service reads Drive's change feed once a minute.
    *Checked by:* `sync.tear.ts` `idle-folder-has-every-seen-change`, `marks-never-go-back`.
1.3 When a folder is idle and in sync, every change the feed has shown is on the disk.
    *Checked by:* `sync.tear.ts` `idle-folder-has-every-seen-change`.
1.4 Every file's text is extracted: plain text, the PDF text layer, Office files, and OCR for scans and photos.
    Google Docs, Sheets, Slides and Drawings are exported. Items that cannot be read (Forms, Sites, Apps Script,
    third-party files, name clashes) are listed with the reason, never silently dropped.
    *Checked by:* `drive2disk/tests` (handlers, store, gdrive).
1.5 A Drive folder's disk is read-only to every reader and every machine, always.
    *Checked by:* `access.tear.ts` `drive-disks-read-only`, `drive-folders-read-only`.
1.6 Removing a folder takes it from every token and machine (see 4.3), then deletes its disk.
    *Checked by:* `access.tear.ts` `no-removed-folder-in-reply`, `removals-finish`; journey (remove folder).

## 2. Tokens and connecting

2.1 A reader token grants exactly its folders and spaces, and write access only to the spaces it was given write
    access to. *Checked by:* `access.tear.ts` `credential-granted`, `write-only-if-granted`, `token-lists-live-folders`.
2.2 The token is shown once, as a single command. Pasted on a Linux machine as root, the command mounts each folder
    under `~/drive/<name>`, adds `drive2disk` (search and status) and writes `~/drive/README.md`.
    *Checked by:* journey (connect); `reader-cut.py` (names, keys).
2.3 The machine keeps no copy of the token. It keeps only this session's Archil credentials (root-only) and a key to
    renew them. The person gets a separate view key that can only ask about this machine's session.
    (The shell history keeps the pasted command, token included, until it is cleared: revoke or an end date bounds
    that.) *Checked by:* `reader-cut.py` "keys: a run leaves no token in the store…"; `lint-reader.py`.
2.4 Running the command again on the same machine replaces its previous session (that one ends).
    *Checked by:* `access.tear.ts` `replaced-session-ends`, `replaced-machine-ends`.
2.5 A token holds at most 25 machines. A 26th connect ends the oldest.
    *Checked by:* `access.tear.ts` `session-limit`.
2.6 Nothing is handed out that the service's own rows do not justify, at the moment of the reply.
    *Checked by:* `access.tear.ts` `every-credential-handed-out`, `ledger-before-resource`, `credential-folder-live`.

## 3. A machine's life

3.1 A session lasts 3 days. Archil itself enforces the expiry on every credential, so a machine that is never seen
    again loses access anyway. *Checked by:* `access.tear.ts` `expired-session-holds-nothing`; full 3-day run
    **[not verified]** (shortened lives only).
3.2 A machine renews with its key (`sudo drive2disk reconnect`) for up to 30 days after it was named, never past
    the token's end date. Renewing keeps the machine's identity. *Checked by:* `access.tear.ts`
    `one-live-session-per-lineage`, `machine-keeps-a-key`; `reader-cut.py` (reconnect cases).
3.3 A machine with no writable space renews by itself in its last 12 hours (at most hourly). A machine with a
    writable space does not: it writes `~/drive/RENEW-SOON.txt`, because a renewal remounts and the person should
    save first. *Checked by:* `reader-cut.py` "expiry: renewing by itself only with no writable space…".
3.4 Ten minutes before a session runs out, the guard takes each writable space away, with a notice that says
    nothing is lost and how to renew. *Checked by:* `reader-cut.py` "expiry: 500 s left cuts…".
3.5 The admin page lists every machine that could still renew, including expired ones, so each can be Ended.
    *Checked by:* `access.tear.ts` `admin-sees-every-renewable-machine`.
3.6 A copied key (a cloned disk or store) is detected when both copies renew. The lineage ends, and the machine is
    told its key may have been copied. *Checked by:* `access.tear.ts` `stale-key-ends-lineage`,
    `keys-speak-for-their-session-only`; `reader-cut.py` (renewed elsewhere).

## 4. Taking access back

Every way of taking access back is one synchronous change of rows. The service then deletes the affected Archil users
(the credentials), and the machine's guard follows.

4.1 **End one machine.** Only that machine loses access. The token and its other machines keep working. The ended
    machine can connect again by running the same command. *Checked by:* `access.tear.ts`
    `admin-ended-session-ends`, `ended-is-final`; journey promises "End: …" (all four).
4.2 **Revoke a token.** Every machine of that token loses access, and the token can never connect again.
    *Checked by:* `access.tear.ts` `no-access-after-revoke`, `no-connect-after-revoke-replied`; journey "Revoke: …".
4.3 **Remove a folder or delete a space.** Every token and machine loses it. A machine keeps its other folders.
    *Checked by:* `access.tear.ts` `no-removed-folder-in-reply`; journey "Remove folder: …", "Delete space: …".
4.4 **Timing.** Reads stop on every machine within about a minute (measured 16–31 s, `results/pairing.md`, `results/qa-e2e.md`). Writes to a space stop within seconds. Measured:
    Archil's native client refuses writes within about 1 s. With rclone, a save made in the first seconds can still
    reach the space. *Checked by:* journey (+2/15/60/90 s samples, `measures.json`).
4.5 **The guard** notices within about 15 s (measured 10.5 s in P12, `results/tear.md`; 12.4 s on 15 Dec, `results/factcheck-qa.md`) and replaces each writable space with a notice
    file of the same name, so nothing keeps saving into a space the person lost. With rclone, uploads that were not
    confirmed are copied to `~/drive-unsaved`. *Checked by:* `reader.tear.ts` `guard-cuts`, `cut-is-lasting`;
    `reader-cut.py` (cut, rescue); journey "End: a writable space is cut first".
4.6 The guard cuts only on a lasting answer from the service: revoked, ended, a folder no longer held, or no longer
    writable. An unreachable service, an unknown key or an error page never cuts (a cut cannot be undone).
    *Checked by:* `reader-cut.py` "guard by key: … key-unknown, a missing key or a 404 keep the mount".
4.7 A live session whose every folder was removed is still live: it is not "ended", and it keeps renewing.
    *Checked by:* `access.tear.ts` `status-matches-credentials`; `reader-cut.py` "guard: a live session the admin
    took every folder from…".
4.8 Replacing the admin token ends every session the old admin token made.
    *Checked by:* `access.tear.ts` `no-access-after-admin-token-replaced`, `no-connect-after-rotation-replied`.
4.9 Disconnecting Google stops all sync and ends every grant for the client. Shared spaces are kept.
    *Checked by:* `access.tear.ts` `disconnect-keeps-spaces` (model only; never run on the deployed service).

## 5. What people are told

The rule: every statement shown to a person or the admin must be true at the moment it is shown. A statement may say
less than is known, but never something false.

5.1 `drive2disk status` says "ACCESS ENDED" only when the token is revoked or this machine's session is over, with
    the reason (the admin ended it, too many machines, replaced, renewed elsewhere) and what to do.
    *Checked by:* `reader.tear.ts` `status-ended-true`; journey.
5.2 A folder is listed as working only if this session holds it now and it can be read. The service's answer comes
    first: a listing that still works from a cache does not count. *Checked by:* `reader.tear.ts`
    `status-usable-true`.
5.3 "Removed by the admin" only for a folder the token no longer has. "This machine's access to it was ended" only
    for a folder this session no longer holds. *Checked by:* `reader.tear.ts` `status-removed-true`,
    `status-folder-ended-true`.
5.4 Exit codes: `status` exits 0 only when some folder works; 4 when access has ended or nothing is available; 3
    when a folder is not completely synced (ABSENCE NOT ESTABLISHED). *Checked by:* `reader.tear.ts`
    `status-exit-true`; `reader-cut.py` (status cases).
5.5 `~/drive/ACCESS-ENDED.txt` exists only while something was taken away. A connect that mounts everything again
    removes it. *Checked by:* `reader.tear.ts` `notice-not-stale`; `reader-cut.py`.
5.6 A notice in a space's place says why access ended, that files saved since then *may not* have reached the
    space, and to check the space from another machine before saving them again.
    *Checked by:* journey (notice checks).
5.7 A refusal to renew says why and what works (the one command again), and status repeats it afterwards.
    *Checked by:* journey promise "Reconnect after End: …"; `reader-cut.py` "status: nothing mounted after a renewal
    refused…".
5.8 Root's `sudo drive2disk status` and the person's `drive2disk status` agree.
    *Checked by:* journey (status agreement).
5.9 The README on the machine does not list folders (they change). It points to `drive2disk status`.
    *Checked by:* journey.

## 6. Search

6.1 `drive2disk search <words>` searches every folder and space on the machine. A folder or space that was taken
    away is skipped, and the output says so. It does not stop the search. **[not verified]**: the code does this,
    but no test covers it yet (the journey searches only before anything is taken away).
6.2 Match kinds: `exact` (ignoring case; amounts with or without thousands commas), `loose` (punctuation and spacing
    ignored), `approx` (one character off, OCR text only), `name` (an item with no text). *Checked by:*
    `drive2disk/tests/test_drive2disk.py`.
6.3 No match while a folder is not completely synced prints **ABSENCE NOT ESTABLISHED** and exits 3. It never
    claims something is absent from a partial copy. *Checked by:* `drive2disk/tests`.
6.4 Every search's first line says how many files were searched, how many were read by OCR, how many have no text,
    and when the folder was last in sync with Drive. *Checked by:* `drive2disk/tests`.

## Failure modes

| Failure | What happens | What people see | Checked by |
|---|---|---|---|
| Archil's answer to a create is lost | A row is written before every create, under a name chosen in advance, so the resource is found again by name. Archil's user list lags creates by 67–347 ms (measured), so a pending row is kept and looked up for 2 minutes | Nothing | `access.tear.ts` `ledger-before-resource`, `pending-disk-adopted`, `row-has-user` |
| Archil outage, or a delete fails | Rows already say what must not exist. The reconciler retries; it is the only thing that deletes | The page shows removals pending | `access.tear.ts` `removals-finish`, `nothing-pending-at-quiet`, `alarm-follows-rows` |
| The Durable Object restarts mid-request | SQLite survives; work in flight is redone from rows | Nothing | `access.tear.ts` (restart action) |
| A connect's answer never reaches the machine | The machine named the session before asking, so the next run ends it | Run the command again | `access.tear.ts` `session-named-by-machine`, `every-session-has-a-holder`; `reader-cut.py` |
| The machine cannot reach the service | The guard keeps the mounts (and cuts writable spaces 10 min before the recorded end) | Status: "not checked" with the reason | `reader-cut.py` "expiry: the service unreachable…" |
| A renewal fails for now (Archil down, a mount fails) | The session stays renewable; the guard retries hourly | Status: "Renewal: the last one failed…" | `reader-cut.py` "renewal failing for now…" |
| A renewal is refused for good (ended, too old) | Nothing is mounted; the key is dropped | The reason, and "run the one command again" | `reader-cut.py`; journey |
| The guard is killed | Status (as root) restarts it; the person's status says it is not running | "Guard … NOT running" with what to do | `reader-cut.py` (guard cases) |
| A save in the first seconds after access ends (rclone) | It may still reach the space | The notice says files *may not* have reached it | journey `measures.json` |
| Two people save the same file in a space | The last save wins (Archil) | Nothing | **[not verified]** |
| The 26th machine on one token | The oldest machine's session ends | That machine: "too many machines" | `access.tear.ts` `session-limit` |
| A key is copied to another machine | When both renew, the lineage ends | "key may have been copied; tell the admin" | `access.tear.ts` `stale-key-ends-lineage` |
| Google consent expires (Testing mode: 7 days) or is revoked | Sync stops; folders keep their last copy | The page and status show sync failing | **[not verified]** end to end |

## Constants

| What | Value |
|---|---|
| Drive change feed read | every minute |
| Session life | 3 days (Archil-enforced) |
| Renewal window | 30 days from when the machine was named, never past the token's end |
| Machines per token | 25 |
| Guard check | every 15 s |
| Writable spaces cut before the end | 10 min |
| Renewing by itself (no writable space) | last 12 h, at most hourly |
| Access taken back | reads within about a minute; writes within seconds |

## How to verify

```bash
cd app/worker && npm ci && npm run prebuild
```

```bash
npm run test:tear
```

```bash
sudo python3 test/lint-reader.py && sudo python3 test/reader-cut.py
```

```bash
cd ../../drive2disk && python3 -m unittest discover tests
```

The journey (`test/e2e/journey.py`) and `test/access-e2e.mjs` need a deployed service, an admin token and Archil
access. The journey creates its own tokens, space and machines, and removes them afterwards. Each run writes every
statement it checked, with its verdict, plus the timed promises and measurements (`results/journey.md`).

- `access.tear.ts`, `sync.tear.ts`: model tests of the service (real code, fake Archil).
- `reader.tear.ts`: a model test of the reader (real code, stand-in service and mounts).
- `reader-cut.py`: local checks of the reader's file handling, guard and connect.

## Not verified

- A real 3-day expiry (only shortened lives were run end to end).
- Disconnecting Google on a deployed service.
- Two people saving the same file at once.
- Search skipping a space that was taken away (6.1).
- Linux other than Ubuntu 24.04; macOS is not supported.
- Large spaces: search reads every file in a space (skipping binaries and files over 5 MB); its speed on a big space
  is unknown.
- Google's app verification: in Testing mode, consent lasts 7 days.
