# File types: proven end to end on the deployed service

The brief (`demo/storyboard/APP-BRIEF.md` on the storyboard branch) asked for proof of every file type the video shows as searchable. The proof had to run on the deployed service: a file in a synced Drive folder is extracted by the sync and then found by `drivesearch search` on a mounted machine. It also asked about transcripts, the mounted layout, search by fields, a recording recipe and where the reader runs. This page answers each item with its evidence. Run on 13 Dec 2026. All data is synthetic, made by the generator or by hand.

## Method

`app/worker/test/e2e/filetypes.py` in two steps:

- `make OUT_DIR` writes ten synthetic files. Each carries a random marker (for example `DXF-45607`) placed where only a working reader finds it. In the HEIC it is in the picture, so it can only be read by OCR. In the MSG it is in the UTF-16 property streams. In the DXF it is an attribute of the title block.
- The files were uploaded to a new folder in the test Drive account through the Google Drive connector. The Doc, Sheet and Slides were converted to Google formats; the rest were kept as uploaded.
- `run OUT_DIR FOLDER_ID` runs against the deployed Worker `archil-spike-d`:
  1. adds the folder through the admin API and waits until it is ready;
  2. creates a reader token for it;
  3. starts a fresh `ubuntu:24.04` Archil sandbox and runs the admin page's one command as root (the machine's own key; the token is not stored);
  4. runs `drivesearch status`, lists the folder, and runs `drivesearch search <marker>` for each type;
  5. then revokes the token, deletes the machine and removes the folder.

## Results

Four runs, all passing every row below. Two are kept as evidence:

- **Run 1**, Worker build 6e5c57d with store code from e9b45ab: `results/raw/filetypes-20261213/e2e-run1-6e5c57d/`. It found the two status bugs below.
- **Run 4**, build afd01cd throughout (Worker, Durable Object and store code): `results/raw/filetypes-20261213/e2e-run4-afd01cd/`. It confirms the fixes.

In both runs the folder was ready about 16 s after it was added. Run 1's store record shows Drive listed 08:23:59, files copied 08:24:06, text extracted 08:24:10.

| Type | Read by | Found by | Hit line (from the evidence) | Verdict |
|---|---|---|---|---|
| HEIC photo (HEVC, iPhone format) | image handler: ImageMagick with libheif and libde265, then Tesseract | `drivesearch search 'HEIC 31163'` | `text=ocr` `2: Site photo HEIC 31163` | proven |
| Google Doc | exported as DOCX by Drive ID | `search 'DOC-66990'` | `text=office` `3: DOC-66990 fire doors D-01 to D-06 change to EI60.` | proven |
| Google Sheet | exported as XLSX | `search 'SHEET-69291'` | `text=office` | proven |
| Google Slides | exported as PPTX | `search 'SLIDES-62069'` | `text=office` | proven |
| EML e-mail | eml handler | `search 'EML-17434'` | `text=plain` | proven |
| Outlook MSG | msg handler (new, 08169de) | `search 'MSG-48491'` | `6 (header): Approved. MSG-48491` | proven |
| IFC model | ifc handler (new, 6e70e21) | `search 'IFC-31630'` | `13 (Objects): Project: Riverside Library IFC-31630 - Riverside Branch Library, phase 2` | proven |
| DXF drawing | dxf handler (new, 6e70e21) | `search 'DXF-45607'` | `7 (Text on the drawing): DRAWING_NO (Drawing number): DXF-45607` | proven |
| WebVTT transcript beside a recording | subtitles handler (new, 1ddcd0a) | `search 'VTT-19485'` | `transcript of: site-call.m4a` `2: [0:04] Noor: I will send the model on Friday. VTT-19485` | proven |
| E-mail by sender and month | header lines of the eml text | `search --type eml --regex '^From: .*maya@harbour-trust' '^Date: .* Mar 2026'` | `2: From: Maya Lindqvist <maya@harbour-trust.example>` `4: Date: Mon, 09 Mar 2026 10:15:00 +0000` | proven |
| The recording itself (m4a) | no handler | (searchable by name only) | listed under NO TEXT | not transcribed, by decision (below) |

Each search took 0.1–0.4 s on the machine. The IFC, DXF and MSG hits come from the new handlers, not the raw-text fallback: the hit lines carry the handlers' part labels (`Objects`, `Text on the drawing`, `header`), and the MSG marker is stored as UTF-16, which the plain-text fallback cannot match.

