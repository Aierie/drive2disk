#!/usr/bin/env python3
"""Time from a Drive change to searchable on the disk store, through the deployed service.

Each round follows one synthetic file through add, edit, rename and delete in the lab folder's invoices/,
then polls `drive2disk.py search` on the Archil disk (read-only exec, as an agent would) until the change
shows. The service runs on its own schedule; nothing here starts a sync.

usage: lab_latency.py LAB_FOLDER_ID [--rounds N] [--store spike-d/store/lab] [--out results.jsonl]
"""
import argparse, json, os, random, shlex, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "archil"))
import drive_driver as d  # noqa: E402
import ax  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("folder")
ap.add_argument("--rounds", type=int, default=3)
ap.add_argument("--store", default="spike-d/store/lab")
ap.add_argument("--out", default="-")
ap.add_argument("--poll", type=float, default=3.0)
ap.add_argument("--limit", type=float, default=300.0)
ap.add_argument("--jitter", type=float, default=70.0, help="wait 0..N s (uniform) before each change, so changes land at random points of the service's schedule")
a = ap.parse_args()
out = sys.stdout if a.out == "-" else open(a.out, "a")


def emit(rec):
    out.write(json.dumps(rec) + "\n")
    out.flush()
    if out is not sys.stdout:
        print(json.dumps(rec), flush=True)


def search(term):
    cmd = (f"cd /mnt/archil/d/{a.store} && python3 drive2disk.py search --json {shlex.quote(term)}; "
           "echo '#STATE'; python3 -c 'import json;s=json.load(open(\"state.json\"));print(json.dumps({k:s.get(k) for k in (\"synced_at\",\"extracted_at\",\"sync\")}))'")
    t0 = time.time()
    r = ax.run(cmd, ro=True, timeout=60)
    t1 = time.time()
    body, _, st = (r.get("stdout") or "").partition("#STATE")
    hits = [json.loads(x)["path"] for x in body.splitlines() if x.startswith("{")]
    try:
        state = json.loads(st.strip() or "{}")
    except ValueError:
        state = {}
    return hits, t0, t1, state


def pause():
    time.sleep(random.uniform(0, a.jitter))


def wait(op, term, ok, t_change, polls_out):
    deadline = t_change + a.limit
    n = 0
    while time.time() < deadline:
        hits, t0, t1, state = search(term)
        n += 1
        if ok(hits):
            emit({"op": op, "term": term, "seconds_lo": round(t0 - t_change, 1), "seconds_hi": round(t1 - t_change, 1),
                  "polls": n, "hits": hits, "state": state, "changed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t_change))})
            return True
        time.sleep(a.poll)
    emit({"op": op, "term": term, "timeout": a.limit, "polls": n, "hits": hits, "state": state})
    return False


inv = d.find(a.folder, "invoices")["id"]
for rnd in range(1, a.rounds + 1):
    tag = f"{random.randrange(10**6):06d}"
    t_add, t_edit = f"LABADD{tag}", f"LABEDIT{tag}"
    name = f"INV-LAT-{tag}.txt"
    new_name = f"INV-LAT-{tag} renamed.txt"
    path, new_path = f"invoices/{name}", f"invoices/{new_name}"

    pause()
    fid = d.upload(name, inv, f"INVOICE INV-LAT-{tag}\nBill to: Harrowgate Tools Inc\nmarker {t_add}\nTotal 1,234.56\n")
    t = time.time()
    wait("add", t_add, lambda h: path in h, t, None)

    pause()
    d.update_content(fid, f"INVOICE INV-LAT-{tag}\nBill to: Harrowgate Tools Inc\nmarker {t_edit}\nTotal 2,345.67\n")
    t = time.time()
    wait("edit", t_edit, lambda h: path in h, t, None)

    pause()
    d.rename(fid, new_name)
    t = time.time()
    wait("rename", t_edit, lambda h: new_path in h and path not in h, t, None)

    how = "trash" if rnd % 2 == 0 else "delete"
    pause()
    (d.trash if how == "trash" else d.delete)(fid)
    t = time.time()
    wait(how, t_edit, lambda h: not h, t, None)
