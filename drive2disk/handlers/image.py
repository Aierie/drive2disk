"""Images: OCR (three Tesseract passes, handlers/_ocr.py).

Tesseract reads JPEG, PNG, TIFF and PNM itself; other formats (GIF, BMP, WebP, HEIC/HEIF, AVIF) are converted to
PNG by ImageMagick first (the first frame of an animation). HEIC is what phones save photos as. ImageMagick reads
it through libheif, which needs a decoder for the codec inside: HEVC for an iPhone HEIC, AV1 for AVIF. The sync
VM's tools tarball has both (Ubuntu 22.04's libheif 1.12 with libde265 and dav1d built in; checked in an exec VM on
13 Dec 2026, results/filetypes.md). On Ubuntu 24.04 the HEVC decoder is a separate package, libheif-plugin-libde265.
A file that cannot be decoded is reported with the loss "undecodable_image" and the converter's message as a
warning, not silently returned empty."""
from __future__ import annotations

import os
import tempfile

from core.types import Accepts, Ctx, HandlerSpec, Input, Part, Result, have, run
from handlers._ocr import OCR_READABLE, ocr_image

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".gif", ".bmp", ".webp", ".heic", ".heif", ".avif")
_MAGIC = (b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"II*\x00", b"MM\x00*", b"BM")
# ISO base media files whose ftyp brand is a HEIF image (HEVC or AVIF coded); video brands (mp4, qt) are not claimed
_HEIF_BRANDS = (b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1", b"avif", b"avis")


def _sniff(head: bytes, path: str) -> bool:
    return head.startswith(_MAGIC) or head[8:12] == b"WEBP" or (head[4:8] == b"ftyp" and head[8:12] in _HEIF_BRANDS)


def extract_image(path: str) -> tuple[str, str, str | None]:
    """(text, method, warning). The warning is set when the image could not be decoded at all."""
    if not have("tesseract"):
        return "", "none", None
    ext = os.path.splitext(path)[1].lower()
    with open(path, "rb") as f:
        head = f.read(16)
    readable = ext in OCR_READABLE and not (head[4:8] == b"ftyp")      # a HEIC named .jpg is still HEIC
    with tempfile.TemporaryDirectory(prefix="drive2disk-") as tmp:
        src = path
        if not readable:
            if not have("magick"):
                return "", "none", "ImageMagick (magick) is needed to read this image format"
            src = os.path.join(tmp, "in.png")
            p = run(["magick", path + "[0]", "-define", "png:compression-level=1", "-define", "png:compression-filter=0", src],
                    env={**os.environ, "MAGICK_THREAD_LIMIT": "1"})
            if p.returncode or not os.path.exists(src):
                msg = p.stderr.decode("utf-8", "replace").strip().splitlines()
                msg = (msg[0] if msg else f"exit {p.returncode}").replace(path, os.path.basename(path))
                return "", "none", "magick: " + msg[:300]
        t = ocr_image(src, tmp)
    return t, ("ocr" if t else "none"), None


SPEC = HandlerSpec(name="image", version=2,
                   accepts=Accepts(ext=IMAGE_EXT, mime=("image/jpeg", "image/png", "image/tiff", "image/gif", "image/bmp", "image/webp",
                                                        "image/heic", "image/heif", "image/avif"), sniff=_sniff),
                   cost="ocr", needs=("tesseract",), uses=("_ocr",), captures=("ocr",),
                   losses={"undecodable_image": "an image ImageMagick cannot decode here is not read (for example an HEVC-coded "
                                                "HEIC on a machine whose libheif has no HEVC decoder)"})


def extract(src: Input, ctx: Ctx) -> Result:
    if "ocr" not in ctx.allow:
        return Result([Part("body", text="")], "none", deferred="ocr")
    if not have("tesseract"):                   # retried by every extraction until the tool is there (status: WAITING FOR A TOOL)
        return Result([Part("body", text="")], "none", deferred="ocr",
                      warnings=["Tesseract is not installed on this machine: the image is not read by OCR yet"])
    text, method, warning = extract_image(src.path)
    if warning:
        return Result([Part("body", text="")], "none", losses=["undecodable_image"], warnings=[warning])
    return Result([Part("body", text=text)], method)
