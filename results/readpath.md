# Read path: native client against rclone against fetching each file

The reviewer designed this benchmark before it ran, and wrote down beforehand what would count as the claim failing (`results/readpath-bench-plan.md`).
The script is `app/worker/test/readpath-bench.py`, and the evidence is in `results/raw/readpath-20261213/`.
Run on 13 Dec 2026, 05:20–05:48 UTC, on build c2434ca of drivesearch-e2e.

## Caveats (read these first)

1. **Same region.** The sandbox runs in Archil's own region, next to the data: the TCP connect to the S3 endpoint
   took 2.6 ms (`env.json`). A laptop or a VM elsewhere adds its round-trip time to every uncached operation, and
   workloads with many small files suffer most. These numbers are an upper bound on what a remote machine sees.
2. **One region, one disk, one sandbox, one morning, n = 5.** Ranges are given. Nothing is claimed that
   overlapping ranges do not support.
3. **The native client does not run everywhere.** It cannot mount in a Claude cloud container, because outbound
   TCP 8100 is refused [measured: `results/access.md` A4]. Agents there get arm R's numbers, not arm N's. Any
   native number in the entry must say this next to it.
4. **rclone is the product's fallback as shipped**: v1.60 from apt, no VFS cache, a 10 s directory cache, a 1 s
   attribute cache, and ListObjectsV2 (see the listing finding below). A tuned rclone (`--vfs-cache-mode full`, a
   newer build) would do better. The comparison is between our two routes, not "Archil against rclone".
