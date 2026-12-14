"""Plain text formats, and any undeclared file that decodes as text (the registry's fallback).

Encodings (handlers/_text.py): UTF-8 with or without BOM, UTF-16/32 with BOM (Notepad "Unicode", Excel
"Unicode text"), BOM-less UTF-16, and Windows-1252 for legacy files. Newlines become LF (Google's txt export
is CRLF). A file named as text whose bytes are binary is not indexed (loss binary_not_read): garbage would only
produce false hits.

The fallback for undeclared files stays conservative: under 2 MB, and either strict UTF-8 with no NUL byte (as
before) or a UTF-16 BOM followed by text with no control characters. Windows-1252 is never guessed for an
undeclared file, since any byte string decodes as Windows-1252.
"""
from __future__ import annotations

import os

from core.types import Accepts, Ctx, HandlerSpec, Input, Part, Result
from handlers import _text

PLAIN_EXT = (".txt", ".json", ".xml", ".log", ".yaml", ".yml")    # .csv/.tsv: csv; .eml: eml; .rtf: rtf
BINARY_RATIO = 0.02          # more control characters than this (after decoding) and a declared text file is binary


def decodes_as_text(path: str) -> bool:
    try:
        if os.path.getsize(path) >= 2_000_000:
            return False
        data = open(path, "rb").read()
    except OSError:
        return False
    enc = _text.bom(data)
    if enc in ("utf-16-le", "utf-16-be"):
        try:
            text = data.decode(enc)
        except UnicodeDecodeError:
            return False
        return not _text.has_control(text.lstrip("\ufeff"))
    if b"\0" in data:
        return False
    try:
        data.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


SPEC = HandlerSpec(
    name="plaintext", version=2, uses=("_text",),
    accepts=Accepts(ext=PLAIN_EXT, mime=("text/plain",)),
    captures=("text", "encoding"),
    losses={"binary_not_read": "a file named as text whose bytes are binary (control characters, not a known "
                               "text encoding) is not indexed"},
    fallback=True)


def extract(src: Input, ctx: Ctx) -> Result:
    data = open(src.path, "rb").read()
    text, enc = _text.decode(data)
    stats = _text.stats(enc)
    strict_utf8 = enc in ("utf-8", "utf-8-sig") and "\x00" not in text      # what the fallback has always accepted
    if not strict_utf8 and _text.control_ratio(text) > BINARY_RATIO:
        return Result([Part("body", text="")], "plain", losses=["binary_not_read"],
                      warnings=[f"binary content in a text file ({enc}); not indexed"], stats=stats)
    return Result([Part("body", text=_text.normalize(text))], "plain", stats=stats)
