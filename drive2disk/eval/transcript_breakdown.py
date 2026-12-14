#!/usr/bin/env python3
"""Where the time and tokens of eval agents (Claude Code subagents) go, per task, from their transcripts.

usage: transcript_breakdown.py SUBAGENTS_DIR [--desc "Task {tid} on disk store"] [--out breakdown.json]

Per task:
  calls      tool calls by kind: run (a Bash call that uses ./run), bash (any other Bash), read, write, grep, glob, other
  failed     ./run calls whose result came back as an error, with a reason class
  retried    ./run calls that follow a failed ./run call and repeat most of its text (difflib ratio >= 0.5)
  out_bytes  characters of tool output that entered the context, all tools / ./run only
  run_s      seconds inside ./run calls (tool_use line to its tool_result line; overlapping calls counted once)
  tool_s     seconds inside any tool call (same rule)
  model_s    wall time minus tool_s (model responses, plus harness overhead between lines)
  first_reads  local calls before the first ./run (reading TASK.md, AGENT.md, the run script)
Reasons for a failed ./run: path (No such file or directory for a path written relative to the wrong directory),
quote (shell syntax / unterminated quote), nomatch (non-zero exit with output present, e.g. grep finding nothing in
one step of a pipeline), vm (the VM did not complete / HTTP error), other.
"""
import argparse, difflib, glob, json, os, re, statistics
from datetime import datetime


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(x.get("text", "") if isinstance(x, dict) else str(x) for x in content)
    return json.dumps(content)


def union(intervals):
    tot, end = 0.0, None
    for a, b in sorted(intervals):
        if end is None or a > end:
            tot += b - a
            end = b
        elif b > end:
            tot += b - end
            end = b
    return tot


def kind(name, inp):
    if name == "Bash":
        return "run" if re.search(r"(^|[\s;&|(])\./run\b", inp.get("command", "")) else "bash"
    return {"Read": "read", "Write": "write", "Edit": "write", "Grep": "grep", "Glob": "glob"}.get(name, "other")


def reason(out):
    o = out.lower()
    if "did not complete" in o or ("http " in o and "error" in o):
        return "vm"
    if "store/drive2disk.py" in o or "cannot access '../" in o or re.search(r"can't cd to \.\.|\.\./text", o) and "no such file" in o:
        return "wrongdir"      # wrote a path relative to the parent of the store (thought ./run starts in corpus/)
    if re.search(r"illegal option|bad substitution|\[\[: not found|unexpected eof|syntax error|unterminated|unmatched", o):
        return "shell"         # quoting, or bash syntax under the VM's /bin/sh (dash)
    if o.startswith("exit code 123") or len(re.findall(r"no such file or directory", o)) >= 2 and re.search(r": \d{4}/|operating:|: [a-z]+/", o):
        return "spaces"        # a path with spaces split into words (xargs / unquoted)
    if "no such file or directory" in o:
        return "path"
    body = re.sub(r"^exit code \d+\s*", "", out.strip(), flags=re.I)
    return "nomatch" if body.strip() else "other"   # non-zero exit with output (grep found nothing in one step)


