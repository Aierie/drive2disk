"""Summarize results/raw/search-storage-*/ into markdown tables (medians, [min..max], n)."""
import json, os, re, statistics, sys
D = sys.argv[1]
R = json.load(open(os.path.join(D, "results.json")))
def fmt(xs):
    xs = [x for x in xs if x is not None]
    if not xs: return "–"
    m = statistics.median(xs)
    return f"{m:.3f} [{min(xs):.3f}..{max(xs):.3f}] n={len(xs)}" if len(xs) > 1 else f"{m:.3f}"
DS = ["s6", "l6", "s05", "l05"]; TERMS = ["quasarbloom", "quillfeather", "INV-77", "zzabsent"]
cells, hits = {}, {}
for r in R:
    k = (r["ds"], r["term"], r["method"])
    if r["where"] == "native":
        c = r.get("cold") or {}
        cells.setdefault(k, {"cold": [], "warm": [], "local": []})["cold"].append(c.get("wall_s"))
        if r.get("warm"): cells[k]["warm"].append(r["warm"][-1].get("wall_s"))
        hits.setdefault(k, set()).add(c.get("hits"))
    else:
        cells.setdefault(k, {"cold": [], "warm": [], "local": []})["local"].append(r["warm"][-1].get("wall_s"))
G = json.load(open(os.path.join(D, "grep.json"))) if os.path.exists(os.path.join(D, "grep.json")) else {"runs": []}
gc = {}
for g in G["runs"]:
    gc.setdefault((g["ds"], g["term"]), []).append(g)
S = {}
for l in open(os.path.join(D, "server-sqlite.log")) if os.path.exists(os.path.join(D, "server-sqlite.log")) else []:
    if l.startswith("{"):
        j = json.loads(l); S.setdefault((j["db"], j["term"]), []).append(j)
print("| Folder | Term | pack cold | pack warm | FTS cold | FTS warm | disk.grep (from here) | server SQLite (from here) | hits pack / FTS / grep |")
print("|---|---|---|---|---|---|---|---|---|")
for ds in DS:
    for t in TERMS:
        p, f = cells.get((ds, t, "pack"), {}), cells.get((ds, t, "fts"), {})
        if not p: continue
        g = gc.get((ds, t), [])
        gs = fmt([x.get("wall_s") for x in g]) if g else "–"
        gh = sorted({x.get("files") for x in g}) if g else "–"
        sq = S.get((ds, t), [])
        ss = fmt([x["wall_s"] for x in sq]) if sq else "–"
        print(f"| {ds} | `{t}` | {fmt(p.get('cold', []))} | {fmt(p.get('warm', []))} | {fmt(f.get('cold', []))} | {fmt(f.get('warm', []))} | {gs} | {ss} | "
              f"{sorted(hits.get((ds, t, 'pack'), []))} / {sorted(hits.get((ds, t, 'fts'), []))} / {gh} |")
print()
print("Local floor (warm, same sandbox, local disk):")
for ds in DS:
    row = [f"{t}: pack {fmt(cells.get((ds, t, 'pack'), {}).get('local', []))}, fts {fmt(cells.get((ds, t, 'fts'), {}).get('local', []))}" for t in TERMS if (ds, t, "pack") in cells]
    if row: print(f"- {ds}: " + "; ".join(row))
print()
print("disk.grep detail (median duration_ms / listing_ms / grep_ms / containers / stopped):")
for (ds, t), g in gc.items():
    ok = [x for x in g if "error" not in x]
    if ok:
        print(f"- {ds} {t}: server {statistics.median([x['duration_ms'] for x in ok])} ms, listing {statistics.median([x['listing_ms'] for x in ok])} ms, "
              f"grep {statistics.median([x['grep_ms'] for x in ok])} ms, containers {sorted({x['containers'] for x in ok})}, scanned {sorted({x['files_scanned'] for x in ok})}, stopped {sorted({x['stopped'] for x in ok})}")
    else:
        print(f"- {ds} {t}: errors {[x.get('error') for x in g][:1]}")
print("RTT from here (ms):", G.get("rtt_ms"))
