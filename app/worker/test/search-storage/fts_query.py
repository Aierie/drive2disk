import json, os, sqlite3, sys, time
# fts_query.py STORE DB TERM : trigram pre-filter, then the casefold line scan on candidates' text/ files
store, dbp, term = sys.argv[1], sys.argv[2], sys.argv[3]
def io():
    d = dict(l.split(": ") for l in open("/proc/self/io").read().split("\n") if l)
    return int(d["rchar"]), int(d["syscr"])
r0, c0 = io(); t0 = time.perf_counter()
db = sqlite3.connect(f"file:{dbp}?mode=ro&immutable=1", uri=True)
tg = sorted({term[i:i + 3] for i in range(len(term) - 2)})   # detail=none: no phrases, so AND of the term's trigrams
q = " AND ".join('"' + g.replace('"', '""') + '"' for g in tg)
ids = [r[0] for r in db.execute("SELECT rowid FROM t WHERE t MATCH ?", (q,))]
paths = [db.execute("SELECT path FROM files WHERE id=?", (i,)).fetchone()[0] for i in ids]
t1 = time.perf_counter(); r1, c1 = io()
low, hits = term.casefold(), 0
for p in paths:
    with open(os.path.join(store, "text", p), encoding="utf-8", errors="replace") as fh:
        if any(low in line.casefold() for line in fh): hits += 1
t2 = time.perf_counter(); r2, c2 = io()
print(json.dumps({"term": term, "candidates": len(ids), "hits": hits, "fts_s": round(t1 - t0, 4), "scan_s": round(t2 - t1, 4),
                  "total_s": round(t2 - t0, 4), "fts_read_calls": c1 - c0, "fts_read_bytes": r1 - r0, "scan_read_calls": c2 - c1, "scan_read_bytes": r2 - r1}))