def analyse(tr):
    uses, results, first, last = {}, {}, None, None
    order = []
    for line in open(tr, errors="replace"):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        t = d.get("timestamp")
        if not t:
            continue
        t = ts(t)
        first = first or t
        c = (d.get("message") or {}).get("content")
        if d.get("type") == "assistant":
            last = t
        if not isinstance(c, list):
            continue
        for x in c:
            if x.get("type") == "tool_use":
                uses[x["id"]] = (t, x["name"], x.get("input") or {})
                order.append(x["id"])
            elif x.get("type") == "tool_result":
                results[x["tool_use_id"]] = (t, bool(x.get("is_error")), text_of(x.get("content")))
    calls = {k: 0 for k in ("run", "bash", "read", "write", "grep", "glob", "other")}
    failed, retried, runs = [], 0, []
    out_all = out_run = 0
    iv_run, iv_tool = [], []
    first_reads = 0
    seen_run = False
    prev_fail_cmd = None
    for uid in order:
        t0, name, inp = uses[uid]
        if name == "SubagentHandback":
            continue
        k = kind(name, inp)
        calls[k] += 1
        r = results.get(uid)
        if not r:
            continue
        t1, err, out = r
        iv_tool.append((t0, t1))
        out_all += len(out)
        if k == "run":
            seen_run = True
            out_run += len(out)
            iv_run.append((t0, t1))
            cmd = inp.get("command", "")
            if prev_fail_cmd is not None and difflib.SequenceMatcher(None, prev_fail_cmd, cmd).ratio() >= 0.5:
                retried += 1
            runs.append({"s": round(t1 - t0, 1), "bytes": len(out), "error": err})
            if err:
                why = reason(out)
                failed.append({"reason": why, "head": out.strip()[:160]})
                prev_fail_cmd = cmd if why not in ("nomatch",) else None
            else:
                prev_fail_cmd = None
        elif not seen_run and k in ("bash", "read", "glob", "grep"):
            first_reads += 1
    wall = (last or first) - first
    tool_s = union(iv_tool)
    return {"calls": calls, "n_calls": sum(calls.values()), "failed": failed, "n_failed": len(failed), "retried": retried,
            "out_bytes": out_all, "out_bytes_run": out_run, "run_s": round(union(iv_run), 1), "tool_s": round(tool_s, 1),
            "model_s": round(wall - tool_s, 1), "wall_s": round(wall, 1), "first_reads": first_reads,
            "run_call_s_median": statistics.median([x["s"] for x in runs]) if runs else None}


ap = argparse.ArgumentParser()
ap.add_argument("dir")
ap.add_argument("--desc", default="Task {tid} on disk store")
ap.add_argument("--out")
a = ap.parse_args()
pat = re.compile(re.escape(a.desc).replace(re.escape("{tid}"), r"(t[0-9a-f]{8})"))
rows = []
for meta in sorted(glob.glob(os.path.join(a.dir, "agent-*.meta.json"))):
    m = json.load(open(meta))
    mt = pat.fullmatch(m.get("description", ""))
    if mt:
        rows.append({"task_id": mt.group(1), **analyse(meta.replace(".meta.json", ".jsonl"))})
rows.sort(key=lambda r: r["task_id"])
med = lambda k: statistics.median(r[k] for r in rows)
reasons = {}
for r in rows:
    for f in r["failed"]:
        reasons[f["reason"]] = reasons.get(f["reason"], 0) + 1
summary = {"tasks": len(rows),
           "calls_total": {k: sum(r["calls"][k] for r in rows) for k in rows[0]["calls"]} if rows else {},
           "median_calls": med("n_calls"), "median_run_calls": statistics.median(r["calls"]["run"] for r in rows),
           "failed_run_calls": sum(r["n_failed"] for r in rows), "failed_by_reason": reasons,
           "retried_run_calls": sum(r["retried"] for r in rows),
           "tasks_with_a_failure": sum(1 for r in rows if r["n_failed"]),
           "median_out_bytes": med("out_bytes"), "median_out_bytes_run": med("out_bytes_run"),
           "median_wall_s": med("wall_s"), "median_tool_s": med("tool_s"), "median_run_s": med("run_s"), "median_model_s": med("model_s"),
           "median_first_reads": med("first_reads"),
           "median_run_call_s": statistics.median([r["run_call_s_median"] for r in rows if r["run_call_s_median"]] or [0])}
if a.out:
    json.dump({"summary": summary, "tasks": rows}, open(a.out, "w"), indent=1)
print(json.dumps(summary, indent=1))
for r in rows:
    print(f"{r['task_id']}  calls {r['n_calls']:2d} (run {r['calls']['run']:2d}, local {r['calls']['bash'] + r['calls']['read'] + r['calls']['glob'] + r['calls']['grep']:2d}, write {r['calls']['write']})"
          f"  failed {r['n_failed']} {','.join(f['reason'] for f in r['failed'])}  retried {r['retried']}"
          f"  out {r['out_bytes']/1000:5.1f} kB  wall {r['wall_s']:5.1f}  run {r['run_s']:5.1f}  model {r['model_s']:5.1f}")
