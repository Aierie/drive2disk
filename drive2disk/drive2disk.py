#!/usr/bin/env python3
"""drive2disk: keep a synced copy of a Google Drive folder searchable by an agent.

Layout under the root directory (``--root`` or ``$DRIVE2DISK_ROOT``):

    corpus/          the original files, exactly as synced; never edited here
    text/            extracted text, one ``<path>.txt`` per original
    manifest.jsonl   one line per original: Drive ID, dates, checksum, how its text was obtained
    state.json       remote name and the time of the last sync and extraction

Commands: sync, extract, refresh, search, ls, show, status. Python standard library only;
it shells out to rclone, pdftotext, pdfimages, pdftoppm, tesseract and (optionally) magick.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import store as store_v2  # noqa: E402

EXTRACT_VERSION = 2          # bump to force re-extraction of everything
EXPORT_FORMATS = "docx,xlsx,pptx"


# ---------------------------------------------------------------- small helpers

def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


TOOL_TIMEOUT = 120          # seconds for one external tool call; a file that hits it is recorded with an error


def run(args: list[str], **kw) -> subprocess.CompletedProcess:
    kw.setdefault("timeout", TOOL_TIMEOUT)
    return subprocess.run(args, capture_output=True, **kw)


def have(tool: str) -> bool:
    return shutil.which(tool) is not None


class Store:
    def __init__(self, root: str | os.PathLike):
        self.root = Path(root)
        self.corpus = self.root / "corpus"
        self.text = self.root / "text"
        self.manifest_path = self.root / "manifest.jsonl"
        self.state_path = self.root / "state.json"
        self.listing_path = self.root / "listing.json"
        self.pack_path = self.root / "text.pack.json"
        self._pack = None
        self._recs = None
        self.state_unsettled = ""
        self.unsettled = ""          # why the records and the text did not match after waiting (see manifest())
        self._sv: tuple[dict, str] | None = None
        self.aux_unsettled = ""

    def service_doc(self) -> tuple[dict, str]:
        """service.json as ({...}, "") or ({}, why it could not be read): read once per command. The sync service
        rewrites it during a publish; read again by each part of one answer, a search could judge the old store by
        the new file's "ready" (review by a separate agent, 13 Dec 2026). manifest() sets it with the store it read."""
        if self._sv is None:
            self._sv = self._read_sv()
        return self._sv

    def _read_sv(self) -> tuple[dict, str]:
        try:
            d = json.loads((self.root / "service.json").read_text())
            return (d, "") if isinstance(d, dict) else ({}, "service.json is not an object")
        except FileNotFoundError:
            return {}, ""
        except (OSError, ValueError):
            return {}, "service.json could not be read"

    def state(self) -> dict:
        """state.json; {} when there is none. Read while it is being replaced (a publish), it is read again; still
        unreadable, {} with self.state_unsettled saying so (incomplete() reports it), never a traceback."""
        self.state_unsettled = ""
        for i in range(6):
            try:
                return json.loads(self.state_path.read_text())
            except FileNotFoundError:
                return {}
            except (OSError, ValueError):
                time.sleep(0.2 * (i + 1))
        self.state_unsettled = "state.json could not be read (the store is being updated)"
        return {}

    def read_aux(self, name: str) -> dict:
        """A JSON file beside the records (accounting.json): {} when there is none. Never checked, then read: a publish
        can replace it between the two, and status crashed on exactly that (prod run 4, 13 Dec 2026). Read again
        while it is being replaced; still unreadable, {} with self.aux_unsettled saying so (incomplete() reports it)."""
        for i in range(6):
            try:
                d = json.loads((self.root / name).read_text())
                return d if isinstance(d, dict) else {}
            except FileNotFoundError:
                if i == 0 and not self.manifest_path.exists():
                    return {}
            except (OSError, ValueError):
                pass
            time.sleep(0.2 * (i + 1))
        if (self.root / name).exists() or self.manifest_path.exists():
            self.aux_unsettled = f"{name} could not be read (the store is being updated)"
        return {}

    def save_state(self, **kw) -> None:
        s = self.state()
        s.update(kw)
        self.root.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(s, indent=1) + "\n")

    SETTLE_SECS = 10.0

    def manifest(self) -> list[dict]:
        """Records in manifest v2 shape (core/store.py); a v1 manifest is upgraded in memory.

        Read as one whole store, or not trusted. The sync publishes a store onto the readers' disk file by file, and
        a mounted reader sees each replacement a moment later, so right after a publish a reader can see no manifest,
        a new manifest with the old text, the old manifest with the new text, or the whole old store while
        service.json already says the new one is ready. A search then said "0 files match" as if that settled it
        (prod, 13 Dec 2026). The store is whole when: the manifest is there once a sync has finished; the text pack
        is there and names the text the records name (core/store.py text_generation); and, on a readers' copy, the
        manifest is the one the service says it published (service.json store_gen). Otherwise this reads again for
        up to SETTLE_SECS, then returns what it has with self.unsettled saying why: ABSENCE NOT ESTABLISHED."""
        if self._recs is not None:
            return self._recs
        t0 = time.monotonic()
        while True:
            recs, why = self._read_whole()
            if not why or time.monotonic() - t0 >= self.SETTLE_SECS:
                self.unsettled = why
                self._recs = recs
                return recs
            time.sleep(0.5)

    def _read_whole(self) -> tuple[list[dict], str]:
        busy = " (the store is being updated)"
        self._sv = self._read_sv()            # the one copy every part of this command judges the store by
        sv, err = self._sv
        if err:
            return [], err + busy
        try:
            raw = self.manifest_path.read_bytes()
        except FileNotFoundError:
            raw = None
        except OSError as e:
            return [], f"the store's record of its files could not be read ({type(e).__name__})" + busy
        st_ = self.state()
        if self.state_unsettled:
            return [], self.state_unsettled
        if raw is None:
            if sv.get("last_synced") or st_.get("extracted_at") or self.pack_path.exists():
                return [], "the store's record of its files is missing" + busy
            return [], ""
        try:
            recs = [store_v2.upgrade(json.loads(l)) for l in raw.decode("utf-8").splitlines() if l.strip()]
        except ValueError:
            return [], "the store's record of its files is half written" + busy
        want = sv.get("store_gen") if sv.get("copy") == "reader" else None
        if want and store_v2.generation(raw) != want:
            return recs, "this copy is not yet the one the sync service published" + busy
        self._pack = None
        doc = store_v2.load_pack_doc(self.pack_path)
        texts = any(store_v2.has_text(r) for r in recs)
        if doc is None:
            return recs, ("the store's text could not be read" + busy) if texts else ""
        self._pack = doc.get("files", {})
        if doc.get("gen"):
            if doc["gen"] != store_v2.text_generation(recs):
                return recs, "the store's text is not the text its records name" + busy
            return recs, ""
        if doc.get("v", 1) >= 2:                       # a pack from before generations: check each record's text
            n = sum(1 for r in recs if (r.get("content") or {}).get("text_sha") and store_v2.has_text(r)
                    and (r["id"] not in self._pack or store_v2.text_sha(self._pack[r["id"]]) != r["content"]["text_sha"]))
            if n:
                return recs, (f"the text of {n} file{'s' if n != 1 else ''} does not match "
                              f"{'their records' if n != 1 else 'its record'} yet" + busy)
        return recs, ""

    def text_path(self, rel: str) -> Path:
        return self.text / (rel + ".txt")

    def read_text(self, key: str, path: str | None = None) -> str:
        """Text of a record by its id (v2 pack) or path (v1 pack), else text/<path>.txt.
        All text in one file, written with the manifest: on a network disk one read beats a thousand opens
        (1,653 files: 1.6-3.3 s to open each, against one 0.6 MB read)."""
        if self._pack is None:
            _, self._pack = store_v2.load_pack(self.pack_path)
        if key in self._pack:
            return self._pack[key]
        if path is not None and path in self._pack:
            return self._pack[path]
        p = self.text_path(path or key)
        try:
            return p.read_text(encoding="utf-8", errors="replace")
        except OSError:                       # not there, or replaced while read: no text, never a traceback
            return ""

    def rec_text(self, r: dict) -> str:
        return self.read_text(r.get("id") or r["path"], r["path"])


