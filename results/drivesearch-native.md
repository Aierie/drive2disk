# Google-native files (Docs, Sheets, Slides): turning them into searchable text accurately

**Verdict.** A Google-native copy of the eval corpus becomes fully searchable: 412 of 412 invoices by number and by
total, the same as the plain corpus. This needs two things:
- read Docs, Sheets and Slides as docx, xlsx and pptx, fetched one by one by Drive ID;
- give every Google file its own name in the store (`Name.gdoc`, with a suffix for a second file of the same name).

This is now deployed (Worker version 7e8cbb7e) and measured on the live sync: **412/412 by number and by total**.
The previous sync reached 407 by number and 410 by total: it exported Docs as markdown through rclone, and same-name
Docs overwrote each other on the disk.

The translation layer is rebuilt around per-format handlers with fixtures, and works the same for OneDrive's files.
Every handler was rewritten to the file-format standard and checked against Google's own renderings. Deployed after the
owner's go-ahead (section 7).

Tags:
- [ran-container]: this container, driving the real Google Drive account through the deployed Worker's
  `/d-gwrite` test route (an access token held by the Durable Object), and running extraction locally.
- [ran-deployed]: the deployed Worker `archil-spike-d` (version 520018ea) syncing a folder to the Archil disk.
- [offline]: built from real exports cached in this container; the deployed sync was not involved.
- [docs]: from Google's documentation.
- [untested]: could not be created or run.

Raw evidence: `results/raw/dsnative-20261211/`, with Drive IDs redacted. Code: `drivesearch/` (handlers, fixtures,
index, adapter); design in `drivesearch/HANDLERS.md`.

## 1. Ground truth: a Google-native copy of the eval corpus

### The copy [ran-container]

Every file of the eval corpus was copied into a new Drive folder `ds-native-copy` (`drivesearch/eval/native_copy.py`).
The eval corpus itself was only read. The 1,653 files became:
- 617 Google Docs: text invoices and POs, uploaded with conversion;
- 149 Google Sheets: payment runs and statements;
- 887 unchanged copies: scans and other files.

This took 444 s.

### Recall, by Drive ID where the store allows it

| Store | By number | By total | Notes |
|---|---|---|---|
| Plain corpus (the files as uploaded) | **412/412** | **412/412** | the reference |
| Native copy, deployed sync [ran-deployed] | 407/412 (text 375/380) | 410/412 (text 378/380) | 1,646 files on disk of 1,653 |
| Native copy, each export format [ran-container] (6 combinations: Docs as md, docx, txt or pdf; Sheets as xlsx or csv) | 407/412 each | 410/412 each | Same 7 misses whatever the format |
| Native copy, new layout, real exports by ID [offline] | **412/412** | **412/412** | 766 Google files exported, 0 unreadable |
| Native copy, new layout, **deployed sync** [ran-deployed] | **412/412** | **412/412** | 765 exported as docx/xlsx; 1 too large for docx, read from md + txt after a fix (section 2, large Docs) |

- **Scans:** in every row, 19/19 clean and 13/13 poor scans are found. One poor scan matches by number only as
  "approx" (one OCR character off), the same as in the plain store.
- **The 7 misses** all come from 7 pairs of Docs with the same name, made from `X.pdf` and `X.txt` in the same
  folder. Both convert to a Doc called `X`. rclone writes both to `X.md`, so one overwrites the other. The export
  format does not matter.
- **The new layout fixes it.** Google files are stored as `X.gdoc`. The oldest of two same-name Docs (by creation
  time) keeps that name and the other becomes `X~<first 8 characters of its ID>.gdoc`. Each is exported by its own
  ID.
  - The offline proof first lacked 7 exports: the format test had cached exports by name, so each pair shared one.
    Those 7 Docs were then exported by ID (7 × HTTP 200) and the proof was rerun with no stand-ins.
  - Extraction took 11.4 s. A second run took 0.22 s and extracted nothing.
  - Log: `raw/dsnative-20261211/native-v2-proof.log`.

