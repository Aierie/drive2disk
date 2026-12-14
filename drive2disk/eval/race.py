#!/usr/bin/env python3
"""Changes made in Drive while a sync walk is running (the mid-walk window).

    python3 drive2disk/eval/race.py KEY OUT_DIR [--trials N] [--seed S] [--ref-as ref] [--no-ref]

KEY is the store of a synced test folder in this account's own drive (synthetic data). Each trial:
 1. before the walk: edits PRE plain-text files (so the walk has a copy queue), and picks targets;
 2. starts a sync (/ds/sync) and, at random times while the walk runs, makes one change of each kind:
    edit_copied, edit_listed (both on pre-edited files), add_listed, delete_listed, move_in (file from one folder
    into another), rename_folder, edit_gdoc;
 3. when the walk is ready: snapshot A (disk: path, size, md5 of corpus/; manifest: path, id, state, text_sha);
 4. waits for the next sync to finish (the tick that sees the changes): snapshot B;
 5. a fresh sync of the same folder into a second store (/ds/add?as=ref, removed and added again): snapshot R;
    divergences = B vs R by path, Drive ID, md5 and text_sha.
Each change is classified after the fact from rclone's per-file log of that walk (-vv: every object's compare or
copy, with its time): "landed in the walk" when the change time lies between the first and last event of the walk,
and its kind is checked against the events of its file and folders (e.g. move_in: the target folder had events
before the change, the source folder only after). The run logs are kept by the Worker at spike-d/.runs/<key>/ when
test flags are set (/ds/testflags).
Writes OUT_DIR/trial-<n>.json with every timestamp, classification, snapshot summary and divergence. File names are
synthetic; Drive IDs are written only to OUT_DIR (scratch), never to the repository.
"""
from __future__ import annotations

import json
import random
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import drive_driver as d  # noqa: E402

AX = [sys.executable, str(HERE.parent / "archil" / "ax.py"), "run", "--json"]
STORE = "/mnt/archil/d/spike-d/store"
RUNS = "/mnt/archil/d/spike-d/.runs"
FOLDER = "application/vnd.google-apps.folder"
DOC = "application/vnd.google-apps.document"
PRE = 30


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def ts(s: str) -> float:
    s = s.replace("Z", "+00:00")
    if "." in s:                                        # rclone writes nanoseconds
        head, frac = s.split(".", 1)
        num = "".join(ch for ch in frac if ch.isdigit())
        rest = frac[len(num):]
        s = f"{head}.{num[:6]}{rest}"
    return datetime.fromisoformat(s).timestamp()


def ax(cmd: str, ro=True, timeout=300) -> str:
    r = subprocess.run(AX[:3] + (["--ro"] if ro else []) + ["--json", "--timeout", str(timeout), cmd], capture_output=True, text=True)
    j = json.loads(r.stdout or "{}")
    if j.get("exitCode") not in (0, None):
        raise RuntimeError(f"exec failed: {(j.get('stderr') or '')[:300]}")
    return j.get("stdout") or ""


def folder(key: str) -> dict:
    return next(x for x in d.worker("/ds/folders?ticks=0", method="GET")["folders"] if x["key"] == key)


def detail(f: dict) -> dict:
    v = f.get("detail") or {}
    return json.loads(v) if isinstance(v, str) else v


def wait(key: str, cond, limit=1800, every=3) -> dict:
    t0 = time.time()
    while time.time() - t0 < limit:
        try:
            f = folder(key)
            if cond(f):
                return f
        except StopIteration:
            pass
        time.sleep(every)
    raise TimeoutError(f"{key}: condition not met in {limit} s")


def snapshot(key: str) -> dict:
    """Disk files with md5, manifest records, drive.json items: what the store holds right now."""
    root = f"{STORE}/{key}"
    out = ax(f"cd {root} && (cd corpus && find . -type f ! -name '*.rcpart' -print0 | xargs -0 md5sum) ; echo '@@MANIFEST'; cat manifest.jsonl; "
             f"echo '@@DRIVE'; cat drive.json; echo '@@SERVICE'; cat service.json")
    disk_part, rest = out.split("@@MANIFEST\n", 1)
    man_part, rest = rest.split("@@DRIVE\n", 1)
    drive_part, svc = rest.split("@@SERVICE\n", 1)
    disk = {}
    for ln in disk_part.splitlines():
        if ln.strip():
            md5, p = ln.split("  ", 1)
            disk[p[2:] if p.startswith("./") else p] = md5
    man = {}
    for ln in man_part.splitlines():
        if ln.strip():
            r = json.loads(ln)
            man[r["path"]] = {"id": r.get("id"), "state": r.get("state"), "text_sha": (r.get("content") or {}).get("text_sha"),
                              "md5": ((r.get("source") or {}).get("rev") or {}).get("md5")}
    drive = json.loads(drive_part) if drive_part.strip() else {}
    return {"at": now(), "disk": disk, "manifest": man, "drive_items": len(drive.get("items", [])),
            "service": json.loads(svc) if svc.strip() else {}}


