"""PDF: the text layer per page (pdftotext -layout); a page that is a scan is OCRed; alt text from the structure tree.

Which pages are scans is decided from the page itself, not from how much text it has:
  - a page with at least MIN_PAGE_CHARS non-space characters is a text page (no further check, no extra call);
  - a page with no text at all is OCRed: the embedded image when it is the page's only one, otherwise the page
    rendered at 300 dpi (a page with no image either can hold only vector drawing, such as text converted to
    outlines: it is OCRed unless it renders blank);
  - a page with a little text (a short Google Doc, the last page of a document, a scanner's stamp on a scan) is
    a scan only when its images cover at least SCAN_COVERAGE of its area: one `pdfimages -list` over the whole
    PDF gives each image's pixels and resolution, one `pdfinfo` the page sizes (both only for PDFs that have
    such a page). A scan keeps its short text layer before the OCR text; any other short page keeps its text.
Alt text (/Alt) and replacement text (/ActualText) of a tagged PDF's structure elements are read with a small
parser of the file's objects, plain and Flate-compressed object streams; pdftotext reads neither."""
from __future__ import annotations

import mmap
import os
import re
import tempfile
import zlib

from core.types import Accepts, Ctx, HandlerSpec, Input, Part, Result, have, run
from handlers._ocr import OCR_READABLE, ocr_image

MIN_PAGE_CHARS = 20          # a page with at least this many non-space characters is a text page, checked no further
SCAN_COVERAGE = 0.5          # a shorter page is a scan when its images cover at least this share of its area
BLANK_LEVEL = 250            # a rendered page with no gray value below this is blank (nothing to OCR)
MAX_ALT_CHARS = 100_000      # alt/actual text kept per file
MAX_OBJSTM_BYTES = 64 << 20  # decompressed object streams read per file


# ---- which pages are scans -------------------------------------------------------------------------------

def _image_listing(pdf: str) -> dict[int, list[list[str]]]:
    """page -> rows of `pdfimages -list` (page num type width height color comp bpc enc interp object ID x-ppi ...)."""
    out: dict[int, list[list[str]]] = {}
    if not have("pdfimages"):
        return out
    for ln in run(["pdfimages", "-list", pdf]).stdout.decode("utf-8", "replace").splitlines()[2:]:
        f = ln.split()
        if len(f) >= 14 and f[0].isdigit():
            out.setdefault(int(f[0]), []).append(f)
    return out


def _page_areas(pdf: str, last: int) -> dict[int, float]:
    """page -> area in square points, from `pdfinfo -f 1 -l LAST`."""
    out = {}
    p = run(["pdfinfo", "-f", "1", "-l", str(last), pdf]) if have("pdfinfo") else None
    for m in re.finditer(r"^Page\s+(\d+)\s+size:\s+([\d.]+) x ([\d.]+)", p.stdout.decode("utf-8", "replace") if p else "", re.M):
        out[int(m.group(1))] = float(m.group(2)) * float(m.group(3))
    return out


def _image_area(row: list[str]) -> float | None:
    """Area an image is drawn at, in square points (pixels / ppi * 72); None when pdfimages gives no usable ppi."""
    try:
        # x-ppi and y-ppi counted from the end: an inline image has one "[inline]" field where others have "num gen"
        w, h, xppi, yppi = float(row[3]), float(row[4]), float(row[-4]), float(row[-3])
    except ValueError:
        return None
    if xppi <= 0 or yppi <= 0:
        return None
    return (w / xppi * 72) * (h / yppi * 72)


def _is_scan(rows: list[list[str]], page_area: float | None) -> bool:
    imgs = [r for r in rows if r[2] in ("image", "stencil")]   # an smask is the alpha of another image, not more area
    if not imgs:
        return False
    if not page_area:
        return True                                  # unknown page size: a short page with images, as before
    total = 0.0
    for r in imgs:
        a = _image_area(r)
        if a is None:
            return True
        total += a
    return total >= SCAN_COVERAGE * page_area