## 2. Which export format per type, chosen by measurement

### Corpus scale: 617 Docs and 149 Sheets [ran-container]

Each file was exported by ID through Drive's `files.export`. Source: `raw/dsnative-20261211/formats.json`.

| Type → format | Failures | Export time, median / p90 | Bytes, all files | Text characters | Recall (pair) |
|---|---|---|---|---|---|
| Doc → md | 0 | 618 / 739 ms | 0.17 MB | 168,565 | 407 / 410 |
| Doc → **docx** | 0 | 601 / 757 ms | 4.5 MB | 141,035 | 407 / 410 |
| Doc → txt | 0 | 294 / 376 ms | 0.15 MB | 150,577 | 407 / 410 |
| Doc → pdf | 0 | 281 / 361 ms | 18.9 MB | 173,887 | 407 / 410 |
| Sheet → **xlsx** | 0 | 727 / 942 ms | 1.3 MB | 154,139 | (with each Doc format) |
| Sheet → csv | 0 | 289 / 426 ms | 0.17 MB | 166,913 | |

- Recall cannot separate the formats on this corpus: every format carries the invoice numbers and totals. The
  choice rests on the feature probe below.
- Character counts differ by layout, not by content. pdf pads with spaces, csv repeats commas, md adds markup.

### Feature probe: lab files with a marker for each feature [ran-container]

The lab folder holds a Doc, a Sheet and a Slides deck built by `eval/native_fixtures.py`, each containing every
feature asked about, with a unique marker per feature. Each was exported in every format, twice. Source:
`raw/dsnative-20261211/lab-exports.jsonl`. The texts below are from the current handlers.

**Doc** (body, heading, table, link, picture with alt text, header, footer, footnote, comment):

| Format | Kept | Lost | Notes |
|---|---|---|---|
| **docx (chosen)** | everything except the comment: table rows on one line, header, footer, footnote, alt text as `[image: …]` | comment | 371 KB, because the picture is full size |
| md | body, tables (one row per line), footnote, alt text | header, footer, comment | the picture is embedded as **base64** (249,364 of 249,771 bytes); the md handler reduces it to `[image: alt]` |
| txt | everything except the comment | comment; **each table cell on its own line**, so amount and label are split | |
| pdf | everything except the comment; table rows stay on one line | comment | alt text is only in the PDF's structure tree; pdf@2 now reads it |

- The **comment** is in no export format. It needs Drive's comments API, which is planned as an "extras" part
  ([untested]).
- **Open suggestions** (one suggested insertion, one suggested deletion, made by hand in the editor; fixture
  `docx/google-doc-suggestions`):

  | Format | Suggested insertion | Suggested deletion (still in the Doc) |
  |---|---|---|
  | docx | present, as a tracked insertion (`w:ins`) | present, as a tracked deletion (`w:del`) |
  | md, pdf | present inline | present inline |
  | txt | absent: txt is the Doc without its suggestions | present |

  docx@2 read insertions and skipped deletions, so the index showed the Doc as if every suggestion were accepted,
  and words still in the Doc could not be found. **docx@3** keeps the body as before and adds the deleted words
  as their own part, "Tracked deletions:". This also covers Word files with tracked changes. On the 1,653-text
  corpus no text changed (`check_baseline`: 1653 identical), because none of its files has a tracked deletion.
  The suggester's name is in the docx (`w:author`) and is never read.
- **Doc tabs** (three tabs, one of them a child tab, made by hand; fixture `docx/google-doc-tabs`): every format
  (docx, md, txt, pdf) has every tab's text, in tab order. No format marks where a tab starts, and none has the
  tab names. Nothing is lost except the tab names.

**Sheet** (three tabs, one hidden; a hidden column; currency, date and percent formats; formulas including one
across tabs; a merged cell; a 16-digit number; a leading zero; a comment):

