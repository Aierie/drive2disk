"""One extraction pass that writes manifest v2 (HANDLERS.md steps 4 and 7). The runner phases of step 6 (cheap
first, OCR deferred, checkpoints) wrap this; until then it is what `drive2disk extract` runs.

Per item, cheapest decision first:
  - unsupported (Form, Site, Apps Script, third-party, dangling shortcut): a record with the reason, no bytes;
  - shortcut to an item in this store: an alias record, no bytes;
  - bytes under corpus/ (real files; Google files exported by the sync in rclone mode): unchanged size and mtime
    and an unchanged handler fingerprint keep the record; else the handler runs;
  - Google file fetched by ID (byid mode): an unchanged modifiedTime keeps the record without a fetch (a
    changed fingerprint re-reads renditions/ with no fetch); else the recipe is walked through the fetcher. A
    fetched rendition whose text hash equals the record's keeps its text: only rev, fetched_at and checked_at
    move, the text file and the pack entry are not rewritten.
The runner is the only writer of manifest.jsonl, text.pack.json, text/ and renditions/.
"""
from __future__ import annotations

import json
import mimetypes
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import handlers
from core import store as st
from core.types import Ctx, Input
from sources import gdrive


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

ORIGIN = {"rclone": "gdrive-export", "files.export": "gdrive-export", "export-link": "gdrive-export"}


def extract_path(path: Path, declared: str | None = None, mime: str = "", origin: str = "upload") -> dict:
    """Run the registry on one file: {text, method, handler, name, parts, losses, warnings, stats} or with error."""
    src = Input(path=str(path), ext=path.suffix.lower(), mime=mime, origin=origin, declared=declared)
    name = None
    try:
        name = handlers.select(src)
        if name is None:
            return {"text": "", "method": "none", "handler": None, "name": None}
        res = handlers.handlers()[name].extract(src, Ctx())
    except Exception as e:                       # one unreadable file must not stop the run
        return {"text": "", "method": "none", "handler": handlers.fingerprint(name) if name else None, "name": name,
                "error": f"{type(e).__name__}: {e}"[:300]}
    stats = dict(res.stats)
    if res.deferred:
        stats["deferred"] = res.deferred
    return {"text": res.text(), "method": res.method, "handler": handlers.fingerprint(name), "name": name,
            "parts": st.parts_summary(res.parts), "losses": list(res.losses), "warnings": list(res.warnings), "stats": stats}


def _fp_names(fp: str | None) -> list[str]:
    return [x.split("@")[0] for x in (fp or "").split(",") if x]


