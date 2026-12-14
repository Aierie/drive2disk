#!/usr/bin/env python3
"""Make or refresh a handler fixture (HANDLERS.md, section 2, "Tests").

  new_fixture.py HANDLER CASE INPUT [--twin INPUT2] [--case-json FILE] [--shrink-images]
      copies INPUT (and the second export INPUT2) into fixtures/HANDLER/CASE/ as input.<ext> / input-2.<ext>,
      removing account metadata, writes case.json (from --case-json, or a skeleton) and expected.txt.
  new_fixture.py --regen HANDLER[/CASE]
      rewrites expected.txt from the current handler; do this only together with a version bump.

Scrubbing (the content of lab files is synthetic, the account's name is not): in Office zips, person display
names, comment authors and docProps creator/lastModifiedBy become "Fixture Author"; with --shrink-images every
picture becomes a 1x1 PNG of the same name and markdown data: URIs carry that PNG, so a fixture stays small
while keeping the structure the handler reads. The same rewrite is applied to INPUT and INPUT2, so any
difference between the two is Google's.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FIXTURES = ROOT / "fixtures"
AUTHOR = "Fixture Author"
PNG_1X1 = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
_SCRUB = [
    (re.compile(rb'displayName="[^"]*"'), b'displayName="' + AUTHOR.encode() + b'"'),
    (re.compile(rb"<author>(?!tc=)[^<]*</author>"), b"<author>" + AUTHOR.encode() + b"</author>"),
    (re.compile(rb'w:author="[^"]*"'), b'w:author="' + AUTHOR.encode() + b'"'),
    (re.compile(rb'w:initials="[^"]*"'), b'w:initials="FA"'),
    (re.compile(rb"<dc:creator>[^<]*</dc:creator>"), b"<dc:creator>" + AUTHOR.encode() + b"</dc:creator>"),
    (re.compile(rb"<cp:lastModifiedBy>[^<]*</cp:lastModifiedBy>"), b"<cp:lastModifiedBy>" + AUTHOR.encode() + b"</cp:lastModifiedBy>"),
    (re.compile(rb'<p188:author [^>]*name="[^"]*"'), None),   # pptx modern comments: handled below
]
_MD_DATA = re.compile(r"data:image/[a-z+]+;base64,[A-Za-z0-9+/=]+")


def scrub_zip(src: Path, dst: Path, shrink: bool) -> None:
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info)
            if info.filename.endswith((".xml", ".rels", ".vml")):
                for rx, rep in _SCRUB:
                    if rep is not None:
                        data = rx.sub(rep, data)
                data = re.sub(rb'(<p188:author [^>]*?)name="[^"]*"', rb'\1name="' + AUTHOR.encode() + b'"', data)
                data = re.sub(rb'(<p:cmAuthor [^>]*?)name="[^"]*"', rb'\1name="' + AUTHOR.encode() + b'"', data)
            elif shrink and re.search(r"/media/[^/]+\.(png|jpe?g|gif|bmp|tiff?|emf|wmf)$", info.filename, re.I):
                data = PNG_1X1
            zout.writestr(info, data)


def place(src: Path, dst: Path, shrink: bool) -> None:
    ext = src.suffix.lower()
    if ext in (".docx", ".xlsx", ".pptx", ".xlsm"):
        scrub_zip(src, dst, shrink)
    elif ext == ".md" and shrink:
        t = src.read_text(encoding="utf-8")
        dst.write_text(_MD_DATA.sub("data:image/png;base64," + base64.b64encode(PNG_1X1).decode(), t), encoding="utf-8")
    else:
        shutil.copyfile(src, dst)


def golden(case_dir: Path) -> None:
    import handlers
    case = json.loads((case_dir / "case.json").read_text())
    inp = next(p for p in sorted(case_dir.iterdir()) if p.name.startswith("input.") )
    name = case_dir.parent.name
    text, method, extra = handlers.extract_file(str(inp), declared=case.get("declared"))
    if extra.get("handler", "").split("@")[0] != name:
        raise SystemExit(f"{inp}: the registry selects {extra.get('handler')}, not {name}")
    (case_dir / "expected.txt").write_bytes(f"# {extra['handler']}\n{text}".encode("utf-8"))   # bytes: keep CRLF
    print(f"{case_dir.relative_to(ROOT)}: {len(text)} chars, method {method}, {extra['handler']}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("handler")
    ap.add_argument("case", nargs="?")
    ap.add_argument("input", nargs="?")
    ap.add_argument("--twin")
    ap.add_argument("--case-json")
    ap.add_argument("--shrink-images", action="store_true")
    ap.add_argument("--regen", action="store_true")
    a = ap.parse_args()
    if a.regen:
        h, _, c = a.handler.partition("/")
        dirs = [FIXTURES / h / c] if c else sorted(p for p in (FIXTURES / h).iterdir() if (p / "case.json").exists())
        for d in dirs:
            golden(d)
        return 0
    d = FIXTURES / a.handler / a.case
    d.mkdir(parents=True, exist_ok=True)
    src = Path(a.input)
    place(src, d / ("input" + src.suffix.lower()), a.shrink_images)
    case = json.loads(Path(a.case_json).read_text()) if a.case_json else {"origin": "upload", "markers": {}}
    if a.twin:
        t = Path(a.twin)
        place(t, d / ("input-2" + t.suffix.lower()), a.shrink_images)
        case["twin"] = "input-2" + t.suffix.lower()
    (d / "case.json").write_text(json.dumps(case, indent=1, ensure_ascii=False) + "\n")
    golden(d)
    return 0


if __name__ == "__main__":
    sys.exit(main())
