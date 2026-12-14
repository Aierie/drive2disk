#!/usr/bin/env python3
"""Edit one file in a synced folder and time until the new text is searchable in that folder's store,
through the deployed service's own schedule (nothing here starts a sync).

usage: edit_reach.py FOLDER_ID STORE_KEY "relative/path/in/folder" [--doc] [--jitter 70]
  --doc  the file is a Google Doc (found as NAME, searched as NAME.md)
Prints one JSON line; the edit is synthetic text with a random marker.
"""
import argparse, json, os, random, shlex, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "archil"))
import drive_driver as d  # noqa: E402
import ax  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("folder")
ap.add_argument("store")
ap.add_argument("path")
ap.add_argument("--doc", action="store_true")
ap.add_argument("--jitter", type=float, default=0.0)
ap.add_argument("--limit", type=float, default=400.0)
a = ap.parse_args()

parent = a.folder
*dirs, name = a.path.split("/")
for p in dirs:
    parent = d.find(parent, p)["id"]
f = d.find(parent, name)
marker = f"EDITREACH{random.randrange(10**6):06d}"
on_disk = a.path + (".md" if a.doc else "")
S = f"/mnt/archil/d/spike-d/store/{a.store}"

time.sleep(random.uniform(0, a.jitter))
d.update_content(f["id"], f"{name}\n\nEdited for the edit-to-search test.\n{marker}\n", "text/plain")
t = time.time()
n = 0
while time.time() - t < a.limit:
    t0 = time.time()
    r = ax.run(f"cd {S} && python3 drive2disk.py search --json {marker}", ro=True, timeout=60)
    t1 = time.time()
    n += 1
    hits = [json.loads(x)["path"] for x in (r.get("stdout") or "").splitlines() if x.startswith("{")]
    if on_disk in hits:
        print(json.dumps({"store": a.store, "file": on_disk, "marker": marker, "seconds_lo": round(t0 - t, 1), "seconds_hi": round(t1 - t, 1),
                          "polls": n, "changed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))}), flush=True)
        sys.exit(0)
    time.sleep(3)
print(json.dumps({"store": a.store, "file": on_disk, "marker": marker, "timeout": a.limit, "polls": n}), flush=True)
sys.exit(1)
