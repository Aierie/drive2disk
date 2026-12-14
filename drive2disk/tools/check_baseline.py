#!/usr/bin/env python3
"""Compare a store's extracted texts with a recorded baseline of text hashes (HANDLERS.md, step 0/2).

  check_baseline.py STORE_ROOT [BASELINE]        compare (exit 1 on any difference)
  check_baseline.py --record STORE_ROOT [BASELINE]
BASELINE defaults to eval/baseline_text_sha.json: sha256 of every text of the vouchbench v1 corpus
(synthetic) as extracted on 2026-12-11 before the handler refactor.
"""
import hashlib
import json
import sys
from pathlib import Path

DEFAULT = Path(__file__).resolve().parent.parent / "eval" / "baseline_text_sha.json"


def hashes(store: Path) -> dict:
    pack = json.loads((store / "text.pack.json").read_text(encoding="utf-8"))
    files = pack["files"]
    if pack.get("v", 1) >= 2:            # manifest v2: the pack is keyed by record id; the baseline by path
        path = {}
        for l in (store / "manifest.jsonl").read_text(encoding="utf-8").splitlines():
            if l.strip():
                r = json.loads(l)
                path[r["id"]] = r["path"]
        files = {path.get(k, k): t for k, t in files.items()}
    return {p: hashlib.sha256(t.encode("utf-8")).hexdigest() for p, t in sorted(files.items())}


def main() -> int:
    args = sys.argv[1:]
    record = args[:1] == ["--record"]
    args = args[1:] if record else args
    store, base = Path(args[0]), Path(args[1]) if len(args) > 1 else DEFAULT
    now = hashes(store)
    if record:
        base.write_text(json.dumps(now, indent=0, sort_keys=True) + "\n")
        print(f"recorded {len(now)} hashes to {base}")
        return 0
    old = json.loads(base.read_text())
    changed = [p for p in old if p in now and now[p] != old[p]]
    gone, new = sorted(set(old) - set(now)), sorted(set(now) - set(old))
    print(f"{len(old)} in baseline: {len(old) - len(changed) - len(gone)} identical, {len(changed)} changed, "
          f"{len(gone)} missing, {len(new)} new")
    for p in (changed + gone)[:20]:
        print("  ", "changed" if p in changed else "missing", p)
    return 1 if changed or gone else 0


if __name__ == "__main__":
    sys.exit(main())