def _blank(pdf: str, page: int) -> bool:
    """True when the page rendered at 50 dpi in gray has no pixel darker than BLANK_LEVEL (about 10 ms)."""
    data = run(["pdftoppm", "-r", "50", "-gray", "-f", str(page), "-l", str(page), pdf]).stdout
    m = re.match(rb"P5\s+\d+\s+\d+\s+\d+\s", data)       # binary PGM; pdftoppm writes no comments
    return bool(m) and not data[m.end():].translate(None, bytes(range(BLANK_LEVEL, 256)))


def _page_image(pdf: str, page: int, rows: list[list[str]], tmp: str) -> str | None:
    """The image to OCR for one PDF page: the embedded scan itself when the page is a single image (re-rendering
    it loses detail), otherwise the page rendered at 300 dpi. A page without images that renders blank gives None.
    The rendering is an uncompressed TIFF: the same pixels and 300 dpi resolution as the PNG used before, in a
    quarter of the time (98 ms against 440 ms for a letter page; PNG compression was the difference)."""
    base = os.path.join(tmp, f"p{page}")
    if len(rows) == 1:
        run(["pdfimages", "-all", "-f", str(page), "-l", str(page), pdf, base])
        got = sorted(f for f in os.listdir(tmp) if f.startswith(f"p{page}-"))
        if got and os.path.splitext(got[0])[1].lower() in OCR_READABLE:
            return os.path.join(tmp, got[0])
    if not rows and _blank(pdf, page):
        return None
    if run(["pdftoppm", "-r", "300", "-tiff", "-tiffcompression", "none", "-singlefile", "-f", str(page), "-l", str(page),
            pdf, base]).returncode == 0 and os.path.exists(base + ".tif"):
        return base + ".tif"
    return None


# ---- alt text from the structure tree -----------------------------------------------------------------------

_PDFDOC = {0x18: "˘", 0x19: "ˇ", 0x1a: "ˆ", 0x1b: "˙", 0x1c: "˝", 0x1d: "˛", 0x1e: "˚",
           0x1f: "˜", 0x80: "•", 0x81: "†", 0x82: "‡", 0x83: "…", 0x84: "—", 0x85: "–",
           0x86: "ƒ", 0x87: "⁄", 0x88: "‹", 0x89: "›", 0x8a: "−", 0x8b: "‰", 0x8c: "„",
           0x8d: "“", 0x8e: "”", 0x8f: "‘", 0x90: "’", 0x91: "‚", 0x92: "™", 0x93: "ﬁ",
           0x94: "ﬂ", 0x95: "Ł", 0x96: "Œ", 0x97: "Š", 0x98: "Ÿ", 0x99: "Ž", 0x9a: "ı",
           0x9b: "ł", 0x9c: "œ", 0x9d: "š", 0x9e: "ž", 0xa0: "€"}
_ESC = {ord("n"): b"\n", ord("r"): b"\r", ord("t"): b"\t", ord("b"): b"\b", ord("f"): b"\f",
        ord("("): b"(", ord(")"): b")", ord("\\"): b"\\"}
_KEY = re.compile(rb"/(Alt|ActualText)\s*([(<])(?!<)")
_OBJSTM = re.compile(rb"/Type\s*/ObjStm\b")
_OBJ = re.compile(rb"\d+\s+\d+\s+obj\b")


def _literal(b: bytes, i: int) -> bytes:
    """The PDF literal string starting after the '(' at b[i-1]."""
    out, depth, n = bytearray(), 1, len(b)
    while i < n:
        c = b[i]
        if c == 0x5C and i + 1 < n:                       # backslash
            d = b[i + 1]
            if d in _ESC:
                out += _ESC[d]
                i += 2
            elif 0x30 <= d <= 0x37:                       # octal, up to 3 digits
                j = i + 1
                while j < n and j < i + 4 and 0x30 <= b[j] <= 0x37:
                    j += 1
                out.append(int(b[i + 1:j], 8) & 0xFF)
                i = j
            elif d in (0x0A, 0x0D):                       # line continuation
                i += 3 if b[i + 1:i + 3] == b"\r\n" else 2
            else:
                out.append(d)
                i += 2
            continue
        if c == 0x28:
            depth += 1
        elif c == 0x29:
            depth -= 1
            if depth == 0:
                break
        out.append(c)
        i += 1
    return bytes(out)


