#!/usr/bin/env python3
"""Writes input.pdf here: a synthetic tagged PDF (stdlib only) whose structure tree sits in a Flate-compressed
object stream with an xref stream, as Word and Acrobat write them. It carries a Figure with UTF-16 /Alt, a
Formula with /ActualText (a literal string with escapes) drawn as an image, and body text in Helvetica."""
import struct
import zlib
from pathlib import Path


def utf16(s: str) -> bytes:
    return b"<FEFF" + s.encode("utf-16-be").hex().upper().encode() + b">"


content = b"""/P <</MCID 0>> BDC BT /F1 12 Tf 72 720 Td (OBJSTM-BODY-MARK invoice INV-OBJ-0002 total 1,234.56) Tj ET EMC
/Figure <</MCID 1>> BDC q 200 0 0 150 72 500 cm /Im1 Do Q EMC
/Formula <</MCID 2>> BDC q 100 0 0 30 72 440 cm /Im1 Do Q EMC
"""
img = bytes((x * 32 + y * 8) & 0xFF for y in range(8) for x in range(8))
objs = {   # non-stream objects, all placed in the object stream (14)
    1: b"<</Type /Catalog /Pages 2 0 R /StructTreeRoot 6 0 R /MarkInfo <</Marked true>>>>",
    2: b"<</Type /Pages /Kids [3 0 R] /Count 1>>",
    3: b"<</Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /StructParents 0"
       b" /Resources <</Font <</F1 5 0 R>> /XObject <</Im1 10 0 R>>>>>>",
    5: b"<</Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding>>",
    6: b"<</Type /StructTreeRoot /K 7 0 R /ParentTree 9 0 R /ParentTreeNextKey 1>>",
    7: b"<</Type /StructElem /S /Document /P 6 0 R /K [8 0 R 11 0 R 12 0 R]>>",
    8: b"<</Type /StructElem /S /P /P 7 0 R /Pg 3 0 R /K 0>>",
    9: b"<</Nums [0 13 0 R]>>",
    11: b"<</Type /StructElem /S /Figure /P 7 0 R /Pg 3 0 R /K 1 /Alt " + utf16("Photo of a café receipt OBJSTM-ALT-MARK") + b">>",
    12: b"<</Type /StructElem /S /Formula /P 7 0 R /Pg 3 0 R /K 2 /ActualText (FORMULA-ACTUAL-MARK f\\(x\\) \\050total\\051)>>",
    13: b"[8 0 R 11 0 R 12 0 R]",
}
order = sorted(objs)
body, head = b"", []
for n in order:
    head.append(b"%d %d" % (n, len(body)))
    body += objs[n] + b"\n"
hdr = b" ".join(head) + b"\n"
objstm = zlib.compress(hdr + body)
streams = {
    4: (b"<</Length %d /Filter /FlateDecode>>", zlib.compress(content)),
    10: (b"<</Type /XObject /Subtype /Image /Width 8 /Height 8 /ColorSpace /DeviceGray /BitsPerComponent 8"
         b" /Length %d /Filter /FlateDecode>>", zlib.compress(img)),
    14: (b"<</Type /ObjStm /N %d /First %d /Length %%d /Filter /FlateDecode>>" % (len(order), len(hdr)), objstm),
}
out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
offs = {}
for n, (d, data) in streams.items():
    offs[n] = len(out)
    out += b"%d 0 obj\n" % n + d % len(data) + b"\nstream\n" + data + b"\nendstream\nendobj\n"
size = 16
offs[15] = len(out)
rows = b""
for n in range(size):
    if n == 0:
        rows += struct.pack(">BIH", 0, 0, 65535)
    elif n in offs:
        rows += struct.pack(">BIH", 1, offs[n], 0)
    else:
        rows += struct.pack(">BIH", 2, 14, order.index(n))
out += (b"15 0 obj\n<</Type /XRef /Size %d /W [1 4 2] /Root 1 0 R /Length %d>>\nstream\n" % (size, len(rows))
        + rows + b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % offs[15])
Path(__file__).with_name("input.pdf").write_bytes(bytes(out))
