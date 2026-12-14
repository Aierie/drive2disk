# drive2disk: the pipeline

This folder is the sync and text-extraction pipeline. In the service, `app/worker` runs it in an Archil exec VM
(packed as `dist/drive2disk.pyz`), and the Google grant stays in the Worker. This page also describes running it on its
own with `rclone`, which is how it started. The synthetic corpus it was measured on (`vouchbench`) is not in this
repository. The scripts in `eval/` that write test files to Drive called a development route of the service that no
longer exists, so they cannot set up a corpus as they are.

Keeps a local copy of a Google Drive folder in a form an agent can search quickly, including the scans.

It does three things:

1. **Sync.** Copies the Drive folder to `corpus/` with rclone, one way. Nothing is ever written back to Drive.
2. **Extract.** Writes the text of every file to `text/`. Scanned PDFs and images are read by OCR. Only new or changed files are processed on later runs.
3. **Search.** One command that searches all of that text, tolerates reformatted numbers and OCR misreads, and says how much of the store it could actually read.

One file, Python standard library only. It calls `rclone`, `pdftotext`, `pdfimages`, `pdftoppm`, `tesseract` and, if present, `magick`.

## Setup

Sign in to Drive once with rclone. Do this yourself in a terminal; it opens a browser. Read-only scope is enough.

```bash
rclone config create gdrive drive scope=drive.readonly root_folder_id=<the folder's ID>
```

Then, in an empty directory:

```bash
python3 drive2disk.py sync --remote gdrive:
```

```bash
python3 drive2disk.py extract
```

After that, `python3 drive2disk.py refresh` does both and only touches what changed.

## What is in the store

```
corpus/          the original files, as synced
text/            extracted text, <path>.txt for each original
manifest.jsonl   one line per original
state.json       remote name, time of last sync and last extraction
listing.json     rclone's listing of the remote (source of the Drive IDs)
```

A manifest line:

```json
{"path": "Shared/Scanner Inbox/IMG_1556.pdf", "drive_id": "1AbC...", "mime": "application/pdf",
 "size": 20782, "modified": "2026-08-12T03:27:45Z", "md5": "bb87...", "text": "ocr",
 "text_chars": 1912, "pages": 1, "ocr_pages": 1, "extracted_at": "2026-12-10T16:33:02Z"}
```

`text` says how the text was obtained: `plain`, `text_layer` (a PDF with real text), `office` (docx, xlsx, pptx), `ocr`, `mixed` (a PDF with some scanned pages) or `none`.

## Commands

| Command | What it does |
|---|---|
| `sync --remote gdrive:` | Copy the remote into `corpus/` and save the listing. The remote is remembered. |
| `extract` | Extract text for new or changed files, remove text for deleted files, rewrite the manifest. |
| `refresh` | `sync`, then `extract`. |
| `search TERM...` | Files containing every term. `--any`, `--regex`, `--path`, `--name`, `--type`, `--after`, `--before`, `--method`, `--json`. |
| `ls` | List files with the same filters. |
| `show REF` | One file's record and text, by path, Drive ID or a unique part of the path. |
| `status` | Counts, last sync time, which tools are installed. |

[AGENT.md](AGENT.md) is the note to give an agent that will use the store.

## How search matches

Each result carries the strength of its match.

- **exact**: the term as written, ignoring case. An amount such as `7483.59` also matches `7,483.59`, and does not match inside a longer number.
- **loose**: letters and digits only, so `INV-772493` finds `INV 772493` on a bank statement.
- **approx**: one character off, and only in files read by OCR. Shown with a note to confirm against the original.

Every search starts with a line such as:

```
3 files match; searched 1653 files (32 read by OCR, 0 with no text). store last synced 2026-12-10T16:33:36Z, ...
```

When nothing matches, it says that this is not proof of absence and how to list the files that OCR may have misread.

## How scans are read

