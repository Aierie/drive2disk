#!/usr/bin/env python3
"""Offline proof of the Google adapter on the lab folder (twins, clash, Form, Site, third-party, Apps Script,
Drawing, shortcut, download-disabled Doc, a Doc too large for docx), from exports measured earlier.

    python3 drive2disk/eval/lab_v2_proof.py LAB_JSON LAB_DRIVE_JSON LAB_EXPORTS_DIR SECOND_EXPORTS_DIR OUT_DIR

LAB_JSON (eval/native_lab.py): lab name -> {id, mime}. LAB_DRIVE_JSON: the lab folder's drive.json from the VM.
LAB_EXPORTS_DIR (eval/measure_exports.py): exports.jsonl and files/<safe name>.<fmt>. SECOND_EXPORTS_DIR: a second
export of some of the same files (e.g. Sheet_features.xlsx), whose bytes differ while the text should not.
Builds OUT_DIR/cache/by-id/<id>.<fmt> (+ .json for refused formats) and OUT_DIR/store, runs extract with
--natives cache:OUT_DIR/cache, prints status and searches, then re-exports with the second exports after a
modifiedTime change to show that the text is not rewritten. Output contains Drive IDs: keep OUT_DIR out of git.

Synthetic additions, said in the output: the Apps Script item (files.list in the inventory does not return it),
`restricted` on the download-disabled Doc (the inventory did not ask for copyRequiresWriterPermission then), and
the bytes of the real file clash.md (only its name, size and md5 are known here).
"""
from __future__ import annotations

import io
import json
import shutil
import sys
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import drive2disk as ds  # noqa: E402
from sources import gdrive  # noqa: E402


def run(root, *args, fetcher=None):
    buf = io.StringIO()
    with redirect_stdout(buf):
        if args[0] == "extract":
            import argparse
            ds.cmd_extract(ds.Store(root), argparse.Namespace(force=False, workers=None, budget=None, state=None, natives=None,
                                                             full=False), fetcher=fetcher)
        else:
            ds.main(["--root", str(root), *args])
    return buf.getvalue()


def main() -> int:
    lab_p, drive_p, exp_d, second_d, out = map(Path, sys.argv[1:6])
    lab = {k: v for k, v in json.loads(lab_p.read_text()).items() if isinstance(v, dict) and v.get("id")}
    rows = [json.loads(l) for l in (exp_d / "exports.jsonl").read_text().splitlines() if l.strip()]
    if out.exists():
        shutil.rmtree(out)
    cache = out / "cache" / "by-id"
    cache.mkdir(parents=True)
    restricted = set()
    for r in rows:
        if r.get("file") not in lab or not r.get("format"):
            continue
        fid, safe = lab[r["file"]]["id"], r["file"].replace(" ", "_").replace("#", "_")
        if r.get("copy_requires_writer"):
            restricted.add(fid)
        if r.get("status") == 200:
            shutil.copyfile(exp_d / "files" / f"{safe}.{r['format']}", cache / f"{fid}.{r['format']}")
        else:
            (cache / f"{fid}.{r['format']}.json").write_text(json.dumps({"ok": False, "status": r.get("status"), "reason": r.get("reason")}))
    drive = json.loads(drive_p.read_text())
    have = {i["id"] for i in drive["items"]}
    added = []
    for name, v in lab.items():
        if v["id"] not in have and v.get("mime", "").endswith(".script"):
            drive["items"].append({"id": v["id"], "name": name, "mime": v["mime"], "path": name, "kind": "google",
                                   "created": "2026-12-11T12:19:30.000Z", "modified": "2026-12-11T12:19:30.000Z"})
            added.append(name)
    for i in drive["items"]:
        if i["id"] in restricted:
            i["restricted"] = True
    root = out / "store"
    (root / "corpus").mkdir(parents=True)
    (root / "corpus" / "clash.md").write_text("CLASH-FILE-MARK (synthetic stand-in for the real clash.md)\n")
    (root / "drive.json").write_text(json.dumps(drive, ensure_ascii=False))
    f = gdrive.LocalCacheFetcher(out / "cache")
    print(f"synthetic: added {added}; restricted set from exports.jsonl on {len(restricted)} item(s); clash.md bytes made up\n")
    print("== extract\n" + run(root, "extract", fetcher=f))
    print("== status\n" + run(root, "status"))
    for q in ("TWIN-ONE-MARK", "TWIN-TWO-MARK", "CLASH-DOC-MARK", "CLASH-FILE-MARK", "Form", "Third-party", "Script"):
        print(f"== search {q}\n" + run(root, "search", q, "--limit", "3"))
    print("== ls\n" + run(root, "ls"))
    # A comment or rename moves modifiedTime; the export is fetched again with other bytes and the same text.
    sheet = lab["Sheet features"]["id"]
    doc = lab["Doc features"]["id"]
    before = {r["id"]: r for r in ds.Store(root).manifest()}
    tp = {i: root / "text" / (before[i]["path"] + ".txt") for i in (sheet, doc)}
    mt = {i: tp[i].stat().st_mtime_ns for i in tp}
    for i in drive["items"]:
        if i["id"] in (sheet, doc):
            i["modified"] = "2026-12-11T13:00:00.000Z"
    (root / "drive.json").write_text(json.dumps(drive, ensure_ascii=False))
    for fid, name in ((sheet, "Sheet_features.xlsx"), (doc, "Doc_features.docx")):
        src = second_d / name
        print(f"second export {name}: {src.stat().st_size} bytes, first {(cache / (fid + '.' + name.rsplit('.', 1)[1])).stat().st_size} bytes,"
              f" same bytes: {src.read_bytes() == (cache / (fid + '.' + name.rsplit('.', 1)[1])).read_bytes()}")
        shutil.copyfile(src, cache / f"{fid}.{name.rsplit('.', 1)[1]}")
    print("== extract after modifiedTime moved\n" + run(root, "extract", fetcher=f))
    after = {r["id"]: r for r in ds.Store(root).manifest()}
    for i in (sheet, doc):
        print(f"{after[i]['path']}: text_sha same {after[i]['content']['text_sha'] == before[i]['content']['text_sha']}, "
              f"text_changed_at same {after[i]['content']['text_changed_at'] == before[i]['content']['text_changed_at']}, "
              f"text file untouched {tp[i].stat().st_mtime_ns == mt[i]}, rev.modified {after[i]['source']['rev']['modified']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
