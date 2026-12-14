# Read-path benchmark: plan (2026-12-13)

Status: a plan. Nothing here has been run. Tags: [measured] = already seen, with the file cited; [reasoned] =
inferred, not seen; [untested] = not run by anyone yet.

Script to write: `app/worker/test/readpath-bench.py`. Output: `results/raw/readpath-20261213/`
(`results.json`, `bench.log`, `env.json`, `dataset.json`). Write-up after the run: `results/readpath.md`.

## 1. Recommendation in one paragraph

Run one script in one fresh Archil sandbox against one fresh disk holding a synthetic 5,102-file store. Time the
same agent-shaped commands (list, read all, peek into a large file, `rg`, `drivesearch search`) on four arms: the
sandbox's local disk (floor), Archil's native client (the product's first route), rclone with the product's exact
flags (the fallback), and a per-object S3 download (the stand-in for "fetch each file through an API"). Cold and
warm, arms interleaved, 5 repetitions (3 for anything over 60 s). The entry may then quote only the sentences in
section 3 whose gate passed. Do not run a Google Drive API arm tonight (section 2, arm D).

## 2. Arms, and what each comparison licenses

| Arm | What it is | Why it is in |
|---|---|---|
| L local | The same store on the sandbox's own disk | The floor. Turns "fast" into "N times local" |
| N native | `archil mount <disk> <mnt> --region <region> --read-only`, as `connect.py:247-274` | The product's first route |
| R rclone | `rclone mount` with the flags of `connect.py:291-331` for a read-only folder (`--read-only --vfs-cache-mode off --dir-cache-time 10s --poll-interval 0 --attr-timeout 1s --no-checksum`), rclone from apt | The product's fallback, and the only route in a Claude cloud container [measured: `results/access.md` A4] |
| C per-object API | `rclone copy` of the same objects over Archil's S3 API to `/dev/shm`, one process, kept-alive connections: `--transfers 1` (C1) and `--transfers 16` (C16) | Best case for "an agent fetches each file through an API": no model round trip, no rate limit, no export |

**N against R** licenses: "where the native client runs, listing, reading and grepping are N times faster than the
S3 fallback". It does not license anything about other products.

**N and R against C** licenses: "finding a string across 5,000 files takes X s with `drivesearch search` and Y s
with `rg` on the mount, against Z s to fetch every file through an object API first". It is a lower bound for an
API or MCP, because a real agent pays a model turn per call and C pays none. It does **not** license "faster than
the Google Drive connector" or "faster than MCP". If C16 beats N on raw read-all, say so: the argument is then
"ordinary tools and no per-file call", not throughput.

**N and R against L** licenses "within N times of a local disk", cold and warm separately.

**Arm D, Google Drive API per file: not run.** Reasons:
- It needs the data in Drive, so the load goes through Drive upload (444 s for 1,653 files [measured:
  `results/drivesearch-native.md` section 1]) and the sync; that is most of the time budget.
- Its time would be dominated by Google's rate limits and export conversion. Those are real, but a benchmark we
  wrote that hits them reads as a strawman, and one account on one night is not Google's performance.
- The agent-level comparison already exists: 36 tasks, Drive connector 58 s median against 50 s for the store on
  Archil and 34 s for the local store, all 36 correct on every arm [measured: `drivesearch/README.md`, "Cloud
  comparison"]. Cite it with its own caveats (one run per task, one model, synthetic). It is the only evidence for
  any sentence that names the Drive connector.

**Change visible on another machine: do not repeat.** Native ~30 ms and writes cut ~1 s; rclone reads cut 13.5 to
21 s with a 10 s directory cache; a Drive change arrives in 33 to 37 s [measured: `docs/design/simpler-rewrite-proposal.md` 3 and 8,
`SPEC.md` 4.4, `results/access.md` R3, R5]. Quote those as they are.

## 3. Sentences the entry may use, and their gates

A range is `min..max` over the repetitions. "Clearly faster" means the slower arm's min is above the faster arm's
max.

| # | Sentence (fill in the numbers) | Gate. If it fails, the sentence is dropped |
|---|---|---|
| G1 | "With Archil's client, listing, reading and grepping a 5,000-file folder is N times faster than over S3" | N clearly faster than R, and median(R)/median(N) >= 2, on each of W1b, W2 and W5, cold |
| G2 | "Repeat reads run within N times of a local disk" | median(N warm) <= 3 x median(L warm) on W2 and W5 |
| G3 | "`drivesearch search` answers in X s over 5,000 files on either route, because it reads two files, not 5,000" | W6 cold median <= 3 s on both N and R |
| G4 | "Fetching each file through an object API takes Z s before a search can start; the mount needs no fetch step" | Reported as measured, both C1 and C16. If C16 + local `rg` beats N W5 cold, the write-up says so in the same paragraph |
| G5 | "Mounted and readable in X s" | W0 median, per route |

What counts as the claim failing, stated before the run:
- **G1 fails** (native not at least twice as fast as rclone, or ranges overlap): "optimised read path" cannot rest
  on the native client. Say what was seen.
- **Search is expected to be about equal on N and R** [reasoned: it reads `manifest.jsonl` and `text.pack.json`,
  `drivesearch/drivesearch.py:88-99`]. That is not a failure of G3, but it means search speed is evidence for the
  index, not for the native client. The write-up must not present W6 as a native-versus-rclone win.
- **R warm about equal to R cold** is expected (`--vfs-cache-mode off`) [reasoned]. Report it: the fallback has no
  read cache.
- **W6 slower than `rg` on N warm**: then `rg` is the better tool on a warm native mount and the write-up says so.

## 4. Dataset: synthetic, generated, never from Drive

Generator: `gen(seed=20261213, root)` inside the script, pushed into the sandbox. Deterministic, so two machines
make byte-identical corpora. All content comes from a fixed word list in the script plus numbers from the seed.

| Part | Files | Size each | Total | Shape |
|---|---|---|---|---|
| `corpus/deep/` | 4,000 `.txt` | 1 to 16 KB, log-uniform | ~20 MB | 10 x 10 x 4 directories, 10 files per leaf (depth 3) |
| `corpus/flat/` | 1,000 `.txt` | same | ~5 MB | one directory |
| `corpus/mid/` | 100 `.bin` | 1 MB of seeded random bytes | 100 MB | one directory |
| `corpus/large/` | 2 `.bin` | 256 MB of seeded random bytes | 512 MB | one directory |

- Every text file carries its own mark `RPMARK-<5 digits>`. The word `quillfeather` is in exactly 50 text files.
  `zzabsent` is in none. These are the three search terms: one hit, 50 hits, no hit (a full scan).
- `dataset.json` records file count, byte total and one sha256 over the sorted `(path, sha256)` list.
- Store files beside `corpus/`: copy `drivesearch/dist/drivesearch.pyz` in, write the `drivesearch.py` launcher
  exactly as `drivesearch/archil/extract.sh` does, then `python3 drivesearch.pyz --root <store> extract`. This gives
  `manifest.jsonl`, `text.pack.json`, `text/`, `state.json` as the service makes them. The binaries get `text: none`.
  [untested: `extract` with no remote and no OCR tools on a plain corpus; check locally first, it needs no Archil.]

**Loading goes straight onto the disk, not through Drive.** Fair, because the read path starts at the disk: the
reader mounts the disk and never talks to Drive. It writes through the filesystem, as the service's extract exec
does (`app/worker/src/index.ts`, `extractStore`), not through S3, so objects have the same form as the
product's [reasoned]. Not covered by this: Google Docs and Sheets exports, real PDFs and OCR text, real folder
shapes, and the sync itself. The write-up says "a synthetic store written directly to the disk".

## 5. Environment

- One disk `rp-<tag>` (no backing bucket), region `aws-us-east-1`, made as `results/raw/simpler-probes-20261212/probe.py`
  does (`POST /api/disks`). Users on it, made as `app/worker/src/access.ts:504` and the probe's `mkuser` do:
  one read-write mount token (loader), one read-only mount token (N), one read-only S3 key (R and C). All with
  `expiresAt` 4 hours out.
- **Loader sandbox** (ubuntu:24.04, deleted after loading): installs the Archil client, mounts read-write,
  generates the store on its local disk, runs `extract`, copies it to the mount with `cp -a`, runs `sync`, checks
  the count through the mount, unmounts. A separate machine so that the bench machine's Archil client has never
  seen the data. Record the load time (it is a free write-path number; label it [measured], n=1).
- **Bench sandbox** (ubuntu:24.04, `vcpu_count=4`, `mem_size_mib=8192` if accepted; record what was given):
  `apt-get install -y rclone fuse3 ripgrep python3 curl`, Archil client from `https://archil.com/install`.
  Generates the same store locally for arm L and checks its sha256 against `dataset.json`.
- `env.json`: kernel, CPU count, memory, `rclone version`, `archil --version`, `rg --version`, region, sandbox
  size, and the median of 10 TCP connect times to the S3 endpoint :443 and to the mount server :8100.
- Run as root in the sandbox (the cloud-agent case). No Worker, no tokens of the service: the script calls the
  mount commands directly with the product's flags. `drivesearch search` is run as the CLI runs it
  (`drivesearch-cli.py:296-301`): `python3 -I <mnt>/drivesearch.py --root <mnt> search <term>`. This leaves out the
  CLI's status call to the service [reasoned: a fixed cost, the same on both routes].

### Cold and warm

**Cold** (before each timed cold run, per arm):
1. Unmount (`archil unmount <mnt>` or `fusermount3 -u`; kill the rclone process). Copy the stop code from
   `drivesearch-cli.py` (`stop_client`, `unmount`).
2. Native: remove the client's log directory and any cache directory it reports. Run `archil mount --help` once,
   save it to the log, and use a no-cache or cache-dir flag only if one exists. Otherwise record "client cache:
   not controllable" [untested].
3. `sync; echo 3 > /proc/sys/vm/drop_caches`. Record the exit code. If it is refused, every "cold" in the
   write-up becomes "fresh mount, page cache not dropped".
4. Remount, wait for `mountpoint -q`, wait 1 s. The mount time is W0.
5. Arm C: `rm -rf /dev/shm/rp`. Arm L: step 3 only.

**Warm**: the same command twice more on the same mount with nothing dropped; report the second.

Not controllable, stated as a caveat: Archil's server-side state. The data was written minutes earlier and has
no bucket behind it, so nothing is fetched from object storage on first read [reasoned].

### Repetitions and order

- 5 cold runs and 5 warm pairs per workload and arm. If the first cold run of a workload on an arm takes over
  60 s, 3. Over 600 s: stop it, record `timeout`, n=1.
- One thing runs at a time. Within each repetition the arm order rotates (N R C L, then R C L N, ...), so drift
  in the sandbox or the network falls on every arm.
- Report median, min, max and n for every cell, and keep every sample in `results.json`. No means, no
  percentiles, no significance tests with n=5.

## 6. Workloads

`$M` is the arm's store root (`<mnt>` for N and R; `/bench/store` for L).

| # | What an agent does | Command (timed with `time.perf_counter` around one `bash -c`) | Check |
|---|---|---|---|
| W0 | Connect | mount until `mountpoint -q` and `ls $M` return | N, R |
| W1a | List the tree | `find $M/corpus -type f \| wc -l` | 5,102 |
| W1b | List with sizes | `find $M/corpus -type f -printf '%s\n' \| awk '{s+=$1} END {print s}'` | byte total |
| W2 | Read every text file | `find $M/corpus/deep $M/corpus/flat -type f -print0 \| xargs -0 cat \| wc -c` | byte total |
| W3 | Read one large file | `dd if=$M/corpus/large/0.bin of=/dev/null bs=1M` (report MB/s); sha256 on the first run per arm | hash |
| W4 | Peek at a large file | `tail -c 4096 $M/corpus/large/1.bin \| sha256sum` | hash |
| W5 | Grep | `rg -c -F <term> $M/corpus/deep $M/corpus/flat`, three terms; and `grep -rlF <term>` for the absent term only | 1, 50, 0 files |
| W6 | Search | `python3 -I $M/drivesearch.py --root $M search <term>`, three terms | 1, 50, 0 files |
| W7 | Open one file | `cat` of 50 seeded-random text files, each timed; report the median per file | bytes |

Arm C runs these instead (remote `r:` = the S3 key, config as `connect.py:662`):
- W1a/W1b: `rclone lsf -R --files-only --format sp r:<disk>/corpus`.
- W2: `rclone copy r:<disk>/corpus/deep /dev/shm/rp/deep --transfers T --checkers T --no-checksum` and the same
  for `flat`, T = 1 and 16.
- W3: `rclone copy` of `large/0.bin`, `--multi-thread-streams 0`.
- W5: W2's time plus `rg` over `/dev/shm/rp`, both parts reported.
- W4, W6, W7: not run. Note in the write-up that an API client could fetch the two index files and search them;
  that is the product's design, not a competitor's.

A run whose check fails is recorded with `ok: false` and left out of the medians; three failures in one cell stop
the script.

## 7. Script outline: `app/worker/test/readpath-bench.py`

Start from `results/raw/simpler-probes-20261212/probe.py`: reuse `scrub`, `log`, `api`, `sh`, `rec`, `mkuser`,
`remote`, the `try/finally` clean-up. Add the scrub patterns of `simple/test/e2e/journey.py` (`dsk-[0-9a-f]{16}`
to `dsk-<redacted>`; S3 key lines). Credentials reach the sandbox only through `sb.exec(env=...)` or a 0600 file,
never through a logged command line.

```
python3 app/worker/test/readpath-bench.py results/raw/readpath-20261213 [--smoke] [--arms L,N,R,C] [--reps 5]
```

1. `--smoke`: 200 text files, 1 x 8 MB large file, 1 repetition. Run this first; it must finish in under
   10 minutes and pass every check before the full run starts.
2. Make the disk and three users. Log `disk created` (no id).
3. Loader sandbox: install, generate, extract, native read-write mount, `cp -a`, `sync`, verify count, unmount,
   delete the sandbox.
4. Bench sandbox: install, generate, extract, verify sha256, write `env.json`.
5. For each workload, for each repetition, for each arm in rotated order: cold prepare, timed cold run, two warm
   runs. Append one record per run:
   `{"w": "W2", "arm": "N", "rep": 2, "state": "cold", "secs": 4.31, "ok": true, "drop_caches_rc": 0}`.
   Rewrite `results.json` after every record, so a crash keeps what was measured.
6. `finally`: unmount; delete both sandboxes, the users and the disk; log each HTTP status. A leftover is logged
   as `LEFTOVER`.
7. Print the table of medians and the five gates with pass, fail or not measured.

Time budget: 75 to 90 minutes to write and smoke-test; 60 to 75 minutes for the full run [reasoned: 5,000 small
reads over rclone at an assumed 20 to 50 ms each is 100 to 250 s per run, so W2 and W5 on R drop to 3 repetitions];
20 minutes to write `results/readpath.md`. If the run is over budget, cut in this order: `grep -r`, W7, W3 warm,
arm C1 (keep C16).

Optional, only if an hour is left: arms R and C (not N, not L) from the Claude cloud container against the same
disk, W1, W2, W5, W6, 3 repetitions. It is the one data point outside Archil's region, and it is the route cloud
agents get. Label it separately; `drop_caches` will probably be refused there.

## 8. Caveats to print at the top of the write-up

1. **Same region.** The sandbox runs in Archil's own region, next to the data. A laptop or a VM elsewhere adds its
   round-trip time to every uncached operation; many-small-file workloads suffer most. These numbers are an upper
   bound on what a remote machine sees.
2. **One region, one disk, one sandbox, one evening, n = 5 or 3.** Ranges are given; nothing is claimed that
   overlapping ranges do not support.
3. **The native client does not run everywhere.** It cannot mount in a Claude cloud container (TCP 8100 refused)
   [measured: `results/access.md` A4]. Agents there get arm R's numbers, not arm N's. The entry must say this next
   to any native number.
4. **rclone is the product's fallback as shipped**: v1.60 from apt, no VFS cache, a 10 s directory cache. A tuned
   rclone (`--vfs-cache-mode full`, a newer build, `--fast-list`) would do better. The comparison is "our two
   routes", not "Archil against rclone".
5. **Arm C is not the Drive API and not an MCP.** It is the best case for per-file fetching. Nothing here measures
   a real connector; the only connector evidence is the earlier 36-task run.
6. **Synthetic data, loaded directly.** Text files and random bytes; no PDFs, Office files, OCR or Google exports.
   5,102 files and 637 MB; nothing is shown about 100,000 files or multi-GB folders.
7. **Freshly written data, no bucket behind the disk.** A disk backed by a bucket, or data not touched for a long
   time, may read slower on first access [untested].
8. **Cold is as cold as we could make it**: fresh mount and dropped page cache; Archil's client cache and server
   state are recorded as controlled or not.
9. **Not measured:** cost (egress is $0.07/GB by the docs, [measured as docs: `results/access.md` A4]; the run reads
   roughly 10 to 15 GB), concurrent readers, writes, reads during a sync, the CLI's status call, macOS, non-root
   users.
10. **Wall time of commands only.** No model in the loop, so nothing here is a task-completion time.

## 9. Done means

- `results.json` has every sample; every reported cell has n >= 3 and all checks passed.
- `env.json` and `dataset.json` exist; the log has no token, key or disk id (grep for `dsk-[0-9a-f]`, `adt_`,
  `secret_access_key = [^<]` before committing).
- Every resource the script made is deleted, with the status logged.
- `results/readpath.md` opens with the caveats of section 8, gives the table, and states each gate as passed,
  failed or not measured. The entry quotes only passed gates.
