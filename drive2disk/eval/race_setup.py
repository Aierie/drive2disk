#!/usr/bin/env python3
"""Make the mid-walk test folder: a server-side copy (Drive files.copy, so Google files stay Google files) of a
synthetic folder in this account's own drive.

    python3 drive2disk/eval/race_setup.py SRC_FOLDER_NAME DST_FOLDER_NAME [--workers 8]

SRC and DST are folder names directly under My Drive. DST is created; an existing DST is refused (start clean). Prints
counts only: no file names or IDs.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import drive_driver as d  # noqa: E402

FOLDER = "application/vnd.google-apps.folder"


def list_children(parent: str) -> list[dict]:
    out, tok = [], None
    while True:
        q = {"q": f"'{parent}' in parents and trashed = false", "fields": "nextPageToken,files(id,name,mimeType)",
             "pageSize": "1000", "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
        if tok:
            q["pageToken"] = tok
        j = d.api(f"{d.API}?{urllib.parse.urlencode(q)}")
        out += j.get("files", [])
        tok = j.get("nextPageToken")
        if not tok:
            return out


def root_child(name: str) -> dict | None:
    q = {"q": f"'root' in parents and name = '{name}' and mimeType = '{FOLDER}' and trashed = false", "fields": "files(id,name)"}
    f = d.api(f"{d.API}?{urllib.parse.urlencode(q)}").get("files", [])
    return f[0] if f else None


def copy_one(fid: str, name: str, parent: str) -> None:
    for i in range(6):
        try:
            d.api(f"{d.API}/{fid}/copy?fields=id&supportsAllDrives=true", "POST", {"name": name, "parents": [parent]})
            return
        except Exception:
            time.sleep(2 ** i)
    raise RuntimeError("copy failed after retries")


def main() -> int:
    src_name, dst_name = sys.argv[1], sys.argv[2]
    workers = int(sys.argv[sys.argv.index("--workers") + 1]) if "--workers" in sys.argv else 8
    src = root_child(src_name)
    if not src:
        raise SystemExit("source folder not found under My Drive")
    if root_child(dst_name):
        raise SystemExit("destination exists: remove it first")
    dst = d.mkfolder(dst_name, "root")
    jobs, folders, t0 = [], 0, time.time()
    stack = [(src["id"], dst)]
    while stack:                                   # folders first (sequential), files queued
        s, t = stack.pop()
        for c in list_children(s):
            if c["mimeType"] == FOLDER:
                stack.append((c["id"], d.mkfolder(c["name"], t)))
                folders += 1
            elif c["mimeType"] != "application/vnd.google-apps.shortcut":
                jobs.append((c["id"], c["name"], t))
    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(lambda j: copy_one(*j), jobs))
    print(json.dumps({"folders": folders, "files_copied": len(jobs), "seconds": round(time.time() - t0)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
