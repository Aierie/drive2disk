#!/usr/bin/env python3
"""Control for the disk eval: the same task folders, with the store copied in as `store/` and no ./run (no VM hop).

    python3 drive2disk/eval/local_agents.py DISK_TASK_DIRS STORE_COPY OUT_DIR t1 t2 ...

DISK_TASK_DIRS holds the folders made by disk_agents.py; STORE_COPY is a copy of the disk store (same files).
TASK.md changes only where it says how the store is reached; AGENT.md is the same file. The subagent prompt is the
same as in the disk eval (description "Task <id> on local store").
"""
import shutil, sys
from pathlib import Path

src, store, out, *tids = sys.argv[1:]
OLD1 = "a synced copy of its Google Drive folder kept on a disk that you reach only through the `./run` command in your working directory"
NEW1 = "a synced copy of its Google Drive folder, in the `store/` folder of your working directory"
OLD2 = ("Run commands on the store with `./run '<shell command>'`; each call runs in a fresh Linux VM in the store's directory, "
        "read-only, where `python3 drive2disk.py` and the PDF and OCR tools are available.")
NEW2 = ("Run commands on the store from inside `store/` (for example `cd store && python3 drive2disk.py status`); "
        "`python3 drive2disk.py` and the PDF and OCR tools are available. Do not change anything in `store/`.")
for tid in tids:
    t = (Path(src) / tid / "TASK.md").read_text()
    assert OLD1 in t and OLD2 in t, tid
    d = Path(out) / tid
    (d / "answers").mkdir(parents=True, exist_ok=True)
    (d / "TASK.md").write_text(t.replace(OLD1, NEW1).replace(OLD2, NEW2))
    shutil.copy(Path(src) / tid / "AGENT.md", d / "AGENT.md")
    shutil.copytree(store, d / "store", dirs_exist_ok=True)
print(f"{len(tids)} task folders in {out}")
