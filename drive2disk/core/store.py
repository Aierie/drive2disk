"""Manifest v2, the text pack, atomic writes (HANDLERS.md, section 5).

One record per provider item, keyed by `id`, one JSON line each:

  {"v": 2, "id", "path", "name", "aliases": [],
   "source":    {provider, kind, native_type, mime, link, parents, shortcut_to, created,
                 rev: {modified, version, head_revision, md5, size}, [download_restricted], [twins]},
   "rendition": {format, via, file | files, bytes, fetched_at, fallback_reason, tried, degraded},
   "local":     {size, mtime_ns, md5}                (bytes under corpus/: real files, rclone-mode exports)
   "content":   {handler, method, text_sha, text_chars, text_changed_at, parts, losses, warnings, stats, [alias_of]},
   "state":     "ok" | "pending" | "unsupported" | "failed",
   "pending":   {why, since} | null,  "error": {code, message, tried?} | null,  "checked_at",
   # flat fields kept for v1 readers (extract.sh, eval scripts): derived from the blocks
   "text": method | "none" | "pending",  "drive_id",  "modified"}

`kind` is native, file, shortcut, or local (a file on the disk that no Drive item explains: id "local:<path>").
`state` "ok" is HANDLERS.md's "fresh": the text is from the revision in source.rev, by content.handler.

A v1 manifest (one record per disk path, `v` = EXTRACT_VERSION) is read and upgraded in memory. A v1 record with
v: 2 and no handler fingerprint was made by today's extractors, i.e. by "<handler>@1" with every shared module @1;
the runner resolves LEGACY to that fingerprint, so an upgrade run re-extracts nothing.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path

V = 2
LEGACY = "legacy@v2"          # content.handler of an upgraded v1 record made before fingerprints were recorded
V1_EXTRACT_VERSION = 2


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def text_sha(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def is_v2(r: dict) -> bool:
    return "source" in r and "id" in r


def legacy_fingerprint(name: str, helpers_of=None) -> str:
    """The fingerprint today's extractor would have had: every component at version 1."""
    if helpers_of is None:
        import handlers
        helpers_of = lambda n: handlers.handlers()[n].SPEC.uses
    return "+".join([f"{name}@1"] + [f"{u}@1" for u in helpers_of(name)])


def upgrade(r: dict) -> dict:
    """A v1 record as a v2 record. Nothing is re-read: identity fields that v1 did not keep are null."""
    if is_v2(r):
        return r
    path = r["path"]
    did = r.get("drive_id") or ""
    method = r.get("text", "none")
    pending = method == "pending"
    handler = r.get("handler")
    if not handler and r.get("v") == V1_EXTRACT_VERSION and not pending:
        handler = LEGACY                       # made by today's extractors: resolved to "<handler>@1" by the runner
    stats = {k: r[k] for k in ("pages", "ocr_pages", "deferred") if k in r}
    ext = os.path.splitext(path)[1].lstrip(".").lower()
    rec = {
        "v": V, "id": did or f"local:{path}", "path": path, "name": os.path.basename(path), "aliases": [],
        "source": {"provider": "gdrive" if did else "local", "kind": "file" if did else "local", "native_type": None,
                   "mime": r.get("mime") or "", "link": f"https://drive.google.com/file/d/{did}/view" if did else None,
                   "parents": [], "shortcut_to": None, "created": r.get("created"),
                   "rev": {"modified": None, "version": None, "head_revision": None, "md5": None, "size": None}},
        "rendition": {"format": ext, "via": "rclone", "file": f"corpus/{path}", "bytes": r.get("size"),
                      "fetched_at": None, "fallback_reason": None},
        "local": {"size": r.get("size"), "mtime_ns": r.get("mtime_ns"), "md5": r.get("md5")},
        "content": None if pending else {
            "handler": handler, "method": method, "text_sha": None, "text_chars": r.get("text_chars"),
            "text_changed_at": r.get("extracted_at"), "parts": None, "losses": r.get("losses", []),
            "warnings": r.get("warnings", []), "stats": stats},
        "state": "pending" if pending else ("failed" if r.get("error") else ("unsupported" if method == "none" else "ok")),
        "pending": {"why": "new", "since": None} if pending else None,
        "error": {"code": "extract_error", "message": r["error"]} if r.get("error") else
                 ({"code": "no_handler", "message": "no handler reads this format; its name is still searchable"} if method == "none" and not pending else None),
        "checked_at": r.get("extracted_at"), "upgraded_from": 1,
    }
    if not pending and r.get("v") != V1_EXTRACT_VERSION:   # made by an older extractor: re-read, keep the text meanwhile
        rec.update(state="pending", pending={"why": "handler", "since": None}, error=None)
    return flat(rec, modified=r.get("modified"))


def flat(rec: dict, modified: str | None = None) -> dict:
    """Refresh the flat v1-compatible fields from the blocks."""
    c = rec.get("content") or {}
    if rec["state"] == "pending" and not c.get("text_sha") and not (c.get("method") and c.get("text_chars") is not None):
        rec["text"] = "pending"
    elif rec["state"] == "unsupported" or not c or c.get("alias_of"):
        rec["text"] = "none"
    else:
        rec["text"] = c.get("method") or "none"
    rec["drive_id"] = "" if rec["id"].startswith("local:") else rec["id"]
    rev = (rec.get("source") or {}).get("rev") or {}
    rec["modified"] = rev.get("modified") or modified or rec.get("modified") or ""
    return rec


