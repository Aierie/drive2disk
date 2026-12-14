#!/usr/bin/env python3
"""Trash a synced folder in Drive and restore it, through the one-click engine (synthetic folder only).
The store must keep every file while the folder is trashed, the folder must show the error, and it must recover
after the restore. usage: trash_case.py FOLDER_ID"""
import json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "..", "archil"))
import drive_driver as d  # noqa: E402
import ax  # noqa: E402
FID = sys.argv[1]

def folders():
    return d.worker("/ds/folders", method="GET")["folders"]

def row():
    return next(f for f in folders() if f["driveId"] == FID)

def files(store):
    return int((ax.run(f"find /mnt/archil/d/{store}/corpus -type f | wc -l", ro=True, timeout=60).get("stdout") or "0").strip())

def emit(**k):
    print(json.dumps({"at": time.strftime("%H:%M:%SZ", time.gmtime()), **k}), flush=True)

r = d.worker("/ds/add?link=" + FID)
key = r.get("key") or r.get("folder", {}).get("key")
t = time.time()
while row()["state"] != "ready" and time.time() - t < 300: time.sleep(3)
f = row(); n0 = files(f["store"]); emit(step="ready", key=f["key"], files=n0, state=f["state"])
d.trash(FID); t = time.time()
while time.time() - t < 400:
    f = row()
    if f["state"] == "error" or f.get("lastError"): break
    time.sleep(5)
emit(step="trashed", after_s=round(time.time() - t, 1), state=f["state"], error=f.get("lastError"), files=files(f["store"]))
d.api(f"{d.API}/{FID}?fields=id,trashed", "PATCH", {"trashed": False}); t = time.time()
while time.time() - t < 400:
    f = row()
    if f["state"] == "ready" and not f.get("lastError"): break
    time.sleep(5)
emit(step="restored", after_s=round(time.time() - t, 1), state=f["state"], error=f.get("lastError"), files=files(f["store"]))
