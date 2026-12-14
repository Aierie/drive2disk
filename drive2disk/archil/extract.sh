#!/bin/bash
# VM side of the store's extraction step, run in an Archil exec VM after a sync walk. The Worker ships this
# script, AGENT.md and build-tools.sh in /tmp, puts drive2disk.pyz on the disk over S3, and sets:
#   STORE_REL   the store root relative to the disk mount (holds corpus/, which only the sync writes)
#   PYZ_REL     drive2disk.pyz (the CLI, handlers, index, Google adapter) relative to the mount
#   NATIVES     where Google files come from: api (exported by Drive ID on this VM; the exec's egress policy adds
#               the token) or rclone (the sync's exports in corpus/)
#   BUDGET      seconds of extraction in this exec before the rest is left pending (exec limit: 300 s)
#   STATE_B64   JSON merged into state.json (synced folder, time of the last sync, ...)
#   TOOLS_TAR   the OCR toolchain tarball relative to the mount; built by build-tools.sh if missing
# Prints one JSON line: {"event":"extract", ...}.
set -u -o pipefail
BASE=${BASE:-/mnt/archil/d}
case "$STORE_REL" in ""|/*|*..*) echo '{"event":"extract","error":"bad store"}'; exit 2 ;; esac
S="$BASE/$STORE_REL"; T="$BASE/$TOOLS_TAR"
now() { date +%s%3N; }
t0=$(now)
built=0
if [ ! -s "$T" ]; then bash /tmp/build-tools.sh "$T" > /tmp/build.log 2>&1 || { tail -5 /tmp/build.log; echo '{"event":"extract","error":"tool build failed"}'; exit 3; }; built=1; fi
tar -C / -xf "$T" && ldconfig || { echo '{"event":"extract","error":"tool unpack failed"}'; exit 3; }
t_tools=$(( $(now) - t0 ))
mkdir -p "$S/corpus"
P="$BASE/${PYZ_REL:-}"
[ -n "${PYZ_REL:-}" ] && [ -s "$P" ] || { echo '{"event":"extract","error":"drive2disk.pyz missing on the disk"}'; exit 4; }
cp "$P" /tmp/drive2disk.pyz
# drive2disk.py in the store is a two-line launcher for agents (`python3 drive2disk.py search ...`).
cat > /tmp/drive2disk.py <<'LAUNCH'
#!/usr/bin/env python3
"""drive2disk: the code is drive2disk.pyz beside this file. Run: python3 drive2disk.py --help"""
import os, runpy, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "drive2disk.pyz"))
runpy.run_module("drive2disk", run_name="__main__")
LAUNCH
for f in drive2disk.pyz drive2disk.py AGENT.md; do cmp -s "/tmp/$f" "$S/$f" || { cp "/tmp/$f" "$S/.$f.tmp" && mv -f "$S/.$f.tmp" "$S/$f"; }; done
# Until 13 Dec 2026 the program was called drivesearch: its files in an older store go (the readers' copy follows,
# rsync --delete).
rm -f "$S/drivesearch.pyz" "$S/drivesearch.py"
STATE=$(printf '%s' "${STATE_B64:-e30=}" | base64 -d)
t1=$(now)
python3 "$S/drive2disk.pyz" --root "$S" extract --natives "${NATIVES:-rclone}" --budget "${BUDGET:-200}" --state "$STATE" > /tmp/ex.out 2>&1; rc=$?
t_ex=$(( $(now) - t1 ))
# The store's own indexing counts (the one definition, drive2disk.py indexing()): the service shows them as progress.
python3 "$S/drive2disk.pyz" --root "$S" status --json > /tmp/ix.json 2>/dev/null || echo '{}' > /tmp/ix.json
python3 - "$S" "$rc" "$t_tools" "$t_ex" "$built" <<'PY'
import json, sys, collections, os, hashlib
s, rc, tt, te, built = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
st = json.load(open(os.path.join(s, "state.json"))) if os.path.exists(os.path.join(s, "state.json")) else {}
by = collections.Counter()
n = 0
# The manifest's generation (core/store.py generation()): the service names it in the readers' service.json, so a
# reader can tell the store it published from an older one its mount still shows.
gen = hashlib.sha256(open(os.path.join(s, "manifest.jsonl"), "rb").read()).hexdigest()[:16] if os.path.exists(os.path.join(s, "manifest.jsonl")) else None
if os.path.exists(os.path.join(s, "manifest.jsonl")):
    for l in open(os.path.join(s, "manifest.jsonl")):
        if l.strip():
            n += 1; by[json.loads(l).get("text", "none")] += 1
acc = json.load(open(os.path.join(s, "accounting.json"))) if os.path.exists(os.path.join(s, "accounting.json")) else {}
try:
    ix = json.load(open("/tmp/ix.json"))
except ValueError:
    ix = {}
out = open("/tmp/ex.out").read()
sk = acc.get("skipped", [])
print(json.dumps({"event": "extract", "exit": rc, "toolsMs": tt, "extractMs": te, "toolsBuilt": bool(built), "files": n,
                  "by": by, "pending": st.get("extract_pending", 0), "driveFiles": acc.get("drive_files"),
                  "skipped": len(sk) - len({x["group_on_disk"] for x in sk if x.get("group_on_disk")}),
                  "skippedList": [{"path": x["path"], "reason": x["reason"]} for x in sk[:50]],
                  "extraOnDisk": len(acc.get("extra_on_disk", [])),
                  "gen": gen, "indexing": ix.get("indexing"), "lastExtract": ix.get("last_extract"),
                  "out": out[-600:]}))
PY
exit $rc
