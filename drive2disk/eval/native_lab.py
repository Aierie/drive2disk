#!/usr/bin/env python3
"""Build ds-native-lab in the test account's own Drive: one native file per feature and the cases that cannot
come across, all synthetic. Writes go through the Worker's test route (full-access test token).

    python3 drive2disk/eval/native_lab.py OUT_JSON

OUT_JSON: name -> {id, mime, created: bool, error?}. Re-running keeps what exists (matched by name).
"""
from __future__ import annotations

import json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import drive_driver as d
import native_fixtures as fx
from native_copy import API, DOC, SHEET, call, upload_convert

SLIDES = "application/vnd.google-apps.presentation"
G = "application/vnd.google-apps."
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


def main() -> int:
    out_p = Path(sys.argv[1])
    out = json.loads(out_p.read_text()) if out_p.exists() else {}
    root = next((f for f in d.children("root") if f["name"] == "ds-native-lab" and f["mimeType"] == d.FOLDER), None)
    lab = root["id"] if root else d.mkfolder("ds-native-lab", "root")
    have = {f["name"]: f for f in d.children(lab)}

    def ensure(name: str, make) -> None:
        if name in out and "id" in out[name]:
            return
        if name in have:
            out[name] = {"id": have[name]["id"], "mime": have[name]["mimeType"], "created": False}
            return
        try:
            fid, mime = make()
            out[name] = {"id": fid, "mime": mime, "created": True}
        except Exception as e:  # a type Drive refuses to create through the API is a finding, not a crash
            out[name] = {"error": str(e)[:400]}
        out_p.write_text(json.dumps(out, indent=1))

    ensure("Doc features", lambda: (upload_convert("Doc features", lab, fx.doc_features(), DOCX, DOC), DOC))
    ensure("Sheet features", lambda: (upload_convert("Sheet features", lab, fx.sheet_features(), XLSX, SHEET), SHEET))
    ensure("Slides features", lambda: (upload_convert("Slides features", lab, fx.slides_features(), PPTX, SLIDES), SLIDES))
    # Name clashes: a Doc and a real file whose name is the Doc's export name; two Docs with one name.
    ensure("clash", lambda: (upload_convert("clash", lab, b"<p>CLASH-DOC-MARK</p>", "text/html", DOC), DOC))
    ensure("clash.md", lambda: (d.upload("clash.md", lab, "CLASH-FILE-MARK real markdown file\n", "text/markdown"), "text/markdown"))
    ensure("twin#1", lambda: (upload_convert("twin", lab, b"<p>TWIN-ONE-MARK</p>", "text/html", DOC), DOC))
    if "twin#2" not in out:   # second Doc with the same name (ensure() matches by name, so create directly)
        try:
            out["twin#2"] = {"id": upload_convert("twin", lab, b"<p>TWIN-TWO-MARK</p>", "text/html", DOC), "mime": DOC, "created": True}
        except Exception as e:
            out["twin#2"] = {"error": str(e)[:400]}
    # Types with no export, or with nothing to search.
    for name, mime in (("Form", G + "form"), ("Drawing", G + "drawing"), ("Apps Script", G + "script"),
                       ("Site", G + "site"), ("My Map", G + "map"), ("Jamboard", G + "jam"),
                       ("Third-party app file", G + "drive-sdk"), ("Fusion table", G + "fusiontable")):
        ensure(name, lambda name=name, mime=mime: (d.create_native(name, lab, mime), mime))
    # Download disabled by the owner (this account owns it, so the restriction may not bind it).
    def nodl():
        fid = upload_convert("No download", lab, b"<p>NODOWNLOAD-MARK total 2,222.22</p>", "text/html", DOC)
        call({"kind": "api", "url": f"{API}/{fid}?fields=id", "method": "PATCH", "body": {"copyRequiresWriterPermission": True}})
        return fid, DOC
    ensure("No download", nodl)
    # A shortcut to a native Doc.
    if "Doc features" in out and "id" in out["Doc features"]:
        ensure("Shortcut to Doc features", lambda: (d.shortcut("Shortcut to Doc features", lab, out["Doc features"]["id"]), G + "shortcut"))
    # Over the export size limit: a Doc made from a docx with incompressible images.
    ensure("Big doc", lambda: (upload_convert("Big doc", lab, fx.big_docx(), DOCX, DOC), DOC))
    # Comments on the Doc and the Sheet (not part of any export format, as checked in measure).
    for name, mark in (("Doc features", fx.MARKERS["doc"]["comment"]), ("Sheet features", fx.MARKERS["sheet"]["comment"])):
        rec = out.get(name, {})
        if rec.get("id") and not rec.get("commented"):
            call({"kind": "api", "url": f"{API}/{rec['id']}/comments?fields=id", "method": "POST", "body": {"content": mark}})
            rec["commented"] = True
    out["_lab"] = {"id": lab}
    out_p.write_text(json.dumps(out, indent=1))
    for k, v in out.items():
        print(k, "->", "error: " + v["error"][:160] if "error" in v else v.get("mime", ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
