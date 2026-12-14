#!/usr/bin/env python3
"""Build drive2disk.pyz: the CLI plus core/, handlers/ and sources/, one file to put on the disk (HANDLERS.md, section 3).
Standard library only, so the VM needs nothing but python3. The archive is reproducible: fixed member order and
timestamps, so the same sources give the same bytes and the same sha256 (printed; the runner can compare it).

  build_pyz.py [OUT]        default OUT: dist/drive2disk.pyz
"""
from __future__ import annotations

import hashlib
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAIN = 'import runpy, sys\nsys.argv[0] = "drive2disk"\nrunpy.run_module("drive2disk", run_name="__main__")\n'


def members() -> list[tuple[str, bytes]]:
    out = [("__main__.py", MAIN.encode()), ("drive2disk.py", (ROOT / "drive2disk.py").read_bytes())]
    for pkg in ("core", "handlers", "sources"):
        for p in sorted((ROOT / pkg).rglob("*")):
            if p.is_file() and p.suffix in (".py", ".jsonl") and "__pycache__" not in p.parts:
                out.append((str(p.relative_to(ROOT)), p.read_bytes()))
    return out


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist" / "drive2disk.pyz"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    with open(tmp, "wb") as f:
        f.write(b"#!/usr/bin/env python3\n")
        with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in members():
                info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
                info.external_attr = 0o644 << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, data)
    tmp.chmod(0o755)
    tmp.replace(out)
    print(f"{out}: {out.stat().st_size} bytes, sha256 {hashlib.sha256(out.read_bytes()).hexdigest()[:16]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