**DWG is not covered.** DWG is a closed binary format. There is no reader we could ship by 14 Dec that we would trust. DXF, which AutoCAD and every CAD tool export, is what the video should show [reasoned].

## Found by the run, fixed

- **The machine's `status` cut off every list.** It said "1 skipped: not readable here (listed below)" and listed nothing: the reader printed only the first 12 lines of each folder's status. It now prints the whole summary with up to 5 files per list, then the command for the full report (44b8cfb).
- **A Drive file no handler reads was listed under "UNSUPPORTED Google items".** That list now holds only Google-native types (44b8cfb).
- **Deploying with `wrangler deploy` directly ships a stale `drivesearch.pyz`.** The Worker bundles `drivesearch/dist/drivesearch.pyz`, which only `npm run deploy` (or `npm run build`) rebuilds. Run 1's store code was therefore from build e9b45ab. That build already had the IFC, DXF, MSG and subtitle handlers, so the table stands. Deploy with `npm run deploy`.
- **A deploy can leave the Durable Object on the old code.** Two deploys made while runs were in flight reached the Worker's front end but not the one Durable Object that runs syncs and extraction. The admin ledger's `build` still said 6e5c57d eight minutes later, while the deployed version's `DS_BUILD` was afd01cd. The machines got the new reader (served by the front end) but the old sync code, so run 3 still showed the old Google-items list. A deploy made while nothing was running reached it at once. After a deploy, check that `GET /admin/api/ledger` reports the new `build` before running a proof [measured: run 3 against run 4].

## HEIC

The service could already read HEIC. Only the development container lacked the HEVC decoder. An earlier note said HEIC failed, as if that held for the service. In an exec VM (the sync's image, Ubuntu 22.04) the tools tarball has libheif 1.12 with libde265 and dav1d, and the fixture photo decodes and OCRs to "Receipt PHOTO-MARK 2207 / TOTAL DUE 4,321.00" [measured: `results/raw/filetypes-20261213/heic-sync-vm.log`]. The end-to-end run above confirms it on a real Drive upload. On Ubuntu 24.04 the decoder is the separate package `libheif-plugin-libde265`. A HEIC that cannot be decoded is reported with the loss `undecodable_image` (fixture `image/heic-truncated`), not returned empty.

## IFC, DXF, MSG: how they were checked before the run

- **IFC** (`handlers/ifc.py`): a STEP parser. It reads the header (author, organisation, application, schema), every object with a GUID ("Door: D-01 - Single swing - Fire door"), and property sets ("Door D-01 / Pset_DoorCommon / FireRating: EI60"). Geometry is not read (loss `geometry_not_read`). It was checked on the fixture and on a model written by IfcOpenShell 0.9 [measured, scratch run, not committed].
- **DXF** (`handlers/dxf.py`): header fields, title-block attributes ("TAG (prompt): value"), TEXT, MTEXT with formatting stripped, dimensions, multileaders, tables, layers and block names, and the code page for files before AC1021. Geometry and binary DXF are losses. It was checked on files written by ezdxf 1.4.5 [measured, scratch run].
- **MSG** (`handlers/msg.py`, `handlers/_cfb.py`): a minimal compound-file reader. It reads headers, the body (HTML converted to text when there is no plain body), text attachments and embedded messages, with `rtf_only_body` and `attachments_not_read` as losses. The fixture generator's files read back identically in two independent readers, olefile and extract-msg. A fuzz of 6,000 corrupted files raised no uncaught error [measured, scratch run].

## Transcripts and speech to text

- **Transcript files are indexed (proven above).** VTT, SRT and SBV files are read one line per cue, as `[m:ss] Speaker: words`. A hit in `talk.vtt`, `talk.en.vtt` or `talk.mp4.vtt` names the recording beside it (`transcript of: …`). People can store transcripts from any tool (a meeting app, a video service, a local speech-to-text run) beside the recording, and they become searchable. Nothing is claimed about how Drive's own search uses transcripts.
- **Automatic transcription during sync was built, proven on the sync VM, then taken out at the owner's request** (89279c7, removed in c8e89c4). faster-whisper base.en (int8, English), on a fresh Archil exec VM (2 vCPU, 4 GiB, the sync's image):
  - building its 526 MB tools tarball took 18 s, and unpacking it 1.4 s;
  - the 12 s fixture took 1.4 s including model load;
  - 5.4 minutes of audio took 7.4 s, 1.37 s per audio minute [measured: `results/raw/filetypes-20261213/stt-vm/`].