def has_text(rec: dict) -> bool:
    """Searchable: a record with text from some revision (ok, or pending/failed keeping the previous text)."""
    c = rec.get("content") or {}
    return rec.get("state") != "unsupported" and not c.get("alias_of") and c.get("method") not in (None, "none") \
        and bool(c.get("text_sha") or c.get("text_chars") is not None)


def load_manifest(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [upgrade(json.loads(l)) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def write_atomic(path: Path, data: str) -> None:
    tmp = path.with_name("." + path.name + ".tmp")
    tmp.write_text(data, encoding="utf-8")
    tmp.replace(path)


def manifest_text(recs: list[dict]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs)


def generation(manifest_bytes: bytes) -> str:
    """The manifest's generation: a hash of its bytes. The sync service tells readers which one it published
    (service.json store_gen), so a reader can tell the published store from an older one its mount still shows."""
    return hashlib.sha256(manifest_bytes).hexdigest()[:16]


def text_generation(recs: list[dict]) -> str:
    """Which text the records name: a hash of (id, text_sha) for every record with text. The pack carries the one it
    was written for, so records and pack read at different moments of a publish are seen not to match. A change
    of metadata only (a rename, a new modified time) keeps it, so the pack is not rewritten for one."""
    h = hashlib.sha256()
    for i, sha in sorted((r["id"], (r.get("content") or {}).get("text_sha") or "") for r in recs if has_text(r)):
        h.update(f"{i}\t{sha}\n".encode("utf-8"))
    return h.hexdigest()[:16]


def write_manifest(path: Path, recs: list[dict]) -> None:
    write_atomic(path, manifest_text(recs))


def load_pack(path: Path) -> tuple[int, dict]:
    """(version, files). v1 packs are keyed by path, v2 packs by record id."""
    if not path.exists():
        return 0, {}
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return 0, {}
    return d.get("v", 1), d.get("files", {})


def load_pack_doc(path: Path) -> dict | None:
    """The whole pack (v, gen, files), or None when it is missing or unreadable (being replaced)."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None


def write_pack(path: Path, files: dict, gen: str | None = None) -> None:
    write_atomic(path, json.dumps({"v": V, "gen": gen, "files": files}, ensure_ascii=False))


def parts_summary(parts) -> list:
    """[[kind, label, first line]] for the text core.types.render makes from these parts."""
    if not parts:
        return []
    if len(parts) == 1 and not parts[0].label:
        return [[parts[0].kind, "", 1]]
    out, line = [], 1
    for p in parts:
        t = p.text.strip("\n")
        block = f"{p.label}\n{t}" if p.label else t
        if not block.strip():
            continue
        out.append([p.kind, p.label, line])
        line += block.count("\n") + 2
    return out


def part_at(rec: dict, line: int) -> str | None:
    parts = (rec.get("content") or {}).get("parts") or []
    lab = None
    for kind, label, first in parts:
        if first <= line:
            lab = label or (kind if kind != "body" else None)
    return lab


# Words for loss codes: the adapter's (sources/gdrive.LOSSES) and each handler's SPEC.losses.
def loss_words(code: str) -> str:
    try:
        from sources import gdrive
        if code in gdrive.LOSSES:
            return gdrive.LOSSES[code]
    except ImportError:
        pass
    try:
        import handlers
        for h in handlers.handlers().values():
            if code in h.SPEC.losses:
                return h.SPEC.losses[code]
    except Exception:
        pass
    return code.replace("_", " ")


def identity_line(rec: dict) -> str | None:
    """Compact identity for a search hit: '[Google Sheet, exported as xlsx, id 1AbCdEfG..., <live link>]'.
    None for a local file with no Drive item (the line would say nothing new)."""
    src = rec.get("source") or {}
    if src.get("provider") != "gdrive":
        return None
    from sources import gdrive
    nt = src.get("native_type")
    label = gdrive.type_label(nt, rec.get("name", ""))
    if src.get("kind") == "shortcut":
        label = f"shortcut to a {label}" if nt else "shortcut"
    bits = [label]
    rd = rec.get("rendition") or {}
    if nt and rd.get("format"):
        via = rd.get("via")
        how = f"exported as {rd['format']}" + (" by the sync" if via == "rclone" else "" if via in ("files.export", None) else f" via {via}")
        if rd.get("degraded"):
            how += f" (fallback; {rd.get('fallback_reason')})"
        bits.append(how)
    if (src.get("twins") or 1) > 1:
        bits.append(f"one of {src['twins']} items named {rec.get('name')!r} in this folder")
    if src.get("download_restricted"):
        bits.append("download disabled for viewers")
    rid = rec.get("id", "")
    bits.append(f"id {rid[:10]}..." if len(rid) > 13 else f"id {rid}")
    if src.get("link"):
        bits.append(src["link"])
    return "[" + ", ".join(bits) + "]"
