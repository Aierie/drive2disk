#!/usr/bin/env python3
"""Collect the Archil arm's cloud runs into rows shaped like vouchbench/runs/cloud-v1-rerun.jsonl, graded.

    python3 drive2disk/eval/collect_archil_cloud.py CLONE SESSIONS_JSON WORLD --out runs.jsonl [--answers DIR]

CLONE is a clone of the task repository (<owner>/<task-repo>); each run pushed answers/<id>.json and
usage/<id>.json on branch answer-<id>. SESSIONS_JSON maps task id -> [session id, fire time]: the time the session was
created, or for a session whose start was refused for a limit and retried, the time it actually started.
seconds_to_commit = the answer commit's time minus the fire time (as the baseline's "time from fire to commit").
Usage fields come from the run's own usage file, as in the baseline.
"""
import argparse, json, subprocess, sys
from datetime import datetime
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("clone"); ap.add_argument("sessions"); ap.add_argument("world")
ap.add_argument("--out", required=True); ap.add_argument("--answers")
a = ap.parse_args()
clone, world = Path(a.clone), Path(a.world)
sys.path.insert(0, str(world.resolve().parents[1] / "src"))
from vouchbench import grade  # noqa: E402

git = lambda *x: subprocess.run(["git", "-C", str(clone), *x], check=True, capture_output=True, text=True).stdout
ts = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
git("fetch", "--quiet", "--prune", "origin", "+refs/heads/answer-*:refs/remotes/origin/answer-*")
sessions = json.loads(Path(a.sessions).read_text())
key = grade.Key(world)
rows = []
for tid, (sid, fired) in sorted(sessions.items()):
    ref = f"origin/answer-{tid}"
    try:
        ans = json.loads(git("show", f"{ref}:answers/{tid}.json"))
    except subprocess.CalledProcessError:
        rows.append({"arm": "archil", "task_id": tid, "outcome": "no_answer", "session_id": sid}); continue
    try:
        use = json.loads(git("show", f"{ref}:usage/{tid}.json"))
    except subprocess.CalledProcessError:
        use = {}
    committed = git("log", "-1", "--format=%cI", ref, "--", f"answers/{tid}.json").strip()
    k = key.tasks[tid]
    answer = {r: [i.removeprefix("./").removeprefix("store/").removeprefix("corpus/") for i in ans.get(r, [])] for r in key.roles}
    g = grade.grade_trial(dict(task_id=tid, config=dict(arm="fs"), answer=answer, stop="submitted"), key)
    if a.answers:
        Path(a.answers).mkdir(parents=True, exist_ok=True)
        (Path(a.answers) / f"{tid}.json").write_text(json.dumps(ans))
    rows.append({"arm": "archil", "task_id": tid, "trap": k["trap"], "outcome": g["outcome"], "parts": g["parts"], "session_id": sid,
                 "fired_at": fired, "committed_at": committed,
                 "seconds_to_commit": round(ts(committed) - ts(fired)) if fired else None,
                 "responses": use.get("responses"), "transcripts": use.get("found_transcripts"), "models": use.get("models"),
                 "input": use.get("input_tokens"), "cache_write": use.get("cache_creation_input_tokens"),
                 "cache_read": use.get("cache_read_input_tokens"), "output": use.get("output_tokens"),
                 "largest_context": use.get("largest_context")})
Path(a.out).write_text("".join(json.dumps(r) + "\n" for r in rows))
done = [r for r in rows if r["outcome"] != "no_answer"]
print(f"{len(done)} of {len(rows)} answered; {sum(r['outcome'].startswith('correct') for r in done)} correct -> {a.out}")
for r in rows:
    if not r["outcome"].startswith("correct"):
        print("  ", r["task_id"], r["outcome"], r.get("parts"))
