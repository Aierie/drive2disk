"""Google Drive source adapter (HANDLERS.md, section 4): pure planning plus a pluggable fetcher.

Input: drive.json, written by archil/inventory.py from Drive files.list (every item in the folder: files, Google
files, Forms, shortcuts, duplicate names). Output: one Planned item per Drive item, which says

  - the store path: Drive folder path + name, with Google's pointer suffix for Google files (.gdoc .gsheet
    .gslides .gdraw ...), so a Doc "clash" (clash.gdoc) never collides with a real file "clash.md";
  - the twin rule: when two or more items get the same store path, the oldest by createdTime (tie: lowest ID)
    keeps it and each other becomes "name~<first 8 of its ID>.ext" (12 characters if two prefixes match). A real
    file whose bytes rclone put at that path keeps it first: rclone keeps one of two same-named real files, and
    until real files are fetched by ID (HANDLERS.md step 9) the losing one has no bytes here;
  - the recipe: the ordered renditions to try for a Google file (Doc: docx, docx by export link, md+txt, txt;
    Sheet: xlsx, xlsx by export link, csv; Slides: pptx, pptx by export link, txt, pdf; Drawing: svg, pdf),
    moving down only when Drive refuses a step for size (or a step is not available from this fetcher);
  - or why the item is unsupported (Form, Site, Apps Script, third-party app file, ...), in words;
  - the handler declared for each rendition format, so the registry is told the format and does not guess.

Shortcuts [decision]: a shortcut is its own record, keyed by the shortcut's ID (so the change feed for it
matches), with kind "shortcut" and shortcut_to = the target ID. When the target is in the same store the
shortcut is an alias record: no export, no text of its own, its path listed in the target's `aliases`, and a
search hit on the target prints the shortcut path too. When the target is outside the folder, the shortcut
record is the only copy: it fetches the target's renditions by the target's ID. A shortcut whose target is gone
is unsupported with that reason.

Two modes for Google files:
  - "rclone" (today's sync, --drive-export-formats): the export rclone wrote into corpus/ under the item's
    rclone path is the rendition. Losing twins have no bytes: failed, code name_clash.
  - "byid" (the end state, rclone --drive-skip-gdocs): each Google file is exported by ID through a Fetcher
    into renditions/<id>.<format>. LocalCacheFetcher reads a directory of cached exports (offline proof);
    the VM fetcher is described in DriveApiFetcher.

Standard library only, Python 3.10.
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

PROVIDER = "gdrive"
G = "application/vnd.google-apps."
FOLDER = G + "folder"
SHORTCUT = G + "shortcut"
PARTIAL_SUFFIX = ".rcpart"

# native_type: (label, pointer suffix, live link template)
TYPES = {
    "document": ("Google Doc", ".gdoc", "https://docs.google.com/document/d/{id}/edit"),
    "spreadsheet": ("Google Sheet", ".gsheet", "https://docs.google.com/spreadsheets/d/{id}/edit"),
    "presentation": ("Google Slides", ".gslides", "https://docs.google.com/presentation/d/{id}/edit"),
    "drawing": ("Google Drawing", ".gdraw", "https://docs.google.com/drawings/d/{id}/edit"),
    "form": ("Google Form", ".gform", "https://docs.google.com/forms/d/{id}/edit"),
    "site": ("Google Site", ".gsite", "https://drive.google.com/open?id={id}"),
    "script": ("Apps Script project", ".gscript", "https://script.google.com/d/{id}/edit"),
    "map": ("Google My Maps map", ".gmap", "https://www.google.com/maps/d/edit?mid={id}"),
    "jam": ("Jamboard", ".gjam", "https://jamboard.google.com/d/{id}/edit"),
    "fusiontable": ("Fusion Table", ".gtable", "https://drive.google.com/open?id={id}"),
    "drive-sdk": ("third-party Drive app file", ".glink", "https://drive.google.com/open?id={id}"),
}
FILE_LINK = "https://drive.google.com/file/d/{id}/view"

UNSUPPORTED = {
    "form": "Google Form: Drive cannot export a form's questions (export gives no text); open it in Forms",
    "site": "Google Site: Drive's export of a site is empty (txt) or refused (pdf, zip); open it in Sites",
    "script": "Apps Script project: not exportable through Drive files.export (needs the Apps Script API); open it in Apps Script",
    "map": "Google My Maps map: Drive offers no export; open it in My Maps",
    "jam": "Jamboard: retired by Google; Drive offers no text export",
    "fusiontable": "Fusion Table: retired by Google; Drive offers no export",
}

# Export MIME type per rendition format.
EXPORT_MIME = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "md": "text/markdown", "txt": "text/plain", "csv": "text/csv", "pdf": "application/pdf",
    "svg": "image/svg+xml",
}

# Handler declared for a rendition format: the first of these names that the registry has.
DECLARE = {
    "docx": ("docx",), "xlsx": ("xlsx",), "pptx": ("pptx",), "pdf": ("pdf",),
    "md": ("markdown",), "txt": ("plaintext",), "csv": ("csv", "plaintext"),
    "svg": ("svg", "html", "plaintext"),
}

# Losses the adapter adds for a fallback rendition (handlers add their own from SPEC.losses).
LOSSES = {
    "export_degraded": "read from a fallback export, not the primary format",
    "doc_structure_partial": "header, footer and alt text come from the txt export, without their place in the document",
    "table_rows_split": "each table cell is on its own line (txt export)",
    "first_tab_only": "only the first tab was read (csv export): the other tabs are not searchable",
    "comments_not_read": "comments are not read",
    "slide_boundaries_lost": "slide boundaries are not marked (txt export)",
    "speaker_notes_lost": "speaker notes are not in a PDF export",
    "drawing_as_pdf": "read from the drawing's PDF export",
}


@dataclass(frozen=True)
class Step:
    formats: tuple[str, ...]           # one format, or ("md", "txt") read together
    via: str = "files.export"          # files.export | export-link
    losses: tuple[str, ...] = ()

    @property
    def format(self) -> str:
        return "+".join(self.formats)


# Google types whose exports carry no comments (measured: docx, md, txt, pdf of a Doc; pptx of Slides). A Sheet's
# xlsx has them. For these the comments come from Drive's comments.list, as their own "Comments:" part.
COMMENTS_FROM_API = frozenset({"document", "presentation", "drawing"})


def comments_text(comments: list[dict]) -> str:
    """Drive comments as text: each comment and each reply on its own line, in Drive's order; resolved ones too
    (the words were written), deleted ones not. Author names, dates and the quoted document text (already in the
    body) are never read."""
    out = []
    for c in comments:
        if c.get("deleted"):
            continue
        t = " ".join((c.get("content") or "").split())
        if t:
            out.append(t)
        for r in c.get("replies") or []:
            rt = " ".join((r.get("content") or "").split())
            if rt and not r.get("deleted"):
                out.append(rt)
    return "\n".join(out)


RECIPES: dict[str, list[Step]] = {
    "document": [Step(("docx",)), Step(("docx",), "export-link"),
                 Step(("md", "txt"), losses=("export_degraded", "doc_structure_partial")),
                 Step(("txt",), losses=("export_degraded", "table_rows_split"))],
    "spreadsheet": [Step(("xlsx",)), Step(("xlsx",), "export-link"),
                    Step(("csv",), losses=("export_degraded", "first_tab_only", "comments_not_read"))],
    "presentation": [Step(("pptx",)), Step(("pptx",), "export-link"),
                     Step(("txt",), losses=("export_degraded", "table_rows_split", "slide_boundaries_lost")),
                     Step(("pdf",), losses=("export_degraded", "speaker_notes_lost"))],
    "drawing": [Step(("svg",)), Step(("pdf",), losses=("export_degraded", "drawing_as_pdf"))],
}

EXT_LABEL = {".pdf": "PDF file", ".txt": "text file", ".md": "Markdown file", ".csv": "CSV file",
             ".docx": "Word file", ".xlsx": "Excel file", ".pptx": "PowerPoint file", ".jpg": "image",
             ".jpeg": "image", ".png": "image", ".html": "HTML file", ".eml": "email"}


def enc(name: str) -> str:
    """rclone's local encoding on Linux, as inventory.py applies it: "/" becomes U+FF0F; "." and ".." full-width."""
    name = name.replace("/", "／")
    if name in (".", ".."):
        name = name.replace(".", "．")
    return name