def diff(a: dict, b: dict) -> list[dict]:
    out = []
    for p in sorted(set(a["disk"]) | set(b["disk"])):
        if a["disk"].get(p) != b["disk"].get(p):
            out.append({"kind": "disk", "path": p, "store": a["disk"].get(p), "fresh": b["disk"].get(p)})
    for p in sorted(set(a["manifest"]) | set(b["manifest"])):
        x, y = a["manifest"].get(p), b["manifest"].get(p)
        if (x or {}).get("id") != (y or {}).get("id") or (x or {}).get("text_sha") != (y or {}).get("text_sha") \
                or (x or {}).get("state") != (y or {}).get("state"):
            out.append({"kind": "manifest", "path": p, "store": x, "fresh": y})
    return out


def run_events(key: str, started: str) -> list[dict]:
    """rclone's JSON log lines with an object, from every round of the walk that started at `started`."""
    stem = started.replace(":", "").replace(".", "")
    out = ax(f"cat {RUNS}/{key}/{stem}-r*.jsonl 2>/dev/null || true")
    ev = []
    for ln in out.splitlines():
        if '"object"' not in ln:
            continue
        try:
            j = json.loads(ln)
        except ValueError:
            continue
        if j.get("object") and j.get("time"):
            ev.append({"t": ts(j["time"]), "object": j["object"], "msg": j.get("msg", ""), "level": j.get("level")})
    return ev


def dirname(p: str) -> str:
    return p.rpartition("/")[0]


def classify(changes: list[dict], ev: list[dict]) -> None:
    if not ev:
        for c in changes:
            c["landed"] = "unknown: no run log"
        return
    first, last = min(e["t"] for e in ev), max(e["t"] for e in ev)
    by_dir: dict[str, list[float]] = {}
    by_obj: dict[str, list[dict]] = {}
    for e in ev:
        by_dir.setdefault(dirname(e["object"]), []).append(e["t"])
        by_obj.setdefault(e["object"], []).append(e)
    listed = lambda dpath, t: any(x < t for x in by_dir.get(dpath, []))     # some object of that folder seen before t
    for c in changes:
        t = ts(c["at"])
        c["walk"] = {"first_event": first, "last_event": last, "change": t}
        if not (first <= t <= last):
            c["landed"] = "outside the walk"
            continue
        k, p = c["kind"], c.get("path", "")
        oe = by_obj.get(p, [])
        if k == "edit_copied":
            copied = [e["t"] for e in oe if "Copied" in e["msg"]]
            c["landed"] = "yes" if copied and min(copied) < t else "no: not copied before the change"
        elif k == "edit_listed":
            copied = [e["t"] for e in oe if "Copied" in e["msg"]]
            c["landed"] = "yes" if listed(dirname(p), t) and (not copied or min(copied) > t) else "no: folder not listed before, or file already copied"
        elif k in ("add_listed", "delete_listed"):
            c["landed"] = "yes" if listed(dirname(p) if k == "delete_listed" else c["folder_path"], t) else "no: folder not listed before the change"
        elif k == "move_in":
            src_done, dst_done = listed(dirname(p), t), listed(c["to_folder_path"], t)
            c["landed"] = "yes" if dst_done and not src_done else f"no: source listed={src_done}, target listed={dst_done}"
        elif k == "rename_folder":
            inside = [x for x in by_dir if x == c["folder_path"] or x.startswith(c["folder_path"] + "/")]
            before = any(listed(x, t) for x in inside)
            after = any(any(y > t for y in by_dir[x]) for x in inside)
            c["landed"] = "yes" if before or after else "no: folder never seen"
            c["folder_seen"] = {"before": before, "after": after}
        elif k == "edit_gdoc":
            c["landed"] = "yes (Google files are fetched by ID after the copy; the walk window is the sync window)"


