#!/usr/bin/env python3
"""Set up the 36 vouchbench tasks for agents whose only access to the documents is the store on the Archil disk.

    python3 drive2disk/eval/disk_agents.py TASKS_DIR OUT_DIR

TASKS_DIR comes from `vouchbench/scripts/make_cloud_tasks.py ... --arm fs`. For each task, OUT_DIR/<task_id>/ gets
TASK.md (the fs-arm text with the store wording changed: the store is on a disk reached through ./run, answers are
written locally instead of pushed), AGENT.md (the store's own note), `run` (one shell command in a fresh Archil exec
VM, store mounted read-only, working directory the store root, OCR tools unpacked) and an empty answers/.
Nothing from vouchbench/src or worlds/*/private goes into OUT_DIR.
"""
import os, re, shutil, stat, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
tasks, out = Path(sys.argv[1]), Path(sys.argv[2])
STORE = "/mnt/archil/d/spike-d/store/corpus"
AX = (HERE.parent / "archil" / "ax.py").read_text()
RUN = '''#!/usr/bin/env python3
from __future__ import annotations
"""./run 'SHELL COMMAND' : runs the command in a fresh Linux VM, in the document store's directory
(read-only), and prints its output. drive2disk.py, pdftotext, pdfimages, pdftoppm, tesseract and
ImageMagick are available there. Each call is a new VM: nothing persists between calls."""
import sys
''' + "\n".join(l for l in AX.split("\n") if not l.startswith("#!") and "from __future__" not in l).replace('if __name__ == "__main__":\n    main()', "") + f'''
if len(sys.argv) != 2:
    sys.exit("usage: ./run 'shell command'")
r = run("cd {STORE} && (tar -C / -xf ../../.tools/ocr-jammy.tar && ldconfig) 2>/dev/null; " + sys.argv[1], ro=True, timeout=280)
sys.stdout.write(r.get("stdout") or "")
sys.stderr.write(r.get("stderr") or "")
if r.get("status") != "completed":
    sys.stderr.write(f"[the VM did not complete: {{r.get('error')}}]\\n")
sys.exit(r.get("exitCode") if isinstance(r.get("exitCode"), int) else 1)
'''
OLD_STORE = "that company's document store in the `store/` folder of this repository"
NEW_STORE = "that company's document store, a synced copy of its Google Drive folder kept on a disk that you reach only through the `./run` command in your working directory"
for f in sorted(tasks.glob("t*.md")):
    tid = f.stem
    t = f.read_text()
    assert OLD_STORE in t, tid
    t = t.replace(OLD_STORE, NEW_STORE)
    i = t.index("Use only the files in `store/`")
    t = t[:i] + (
        "Read `AGENT.md` in your working directory first: it describes the store. Run commands on the store with "
        "`./run '<shell command>'`; each call runs in a fresh Linux VM in the store's directory, read-only, where "
        "`python3 drive2disk.py` and the PDF and OCR tools are available. Use only the files in the store; nothing else is "
        f"needed as evidence. When you have decided, write `answers/{tid}.json` in your working directory containing exactly "
        f'{{"task_id": "{tid}", "invoice": [...], "purchase_order": [...], "payment": [...]}}, where each list holds paths '
        "relative to the store's `corpus/` folder (as `drive2disk.py search` prints them) and is empty (`[]`) when that part "
        "has no valid document. A part is right only if it lists exactly the valid documents. Do not read or change anything "
        "on this machine outside your working directory.\n")
    d = out / tid
    (d / "answers").mkdir(parents=True, exist_ok=True)
    (d / "TASK.md").write_text(t)
    shutil.copy(HERE.parent / "AGENT.md", d / "AGENT.md")
    (d / "run").write_text(RUN)
    os.chmod(d / "run", 0o755)
print(f"{len(list(tasks.glob('t*.md')))} task folders in {out}")