5. **Arm C is not the Drive API and not an MCP.** It is the best case for fetching file by file (rclone copy over
   S3 in the same region). Nothing here measures a real connector. The only evidence about the connector is the
   earlier 36-task run: Drive connector 58 s median, the store on Archil 50 s, the local store 34 s, all 36 correct
   on every arm. That was one run per task, with synthetic data [measured: `drivesearch/README.md`, "Cloud
   comparison"].
6. **Synthetic data, loaded directly.** Text files and random bytes: no PDFs, Office files, OCR or Google exports.
   5,102 files, 669 MB. Nothing is shown about 100,000 files or folders of several GB.
7. **Freshly written data, no bucket behind the disk.** A disk backed by a bucket, or data not touched for a long
   time, may read slower on first access [untested].
8. **Cold means a fresh mount and a dropped page cache** (`drop_caches` returned 0 each time). Archil's client has
   no switch to turn its cache off (`archil mount --help` is in `env.json`). The only Archil directories on disk
   belong to the sandbox, so after an unmount no client cache was found to survive [reasoned]. Server-side state is
   not controlled.
9. **Not measured:** cost (egress is $0.07/GB by the docs [`results/access.md` A4]), concurrent readers, writes,
   reads during a sync, macOS, non-root users.
10. **Wall time of commands only.** There was no model in the loop, so none of these is a task-completion time.

## Setup

- **Data:** the generator in the script with seed 20261213. `deep` holds 4,000 text files of 1–16 KB in
  10×10×4 folders, 10 per folder. `flat` holds 1,000 text files in one folder. `mid` has 100 × 1 MB, `large`
  has 2 × 256 MB. 5,000 text files hold 27.7 MB. The term "quillfeather" is in 50 files, "quasarbloom" in 1,
  "zzabsent" in none. The data was loaded onto a new disk through the native client in 3.6 s, and the count was
  checked.
- **Bench machine:** one Archil sandbox, 4 vCPU / 8 GiB, Ubuntu 24.04. Archil Client v1.0.0-1796426303,
  rclone v1.60.1-DEV, ripgrep 14.1.0.
- **Arms:**
  - **L:** the same store on local disk.
  - **N:** a read-only native mount.
  - **R:** a read-only rclone mount with the reader's flags (`connect.py`).
  - **C1 / C16:** `rclone copy` over S3 with 1 or 16 transfers into `/dev/shm`, then the same local tool.
- **Repetitions:** 5 per cell, arm order rotated, cold then warm. All 185 timed runs passed their output checks.
  Every sandbox, key and the disk were deleted, each with status 200 (`run.out`).

## Results (seconds, median [min..max], n = 5)

| Workload | L local | N native | R rclone (fallback) | C16 fetch then tool | C1 fetch then tool |
|---|---|---|---|---|---|
| W0 mount until readable | – | 0.11 [0.06..0.12] | 0.13 [0.08..0.20] | – | – |
| W1a list the tree (5,102), cold | 0.025 | 0.59 [0.56..0.59] | 2.43 [2.32..2.54] | 0.24 (list only) | 0.24 (list only) |
| W1b list with sizes, cold | 0.038 | **0.63** [0.59..0.69] | **24.4** [22.8..25.3] | – | – |
| W2 read all 5,000 text files, cold | 0.26 | **9.07** [8.58..9.88] | **49.3** [48.3..49.8] | 1.88 (fetch 1.83) | 23.4 (fetch 23.3) |
| W2 warm | 0.047 | 3.86 [3.74..4.23] | 49.6 | – | – |
| W3 read one 256 MB file, cold | 0.10 | 0.32 (≈800 MB/s) | 0.50 (≈510 MB/s) | – | 0.69 (fetch 0.54) |
| W4 last 4 KB of a 256 MB file, cold | 0.005 | 0.008 | 0.030 | – | – |
| W5 `rg` one term over 5,000 files, cold | 0.090 | **2.40** [2.23..2.41] | **12.6** [12.5..13.3] | 1.75 (fetch 1.74) | 23.1 |
| W5 warm | 0.010 | 0.96 | 12.0 | – | – |
| W6 `drivesearch search`, cold (3 terms) | 0.79–0.80 | 0.85 | 1.17–1.18 | not run | not run |
| W7 open one file, per file, cold | 0.0009 | 0.0053 | 0.0182 | – | – |

Full per-cell numbers are in `full-run/summary.json`, and every sample is in `full-run/results.json`.

## Gates, as set before the run

| Gate | Test | Outcome |
|---|---|---|
| **G1** native clearly faster than rclone | R's min above N's max, and median ratio ≥ 2, on W1b, W2 and W5 cold | **Passed.** W1b 39× (22.8 > 0.69), W2 5.4× (48.3 > 9.88), W5 5.2× (12.5 > 2.41). |
| **G2** repeat reads within 3× of local | median(N warm) ≤ 3 × median(L warm) on W2 and W5 | **Failed.** W2: 3.86 s against 0.047 s (83×). W5: 0.96 s against 0.010 s (99×). |
| **G3** search answers fast on either route | W6 cold ≤ 3 s on N and R | **Passed.** N 0.85 s, R 1.18 s. |
| **G4** per-file fetch reported | C1 and C16 reported; say so if C16 + `rg` beats N on W5 cold | **Reported, and C16 beats N.** C16 fetch plus `rg` takes 1.75 s against N's 2.40 s cold. On W2 it takes 1.88 s against 9.07 s. C1 takes 23 s. |
| **G5** mount time | W0 median per route | **Measured.** N 0.11 s, R 0.13 s. |

What the results say, without spin:

- **The native client is the fast route, and clearly so** (G1): 5–39× faster than the rclone fallback cold, with
  no overlap in ranges. For the many-small-files work agents do (list with sizes, read everything, grep
  everything), the native client is what makes the read path optimised. Agents in Claude cloud containers cannot
  use it (caveat 3) and get the R column.
- **Repeat reads are not near local speed** (G2 failed). Warm, the native client still spends about 0.8 ms per
  file open: 3.9 s for 5,000 files, against 0.05 s from local disk. A likely cause is the client's 1 s metadata
  lifetime (`--dentry-ttl-secs`, default 1), so a run longer than a second checks with the server again
  [reasoned, untested]. The entry must not claim local-like repeat reads.
- **Bulk parallel fetching wins a one-off full scan** (G4). Pulling all 5,000 small files with 16 parallel
  transfers in the same region, then grepping locally, beat the cold native mount: 1.75 s against 2.40 s. It also
  beat it by a wide margin on reading everything: 1.88 s against 9.07 s. With one transfer at a time it is 10×
  slower than native. That is the honest picture: the mount's advantages are no fetch step, no local copy to keep
  in step, single-file and partial reads (W4, W7) and tools that work unchanged. It is not raw throughput against
  a well-parallelised bulk copy.
- **Search is fast on both routes because of the index, not the client** (G3). `drivesearch search` reads two
  index files, not 5,000, so it takes 0.85 s on N and 1.18 s on R, against 0.80 s on local disk (mostly Python
  start-up). As the plan required, this is not presented as a native-against-rclone result. Without the index, a
  full grep on the rclone route takes 12.6 s.
- **On the rclone route, `find -printf %s` costs 24 s** against 2.4 s for a plain listing, warm or cold. The
  likely cause is the reader's 1 s attribute cache expiring during the walk [reasoned, not root-caused].

## Listing finding: Archil's S3 endpoint ignores `Marker` (found by this benchmark, fixed in the reader)

The first full run (`full-run-v1/`) could not measure arms R and C:
- The rclone mount crashed on the folder of 1,000 files after 75–80 s ("Software caused connection abort", then
  "Transport endpoint is not connected").
- `rclone lsf -R` timed out at 600 s.

The run then ignored Ctrl-C, and its resources had to be deleted by hand. The script now stops cleanly on
SIGTERM: in a test it finished its cleanup in 3 s.

Probes, each on its own disk with tiny synthetic files, everything deleted:

| Probe | Result | Evidence |
|---|---|---|
| rclone v1.60 defaults (`provider = Other` → ListObjects v1) | 999 and 1,000 entries listed in 0.4 s with 1,000 per page. **Every listing that needed a second page hung**: 1,001 entries, any folder at 500 per page, and the recursive list. | `listing/rclone-v1-default.log` |
| Raw S3 calls through boto3, 1,001 objects | ListObjectsV2 with a **continuation token returns page 2 correctly** (1 key; 500 keys at 500 per page). ListObjectsV2 with **StartAfter**, and ListObjects v1 with **Marker**, **return page 1 again** (first key `x0000`). | `listing/raw-s3-pages.log` |
| rclone with `--s3-list-version 2` | All seven cases listed fully in 0.26–0.50 s, including 1,001 entries at 500 per page and 3,000 recursive. | `listing/rclone-list-version-2.log` |
| Native client, 1,001 and 5,000 entries in one folder | Listed in 0.14 s and 0.50 s on a fresh read-only mount after dropping caches. It does not use S3. | `listing/native-client.log` |

- **Cause:** Archil ignores `Marker` and `StartAfter`, and v1 has no continuation token. A v1 client therefore
  gets page 1 again and again, and never finishes. [measured]
- **Impact before the fix:** the reader's rclone route, which is what cloud agents use, could not list any folder
  of more than 1,000 entries. Any S3 tool that lists with v1, or pages with StartAfter, has the same problem.
- **Fix:** both readers now write `list_version = 2` into the rclone config. That is c2434ca on drivesearch-e2e,
  and f44fd6b on simpler for its reader and the original's.
- **Deployed:** the dev Worker `archil-spike-d` now runs f44fd6b, which keeps `/v2`. Its `/r/connect.py` and
  `/v2/drivesearch` both serve the line [measured: fetched after deploy].
- **Benchmark config:** it uses the same line, so the R and C columns above are the fixed reader.
- **[untested]** A full connect through the deployed reader to a shared folder of more than 1,000 files. The
  config line is the one the rclone probe verified.
- **Worth reporting to Archil:** honour `Marker` and `StartAfter`, or document that clients must use ListObjectsV2
  with continuation tokens.

## What the entry may say (passed gates only)

- "With Archil's native client, listing with sizes, reading and grepping 5,000 files is 5–39× faster than our S3
  fallback (same region, cold)." Say next to it that the native client cannot mount in Claude cloud containers.
- "`drivesearch search` answers in under 1.2 s over 5,000 files on either route, because it reads an index, not
  every file."
- "Mounted and readable in about 0.1 s."

## What the entry must not say

- That repeat reads run at local speed (G2 failed).
- That the mount beats every API approach on throughput. A 16-way bulk copy in the same region beat it on full
  scans (G4).
- Anything about the Drive connector beyond the earlier 36-task numbers and their caveats.

## Not tested

- Machines outside Archil's region.
- Larger corpora.
- Bucket-backed disks.
- A tuned rclone.
- Native `--dentry-ttl-secs` above 1 for warm reads.
- Concurrent readers.
- The deployed reader end to end on a folder of more than 1,000 files.