def native_type(mime: str) -> str | None:
    if not mime.startswith(G) or mime in (FOLDER, SHORTCUT):
        return None
    t = mime[len(G):]
    return "drive-sdk" if t.startswith("drive-sdk") else t


def type_label(nt: str | None, name: str = "") -> str:
    if nt is None:
        return EXT_LABEL.get(os.path.splitext(name)[1].lower(), "file")
    return TYPES.get(nt, (f"Google {nt} item",))[0]


def link_for(nt: str | None, fid: str) -> str:
    if nt is None:
        return FILE_LINK.format(id=fid)
    return TYPES.get(nt, (None, None, "https://drive.google.com/open?id={id}"))[2].format(id=fid)


def suffix_for(nt: str) -> str:
    return TYPES.get(nt, (None, ".g" + nt.replace("/", "_")))[1]


def declared_for(fmt: str, available) -> str | None:
    """The handler to declare for a rendition format: the first preferred name the registry has."""
    return next((n for n in DECLARE.get(fmt, ()) if n in available), None)


def unsupported_reason(nt: str, mime: str, item: dict) -> str:
    if nt == "drive-sdk":
        app = item.get("app_name") or (f"app {mime.rsplit('.', 1)[-1]}" if "." in mime[len(G):] else "app unknown")
        return f"Made with a third-party Drive app ({app}); Drive offers no export"
    return UNSUPPORTED.get(nt, f"{type_label(nt)}: Drive offers no export this store can read")


