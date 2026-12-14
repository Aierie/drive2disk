#!/usr/bin/env python3
"""Search recall on one company's prepared store, with no model in the loop.

For every invoice the generator made for the company, search the store by the
invoice number and by the total, and count whether the invoice's own file is
among the hits and at which match strength. Needs the world's private folder.

    python3 drive2disk/eval/recall.py STORE_DIR vouchbench/worlds/v1 [--company harrowgate-tools-inc]

STORE_DIR is a drive2disk store whose corpus/ holds that company's files at
the same relative paths as worlds/v1/public/<company>/.
"""
import argparse, collections, functools, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import drive2disk as ds

ap = argparse.ArgumentParser()
ap.add_argument("store"); ap.add_argument("world")
ap.add_argument("--company", default="harrowgate-tools-inc")
ap.add_argument("--noext", action="store_true", help="match store paths to the key without the extension (exports of Google files)")
ap.add_argument("--ids", metavar="MAP_JSON", help="match through Drive IDs: MAP_JSON (eval/native_copy.py) maps world path -> {id}; a record or "
                "hit whose id is in it stands for that world path, whatever its store path (twins named 'X~1AbCdEfG.gdoc' count)")
a = ap.parse_args()
key = (lambda p: p.rsplit(".", 1)[0]) if a.noext else (lambda p: p)
id2world = {v["id"]: w for w, v in json.loads(Path(a.ids).read_text()).items()} if a.ids else {}


def rkey(x: dict) -> str:
    """The key a manifest record or search hit stands for."""
    w = id2world.get(x.get("id") or x.get("drive_id") or "")
    return w if w is not None else key(x["path"])


wkey = (lambda p: p) if a.ids else key

ds.Store.read_text = functools.lru_cache(maxsize=None)(ds.Store.read_text)
store = ds.Store(a.store); recs = store.manifest()
have = {rkey(r) for r in recs if not (r.get("content") or {}).get("alias_of")}
docs = [json.loads(l) for l in open(Path(a.world) / "private" / "docs.jsonl")]
docs = [d for d in docs if d["company"] == a.company and d["kind"] == "invoice" and d.get("invoice_no")]
res = collections.Counter(); other = collections.Counter(); misses = []; absent = 0
for d in docs:
    if wkey(d["path"]) not in have:
        absent += 1; continue
    scan = d["fmt"].startswith("scan"); poor = d["poor"] in (True, "True")
    grp = "scan-poor" if scan and poor else "scan-clean" if scan else "text"
    for what, q in (("number", d["invoice_no"]), ("total", f"{int(d['total_cents'])/100:,.2f}")):
        hits, _ = ds.search(store, [q], recs=recs)
        h = next((x for x in hits if rkey(x) == wkey(d["path"])), None)
        res[grp, what, "n"] += 1; res[grp, what, h["match"] if h else "miss"] += 1
        if not h: misses.append((grp, what, q, d["path"]))
        if what == "number":
            other[grp] += sum(1 for x in hits if x["match"] == "approx" and rkey(x) != wkey(d["path"]))
print(f"{a.company}: {len(docs)} invoices in the key, {absent} not in the store's manifest")
for g in ("text", "scan-clean", "scan-poor"):
    for w in ("number", "total"):
        n = res[g, w, "n"]
        if n: print(f"  {g:10} by {w:6} n={n:4} exact={res[g,w,'exact']:4} loose={res[g,w,'loose']:3} approx={res[g,w,'approx']:3} miss={res[g,w,'miss']:3}")
print("  wrong files returned as approx matches, by group:", dict(other))
for m in misses[:20]: print("  miss:", *m)
sys.exit(1 if absent or misses else 0)
