#!/usr/bin/env python3
"""Build the task repository for the Archil arm of the vouchbench cloud comparison.

    python3 drive2disk/eval/archil_cloud_tasks.py FS_TASKS_DIR REPO_DIR [--worker URL]

FS_TASKS_DIR comes from `vouchbench/scripts/make_cloud_tasks.py worlds/v1 --company harrowgate-tools-inc --arm fs`.
Each task text is the fs arm's text with only the store wording changed: the store is not in the repository but on
an Archil disk, reached through `./run`. That command sends a bash script to the Worker's read-only bench route,
which runs it in a fresh Archil exec VM with the store mounted read-only. The session's environment injects the bench
token; the repository holds no secret. REPO_DIR gets tasks/, AGENT.md (the store's own note), run and tools/usage.py.
Nothing from vouchbench/src or worlds/*/private goes into REPO_DIR.
"""
import argparse, os, shutil, stat
from pathlib import Path

HERE = Path(__file__).resolve().parent
ap = argparse.ArgumentParser()
ap.add_argument("tasks")
ap.add_argument("repo")
ap.add_argument("--worker", default="https://archil-spike-d.example.workers.dev")
a = ap.parse_args()
tasks, repo = Path(a.tasks), Path(a.repo)

OLD_STORE = "that company's document store in the `store/` folder of this repository"
NEW_STORE = ("that company's document store, a synced copy of its Google Drive folder kept on an Archil disk that you "
             "reach through the `./run` command in this repository")
OLD_HOW = ("Use only the files in `store/`; nothing outside this repository is needed as evidence. The files are PDFs, "
           "scanned images and text; use or install whatever tools you need to read them. ")
NEW_HOW = ("Read `AGENT.md` first: it describes the store. `./run 'COMMANDS'` (or `./run < script.sh`) runs the commands "
           "with bash in a fresh Linux VM, read-only, starting in the store's top directory, the one that holds "
           "`drive2disk.py`, `corpus/` and `text/`. `python3 drive2disk.py` and the PDF and OCR tools are available there. "
           "Each call is a new VM: nothing persists between calls. Use only the files in the store; nothing else is needed "
           "as evidence. ")
OLD_PATHS = "where each list holds paths relative to store/"
NEW_PATHS = "where each list holds paths relative to the store's `corpus/` folder (as `drive2disk.py search` prints them)"

RUN = '''#!/usr/bin/env python3
"""./run 'COMMANDS'   or   ./run < script.sh

Runs the commands with bash in a fresh Linux VM, read-only, starting in the document store's top directory (the one
that holds drive2disk.py, corpus/ and text/). drive2disk.py, pdftotext, pdfimages, pdftoppm, tesseract and
ImageMagick are available there. Each call is a new VM: nothing persists between calls. Prints the commands' output
and exits with their exit code."""
import json, sys, urllib.error, urllib.request

URL = "%(worker)s/bench/run"
if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
    sys.exit(__doc__)
script = " ".join(sys.argv[1:]) if len(sys.argv) > 1 else sys.stdin.read()
if not script.strip():
    sys.exit("usage: ./run 'COMMANDS'   or   ./run < script.sh")
# The bench token is added to this request by the environment's network proxy; this placeholder is replaced.
req = urllib.request.Request(URL, data=script.encode(), method="POST",
                             headers={"content-type": "text/plain; charset=utf-8", "x-bench-key": "placeholder",
                                      "user-agent": "vb-archil-run/1"})
for attempt in range(3):
    try:
        with urllib.request.urlopen(req, timeout=320) as r:
            d = json.load(r)
        break
    except urllib.error.HTTPError as e:
        body = e.read()[:300].decode(errors="replace")
        if e.code >= 500 and attempt < 2:
            continue
        sys.exit(f"run: the store service answered HTTP {e.code}: {body}")
    except (urllib.error.URLError, TimeoutError) as e:
        if attempt < 2:
            continue
        sys.exit(f"run: could not reach the store service: {e}")
sys.stdout.write(d.get("stdout") or "")
sys.stderr.write(d.get("stderr") or "")
code = d.get("exitCode")
sys.exit(code if isinstance(code, int) and 0 <= code < 256 else 1)
''' % {"worker": a.worker}

n = 0
(repo / "tasks").mkdir(parents=True, exist_ok=True)
for f in sorted(tasks.glob("t*.md")):
    tid = f.stem
    t = f.read_text()
    for old in (OLD_STORE, OLD_HOW, OLD_PATHS):
        assert old in t, (tid, old[:40])
    t = t.replace(OLD_STORE, NEW_STORE).replace(OLD_HOW, NEW_HOW).replace(OLD_PATHS, NEW_PATHS)
    old_tail = f"Then commit that one file and push it on a new branch named `answer-{tid}`"
    assert old_tail in t, tid
    t = t.replace(old_tail, f"Then run `python3 tools/usage.py {tid}`, commit `answers/{tid}.json` and `usage/{tid}.json`, "
                            f"and push them on a new branch named `answer-{tid}`")
    (repo / "tasks" / f"{tid}.md").write_text(t)
    n += 1
# The store's own note, less the pointer to ../INDEX.md: the disk also holds other synced folders, one of them an
# edited copy of this corpus, which the baseline arms never had beside their store.
note = (HERE.parent / "AGENT.md").read_text()
note = "".join(l for l in note.splitlines(keepends=True) if "../INDEX" not in l)
(repo / "AGENT.md").write_text(note)
(repo / "run").write_text(RUN)
os.chmod(repo / "run", 0o755)
(repo / "tools").mkdir(exist_ok=True)
shutil.copy(HERE / "usage.py", repo / "tools" / "usage.py")
print(f"{n} tasks, AGENT.md, run, tools/usage.py in {repo}")