def _hexstr(b: bytes, i: int) -> bytes:
    j = b.find(b">", i)
    h = re.sub(rb"[^0-9A-Fa-f]", b"", b[i:j if j >= 0 else len(b)])
    return bytes.fromhex((h + b"0" if len(h) % 2 else h).decode())


def _text_string(raw: bytes) -> str:
    """A PDF text string: UTF-16BE or UTF-8 with a byte order mark, otherwise PDFDocEncoding."""
    if raw[:2] == b"\xfe\xff":
        s = raw[2:].decode("utf-16-be", "replace")
        s = re.sub("\x1b[^\x1b]*\x1b", "", s)             # language escape sequences
    elif raw[:3] == b"\xef\xbb\xbf":
        s = raw[3:].decode("utf-8", "replace")
    else:
        s = "".join(_PDFDOC.get(c, chr(c)) for c in raw)
    return s.replace("\r\n", "\n").replace("\r", "\n")


def _scan_objects(buf: bytes, starts: list[int], ends: list[int], found: list[tuple[str, str, str]]) -> None:
    """Collect (key, structure type, text) for each /Alt or /ActualText in the objects buf[starts[k]:ends[k]]."""
    for s, e in zip(starts, ends):
        obj = buf[s:e]
        k = obj.find(b"stream")
        if k >= 0 and obj[k:k + 7] in (b"stream\r", b"stream\n"):
            obj = obj[:k]
        if b"/Alt" not in obj and b"/ActualText" not in obj:
            continue
        st = re.search(rb"/S\s*/([A-Za-z0-9_#.-]+)", obj)
        for m in _KEY.finditer(obj):
            raw = _literal(obj, m.end()) if m.group(2) == b"(" else _hexstr(obj, m.end())
            found.append((m.group(1).decode(), st.group(1).decode("latin-1") if st else "", _text_string(raw)))


def _object_stream(data, m: re.Match) -> tuple[bytes, list[int], list[int]] | None:
    """Decompress the object stream whose dictionary holds match m; (content, object starts, object ends)."""
    d0 = data.rfind(b"obj", max(0, m.start() - 4096), m.start())
    k = data.find(b"stream", m.end(), m.end() + 4096)
    if d0 < 0 or k < 0:
        return None
    head = bytes(data[d0:k])
    if not re.search(rb"/Filter\s*\[?\s*/FlateDecode\s*\]?", head) or b"/DecodeParms" in head:
        return None
    n, first = re.search(rb"/N\s+(\d+)", head), re.search(rb"/First\s+(\d+)", head)
    if not n or not first:
        return None
    s = k + 6
    s += 2 if data[s:s + 2] == b"\r\n" else 1
    ln = re.search(rb"/Length\s+(\d+)(?!\s+\d+\s+R)", head)
    e = s + int(ln.group(1)) if ln else data.find(b"endstream", s)
    if e < s:
        return None
    try:
        body = zlib.decompressobj().decompress(bytes(data[s:e]), MAX_OBJSTM_BYTES)
    except zlib.error:
        return None
    fst = int(first.group(1))
    nums = body[:fst].split()
    offs = sorted({int(x) + fst for x in nums[1::2][:int(n.group(1))] if x.isdigit()})
    return body, offs, offs[1:] + [len(body)]


def alt_texts(path: str) -> list[tuple[str, str, str]]:
    """(key, structure type, text) for the /Alt and /ActualText entries of a PDF's objects, in file order, including
    those inside Flate object streams. An encrypted PDF gives [] (its strings are ciphertext)."""
    found: list[tuple[str, str, str]] = []
    if os.path.getsize(path) == 0:
        return found
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if data.find(b"/Encrypt") >= 0:
            return found
        hits = [m.start() for m in re.finditer(rb"/(?:Alt|ActualText)\s*[(<]", data)]
        if hits:
            starts, ends = [], []
            for h in hits:
                s = data.rfind(b"obj", 0, h)
                e = data.find(b"endobj", h)
                if s >= 0 and (not starts or s != starts[-1]):
                    starts.append(s + 3)
                    ends.append(e if e >= 0 else len(data))
            _scan_objects(data, starts, ends, found)
        budget = MAX_OBJSTM_BYTES
        for m in _OBJSTM.finditer(data):
            got = _object_stream(data, m)
            if got and budget > 0:
                budget -= len(got[0])
                _scan_objects(*got, found)
    return found


