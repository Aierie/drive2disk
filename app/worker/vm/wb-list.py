#!/usr/bin/env python3
"""Write-back (beta): list a space's disk, mounted read-only in an Archil exec VM.

    wb-list.py ROOT

Prints one JSON line: {"event":"wblist","now":<ms, this VM's clock>,"files":[[path,size,mtime_ms],...],
"dirs":[path,...],"other":[[path,why],...],"truncated":bool}. Paths are relative to ROOT and "/"-separated.
Nothing is read but names and stat(); nothing is written. Links are not followed (they are listed as "other").
The planner (src/writeback-plan.ts) decides what to do with the listing.
"""
import json
import os
import stat
import sys
import time

MAX_ENTRIES = 50_000          # exec stdout is cut at 4 MiB (gap 32): a bigger space is refused, never half-listed


def main() -> int:
    root = sys.argv[1]
    files, dirs, other = [], [], []
    n = 0
    truncated = False
    now = int(time.time() * 1000)
    st0 = os.stat(root)
    if not stat.S_ISDIR(st0.st_mode):
        print(json.dumps({"event": "wblist", "error": "root is not a directory"}))
        return 2
    stack = [""]
    while stack and not truncated:
        rel = stack.pop()
        full = os.path.join(root, rel) if rel else root
        try:
            names = sorted(os.listdir(os.fsencode(full)))
        except OSError as e:
            other.append([rel or ".", f"could not be listed: {e.strerror}"])
            continue
        for raw in names:
            try:
                name = raw.decode("utf-8")
            except UnicodeDecodeError:
                other.append([os.path.join(rel, raw.decode("utf-8", "replace")), "name is not valid UTF-8"])
                continue
            p = f"{rel}/{name}" if rel else name
            if p == ".archil":
                continue
            n += 1
            if n > MAX_ENTRIES:
                truncated = True
                break
            try:
                st = os.lstat(os.path.join(full, name))
            except OSError as e:
                other.append([p, f"could not be read: {e.strerror}"])
                continue
            if stat.S_ISDIR(st.st_mode):
                dirs.append(p)
                stack.append(p)
            elif stat.S_ISREG(st.st_mode):
                files.append([p, st.st_size, st.st_mtime_ns // 1_000_000])
            elif stat.S_ISLNK(st.st_mode):
                other.append([p, "a symbolic link (links are not copied)"])
            else:
                other.append([p, "not a regular file"])
    print(json.dumps({"event": "wblist", "now": now, "files": files, "dirs": dirs, "other": other, "truncated": truncated},
                     ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