| Format | Kept | Lost |
|---|---|---|
| **xlsx (chosen)** | all tabs including the hidden one (marked), displayed values (5,560.69, $1,234.50, 15 Mar 2026, 12.5%), formula results (never formulas), merged text once, leading zero, the hidden column (kept in place and marked), the comment | nothing measured |
| csv | first tab only, with displayed values; the hidden column is included | second and hidden tabs, comment |

- **Displayed values checked against Google's own rendering:** the xlsx handler's first tab equals Google's csv
  export, cell by cell. That is 10,308 non-empty cells across all 149 corpus Sheets with 0 mismatches, and 0 on the lab
  Sheet.
- **The 16-digit number:** Sheets shows 4417000012345680, rounded to 15 significant digits, as Excel does. The text
  now shows the same. The same digits stored as text keep all 16.
- **Very large Sheets:** a generated 1,000,000-cell sheet extracts in 3.3 s with a 60 MB peak. Whether Drive will
  export a Sheet that large was not tried: [untested].

**Slides** (title, body, table, speaker notes, three slides):

| Format | Kept | Lost |
|---|---|---|
| **pptx (chosen)** | everything, with notes after their slide | nothing measured. The notes were missed until pptx@2 |
| txt | everything; table cells on separate lines | table rows split |
| pdf | everything except notes | speaker notes |

### Same file, two exports [ran-container]

| Format | Same bytes twice? | Same text twice? |
|---|---|---|
| md, txt, csv, pdf | yes | yes |
| docx | sometimes not | yes |
| xlsx, pptx | **never** (zip timestamps, ids) | yes, once the table-style ID was dropped from pptx text |

Therefore a re-export must be judged by its text hash, never by its bytes. The new index does this (section 3).

### Large Docs

Drive's `files.export` refuses output over about 10 MB.

- A Doc with four large pictures gave **403 exportSizeLimitExceeded** for docx and pdf. md (5.3 MB, nearly all
  base64) and txt worked.
- The adapter's fallback chain:
  1. docx through `files.export`;
  2. docx through the file's `exportLinks` URL;
  3. md together with txt;
  4. txt alone.

  It only moves down after a size refusal, and the record says what was lost.
- **The export link's cap is higher, but it has one** [ran-deployed]:
  - The lab's Big doc was refused by `files.export` and read as docx through its export link: 15,897,923 bytes,
    the full document, nothing lost (second sync of `ds-native-lab` on version 24a548fe).
  - In the native copy, one converted Doc was refused as docx both through `files.export` and through its export
    link. The chain read it from md + txt (569 bytes of text), and its record says `export_degraded,
    doc_structure_partial`, with both refusals.
  - So step 2 is worth keeping. Where the export link's limit lies was not measured.
  - A record read through the export link was marked "degraded" and listed in status as a fallback, though nothing
    was lost. Now only a step that has losses marks the record degraded (test `test_store`, "Link doc"). Records
    already written keep the old flag until the file next changes.
  - On the VM's route, Drive sent the first refusal as HTTP 413 with an HTML page, not as the JSON 403. The fetcher now
    treats 413 as "too large" (commit "Fetcher: Drive's size refusal can arrive as HTTP 413").

## 3. Change detection [ran-container + ran-deployed]

Each action below was taken on one lab Doc, followed by a 150 s wait while the deployed sync ticked
(`eval/change_detect.py`).

| Action | Doc `version` | `modifiedTime` | Change-feed entry | Deployed sync re-exported and re-extracted |
|---|---|---|---|---|
| Export it 3 times (md, docx, txt) | unchanged | unchanged | none | no |
| A view (`viewedByMeTime` set) | +1 | unchanged | **yes** | no, but the folder's sync ran a tick |
| Add a comment | +1 | **changed** | yes | **yes** |
| Rename and rename back | +2 | changed | yes | yes |
| Replace the content | +2 | changed | yes | yes |

