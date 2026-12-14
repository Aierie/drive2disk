#!/usr/bin/env python3
"""Offline proof of the Google adapter on the native copy of the eval corpus (HANDLERS.md step 7, offline part).

    python3 drive2disk/eval/native_v2_proof.py MAP_JSON PLAIN_CORPUS CACHE_DIR WORLD OUT_DIR [--drive-json DRIVE_JSON]

MAP_JSON (eval/native_copy.py): world path -> {id, how: doc|sheet|copy, mime, name}. PLAIN_CORPUS: the world's
files at their world paths (the copies made unchanged are these bytes). CACHE_DIR: cached exports by ID laid out
as <fmt>/<world path without extension>.<fmt> (eval/format_recall.py's cache). DRIVE_JSON: the inventory of the
native copy (archil/inventory.py); without it items are made from MAP_JSON, createdTime from the map's order.

Builds two v2 stores under OUT_DIR with `extract --natives cache:...` (Docs read as docx, Sheets as xlsx, copies
from corpus/), then scores each with recall.py --ids MAP_JSON:
  store-strict    only real cached exports. format_recall.py cached by world path without extension, so for the
                  twins (a Doc made from X.pdf and one from X.txt) the cache holds ONE export, shared. Whose it is
                  is decided by content against the two source files (`claims`); the other twin has no export here.
  store-standin   as strict, plus, for each twin with no cached export, its world source file standing in for the
                  export (recorded as rendition.via "standin:world-source"). A real VM fetch would export it by ID.
Writes OUT_DIR/proof.json. Contains Drive IDs: keep OUT_DIR out of the repository.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import drive2disk as ds  # noqa: E402
from core import index  # noqa: E402
from sources import gdrive  # noqa: E402

G = "application/vnd.google-apps."


def synth_drive(mp: dict) -> dict:
    items, folders = [], {}
    for n, (w, v) in enumerate(mp.items()):
        d = w.rpartition("/")[0]
        acc = ""
        for part in d.split("/") if d else []:
            acc = f"{acc}/{part}" if acc else part
            folders.setdefault(acc, {"id": f"folder:{acc}", "name": part, "mime": G + "folder", "kind": "folder", "path": acc})
        ts = f"2026-12-11T12:{n // 60 % 60:02d}:{n % 60:02d}Z"
        items.append({"id": v["id"], "name": v["name"], "mime": v["mime"], "created": ts, "modified": ts, "dir": d,
                      "kind": "google" if v["mime"].startswith(G) else "file",
                      "path": w if not v["mime"].startswith(G) else f"{d}/{v['name']}".lstrip("/")})
    return {"listed_at": "synthetic", "items": list(folders.values()) + items}


def norm_lines(t: str) -> set:
    return {re.sub(r"\s+", " ", l).strip().casefold() for l in t.splitlines() if l.strip()}


def claims_by_content(plan, mp, corpus: Path, cache: Path) -> tuple[dict, list]:
    """For cache keys wanted by two or more items: whose export is the cached file? The one whose source file
    shares the most lines with the export's text. Returns (claims, [(key, owner, others)])."""
    w_of = {v["id"]: w for w, v in mp.items()}
    by_key: dict[str, list] = {}
    for p in plan:
        if p.recipe:
            by_key.setdefault(p.cache_key, []).append(p)
    claims, report = {}, []
    for key, ps in by_key.items():
        if len(ps) < 2:
            continue
        fmt = ps[0].recipe[0].formats[0]
        f = cache / fmt / f"{key}.{fmt}"
        cached = norm_lines(index.extract_path(f, fmt)["text"]) if f.exists() else set()
        score = {}
        for p in ps:
            src = corpus / w_of[p.id]
            score[p.id] = len(cached & norm_lines(index.extract_path(src)["text"]))
        owner = max(ps, key=lambda p: (score[p.id], p.id)).id
        claims[key] = owner
        report.append({"key": key, "owner": owner, "scores": score, "others": [p.id for p in ps if p.id != owner]})
    return claims, report


class Standin:
    """Wraps a fetcher; for the listed IDs with no cached export, the world source file stands in for the primary export."""

    def __init__(self, inner, sources: dict[str, Path]):
        self.inner, self.sources, self.used = inner, sources, []

    def fetch(self, p, fmt, via, dest):
        try:
            return self.inner.fetch(p, fmt, via, dest)
        except gdrive.FetchError as e:
            src = self.sources.get(p.id)
            if e.code != "unavailable" or src is None or (fmt, via) != (p.recipe[0].formats[0], p.recipe[0].via):
                raise
            shutil.copyfile(src, dest)
            self.used.append(p.id)
            return {"bytes": dest.stat().st_size, "format": src.suffix.lstrip(".").lower(), "via": "standin:world-source"}