- **What it showed the index must handle.**
  - Whisper's temperature fallback made repetitive audio 7–9 times slower (8.76 s per minute, `stt-vm/transcribe.log`). Greedy decoding, once per window, fixed that.
  - Words are misheard: "quayside" came back as "key side".
  - A long recording needs a cap per extraction step.
  - A machine without the tool must show the file as waiting, not as read.
- **Earlier timing** on a sync-sized sandbox, 52 s of synthetic speech: tiny.en 0.7, base.en 1.3, small.en 3.9 s per audio minute, each finding 8 of 9 phrases [measured: `transcribe-bench.log`].

## What an agent sees for files that are not indexed

`drivesearch status` (on a machine, for each folder) prints one summary line, then a list for each case:

```
NEEDS REINDEXING: 1 (1 waiting for a tool on the extracting machine); listed below

WAITING FOR A TOOL (re-read by every extraction until the tool is there): 1
  Scans/invoice.jpg   (Tesseract is not installed on this machine: the image is not read by OCR yet)
```

- **What the summary counts:** "N not extracted yet", "N behind Drive (older text shown)" and "N waiting for a tool on the extracting machine". Each has its own list: NOT YET EXTRACTED, BEHIND and WAITING FOR A TOOL.
- **What has no text:** files no handler reads, or whose read failed, are listed under NO TEXT with the reason.
- **When absence is not established:** while files are still unextracted, `search` and `status` print `ABSENCE NOT ESTABLISHED` and exit 3.

That sample is from the test `test_file_waiting_for_a_tool_is_reindexed_and_says_so`, which runs it locally (a77df16, c8e89c4). On the deployed service (run 4) the test folder had nothing waiting or unextracted, so the summary line did not print. The machine showed the lists it had: the HEIC under "read by OCR" and the recording under NO TEXT, then the command for the full report (`e2e-run4-afd01cd/status.txt`). The NEEDS REINDEXING line on a deployed store is [untested].

**Not built:** a progress figure ("40 of 120, about N minutes left") and an admin view of the same list. The owner asked for both later, for slow work such as transcription.

## Brief items 3–6 (from the code; file:line in the session notes)

- **3. The mounted folder.**
  - `~/drive/<Folder>` is a link to a read-only mount of the folder's store. It holds `corpus/` (the Drive tree with original names), `text/<path>.txt`, `renditions/<DriveID>.<fmt>` (Google exports), `manifest.jsonl`, `status`-related JSON, `AGENT.md` and `drivesearch.py`.
  - Google Docs, Sheets and Slides are not in `corpus/`: their text is `text/<path>.gdoc.txt` and so on.
  - Putting the Drive tree at the top of `~/drive/<Folder>` would take about half a day, including a journey rerun [reasoned].
- **4. Search by fields.**
  - Works today with header lines and regex (the sender-plus-month query above, proven).
  - Named fields (`--field from=…`, `--field date=2026-03`) would read `content.stats`, which handlers already write. About half a day per type [reasoned].
- **5. Recording recipe for a Claude Code cloud session** [untested as written]:
  1. Save the reader token as the environment's network secret for the service host, with header `x-drivesearch-token`.
  2. Run the admin page's command with `DRIVESEARCH_TOKEN=placeholder`; the proxy puts the real token in. Nothing secret goes in chat or a setup script.
  3. Run `drivesearch status`, then search.
  - Mounting `~/drive` in a cloud container worked on 11 Dec, with the token from a file [measured: `results/access.md` R2/R4/R5]. The network-secret variant has not been run.
  - Warning from today: a saved network secret overrides any value the agent sends. A stale one blocked the admin API from every session in this environment until the owner removed it.
- **6. Where the reader runs.**
  - Any Linux machine or container with root (or sudo) and `/dev/fuse`, including Claude cloud containers (over rclone, because outbound TCP 8100 is refused there).
  - Not macOS, not Windows.
  - Widening estimates [reasoned]: non-root 1–2 days, macOS 2–4 days, Windows close to a rewrite. None of these fits before 14 Dec.

## Untested

- The NEEDS REINDEXING line on a deployed store: the test folder had nothing waiting or unextracted.
- HEIC from a real iPhone (the fixture is iPhone format, made by a converter), and AVIF on the sync VM.
- Large or real CAD and BIM files. The IFC and DXF fixtures are small synthetic files.
- MSG files written by Outlook itself: only generator files were tested, though two independent readers agree on them.
- Real recordings of meetings with noise, accents or crosstalk, for the transcription numbers.
- The cloud-session recording recipe as written (item 5).