- **Gap 18 (views and comments):** a view costs one sync tick (a listing, no download). A comment costs a full
  re-export and re-extraction, although comments are in no export.
- **What marks a native file changed:** `modifiedTime`, not `version`, which also moves on views.
- **The new index** [offline, tested]:
  - It fetches a Google file only when its `modifiedTime` has moved.
  - It hashes the extracted text. When the hash is unchanged (comment, rename, a nondeterministic re-export), the
    text file and the search pack are not rewritten.
  - This was tested on Sheet and Doc re-exports with different bytes (`tests/test_store.py`, the lab proof).
- **On the deployed sync (B3) [ran-deployed]:** `change_detect.py` was rerun on version a4c8b905 against the v2
  manifest (`raw/dsnative-20261211/change-detect-v2.jsonl`):

  | Action | Re-exported | Text hash changed |
  |---|---|---|
  | Export only | no | no |
  | A view | no (the folder's sync ran, nothing was fetched) | no |
  | Add a comment | yes | no (comments were not read yet in that build) |
  | Rename and rename back | yes | no |
  | Replace the content, with text identical to an earlier edit | yes | no (correct: same words) |
  | Replace the content, new marker (`b3-redo.json`) | yes | **yes, searchable 60 s after the edit** |

  A comment, rename or view therefore leaves the text file and the search pack untouched. Since comments are read
  (next subsection), a comment now changes the text, which is right: its words are searchable.

### Comments (B7) [ran-deployed]

- No export carries a Doc's or Slides' comments: docx, md, txt and pdf of a Doc, and pptx of Slides with a comment
  added through the API, contain none. A Sheet's xlsx has them.
- Docs, Slides and Drawings now get Drive's `comments.list` right after an export: one line per comment and reply
  in a last part "Comments:". Only the comment text is requested, never authors or dates, and resolved comments
  are kept.
- On the lab folder (version 25c127a3), every Doc, Slides and Drawing record got its comments with one call each
  and no re-export, including records written before this build. `COMMENT-MARK`, `SLIDES-COMMENT-MARK` and the
  change test's comment are all found under "Comments:".
- A refused call leaves the record `ok` with the loss `comments_not_read`.

## 4. Identity and name clashes

Every record in the new manifest (version 2, one record per Drive item, keyed by its ID) carries the provider, the
kind, the native type and MIME type, the export format and how it was fetched, the Drive ID, a live link, and the
revision fields. Every search hit shows them, e.g.

```
[exact] Finance/Q1.gsheet  [Google Sheet, exported as xlsx, id 1AbCdEfGhI..., https://docs.google.com/spreadsheets/d/.../edit]
```

| Case | Deployed sync [ran-deployed] | New layout [offline] |
|---|---|---|
| Doc `clash` and a real file `clash.md` in one folder | the real file wins; the Doc is not on disk | `clash.gdoc` and `clash.md`, both searchable |
| Two Docs named `twin` | one on disk, with no Drive ID in the manifest | `twin.gdoc` (older) and `twin~<id8>.gdoc`; a hit says "one of 2 items named twin" |
| Shortcut to a Doc | exported again as a full copy (249,771 characters) | an alias record with no bytes, listed under the target's hits |
| Forms, Sites and other items with no text | listed as skipped | searchable by name (`[name]` hits), with the reason |

`show` accepts a Drive ID or a live link.

## 5. What cannot come across, and the reason shown in `status`

The new `status` lists each of these with its reason. "Test" says whether it was made in the lab and exported
for real.

| Type or case | What Drive gives | Shown in status | Test |
|---|---|---|---|
| Google Form | pdf and txt give 400; zip works but holds no question text | "Google Form: Drive cannot export a form's questions; open it in Forms" | ran |
| Google Site | txt is 25 useless bytes; pdf and zip give 400 | unsupported, with the reason | ran |
| Apps Script project | not listed by the inventory's `files.list` query; export not available | unsupported (needs a separate listing query to appear at all) | partly: created, but absent from the listing |
| Third-party app file (drive-sdk) | 403 `fileNotExportable` in every format | "made with a third-party Drive app; Drive offers no export". The deployed sync showed "Google 449428856811 file" | ran |
| Google Drawing | svg, png and pdf; text only in svg | read through svg | ran (the lab Drawing has no text) |
| Download disabled (`copyRequiresWriterPermission`) | the **owner** still exports normally | flagged in status | ran as owner. From an account without edit rights: [untested], needs a second account |
| Export over about 10 MB | 403 `exportSizeLimitExceeded` for docx and pdf | the fallback used and what it lost | ran |
| Very large Sheet | not tried at Drive's limits | | [untested] |
| My Maps, Jamboard, Fusion Tables | creation through the API failed (500) | reasons written from Google's documentation | [untested] |

## 6. What was built: a translation layer that also fits OneDrive

There are three layers (`drivesearch/HANDLERS.md`):
1. **Source adapters**, one per provider. Google's (`sources/gdrive.py`) decides store paths, the twin rule, which
   format to export, the fallback chain and the reasons for unsupported items.
2. **Handlers**, one per file format, with no provider code (`handlers/*.py`). A source adapter tells the registry
   the format; otherwise it is detected from the file's content, then its extension, then its MIME type.
3. **One index** (`core/store.py`, `core/index.py`). It writes the manifest and the search pack. It decides from
   `modifiedTime` whether to fetch, and from the text hash whether to rewrite.

**Versions.** Each text records the handler version that made it, e.g. `xlsx@2+_numfmt@2`. Fixing one handler
re-reads only its own files, without downloading again.

**Fixtures.** `fixtures/<handler>/<case>/` holds the input, a second export of the same file where taken,
markers, must-be-absent strings, known losses and a golden text.
- One test runner checks every case, with known bugs as strict expected failures.
- A golden that changes without a version bump fails.
- Lab exports had their account metadata removed. Other inputs are generated with the standard library.

**Five handler agents** worked in parallel, one per format family, each limited to its own files. Every handler was
rewritten to its file-format standard (stdlib Python; a review by a separate agent found no need for another language):

| Handler | Main fixes | Checked against |
|---|---|---|
| docx@2 | expat parser; tracked changes; fields with no instruction text leaking; text boxes read once; no-break hyphen kept, so INV-4812 stays searchable; endnotes; comments without authors; Strict files | 610 real exports: text unchanged. Token sets equal Google's txt export for 609/610; the 610th is a same-name pair |
| xlsx@2 + number formats @2 | streaming parser; full number-format standard; comment boilerplate removed; hidden columns and rows marked in place; 15-digit display | Google's csv: 0 mismatches in 10,308 cells. 133 → 2 ms per file |
| pptx@2 | speaker notes (were missed); slide order; charts; SmartArt; alt text; comments | the token multiset equals Google's txt export |
| pdf@2, image@2 | a page is a scan by its images, not its text length (short Docs were OCRed: 4,177 → 16 ms); alt text from tagged PDFs; HEIC gives a reason where there is no HEVC decoder (the sync VM has one: see the correction below); AVIF; faster OCR | recall 412/412; 1,653 corpus texts unchanged |
| plain formats | UTF-16 and Windows-1252 text read correctly; Google md backslash escapes removed (193 in 149 Docs); new csv, eml, rtf and svg handlers; html rewritten | every txt-export line found in the md text for 608/610 Docs (461 before); csv equals the xlsx first tab for 149/149 |

**Proof that nothing regressed** [ran-container], with every handler change in:
- `pytest tests`: 856 passed, 5 skipped (OCR goldens that depend on the Tesseract version).
- A fresh extract of the 1,653-file corpus: every text identical to the pre-refactor baseline
  (`eval/baseline_text_sha.json`).
- Recall: 412/412.

**OneDrive.** The handlers and the index have no Google code. A OneDrive adapter supplies paths, identity, links
and the format of each file. Office files are already native there, so they need no export at all.

## 7. Deployed [ran-deployed]

Deployed on 2026-12-11 (Worker version 58cc6c7c, then 7e8cbb7e with the 413 fix):
1. **rclone skips Google files** (`--drive-skip-gdocs`). The extract step exports each Google file by Drive ID on the
   VM: `sources/gdrive.DriveApiFetcher`, docx/xlsx/pptx/svg with the fallback chain.
   - The VM holds no credential: the exec's egress policy adds a fresh read-only token for `www.googleapis.com` and
     `docs.google.com`.
   - At most 3 exports run at a time. Rate limits and 5xx are retried with backoff.
2. **`drivesearch.pyz` replaces the single `drivesearch.py`.** It is 97 KB, built reproducibly by `npm run deploy`,
   and written to the disk over Archil's S3 API once per build. Each store keeps a two-line `drivesearch.py`
   launcher, so agents still run `python3 drivesearch.py search`.
3. **The inventory asks for revision fields.** `drive.json` on the live store: all 1,726 items carry `version` and a
   live link; real files carry their head revision.

**Live result on `ds-native-copy`:**
- **First sync on the new code:** 412 s. rclone deleted the 759 old exports from `corpus/`, then 2 extract execs
  exported 765 Google files and read all 1,653 records.
  - Recall by Drive ID: 412/412 by number and by total (`raw/dsnative-20261211/recall-native-deployed-byid.txt`).
  - One Doc failed on the unrecognised 413. After the fix, the resync read it from md + txt.
- **Resync with nothing changed in Drive:** 15 s from start to ready, with nothing re-exported
  (`raw/dsnative-20261211/deployed-native-sync.log`).

## 8. Not tested, and why

- **Download disabled, seen from an account without edit rights:** needs a second Google account; not available.
- **A third-party app file with real content:** needs such an app (e.g. diagrams.net) set up on the account; not
  done. The lab file is an empty drive-sdk item.
- **Drive's export rate limits at volume:** the 765-export sync at 3 at a time ended with every export done. Retries
  were not recorded then, so whether rate limits were hit is unknown; a burst test above 3 has not been run.
- **Very large Sheets at Drive's export limits:** not tried.
- **My Maps, Jamboard, Fusion Tables:** creation failed (500).
- **Files made by Excel, Word or PowerPoint themselves, or by OneDrive:** none in this drive. Those fixtures are
  hand-written to the standard.
- **HEIC photos (corrected 13 Dec 2026):** the development container lacked the HEVC decoder, and this line said so as if it held for the service. The sync VM's tools tarball has it (libheif 1.12 with libde265), and an iPhone-format HEIC is OCRed there [measured: `results/filetypes.md`]. A HEIC that cannot be decoded still gets a reason, not text.
- **The accuracy audit (B8)** ran once, for docx, pptx, xlsx, pdf and image: 21 fixtures and a seeded corpus
  sample of 5 docx, 5 xlsx, 9 pdf and 1 jpg, against page images (`tools/audit_bundle.py`). 40 of 41 bundles were
  ok. The one finding was real: built-in number format 47 showed 1.5 s as `0001.5`, where Excel shows `00:01.5`.
  It is fixed in `_numfmt@3`. OCR misreads in one pass were always covered by another pass. The plain-text
  handlers (csv, eml, html, markdown, plaintext, rtf, svg) were not audited, and the sample was 5 per format, not
  the planned 20.
- **Very large Sheets (B5)** and **a rate-limit burst (B6)** have not run. Retries are now recorded per run
  (`fetch-log.jsonl`), so the next large sync will show whether Drive pushed back.
