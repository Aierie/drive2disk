#!/usr/bin/env python3
"""Write-back (beta): send files of a space to Drive, from an Archil exec VM that mounts the space read-only.

    WB_JOB_B64=<base64 JSON> wb-upload.py ROOT

The job: {"ops":[{"path","size","mtimeMs","id"|null,"parent","name","props":{...}}], "budget_s": N, "base": URL?}.
"id" null makes a new file in "parent"; otherwise the file "id" gets the new bytes as a new revision (its name and
place are the Durable Object's business). Each file goes up with Drive's resumable upload, so Drive shows either the
old bytes or the whole new ones, never part of a file.

No credential in the VM: requests carry a dummy bearer and Archil's egress policy puts the real token on
www.googleapis.com (the session URI of an upload is on the same host). Nothing here prints a URL: a resumable
session URI is itself a credential for that upload.

One JSON line per op: {"event":"up","path",...,"ok":true,"id","md5","size","torn":bool} or
{"event":"up","path",...,"ok":false,"why":...}. Then {"event":"updone","sent":N,"bytes":N}.
A file whose size or mtime differ from the job's is not sent (it changed since the listing); one that changed while
it was sent is reported torn (the Durable Object sends it again once it is quiet).
"""
import base64
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request

CHUNK = 32 * 1024 * 1024        # a multiple of 256 KiB, as resumable uploads require
if os.environ.get("WB_CHUNK"):  # tests: smaller chunks, to go through the multi-chunk path with small files
    CHUNK = max(1, int(os.environ["WB_CHUNK"]) // (256 * 1024)) * 256 * 1024


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):   # a 308 from a resumable upload means "go on", not "go elsewhere"
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def call(method, url, data=None, headers=None, timeout=120):
    """(status, headers, body bytes). HTTP errors are answers, not exceptions."""
    h = {"authorization": "Bearer dummy-not-a-token"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with OPENER.open(req, timeout=timeout) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def why(status, body):
    try:
        e = json.loads(body).get("error", {})
        reason = (e.get("errors") or [{}])[0].get("reason", "")
        return f"HTTP {status} {reason}: {str(e.get('message', ''))[:200]}".strip()
    except Exception:
        return f"HTTP {status}"


def stat_of(path):
    try:
        st = os.stat(path)
        return st.st_size, st.st_mtime_ns // 1_000_000
    except OSError:
        return None


def send(root, base, op):
    """One file. Returns the result line (without "event")."""
    full = os.path.join(root, op["path"])
    before = stat_of(full)
    if before is None:
        return {"ok": False, "why": "gone from the space since the listing", "changed": True}
    if before != (op["size"], op["mtimeMs"]):
        return {"ok": False, "why": "changed since the listing", "changed": True}
    size = op["size"]
    fields = "fields=id,md5Checksum,size"
    if op.get("id"):
        meta = {"appProperties": op["props"]}
        url, method = f"{base}/upload/drive/v3/files/{op['id']}?uploadType=resumable&{fields}", "PATCH"
    else:
        meta = {"name": op["name"], "parents": [op["parent"]], "appProperties": op["props"]}
        url, method = f"{base}/upload/drive/v3/files?uploadType=resumable&{fields}", "POST"
    for attempt in range(4):
        st, hd, body = call(method, url, json.dumps(meta).encode(), {"content-type": "application/json; charset=UTF-8",
                                                                     "x-upload-content-type": "application/octet-stream",
                                                                     "x-upload-content-length": str(size)})
        if st in (429, 500, 502, 503, 504) or (st == 403 and b"RateLimitExceeded" in body):
            time.sleep(2 ** attempt)
            continue
        break
    if st == 404 and op.get("id"):
        return {"ok": False, "why": "its Drive copy is gone", "gone": True}
    if st == 403 and b"storageQuotaExceeded" in body:
        return {"ok": False, "why": "Drive storage is full", "fatal": True}
    if st != 200 or not hd.get("location"):
        return {"ok": False, "why": "starting the upload: " + why(st, body), **({"fatal": True} if st == 401 else {})}
    session = hd["location"]
    md5 = hashlib.md5()
    final = None
    with open(full, "rb") as f:
        if size == 0:
            st, hd, body = call("PUT", session, b"", {"content-length": "0"})
            final = (st, body)
        offset = 0
        while size and offset < size:
            f.seek(offset)
            chunk = f.read(min(CHUNK, size - offset))
            if not chunk:
                return {"ok": False, "why": "the file got shorter while it was sent", "changed": True}
            end = offset + len(chunk) - 1
            for attempt in range(4):
                st, hd, body = call("PUT", session, chunk, {"content-range": f"bytes {offset}-{end}/{size}"}, timeout=300)
                if st in (500, 502, 503, 504, 429):
                    time.sleep(2 ** attempt)
                    # Ask where Drive is: it may hold more (or less) of the chunk than we think.
                    st, hd, body = call("PUT", session, b"", {"content-range": f"bytes */{size}"})
                    if st in (308, 200, 201):
                        break          # 308: go on from where Drive is (below); 200/201: it has the whole file
                    continue
                break
            if st == 308:
                rng = hd.get("range")
                got = int(rng.split("-")[1]) + 1 if rng else 0
                if got > offset:
                    md5.update(chunk[: got - offset])
                offset = got
                continue
            if st in (200, 201):
                md5.update(chunk)
                offset = end + 1
                final = (st, body)
                break
            return {"ok": False, "why": "sending: " + why(st, body)}
    if final is None or final[0] not in (200, 201):
        return {"ok": False, "why": "the upload did not finish"}
    try:
        j = json.loads(final[1])
    except Exception:
        return {"ok": False, "why": "Drive's answer could not be read"}
    after = stat_of(full)
    ours = md5.hexdigest()
    return {"ok": True, "id": j.get("id"), "md5": j.get("md5Checksum"), "size": int(j.get("size", -1)),
            "torn": after != before, "mismatch": bool(j.get("md5Checksum")) and j.get("md5Checksum") != ours}


def main():
    root = sys.argv[1]
    job = json.loads(base64.b64decode(os.environ["WB_JOB_B64"]))
    base = job.get("base") or "https://www.googleapis.com"
    deadline = time.time() + float(job.get("budget_s", 200))
    sent = nbytes = 0
    stop = None
    for op in job["ops"]:
        if stop or time.time() > deadline:
            r = {"ok": False, "why": stop or "deferred to the next round (time)", "deferred": True}
        else:
            try:
                r = send(root, base, op)
            except Exception as e:      # one file's failure is that file's, never the batch's
                r = {"ok": False, "why": f"{type(e).__name__}: {str(e)[:200]}"}
            if r.get("fatal"):
                stop = r["why"]
            if r.get("ok"):
                sent += 1
                nbytes += op["size"]
        print(json.dumps({"event": "up", "path": op["path"], **r}, ensure_ascii=False), flush=True)
    print(json.dumps({"event": "updone", "sent": sent, "bytes": nbytes}), flush=True)


if __name__ == "__main__":
    main()