def build(out: Path, name: str, drive: dict, mp: dict, corpus: Path) -> Path:
    root = out / name
    if root.exists():
        shutil.rmtree(root)
    (root / "corpus").mkdir(parents=True)
    for w, v in mp.items():
        if v["how"] == "copy":
            dst = root / "corpus" / w
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(corpus / w, dst)
    (root / "drive.json").write_text(json.dumps(drive, ensure_ascii=False))
    return root


def extract(root: Path, fetcher) -> tuple[str, float]:
    import argparse as ap
    import io
    from contextlib import redirect_stdout
    a = ap.Namespace(force=False, workers=None, budget=None, state=None, natives=None, full=False)
    buf = io.StringIO()
    t0 = time.time()
    with redirect_stdout(buf):
        ds.cmd_extract(ds.Store(root), a, fetcher=fetcher)
    return buf.getvalue(), round(time.time() - t0, 2)


def recall(root: Path, world: str, mp_path: str) -> dict:
    r = subprocess.run([sys.executable, str(HERE / "recall.py"), str(root), world, "--ids", mp_path], capture_output=True, text=True)
    tot = {"number": [0, 0], "total": [0, 0]}
    for m in re.finditer(r"by (number|total)\s+n=\s*(\d+) exact=\s*(\d+) loose=\s*(\d+) approx=\s*(\d+) miss=\s*(\d+)", r.stdout):
        w, n, ex, lo, ap_, mi = m.group(1), *map(int, m.groups()[1:])
        tot[w][0] += n - mi
        tot[w][1] += n
    return {"stdout": r.stdout, "found_by_number": tot["number"], "found_by_total": tot["total"]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("map"); ap.add_argument("corpus"); ap.add_argument("cache"); ap.add_argument("world"); ap.add_argument("out")
    ap.add_argument("--drive-json")
    a = ap.parse_args()
    mp = json.loads(Path(a.map).read_text())
    corpus, cache, out = Path(a.corpus), Path(a.cache), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    drive = json.loads(Path(a.drive_json).read_text()) if a.drive_json else synth_drive(mp)
    if a.drive_json:      # fabricate createdTime from the map's order where the inventory has none
        order = {v["id"]: n for n, v in enumerate(mp.values())}
        for i in drive["items"]:
            if not i.get("created") and i["id"] in order:
                i["created"] = f"2026-12-11T12:00:00.{order[i['id']]:06d}Z"
    plan = gdrive.plan(drive, mode="byid")
    claims, twin_report = claims_by_content(plan, mp, corpus, cache)
    res = {"items": len(plan), "drive_json": "inventory" if a.drive_json else "synthetic", "twins": twin_report}
    w_of = {v["id"]: w for w, v in mp.items()}
    standins = {x: corpus / w_of[x] for t in twin_report for x in t["others"]}
    for name, fetcher in (("store-strict", gdrive.LocalCacheFetcher(cache, claims)),
                          ("store-standin", Standin(gdrive.LocalCacheFetcher(cache, claims), standins))):
        root = build(out, name, drive, mp, corpus)
        first, t1 = extract(root, fetcher)
        again, t2 = extract(root, fetcher)
        recs = ds.Store(root).manifest()
        r = recall(root, a.world, a.map)
        res[name] = {"extract": first, "extract_s": t1, "second_run": again, "second_run_s": t2, "records": len(recs),
                     "by_state": {s: sum(1 for x in recs if x["state"] == s) for s in ("ok", "pending", "unsupported", "failed")},
                     "by_kind": {k: sum(1 for x in recs if x["source"]["kind"] == k) for k in ("native", "file", "shortcut", "local")},
                     "twin_paths": sorted(x["path"] for x in recs if "~" in x["path"]),
                     "failed": [{"path": x["path"], "code": x["error"]["code"]} for x in recs if x["state"] == "failed"],
                     "standins_used": sorted(getattr(fetcher, "used", [])), **r}
        print(f"== {name}: {len(recs)} records, extract {t1}s, second run {t2}s\n{first}{again}{r['stdout']}", flush=True)
    (out / "proof.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