# ---------------------------------------------------------------- sync

def cmd_sync(store: Store, a) -> int:
    remote = a.remote or store.state().get("remote")
    if not remote:
        print("no remote given. First time: drive2disk sync --remote gdrive:   (an rclone remote, or a local folder)", file=sys.stderr)
        return 2
    if not have("rclone"):
        print("rclone is not installed", file=sys.stderr)
        return 2
    store.corpus.mkdir(parents=True, exist_ok=True)
    common = ["--drive-export-formats", EXPORT_FORMATS]
    # One way only: remote -> corpus/. Nothing here writes to the remote.
    p = run(["rclone", "sync", remote, str(store.corpus), "--transfers", "8", "--stats-one-line", "-v", *common])
    if p.returncode:
        print(p.stderr.decode("utf-8", "replace")[-2000:], file=sys.stderr)
        return p.returncode
    l = run(["rclone", "lsjson", "-R", "--files-only", "--hash", "--hash-type", "md5", "-M", remote, *common])
    if l.returncode:
        print(l.stderr.decode("utf-8", "replace")[-2000:], file=sys.stderr)
        return l.returncode
    store.listing_path.write_bytes(l.stdout)
    n = len(json.loads(l.stdout or b"[]"))
    store.save_state(remote=remote, synced_at=now())
    print(f"synced {n} files from {remote}")
    return 0


# ---------------------------------------------------------------- extraction
# Each format is a handler in handlers/ (see HANDLERS.md); the registry picks one per file. The pass that writes
# manifest v2 is core/index.py; Google files are planned by sources/gdrive.py.

from handlers import extract_file  # noqa: E402,F401  (eval scripts call ds.extract_file)


def make_fetcher(spec: str | None):
    """--natives: rclone (Google files come from the sync's exports in corpus/), cache:<dir> (exports by ID from a
    directory of cached exports: sources/gdrive.LocalCacheFetcher), api (exports by Drive ID through the Drive API: sources/gdrive.DriveApiFetcher, on the VM)."""
    from sources import gdrive
    if not spec or spec == "rclone":
        return None
    if spec.startswith("cache:"):
        return gdrive.LocalCacheFetcher(spec[len("cache:"):])
    if spec == "api":
        return gdrive.DriveApiFetcher()
    raise SystemExit(f"unknown --natives {spec!r}: rclone, cache:<dir> or api")


def cmd_extract(store: Store, a, fetcher=None) -> int:
    from core import index
    if not store.corpus.is_dir() and not (store.root / "drive.json").exists():
        print(f"no corpus at {store.corpus}; run sync first", file=sys.stderr)
        return 2
    if getattr(a, "state", None):
        store.save_state(**json.loads(a.state))
    if fetcher is None:
        fetcher = make_fetcher(getattr(a, "natives", None))
    # --budget: stop starting new files after this many seconds, so a run fits one VM command (Archil exec: 5 min).
    # Files not reached are recorded as pending and are extracted by the next run.
    t_run = time.monotonic()
    res = index.Pass(store.root, fetcher, force=a.force, budget=getattr(a, "budget", None), workers=a.workers,
                     full=getattr(a, "full", False)).run()
    t_run = time.monotonic() - t_run
    recs, o = res["records"], res["outcomes"]
    done = sum(o.get(k, 0) for k in ("extracted", "same_text", "fetched", "fetched_same_text"))
    pending = o.get("pending", 0)
    # last_extract: how many files this run read and how long it took; the sync service turns it into a rate and an
    # estimate of the time left (service.json "progress").
    store.save_state(extracted_at=now(), extract_pending=pending, handler_set=res["handler_set"],
                     last_extract={"extracted": done, "seconds": round(t_run, 1)})
    acct = index.accounting(recs, res["info"])
    tmpa = store.root / ".accounting.json.tmp"
    tmpa.write_text(json.dumps(acct, ensure_ascii=False, indent=1) + "\n")
    tmpa.replace(store.root / "accounting.json")
    by: dict[str, int] = {}
    for r in recs:
        by[r["text"]] = by.get(r["text"], 0) + 1
    failed = o.get("failed", 0)
    print(f"{len(recs)} files: {done} extracted, {len(recs) - done - pending - failed} unchanged, {pending} pending, {res['removed']} stale text files removed"
          + (f"; {failed} not readable here (status says why)" if failed else ""))
    print("text obtained by: " + ", ".join(f"{k} {v}" for k, v in sorted(by.items())))
    if any(r["source"].get("native_type") for r in recs):
        print(f"Google files: {o.get('fetched', 0)} exported, {o.get('fetched_same_text', 0)} exported again with unchanged text (text kept), "
              f"{sum(1 for r in recs if r['state'] == 'unsupported' and r['source'].get('native_type'))} unsupported, "
              f"{sum(1 for r in recs if r['state'] == 'failed' and r['source'].get('native_type'))} not readable (see status)")
    fs = getattr(fetcher, "stats", None)
    if fs:
        # One line per run that used the Drive API, kept beside the manifest: how often Drive pushed back.
        print(f"Drive API: {fs['calls']} calls, {fs['rate_waits']} rate-limit waits, {fs['server_retries']} server retries, "
              f"{fs['bytes']} bytes")
        with open(store.root / "fetch-log.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": now(), **fs, "fetched": o.get("fetched", 0) + o.get("fetched_same_text", 0)}) + "\n")
    errs = [r for r in recs if (r.get("error") or {}).get("code") == "extract_error"]
    if errs:
        print(f"{len(errs)} files failed to extract, e.g. {errs[0]['path']}: {errs[0]['error']['message']}")
    return 0


