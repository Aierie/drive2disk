#!/bin/sh
# npm run deploy: upload, then wait until the code that runs syncs is the code just uploaded.
# An upload is not a deploy that is live: the front end switches at once, but the Durable Object that runs syncs and
# extraction keeps its old code until it restarts (wrangler.jsonc code_update_strategy.max_delay). A proof started in
# between tests the previous build (13 Dec 2026). This polls /r/build until the front end and the object both report the
# version wrangler printed and the object bundles the pyz built here; it exits 1 if that does not happen in time.
set -eu
cd "$(dirname "$0")/.."
# WRANGLER_CONFIG: a config other than wrangler.jsonc, e.g. an untracked wrangler.local.jsonc with your own IDs.
cfg=${WRANGLER_CONFIG:-wrangler.jsonc}
rev=$(git rev-parse --short HEAD)$(git diff --quiet HEAD -- . ../../drive2disk || echo -dirty)
out=$(npx wrangler deploy -c "$cfg" --var "DS_BUILD:$rev" 2>&1) || { printf '%s\n' "$out"; exit 1; }
printf '%s\n' "$out" | grep -v '^$'
ver=$(printf '%s\n' "$out" | sed -n 's/.*Current Version ID: *\([0-9a-f-]*\).*/\1/p' | tail -1)
[ -n "$ver" ] || { echo "deploy: no version ID in wrangler's output"; exit 1; }
pyz=$(python3 -c "import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest()[:16])" ../../drive2disk/dist/drive2disk.pyz)
base=$(sed -n 's/.*"PUBLIC_BASE": *"\([^"]*\)".*/\1/p' "$cfg" | head -1)
want="$ver $ver $pyz"
i=0
while :; do
  got=$(curl -fsS --max-time 10 "$base/r/build" 2>/dev/null | python3 -c "import json,sys;d=json.load(sys.stdin);print(d.get('worker'),d.get('object'),d.get('pyz'))" 2>/dev/null || echo "unreachable")
  if [ "$got" = "$want" ]; then
    echo "deploy: live after ${i}s: version $ver (build $rev, pyz $pyz) on the front end and the Durable Object"
    exit 0
  fi
  if [ "$i" -ge 180 ]; then
    echo "deploy: NOT LIVE after ${i}s. Wanted worker, object, pyz = $want; /r/build says $got. Do not run a proof yet."
    exit 1
  fi
  sleep 5; i=$((i + 5))
done
