#!/usr/bin/env python3
"""Writes input.pdf here (stdlib only, synthetic): four letter pages that exercise the scan decision.
  1  born-digital text                                   -> text layer
  2  a full-page scan (fixtures/image/scanned-invoice/input.jpg, embedded as is) with a short scanner stamp
     in its text layer                                   -> OCR, the stamp kept
  3  born-digital, one short line beside a small logo image (under half the page) -> text layer, no OCR
  4  blank                                               -> nothing (renders blank: no OCR)"""
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
jpg = (HERE.parent.parent / "image" / "scanned-invoice" / "input.jpg").read_bytes()
W, H = 885, 636                       # the jpg's pixel size
logo = bytes((x * 16) & 0xFF for y in range(16) for x in range(16))


def text(x, y, s, size=12):
    return b"BT /F1 %d Tf %d %d Td (%s) Tj ET\n" % (size, x, y, s)


pages = [
    (text(72, 720, b"MIXED-TEXT-MARK statement ST-MIX-0003 balance 4,321.00") + text(72, 700, b"Page one is born digital."), None),
    (b"q 612 0 0 440 0 352 cm /Im1 Do Q\n" + text(500, 20, b"SCAN-STAMP-7", 6), "Im1"),
    (b"q 60 0 0 60 72 680 cm /Im2 Do Q\n" + text(150, 700, b"END-MARK"), "Im2"),
    (b"", None),
]
objs = {}
objs[1] = b"<</Type /Catalog /Pages 2 0 R>>"
objs[3] = b"<</Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding>>"
objs[4] = (b"<</Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray /BitsPerComponent 8"
           b" /Filter /DCTDecode /Length %d>>\nstream\n" % (W, H, len(jpg)) + jpg + b"\nendstream")
z = zlib.compress(logo)
objs[5] = (b"<</Type /XObject /Subtype /Image /Width 16 /Height 16 /ColorSpace /DeviceGray /BitsPerComponent 8"
           b" /Filter /FlateDecode /Length %d>>\nstream\n" % len(z) + z + b"\nendstream")
kids = []
for i, (content, im) in enumerate(pages):
    pn, cn = 10 + 2 * i, 11 + 2 * i
    kids.append(b"%d 0 R" % pn)
    xo = b" /XObject <</Im1 4 0 R /Im2 5 0 R>>" if im else b""
    objs[pn] = b"<</Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R /Resources <</Font <</F1 3 0 R>>%s>>>>" % (cn, xo)
    objs[cn] = b"<</Length %d>>\nstream\n" % len(content) + content + b"\nendstream"
objs[2] = b"<</Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d>>" % len(pages)
out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
offs = {}
for n in sorted(objs):
    offs[n] = len(out)
    out += b"%d 0 obj\n" % n + objs[n] + b"\nendobj\n"
size = max(objs) + 1
xref = len(out)
out += b"xref\n0 %d\n" % size + b"0000000000 65535 f \n"
for n in range(1, size):
    out += b"%010d 00000 n \n" % offs[n] if n in offs else b"0000000000 65535 f \n"
out += b"trailer\n<</Size %d /Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (size, xref)
(HERE / "input.pdf").write_bytes(bytes(out))