A scanned PDF page is one embedded image. The tool takes that image out with `pdfimages` and gives it to Tesseract directly. Rendering the page to a new image first gave worse results and took about five times longer.

Each image is read three times: Tesseract page mode 6, page mode 4, and mode 6 again on an enlarged, contrast-stretched copy. The passes make different mistakes, so the text file keeps all three and a search matches if any of them read the term.

## Measurements

All on synthetic data from `../vouchbench` (design 1), on an 8-core Mac.

**Speed, one company (1,653 files: 1,246 PDFs, 400 text files, 7 JPEGs; 32 of them scans):**

| Step | Time |
|---|---|
| First extraction | 12.7 s |
| Extraction with nothing changed | 0.3 s |
| One search | 0.3 to 0.4 s |

**OCR settings, 354 scanned invoices across ten companies (176 clean, 178 deliberately degraded).** Counted as read when the invoice number (ignoring case) or the total appears in the OCR text:

| Setting | Degraded: number read | Degraded: total read | Degraded: neither | Clean: total read |
|---|---|---|---|---|
| Embedded image, one pass (mode 6) | 156 | 162 | 2 | 167 |
| Embedded image, modes 6 and 4 | 164 | 172 | 0 | 167 |
| Embedded image, three passes (as shipped) | 170 | 172 | 0 | 176 |

The clean scans' invoice numbers were read in all 176 cases by every setting. For comparison, one pass over the page re-rendered at 200 dpi read the total on 149 of the 178 degraded scans, against 162 from the embedded image.

**Search recall, same 354 scans plus 400 randomly chosen text invoices.** For each invoice, search for its number, then for its total, and check that the invoice's own file is among the results:

| Invoices | By number | By total |
|---|---|---|
| Text PDFs and text files (400) | 400 | 400 |
| Clean scans (176) | 176 | 176 |
| Degraded scans (178) | 178 (170 exact, 3 loose, 5 approx) | 177 (172 exact, 5 approx) |

The one miss is a degraded scan whose total no pass read to within one character. The approximate matching also returned 10 wrong files across the 754 number searches; those are the ones marked for confirmation.

## Cloud comparison: 36 tasks, three ways of reaching the same store

All 36 tasks of vouchbench design 1 for one company, each run once as a cloud agent on one model, with the same prompt on every arm. Each run recorded its own token usage from its transcript (`tools/usage.py` in the task repositories).

| Per arm, 36 runs | Raw files | Google Drive connector | Prepared store + drive2disk | Same store on the Archil disk, built from Drive |
|---|---|---|---|---|
| Correct | 36/36 | 36/36 | 36/36 | 36/36 |
| Time from fire to commit (median) | 98 s | 58 s | 34 s | 50 s |
| Slowest run | 1,085 s | 436 s | 61 s | 92 s |
| Model responses per run (median) | 15 | 12 | 9 | 9 |
| Tokens written to cache (total) | 1.41M | 2.61M | 1.17M | 1.37M |
| Tokens read from cache (total) | 31.2M | 36.0M | 19.2M | 19.0M |
| Output tokens (total) | 166k | 153k | 89k | 98k |
| Largest context in a run (median) | 73k | 101k | 68k | 76k |
| Cost in input-token equivalents per task | 159k | 212k | 106k | 114k |

The fourth column was run later the same day (`../results/raw/dse2e-archil-cloud-20261211T1147Z/`). The one-click engine built the store from the real Drive folder; its documents and extracted text are byte-identical to the third column's. The session held no documents and reached them through `./run`, one bash script per call in a fresh Archil exec VM with the disk mounted read-only. It answered all 36 with the third column's token cost (+8%) and was 16 s slower at the median, about what roughly 6 exec calls a task cost. Against the Drive connector it was faster on 29 of 36 and cheaper on 35.

