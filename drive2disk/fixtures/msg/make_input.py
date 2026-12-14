#!/usr/bin/env python3
"""Write the synthetic Outlook .msg fixtures in this folder (no Outlook needed): a compound file (MS-CFB v3, 512-byte
sectors, mini stream for streams under 4,096 bytes) holding MS-OXMSG property streams. Everything in them is made
up. Checked when written with two independent readers, olefile and extract-msg (results/filetypes.md).
Usage: python3 make_input.py   (rewrites */input.msg)
"""
from __future__ import annotations

import datetime as dt
import os
import struct

HERE = os.path.dirname(os.path.abspath(__file__))
END, FREE, FATSECT = 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFD
SS, MSS, CUTOFF = 512, 64, 4096


# ---------------------------------------------------------------- compound file writer

def _sort_key(name: str):
    return (len(name), name.upper())


def write_cfb(tree: dict) -> bytes:
    """tree: {name: bytes (stream) | dict (storage)} -> compound file bytes."""
    entries = []                                        # [name, type, left, right, child, data]

    def add(name, node):
        idx = len(entries)
        entries.append([name, 1 if isinstance(node, dict) else 2, FREE, FREE, FREE, node])
        return idx

    root = add("Root Entry", tree)
    entries[root][1] = 5
    queue = [root]
    while queue:
        sid = queue.pop(0)
        node = entries[sid][5]
        kids = sorted(node.items(), key=lambda kv: _sort_key(kv[0]))
        ids = [add(k, v) for k, v in kids]
        queue += [i for i, (k, v) in zip(ids, kids) if isinstance(v, dict)]

        def bst(lo, hi):
            if lo >= hi:
                return FREE
            mid = (lo + hi) // 2
            entries[ids[mid]][2] = bst(lo, mid)
            entries[ids[mid]][3] = bst(mid + 1, hi)
            return ids[mid]
        entries[sid][4] = bst(0, len(ids))

    mini, minifat, big = bytearray(), [], []          # big: [(sid, bytes)]
    starts = {}
    for sid, e in enumerate(entries):
        if e[1] != 2:
            continue
        data = e[5]
        if not data:
            starts[sid] = END
        elif len(data) < CUTOFF:
            first = len(mini) // MSS
            n = -(-len(data) // MSS)
            minifat += [first + i + 1 for i in range(n - 1)] + [END]
            mini += data + b"\0" * (n * MSS - len(data))
            starts[sid] = first
        else:
            big.append((sid, data))
    n_dir = -(-len(entries) * 128 // SS)
    n_mf = -(-len(minifat) * 4 // SS) if minifat else 0
    n_ms = -(-len(mini) // SS)
    n_big = [-(-len(d) // SS) for _, d in big]
    n_fat = 1
    while n_fat * (SS // 4) < n_fat + n_dir + n_mf + n_ms + sum(n_big):
        n_fat += 1
    fat = [FATSECT] * n_fat
    def chain(n):
        first = len(fat)
        fat.extend(first + i + 1 for i in range(n - 1))
        fat.append(END)
        return first
    dir_start = chain(n_dir)
    mf_start = chain(n_mf) if n_mf else END
    ms_start = chain(n_ms) if n_ms else END
    for (sid, d), n in zip(big, n_big):
        starts[sid] = chain(n)
    fat += [FREE] * (n_fat * (SS // 4) - len(fat))

    def dirent(sid, e):
        name, typ, left, right, child, data = e
        nb = name.encode("utf-16-le") + b"\0\0"
        if typ == 5:
            start, size = (ms_start, len(mini)) if mini else (END, 0)
        elif typ == 2:
            start, size = starts[sid], len(data)
        else:
            start, size = 0, 0
        return (nb.ljust(64, b"\0") + struct.pack("<HBB", len(nb), typ, 1) + struct.pack("<III", left, right, child)
                + b"\0" * 16 + struct.pack("<I", 0) + b"\0" * 16 + struct.pack("<IQ", start, size))

    dirbytes = b"".join(dirent(i, e) for i, e in enumerate(entries)).ljust(n_dir * SS, b"\0")
    header = (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 16 + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + b"\0" * 6
              + struct.pack("<IIIIIIIII", 0, n_fat, dir_start, 0, CUTOFF, mf_start, n_mf, END, 0)
              + struct.pack("<109I", *(list(range(n_fat)) + [FREE] * (109 - n_fat))))
    body = struct.pack(f"<{len(fat)}I", *fat) + dirbytes
    if n_mf:
        body += struct.pack(f"<{len(minifat)}I", *minifat).ljust(n_mf * SS, b"\xff")
    body += bytes(mini).ljust(n_ms * SS, b"\0")
    for _, d in big:
        body += d.ljust(-(-len(d) // SS) * SS, b"\0")
    return header + body


# ---------------------------------------------------------------- MSG properties

def u(s: str) -> bytes:
    return s.encode("utf-16-le")


def filetime(t: dt.datetime) -> int:
    return int((t - dt.datetime(1601, 1, 1, tzinfo=dt.timezone.utc)).total_seconds() * 10_000_000)


def props(header: bytes, fixed: list[tuple[int, int, bytes]]) -> bytes:
    """fixed: (prop id, type, 8-byte value)."""
    return header + b"".join(struct.pack("<II", (pid << 16) | typ, 6) + val.ljust(8, b"\0") for pid, typ, val in fixed)


def message(subject, sender_name, sender_smtp, recips, body=None, sent=None, attachments=(), ansi=None,
            html=None, rtf=None, top=True):
    """recips: [(name, smtp, type 1=to 2=cc)]; attachments: [(name, mime, bytes) | (name, dict message)]."""
    st: dict = {}
    def s(pid, text):
        if ansi:
            st[f"__substg1.0_{pid:04X}001E"] = text.encode(ansi)
        else:
            st[f"__substg1.0_{pid:04X}001F"] = u(text)
    s(0x001A, "IPM.Note")
    s(0x0037, subject)
    s(0x0C1A, sender_name)
    s(0x5D01, sender_smtp)
    s(0x0E04, "; ".join(n for n, _, t in recips if t == 1))
    s(0x0E03, "; ".join(n for n, _, t in recips if t == 2))
    if body is not None:
        s(0x1000, body)
    if html is not None:
        st["__substg1.0_10130102"] = html.encode("utf-8")
    if rtf is not None:
        st["__substg1.0_10090102"] = rtf
    fixed = []
    if sent:
        fixed += [(0x0039, 0x0040, struct.pack("<Q", filetime(sent))), (0x0E06, 0x0040, struct.pack("<Q", filetime(sent)))]
    if ansi:
        fixed.append((0x3FFD, 0x0003, struct.pack("<i", int(ansi.replace("cp", "")))))
    for i, (name, smtp, typ) in enumerate(recips):
        r = {}
        if ansi:
            r["__substg1.0_3001001E"] = name.encode(ansi); r["__substg1.0_39FE001E"] = smtp.encode(ansi)
        else:
            r["__substg1.0_3001001F"] = u(name); r["__substg1.0_39FE001F"] = u(smtp)
        r["__properties_version1.0"] = props(b"\0" * 8, [(0x0C15, 0x0003, struct.pack("<i", typ))])
        st[f"__recip_version1.0_#{i:08X}"] = r
    for i, att in enumerate(attachments):
        a = {"__substg1.0_3707001F": u(att[0])}
        if isinstance(att[1], dict):
            a["__substg1.0_3701000D"] = att[1]
            a["__properties_version1.0"] = props(b"\0" * 8, [(0x3705, 0x0003, struct.pack("<i", 5))])
        else:
            a["__substg1.0_370E001F"] = u(att[1])
            a["__substg1.0_37010102"] = att[2]
            a["__properties_version1.0"] = props(b"\0" * 8, [(0x3705, 0x0003, struct.pack("<i", 1)),
                                                              (0x0E20, 0x0003, struct.pack("<i", len(att[2])))])
        st[f"__attach_version1.0_#{i:08X}"] = a
    nr, na = len(recips), len(attachments)
    head = struct.pack("<QIIII", 0, nr, na, nr, na) + b"\0" * 8 if top else struct.pack("<QIIII", 0, nr, na, nr, na)
    st["__properties_version1.0"] = props(head, fixed)
    if top:
        st["__nameid_version1.0"] = {"__substg1.0_00020102": b"", "__substg1.0_00030102": b"", "__substg1.0_00040102": b""}
    return st


def main():
    t = dt.datetime(2026, 3, 9, 14, 30, tzinfo=dt.timezone.utc)
    inner = message("Re: slab S3 crack", "Tomás Ortega", "tomas@ortega-structures.example",
                    [("Noor Haddad", "noor@haddad-etudes.example", 1)],
                    body="The crack is within tolerance; monitor monthly. EMBEDDED-REPLY-311", sent=t, top=False)
    big_pdf = b"%PDF-1.4\n% PDF-ATTACHMENT-NOT-READ\n" + b"0" * 5000
    m = message("Riverside Library - variation 14 (fire doors)", "Noor Haddad", "noor@haddad-etudes.example",
                [("Maya Lindqvist", "maya@harbour-trust.example", 1), ("Tomás Ortega", "tomas@ortega-structures.example", 1),
                 ("Records", "records@haddad-etudes.example", 2)],
                body="Maya,\r\n\r\nVariation 14 changes doors D-01 to D-06 to EI60. Cost +£4,320 excluding VAT.\r\n"
                     "Please confirm by 13 March.\r\n\r\nNoor",
                sent=t,
                attachments=[("door-schedule.csv", "text/csv", "door,rating\nD-01,EI60\nD-02,EI60\n".encode()),
                             ("variation-14.pdf", "application/pdf", big_pdf),
                             ("Re: slab S3 crack", inner)])
    os.makedirs(os.path.join(HERE, "variation-unicode"), exist_ok=True)
    open(os.path.join(HERE, "variation-unicode", "input.msg"), "wb").write(write_cfb(m))
    old = message("Quayside drainage – site meeting notes", "Jürgen Weiß", "jw@quayside-civils.example",
                  [("Noor Haddad", "noor@haddad-etudes.example", 1)], body=None, sent=dt.datetime(2025, 11, 20, 9, 5, tzinfo=dt.timezone.utc),
                  ansi="cp1252", html="<html><body><p>Drainage check after the <b>November flooding</b>: gully G4 blocked.</p></body></html>")
    os.makedirs(os.path.join(HERE, "html-ansi"), exist_ok=True)
    open(os.path.join(HERE, "html-ansi", "input.msg"), "wb").write(write_cfb(old))
    rtf = message("Old client letter", "Records", "records@haddad-etudes.example", [("Noor Haddad", "noor@haddad-etudes.example", 1)],
                  body=None, sent=dt.datetime(2019, 5, 2, 8, 0, tzinfo=dt.timezone.utc),
                  rtf=b"\x2d\x00\x00\x00\x2b\x00\x00\x00LZFu" + b"RTF-ONLY-BODY " * 4)
    os.makedirs(os.path.join(HERE, "rtf-only"), exist_ok=True)
    open(os.path.join(HERE, "rtf-only", "input.msg"), "wb").write(write_cfb(rtf))


if __name__ == "__main__":
    main()
