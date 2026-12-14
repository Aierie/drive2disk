#!/usr/bin/env python3
"""Record how many tokens this Claude Code run has used so far.

Usage: python3 tools/usage.py <task_id>     writes usage/<task_id>.json

Reads the run's own transcript (the .jsonl files Claude Code keeps under ~/.claude/projects) and adds
up the usage that the API reported for each model response. It reads nothing else and sends nothing
anywhere. Whatever the run does after this script (the commit, the push, the final message) is not counted.
"""
import glob
import json
import os
import sys
import time

FIELDS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")


def roots():
    out = []
    for base in (os.environ.get("CLAUDE_CONFIG_DIR"), os.path.expanduser("~/.claude"), "/root/.claude", "/home/user/.claude"):
        if base and os.path.isdir(os.path.join(base, "projects")) and os.path.join(base, "projects") not in out:
            out.append(os.path.join(base, "projects"))
    return out


def read(path):
    """Usage per model response in one transcript. A response is written as several lines that
    repeat the same usage, so keep the last line seen for each response id."""
    seen, models, bad = {}, set(), 0
    with open(path, errors="replace") as f:
        for n, line in enumerate(f):
            try:
                d = json.loads(line)
            except ValueError:
                bad += 1
                continue
            m = d.get("message") if isinstance(d, dict) else None
            if not isinstance(m, dict) or d.get("type") != "assistant" or not isinstance(m.get("usage"), dict):
                continue
            if m.get("model"):
                models.add(m["model"])
            seen[m.get("id") or d.get("requestId") or f"line{n}"] = m["usage"]
    return seen, models, bad


def main(argv):
    task = argv[1] if len(argv) > 1 else "unknown"
    since = time.time() - float(os.environ.get("USAGE_WINDOW_HOURS", "6")) * 3600
    explicit = argv[2:]                       # transcript files given by hand, for testing
    files = explicit or sorted(p for r in roots() for p in glob.glob(os.path.join(r, "**", "*.jsonl"), recursive=True)
                               if os.path.getmtime(p) >= since)
    total = dict.fromkeys(FIELDS, 0)
    per_file, models, responses, peak = [], set(), 0, 0
    for p in files:
        try:
            seen, ms, bad = read(p)
        except OSError as e:
            per_file.append({"file": os.path.basename(p), "error": str(e)[:120]})
            continue
        sub = dict.fromkeys(FIELDS, 0)
        for u in seen.values():
            for k in FIELDS:
                sub[k] += int(u.get(k) or 0)
            peak = max(peak, sum(int(u.get(k) or 0) for k in FIELDS[:3]))
        for k in FIELDS:
            total[k] += sub[k]
        models |= ms
        responses += len(seen)
        per_file.append({"file": os.path.basename(p), "subagent": "subagents" in p.split(os.sep), "responses": len(seen),
                         "unreadable_lines": bad, **sub})
    out = {"task_id": task, "found_transcripts": len(files), "search_roots": roots(), "responses": responses,
           "models": sorted(models), **total,
           "input_side_total": total["input_tokens"] + total["cache_creation_input_tokens"] + total["cache_read_input_tokens"],
           "largest_context": peak, "files": per_file,
           "note": "counted up to the moment this script ran; later steps of the run are not included"}
    os.makedirs("usage", exist_ok=True)
    path = os.path.join("usage", f"{task}.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=1)
        f.write("\n")
    print(f"wrote {path}: {responses} responses in {len(files)} transcript(s); "
          + ", ".join(f"{k}={total[k]}" for k in FIELDS))
    return 0 if responses else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
