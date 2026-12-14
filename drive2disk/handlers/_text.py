"""Bytes to text for the plain formats (plaintext, csv, markdown, html, eml, svg): encoding detection with the
standard library only, and one newline convention.

Order: a byte order mark (UTF-8, UTF-16 LE/BE, UTF-32 LE/BE) decides; else strict UTF-8; else UTF-16 without a
BOM when every other byte is NUL (some exporters); else UTF-8 with replacement when the file is mostly valid
UTF-8 (one broken byte in a UTF-8 file must not turn every accented letter into mojibake); else Windows-1252,
the encoding of legacy Windows and Excel "CSV" files, which is a superset of the printable part of Latin-1 (its
five undefined bytes fall back to Latin-1). Newlines: CRLF and lone CR become LF, so a Google txt/csv export
(CRLF) and the same text saved on Linux give the same searchable text and no line ends in a stray CR.
"""
from __future__ import annotations

import codecs
import re

VERSION = 1

_BOMS = (                                   # longest first: the UTF-32 LE BOM starts with the UTF-16 LE one
    (b"\xff\xfe\x00\x00", "utf-32-le"),
    (b"\x00\x00\xfe\xff", "utf-32-be"),
    (b"\xef\xbb\xbf", "utf-8"),
    (b"\xff\xfe", "utf-16-le"),
    (b"\xfe\xff", "utf-16-be"),
)
_UTF8_MULTIBYTE = re.compile(rb"[\xc2-\xdf][\x80-\xbf]|[\xe0-\xef][\x80-\xbf]{2}|[\xf0-\xf4][\x80-\xbf]{3}")
# Characters that do not occur in text: C0 controls other than tab, LF, VT, FF, CR, and ESC (ANSI colour in logs).
_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1a\x1c-\x1f\x7f]")


def _latin1_fill(err: UnicodeDecodeError):
    return err.object[err.start:err.end].decode("latin-1"), err.end


codecs.register_error("drive2disk-latin1", _latin1_fill)


def bom(data: bytes) -> str | None:
    for mark, enc in _BOMS:
        if data.startswith(mark):
            return enc
    return None


def bomless_utf16(data: bytes) -> str | None:
    """utf-16-le/-be when the sample looks like ASCII-range text stored in UTF-16 without a BOM."""
    s = data[:4096]
    if len(s) < 4:
        return None
    s = s[:len(s) - len(s) % 2]
    even, odd = s[0::2], s[1::2]
    n = len(odd)
    for zeros, other, enc in ((odd, even, "utf-16-le"), (even, odd, "utf-16-be")):
        if zeros.count(0) >= 0.9 * n and other.count(0) <= 0.01 * n:
            return enc
    return None


def decode(data: bytes) -> tuple[str, str]:
    """(text, encoding name). Never raises; newlines are not touched here (see normalize)."""
    enc = bom(data)
    if enc:
        text = data.decode(enc, "replace")
        return (text[1:] if text.startswith("\ufeff") else text), enc + ("-sig" if enc == "utf-8" else "")
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    enc = bomless_utf16(data)
    if enc:
        return data.decode(enc, "replace"), enc
    good = len(_UTF8_MULTIBYTE.findall(data))
    text = data.decode("utf-8", "replace")
    bad = text.count("\ufffd") - data.count(b"\xef\xbf\xbd")
    if good > bad:
        return text, "utf-8+replace"
    return data.decode("cp1252", "drive2disk-latin1"), "cp1252"


def decode_declared(data: bytes, charset: str | None) -> tuple[str, str]:
    """Decode with a charset a container declares (HTML meta, MIME part), falling back to decode() when the label
    is unknown or the bytes do not fit it. Labels for ASCII and Latin-1 mean Windows-1252, as browsers read them."""
    cs = (charset or "").strip().strip("\"'").lower()
    if not cs or bom(data):
        return decode(data)
    if cs in ("us-ascii", "ascii", "iso-8859-1", "iso8859-1", "latin1", "latin-1", "l1", "windows-1252", "cp1252"):
        try:
            return data.decode("utf-8"), "utf-8"               # mislabelled UTF-8 is the common case
        except UnicodeDecodeError:
            return data.decode("cp1252", "drive2disk-latin1"), "cp1252"
    try:
        codecs.lookup(cs)
        return data.decode(cs), cs
    except (LookupError, UnicodeDecodeError):
        return decode(data)


def stats(enc: str) -> dict:
    """The record's stats entry for an encoding: nothing for plain UTF-8 (with or without BOM)."""
    return {} if enc in ("utf-8", "utf-8-sig") else {"encoding": enc}


def normalize(text: str) -> str:
    """CRLF and lone CR to LF; NUL characters removed."""
    if "\r" in text:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text.replace("\x00", "") if "\x00" in text else text


def control_ratio(text: str) -> float:
    """Share of characters that never occur in text (a binary file read as text has many)."""
    if not text:
        return 0.0
    return len(_CONTROL.findall(text[:65536])) / min(len(text), 65536)


def has_control(text: str) -> bool:
    return _CONTROL.search(text) is not None