def _alt_parts(path: str, body: str) -> list[Part]:
    """Parts for alt text and for replacement text that the text layer does not already hold."""
    try:
        found = alt_texts(path)
    except (OSError, ValueError):
        return []
    norm = lambda s: re.sub(r"\s+", " ", s).strip()
    have_text, seen = norm(body), set()
    alt, actual, size = [], [], 0
    for key, _st, t in found:
        t = norm(t)
        if not t or t in seen or t in have_text or size > MAX_ALT_CHARS:
            continue
        seen.add(t)
        size += len(t)
        (alt if key == "Alt" else actual).append(t)
    parts = []
    if alt:
        parts.append(Part("alt", label="Alt text:", text="\n".join(alt)))
    if actual:
        parts.append(Part("alt", label="Actual text:", text="\n".join(actual)))
    return parts


# ---- the handler ------------------------------------------------------------------------------------------

def extract_pdf(path: str, ocr: bool = True) -> tuple[str, str, dict]:
    """(text, method, stats). ocr=False reads text layers only and counts the scanned pages in stats["ocr_deferred"]."""
    p = run(["pdftotext", "-layout", path, "-"])
    if p.returncode:
        raise RuntimeError("pdftotext: " + p.stderr.decode("utf-8", "replace").strip()[:200])
    pages = p.stdout.decode("utf-8", "replace").split("\f")
    if pages and not pages[-1].strip():
        pages = pages[:-1]
    pages = pages or [""]
    chars = [len(re.sub(r"\s", "", t)) for t in pages]
    short = [n for n, c in enumerate(chars, 1) if c < MIN_PAGE_CHARS]
    listing = _image_listing(path) if short else {}
    partial = [n for n in short if chars[n - 1] and listing.get(n)]     # some text and some image: measure
    areas = _page_areas(path, max(partial)) if partial else {}
    scans = [n for n in short if not chars[n - 1] or (n in partial and _is_scan(listing[n], areas.get(n)))]
    out = [t.rstrip() for t in pages]
    ocr_pages, deferred = 0, 0
    if scans and not (ocr and have("tesseract")):
        deferred = len(scans) if not ocr else 0
    elif scans:
        with tempfile.TemporaryDirectory(prefix="drive2disk-") as tmp:
            for n in scans:
                rows = listing.get(n, [])
                img = _page_image(path, n, rows, tmp)
                o = ocr_image(img, tmp) if img else ""
                if o:
                    ocr_pages += 1
                    out[n - 1] = (out[n - 1] + "\n\n" + o) if out[n - 1].strip() else o
    text = "\n\f\n".join(out).strip()
    method = "ocr" if ocr_pages == len(pages) else "mixed" if ocr_pages else "text_layer" if text else "none"
    stats = {"pages": len(pages), "ocr_pages": ocr_pages}
    if deferred:
        stats["ocr_deferred"] = deferred
    return text, method, stats


SPEC = HandlerSpec(name="pdf", version=2, accepts=Accepts(ext=(".pdf",), mime=("application/pdf",), sniff=lambda head, path: head[:5] == b"%PDF-"),
                   cost="process", needs=("pdftotext",), uses=("_ocr",), captures=("text_layer", "ocr_of_scanned_pages", "image_alt_text"))


def extract(src: Input, ctx: Ctx) -> Result:
    ocr = "ocr" in ctx.allow
    text, method, stats = extract_pdf(src.path, ocr=ocr)
    parts = [Part("body", text=text)] + _alt_parts(src.path, text)
    if len(parts) > 1 and method == "none":
        method = "text_layer"
    return Result(parts, method, stats=stats, deferred="ocr" if stats.get("ocr_deferred") else None)
