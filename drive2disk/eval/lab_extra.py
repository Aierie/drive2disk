#!/usr/bin/env python3
"""More change cases through the deployed service, in the lab folder (synthetic files only):

  doc     edit the Google Doc "Lab notes" (exported to Markdown), time until the new text is searchable
  rename  rename the synced folder itself; the store must keep every file and keep syncing (gap 31)
  trash   trash the synced folder: nothing on the disk may be deleted and status must warn; then restore it

usage: lab_extra.py LAB_FOLDER_ID [doc] [rename] [trash]   (default: all three)
"""
import json, os, random, shlex, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "archil"))
import drive_driver as d  # noqa: E402
import ax  # noqa: E402

LAB = sys.argv[1]
steps = sys.argv[2:] or ["doc", "rename", "trash"]
S = "/mnt/archil/d/spike-d/store/lab"


def sh(cmd):
    return ax.run(f"cd {S} && {cmd}", ro=True, timeout=60).get("stdout") or ""


def emit(rec):
    print(json.dumps(rec), flush=True)


def until(pred, limit=300, every=3):
    t = time.time()
    while time.time() - t < limit:
        t0 = time.time()
        out = pred()
        if out:
            return out, t0
        time.sleep(every)
    return None, None


def file_count():
    return int(sh("find corpus -type f | wc -l").strip() or 0)


if "doc" in steps:
    doc = d.find(LAB, "Lab notes")
    marker = f"LABDOCEDIT{random.randrange(10**6):06d}"
    d.update_content(doc["id"], f"Lab notes\n\nLABDOC-QUOKKA\n{marker}\n", "text/plain")
    t = time.time()
    out, t0 = until(lambda: (lambda o: o if "Lab notes.md" in o else None)(sh(f"python3 drive2disk.py search {marker}")))
    emit({"case": "doc edit", "searchable_after_s": round(t0 - t, 1) if t0 else None, "out": (out or "")[:400]})

if "rename" in steps:
    before = file_count()
    name = d.api(f"{d.API}/{LAB}?fields=name")["name"]
    d.rename(LAB, name + " renamed")
    # A change inside the renamed folder proves the next walk still reads it.
    inv = d.find(LAB, "invoices")["id"]
    marker = f"LABAFTERRENAME{random.randrange(10**6):06d}"
    fid = d.upload(f"after rename {marker}.txt", inv, f"{marker}\n")
    t = time.time()
    out, t0 = until(lambda: (lambda o: o if marker in o and "files match" in o and not o.startswith("0 files") else None)(sh(f"python3 drive2disk.py search {marker}")))
    after = file_count()
    emit({"case": "synced folder renamed", "new_file_searchable_after_s": round(t0 - t, 1) if t0 else None, "files_before": before, "files_after": after,
          "status_head": sh("python3 drive2disk.py status | head -8")})
    d.delete(fid)
    d.rename(LAB, name)

if "trash" in steps:
    before = file_count()
    d.trash(LAB)
    t = time.time()
    out, t0 = until(lambda: (lambda o: o if "WARNING" in o else None)(sh("python3 drive2disk.py status | head -12")), limit=400)
    after = file_count()
    emit({"case": "synced folder trashed", "warning_after_s": round(t0 - t, 1) if t0 else None, "files_before": before, "files_after": after,
          "status_head": out})
    d.api(f"{d.API}/{LAB}?fields=id,trashed", "PATCH", {"trashed": False})
    t = time.time()
    out, t0 = until(lambda: (lambda o: o if "WARNING" not in o and ("outcome: synced" in o or "outcome: skipped" in o) else None)(sh("python3 drive2disk.py status | head -12")), limit=400)
    emit({"case": "synced folder restored", "clear_after_s": round(t0 - t, 1) if t0 else None, "files": file_count(), "status_head": out})
