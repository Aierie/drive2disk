#!/usr/bin/env python3
"""How input.heic was made (synthetic): an ImageMagick-drawn PNG with the text below, coded as one HEVC intra
frame by ffmpeg/libx265, then wrapped in a minimal HEIF container by this script (stdlib; SEI NAL units, which
carry the encoder settings, are dropped):
  magick -size 640x200 xc:white -fill black -pointsize 30 -annotate +30+70 "Receipt PHOTO-MARK 2207" \
         -annotate +30+140 "TOTAL DUE 4,321.00" rcpt.png
  ffmpeg -i rcpt.png -c:v libx265 -pix_fmt yuv420p -frames:v 1 -f hevc rcpt.hevc
  python3 make_input.py rcpt.hevc 640 200 input.heic
input.avif in ../avif-photo is the same PNG through: ffmpeg -i rcpt.png -c:v libaom-av1 -still-picture 1 -pix_fmt yuv420p -map_metadata -1 input.avif
"""
import struct, sys, re
hevc, W, H, out = open(sys.argv[1], 'rb').read(), int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
nals = [n for n in re.split(rb'\x00\x00\x00\x01|\x00\x00\x01', hevc) if n]
nals = [n.rstrip(b'\x00') for n in nals]
typ = lambda n: (n[0] >> 1) & 0x3f
ps = {32: [], 33: [], 34: []}; vcl = []
for n in nals:
    t = typ(n)
    if t in ps: ps[t].append(n)
    elif t < 32: vcl.append(n)
sps = ps[33][0].replace(b'\x00\x00\x03', b'\x00\x00')
ptl = sps[3:15]
def box(t, *p): b = b''.join(p); return struct.pack('>I', 8 + len(b)) + t + b
def full(t, v, f, *p): return box(t, struct.pack('>I', (v << 24) | f), *p)
hvcc = bytes([1]) + ptl + struct.pack('>HBBBBHB', 0xF000, 0xFC, 0xFC | 1, 0xF8, 0xF8, 0, 0x0F)
hvcc += bytes([3])
for t in (32, 33, 34):
    hvcc += bytes([0x80 | t]) + struct.pack('>H', len(ps[t])) + b''.join(struct.pack('>H', len(n)) + n for n in ps[t])
data = b''.join(struct.pack('>I', len(n)) + n for n in vcl)
ftyp = box(b'ftyp', b'heic', struct.pack('>I', 0), b'mif1heic')
def meta(off):
    return full(b'meta', 0, 0,
        full(b'hdlr', 0, 0, struct.pack('>I', 0), b'pict', b'\0' * 12, b'\0'),
        full(b'pitm', 0, 0, struct.pack('>H', 1)),
        full(b'iloc', 0, 0, bytes([0x44, 0x00]), struct.pack('>HHHHII', 1, 1, 0, 1, off, len(data))),
        full(b'iinf', 0, 0, struct.pack('>H', 1), full(b'infe', 2, 0, struct.pack('>HH', 1, 0), b'hvc1', b'\0')),
        box(b'iprp', box(b'ipco', box(b'hvcC', hvcc), full(b'ispe', 0, 0, struct.pack('>II', W, H))),
            full(b'ipma', 0, 0, struct.pack('>IHB', 1, 1, 2), bytes([0x81, 0x02]))))
m = meta(0); off = len(ftyp) + len(m) + 8
open(out, 'wb').write(ftyp + meta(off) + box(b'mdat', data))