def plan_targets(snap: dict, drive: dict, rng: random.Random) -> dict:
    items = drive["items"]
    folders = {i["id"]: i for i in items if i.get("mime") == FOLDER or i.get("kind") == "folder"}
    files = [i for i in items if i.get("kind") == "file" and i["path"] in snap["disk"]]
    plain = [i for i in files if i["path"].endswith((".txt", ".md", ".csv")) and i.get("mime", "").startswith("text/")]
    docs = [i for i in items if i.get("mime") == DOC]
    fpath = {fid: f["path"] for fid, f in folders.items()}
    fpath[drive["root_id"]] = ""
    rng.shuffle(plain)
    pre = plain[:PRE]
    others = [i for i in files if i not in pre]
    rng.shuffle(others)
    dir_ids = [fid for fid in fpath if any(i["parent"] == fid for i in files)]
    return {"pre": pre, "others": others, "docs": docs, "folders": folders, "fpath": fpath, "dir_ids": dir_ids}


def apply(kind: str, tg: dict, rng: random.Random, n: int, t_walk: float) -> dict:
    """Make one change through the Drive API now; return what was done (Drive IDs only to the scratch output)."""
    at = now()
    rec = {"kind": kind, "at": at}
    tag = f"RACE-{n}-{kind.upper()}-MARK"
    if kind in ("edit_copied", "edit_listed"):
        f = tg["pre"].pop()
        d.update_content(f["id"], f"{tag} edited mid-walk 1,234.56\n", "text/plain")
        rec.update(path=f["path"], id=f["id"])
    elif kind == "add_listed":
        fid = rng.choice(tg["dir_ids"])
        name = f"race-added-{n}-{int(t_walk)}.txt"
        rec.update(id=d.upload(name, fid, f"{tag} added mid-walk\n"), folder_path=tg["fpath"][fid],
                   path=(tg["fpath"][fid] + "/" if tg["fpath"][fid] else "") + name)
    elif kind == "delete_listed":
        f = tg["others"].pop()
        d.trash(f["id"])
        rec.update(path=f["path"], id=f["id"])
    elif kind == "move_in":
        f = tg["others"].pop()
        to = rng.choice([x for x in tg["dir_ids"] if x != f["parent"]])
        d.api(f"{d.API}/{f['id']}?addParents={to}&removeParents={f['parent']}&fields=id", "PATCH", {})
        rec.update(path=f["path"], id=f["id"], to_folder_path=tg["fpath"][to])
    elif kind == "rename_folder":
        cand = [fid for fid in tg["folders"] if tg["fpath"].get(fid)]
        fid = rng.choice(cand)
        new = tg["folders"][fid]["name"] + f" (renamed {n})"
        d.rename(fid, new)
        rec.update(id=fid, folder_path=tg["fpath"][fid], new_name=new)
    elif kind == "edit_gdoc":
        g = rng.choice(tg["docs"])
        d.api(f"{d.UP}/{g['id']}?uploadType=media&fields=id", "PATCH", f"<p>{tag} 4,321.00</p>", "text/html")
        rec.update(path=g["path"], id=g["id"])
    rec["done"] = now()
    return rec


KINDS = ["edit_copied", "edit_listed", "add_listed", "delete_listed", "move_in", "rename_folder", "edit_gdoc"]