def cmd_refresh(store: Store, a) -> int:
    if a.remote or store.state().get("remote"):
        rc = cmd_sync(store, a)
        if rc:
            return rc
    return cmd_extract(store, a)


# ---------------------------------------------------------------- matching

AMOUNT = re.compile(r"^\$?(\d{1,3}(?:,\d{3})+|\d+)\.(\d\d)$")


def norm(s: str) -> str:
    return re.sub(r"[^0-9a-z]", "", s.casefold())


def _within1(a: str, b: str) -> bool:
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    i, m = 0, min(la, lb)
    while i < m and a[i] == b[i]:
        i += 1
    if la == lb:
        return a[i + 1:] == b[i + 1:]
    return a[i:] == b[i + 1:] if la < lb else a[i + 1:] == b[i:]


def near(hay: str, needle: str) -> bool:
    """True if some stretch of hay is within one character (changed, missing or extra) of needle."""
    L = len(needle)
    h = L // 2
    if needle[:h] not in hay and needle[h:] not in hay:   # one edit leaves one half of the needle intact
        return False
    for w in (L, L - 1, L + 1):
        for i in range(len(hay) - w + 1):
            if _within1(hay[i:i + w], needle):
                return True
    return False


class Term:
    """One search term. Three strengths of match, strongest first:
    exact  - the term as written, ignoring case; an amount also matches with or without thousands commas
    loose  - the same letters and digits with punctuation and spacing ignored (INV-204817 ~ inv 204817)
    approx - OCR-read files only: one character off, to survive a misread digit"""

    def __init__(self, raw: str, regex: bool = False):
        self.raw = raw
        self.regex = re.compile(raw, re.I) if regex else None
        self.low = raw.casefold()
        self.n = norm(raw)
        m = AMOUNT.match(raw.strip())
        self.amount = None
        if m:
            digits = m.group(1).replace(",", "")
            head = len(digits) % 3 or 3
            groups = [digits[:head]] + [digits[i:i + 3] for i in range(head, len(digits), 3)]
            self.amount = re.compile(r"(?<![\d.,])" + ",?".join(groups) + r"\." + m.group(2) + r"(?!\d)")

    def match_line(self, line: str, low: str, nline: str, ocr: bool) -> str | None:
        if self.regex:
            return "exact" if self.regex.search(line) else None
        if self.amount and self.amount.search(line):
            return "exact"
        if self.low in low:
            return "exact"
        if self.amount:      # an amount never matches loosely: 333303 is inside 33,330.31
            return "approx" if ocr and len(self.n) >= 6 and near(nline, self.n) else None
        if len(self.n) >= 4 and self.n in nline:
            return "loose"
        if ocr and len(self.n) >= 6 and near(nline, self.n):
            return "approx"
        return None


RANK = {"exact": 0, "loose": 1, "approx": 2, "name": 3}


def _hit(r: dict, **kw) -> dict:
    src, rd = r.get("source") or {}, r.get("rendition") or {}
    h = {"path": r["path"], "drive_id": r.get("drive_id", ""), "modified": r.get("modified", ""), "text": r.get("text", "none"),
         "id": r.get("id", ""), "identity": store_v2.identity_line(r), "link": src.get("link"),
         "aliases": r.get("aliases") or [], "state": r.get("state", "ok"),
         "source": {k: src.get(k) for k in ("provider", "kind", "native_type", "mime", "created", "rev", "twins") if src.get(k) is not None},
         "rendition": {k: rd.get(k) for k in ("format", "via", "fetched_at", "degraded", "fallback_reason") if rd.get(k) is not None}}
    if r.get("state") in ("pending", "failed"):
        h["behind"] = (r.get("pending") or {}).get("why") or (r.get("error") or {}).get("code")
    h.update(kw)
    return h


MEDIA_EXT = (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".mpg", ".mpeg", ".3gp",
             ".mp3", ".m4a", ".wav", ".aac", ".ogg", ".oga", ".opus", ".flac", ".wma", ".amr")
TRANSCRIPT_EXT = (".vtt", ".srt", ".sbv")
_LANG = re.compile(r"\.[a-z]{2,3}(?:[-_][A-Za-z]{2,4})?$")


def transcript_of(path: str, paths: set) -> str | None:
    """The recording a transcript belongs to: same folder, and talk.mp4.vtt, talk.vtt or talk.en.vtt for talk.mp4.
    A plain .txt counts only as talk.mp4.txt (a talk.txt beside talk.mp4 may be anything)."""
    base, ext = os.path.splitext(path)
    low = ext.lower()
    if low == ".txt":
        return base if os.path.splitext(base)[1].lower() in MEDIA_EXT and base in paths else None
    if low not in TRANSCRIPT_EXT:
        return None
    if os.path.splitext(base)[1].lower() in MEDIA_EXT and base in paths:
        return base
    for stem in (base, _LANG.sub("", base)):
        for m in MEDIA_EXT:
            for cand in (stem + m, stem + m.upper()):
                if cand in paths:
                    return cand
    return None


