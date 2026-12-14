#!/usr/bin/env python3
"""Tokens, model responses and time per task for eval agents run as Claude Code subagents.

usage: subagent_usage.py SUBAGENTS_DIR [--desc "Task {tid} on disk store"] [--out usage.json]

SUBAGENTS_DIR holds agent-*.jsonl transcripts with agent-*.meta.json beside them; a task's agent is the one
whose description is "Task <task_id> on disk store". Usage is summed per model response (usage.py's reader);
start_context is the first response's input size (system prompt and tool definitions, before any work);
time runs from the first transcript line to the last assistant line (the answer is written just before it).
Input-token equivalents = input + 1.25 x cache writes + 0.1 x cache reads + 5 x output (the baselines' measure).
"""
import argparse, glob, json, os, re, statistics, sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from usage import FIELDS, read  # noqa: E402


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


ap = argparse.ArgumentParser()
ap.add_argument("dir")
ap.add_argument("--out")
ap.add_argument("--desc", default="Task {tid} on disk store", help="agent description, {tid} marks the task id")
a = ap.parse_args()
rows = []
for meta in sorted(glob.glob(os.path.join(a.dir, "agent-*.meta.json"))):
    m = json.load(open(meta))
    mt = re.fullmatch(re.escape(a.desc).replace(re.escape("{tid}"), r"(t[0-9a-f]{8})"), m.get("description", ""))
    if not mt:
        continue
    tr = meta.replace(".meta.json", ".jsonl")
    seen, models, _ = read(tr)
    u0 = next(iter(seen.values()), {})       # first response: the context the harness gives before any work
    start_ctx = sum(int(u0.get(k) or 0) for k in FIELDS[:3])
    first = last = None
    for line in open(tr, errors="replace"):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("timestamp"):
            first = first or ts(d["timestamp"])
            if d.get("type") == "assistant":
                last = ts(d["timestamp"])
    u = {k: sum(int(x.get(k) or 0) for x in seen.values()) for k in FIELDS}
    eq = u["input_tokens"] + 1.25 * u["cache_creation_input_tokens"] + 0.1 * u["cache_read_input_tokens"] + 5 * u["output_tokens"]
    rows.append({"task_id": mt.group(1), "models": sorted(models), "responses": len(seen), "seconds": round(last - first, 1),
                 "start_context": start_ctx, **u, "equivalents": round(eq)})
rows.sort(key=lambda r: r["task_id"])
summary = {"tasks": len(rows), "models": sorted({x for r in rows for x in r["models"]}),
           "median_seconds": statistics.median(r["seconds"] for r in rows),
           "median_responses": statistics.median(r["responses"] for r in rows),
           "mean_equivalents": round(statistics.mean(r["equivalents"] for r in rows)),
           "median_equivalents": round(statistics.median(r["equivalents"] for r in rows)),
           "median_start_context": statistics.median(r["start_context"] for r in rows)}
if a.out:
    json.dump({"summary": summary, "tasks": rows}, open(a.out, "w"), indent=1)
print(json.dumps(summary, indent=1))
for r in rows:
    print(f"{r['task_id']}  {r['seconds']:6.1f}s  {r['responses']:3d} responses  {r['start_context']:>7,} start  {r['equivalents']:>8,} eq")