def recipe_for(nt: str | None) -> list[Step] | None:
    return RECIPES.get(nt) if nt else None


@dataclass
class Planned:
    id: str
    name: str
    path: str                                   # store path (what hits print; text/<path>.txt)
    kind: str                                   # native | file | shortcut
    label: str                                  # "Google Sheet", "PDF file"
    source: dict                                # the record's source block
    native_type: str | None = None              # of the item, or of the target for a shortcut
    recipe: list[Step] | None = None
    unsupported: tuple[str, str] | None = None  # (code, reason)
    failed: tuple[str, str] | None = None       # (code, message) known before any fetch: name_clash, not_on_disk
    corpus: str | None = None                   # path under corpus/ whose bytes are this item's
    corpus_format: str | None = None            # rclone mode: the export's format (from its extension)
    fetch_id: str = ""                          # ID to export (the target's for a shortcut)
    alias_of: str | None = None                 # shortcut whose target is in this store
    aliases: list[str] = field(default_factory=list)
    twins: int = 1                              # items that wanted this store path
    cache_key: str = ""                         # Drive folder path + Drive name, no suffix (LocalCacheFetcher)


def _dir(path: str) -> str:
    return path.rpartition("/")[0]


def _join(d: str, name: str) -> str:
    return f"{d}/{name}" if d else name


def _split_ext(base: str, nt: str | None) -> tuple[str, str]:
    if nt is not None:
        suf = suffix_for(nt)
        return base[: -len(suf)], suf
    stem, ext = os.path.splitext(base)
    return (stem, ext) if stem else (base, "")


