#!/usr/bin/env python3
"""Split each eval agent's input-token equivalents into the harness's fixed start context and the rest.

usage: token_split.py SUBAGENTS_DIR [--desc "Task {tid} on disk store"]
start context S = the first response's whole input (system prompt, tool definitions, first user turn). Every later
response reads S again from cache (0.1x); the first response pays for it as written (1.25x) or read (0.1x),
depending on whether an earlier agent had cached it. Weights as in the baselines.
"""
import argparse, glob, json, os, re, statistics, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from usage import read  # noqa: E402

ap = argparse.ArgumentParser(); ap.add_argument("dir"); ap.add_argument("--desc", default="Task {tid} on disk store")
a = ap.parse_args()
pat = re.compile(re.escape(a.desc).replace(re.escape("{tid}"), r"(t[0-9a-f]{8})"))
eq = lambda u: u["input_tokens"] + 1.25 * u["cache_creation_input_tokens"] + 0.1 * u["cache_read_input_tokens"] + 5 * u["output_tokens"]
rows = []
for meta in sorted(glob.glob(os.path.join(a.dir, "agent-*.meta.json"))):
    mt = pat.fullmatch(json.load(open(meta)).get("description", ""))
    if not mt:
        continue
    us = [{k: int(v.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")}
          for v in read(meta.replace(".meta.json", ".jsonl"))[0].values()]
    u0 = us[0]
    S = u0["input_tokens"] + u0["cache_creation_input_tokens"] + u0["cache_read_input_tokens"]
    first = u0["input_tokens"] + 1.25 * u0["cache_creation_input_tokens"] + 0.1 * u0["cache_read_input_tokens"]
    harness = first + 0.1 * S * (len(us) - 1)
    total = sum(eq(u) for u in us)
    out5 = 5 * sum(u["output_tokens"] for u in us)
    rows.append({"task": mt.group(1), "responses": len(us), "S": S, "total": total, "start_ctx": harness, "output": out5,
                 "work_input": total - harness - out5, "final_ctx": us[-1]["input_tokens"] + us[-1]["cache_creation_input_tokens"] + us[-1]["cache_read_input_tokens"]})
m = lambda k: round(statistics.median(r[k] for r in rows))
print(json.dumps({"tasks": len(rows), "median_S": m("S"), "median_total": m("total"), "median_start_ctx_part": m("start_ctx"),
                  "median_output_part": m("output"), "median_work_input_part": m("work_input"), "median_responses": m("responses"),
                  "median_final_ctx": m("final_ctx"), "mean_total": round(statistics.mean(r["total"] for r in rows)),
                  "mean_start_ctx_part": round(statistics.mean(r["start_ctx"] for r in rows))}, indent=1))