class Pass:
    def __init__(self, root: Path, fetcher=None, force=False, budget=None, workers=None, full=False):
        self.root = Path(root)
        self.corpus = self.root / "corpus"
        self.text = self.root / "text"
        self.rend = self.root / "renditions"
        self.fetcher = fetcher
        self.mode = "byid" if fetcher is not None else "rclone"
        self.force, self.full, self.workers = force, full, workers
        self.deadline = time.monotonic() + budget if budget is not None else None
        self.manifest_path = self.root / "manifest.jsonl"
        self.pack_path = self.root / "text.pack.json"
        self.state_path = self.root / "state.json"
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}
        self.handler_set = sorted(handlers.fingerprint(n) for n in handlers.handlers())
        self.reselect = self.state.get("handler_set") != self.handler_set
        self.available = set(handlers.handlers())

    # ------------------------------------------------------------ inputs
    def planned(self, files: list[str]) -> tuple[list[gdrive.Planned], dict]:
        dj = self.root / "drive.json"
        listing = {}
        lp = self.root / "listing.json"
        if lp.exists():
            listing = {e["Path"]: e for e in json.loads(lp.read_text() or "[]")}
        info = {"source": None, "listed_at": None, "drive_files": None}
        out: list[gdrive.Planned] = []
        claimed: set[str] = set()
        leftovers: set[str] = set()
        if dj.exists():
            d = json.loads(dj.read_text())
            info.update(source="drive.json", listed_at=d.get("listed_at"),
                        drive_files=sum(1 for i in d.get("items", []) if not i.get("kind", "").startswith("folder")))
            md5s: dict[str, str] = {}

            def md5_of(rel: str) -> str:
                if rel not in md5s:
                    import hashlib
                    md5s[rel] = hashlib.md5((self.corpus / rel).read_bytes()).hexdigest()
                return md5s[rel]

            big = (self.state.get("big_mb") or 0) * 1048576
            out = gdrive.plan(d, files, self.mode, md5_of, big)
            claimed = {p.corpus for p in out if p.corpus}
            if self.mode == "byid":       # exports a previous rclone sync left in corpus/: not this store's bytes now
                leftovers = {i["path"] for i in d.get("items", []) if i.get("kind") == "google" and i.get("path")}
        else:
            info["source"] = "listing.json" if listing else None
        extra = []
        for rel in files:
            if rel in claimed or rel in leftovers:
                continue
            li = listing.get(rel, {})
            did = li.get("ID") or ""
            extra.append(rel)
            out.append(gdrive.Planned(
                id=did or f"local:{rel}", name=rel.rpartition("/")[2], path=rel, kind="file" if did else "local",
                label=gdrive.type_label(None, rel),
                source={"provider": "gdrive" if did else "local", "kind": "file" if did else "local", "native_type": None,
                        "mime": li.get("MimeType") or mimetypes.guess_type(rel)[0] or "",
                        "link": gdrive.FILE_LINK.format(id=did) if did else None, "parents": [], "shortcut_to": None,
                        "created": (li.get("Metadata") or {}).get("btime"),
                        "rev": {"modified": li.get("ModTime"), "version": None, "head_revision": None,
                                "md5": (li.get("Hashes") or {}).get("md5") or (li.get("Hashes") or {}).get("MD5"),
                                "size": li.get("Size")}},
                corpus=rel))
        info["extra_on_disk"] = sorted(extra) if dj.exists() else []
        return out, info

    # ------------------------------------------------------------ helpers
    def old_text(self, prev: dict) -> str | None:
        if prev["id"] in self.old_pack and self.pack_v >= 2:
            return self.old_pack[prev["id"]]
        if self.pack_v == 1 and prev["path"] in self.old_pack:
            return self.old_pack[prev["path"]]
        tp = self.text / (prev["path"] + ".txt")
        return tp.read_text(encoding="utf-8", errors="replace") if tp.exists() else None

    def handler_stale(self, content: dict | None, files: list[Path], declared: list[str | None]) -> tuple[bool, dict | None]:
        """Is the text in `content` from a handler other than the one that would read these files now? Returns
        (stale, content with a LEGACY fingerprint resolved)."""
        if content is None:
            return True, content
        if (content.get("stats") or {}).get("deferred"):   # the handler was waiting for a tool: try again
            return True, content
        fp = content.get("handler")
        if fp == st.LEGACY:
            names = [handlers.select(Input(path=str(f), ext=f.suffix.lower(), declared=dc)) for f, dc in zip(files, declared)]
            if all(n is None for n in names):
                return content.get("method") not in (None, "none"), content
            fp = ",".join(st.legacy_fingerprint(n) for n in names if n)
            content = {**content, "handler": fp}
        names = _fp_names(fp)
        if fp is None:                           # no handler read it last time: does one now?
            if not self.reselect:
                return False, content
            return any(handlers.select(Input(path=str(f), ext=f.suffix.lower(), declared=dc)) for f, dc in zip(files, declared)), content
        if self.reselect and len(names) == len(files):
            now = [handlers.select(Input(path=str(f), ext=f.suffix.lower(), declared=dc)) for f, dc in zip(files, declared)]
            if now != names:
                return True, content
        cur = ",".join(handlers.fingerprint(n) if n in self.available else "?" for n in names)
        return cur != fp, content

    def base(self, p: gdrive.Planned, prev: dict | None) -> dict:
        src = dict(p.source)
        if p.twins > 1:
            src["twins"] = p.twins
        return {"v": st.V, "id": p.id, "path": p.path, "name": p.name, "aliases": sorted(p.aliases), "source": src,
                "rendition": None, "content": None, "state": "ok", "pending": None, "error": None, "checked_at": st.now()}

    def keep_prev_text(self, rec: dict, prev: dict | None) -> None:
        if prev and st.has_text(prev):
            rec["content"], rec["rendition"] = prev.get("content"), prev.get("rendition")
            if prev.get("local"):
                rec["local"] = prev["local"]

    def content_of(self, ex: dict, prev: dict | None, extra_losses=()) -> tuple[dict, str, bool]:
        text = ex["text"]
        sha = st.text_sha(text)
        old_sha = ((prev or {}).get("content") or {}).get("text_sha")
        if prev and old_sha is None and st.has_text(prev):
            ot = self.old_text(prev)
            old_sha = st.text_sha(ot) if ot is not None else None
        same = old_sha == sha
        c = {"handler": ex.get("handler"), "method": ex["method"], "text_sha": sha, "text_chars": len(text),
             "text_changed_at": (prev["content"].get("text_changed_at") if same else None) or st.now(),
             "parts": ex.get("parts") or [], "losses": list(dict.fromkeys(list(extra_losses) + ex.get("losses", []))),
             "warnings": ex.get("warnings", []), "stats": ex.get("stats", {})}
        return c, text, not same

    # ------------------------------------------------------------ one item
    PROGRESS_EVERY = 5.0

    def tracked(self, total: int):
        """self.one, writing extract-progress.json every PROGRESS_EVERY seconds while the pass runs, and at its end: how many of
        the planned records are done (read, unchanged or skipped), how many were read, how many were left pending for
        the next run. The sync service reads it during a long extraction step, so its progress does not wait for the
        step to end."""
        path, lock = self.root / "extract-progress.json", threading.Lock()
        c = {"files": total, "done": 0, "read": 0, "pending": 0, "waiting": 0, "started_at": _now(), "updated_at": None}

        def write(final=False):
            c["updated_at"], c["final"] = _now(), final
            tmp = path.with_name(".extract-progress.json.tmp")
            try:
                tmp.write_text(json.dumps(c)); tmp.replace(path)
            except OSError:
                pass

        stop = threading.Event()
        write(final=not total)
        if not total:
            stop.set()

        def ticker():                       # the latest counts every PROGRESS_EVERY seconds, whatever finishes when
            while not stop.wait(self.PROGRESS_EVERY):
                with lock:
                    if c["done"] + c["pending"] + c["waiting"] < total:
                        write()
        threading.Thread(target=ticker, daemon=True).start()

        def run(p):
            try:
                out = self.one(p)
            except BaseException:
                stop.set()
                raise
            with lock:
                o = out[2]
                deferred = ((out[0].get("content") or {}).get("stats") or {}).get("deferred")
                c["pending" if o == "pending" else "waiting" if deferred else "done"] += 1
                c["read"] += o in ("extracted", "fetched")
                if c["done"] + c["pending"] + c["waiting"] == total:
                    stop.set()
                    write(final=True)
            return out
        return run

    def one(self, p: gdrive.Planned) -> tuple[dict, str | None, str, dict | None]:
        """(record, text if it changed else None, outcome, previous record)."""
        prev = self.prev.get(p.id)
        if prev is None and p.corpus:
            prev = self.prev_by_file.get(f"corpus/{p.corpus}")
        return (*self._one(p, prev), prev)

    def _one(self, p: gdrive.Planned, prev: dict | None) -> tuple[dict, str | None, str]:
        rec = self.base(p, prev)
        if p.unsupported:
            rec.update(state="unsupported", error={"code": p.unsupported[0], "message": p.unsupported[1]})
            return st.flat(rec), None, "unsupported"
        if p.alias_of:
            rec["content"] = {"alias_of": p.alias_of}
            return st.flat(rec), None, "alias"
        if p.corpus:
            return self.from_corpus(p, prev, rec)
        if p.failed:
            self.keep_prev_text(rec, prev)
            rec.update(state="failed", error={"code": p.failed[0], "message": p.failed[1]})
            return st.flat(rec), None, "failed"
        return self.from_export(p, prev, rec)

    def from_corpus(self, p, prev, rec):
        f = self.corpus / p.corpus
        try:
            s = f.stat()
        except FileNotFoundError:
            self.keep_prev_text(rec, prev)
            rec.update(state="pending", pending={"why": "retry", "since": st.now()},
                       error={"code": "vanished", "message": "file disappeared during extraction"})
            return st.flat(rec), None, "pending"
        declared = gdrive.declared_for(p.corpus_format, self.available) if p.corpus_format else None
        fmt = p.corpus_format or f.suffix.lstrip(".").lower()
        rec["rendition"] = {"format": fmt, "via": "rclone", "file": f"corpus/{p.corpus}", "bytes": s.st_size,
                            "fetched_at": None, "fallback_reason": None}
        rec["modified"] = st.iso(s.st_mtime)          # flat field: Drive's modifiedTime when known, else the file's
        loc = (prev or {}).get("local") or {}
        same_bytes = bool(prev and not self.force and loc.get("size") == s.st_size and loc.get("mtime_ns") == s.st_mtime_ns)
        if same_bytes:
            pstate, pcode = prev.get("state"), (prev.get("error") or {}).get("code")
            keep = None
            if pstate == "ok" or (pstate == "failed" and pcode == "extract_error"):
                stale, content = self.handler_stale(prev.get("content"), [f], [declared])
                if not stale:
                    keep = (content, pstate, prev.get("error"))
                    # only a file no handler read: one a handler read and found no text in keeps that record
                    if pstate == "ok" and (content is None or (content.get("method") in (None, "none") and not content.get("handler"))):
                        keep = (content, "unsupported", {"code": "no_handler", "message": NO_HANDLER})
            elif pstate == "unsupported" and pcode == "no_handler":
                if not self.reselect or handlers.select(Input(path=str(f), ext=f.suffix.lower(), declared=declared)) is None:
                    keep = (prev.get("content"), pstate, prev.get("error"))
            if keep is not None:
                rec.update(content=keep[0], local=loc, state=keep[1], error=keep[2])
                rec["rendition"]["fetched_at"] = (prev.get("rendition") or {}).get("fetched_at")
                return st.flat(rec), None, "unchanged"
        if self.deadline is not None and time.monotonic() > self.deadline:
            self.keep_prev_text(rec, prev)
            rec.update(state="pending", pending={"why": "new" if prev is None else "changed", "since": st.now()})
            return st.flat(rec), None, "pending"
        import hashlib
        rec["local"] = {"size": s.st_size, "mtime_ns": s.st_mtime_ns, "md5": hashlib.md5(f.read_bytes()).hexdigest()}
        rec["rendition"]["fetched_at"] = st.now()
        ex = extract_path(f, declared, p.source.get("mime", ""), "gdrive-export" if p.native_type else "upload")
        return self.finish(rec, ex, prev, [])

    def finish(self, rec, ex, prev, extra_losses):
        if ex.get("error"):
            rec.update(state="failed", error={"code": "extract_error", "message": ex["error"]},
                       content={"handler": ex.get("handler"), "method": "none", "text_sha": None, "text_chars": 0,
                                "text_changed_at": None, "parts": [], "losses": [], "warnings": [], "stats": {}})
            return st.flat(rec), None, "extracted"
        if ex["handler"] is None:
            rec.update(state="unsupported", error={"code": "no_handler", "message": NO_HANDLER})
            return st.flat(rec), None, "extracted"
        c, text, changed = self.content_of(ex, prev, extra_losses)
        rec["content"] = c
        return st.flat(rec), (text if changed else None), ("extracted" if changed else "same_text")

    def from_export(self, p, prev, rec):
        why = gdrive.maybe_changed(p, prev) if not self.force else "changed"
        prd = (prev or {}).get("rendition") or {}
        files = [self.root / x for x in (prd.get("files") or ([prd["file"]] if prd.get("file") else []))]
        have = bool(files) and all(f.exists() for f in files) and prd.get("via") != "rclone"
        if why in (None, "renamed") and have and prev.get("content"):
            fmts = prd.get("formats") or [f.suffix.lstrip(".") for f in files]
            declared = [gdrive.declared_for(x, self.available) for x in fmts]
            stale, content = self.handler_stale(prev["content"], files, declared)
            # A record written before comments were read (no rendition.comments): fetch them once, re-read the stored
            # export, no new export.
            want_comments = (p.native_type in gdrive.COMMENTS_FROM_API
                             and (prd.get("comments") or {"error": "unavailable"}).get("error") == "unavailable"
                             and getattr(self.fetcher, "comments", None) is not None)
            if not stale and not want_comments:
                rec.update(rendition=prd, content=content, state="ok")
                return st.flat(rec), None, "unchanged"
            if self.deadline is not None and time.monotonic() > self.deadline:
                self.keep_prev_text(rec, prev)
                rec.update(state="pending", pending={"why": "handler", "since": st.now()})
                return st.flat(rec), None, "pending"
            rec["rendition"] = prd = dict(prd)
            exs = [extract_path(f, dc, "", "gdrive-export") for f, dc in zip(files, declared)]
            ex, closs = self.comments_part(p, rec, self.merge(exs, fmts), refetch=want_comments)
            adapter = list((prev["content"] or {}).get("losses_adapter", []))
            rec, text, outcome = self.finish(rec, ex, prev, adapter + closs)
            if rec.get("content"):
                rec["content"]["losses_adapter"] = adapter
            return rec, text, outcome
        if self.fetcher is None:
            self.keep_prev_text(rec, prev)
            rec.update(state="failed", error={"code": "no_fetcher", "message": "Google file: this run has no fetcher for exports by ID"})
            return st.flat(rec), None, "failed"
        if self.deadline is not None and time.monotonic() > self.deadline:
            self.keep_prev_text(rec, prev)
            rec.update(state="pending", pending={"why": why or "changed", "since": st.now()})
            return st.flat(rec), None, "pending"
        # A size refusal is remembered: the next change starts at the step that last worked (full walk: from 0).
        start = 0
        if not self.full and any(t.get("error") == "too_large" for t in prd.get("tried") or []):
            start = prd.get("step") or 0
        self.rend.mkdir(parents=True, exist_ok=True)
        got = gdrive.fetch_renditions(p, self.fetcher, self.rend, start)
        if not got["ok"]:
            self.keep_prev_text(rec, prev)
            rec.update(state="failed", error={"code": got["code"], "message": got["message"], "tried": got["tried"]})
            return st.flat(rec), None, "failed"
        step = p.recipe[got["step"]]
        files, fmts = [], []
        for fmt, part in got["files"].items():
            real = got["formats"][fmt]
            dest = self.rend / f"{p.id}.{real}"
            part.replace(dest)
            files.append(dest)
            fmts.append(real)
        tried = prd.get("tried") if start and not got["tried"] else got["tried"]
        rec["rendition"] = {"format": "+".join(fmts), "via": got.get("via") or step.via, "bytes": sum(f.stat().st_size for f in files),
                            "fetched_at": st.now(), "fallback_reason": gdrive.fallback_reason(tried),
                            "tried": tried, "degraded": bool(step.losses), "step": got["step"]}
        rel = [str(f.relative_to(self.root)) for f in files]
        if len(rel) == 1:
            rec["rendition"]["file"] = rel[0]
        else:
            rec["rendition"].update(files=rel, formats=fmts)
        declared = [gdrive.declared_for(x, self.available) for x in fmts]
        exs = [extract_path(f, dc, "", "gdrive-export") for f, dc in zip(files, declared)]
        ex, closs = self.comments_part(p, rec, self.merge(exs, fmts), refetch=True)
        rec, text, outcome = self.finish(rec, ex, prev, list(step.losses) + closs)
        if rec.get("content"):
            rec["content"]["losses_adapter"] = list(step.losses)
        return rec, text, ("fetched" if outcome == "extracted" else "fetched_same_text" if outcome == "same_text" else outcome)

    def comments_part(self, p, rec, ex, refetch: bool) -> tuple[dict, list[str]]:
        """For a Google type whose exports carry no comments (gdrive.COMMENTS_FROM_API): the file's Drive comments as
        a "Comments:" part. Fetched with the export (refetch) and kept as renditions/<id>.comments.txt, so a handler
        upgrade re-reads them without a call. Returns (ex, extra losses)."""
        if p.native_type not in gdrive.COMMENTS_FROM_API or ex.get("error") or ex.get("handler") is None:
            return ex, []
        rd = rec["rendition"]
        dest = self.rend / f"{p.id}.comments.txt"
        if refetch:
            get = getattr(self.fetcher, "comments", None)
            if get is None:
                dest.unlink(missing_ok=True)
                rd["comments"] = {"error": "unavailable", "message": "this run's fetcher cannot list comments"}
                return ex, ["comments_not_read"]
            try:
                text = gdrive.comments_text(get(p.fetch_id))
            except gdrive.FetchError as e:
                dest.unlink(missing_ok=True)
                rd["comments"] = {"error": e.code, "message": e.message[:200]}
                return ex, ["comments_not_read"]
            dest.write_text(text, encoding="utf-8")
            rd["comments"] = {"file": str(dest.relative_to(self.root)), "lines": len(text.splitlines()), "fetched_at": st.now()}
        else:
            info = rd.get("comments") or {}
            f = self.root / info["file"] if info.get("file") else None
            if not f or not f.exists():
                return ex, ["comments_not_read"]
            text = f.read_text(encoding="utf-8")
        return self.add_part(ex, "comments", "Comments:", text), []

    @staticmethod
    def add_part(ex: dict, kind: str, label: str, text: str) -> dict:
        """ex with one more labelled part at the end, laid out as core.types.render would."""
        text = text.strip("\n")
        if not text.strip():
            return ex
        base = ex["text"].rstrip("\n")
        ex = dict(ex)
        if not base.strip():
            ex["text"], ex["parts"] = f"{label}\n{text}", [[kind, label, 1]]
            return ex
        ex["parts"] = list(ex.get("parts") or []) + [[kind, label, base.count("\n") + 3]]
        ex["text"] = f"{base}\n\f\n{label}\n{text}"
        return ex

    @staticmethod
    def merge(exs: list[dict], fmts: list[str]) -> dict:
        if len(exs) == 1:
            return exs[0]
        err = next((e for e in exs if e.get("error")), None)
        if err:
            return err
        by = dict(zip(fmts, exs))
        md, txt = by.get("md") or exs[0], by.get("txt") or exs[-1]
        text = gdrive.combine_md_txt(md["text"], txt["text"])
        parts = list(md.get("parts") or [])
        if text != md["text"]:
            parts.append(["also", "Also in the document (from the txt export; position unknown)", md["text"].rstrip("\n").count("\n") + 3])
        return {"text": text, "method": md["method"], "handler": ",".join(e["handler"] or "?" for e in exs), "name": md.get("name"),
                "parts": parts, "losses": md.get("losses", []) + txt.get("losses", []), "warnings": md.get("warnings", []) + txt.get("warnings", []),
                "stats": md.get("stats", {})}

    # ------------------------------------------------------------ the pass
    def run(self) -> dict:
        old = [] if self.force else st.load_manifest(self.manifest_path)
        self.prev = {r["id"]: r for r in old}
        self.prev_by_file = {(r.get("rendition") or {}).get("file"): r for r in old if (r.get("rendition") or {}).get("via") == "rclone"}
        self.pack_v, self.old_pack = st.load_pack(self.pack_path)
        files = sorted(str(p.relative_to(self.corpus)) for p in self.corpus.rglob("*") if p.is_file() and not p.name.startswith(".")) \
            if self.corpus.is_dir() else []
        plan, info = self.planned(files)
        # Records the store already has first: mostly unchanged, they take milliseconds, so progress shows them done
        # at once instead of queued behind new files being read (OCR can take minutes a file). Order of results is
        # the plan's either way.
        known = [i for i, p in enumerate(plan) if self.prev.get(p.id) or (p.corpus and f"corpus/{p.corpus}" in self.prev_by_file)]
        ks = set(known)
        order = known + [i for i in range(len(plan)) if i not in ks]
        with ThreadPoolExecutor(self.workers or os.cpu_count() or 4) as ex:
            got = list(ex.map(self.tracked(len(plan)), [plan[i] for i in order]))
        results = [None] * len(plan)
        for i, r in zip(order, got):
            results[i] = r
        recs = [r for r, _, _, _ in results]
        texts: dict[str, str] = {}
        pack_dirty = self.pack_v != st.V
        new_pack: dict[str, str] = {}
        for (r, t, outcome, prev) in results:
            if not st.has_text(r):
                continue
            if t is None:
                t = self.old_text(prev) if prev else None
                if t is None:                                   # kept record with no stored text: read it again
                    t = ""
                    pack_dirty = True
                elif r["content"].get("text_sha") is None:
                    r["content"]["text_sha"] = st.text_sha(t)
            else:
                pack_dirty = True
            new_pack[r["id"]] = t
            texts[r["id"]] = t
            tp = self.text / (r["path"] + ".txt")
            moved = prev is not None and prev["path"] != r["path"]
            if outcome in ("extracted", "fetched") or not tp.exists() or moved:
                tp.parent.mkdir(parents=True, exist_ok=True)
                tp.write_text(t, encoding="utf-8")
        if set(new_pack) != set(self.old_pack if self.pack_v >= 2 else ()):
            pack_dirty = True
        removed = 0
        keep = {str(self.text / (r["path"] + ".txt")) for r in recs if st.has_text(r)}
        if self.text.is_dir():
            for f in self.text.rglob("*.txt"):
                if str(f) not in keep:
                    f.unlink()
                    removed += 1
        if self.rend.is_dir():
            want = set()
            for r in recs:
                rd = r.get("rendition") or {}
                want |= {str(self.root / x) for x in (rd.get("files") or ([rd["file"]] if rd.get("file") else []))}
                if (rd.get("comments") or {}).get("file"):
                    want.add(str(self.root / rd["comments"]["file"]))
            for f in self.rend.iterdir():
                if str(f) not in want:
                    f.unlink()
        # The pack names the text the records name (core/store.py text_generation): written when that changes,
        # before the manifest.
        tgen = st.text_generation(recs)
        if pack_dirty or (st.load_pack_doc(self.pack_path) or {}).get("gen") != tgen:
            st.write_pack(self.pack_path, new_pack, tgen)
        st.write_manifest(self.manifest_path, recs)
        outcomes: dict[str, int] = {}
        for _, _, o, _ in results:
            outcomes[o] = outcomes.get(o, 0) + 1
        return {"records": recs, "outcomes": outcomes, "removed": removed, "info": info, "pack_written": pack_dirty,
                "handler_set": self.handler_set}


NO_HANDLER = "no handler reads this format; its name is still searchable"


def accounting(recs: list[dict], info: dict) -> dict:
    """accounting.json for the sync service (the Worker reads drive_files, skipped, extra_on_disk)."""
    skipped = [{"path": r["path"], "id": r["id"], "mime": r["source"].get("mime", ""), "state": r["state"],
                "code": (r.get("error") or {}).get("code"), "reason": (r.get("error") or {}).get("message", "")}
               for r in recs if r["state"] in ("unsupported", "failed") and r["source"].get("provider") == "gdrive"
               and (r.get("error") or {}).get("code") not in ("no_handler", "extract_error")]    # those are on the disk
    return {"listed_at": info.get("listed_at"), "source": info.get("source"), "drive_files": info.get("drive_files"),
            "skipped": skipped, "extra_on_disk": info.get("extra_on_disk", [])}
