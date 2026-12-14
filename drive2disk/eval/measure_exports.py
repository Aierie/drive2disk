#!/usr/bin/env python3
"""Export every native file in the lab in each candidate format, twice, and measure what comes across.

    python3 drive2disk/eval/measure_exports.py LAB_JSON OUT_DIR

For each (file, format): HTTP status and Google's error reason, export time (Worker->Google, to the last byte),
bytes, whether two exports gave the same bytes and the same extracted text, extracted text size (drive2disk's own
extract_file), base64 junk in the text, and which feature markers survived. Writes OUT_DIR/exports.jsonl and the
exported files under OUT_DIR/files/. Also records files.get metadata (version, modifiedTime, exportLinks).
"""
from __future__ import annotations

import base64, hashlib, json, re, sys, tempfile, os
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent))
import drive_driver as d
import native_fixtures as fx
import drive2disk as ds
import importlib.util as _ilu
_old = os.environ.get("DS_OLD")      # path to the deployed drive2disk.py, to score it beside the current one
ds_old = None
if _old:
    _sp = _ilu.spec_from_file_location("drive2disk_v1", _old); ds_old = _ilu.module_from_spec(_sp); _sp.loader.exec_module(ds_old)

API = d.API
G = "application/vnd.google-apps."
FORMATS = {
    G + "document": [("md", "text/markdown"), ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
                     ("txt", "text/plain"), ("pdf", "application/pdf")],
    G + "spreadsheet": [("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"), ("csv", "text/csv")],
    G + "presentation": [("pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
                         ("txt", "text/plain"), ("pdf", "application/pdf")],
    G + "drawing": [("svg", "image/svg+xml"), ("png", "image/png"), ("pdf", "application/pdf")],
}
OTHER = [("pdf", "application/pdf"), ("txt", "text/plain"), ("zip", "application/zip")]
KIND = {"Doc features": "doc", "Sheet features": "sheet", "Slides features": "slides"}
B64RUN = re.compile(r"[A-Za-z0-9+/=]{200,}")


def export(fid: str, mime: str) -> dict:
    import time
    for i in range(7):
        out = _export(fid, mime)
        if out.get("reason") in ("userRateLimitExceeded", "rateLimitExceeded") and i < 6:
            time.sleep(2 ** i); continue
        out["rate_retries"] = i
        return out


def _export(fid: str, mime: str) -> dict:
    r = d.worker("/d-gwrite", {"kind": "api", "raw": True, "url": f"{API}/{fid}/export?mimeType={d.urllib.parse.quote(mime)}"})
    data = base64.b64decode(r.get("b64", "")) if r.get("b64") else b""
    out = {"status": r.get("status"), "ms": r.get("ms"), "bytes": len(data), "data": data}
    if r.get("status", 0) >= 300:
        try:
            j = json.loads(data.decode())
            out["reason"] = (j.get("error", {}).get("errors") or [{}])[0].get("reason") or j.get("error", {}).get("message")
            out["message"] = j.get("error", {}).get("message", "")[:200]
        except Exception:
            out["reason"] = data[:200].decode("utf-8", "replace")
    return out


def extract(data: bytes, ext: str, mod=None) -> tuple[str, str]:
    with tempfile.TemporaryDirectory() as t:
        p = os.path.join(t, "f." + ext)
        Path(p).write_bytes(data)
        text, method, _ = (mod or ds).extract_file(p)
    return text, method


def main() -> int:
    lab = json.loads(Path(sys.argv[1]).read_text())
    out = Path(sys.argv[2]); (out / "files").mkdir(parents=True, exist_ok=True)
    rows = []
    for name, rec in lab.items():
        if name.startswith("_") or "id" not in rec:
            continue
        try:
            meta = d.api(f"{API}/{rec['id']}?fields=id,name,mimeType,version,modifiedTime,headRevisionId,md5Checksum,size,exportLinks,capabilities(canDownload,canCopy),copyRequiresWriterPermission,shortcutDetails")
        except RuntimeError as e:
            rows.append({"file": name, "mime": rec.get("mime"), "format": None, "meta_error": str(e)[-300:]}); print(name, "meta error"); continue
        mime = meta["mimeType"]
        fmts = FORMATS.get(mime) or (OTHER if mime.startswith(G) and mime != G + "shortcut" else [])
        base = {"file": name, "mime": mime, "version": meta.get("version"), "modified": meta.get("modifiedTime"),
                "export_links": sorted((meta.get("exportLinks") or {}).keys()), "can_download": (meta.get("capabilities") or {}).get("canDownload"),
                "copy_requires_writer": meta.get("copyRequiresWriterPermission")}
        if not fmts:
            rows.append({**base, "format": None, "note": "no export attempted (not a Google type, or a shortcut)"}); continue
        for ext, emime in fmts:
            a, b = export(rec["id"], emime), export(rec["id"], emime)
            row = {**base, "format": ext, "status": a["status"], "ms": [a["ms"], b["ms"]], "bytes": a["bytes"]}
            if a["status"] >= 300:
                row.update(reason=a.get("reason"), message=a.get("message"))
                rows.append(row); print(name, ext, a["status"], a.get("reason")); continue
            safe = re.sub(r"[^A-Za-z0-9]+", "_", name)
            (out / "files" / f"{safe}.{ext}").write_bytes(a["data"])
            try:
                ta, method = extract(a["data"], ext)
            except Exception as e:
                row.update(extract_error=str(e)[:200]); rows.append(row); print(name, ext, "extract error", e); continue
            if b["status"] >= 300:
                row["second_export"] = {"status": b["status"], "reason": b.get("reason"), "message": b.get("message")}
                tb = None
            else:
                tb, _ = extract(b["data"], ext)
            runs = B64RUN.findall(ta)
            row.update(method=method, text_chars=len(ta), same_bytes=a["data"] == b["data"], same_text=ta == tb,
                       sha_a=hashlib.sha256(a["data"]).hexdigest()[:16], sha_b=hashlib.sha256(b["data"]).hexdigest()[:16],
                       b64_runs=len(runs), b64_chars=sum(map(len, runs)), data_uri=ta.count("data:image"))
            if name in KIND:
                row["markers"] = fx.found(ta, KIND[name])
                if ds_old:
                    to, _ = extract(a["data"], ext, ds_old)
                    row["markers_deployed"] = fx.found(to, KIND[name]); row["text_chars_deployed"] = len(to)
                    row["b64_chars_deployed"] = sum(map(len, B64RUN.findall(to)))
                    row["same_text_deployed"] = tb is not None and to == extract(b["data"], ext, ds_old)[0]
            else:
                row["marks_in_text"] = sorted(set(re.findall(r"[A-Z0-9]+(?:-[A-Z0-9]+)*-MARK", ta)))
            (out / "files" / f"{safe}.{ext}.txt").write_text(ta)
            rows.append(row)
            print(name, ext, a["status"], f"{a['ms']}/{b['ms']} ms", a["bytes"], "B", len(ta), "chars", "same bytes" if row["same_bytes"] else "BYTES DIFFER", "same text" if row["same_text"] else "TEXT DIFFERS", f"b64 {row['b64_chars']}")
    (out / "exports.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
