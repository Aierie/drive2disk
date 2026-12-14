#!/usr/bin/env python3
"""Copy a store's index files off the Archil disk (one read-only exec), to search or grade it locally.

    python3 drive2disk/eval/fetch_store.py STORE_KEY OUT_DIR [--with-corpus GLOB]

Fetches manifest.jsonl, text.pack.json, drive.json, accounting.json, state.json and service.json (whichever
exist) into OUT_DIR. The texts in the pack are exactly what the VM extracted, so recall.py on OUT_DIR grades the
store as agents see it. --with-corpus also fetches corpus files matching GLOB (keep it small: 4 MiB of stdout).
"""
import argparse, base64, io, json, subprocess, sys, tarfile
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("key"); ap.add_argument("out"); ap.add_argument("--with-corpus"); ap.add_argument("--no-pack", action="store_true")
a = ap.parse_args()
ax = Path(__file__).resolve().parents[1] / "archil" / "ax.py"
files = "manifest.jsonl drive.json accounting.json state.json service.json" + ("" if a.no_pack else " text.pack.json")
extra = f" $(cd corpus/.. && find corpus -path 'corpus/{a.with_corpus}' -type f)" if a.with_corpus else ""
cmd = f"cd /mnt/archil/d/spike-d/store/{a.key} && tar czf - $(ls {files} 2>/dev/null){extra} | base64 -w0"
r = json.loads(subprocess.run([sys.executable, str(ax), "run", "--ro", "--json", "--timeout", "200", cmd], capture_output=True, text=True, check=True).stdout)
if r.get("exitCode") != 0:
    sys.exit(f"exec failed: {r.get('exitCode')} {str(r.get('stderr'))[:300]}")
data = base64.b64decode(r["stdout"])
Path(a.out).mkdir(parents=True, exist_ok=True)
with tarfile.open(fileobj=io.BytesIO(data)) as t:
    t.extractall(a.out, filter="data")
print(f"{len(data)} bytes gz -> {a.out}: " + " ".join(sorted(p.name for p in Path(a.out).iterdir())))
