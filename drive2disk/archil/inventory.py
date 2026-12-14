#!/usr/bin/env python3
"""Inventory of one Drive folder, run inside an Archil exec VM after a sync walk.

Lists every item under the folder through the Drive API (files.list, up to 40 parents per call), including
the ones rclone never lists (Forms, Sites, Apps Script) and both halves of duplicate names. No credential in
the VM: Archil's egress policy adds the read-only token for www.googleapis.com.

    inventory.py ROOT_FOLDER_ID STORE_DIR [--exports md,xlsx,pptx,pdf]

Writes STORE_DIR/drive.json (atomically) and prints one line for the DO's change gate, in the shape of rc.sh
lsremote: {"event":"remote","rootId":...,"files":[{"p","id","d","s","t"}...],"items":N,"calls":N}.
`p` is the path rclone would give the item on the disk (slash in a name becomes U+FF0F, Google files get the
export extension); a shortcut's id is "<target>\t<shortcut>" as rclone reports it.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
import urllib.request

API = "https://www.googleapis.com/drive/v3/files"
FOLDER = "application/vnd.google-apps.folder"
SHORTCUT = "application/vnd.google-apps.shortcut"
# Which export each Google type gets, for rclone's --drive-export-formats (first supported format wins).
SUPPORTS = {
    "application/vnd.google-apps.document": ["docx", "odt", "rtf", "pdf", "txt", "html", "epub", "md"],
    "application/vnd.google-apps.spreadsheet": ["xlsx", "ods", "csv", "tsv", "pdf", "html"],
    "application/vnd.google-apps.presentation": ["pptx", "odp", "pdf", "txt"],
    "application/vnd.google-apps.drawing": ["svg", "png", "jpg", "pdf"],
}
# version, headRevisionId, webViewLink and copyRequiresWriterPermission feed manifest v2's source block (sources/gdrive.py).
FIELDS = ("nextPageToken,files(id,name,mimeType,size,md5Checksum,modifiedTime,createdTime,parents,shortcutDetails(targetId,targetMimeType),"
          "version,headRevisionId,webViewLink,copyRequiresWriterPermission)")
calls = 0


def get(params: dict, file_id: str = "") -> dict:
    global calls
    url = API + (f"/{file_id}" if file_id else "") + "?" + urllib.parse.urlencode(params)
    for attempt in range(5):
        calls += 1
        req = urllib.request.Request(url, headers={"authorization": "Bearer dummy-not-a-token"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (403, 429, 500, 502, 503) and attempt < 4:
                time.sleep(2 ** attempt)
                continue
            raise SystemExit(f"Drive API HTTP {e.code}: {e.read()[:300]!r}")
    raise SystemExit("unreachable")


def children(parent_ids: list[str]) -> list[dict]:
    out = []
    for i in range(0, len(parent_ids), 40):
        batch = parent_ids[i:i + 40]
        q = "(" + " or ".join(f"'{p}' in parents" for p in batch) + ") and trashed = false"
        tok = None
        while True:
            p = {"q": q, "fields": FIELDS, "pageSize": 1000, "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
            if tok:
                p["pageToken"] = tok
            d = get(p)
            out += d.get("files", [])
            tok = d.get("nextPageToken")
            if not tok:
                break
    return out


def enc(name: str) -> str:
    # rclone's local encoding on Linux (Slash, Dot) as observed: "/" becomes U+FF0F; "." and ".." become full-width dots.
    name = name.replace("/", "／")
    if name in (".", ".."):
        name = name.replace(".", "．")
    return name


def main() -> int:
    root, store = sys.argv[1], sys.argv[2]
    exports = (sys.argv[sys.argv.index("--exports") + 1] if "--exports" in sys.argv else "md,xlsx,pptx,pdf").split(",")
    rootmeta = get({"fields": "id,name,mimeType,trashed", "supportsAllDrives": "true"}, root)
    if rootmeta.get("mimeType") != FOLDER or rootmeta.get("trashed"):
        raise SystemExit(f"root {root} is not a folder in Drive (or is trashed)")
    items: list[dict] = []
    # Breadth-first. A folder is (drive id, disk path, ancestor ids) so shortcut loops are cut like rclone does.
    level = [(root, "", frozenset([root]))]
    while level:
        by_parent = {fid: (path, anc) for fid, path, anc in level}
        kids = children(list(by_parent))
        nxt = []
        for f in kids:
            for par in f.get("parents", []):
                if par not in by_parent:
                    continue
                ppath, anc = by_parent[par]
                mime = f["mimeType"]
                name = enc(f["name"])
                it = {"id": f["id"], "name": f["name"], "mime": mime, "modified": f.get("modifiedTime", ""),
                      "created": f.get("createdTime", ""), "parent": par}
                for src, dst in (("version", "version"), ("headRevisionId", "head"), ("webViewLink", "link")):
                    if f.get(src):
                        it[dst] = f[src]
                if f.get("copyRequiresWriterPermission"):
                    it["restricted"] = True
                target_mime = mime
                if mime == SHORTCUT:
                    sd = f.get("shortcutDetails") or {}
                    it["target"] = sd.get("targetId", "")
                    target_mime = sd.get("targetMimeType", "")
                    it["target_mime"] = target_mime
                if target_mime == FOLDER:
                    it["kind"] = "folder" if mime == FOLDER else "folder-shortcut"
                    it["path"] = ppath + name
                    tid = it.get("target", f["id"])
                    if tid in anc:
                        it["skip"] = "shortcut to a folder that contains it (loop); not followed"
                    else:
                        nxt.append((tid, ppath + name + "/", anc | {tid}))
                elif target_mime.startswith("application/vnd.google-apps."):
                    fmt = next((x for x in exports if x in SUPPORTS.get(target_mime, [])), None)
                    it["kind"] = "google"
                    it["path"] = ppath + name + ("." + fmt if fmt else "")
                    if not fmt:
                        kind = target_mime[len("application/vnd.google-apps."):]
                        kind = "third-party Drive app" if kind.startswith("drive-sdk") else kind
                        it["skip"] = f"Google {kind} file: Drive offers no export the sync uses, so it has no file on the disk"
                    if mime == SHORTCUT and not it.get("target"):
                        it["skip"] = "shortcut whose target is gone (dangling)"
                else:
                    it["kind"] = "file"
                    it["path"] = ppath + name
                    if mime == SHORTCUT and not target_mime:
                        it["skip"] = "shortcut whose target is gone or not readable (dangling)"
                    if "size" in f:
                        it["size"] = int(f["size"])
                    if f.get("md5Checksum"):
                        it["md5"] = f["md5Checksum"]
                items.append(it)
        level = nxt
    # Sizes and checksums of shortcut targets (rclone copies the target's bytes).
    tgt = [i for i in items if i["kind"] == "file" and i.get("target") and "size" not in i]
    for i in tgt[:500]:
        try:
            t = get({"fields": "size,md5Checksum,modifiedTime", "supportsAllDrives": "true"}, i["target"])
            if "size" in t:
                i["size"] = int(t["size"])
            if t.get("md5Checksum"):
                i["md5"] = t["md5Checksum"]
            i["modified"] = t.get("modifiedTime", i["modified"])
        except SystemExit:
            i["skip"] = "shortcut whose target is gone or not readable (dangling)"
    out = {"root_id": root, "root_name": rootmeta.get("name", ""), "listed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "api_calls": calls, "items": items}
    os.makedirs(store, exist_ok=True)
    tmp = os.path.join(store, ".drive.json.tmp")
    with open(tmp, "w") as fh:
        json.dump(out, fh, ensure_ascii=False)
    os.replace(tmp, os.path.join(store, "drive.json"))
    gate = []
    for i in items:
        isdir = i["kind"].startswith("folder")
        gid = f"{i['target']}\t{i['id']}" if i.get("target") else i["id"]
        gate.append({"p": i["path"], "id": gid, "d": isdir, "s": i.get("size", -1), "t": i.get("modified", "")})
    print(json.dumps({"event": "remote", "rootId": root, "files": gate, "items": len(items), "calls": calls}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
