# The translation layer: handlers, source adapters, index v2

Design written 11 Dec 2026. Built since: steps 0-2, and steps 4, 5 and the offline part of 7 (section 5, "As
built"). It covers how a file in a cloud drive becomes
searchable text: which code reads which format, where it runs, what the index records, and how to get there
from today's `drive2disk.py` in small steps.

Tags: **[M]** measured (in this container unless a file is named), **[A]** assumption to confirm,
**[D]** decision.

## 0. What the measurements say

Probe: today's `extract_file` over the lab exports (`…/scratchpad/native/lab-exports/files/`), and timings on
the vouchbench corpus, 4 cores, Python 3.13. The Archil VM is 2 vCPU, 4 GiB, Python 3.10.

| Fact | Evidence |
|---|---|
| Doc → docx keeps 9 of 10 feature markers (only the comment is missing); md loses header and footer; pdf keeps alt text only in its structure tree (/Alt), read by pdf@2 | [M] probe |
| Sheet → xlsx keeps all 16 markers; csv loses the second tab, the hidden tab and the comment | [M] probe |
| Slides → pptx: the speaker notes are still missing. `extract_pptx` looks for `<p:ph type="body"`, Google writes `<p:ph idx="1" type="body"/>` | [M] probe, notesSlide3.xml |
| Slides → txt keeps all 5 markers, notes included, but puts each table cell on its own line | [M] probe |
| A text PDF with under 20 characters is sent to OCR: 3 s, labelled `ocr` (`MIN_PAGE_CHARS`) | [M] `clash.pdf`, `twin_*.pdf` |
| `extract_xlsx` takes 420 ms for a 19 KB file: regex over 993 empty styled rows per tab. `expat` parses the same sheet in 1.0 ms | [M] cProfile: 373 of 380 ms in `re.findall` |
| docx and pptx extraction: 0.4 to 1.3 ms a file. Read plus md5 of a small file: 0.1 ms | [M] |
| `pdftotext`: 8.4 ms a file (process start included). Tesseract: 217 ms for one pass over a 31 KB scan | [M] |
| Sheet comments come with Excel's "Your version of Excel allows you to read this threaded comment…" boilerplate; a hidden column is not marked hidden | [M] `Sheet_features.xlsx.txt` |
| `files.export` refuses over 10 MB (`exportSizeLimitExceeded`); for a Sheet the `docs.google.com` export link returned 13.4 MB | `results/d-review.md` row "Export over 10 MB" |
| A Doc with 4 large pictures (17 MB upload): `files.export` 403 `exportSizeLimitExceeded` for docx and pdf; md worked (5.3 MB, nearly all base64 pictures); txt worked (51 B) | coordinator's measurement, 11 Dec |
| The Worker ships code as base64 in the command text. Today that is about 84 KB of the 100 KiB limit | [M] file sizes × 4/3 |

Estimate for the 1,653-file run that took 50 s on the VM: 1,221 × 8.4 ms of `pdftotext` is about 10 s of CPU,
32 OCR files at about 3 s each is about 96 s, over 2 cores about 53 s. Python's own work is under 5%. **[A]**
(an estimate from container timings, not instrumented on the VM).

## 1. Three layers

```
source adapter (per provider)      handlers (provider-neutral)        index (manifest v2 + pack)
 lists items, says what each is,    bytes of one FORMAT in,            one record per provider item:
 names a recipe, fetches bytes      parts of text + losses out         identity, revision, text hash, state
        gdrive / onedrive / localdir     docx xlsx pptx pdf image …         written by one runner per store
```

- A **handler** knows a file format and nothing about Drive. `docx` reads a `.docx`, whether a person
  uploaded it or Google exported it from a Doc.
- A **source adapter** knows a provider. It decides that a Google Doc is read through its docx export, where
  comments come from, and what "changed" means for an item with no checksum.
- The **runner** joins them: plans work, orders it cheap first, writes the index. It is the only writer of
  `manifest.jsonl` and the pack.

## 2. Handler interface

One module per handler under `drive2disk/handlers/`. Standard library only, Python 3.10.

```python
# handlers/xlsx.py
SPEC = HandlerSpec(
    name="xlsx", version=4,
    accepts=Accepts(ext=[".xlsx", ".xlsm"], mime=["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"],
                    sniff=zip_member("xl/workbook.xml")),
    cost="cheap",                      # cheap | process | ocr   (section 3)
    needs=[],                          # external tools, e.g. ["pdftotext"], ["tesseract", "magick"]
    uses=["_ooxml", "_numfmt"],        # shared modules whose version is part of this handler's fingerprint
    captures=["cells_as_displayed", "all_tabs", "hidden_tabs", "comments", "formula_results"],
    losses={"charts_not_read": "text inside charts and drawings is not read",
            "hidden_cols_unmarked": "cells in hidden columns are read but not marked hidden"},
)

def extract(src: Input, ctx: Ctx) -> Result: ...
```

```python
Input:  path | data (bytes), ext, mime, origin ("upload" | "gdrive-export" | "onedrive-convert" | …)
Ctx:    tmpdir, deadline, allow={"cheap","process","ocr"}, run(tool, args), ocr(image) -> text, limits
Result: parts=[Part(kind, label, text, attrs)],      # kind: body header footer footnotes comments tab slide
                                                     #       notes page alt ocr_pass
        method,                                      # plain | office | text_layer | ocr | mixed | none
        losses=["charts_not_read"],                  # codes from SPEC.losses that applied to THIS file
        warnings=["2 number formats fell back to General: [$-409]…"],
        deferred="ocr" | None,                       # more text is available at a cost class not allowed now
        stats={"pages": 3, "ocr_pages": 1})
```

**[D] Handlers return parts, the runner writes the text.** One serializer makes the searchable text
(`Tab: Second (hidden)` then the part's text, parts joined by form feed), so headings look the same across
handlers and a search hit can say "Tab: Second, line 2" or "slide 3, speaker notes". The record keeps
`parts: [[kind, label, first_line]]`.

**Selection**, first match wins:
1. the format the source adapter declares for a rendition (an export's format is known exactly);
2. content sniff (`%PDF`, PNG/JPEG signatures, a zip holding `word/document.xml`): Drive names often have no
   or a wrong extension;
3. extension, then the provider's MIME type;
4. `plaintext` if the bytes decode as UTF-8 with no NUL (today's fallback);
5. otherwise no handler: the record is `unsupported` with the reason, and its name is still searchable.

The registry discovers modules with `pkgutil`, so adding a handler edits no shared file. Two handlers
claiming one extension or sniff fails `test_registry`.

**Versions and targeted re-extraction [D].** `EXTRACT_VERSION` goes. Each record stores the fingerprint of
the handler that made its text, e.g. `xlsx@4+_numfmt@2+_ooxml@1`. On every run the runner selects a handler
for each record and compares fingerprints; a difference makes that record `pending` with `why: "handler"`.
Bumping `xlsx` re-reads spreadsheets only; a new `eml` handler takes over the `.eml` files that `plaintext`
read. These re-reads need no download (bytes are in `corpus/` or `renditions/`), run after all source-driven
work, and the old text stays searchable meanwhile.

**Tests.** No per-handler test code: one generic runner over `drive2disk/fixtures/<handler>/<case>/`.

```
fixtures/xlsx/google-features/
  input.xlsx            synthetic; made by eval/native_fixtures.py and exported by eval/measure_exports.py
  case.json             {"origin": "gdrive-export",
                         "markers": {"second_tab": "SECOND-TAB-MARK", "amount_display": "5,560.69", …},
                         "same_line": [["FORMULA-MARK", "9,876.54"]],
                         "absent":   ["data:image", "Your version of Excel allows"],
                         "lost":     {"chart_text": "CHART-MARK"},        # asserted ABSENT: a known loss
                         "twin": "input-2.xlsx"}                          # second export of the same file
  expected.txt          golden text, first line "# xlsx@4+_numfmt@2+_ooxml@1"
```

Checks, per case: every marker present; `same_line` pairs on one line; `absent` strings absent; `lost`
markers absent (when a fix makes one appear the test fails and the loss is removed from `SPEC.losses`);
the golden matches exactly; two runs give the same text; the `twin` export gives the same text hash
(guards the nondeterministic-export finding). Contract checks, per handler: every `captures` entry has a
marker in some case, every `losses` code has a `lost` marker, and **a golden that changes without a version
bump fails**, which is what keeps targeted re-extraction honest. `tools/matrix.py` prints
handler × feature × origin from the fixtures; that table is the accuracy claim we can make.

The lab exports are the first fixtures. Before committing them, remove account metadata from the files
(`xl/persons/person.xml`, comment authors, `docProps`): the content is synthetic, the author name is not.

**Two accuracy checks outside the hot path [D].**
- *Cross-rendition check, no LLM.* Google renders the same file in other formats. Compare our text with
  Google's own: Sheet first tab against the csv export cell by cell (csv has displayed values, so this tests
  the number-format renderer on real data); Doc and Slides against the txt export as a token multiset. Runs on
  fixtures in tests, and optionally as a sampled audit in production (one extra export per sampled file); a
  mismatch adds a warning to the record and a count to `status`.
- *LLM check, one-off per handler version.* `tools/audit_bundle.py` builds, per fixture or sampled file, a
  bundle: page images (the PDF export, or `pdftoppm` of the original) plus our text. A developer session has
  a model compare them and writes `handlers/AUDITS.jsonl`: `{handler: "xlsx@4…", case, missing: [], garbled:
  [], verdict, date}`. Every finding becomes a marker in a fixture, so the regression loop never needs the
  model again. A version bump with no audit line for the new fingerprint is reported by the test runner
  (warning, not failure). The model is never called from the VM.

## 3. Where handlers run, and how work is split

Handlers run in the Archil exec VM, in Python, inside the runner. The Durable Object schedules and never
parses a file.

**Cost classes** (declared by the handler; the runner may also defer part of a file):

| Class | What | Cost | Concurrency in a VM |
|---|---|---|---|
| `fetch` | native export by ID (source adapter, not a handler) | 250–500 ms each, rate-limited per Google user | 3, with backoff and jitter on `userRateLimitExceeded` |
| `cheap` | plaintext, md, csv, html, svg, docx, pptx, xlsx | about 1 ms a file once xlsx uses `expat` | threads; one core is enough for 2,000 files |
| `process` | PDF text layer (`pdftotext`) | 8 ms a file | threads = cores |
| `ocr` | scanned PDF pages, images | 0.2–1 s per pass per page, 3 passes | processes = cores, one Tesseract thread each |

**Order inside one exec [D], cheap first:**
1. Apply operations that need no bytes: renames, moves, deletes (section 5).
2. `fetch` + `cheap` + `process` for everything pending. A PDF handler called without `ocr` in `ctx.allow`
   returns its text-layer pages and `deferred="ocr"`; the record is searchable now and says which pages
   are still unread.
3. **Checkpoint**: write manifest and pack. For 2,000 files this point should come within about 30 s. [A]
4. `ocr`, smallest files first, checkpoint every 30 s or 50 files, stop at the budget (200 s).
5. Handler-version re-reads, if budget remains.

A killed exec loses at most the work since the last checkpoint. `pending` and `deferred` records carry over
to the next exec as today.

**Across execs and VMs [D]:**
- Extract after every copy round, in its own exec, while the next round copies. The copy writes only
  `corpus/`, the runner only `text/`, `renditions/`, manifest and pack, so the writers stay apart (Spike B).
  First files become searchable after round one (about 2 min) instead of after the whole copy (7 min for
  2,041 files).
- One runner exec per store at a time (the DO already has one job per folder). It is the only writer of the
  manifest and pack.
- OCR backlog larger than one exec (estimate: pages × 3 s ÷ cores): first use a larger VM size for that exec
  [A: selectable from the Worker; `results/h.md` used 8 vCPU], then fan out K OCR-only execs with
  `--shard i/K` on a hash of the item ID. Shard execs never touch the manifest: each appends to
  `work/ocr-<shard>-<exec>.jsonl` and the next runner exec folds those in.
- Native exports are rate-limited per Google user, across folders. The DO holds one account-wide limit:
  at most 2 execs doing `fetch` per account at a time. [A: the number]

**Writes.** Manifest and pack are written to a temp name and renamed, as now. `text/<path>.txt` is written
only for records whose text changed. The pack is keyed by item ID (a rename does not touch it) and split
into shards of about 8 MB (`pack/0000.json`, …; the record says which), so one changed spreadsheet does not
rewrite everything. Until a store passes one shard this is today's single file.

**Shipping the code [D].** A handlers package does not fit the command text (84 of 100 KiB used today).
Build one `drive2disk.pyz` (Python zipapp, standard library only) at Worker build time; the DO puts it on
the disk over S3 as `.tools/drive2disk-<sha12>.pyz` when missing, and the exec command runs it by that
name. Each store keeps a 10-line `drive2disk.py` launcher so agents' commands do not change.

## 4. Source adapters

```python
class SourceAdapter(Protocol):
    provider: str                                        # "gdrive" | "onedrive" | "localdir"
    def describe(self, item: dict) -> Identity           # kind, native_type, link, revision fields, store path
    def recipe(self, ident: Identity) -> Recipe | Unsupported
    def fetch(self, ident: Identity, rendition: Rendition, ctx) -> bytes | Path
    def extras(self, ident: Identity, ctx) -> list[Part] # e.g. Drive comments.list
    def maybe_changed(self, ident: Identity, record: dict) -> bool   # the cheap gate before any fetch

Recipe: renditions=[Rendition(format="docx", via="files.export", mime=…),      # first that works
                    Rendition(format="docx", via="export-link"),               # over 10 MB
                    Rendition(format="txt",  via="files.export")],             # last resort, loses table rows
        extras=["comments"]
```

**Google recipes [D]:**

| Native type | Primary | Fallback | Extras | Why |
|---|---|---|---|---|
| Doc | docx | chain below: docx by export link, then md + txt, then txt | `comments.list` → part `comments` | The only format with tables as rows **and** header, footer, footnotes and alt text. md drops header and footer and inlines pictures as base64; pdf keeps alt text only in the tagged structure tree (read by pdf@2) |
| Sheet | xlsx | xlsx by export link (13.4 MB worked) | none: comments are in the xlsx | All tabs, hidden tabs, comments. csv is the first tab only; it is kept as the audit oracle, never as the source |
| Slides | pptx | txt (has notes, loses table rows) | `comments.list` | Slide boundaries, tables, notes in `ppt/notesSlides`. Needs the handler's notes fix first |
| Drawing | svg | pdf | `comments.list` | Text is real text in svg [A: the lab drawing has no text; untested] |
| Form, Site, Apps Script, My Maps, third-party | none | | | `unsupported`, with name, type, link and reason. Never dropped silently |

A recipe may fetch more than one rendition for one item; the parts are merged into one record.

**Comments as built [M].** No export of a Doc (docx, md, txt, pdf) or of Slides (pptx) has its comments; a Sheet's
xlsx has them. For Docs, Slides and Drawings (`gdrive.COMMENTS_FROM_API`) the runner asks Drive's `comments.list`
right after a successful export, with fields `content`, `deleted`, `resolved` and the replies' `content` and `deleted`
only: authors and dates are never asked for, and the quoted document text is not read, because it is in the body.
Each comment and each reply is one line of a last part, "Comments:"; resolved ones are kept, deleted ones are not.
The lines are stored as `renditions/<id>.comments.txt` (`rendition.comments: {file, lines, fetched_at}`), so a handler
upgrade re-reads them with no call. A refused call, or a fetcher without `comments` (rclone mode, local caches),
costs only the comments: the record is `ok` with the loss `comments_not_read`. Adding a comment moves the file's
`modifiedTime` (section 3 of `results/drivesearch-native.md`), so it is picked up by the ordinary change gate,
at the cost of one export and one `comments.list` call.

**Export failures and the fallback chain [D].** Large Docs are a normal case, not an error path: docx and pdf
carry pictures at full size and hit the 10 MB cap, md carries them as base64 but under the cap in the one case
measured, txt carries none. The adapter owns one ordered chain per native type; each step names what it loses.

| Type | Step | Rendition | Loses, recorded on the record |
|---|---|---|---|
| Doc | 1 | docx, `files.export` | nothing known but comments (extra) |
| | 2 | docx, the file's `exportLinks` URL | same. Worked for the lab's Big doc (15.9 MB docx after `files.export` refused it); refused for one Doc of the native copy [M] |
| | 3 | md **and** txt together: md (pictures stripped by `markdown`) gives body and tables as rows; lines of the txt export not found in the md are added as a part "also in the document" | `doc_structure_partial`: header, footer and alt text come from txt without their place; `export_degraded` |
| | 4 | txt alone | `table_rows_split`: each table cell on its own line |
| Sheet | 1, 2 | xlsx by `files.export`, then by export link | none |
| | 3 | csv | `first_tab_only`, `comments_not_read` |
| Slides | 1, 2 | pptx by `files.export`, then by export link | none |
| | 3 | txt | `table_rows_split`, slide boundaries |

- A step is abandoned only on `exportSizeLimitExceeded` (or a 5xx after retries). A rate limit is retried, never
  a reason to fall back: falling back on a transient error would silently lower quality.
- **Recorded:** `rendition.format` and `via` are the step that worked; `rendition.tried: [{"format": "docx",
  "via": "files.export", "error": "exportSizeLimitExceeded", "at": …}, …]` lists the steps that did not;
  the step's losses go into `content.losses`. The state is `fresh` (the text is current), with
  `rendition.degraded: true` only when the step that worked has losses (a docx read through the export link has
  none). Only when every step fails is the record `failed` with `error.code:
  "export_too_large"`, name and link still searchable.
- **Shown:** on a hit, `Google Doc, read from its md and txt exports (docx export refused: too large); header and
  footer text has no position`. In `status`: `2 Google files read from a fallback export`, listed with the format
  used and the loss, and `export failed for every format` as its own group.
- **Remembered:** size cannot be predicted (a Doc has no `size`), so the record is the memory. While
  `rendition.tried` holds a size failure, the next change starts at the step that last worked, and the better
  steps are tried again only on the reconciliation walk. That saves one refused call (200 quota units [A]) per
  edit of a large Doc.
- **Further fallbacks.** The export link is step 2 because it costs nothing new: the same host and token
  injection rclone already uses. The Docs and Sheets APIs (`documents.get`, `spreadsheets.get` with formatted
  values) have no picture-size problem and accept the read-only Drive scope [A], but they need the APIs enabled
  in the project (gap 20: Docs API is off), two more egress hosts, and a handler for each JSON shape. **Not
  now.** Build them only if step 2 turns out to share the 10 MB cap for Docs; a Doc would then still have
  steps 3 and 4, so nothing is unreadable meanwhile.
- **With rclone's export list** this cannot be done: the list picks the first format a *type* supports, not the
  first that *works* for a file. A Doc too large for the chosen format is an rclone error for that file, there
  is no second format, and any error also turns off deletions for that run (gap 26). Per-file fallback is the
  strongest reason for fetching natives by ID (next paragraph). In the interim step with `docx,xlsx,pptx,svg`,
  rclone uses export links, so large Docs depend on the untested step 2; the accounting must report a native
  item with no file as `failed: export_too_large`, not as "not synced yet".

**rclone and native files [D]: rclone copies real files; we fetch native files by ID.**
`--drive-export-formats` gives one format per type for every file, one rendition per item, no per-file
fallback, no control over the export rate limit, a second full export for every shortcut (gap 13), and
export names it cannot change. So in the end state rclone runs with `--drive-skip-gdocs`, and the Google
adapter exports each native item by ID inside the runner.

**Names of native items on the disk [D].** Native files have no extension, so same-name siblings are
common, and today each collision makes one file unsearchable. Measured on the native copy of the eval corpus
(617 Docs, 149 Sheets): 7 pairs of same-named Docs, 1,646 of 1,653 files on the disk, recall by invoice number
407 of 412 and by total 410 of 412, against 412 of 412 on the plain corpus. All misses are the twin that
lost; none is an extraction failure. In the lab, a real `clash.md` beside a Doc `clash` leaves the Doc
unsearchable. The rules:

| What | Name | Why |
|---|---|---|
| Export bytes | `renditions/<drive-id>.<format>` | Keyed by ID: cannot collide, and a rename or move in Drive touches no bytes |
| Store path (`path` in the record, `text/<path>.txt`, what hits print) | Drive folder path + name + Google's pointer suffix: `.gdoc` `.gsheet` `.gslides` `.gdraw` | Says "this is a Google file, not a file you can open here"; never equals a real file's export-shaped name, so `clash.gdoc` and `clash.md` coexist |
| Same path for two or more records (twins) | The oldest item by `createdTime` (tie: lowest ID) keeps the plain path; each other gets `name~<first 8 of its ID>.gdoc`, e.g. `Osprey inv 10-25~1AbCdEfG.gdoc` | Suffix only on collision, so ordinary paths stay as people know them. The choice depends on Drive's state alone, not on sync order: a rebuilt store gives the same names, and a new twin never renames the existing one |

- The ID is the stable reference; the path follows Drive, as it does for real files. The manifest maps
  path ↔ Drive ID ↔ live link in every record, `show` accepts any of the three, and a hit on a suffixed path
  says `one of 2 Google Docs named "Osprey inv 10-25" in this folder`.
- A suffix is dropped only when the twin goes away (rename, move, delete), which is a rename on the disk with
  no export. If two 8-character prefixes ever match, both use 12.
- **This does force fetching native exports by ID.** rclone writes each export under the Drive name plus the
  format's extension and keeps one of two equal names; there is no flag to rename. Nothing short of our own
  fetch makes the losing twin searchable.
- Until that step ships, the twin that lost gets a record anyway: `state: "failed"`, `error.code:
  "name_clash"`, with its name, ID and link searchable and a line in the search summary (`7 Google files are
  not readable here: same name as a sibling`). Today they are only in `accounting.json`.
- Same-named *real* files (gap 11) keep rclone's behaviour until step 9, when files are fetched by ID and get
  the same rule: `name~<id8>.ext` in `corpus/`.

Until step 7 ships, switch the rclone flag from `md,xlsx,pptx,pdf` to `docx,xlsx,pptx,svg`: one flag,
and Docs stop losing headers and footers and stop carrying base64 pictures.

**Change detection [D].**

| Item | Cheap gate (`maybe_changed`) | Then | Text counts as changed when |
|---|---|---|---|
| Real file (Drive) | `md5Checksum` or `headRevisionId` differs from the record | download, extract | text hash differs |
| Native (Drive) | `modifiedTime` differs. `version` alone moving is not enough: views bump it (gap 18) [A] | export, extract | **text hash differs. Export bytes are never compared** (xlsx, pptx and sometimes docx bytes differ on every export) |
| OneDrive file | `cTag` differs (`eTag` also moves on renames) | download, extract | text hash differs |
| Any | handler fingerprint differs | extract from stored bytes | text hash differs |

When the text hash is unchanged the record keeps its text and `text_changed_at`; only the revision and
`checked_at` move, and the pack is not rewritten.

**OneDrive later.** It has no native types: Office files are real files with hashes, so the adapter is
mostly identity (`driveItem.id`, `webUrl`, `cTag`, `quickXorHash`) and the same docx, xlsx, pptx handlers
apply unchanged. Its `unsupported` list is OneNote notebooks, `.loop` and `.whiteboard`; Graph's
`content?format=pdf` conversion is the adapter's rendition for types we cannot read directly [A]. Comments
on Office files are inside the file. Everything else in this page (records, states, runner, tests) is shared.

## 5. Index and manifest v2

One record per provider item, keyed by `id`, one JSON line each.

```json
{"v": 2, "id": "1TuKMiD…", "path": "Finance/Budget.gsheet", "name": "Budget",
 "source": {"provider": "gdrive", "kind": "native", "native_type": "spreadsheet",
            "mime": "application/vnd.google-apps.spreadsheet",
            "link": "https://docs.google.com/spreadsheets/d/1TuKMiD…/edit",
            "parents": ["1AbC…"], "shortcut_to": null, "created": "2026-12-11T09:02:11Z",
            "rev": {"modified": "2026-12-11T10:42:01.123Z", "version": "57", "head_revision": null,
                    "md5": null, "size": null}},
 "rendition": {"format": "xlsx", "via": "files.export", "exported_at": "2026-12-11T10:42:30Z",
               "file": "renditions/1TuKMiD….xlsx", "bytes": 19102, "extras": []},
 "content": {"handler": "xlsx@4+_numfmt@2+_ooxml@1", "method": "office",
             "text_sha": "sha256:9f2c…", "chars": 635, "text_changed_at": "2026-12-11T10:42:31Z",
             "parts": [["tab", "Ledger", 1], ["tab", "Second", 16], ["tab", "Hidden (hidden)", 19], ["comments", "", 22]],
             "losses": ["charts_not_read", "hidden_cols_unmarked"], "warnings": [], "pack": 0},
 "state": "fresh", "pending": null, "error": null, "checked_at": "2026-12-11T10:43:00Z"}
```

- A real file has `kind: "file"`, `rev.md5`, `rev.size`, `rev.head_revision`, `rendition: {"format": "pdf",
  "via": "download", "file": "corpus/<path>"}` and a `local: {size, mtime_ns}` pair so an unchanged file is
  skipped without hashing.
- `kind` is `file`, `native` or `shortcut` (`shortcut_to` holds the target ID). A file on the disk that no
  Drive item explains gets `id: "local:<path>"`.

**States [D]:**

| `state` | Meaning | Searchable text |
|---|---|---|
| `fresh` | text is from the revision in `source.rev`, by the current handler; `deferred` may list unread OCR pages | yes |
| `pending` | work is waiting: `pending: {why, since, old_path?}`, `why` ∈ `new changed renamed moved deleted handler ocr retry` | the previous text if there is one, flagged as behind |
| `failed` | tried and failed: `error: {code, message, attempts, next_try}`, e.g. `export_too_large`, `rate_limited`, `tool_timeout` | the previous text if there is one |
| `unsupported` | no export or no handler: `error.code` such as `no_export` (Form, Site), `no_handler`, `too_big` | name, type and link only |

**Staleness from the change feed, without a second writer [D].** The DO must not write the manifest (the
runner does; Spike B). Instead:
- each tick the DO asks the feed for more fields: `changes(fileId, removed, time, file(name, parents,
  mimeType, trashed, modifiedTime, version, md5Checksum, headRevisionId))`, and for each store writes the
  relevant ones over S3 to `changes.json`: `{seq, written_at, changes: [...]}`. It is a small file next to
  `service.json`, replaced whole, written only by the DO;
- `search` and `status` read the manifest plus `changes.json` and work out what is behind: an ID not in
  the manifest is *new*; a different name or parent is *renamed* or *moved*; `removed` or `trashed` is
  *deleted*; a moved `md5` or `modifiedTime` is *changed*; none of these is feed noise (gap 18) and is ignored;
- the next runner exec applies the file: renames, moves and deletes on the disk with no download (the record's
  `path`, the `text/` file and, for real files, the `corpus/` file; the pack is keyed by ID and is untouched),
  marks the rest `pending` and fetches them. It then writes `applied_seq` to `state.json`, and the DO drops
  entries up to it;
- fetching changed real files by ID (curl with Range, as in gap 43) instead of an rclone walk slots into the
  same `fetch` step later. A full walk (inventory plus `rclone sync`) stays as reconciliation: every 6 hours,
  after any error, and whenever the feed token is lost. It repairs anything the feed missed. [A: the period]

**What a search hit and status show [D].**

```
[exact] Finance/Budget.gsheet    Google Sheet, read from its xlsx export of 2026-12-11 10:42Z
    live document: https://docs.google.com/spreadsheets/d/1TuKMiD…/edit    id=1TuKMiD…
    BEHIND DRIVE: edited 10:47Z, not re-read yet; this text is from 10:42Z
    Tab: Second, line 2: SECOND-TAB-MARK	77,777.77
```

- Every hit on a native item says it is an export, in which format, when, and links the live document. The
  JSON form carries `source`, `rendition`, `state`, `behind`. `show` prints "the Drive document is the
  evidence; this is a rendering" and the record's losses in words.
- A hit on a real file shows its `corpus/` path and Drive link as now, plus `BEHIND DRIVE` when it applies.
- The summary line adds: `3 behind Drive (2 changed, 1 renamed; oldest 4 min)`, and names items that are new
  in Drive and not readable yet, since a search cannot hit them.
- `status` adds counts by state and reason, the `unsupported` list with reasons (this absorbs today's
  `accounting.json` skips), failures with the next retry, and losses grouped by handler: `41 Google Docs:
  comments not read`. Names of `unsupported` items match searches by name.

**As built (steps 4, 5, offline part of 7) [M].** `core/store.py` (records, upgrade, pack), `sources/gdrive.py`
(planning, recipes, fetchers), `core/index.py` (the pass `extract` runs). Differences from the sketch above, decided
while building:
- `state` is `ok` (the sketch's `fresh`), `pending`, `unsupported` or `failed`; `pending` and `error` as above. A
  record with no text writes no `text/` file. `kind` is `native`, `file`, `shortcut`, or `local` (no Drive item).
- Flat `text` (method, `none` or `pending`), `drive_id` and `modified` stay on every record, derived from the
  blocks, so `extract.sh` and the eval scripts read v2 unchanged. The pack is `{"v": 2, "files": {id: text}}`.
- Upgrade: records are v1 unless they have `source`. `v: 2` without a fingerprint gets `content.handler:
  "legacy@v2"`, which the runner resolves to the selected handler with every component at version 1; any other
  `v` is `pending` (`why: handler`) with its text kept. On the 1,653-file plain store: `1653 files: 0 extracted`
  in 0.6 s (records with fingerprints) and 1.1 s (fingerprints stripped); text hashes identical to the baseline.
- Handler re-selection (a sniff per file) runs only when the set of handler fingerprints differs from the last
  run's (`state.json: handler_set`); otherwise the recorded handler's fingerprint is compared, with no I/O.
- Shortcuts: a shortcut is its own record keyed by the shortcut's ID. Target in the store: an alias record (no
  bytes, no text; its path in the target's `aliases`, printed under the target's hits). Target outside: the
  shortcut record exports the target by the target's ID. Dangling: `unsupported`.
- Two modes for Google files: `--natives rclone` (default, today's sync: the export rclone wrote is the
  rendition; store paths are `.gdoc` all the same; a losing twin is `failed: name_clash`; bytes no item can be
  matched to stay searchable as a `local:` record) and `--natives cache:<dir>` (exports by ID through
  `LocalCacheFetcher`). The VM fetcher is described in `gdrive.DriveApiFetcher`, not built.
- Doc step 3 reads md and txt and appends txt lines the md lacks under "Also in the document (from the txt
  export; position unknown)". A fetcher error `unavailable` (format not in this cache) also moves down the chain.
- Unchanged `modifiedTime` fetches nothing; a re-export with the same text hash rewrites neither the text file
  nor the pack; `rev`, `rendition.fetched_at` and `checked_at` move (the rev must, or the next run fetches again).
- Hits: `[exact] Finance/Q1.gsheet  [Google Sheet, exported as xlsx, id 1AbCdEfGhI..., <live link>]`; items with no
  text match by name as `[name]`. `status` lists unsupported items with reasons, name clashes, fallback exports
  with the formats refused and what is lost, download-disabled items, and known losses by type.
- Native copy of the eval corpus, offline (`eval/native_v2_proof.py`, cached exports): 1,653 records; recall by
  ID 405 of 412 by number and by total with only cached exports, 412 of 412 with stand-ins for 7 exports the
  cache lacks (the cache was keyed by name, so each twin pair has one export). Lab (`eval/lab_v2_proof.py`):
  both twins, `clash.gdoc` and `clash.md` searchable; Big doc read from md+txt; Form, Site, Apps Script and the
  third-party file listed with reasons; a second Sheet and Doc export (other bytes) leaves the text untouched.

## 6. Language

**[D] Stay with Python, standard library only. No Go or Rust now.**

- Time goes to external tools: Tesseract (most of the 50 s), `pdftotext` (about 10 s of CPU per 1,221
  files), and the network (5 files a second from Drive during copy; 250–500 ms per export). A rewrite of
  the orchestration saves under 5% of extraction and nothing of the copy.
- The one slow part that is ours is algorithmic: regex XML parsing in `extract_xlsx` (420 ms for 19 KB;
  `expat` from the standard library does that sheet in 1 ms). A large sheet would run for minutes and hit the
  120 s tool timeout. Fix: `_ooxml.py` on `xml.parsers.expat` / `iterparse`, shared by docx, xlsx and pptx.
- Python costs nothing to ship (it is in the VM image) and lets one agent own one small module per format.
  A static binary would add a cross-build, a second tarball, and a harder review for each handler.
- Cheaper wins to take first, all in Python: Tesseract takes a list file of images, so one process per
  worker per pass avoids loading the model per page [A: to measure]; OCR pass 1 (88% of degraded invoice
  numbers alone) can be checkpointed before passes 2 and 3 (96% together); the short-PDF rule should ask
  `pdffonts` whether the page has text instead of counting characters.

Revisit only if a measurement says so. Add per-phase timings to the extract event and read them on the VM:

| Measure | Rewrite or change if |
|---|---|
| `cheap` phase: interpreter CPU against wall time, 2,000 files, on the 2-vCPU VM | Python is over 25% of the exec and the phase is over 30 s |
| A 10 MB xlsx and a 10 MB docx through the `expat` readers | over 10 s each |
| Tesseract per page: one process per page against list-file batches | batches save under 20%: OCR stays as it is and only more cores help |
| Manifest plus pack write at 2,000 and 20,000 records on the Archil disk | over 5 s: move to shards plus an append-only journal |
| `search` over a 50 MB pack from a read-only exec | over 1 s: then a prebuilt index (SQLite FTS file, or ripgrep over `text/`), still not a rewrite of handlers |

## 7. Migration, in small steps

Each step ships alone and keeps `search`, `status` and the eval working.

| # | Step | Proof |
|---|---|---|
| 0 | Commit today's extractor work. Record the text hash of every file of the eval corpus and the lab exports as the baseline | baseline file committed |
| 1 | Fixtures and the generic test runner against today's `extract_file`, no refactor. Known failures (pptx notes, short PDF sent to OCR, Excel comment boilerplate) are cases marked expected-fail with the reason | tests run; 3 expected failures |
| 2 | Move extractors into `handlers/*.py` behind the registry; `extract_file` becomes select-then-extract. Ship as `drive2disk.pyz` | baseline hashes identical |
| 3 | Per-handler fixes, in parallel (below). Each bumps its own version | fixtures green; only that handler's files re-read |
| 4 ✔ | Manifest v2 written; v1 read. A v1 record with `v: 2` counts as made by `<handler>@1`, so nothing is re-read on upgrade. Adds `id` key, identity block, `text_sha`, `state` | upgrade run extracts 0 files |
| 5 ✔ | Search and status show identity, parts, losses. `AGENT.md` updated | lab folder output reviewed |
| 6 | Runner phases: cheap first, OCR deferred, checkpoints, per-phase timings; extract after each copy round | time to first searchable file, timed |
| 7 (offline ✔) | Google adapter: natives by ID, recipes and fallback chains, `.gdoc` paths with the twin rule, comments, text-hash change detection; rclone `--drive-skip-gdocs`; `inventory.py` also asks for `version`, `headRevisionId`, `webViewLink`. Needs only step 4, and it is the step that restores recall: do it straight after 4 | native eval corpus: 1,653 records, recall 412 of 412; lab twins and clash searchable; the large Doc reads by a fallback; an unchanged Sheet re-exported gives no text change |
| 8 | `changes.json` from the DO; behind-Drive in search and status; renames, moves, deletes with no download | rename shows as behind within one tick, applied with 0 bytes fetched |
| 9 | Changed real files fetched by ID; full walk only as reconciliation | edit-to-searchable time against today's 26–56 s |
| 10 | OneDrive adapter | same fixtures, new source |

**File layout and ownership, so agents do not collide.**

```
drive2disk/
  drive2disk.py          CLI only                                   core agent
  core/types.py           HandlerSpec, Input, Ctx, Result, Part      core agent; frozen after step 2
  core/store.py           manifest v2, pack, atomic writes           index agent
  core/runner.py          planning, phases, budget, checkpoints      runner agent
  core/search.py, present.py                                         search agent
  handlers/__init__.py    registry: discovery, select, fingerprint   core agent
  handlers/_ooxml.py, _numfmt.py, _ocr.py   shared, versioned        one owner each (docx / xlsx / pdf agent)
  handlers/docx.py xlsx.py pptx.py pdf.py image.py plaintext.py markdown.py html.py csv.py svg.py eml.py
  sources/gdrive.py onedrive.py localdir.py                          one agent per provider
  fixtures/<handler>/<case>/                                         the handler's agent
  tests/test_handlers.py test_registry.py test_store.py test_runner.py
  tools/build_pyz.py matrix.py audit_bundle.py new_fixture.py
```

Rules: a handler agent edits only `handlers/<name>.py` and `fixtures/<name>/`. Loss codes live in the
handler's own `SPEC`, the registry discovers modules, and the test runner discovers fixtures, so no shared
list is edited. A change to `core/types.py` or a shared `_*.py` goes through its one owner and bumps that
module's version. Steps 0–2 are serial (one agent). After step 2 these run in parallel: docx, xlsx (with
`_numfmt`), pptx, pdf plus image (with `_ocr`), the plain formats, the index (step 4), the runner (step 6),
and the Google adapter (step 7, which needs step 4's record shape, already fixed in this page).

## 8. Open questions

1. Does adding or resolving a comment move a Doc's `modifiedTime`, or appear in the change feed at all? If
   not, comments go stale until the reconciliation walk. Untested.
2. Does `version` or `modifiedTime` move on a view or an export (gap 18 saw a Doc reported with no edit)? The
   native gate in section 4 assumes `modifiedTime` does not.
3. Suggestions in Docs: which export formats include them, and as what (accepted text, or both versions)?
4. Whether a Doc's `exportLinks` URL has the same 10 MB cap as `files.export` (only a Sheet was tried); how
   Sheets and Slides behave near the cap; whether md always stays under it for picture-heavy Docs.
5. The real export rate limit (requests per user per minute) and so the right fetch concurrency and how long
   2,000 native files take on a first sync.
6. Whether exec size can be chosen per call from the Worker, and its price, for OCR-heavy first syncs.
7. Should hidden tabs and hidden columns be searchable by default? Today they are, marked as hidden where
   known. A person who hid a tab may not expect an agent to quote it.
8. The sampled production audit sends file content to a model. Fine on synthetic data; on real folders it
   needs the owner's consent and a place to keep verdicts. The cross-rendition check has no such issue.
9. Keeping `renditions/` roughly doubles disk use for native files. Kept here for re-reads without export;
   drop it if export quota turns out not to matter.
10. Drawings: does the svg export carry text as text? The lab drawing is empty.