def plan(drive: dict, corpus_files=None, mode: str = "rclone", md5_of: Callable[[str], str] | None = None,
         big_bytes: int = 0) -> list[Planned]:
    """One Planned per Drive item (folders excluded) in drive.json. corpus_files: paths under corpus/ (what rclone
    wrote); md5_of(corpus path) is asked only to tell same-named real files apart. mode: "rclone" or "byid"."""
    items = drive.get("items", [])
    on_disk = set(corpus_files or ())
    nfc_disk: dict[str, str] = {}
    for p in on_disk:
        nfc_disk.setdefault(unicodedata.normalize("NFC", p), p)
    folder_paths: dict[str, int] = {}
    for i in items:
        if i.get("kind", "").startswith("folder") and not i.get("skip"):
            folder_paths[i["path"]] = folder_paths.get(i["path"], 0) + 1
    dup_folders = {p for p, n in folder_paths.items() if n > 1}

    # One record per ID: an item listed under two parents (or reached through a folder shortcut) is one record;
    # the other paths are aliases. The primary path is the smallest, so the choice is stable.
    occ: dict[str, list[dict]] = {}
    for i in items:
        if not i.get("kind", "").startswith("folder"):
            occ.setdefault(i["id"], []).append(i)
    out: list[Planned] = []
    rclone_path: dict[str, str] = {}            # id -> where rclone would have written its bytes
    for fid, group in occ.items():
        group = sorted(group, key=lambda x: x.get("path", ""))
        i = group[0]
        mime = i.get("mime", "")
        is_sc = mime == SHORTCUT
        tmime = i.get("target_mime", "") if is_sc else mime
        nt = native_type(tmime)
        name = i.get("name")
        if name is None:                       # a drive.json item without a name (hand-written): from its path
            name = i.get("path", "").rpartition("/")[2]
            if nt and os.path.splitext(name)[1].lstrip(".") in EXPORT_MIME:
                name = os.path.splitext(name)[0]
        base = enc(name)
        d = i["dir"] if "dir" in i else _dir(i.get("path", ""))
        path = _join(d, base + (suffix_for(nt) if nt else ""))
        target = i.get("target") if is_sc else None
        rev = {"modified": i.get("modified") or None, "version": i.get("version"), "head_revision": i.get("head"),
               "md5": i.get("md5"), "size": i.get("size")}
        src = {"provider": PROVIDER, "kind": "shortcut" if is_sc else ("native" if nt else "file"),
               "native_type": nt, "mime": mime, "link": i.get("link") or link_for(nt, target or fid),
               "parents": sorted({x.get("parent") for x in group if x.get("parent")}),
               "shortcut_to": target, "created": i.get("created") or None, "rev": rev}
        if is_sc:
            src["target_mime"] = tmime
        if i.get("restricted"):
            src["download_restricted"] = True
        p = Planned(id=fid, name=name, path=path, kind=src["kind"], label=type_label(nt, base),
                    source=src, native_type=nt, fetch_id=target or fid, cache_key=_join(d, base))
        p.aliases = sorted({_join(x["dir"] if "dir" in x else _dir(x.get("path", "")), base + (suffix_for(nt) if nt else ""))
                            for x in group[1:]} - {path})
        skip = i.get("skip") or ""
        if is_sc and (not target or "dangling" in skip):
            p.unsupported = ("dangling_shortcut", "shortcut whose target is gone or not readable (dangling)")
        elif nt and recipe_for(nt) is None:
            p.unsupported = ("no_export", unsupported_reason(nt, tmime, i))
        elif nt:
            p.recipe = recipe_for(nt)
        if (nt is None or mode == "rclone") and not p.unsupported and i.get("path"):
            rp = i["path"]
            if nt is None or os.path.splitext(rp)[1].lstrip(".") in EXPORT_MIME:
                rclone_path[fid] = rp
        out.append(p)

    by_id = {p.id: p for p in out}
    # Shortcuts whose target is in this store are aliases of the target's record.
    for p in out:
        t = p.source.get("shortcut_to")
        if p.kind == "shortcut" and not p.unsupported and t in by_id and by_id[t].kind != "shortcut":
            p.alias_of = t
            p.recipe = None
            rclone_path.pop(p.id, None)
            by_id[t].aliases.append(p.path)

    # Who owns each file rclone wrote. Several items can want one disk name (twins; a Doc exported as clash.md
    # beside a real clash.md). A real file whose md5 matches wins; else the only Google file (exports have no
    # checksum); else nobody can tell, and every candidate is a name clash.
    owner: dict[str, str] = {}
    ambiguous: list[Planned] = []
    want: dict[str, list[Planned]] = {}
    for fid, rp in rclone_path.items():
        want.setdefault(unicodedata.normalize("NFC", rp), []).append(by_id[fid])
    for key, cands in want.items():
        disk = key if key in on_disk else nfc_disk.get(key)
        if disk is None:
            continue
        chosen = cands[0] if len(cands) == 1 else None
        if chosen is None:
            m = [c for c in cands if c.native_type is None and c.source["rev"].get("md5") and md5_of and md5_of(disk) == c.source["rev"]["md5"]]
            if not m:
                m = [c for c in cands if c.native_type is not None]
            chosen = m[0] if len(m) == 1 else None
        if chosen is not None:
            owner[chosen.id] = disk
        else:
            # The bytes are one of these items' and nobody can tell whose: keep them searchable as a local file.
            ambiguous.append(Planned(
                id=f"local:{disk}", name=disk.rpartition("/")[2], path=disk, kind="local", label=type_label(None, disk),
                source={"provider": "local", "kind": "local", "native_type": None, "mime": "", "link": None, "parents": [],
                        "shortcut_to": None, "created": None,
                        "rev": {"modified": None, "version": None, "head_revision": None, "md5": None, "size": None},
                        "note": f"the file of one of {len(cands)} same-named Drive items ({', '.join(c.id for c in cands)}); "
                                "which one cannot be told"},
                corpus=disk))
    for p in out:
        if p.unsupported or p.alias_of or p.id not in rclone_path:
            continue
        rp = rclone_path[p.id]
        if p.id in owner:
            p.corpus = owner[p.id]
            if p.native_type:
                p.corpus_format = os.path.splitext(rp)[1].lstrip(".").lower()
            continue
        n = len(want[unicodedata.normalize("NFC", rp)])
        disk_has = rp in on_disk or unicodedata.normalize("NFC", rp) in nfc_disk
        if n > 1 and disk_has:
            p.failed = ("name_clash", f"{n} Drive items share this name in one folder (disk name {rp!r}); the sync keeps one, and it is "
                                      "another item's or which one could not be told: readable once fetched by ID")
        elif n > 1:
            p.failed = ("name_clash", f"{n} Drive items share this name in one folder (disk name {rp!r}), and none of them is on the disk")
        elif any(rp[:k] in dup_folders for k in range(len(rp)) if rp[k] == "/"):
            p.failed = ("not_on_disk", "inside a folder whose name another folder next to it also has; the sync keeps only one of the two folders")
        elif rp.endswith(PARTIAL_SUFFIX):
            p.failed = ("not_on_disk", f"name ends in {PARTIAL_SUFFIX}, which the sync reserves for partial downloads")
        elif big_bytes and (p.source["rev"].get("size") or 0) > big_bytes:
            p.failed = ("not_on_disk", f"larger than {big_bytes // 1048576} MiB: fetched separately, a piece per sync, not complete yet")
        elif p.native_type:
            p.failed = ("export_missing", "no export on the disk: the sync's export failed for it (often Drive's 10 MB export limit) or has not run yet")
        else:
            p.failed = ("not_on_disk", "in Drive but not on the disk: not synced yet, or the last sync failed for it")
    for p in out:
        if p.native_type and mode == "rclone" and not p.unsupported and not p.alias_of and p.id not in rclone_path:
            p.failed = ("export_missing", "the sync exports no format of this type (see --drive-export-formats)")

    # The twin rule on store paths.
    groups: dict[str, list[Planned]] = {}
    for p in out:
        groups.setdefault(unicodedata.normalize("NFC", p.path), []).append(p)
    for g in groups.values():
        if len(g) < 2:
            continue
        # A real file that owns the disk file at this very path keeps it (rclone's choice, until fetch by ID).
        g.sort(key=lambda p: (0 if (p.native_type is None and p.corpus == p.path) else 1,
                              p.source.get("created") or "~", p.id))
        rest = g[1:]
        n = 8
        while n < 64 and len({p.id[:n] for p in rest}) < len(rest):
            n += 4
        for p in g:
            p.twins = len(g)
        for p in rest:
            stem, ext = _split_ext(p.path.rpartition("/")[2], p.native_type)
            p.path = _join(_dir(p.path), f"{stem}~{p.id[:n]}{ext}")
    return out + ambiguous


