#!/usr/bin/env python3
"""Build audit bundles: page images of a file beside the text our handler gives for it (HANDLERS.md, "LLM check").

  audit_bundle.py OUT [HANDLER ...]                 every fixture (of those handlers)
  audit_bundle.py OUT --store STORE --sample N [--formats docx,pdf]
                                                    N records per rendition format from a store (synthetic corpora only)

Each bundle is OUT/<handler>/<case>/: page-1.png ... (at most --pages, default 4, 80 dpi), text.txt (the handler's
text, as indexed), meta.json ({handler fingerprint, case, source, pages, rendered_by}). Pages come from the file
itself for PDF and images, and from LibreOffice's PDF of it for office files and other text formats. LibreOffice
draws what a person sees in an office suite; it is not the source of truth either (it may differ from Word or Google
on layout), so a reviewer reads a difference as "check", not as proof.

A developer session then compares each bundle's pages with its text and appends one line per case to
handlers/AUDITS.jsonl: {"handler": fingerprint, "case": "<handler>/<case>", "missing": [...], "garbled": [...],
"order": [...], "verdict": "ok" | "findings", "date": "YYYY-MM-DD"}. Every finding becomes a fixture marker.
Nothing here calls a model, and nothing runs on the VM.
"""
from __future__ import annotations

import json
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import handlers  # noqa: E402

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".avif", ".heic", ".heif"}


def render(src: Path, out: Path, pages: int) -> tuple[list[Path], str]:
    out.mkdir(parents=True, exist_ok=True)
    ext = src.suffix.lower()
    if ext in IMAGE_EXT:
        dest = out / "page-1.png"
        try:                                        # one format for the reviewer; PIL reads what the handler can
            from PIL import Image
            with Image.open(src) as im:
                im.convert("RGB").save(dest)
            return [dest], "the file itself"
        except Exception as e:                      # e.g. HEIC without its decoder: no picture to compare with
            return [], f"the image could not be decoded here: {type(e).__name__}"
    pdf, how = src, "the file itself"
    with tempfile.TemporaryDirectory() as td:
        if ext != ".pdf":
            r = subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", td, str(src)],
                               capture_output=True, text=True, timeout=180)
            got = list(Path(td).glob("*.pdf"))
            if not got:
                return [], f"LibreOffice could not render it: {(r.stderr or r.stdout).strip()[:200]}"
            pdf, how = got[0], "LibreOffice PDF"
        subprocess.run(["pdftoppm", "-r", "80", "-png", "-l", str(pages), str(pdf), str(out / "page")],
                       capture_output=True, timeout=180)
    imgs = sorted(out.glob("page-*.png"), key=lambda p: int(p.stem.split("-")[-1]))
    for i, p in enumerate(imgs, 1):                 # pdftoppm pads numbers by page count: page-01 -> page-1
        if p.name != f"page-{i}.png":
            p.rename(out / f"page-{i}.png")
    return sorted(out.glob("page-*.png"), key=lambda p: int(p.stem.split("-")[-1])), how


def bundle(src: Path, declared: str, case: str, out: Path, pages: int, source: str) -> dict:
    text, method, info = handlers.extract_file(str(src), declared=declared or None)
    d = out / case
    if d.exists():
        shutil.rmtree(d)
    imgs, how = render(src, d, pages)
    (d / "text.txt").write_text(text, encoding="utf-8")
    meta = {"handler": info.get("handler"), "case": case, "source": source, "method": method,
            "pages": [p.name for p in imgs], "rendered_by": how, "text_chars": len(text)}
    (d / "meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False) + "\n")
    return meta


def fixtures(names: list[str]):
    for hdir in sorted((ROOT / "fixtures").iterdir()):
        if not hdir.is_dir() or (names and hdir.name not in names):
            continue
        for cdir in sorted(p for p in hdir.iterdir() if p.is_dir()):
            inp = next((p for p in sorted(cdir.glob("input.*"))), None)
            if inp:
                yield hdir.name, cdir, inp


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    out = Path(argv[0])
    args = argv[1:]
    pages = 4
    if "--pages" in args:
        i = args.index("--pages")
        pages = int(args[i + 1])
        del args[i:i + 2]
    metas = []
    if "--store" in args:
        store = Path(args[args.index("--store") + 1])
        n = int(args[args.index("--sample") + 1]) if "--sample" in args else 20
        fmts = set(args[args.index("--formats") + 1].split(",")) if "--formats" in args else None
        recs = [json.loads(l) for l in (store / "manifest.jsonl").read_text().splitlines() if l.strip()]
        by: dict[str, list[dict]] = {}
        for r in recs:
            rd = r.get("rendition") or {}
            f = rd.get("file")
            if r.get("state") == "ok" and f and (fmts is None or rd.get("format") in fmts):
                by.setdefault(rd.get("format"), []).append(r)
        rng = random.Random(20261211)
        for fmt, rs in sorted(by.items()):
            for r in rng.sample(rs, min(n, len(rs))):
                src = store / r["rendition"]["file"]
                case = f"sample-{fmt}/{r['path'].replace('/', '__')}"
                metas.append(bundle(src, "", case, out, pages, f"store record ({fmt})"))
    else:
        for h, cdir, inp in fixtures(args):
            case = json.loads((cdir / "case.json").read_text()) if (cdir / "case.json").exists() else {}
            metas.append(bundle(inp, case.get("declared", ""), f"{h}/{cdir.name}", out, pages, case.get("origin", "fixture")))
    (out / "index.json").write_text(json.dumps(metas, indent=1, ensure_ascii=False) + "\n")
    for m in metas:
        print(f"{m['case']}: {m['handler']}, {len(m['pages'])} page images ({m['rendered_by']}), {m['text_chars']} chars")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
