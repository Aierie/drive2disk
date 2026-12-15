# Using this document store

This directory is a copy of a Google Drive folder, kept in sync by a service and prepared for searching.
Run the `python3 drive2disk.py` commands below from this directory. On a machine connected with drive2disk, where this
folder appears under `~/drive`, `drive2disk search <words>` searches every folder at once (same options) and
`drive2disk skill` prints a short guide for agents.

**Start with `python3 drive2disk.py status`.** It says which Drive folder this is, when it was last synced
and extracted, how many files there are, which were read by OCR, which have no text, which are not extracted
yet, and every Drive item that cannot be read here with the reason: Google Forms, Sites, Apps Script and
third-party app files (Drive offers no export), same-named items, and Google files read from a fallback export
(with what that export loses, e.g. "only the first tab").

Do not write anything inside this directory. The sync owns it: files you add or change are deleted or
overwritten on the next sync. Keep notes elsewhere.

- `corpus/` holds the original files. They are the evidence; cite them by their path under `corpus/`.
- `text/` holds the extracted text of every original, at the same path plus `.txt` (so `corpus/a/b.pdf` is `text/a/b.pdf.txt`, and `corpus/a/c.txt` is `text/a/c.txt.txt`).
- Google Docs, Sheets, Slides and Drawings are not files: their path ends in `.gdoc`, `.gsheet`, `.gslides` or `.gdraw`
  (`Finance/Q1.gsheet`), their text is a rendering of an export (`renditions/<Drive ID>.<format>` holds the export),
  and the live document is the evidence: every hit on one prints its type, the export format, its Drive ID and its
  link. Two Google files with the same name in one folder are `name.gdoc` (the older) and `name~<first 8 characters
  of its ID>.gdoc`.
- `drive.json` lists every item in the Drive folder; `accounting.json` lists the ones with no file here, and why.
- `service.json` is the sync service's latest check of this folder. `status` and the first line of a `search` print
  it as "in sync with Drive as of <time>" (`search --json` prints matches only): every change made in Drive before that time is here. A WARNING (the last sync
  failed, a sync is running, auto-sync is off, or no check for a while) means recent Drive changes may be missing:
  say so when it matters.
- `../INDEX.md` (and `../INDEX.json`) lists every Drive folder synced onto this disk, each with its store and freshness.
- `manifest.jsonl` has one line per Drive item: `id`, `path`, `source` (type, live link, revision), `rendition` (which
  export or file the text came from), `content` (handler, text hash, known losses), `state` (`ok`, `pending`,
  `unsupported`, `failed` with `error.message` saying why), and `text`, which says how its text was obtained
  (`plain`, `text_layer`, `office`, `ocr`, `mixed` or `none`).

## Search

```
python3 drive2disk.py search INV-772493
python3 drive2disk.py search 7483.59 Pemberton            # every term must be in the same file
python3 drive2disk.py search --any 772493 PO-69192         # any term
python3 drive2disk.py search Northgate --after 2026-10-01 --before 2026-12-01 --type pdf,jpg
python3 drive2disk.py ls --path 'Finance/*' --name statement
python3 drive2disk.py show 'Finance/Banking/Statements/Operating 4417/Statement March 2026.pdf'
```

Each result is labelled with how well it matched:

- `exact`: the term as written, ignoring case. An amount matches with or without thousands commas.
- `loose`: the same letters and digits with punctuation and spacing ignored, so `INV-772493` finds `INV 772493`.
- `approx`: one character off, in a file read by OCR. Treat it as a lead and confirm against the original.
- `name`: an item with no text here (a Form, a Site, a name clash) whose name contains the terms; the line under
  it says why it has no text. Open its link.

`show` takes a path, a Drive ID or a live link, and prints what the text does not contain (`not in this text: ...`).

`--after` and `--before` filter on the file's modified date, not on any date written in the document. Results stop at 20 files unless you raise `--limit`.

The first line of every search says how many files were searched, how many of those were read by OCR, and how many have no text at all.

## What the text can and cannot tell you

- Text from `plain`, `text_layer` and `office` files is what the file says.
- Text from `ocr` and `mixed` files was read from an image and can contain wrong characters. Each OCR pass is kept under its own `[ocr pass ...]` heading, so the same line appears more than once with small differences. When a number matters, open the original in `corpus/` and read it yourself.
- Audio and video files are not transcribed. A `.vtt`, `.srt` or `.sbv` file beside a recording is its transcript: each line starts with `[m:ss]`, where in the recording it is said, and a hit in it names the recording.
- No match is not proof that a document is absent. Before concluding that, list the files search could have misread and look at the candidates:
  `python3 drive2disk.py ls --method ocr,mixed,none` (narrow it with `--after`, `--before` or `--path`).
- **`INDEXING`** in `status` (and under `search` while an update runs) says how far indexing has got: "up to date: I of F files indexed", or, while the sync service runs an update, its phase, how many files are read so far, how many are to go and about how long is left. Until the update is published, search on a reader's machine uses the text of the last finished sync. `status --json` gives the counts to a program.
- **`NEEDS REINDEXING`** in `status` lists the files the next extraction will read again, and why: not extracted yet, behind Drive (the text shown is from an older revision), or waiting for a tool on the extracting machine (for example Tesseract for an image, retried on every extraction). Search cannot see what those files say now. Say so when it matters to the answer.
- The store is a snapshot. The first line of every search gives the time of the last sync; the service syncs again within about a minute of a change in Drive.
- **`ABSENCE NOT ESTABLISHED` (exit code 3).** While a sync or extraction is running, before the first sync of the
  folder has finished, or while files are waiting to be extracted, the store may hold part of the folder: files
  half-listed, half-copied, moved between two folders, or not yet read. Then `search`, `ls` and `status` print this
  line and exit 3, with or without matches. Do not report that something is not in the folder on such a result, and
  do not report the matches as all there are. Report it as "not found yet, the copy is still syncing" (or "these, and
  possibly more"), or wait and run `status` until it no longer prints the line (exit code 0), then search again. A
  match shown during that time is real, but the file may have changed since.

You can also use `grep -r` or anything else directly on `text/` (`rg` too, where it is installed: a fresh Ubuntu
machine does not have it). Under `~/drive` the folders are links: `find` needs `-L`, or a path ending in `/`. The tool
adds the loose and approximate matching, the filters, and the Drive ID.
