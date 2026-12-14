#!/usr/bin/env python3
"""Recall on the native copy per export format, with exports fetched by Drive ID (one disk name per Drive file).

    python3 drive2disk/eval/format_recall.py MAP_JSON PLAIN_STORE WORLD OUT_DIR [--workers 4] [--formats doc:md,docx,txt,pdf sheet:xlsx,csv]

MAP_JSON from native_copy.py (world path -> Drive id, how). PLAIN_STORE: the plain eval store fetched with
fetch_store.py (its texts stand in for the files that were copied unchanged: same bytes). For each format, every
converted file is exported by ID (cached under OUT_DIR/files/<fmt>/), its text extracted with drive2disk.py's
extract_file, and a store (manifest.jsonl + text.pack.json) is built at OUT_DIR/store-<doc fmt>-<sheet fmt> with
the converted files at their world path with the export's extension. recall.py --noext then runs on each store.
Writes OUT_DIR/formats.json: per format export time (median, p90, max), bytes, text chars, failures, recall.
"""
from __future__ import annotations

import argparse, base64, json, os, statistics, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent))
import drive_driver as d
import drive2disk as ds

MIME = {"md": "text/markdown", "txt": "text/plain", "pdf": "application/pdf", "csv": "text/csv",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}


def export(fid: str, fmt: str) -> dict:
    for i in range(8):
        r = d.worker("/d-gwrite", {"kind": "api", "raw": True, "url": f"{d.API}/{fid}/export?mimeType={d.urllib.parse.quote(MIME[fmt])}"})
        data = base64.b64decode(r["b64"]) if r.get("b64") else b""
        if r.get("status") == 200:
            return {"ok": True, "ms": r["ms"], "data": data, "retries": i}
        reason = ""
        try:
            reason = (json.loads(data).get("error", {}).get("errors") or [{}])[0].get("reason", "")
        except Exception:
            pass
        if reason in ("userRateLimitExceeded", "rateLimitExceeded") or r.get("status", 0) >= 500:
            time.sleep(min(2 ** i, 30)); continue
        return {"ok": False, "status": r.get("status"), "reason": reason}
    return {"ok": False, "reason": "rate limited after retries"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("map"); ap.add_argument("plain"); ap.add_argument("world"); ap.add_argument("out")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--formats", nargs="*", default=["doc:md,docx,txt,pdf", "sheet:xlsx,csv"])
    a = ap.parse_args()
    mp = json.loads(Path(a.map).read_text())
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    fmts = {k: v.split(",") for k, v in (f.split(":") for f in a.formats)}
    plain = ds.Store(a.plain)
    plain_recs = {r["path"]: r for r in plain.manifest()}
    stats, texts = {}, {}           # (how, fmt) -> stats ; (how, fmt) -> {world path: text}
    for how, flist in fmts.items():
        items = [(p, v["id"]) for p, v in mp.items() if v["how"] == how]
        for fmt in flist:
            cache = out / "files" / fmt
            def one(pi):
                p, fid = pi
                f = cache / (p.rsplit(".", 1)[0] + "." + fmt)
                meta = f.with_suffix(f.suffix + ".json")
                if meta.exists():
                    m = json.loads(meta.read_text())
                else:
                    r = export(fid, fmt)
                    m = {k: v for k, v in r.items() if k != "data"}
                    f.parent.mkdir(parents=True, exist_ok=True)
                    if r["ok"]:
                        f.write_bytes(r["data"]); m["bytes"] = len(r["data"])
                    meta.write_text(json.dumps(m))
                if not m["ok"]:
                    return p, m, None
                t0 = time.time()
                try:
                    text, method, _ = ds.extract_file(str(f))
                except Exception as e:
                    m = {**m, "extract_error": str(e)[:200]}; text = ""
                m["extract_ms"] = int((time.time() - t0) * 1000)
                return p, m, text
            t0 = time.time()
            with ThreadPoolExecutor(a.workers) as ex:
                res = list(ex.map(one, items))
            ms = sorted(m["ms"] for _, m, _ in res if m.get("ok") and "ms" in m)
            ems = sorted(m["extract_ms"] for _, m, t in res if t is not None)
            fails = [(p, m.get("reason")) for p, m, _ in res if not m.get("ok")]
            texts[how, fmt] = {p: t for p, _, t in res if t is not None}
            stats[f"{how}:{fmt}"] = {
                "files": len(items), "failed": len(fails), "fail_reasons": sorted({r or "" for _, r in fails}),
                "export_ms_median": statistics.median(ms) if ms else None, "export_ms_p90": ms[int(0.9 * (len(ms) - 1))] if ms else None,
                "export_ms_max": ms[-1] if ms else None, "bytes_total": sum(m.get("bytes", 0) for _, m, _ in res),
                "text_chars_total": sum(len(t) for t in texts[how, fmt].values()),
                "extract_ms_median": statistics.median(ems) if ems else None, "wall_s": round(time.time() - t0, 1),
                "retries": sum(m.get("retries", 0) for _, m, _ in res)}
            print(f"{how}:{fmt}", json.dumps(stats[f"{how}:{fmt}"]), flush=True)
    # one store per (doc format, sheet format) pair that matters: every doc format with xlsx, and md with csv
    pairs = [(df, "xlsx") for df in fmts.get("doc", [])] + [("md", sf) for sf in fmts.get("sheet", []) if sf != "xlsx"]
    for df, sf in pairs:
        sd = out / f"store-{df}-{sf}"; sd.mkdir(exist_ok=True)
        recs, pack = [], {}
        for p, v in mp.items():
            if v["how"] == "copy":
                r = plain_recs.get(p)
                if r:
                    recs.append({"path": p, "text": r.get("text")}); pack[p] = plain.read_text(p)
                continue
            fmt = df if v["how"] == "doc" else sf
            t = texts.get((v["how"], fmt), {}).get(p)
            np_ = p.rsplit(".", 1)[0] + "." + fmt
            if t is None:
                recs.append({"path": np_, "text": "none"}); continue
            recs.append({"path": np_, "text": "plain" if fmt in ("md", "txt", "csv") else "office" if fmt in ("docx", "xlsx") else "text_layer"}); pack[np_] = t
        (sd / "manifest.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
        (sd / "text.pack.json").write_text(json.dumps({"v": 1, "files": pack}))
        r = subprocess.run([sys.executable, str(HERE / "recall.py"), str(sd), a.world, "--noext"], capture_output=True, text=True)
        stats[f"recall:{df}+{sf}"] = r.stdout
        print(f"== recall docs={df} sheets={sf}\n{r.stdout}", flush=True)
    (out / "formats.json").write_text(json.dumps(stats, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
