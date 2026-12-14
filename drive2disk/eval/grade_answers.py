#!/usr/bin/env python3
"""Grade answer files for the vouchbench design-1 tasks with the bench's own grader.

    python3 drive2disk/eval/grade_answers.py ANSWERS_DIR vouchbench/worlds/v1

ANSWERS_DIR holds one <task_id>.json per task:
    {"task_id": "...", "invoice": [...], "purchase_order": [...], "payment": [...]}
with paths relative to the company's store root (a leading ./, store/ or corpus/ is dropped).
Prints one line per task and the count correct; exits 1 unless every answer present is correct.
"""
import json, sys
from pathlib import Path

world = Path(sys.argv[2])
sys.path.insert(0, str(world.resolve().parents[1] / "src"))
from vouchbench import grade

key = grade.Key(world); ok = n = 0
for f in sorted(Path(sys.argv[1]).glob("t*.json")):
    tid = f.stem; data = json.loads(f.read_text()); k = key.tasks[tid]
    ans = {r: [i.removeprefix("./").removeprefix("store/").removeprefix("corpus/") for i in data.get(r, [])] for r in key.roles}
    g = grade.grade_trial(dict(task_id=tid, config=dict(arm="fs"), answer=ans, stop="submitted"), key)
    n += 1; ok += g["outcome"].startswith("correct")
    print(tid, k["trap"].ljust(18), k["po_case"].ljust(8), k["pay_case"].ljust(17), g["outcome"], g.get("detail") or "", g["parts"])
print(f"{ok}/{n} correct")
sys.exit(0 if n and ok == n else 1)
