#!/usr/bin/env python3
"""Test driver for the Drive folder the sync reads: creates and changes files through the Worker's
full-access test route (/d-gwrite, token "google-rw"; the token stays in the Durable Object).

Used for the lab folder (fixture with the odd cases) and the add / edit / rename / delete latency runs.
The admin key is added by this environment's egress proxy (or taken from $D_ADMIN_KEY).
"""
from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request

W = os.environ.get("DS_WORKER", "https://archil-spike-d.example.workers.dev")
API = "https://www.googleapis.com/drive/v3/files"
UP = "https://www.googleapis.com/upload/drive/v3/files"
FOLDER = "application/vnd.google-apps.folder"


def worker(path: str, body=None, method="POST", timeout=320) -> dict:
    req = urllib.request.Request(W + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"content-type": "application/json", "user-agent": "drive2disk-test-driver/1", "x-admin-key": os.environ.get("D_ADMIN_KEY", "proxy-injected")})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def api(url: str, method="GET", body=None, content_type: str | None = None) -> dict:
    op = {"kind": "api", "url": url, "method": method}
    if body is not None:
        op["body"] = body
    if content_type:
        op["contentType"] = content_type
    r = worker("/d-gwrite", op)
    if r.get("status", 0) >= 300 or "error" in r:
        raise RuntimeError(f"{method} {url}: {r}")
    return r["json"]


def children(parent: str) -> list[dict]:
    q = urllib.parse.quote(f"'{parent}' in parents and trashed = false")
    return api(f"{API}?q={q}&fields=files(id,name,mimeType,modifiedTime)&pageSize=1000").get("files", [])


def find(parent: str, name: str) -> dict | None:
    return next((f for f in children(parent) if f["name"] == name), None)


def mkfolder(name: str, parent: str) -> str:
    return api(f"{API}?fields=id", "POST", {"name": name, "mimeType": FOLDER, "parents": [parent]})["id"]


def create_native(name: str, parent: str, mime: str) -> str:
    return api(f"{API}?fields=id", "POST", {"name": name, "mimeType": mime, "parents": [parent]})["id"]


def shortcut(name: str, parent: str, target: str) -> str:
    return api(f"{API}?fields=id", "POST", {"name": name, "mimeType": "application/vnd.google-apps.shortcut",
                                           "parents": [parent], "shortcutDetails": {"targetId": target}})["id"]


def upload(name: str, parent: str, text: str, mime: str = "text/plain", convert_to: str | None = None) -> str:
    """Multipart upload of a text file (convert_to: e.g. a Google Doc mime type to import it)."""
    b = "dsboundary7c1f"
    meta = {"name": name, "parents": [parent], **({"mimeType": convert_to} if convert_to else {})}
    body = (f"--{b}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n"
            f"--{b}\r\nContent-Type: {mime}\r\n\r\n{text}\r\n--{b}--")
    return api(f"{UP}?uploadType=multipart&fields=id", "POST", body, f"multipart/related; boundary={b}")["id"]


def update_content(file_id: str, text: str, mime: str = "text/plain") -> dict:
    return api(f"{UP}/{file_id}?uploadType=media&fields=id,modifiedTime", "PATCH", text, mime)


def rename(file_id: str, new_name: str) -> dict:
    return api(f"{API}/{file_id}?fields=id,name,modifiedTime", "PATCH", {"name": new_name})


def delete(file_id: str) -> None:
    worker("/d-gwrite", {"kind": "api", "url": f"{API}/{file_id}", "method": "DELETE"})


def trash(file_id: str) -> dict:
    return api(f"{API}/{file_id}?fields=id,trashed", "PATCH", {"trashed": True})


def now() -> float:
    return time.time()