def search(store: Store, terms: list[str], *, any_term=False, regex=False, recs: list[dict] | None = None) -> tuple[list[dict], dict]:
    recs = store.manifest() if recs is None else recs
    ts = [Term(t, regex) for t in terms]
    hits = []
    cover = {"files": 0, "ocr": 0, "none": 0, "pending": 0}
    for r in recs:
        if (r.get("content") or {}).get("alias_of"):
            continue                                   # a shortcut: its target's record is searched
        cover["files"] += 1
        m = r.get("text", "none")
        if m in ("none", "pending"):
            cover[m] += 1
            # Items with no text (Forms, Sites, name clashes, ...) still match by name, so a search can say they exist.
            if r.get("state") in ("unsupported", "failed") and r.get("source", {}).get("provider") == "gdrive":
                name = r["path"].casefold()
                if (any if any_term else all)(t.low in name for t in ts) and not regex:
                    hits.append(_hit(r, match="name", terms_matched=len(ts), matches=0, lines=[],
                                     why=(r.get("error") or {}).get("message", "")))
            continue
        ocr = m in ("ocr", "mixed")
        cover["ocr"] += ocr
        lines = store.rec_text(r).splitlines()
        best: dict[int, tuple[str, int]] = {}       # term index -> (strength, line number)
        nmatch = 0
        for ln, line in enumerate(lines, 1):
            if not line.strip() or line.startswith("[ocr pass "):
                continue
            low, nline = line.casefold(), norm(line)
            for i, t in enumerate(ts):
                k = t.match_line(line, low, nline, ocr)
                if k:
                    nmatch += 1
                    if i not in best or RANK[k] < RANK[best[i][0]]:
                        best[i] = (k, ln)
        if not best or (not any_term and len(best) < len(ts)):
            continue
        strength = max((k for k, _ in best.values()), key=RANK.get)
        shown = sorted({ln for _, ln in best.values()})
        hits.append(_hit(r, match=strength, terms_matched=len(best), matches=nmatch,
                         lines=[{"n": ln, "text": lines[ln - 1].strip()[:200], **({"part": store_v2.part_at(r, ln)} if store_v2.part_at(r, ln) else {})}
                                for ln in shown[:6]]))
    hits.sort(key=lambda h: (RANK[h["match"]], -h["terms_matched"], -h["matches"], h["path"]))
    return hits, cover


# ---------------------------------------------------------------- filters and output

def add_filters(p) -> None:
    p.add_argument("--path", help="only files whose path matches this glob, e.g. 'Finance/*' (case-insensitive)")
    p.add_argument("--name", help="only files whose name contains this text")
    p.add_argument("--type", help="only these extensions, comma-separated, e.g. pdf,jpg")
    p.add_argument("--after", help="only files modified on or after this date (YYYY-MM-DD)")
    p.add_argument("--before", help="only files modified before this date (YYYY-MM-DD)")
    p.add_argument("--method", help="only files whose text was obtained this way: plain, text_layer, ocr, mixed, office, none")
    p.add_argument("--json", action="store_true", help="one JSON object per line")


def filtered(recs: list[dict], a) -> list[dict]:
    types = {"." + t.strip().lower().lstrip(".") for t in a.type.split(",")} if a.type else None
    methods = set(a.method.split(",")) if a.method else None
    out = []
    for r in recs:
        p = r["path"]
        if a.path and not fnmatch.fnmatch(p.lower(), a.path.lower()):
            continue
        if a.name and a.name.lower() not in os.path.basename(p).lower():
            continue
        if types and os.path.splitext(p)[1].lower() not in types:
            continue
        if a.after and r.get("modified", "") < a.after:
            continue
        if a.before and r.get("modified", "") >= a.before:
            continue
        if methods and r.get("text") not in methods:
            continue
        out.append(r)
    return out