The prepared store was the cheapest arm on 35 of the 36 tasks and the fastest on 34. By the weighted figure it cost about a third less than raw files and half as much as the Drive connector. The weights are assumed (cache reads 0.1x, cache writes 1.25x, output 5x the input price), not taken from the price list; with cache reads from 0.05x to 0.2x and cache writes at 1.25x or 2x the ratios stay between 0.65 and 0.72 against raw files and 0.48 and 0.51 against Drive.

What this does not show:

- Accuracy. All three arms are at 36 of 36, so this is a comparison of time and cost only.
- How much of the gain is the search command and how much is simply having the text extracted in advance. In the one run log read in full, the agent used `drive2disk.py search` for its first query and `ls --method ocr` to list the scans, then worked with `grep` and `cat` on `text/`. An arm with the extracted text but without the tool would separate the two; it has not been run.
- Anything about real Drive, for the third column. Its prepared store was built from a local copy of the synthetic corpus; the fourth column's was built from the real Drive folder. The 12.7 s of extraction happens once and is not in the per-task figures.
- Variation. One run per task per arm, fired at different times of day. The counts stop when the usage script runs, so each run's commit, push and final message are not included, on any arm.

Per-run figures are in `../vouchbench/runs/cloud-v1-rerun.jsonl`.

## Agent trial

Six tasks from vouchbench design 1, one company, each given to a separate local agent  in its own folder holding the prepared store, `drive2disk.py`, [AGENT.md](AGENT.md) and the task. The answer key was not in the folder. The six tasks are the same six used in an earlier local trial where the agents got only the raw files and had to convert them themselves.

| | Raw files (earlier trial) | Prepared store + drive2disk |
|---|---|---|
| Correct | 6 of 6 | 6 of 6 |
| Time per task | 125 to 196 s | 38 to 69 s |
| Tool calls per task | 10 to 19 | 7 to 13 |
| Tokens per task | 75k to 120k | 70k to 90k |

The six cover a degraded scan, an invoice addressed to the sister company, a revised invoice with an unchanged total, two invoices booked as one entry with a missing bank statement, a near-duplicate, and an entry with no valid invoice.

What this does and does not show: accuracy was already at the ceiling, so the only visible gain is time, and the time saved is roughly the conversion work the agents no longer do (the one-off extraction took 12.7 s and is not counted in the right-hand column). Six tasks, one run each, and the two trials were run at different times. The full 36-task comparison is in the section above.

What the agents said was missing, in their own reports:

- Search by amount is useless for a vendor that bills the same amount every month (130 hits). They wanted filters for who a document is billed to, the period it covers, and its type (invoice, order, statement).
- Nothing marks a file as superseded by a later revision.
- `--after` and `--before` use the file's modified date, not the date written on the document.
- A vendor alias in the ledger ("NG Disposal") had to be resolved by hand from the vendor master.

All four are about fields read out of the documents, which this version does not attempt.

## Running as a service (one click per folder)

The deployed Worker in `app/worker` runs all of this for you: on its page you paste a Drive folder link and click
once; the folder is copied onto an Archil disk with rclone, extracted with this script in an Archil VM, and kept in sync
every minute. Each folder gets its own store under `spike-d/store/<folder>-<id>/`; `spike-d/store/INDEX.md` lists them
all with their freshness, and `status` / `search` print "in sync with Drive as of <time>". Results and timings:
`results/drivesearch-e2e.md`.

## Limits

- The data is synthetic. Real scans have handwriting, stamps, skew and multi-column layouts that these do not.
- Search reads every text file on each query (from one packed file, `text.pack.json`). That is fast at a few thousand
  files; at hundreds of thousands it would need an index.
- OCR is English only and has no handwriting support.
- Old `.doc`, `.xls` and `.ppt` files, and anything else not listed above, get `text: none`. They are counted in every search summary.
- Run by hand (`sync`, `refresh`), the copy is as fresh as the last run; run by the service, it is checked every minute.

## Tests

```bash
python3 -m unittest discover -s tests
```

20 tests. The OCR test needs `tesseract`, `magick` and poppler; the sync test needs `rclone`. Both are skipped when the tool is missing.