# ---------------------------------------------------------------- fetching

class FetchError(Exception):
    """code: too_large (Drive refused for size: move to the next step), unavailable (this fetcher cannot supply the
    step: move on), server_error (5xx after retries: move on), not_exportable, rate_limited, error (stop)."""

    MOVE_ON = ("too_large", "unavailable", "server_error")

    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code, self.message = code, message


class Fetcher(Protocol):
    def fetch(self, p: Planned, fmt: str, via: str, dest: Path) -> dict:
        """Write the rendition's bytes to dest; return {"bytes": n}, optionally {"format": actual format} when the
        bytes are of another format than asked and {"via": how} to record. Raise FetchError on failure."""

    # Optional: comments(fetch_id) -> [{"content", "deleted", "replies": [...]}], raising FetchError. A fetcher
    # without it (rclone, local caches) leaves comments of COMMENTS_FROM_API types out, with the loss recorded.


class LocalCacheFetcher:
    """Cached exports laid out as <root>/<fmt>/<Drive folder path>/<Drive name>.<fmt>, each with a JSON file beside it
    (<file>.json: {"ok": true, "bytes": n} or {"ok": false, "reason": "exportSizeLimitExceeded"}). Export-link
    renditions, if cached, live under <root>/<fmt>@export-link/. <root>/by-id/<id>.<fmt>[@<via>] (and .json), if
    present, is looked at first: the layout that cannot collide. A cache laid out by name holds one export for
    twins; `claims` (cache key -> item ID) says whose export a shared cache file is; other IDs get unavailable."""

    REASONS = {"exportSizeLimitExceeded": "too_large", "fileNotExportable": "not_exportable",
               "badRequest": "not_exportable", "userRateLimitExceeded": "rate_limited", "rateLimitExceeded": "rate_limited"}

    def __init__(self, root: str | os.PathLike, claims: dict[str, str] | None = None):
        self.root = Path(root)
        self.claims = claims or {}

    def fetch(self, p: Planned, fmt: str, via: str, dest: Path) -> dict:
        sub = fmt if via == "files.export" else f"{fmt}@{via}"
        byid = self.root / "by-id" / (f"{p.fetch_id}.{sub}")
        if byid.is_file() or byid.with_name(byid.name + ".json").exists():
            return self._copy(byid, dest, sub)
        key = p.cache_key
        owner = self.claims.get(key)
        if owner is not None and owner != p.id:
            raise FetchError("unavailable", f"the cached export under this name is another item's ({owner[:8]}...)")
        return self._copy(self.root / sub / f"{key}.{fmt}", dest, sub)

    def _copy(self, f: Path, dest: Path, sub: str) -> dict:
        meta = f.with_name(f.name + ".json")
        if meta.exists():
            m = json.loads(meta.read_text())
            if not m.get("ok", True):
                r = m.get("reason") or ""
                raise FetchError(self.REASONS.get(r, "server_error" if (m.get("status") or 0) >= 500 else "error"), r)
        if not f.is_file():
            raise FetchError("unavailable", f"no {sub} export in the cache")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, dest)
        return {"bytes": dest.stat().st_size}


