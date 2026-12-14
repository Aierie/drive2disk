"""Tesseract passes shared by the pdf and image handlers."""
from __future__ import annotations

import os

from core.types import have, run

VERSION = 1

OCR_READABLE = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".ppm", ".pbm", ".pgm"}

OCR_PASSES = (("psm6", ["--psm", "6"], False), ("psm4", ["--psm", "4"], False), ("psm6-enhanced", ["--psm", "6"], True))

def _tesseract(img: str, flags: list[str]) -> str:
    # One thread per call: extraction already runs one file per core, and Tesseract's OpenMP threads on top
    # of that oversubscribe the CPU (seen here: 1-2 minutes per page with several in parallel).
    p = run(["tesseract", img, "-", *flags], env={**os.environ, "OMP_THREAD_LIMIT": "1"})
    return p.stdout.decode("utf-8", "replace") if p.returncode == 0 else ""

def ocr_image(img: str, tmp: str) -> str:
    """All OCR passes over one image, each under its own heading."""
    parts = []
    for name, flags, enhance in OCR_PASSES:
        src = img
        if enhance:
            if not have("magick"):
                continue
            # PNG at zlib level 1 without filters: the same pixels as the default PNG in half the time (the
            # default compression was 0.5 of this step's 1 s on a 1183x791 scan). Not PGM/TIFF: ImageMagick
            # rounds 16-bit to 8-bit samples differently there, which is enough to turn PO-99332 into PO0-99332
            # (fixtures/image/scanned-invoice). One thread, for the reason given in _tesseract.
            src = os.path.join(tmp, f"enh-{os.getpid()}-{abs(hash(img))}.png")
            if run(["magick", img, "-colorspace", "Gray", "-resize", "200%", "-normalize",
                    "-define", "png:compression-level=1", "-define", "png:compression-filter=0", src],
                   env={**os.environ, "MAGICK_THREAD_LIMIT": "1"}).returncode:
                continue
        t = _tesseract(src, flags).strip()
        if t:
            parts.append(f"[ocr pass {name}]\n{t}")
    return "\n\n".join(parts)