def _age(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        return time.time() - dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _ago(sec: float | None) -> str:
    if sec is None:
        return "unknown"
    return f"{sec:.0f} s ago" if sec < 120 else f"{sec / 60:.0f} min ago" if sec < 7200 else f"{sec / 3600:.1f} h ago"


def service_check(store: Store) -> tuple[str | None, str | None]:
    """(line, warning) from service.json, which the sync service rewrites on every scheduled check. The line says how
    fresh the store is; a warning means files changed in Drive may be missing here."""
    sv, err = store.service_doc()
    if err:
        return None, err
    if not sv:
        return None, None
    iv = sv.get("interval_sec") or 60
    if "in_sync_as_of" in sv or "state" in sv:
        asof, st = sv.get("in_sync_as_of"), sv.get("state")
        line = (f"in sync with Drive as of {asof or 'never'} ({_ago(_age(asof))}); last check {sv.get('checked_at') or 'never'}"
                f" ({_ago(_age(sv.get('checked_at')))}); state: {st}" + (f" ({sv['phase']})" if sv.get("phase") else ""))
        age = _age(asof)
        if st == "error":
            return line, f"THE LAST SYNC FAILED: {sv.get('error', '')}. Changes made in Drive after {asof or 'the last good sync'} are not here"
        if st in ("syncing", "queued"):
            return line, f"a sync is running now; changes made in Drive after {asof or 'the start'} may not be here yet"
        if not sv.get("schedule_enabled", True):
            return line, ("auto-sync is off and Drive has changes not copied here" if sv.get("pending_changes")
                          else "auto-sync is off: this copy is not kept current")
        if age is not None and age > 3 * iv + 180:
            return line, f"not confirmed in sync with Drive for {_ago(age)[:-4]} (expected every {iv} s): the sync service may have stopped"
        return line, None
    # older service.json (one heartbeat field)
    age = _age(sv.get("checked_at"))
    line = f"last check by the sync service: {sv.get('checked_at')} ({_ago(age)}), outcome: {sv.get('outcome')}"
    if sv.get("outcome") in ("error", "needs-reconnect"):
        return line, f"THE LAST SYNC FAILED ({sv.get('outcome')}): {sv.get('error', '')}; files changed in Drive since the last good sync are not here"
    if not sv.get("schedule_enabled", True):
        return line, "the sync schedule is off: this copy is not being updated"
    if age is not None and age > (sv.get("heartbeat_secs") or 300) + 3 * iv + 120:
        return line, f"no check by the sync service for {_ago(age)[:-4]} (expected every {iv} s): the service may have stopped"
    return line, None


INCOMPLETE_EXIT = 3


def incomplete(store: Store, recs: list[dict] | None = None) -> list[str]:
    """Why this store may not hold everything in the Drive folder right now: a sync or extraction running, a first
    sync not finished, files not yet extracted. Empty when absence can be judged from it (up to "in sync as of")."""
    why = []
    sv, err = store.service_doc()
    if err:
        why.append(f"{err}, so whether a sync is running is unknown")
    if sv.get("state") in ("syncing", "queued"):
        why.append(f"a sync is running now ({sv.get('phase') or sv.get('state')}): files may be half-listed, half-copied or not yet extracted")
    if "last_synced" in sv and not sv["last_synced"]:
        why.append("the first sync of this folder has not finished")
    if store.unsettled:
        why.append(store.unsettled)
    if store.aux_unsettled:
        why.append(store.aux_unsettled)
    st_ = store.state()
    if store.state_unsettled and store.state_unsettled not in why:
        why.append(store.state_unsettled)
    if not sv and not st_.get("extracted_at"):
        why.append("no extraction has finished in this store")
    # Every pending record: not read yet, or behind Drive (its text is an older revision's, so a search can miss
    # what it says now). state.json is outside the store's generation, so the records are counted themselves.
    n = st_.get("extract_pending") or 0
    if recs is not None:
        n = max(n, sum(1 for r in recs if r.get("state") == "pending" and not (r.get("content") or {}).get("alias_of")))
    if n:
        why.append(f"{n} files are not extracted yet or are behind Drive")
    return why


def absence_line(why: list[str], hits: bool = False) -> str:
    head = ("ABSENCE NOT ESTABLISHED: the matches above are real, but other files may match too: " if hits
            else "ABSENCE NOT ESTABLISHED: ")
    return (head + "; ".join(why) + ". A search proves no absence until this clears: "
            f"run status again when it says ready (exit code {INCOMPLETE_EXIT} means this).")


def indexing(recs: list[dict]) -> dict:
    """How far indexing has got, from the store's own records. The one definition: status, status --json (which the
    sync service reads after each extraction step) and the admin page all use it. A file is indexed when its current
    text is final: read, or known to have no text. Not indexed: not extracted yet, behind Drive (an older revision's
    text is shown), or waiting for a tool on the extracting machine (retried by every extraction). Shortcuts are not
    counted: their target is."""
    rs = [r for r in recs if not (r.get("content") or {}).get("alias_of")]
    unread = [r for r in rs if r.get("state") == "pending" and not store_v2.has_text(r)]
    behind = [r for r in rs if r.get("state") == "pending" and store_v2.has_text(r)]
    waiting = [r for r in rs if r.get("state") != "pending" and ((r.get("content") or {}).get("stats") or {}).get("deferred")]
    wid = {id(r) for r in waiting}
    final = [r for r in rs if r.get("state") != "pending" and id(r) not in wid]
    no_text = [r for r in final if r.get("text", "none") == "none"]
    return {"files": len(rs), "indexed": len(final), "with_text": len(final) - len(no_text), "no_text": len(no_text),
            "not_extracted": len(unread), "behind": len(behind), "waiting": len(waiting),
            "lists": {"not_extracted": unread, "behind": behind, "waiting": waiting}}


_PHASE_WORDS = {"checking": "checking Drive for changes", "listing": "listing the Drive folder", "copying": "copying files from Drive",
                "extracting": "reading file text", "publishing": "publishing the new text to readers"}


def _dur(sec: float) -> str:
    return f"{sec:.0f} s" if sec < 90 else f"{sec / 60:.0f} min" if sec < 5400 else f"{sec / 3600:.1f} h"


STALE_REPORT_S = 90


def update_line(sv: dict) -> str | None:
    """The sync service's progress on the update it is running now (service.json "progress"), or None when idle."""
    pr = sv.get("progress") or None
    if not pr:
        return None
    words = _PHASE_WORDS.get(pr.get("phase") or "", pr.get("phase") or "starting")
    started = _age(pr.get("started_at"))
    line = f"INDEXING: an update is running ({words}" + (f", started {_ago(started)}" if started is not None else "") + ")"
    ex = pr.get("extract") or {}
    if pr.get("phase") == "extracting" and ex.get("files"):
        line += f": {ex.get('done', 0)} of {ex['files']} files indexed, {ex.get('pending', 0)} to go"
        if ex.get("waiting"):
            line += f", {ex['waiting']} waiting for a tool"
        # A report older than STALE_REPORT_S may come from a step that has stopped (a restart, a lost exec): its
        # time left would be frozen. Say when the last report came instead (prod, 13 Dec 2026: an ETA stood still
        # for 10 minutes while nothing ran).
        rep = _age(ex.get("updated_at") or sv.get("written_at"))
        if rep is not None and rep > STALE_REPORT_S:
            line += f"; last progress report {_ago(rep)}"
        elif ex.get("eta_s"):
            line += f", about {_dur(ex['eta_s'])} left at the current rate"
    elif pr.get("phase") == "copying" and pr.get("copied") is not None:
        line += f": {pr['copied']} files copied so far" + (f" ({pr['drive_files']} in the Drive folder)" if pr.get("drive_files") else "")
    elif pr.get("drive_files"):
        line += f": {pr['drive_files']} files in the Drive folder"
    line += "."
    if pr.get("note"):
        line += f" Now {pr['note']}."
    if sv.get("copy") == "reader":
        line += " Search here uses the text of the last finished sync until this update is published."
    return line


def indexing_lines(ix: dict, updating: str = "") -> list[str]:
    """The store's own indexing state: one INDEXING line, and NEEDS REINDEXING when anything is not final. While the
    sync service runs an update, never 'up to date': updating says whose counts these are ('reader': the last
    finished sync's; 'store': the copy being updated, so far)."""
    head = f"{ix['indexed']} of {ix['files']} files indexed ({ix['with_text']} with text, {ix['no_text']} with no text)"
    if updating:
        head += " in the last finished sync" if updating == "reader" else " so far"
    parts = [f"{ix['not_extracted']} not extracted yet"] * bool(ix["not_extracted"]) \
        + [f"{ix['behind']} behind Drive (older text shown)"] * bool(ix["behind"]) \
        + [f"{ix['waiting']} waiting for a tool on the extracting machine"] * bool(ix["waiting"])
    if not parts:
        return [f"INDEXING: {head}" if updating else f"INDEXING: up to date: {head}"]
    return [f"INDEXING: {head}",
            f"NEEDS REINDEXING: {ix['files'] - ix['indexed']} ({', '.join(parts)}); listed below"]


def service(store: Store) -> dict:
    return store.service_doc()[0]


def stale_note(store: Store) -> str:
    s = store.state()
    line, warn = service_check(store)
    note = line or f"store last synced {s.get('synced_at', 'never')}, text extracted {s.get('extracted_at', 'never')}"
    up = update_line(service(store))
    return note + (f"\n{up}" if up else "") + (f"\nWARNING: {warn}" if warn else "")


def cmd_search(store: Store, a) -> int:
    allrecs = store.manifest()
    recs = filtered(allrecs, a)
    hits, cover = search(store, a.terms, any_term=a.any, regex=a.regex, recs=recs)
    gaps = incomplete(store, allrecs)
    paths = {r["path"] for r in allrecs}
    for h in hits:
        media = transcript_of(h["path"], paths)
        if media:
            h["transcript_of"] = media
    if a.json:
        for h in hits[:a.limit]:
            print(json.dumps(h, ensure_ascii=False))
        if gaps:
            print(absence_line(gaps, bool(hits)), file=sys.stderr)
            return INCOMPLETE_EXIT
        return 0
    pend = f", {cover['pending']} NOT YET EXTRACTED" if cover["pending"] else ""
    print(f"{len(hits)} files match; searched {cover['files']} files ({cover['ocr']} read by OCR, {cover['none']} with no text{pend}). {stale_note(store)}")
    for h in hits[:a.limit]:
        flag = "  <- one character off in OCR text: open the original to confirm" if h["match"] == "approx" else ""
        ident = f"  {h['identity']}" if h.get("identity") else ""
        print(f"\n[{h['match']}] {h['path']}{ident}{flag}")
        print(f"    id={h['drive_id'] or '-'}  modified={h['modified'][:10]}  text={h['text']}")
        if h["aliases"]:
            print(f"    also at: {'; '.join(h['aliases'][:3])}")
        if h.get("transcript_of"):
            print(f"    transcript of: {h['transcript_of']}  (the [m:ss] before a line is where it is said)")
        if h["match"] == "name":
            print(f"    NO TEXT HERE, matched by name only: {h.get('why', '')}")
        elif h.get("behind"):
            print(f"    NOT CURRENT ({h['behind']}): this text is from an earlier revision; see status")
        for l in h["lines"]:
            print(f"    {l['n']}" + (f" ({l['part']})" if l.get("part") else "") + f": {l['text']}")
    if len(hits) > a.limit:
        print(f"\n... {len(hits) - a.limit} more; raise --limit or add terms or filters")
    if gaps:
        # With matches too: they are real, but the list can be short (prod, 13 Dec 2026: 5 of 6 new scans found
        # from a half-published store, exit 0).
        print(("\n" if hits else "") + absence_line(gaps, bool(hits)))
        return INCOMPLETE_EXIT
    if not hits:
        print("No match is not proof of absence for scans, recordings or files with no text. "
              "List them with: drive2disk ls --method ocr,mixed,none  (add --after/--before/--path to narrow), then open the originals.")
    return 0


def cmd_ls(store: Store, a) -> int:
    allrecs = store.manifest()
    recs = filtered(allrecs, a)
    gaps = incomplete(store, allrecs)      # a listing is an answer about absence too ("0 files" named x)
    if a.json:
        for r in recs:
            print(json.dumps(r, ensure_ascii=False))
        if gaps:
            print(absence_line(gaps, bool(recs)), file=sys.stderr)
            return INCOMPLETE_EXIT
        return 0
    print(f"{len(recs)} files. {stale_note(store)}")
    for r in recs[:a.limit]:
        print(f"{r.get('modified', '')[:10]}  {r.get('text', ''):10}  {r.get('drive_id') or '-'}  {r['path']}")
    if len(recs) > a.limit:
        print(f"... {len(recs) - a.limit} more; raise --limit or add filters")
    if gaps:
        print(absence_line(gaps, bool(recs)).replace("the matches above", "the files above").replace("other files may match", "other files may belong"))
        return INCOMPLETE_EXIT
    return 0


def cmd_show(store: Store, a) -> int:
    recs = store.manifest()
    ref = a.ref
    r = next((x for x in recs if ref in (x["path"], x.get("id"), (x.get("source") or {}).get("link")) or ref in (x.get("aliases") or [])
              or (x.get("drive_id") and x["drive_id"] == ref)), None)
    if not r:
        cand = [x for x in recs if ref.lower() in x["path"].lower()]
        if len(cand) != 1:
            print(f"{len(cand)} files match '{ref}'" + ("" if not cand else ":\n" + "\n".join("  " + c["path"] for c in cand[:20])), file=sys.stderr)
            return 1
        r = cand[0]
    print(json.dumps({k: v for k, v in r.items() if k not in ("v",)}, ensure_ascii=False, indent=1))
    src, rd, c = r.get("source") or {}, r.get("rendition") or {}, r.get("content") or {}
    if src.get("link"):
        print(f"live document: {src['link']}")
    if src.get("native_type"):
        print(f"the Drive document is the evidence; this text is a rendering of its {rd.get('format') or '-'} export"
              + (f" (fallback: {rd['fallback_reason']})" if rd.get("degraded") else ""))
    if rd.get("file"):
        print(f"original: {store.root / rd['file']}" if rd["file"].startswith("corpus/") else f"export bytes: {store.root / rd['file']}")
    for code in c.get("losses") or []:
        print(f"not in this text: {store_v2.loss_words(code)}")
    if r.get("state") != "ok":
        print(f"state: {r.get('state')}: {(r.get('error') or {}).get('message') or (r.get('pending') or {}).get('why') or ''}")
    if r.get("text") in ("ocr", "mixed"):
        print("this text was read by OCR and may contain misread characters; the original is authoritative")
    if not a.no_text:
        t = store.rec_text(r)
        print("-" * 60)
        print(t[:a.max_chars] + (f"\n... {len(t) - a.max_chars} more characters" if len(t) > a.max_chars else ""))
    return 0


def cmd_status(store: Store, a) -> int:
    """Everything an agent needs to judge the store: what is synced, how fresh, what could not be read and why
    (unsupported Google types, name clashes, fallback exports and what they lose), item by item."""
    recs = store.manifest()
    s = store.state()
    if getattr(a, "json", False):              # for the sync service (extract.sh) and other programs: indexing only
        ix = indexing(recs)
        print(json.dumps({"indexing": {k: v for k, v in ix.items() if k != "lists"}, "extracted_at": s.get("extracted_at"),
                          "last_extract": s.get("last_extract")}))
        return 0
    brief = getattr(a, "brief", False)
    by: dict[str, list[dict]] = {}
    for r in recs:
        by.setdefault(r.get("text", "none"), []).append(r)
    acc = store.read_aux("accounting.json")
    src = s.get("folder") or s.get("remote") or "-"
    print(f"store: {store.root.resolve()}")
    print(f"synced from: {src}" + (f"  (Drive folder ID {s['folder_id']})" if s.get("folder_id") else ""))
    print(f"last sync: {s.get('synced_at', 'never')}   last extraction: {s.get('extracted_at', 'never')}"
          + (f"   Drive listed: {acc['listed_at']}" if acc.get("listed_at") else ""))
    sline, swarn = service_check(store)
    if sline:
        print(sline)
    if swarn:
        print(f"WARNING: {swarn}")
    gaps = incomplete(store, recs)
    if gaps:
        print(absence_line(gaps))
    if s.get("sync"):
        print("last sync changed: " + ", ".join(f"{k} {v}" for k, v in s["sync"].items()))
    states: dict[str, int] = {}
    for r in recs:
        states[r.get("state", "ok")] = states.get(r.get("state", "ok"), 0) + 1
    print(f"{len(recs)} records; text obtained by: " + (", ".join(f"{k} {len(v)}" for k, v in sorted(by.items())) or "-")
          + "; state: " + ", ".join(f"{k} {v}" for k, v in sorted(states.items())))
    # How far indexing has got (the update running now, then the store's own records), and what is not final yet:
    # the lines an agent needs before trusting a search.
    sv = service(store)
    up = update_line(sv)
    if up:
        print(up)
    ix = indexing(recs)
    for line in indexing_lines(ix, (sv.get("copy") or "store") if up else ""):
        print(line)
    unread, behind, waiting = ix["lists"]["not_extracted"], ix["lists"]["behind"], ix["lists"]["waiting"]
    drive = [r for r in recs if (r.get("source") or {}).get("provider") == "gdrive"]
    # Skipped: the items the SKIPPED and UNSUPPORTED groups below list. A file on the disk that no handler reads, or
    # whose reading failed, is listed under NO TEXT, not here (it counted as skipped before, while no group showed it).
    unreadable = [r for r in drive if (r.get("state") == "unsupported" and (r.get("error") or {}).get("code") != "no_handler")
                  or (r.get("state") == "failed" and (r.get("error") or {}).get("code") != "extract_error")]
    if acc.get("drive_files") is not None:
        print(f"Drive folder holds {acc['drive_files']} files: {acc['drive_files'] - len(unreadable)} on the disk, "
              f"{len(unreadable)} skipped: not on the disk or not readable here (listed below)")
    else:
        print("no Drive listing (drive.json) yet: cannot say which Drive items are missing")
    print(f"with a Drive ID: {sum(1 for r in recs if r.get('drive_id'))}"
          + (f"; Google files: {sum(1 for r in drive if r['source'].get('native_type'))}" if any(r['source'].get('native_type') for r in drive) else ""))
    show = a.limit if getattr(a, "limit", None) else 5 if brief else 50
    cut = []                                     # what --brief left out, for its last line

    def group(label: str, rs: list[dict], line, more: str = "") -> None:
        if not rs:
            return
        print(f"\n{label}: {len(rs)}")
        for r in rs[:show]:
            print(line(r))
        if len(rs) > show:
            print(f"  ... {len(rs) - show} more (status --limit N{more})")
            cut.append(label)

    def ident(r: dict) -> str:
        src = r.get("source") or {}
        lab = __import__("sources.gdrive", fromlist=["x"]).type_label(src.get("native_type"), r.get("name", ""))
        return f"  {r['path']}  [{lab}, id {r.get('id', '')}" + (f", {src['link']}" if src.get("link") else "") + "]"

    def why(r: dict) -> str:
        return (r.get("error") or {}).get("message") or ""

    group("read by OCR (text may contain misread characters)", by.get("ocr", []), lambda r: f"  {r['path']}", ", or ls --method ocr")
    group("partly OCR (some pages scanned)", by.get("mixed", []), lambda r: f"  {r['path']}", ", or ls --method mixed")
    group("WAITING FOR A TOOL (re-read by every extraction until the tool is there)", waiting,
          lambda r: f"  {r['path']}" + (f"   ({'; '.join((r.get('content') or {}).get('warnings') or [])})"
                                        if (r.get("content") or {}).get("warnings") else ""))
    group("NO TEXT (search cannot see inside these; on the disk, no handler reads them or reading failed)",
          [r for r in recs if r.get("text") == "none" and (r.get("error") or {}).get("code") in ("no_handler", "extract_error")],
          lambda r: f"  {r['path']}" + (f"   ({why(r)})" if (r.get('error') or {}).get('code') == 'extract_error' else ""), ", or ls --method none")
    group("NOT YET EXTRACTED (next extraction run)", unread, lambda r: f"  {r['path']}", ", or ls --method pending")
    group("UNSUPPORTED Google items (skipped: no export Drive offers can be read; name and link only, they match searches by name)",
          # "unsupported" means two things: Drive offers no export of the item (no_export, dangling_shortcut), or no handler
          # reads the file's format (no_handler, listed under NO TEXT). Only the first belongs here: the code says which.
          [r for r in drive if r.get("state") == "unsupported" and (r.get("error") or {}).get("code") != "no_handler"],
          lambda r: f"{ident(r)}\n      {why(r)}")
    group("SKIPPED: not readable here (name clash, not on the disk, export refused)",
          [r for r in drive if r.get("state") == "failed" and (r.get("error") or {}).get("code") != "extract_error"],
          lambda r: f"{ident(r)}\n      {why(r)}" + ("\n      (the text of an earlier revision is still searchable)" if store_v2.has_text(r) else ""))
    group("BEHIND: re-read pending (the text shown is from an earlier revision)", behind,
          lambda r: f"  {r['path']}   ({(r.get('pending') or {}).get('why')})")
    fb = [r for r in recs if (r.get("rendition") or {}).get("degraded")]
    group("READ FROM A FALLBACK EXPORT (partial: the primary format was refused)", fb,
          lambda r: f"{ident(r)}\n      read as {r['rendition'].get('format')}; {r['rendition'].get('fallback_reason')}\n      lost: "
                    + "; ".join(store_v2.loss_words(c) for c in (r.get('content') or {}).get('losses_adapter', []) if c != 'export_degraded'))
    group("DOWNLOAD DISABLED for viewers (copyRequiresWriterPermission); exported with this account's access",
          [r for r in drive if r["source"].get("download_restricted")], ident)
    losses: dict[tuple[str, str], int] = {}
    for r in recs:
        c = r.get("content") or {}
        for code in c.get("losses") or []:
            if code in (c.get("losses_adapter") or []):
                continue
            k = (__import__("sources.gdrive", fromlist=["x"]).type_label((r.get("source") or {}).get("native_type"), r.get("name", "")), code)
            losses[k] = losses.get(k, 0) + 1
    if losses and brief:
        cut.append("losses")
    elif losses:
        print("\nknown losses (what the text does not contain), by type:")
        for (lab, code), n in sorted(losses.items()):
            print(f"  {n} {lab}: {store_v2.loss_words(code)}")
    have_ids = {r.get("id") for r in recs}
    old_sk = [x for x in acc.get("skipped", []) if x.get("id") not in have_ids]       # v1 accounting, not yet in records
    if old_sk:
        print(f"\nSKIPPED Drive items (in the Drive folder, no file here): {len(old_sk)}")
        for x in old_sk[:show]:
            print(f"  {x['path']}  [{x.get('mime', '')}]  id={x.get('id', '')}\n      {x['reason']}")
    if acc.get("extra_on_disk"):
        print(f"\non the disk but not in the Drive listing (removed or renamed in Drive since; the next sync deletes them): {len(acc['extra_on_disk'])}")
        for p in acc["extra_on_disk"][:show]:
            print(f"  {p}")
    if brief:
        if cut:
            print(f"\n(the full report{', with what each file type' + chr(39) + 's text leaves out' if 'losses' in cut else ''}: "
                  f"python3 drive2disk.py status, in this folder)")
    else:
        print("\nextraction tools in this shell (extraction itself ran where the sync runs; see 'text obtained by' above): " + ", ".join(f"{t} {'ok' if have(t) else 'missing'}" for t in ("pdftotext", "pdfimages", "pdftoppm", "tesseract", "magick")))
    if gaps:
        print("\n" + absence_line(gaps))
        return INCOMPLETE_EXIT
    return 0


# ---------------------------------------------------------------- command line

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="drive2disk", description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=os.environ.get("DRIVE2DISK_ROOT", "."), help="store directory (default: $DRIVE2DISK_ROOT or the current directory)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("sync", help="copy the Drive folder into corpus/ (one way) and save the file-ID listing")
    p.add_argument("--remote", help="rclone remote such as gdrive: ; remembered after the first run")
    p.set_defaults(fn=cmd_sync)

    for name, fn, hlp in (("extract", cmd_extract, "extract text from new or changed files and rewrite the manifest"),
                          ("refresh", cmd_refresh, "sync, then extract what changed")):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("--remote")
        p.add_argument("--force", action="store_true", help="re-extract every file")
        p.add_argument("--natives", help="where Google files come from: rclone (the sync's exports in corpus/; default), cache:<dir> (cached exports by Drive ID), api (exports by Drive ID through the Drive API)")
        p.add_argument("--full", action="store_true", help="reconciliation: retry better export formats that were refused for size before")
        p.add_argument("--workers", type=int)
        p.add_argument("--budget", type=float, help="seconds; stop starting new files after this, leave the rest pending for the next run")
        p.add_argument("--state", help=argparse.SUPPRESS)   # JSON merged into state.json first (used by the sync service)
        p.set_defaults(fn=fn)

    p = sub.add_parser("search", help="find files whose text contains every term", description=Term.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("terms", nargs="+", help="terms; quote a phrase. All must appear in the same file unless --any")
    p.add_argument("--any", action="store_true", help="match files containing any term")
    p.add_argument("--regex", action="store_true", help="treat each term as a regular expression (exact matching only)")
    p.add_argument("--limit", type=int, default=20)
    add_filters(p)
    p.set_defaults(fn=cmd_search)

    p = sub.add_parser("ls", help="list files by path, name, type, date or how their text was obtained")
    p.add_argument("--limit", type=int, default=200)
    add_filters(p)
    p.set_defaults(fn=cmd_ls)

    p = sub.add_parser("show", help="print one file's record and extracted text, by path, Drive ID, live link or unique part of the path")
    p.add_argument("ref")
    p.add_argument("--no-text", action="store_true")
    p.add_argument("--max-chars", type=int, default=20000)
    p.set_defaults(fn=cmd_show)

    p = sub.add_parser("status", help="what is synced and how fresh; files read by OCR or with no text; Drive items skipped and why")
    p.add_argument("--limit", type=int, default=None, help="list at most this many files per group (default 50; 5 with --brief)")
    p.add_argument("--brief", action="store_true", help="the overview another program shows as is (drive2disk status on a "
                   "machine): summary and lists of at most 5 files, without the per-type losses and the tool check")
    p.add_argument("--json", action="store_true", help="indexing counts only, as JSON (for the sync service)")
    p.set_defaults(fn=cmd_status)

    a = ap.parse_args(argv)
    return a.fn(Store(a.root), a)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:
        sys.exit(0)