class DriveApiFetcher:
    """Exports Google files by Drive ID through the Drive API. Runs inside the Archil exec VM, which holds no
    credential: the Worker's egress policy adds the Bearer token for www.googleapis.com and docs.google.com
    (folders.ts). Off the VM a token can be given in the environment as DRIVE2DISK_BEARER for testing.

    - via files.export: GET /drive/v3/files/{fetch_id}/export?mimeType=... (Drive caps the output at about 10 MB).
    - via export-link: files.get(fields=exportLinks) once per item, then GET the link for the format.
    Refusals: 403 exportSizeLimitExceeded -> too_large (the recipe moves to its next step); 403 fileNotExportable,
    400 -> not_exportable; 404 -> not_found; 403/429 rate limits -> retried with backoff and jitter (1, 2, 4 ... 32 s),
    then rate_limited; 5xx and network errors -> retried 4 times, then server_error (moves on).
    At most `concurrency` exports run at once (3: Drive's per-user export rate, measured 250-700 ms each)."""

    API = "https://www.googleapis.com/drive/v3/files"
    RATE = ("userRateLimitExceeded", "rateLimitExceeded", "sharingRateLimitExceeded")
    CHUNK = 1 << 16

    def __init__(self, concurrency: int = 3, timeout: float = 120, opener=None, sleep=time.sleep, max_rate_waits: int = 6):
        self.sem = threading.BoundedSemaphore(concurrency)
        self.timeout = timeout
        self.open = opener or urllib.request.urlopen
        self.sleep = sleep
        self.max_rate_waits = max_rate_waits
        self.links: dict[str, dict] = {}
        self.stats = {"calls": 0, "retries": 0, "rate_waits": 0, "server_retries": 0, "bytes": 0}
        self._lock = threading.Lock()

    def _request(self, url: str) -> urllib.request.Request:
        req = urllib.request.Request(url, headers={"User-Agent": "drive2disk"})
        tok = os.environ.get("DRIVE2DISK_BEARER")
        if tok:
            req.add_header("Authorization", f"Bearer {tok}")
        return req

    @staticmethod
    def _reason(body: bytes) -> tuple[str, str]:
        try:
            e = json.loads(body.decode("utf-8", "replace")).get("error", {})
            errs = e.get("errors") or [{}]
            return errs[0].get("reason") or e.get("status") or "", (e.get("message") or "")[:200]
        except (ValueError, AttributeError):
            t = body[:2000].decode("utf-8", "replace")
            if "<html" in t.lower() or "<!doctype" in t.lower():      # Google's front end answers some refusals with a page
                m = re.search(r"<title>([^<]{0,120})</title>", t, re.I)
                return "", f"HTML error page{': ' + m.group(1).strip() if m else ''}"
            return "", t[:200]

    def _get(self, url: str, dest: Path | None) -> bytes | int:
        """GET with retries. With dest: streams the body to dest and returns its size; else returns the body."""
        rate_waits = server_tries = 0
        while True:
            with self._lock:
                self.stats["calls"] += 1
            try:
                with self.open(self._request(url), timeout=self.timeout) as r:
                    if dest is None:
                        return r.read()
                    tmp = dest.with_name(dest.name + ".tmp")
                    n = 0
                    with open(tmp, "wb") as f:
                        while True:
                            b = r.read(self.CHUNK)
                            if not b:
                                break
                            f.write(b)
                            n += len(b)
                    tmp.replace(dest)
                    with self._lock:
                        self.stats["bytes"] += n
                    return n
            except urllib.error.HTTPError as e:
                status, (reason, msg) = e.code, self._reason(e.read() or b"")
                if status in (403, 429) and (reason in self.RATE or status == 429):
                    if rate_waits >= self.max_rate_waits:
                        raise FetchError("rate_limited", f"{status} {reason}: {msg}")
                    self._backoff(rate_waits, "rate_waits")
                    rate_waits += 1
                    continue
                if status >= 500:
                    if server_tries >= 4:
                        raise FetchError("server_error", f"{status} {reason}: {msg}")
                    self._backoff(server_tries, "server_retries")
                    server_tries += 1
                    continue
                if reason == "exportSizeLimitExceeded" or status == 413:   # from the VM, Drive's size refusal arrived as 413
                    raise FetchError("too_large", msg or reason or "HTTP 413")
                if reason == "fileNotExportable" or status == 400:
                    raise FetchError("not_exportable", f"{status} {reason}: {msg}")
                if status == 404:
                    raise FetchError("not_found", msg or "file not found (deleted, or no longer shared)")
                raise FetchError("error", f"{status} {reason}: {msg}")
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                if server_tries >= 4:
                    raise FetchError("server_error", f"network: {e}")
                self._backoff(server_tries, "server_retries")
                server_tries += 1

    def _backoff(self, n: int, kind: str) -> None:
        with self._lock:
            self.stats["retries"] += 1
            self.stats[kind] += 1
        self.sleep(min(32, 2 ** n) * (0.5 + random.random() / 2))

    def _export_links(self, fid: str) -> dict:
        if fid not in self.links:
            q = urllib.parse.urlencode({"fields": "exportLinks", "supportsAllDrives": "true"})
            body = self._get(f"{self.API}/{urllib.parse.quote(fid)}?{q}", None)
            self.links[fid] = json.loads(body).get("exportLinks") or {}
        return self.links[fid]

    def fetch(self, p: Planned, fmt: str, via: str, dest: Path) -> dict:
        mime = EXPORT_MIME.get(fmt)
        if not mime:
            raise FetchError("unavailable", f"no export type for {fmt}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self.sem:
            if via == "files.export":
                url = f"{self.API}/{urllib.parse.quote(p.fetch_id)}/export?" + urllib.parse.urlencode({"mimeType": mime})
            elif via == "export-link":
                url = self._export_links(p.fetch_id).get(mime)
                if not url:
                    raise FetchError("unavailable", f"Drive offers no export link for {fmt}")
            else:
                raise FetchError("unavailable", f"this fetcher has no route {via!r}")
            t0 = time.monotonic()
            n = self._get(url, dest)
        return {"bytes": n, "ms": int((time.monotonic() - t0) * 1000)}


    def comments(self, fetch_id: str) -> list[dict]:
        """Every comment of a file with its replies (comments.list, 100 a page). Raises FetchError."""
        out, token = [], None
        fields = "nextPageToken,comments(content,deleted,resolved,replies(content,deleted))"
        with self.sem:
            while True:
                q = {"fields": fields, "pageSize": "100", "includeDeleted": "false"}
                if token:
                    q["pageToken"] = token
                body = self._get(f"{self.API}/{urllib.parse.quote(fetch_id)}/comments?" + urllib.parse.urlencode(q), None)
                j = json.loads(body)
                out += j.get("comments") or []
                token = j.get("nextPageToken")
                if not token:
                    return out


def fetch_renditions(p: Planned, fetcher: Fetcher, dest_dir: Path, start: int = 0) -> dict:
    """Walk p's recipe from step `start`. Returns {"ok": True, "step": i, "files": {fmt: path}, "formats": {fmt:
    actual fmt}, "tried": [...]} or {"ok": False, "code", "message", "tried"}."""
    tried = []
    steps = p.recipe or []
    for i in range(min(start, max(len(steps) - 1, 0)), len(steps)):
        s = steps[i]
        files, fmts, err, via = {}, {}, None, None
        for fmt in s.formats:
            dest = dest_dir / f"{p.id}.{fmt}.part"
            try:
                meta = fetcher.fetch(p, fmt, s.via, dest)
            except FetchError as e:
                err = e
                dest.unlink(missing_ok=True)
                break
            files[fmt], fmts[fmt] = dest, meta.get("format") or fmt
            via = meta.get("via") or via
        if err is None:
            return {"ok": True, "step": i, "files": files, "formats": fmts, "tried": tried, "via": via or s.via}
        for f in files.values():
            f.unlink(missing_ok=True)
        tried.append({"format": s.format, "via": s.via, "error": err.code, "message": err.message[:200]})
        if err.code not in FetchError.MOVE_ON:
            return {"ok": False, "code": err.code, "message": err.message, "tried": tried}
    codes = {t["error"] for t in tried}
    code = "export_too_large" if "too_large" in codes else "not_fetched"
    return {"ok": False, "code": code, "message": "; ".join(f"{t['format']} ({t['via']}): {t['error']}" for t in tried), "tried": tried}


def combine_md_txt(md: str, txt: str) -> str:
    """Doc fallback step 3: the md export gives body and tables as rows; lines of the txt export that the md does
    not contain (header, footer, alt text) are added at the end, without their place."""
    seen = {" ".join(l.split()).casefold() for l in md.splitlines() if l.strip()}
    flat = " ".join(md.split()).casefold()
    extra = [l.strip() for l in txt.splitlines() if l.strip() and " ".join(l.split()).casefold() not in seen
             and " ".join(l.split()).casefold() not in flat]
    if not extra:
        return md
    return md.rstrip("\n") + "\n\f\nAlso in the document (from the txt export; position unknown)\n" + "\n".join(extra)


def fallback_reason(tried: list[dict]) -> str | None:
    if not tried:
        return None
    words = {"too_large": "refused: too large", "unavailable": "not available", "server_error": "server error"}
    return "; ".join(f"{t['format']} by {t['via']} {words.get(t['error'], t['error'])}" for t in tried)


def maybe_changed(p: Planned, rec: dict | None) -> str | None:
    """The cheap gate before any fetch. None: nothing to do. Else why: new, retry, changed, renamed."""
    if rec is None:
        return "new"
    if rec.get("state") != "ok":
        return "retry"
    old = (rec.get("source") or {}).get("rev") or {}
    new = p.source["rev"]
    if p.native_type is not None:
        # modifiedTime, not version: a view bumps version (gap 18); an export changes neither.
        if not new.get("modified") or old.get("modified") != new.get("modified"):
            return "changed"
    else:
        for k in ("md5", "head_revision", "size"):
            if new.get(k) is not None and old.get(k) is not None and new[k] != old[k]:
                return "changed"
    if rec.get("path") != p.path:
        return "renamed"
    return None