def trial(key: str, n: int, rng: random.Random, out: Path, ref_as: str | None) -> dict:
    f = wait(key, lambda f: f["state"] == "ready", limit=1800)
    s0 = snapshot(key)
    drive = json.loads(ax(f"cat {STORE}/{key}/drive.json"))
    tg = plan_targets(s0, drive, rng)
    for i, x in enumerate(tg["pre"]):                    # a copy queue for this walk
        d.update_content(x["id"], f"RACE-{n}-PRE-{i} queued edit 9.99\n", "text/plain")
    tg["pre"] = list(reversed(tg["pre"]))
    t_start = now()
    d.worker(f"/ds/sync?key={key}", {})
    f = wait(key, lambda f: f["state"] == "syncing" and f.get("phase") in ("listing", "copying"), limit=120, every=1)
    started = json.loads(f["detail"]).get("startedAt") if isinstance(f.get("detail"), str) else detail(f).get("startedAt")
    f = wait(key, lambda f: f.get("phase") == "copying" or f["state"] != "syncing", limit=300, every=1)
    t_copy = time.time()
    kinds = KINDS[:]
    rng.shuffle(kinds)
    delays = sorted(rng.uniform(1, 75) for _ in kinds)  # random moments inside the (slowed) copy phase
    changes = []
    for k, dl in zip(kinds, delays):
        time.sleep(max(0.0, t_copy + dl - time.time()))
        if folder(key)["state"] != "syncing":
            changes.append({"kind": k, "at": now(), "skipped": "walk already over"})
            continue
        try:
            changes.append(apply(k, tg, rng, n, t_copy))
        except Exception as e:                           # record and carry on
            changes.append({"kind": k, "at": now(), "error": str(e)[:300]})
    fa = wait(key, lambda f: f["state"] in ("ready", "error"), limit=1800)
    a = snapshot(key)
    ev = run_events(key, started)
    classify([c for c in changes if "path" in c or "folder_path" in c], ev)
    # the next sync: the tick that reads the feed marks the folder dirty and syncs it again
    fb = wait(key, lambda f: f["state"] in ("ready", "error") and not f.get("pendingChanges") and f.get("lastSyncedAt") and f["lastSyncedAt"] > fa.get("lastSyncedAt", ""), limit=1800)
    b = snapshot(key)
    res = {"trial": n, "key": key, "walk_started": started, "sync_requested": t_start, "changes": changes,
           "walk_end": {"state": fa["state"], "lastSyncedAt": fa.get("lastSyncedAt"), "summary": fa.get("summary"), "error": fa.get("lastError")},
           "next_sync": {"state": fb["state"], "lastSyncedAt": fb.get("lastSyncedAt"), "summary": fb.get("summary")},
           "events": len(ev), "after_walk_vs_before": len(diff(s0, a))}
    # what the store showed right after the walk, for each change
    res["after_walk"] = {c["kind"]: look(a, c) for c in changes if "path" in c or "folder_path" in c}
    res["after_next"] = {c["kind"]: look(b, c) for c in changes if "path" in c or "folder_path" in c}
    if ref_as:
        ref = f"{key}-{ref_as}"
        try:
            d.worker(f"/ds/remove?key={ref}", {})
            wait(ref, lambda f: False, limit=1) if False else None
        except Exception:
            pass
        t0 = time.time()
        while time.time() - t0 < 300:
            if not any(x["key"] == ref for x in d.worker("/ds/folders?ticks=0", method="GET")["folders"]):
                break
            time.sleep(5)
        link = f"https://drive.google.com/drive/folders/{drive['root_id']}"
        d.worker(f"/ds/add?link={urllib.parse.quote(link)}&as={ref_as}", {})
        wait(ref, lambda f: f["state"] in ("ready", "error") and f.get("lastSyncedAt"), limit=2400, every=10)
        r = snapshot(ref)
        b2 = snapshot(key)                              # the store again, at the time of the reference
        res["divergences"] = diff(b2, r)
        res["reference"] = {"key": ref, "files": len(r["disk"]), "records": len(r["manifest"])}
    (out / f"trial-{n}.json").write_text(json.dumps(res, indent=1))
    return res


def look(s: dict, c: dict) -> dict:
    p = c.get("path")
    o = {}
    if p:
        o["disk"] = p in s["disk"]
        o["manifest"] = s["manifest"].get(p, {}).get("state")
        if c.get("id"):
            o["manifest_paths_for_id"] = [q for q, r in s["manifest"].items() if r.get("id") == c["id"]]
    if c.get("to_folder_path") is not None:
        base = p.rpartition("/")[2]
        np = (c["to_folder_path"] + "/" if c["to_folder_path"] else "") + base
        o["disk_at_target"] = np in s["disk"]
    if c["kind"] == "rename_folder":
        old = c["folder_path"]
        new = old.rpartition("/")[0] + ("/" if "/" in old else "") + c["new_name"]
        o["files_under_old"] = sum(1 for q in s["disk"] if q.startswith(old + "/"))
        o["files_under_new"] = sum(1 for q in s["disk"] if q.startswith(new + "/"))
    return o


def main() -> int:
    key, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    trials = int(sys.argv[sys.argv.index("--trials") + 1]) if "--trials" in sys.argv else 1
    seed = int(sys.argv[sys.argv.index("--seed") + 1]) if "--seed" in sys.argv else int(time.time())
    first = int(sys.argv[sys.argv.index("--first") + 1]) if "--first" in sys.argv else 1
    ref_as = None if "--no-ref" in sys.argv else (sys.argv[sys.argv.index("--ref-as") + 1] if "--ref-as" in sys.argv else "ref")
    rng = random.Random(seed)
    for n in range(first, first + trials):
        r = trial(key, n, rng, out, ref_as)
        print(json.dumps({"trial": n, "seed": seed, "landed": {c["kind"]: c.get("landed", c.get("error") or c.get("skipped")) for c in r["changes"]},
                          "after_walk": r["after_walk"], "after_next": r["after_next"],
                          "divergences": len(r.get("divergences", [])) if "divergences" in r else "no reference"}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
