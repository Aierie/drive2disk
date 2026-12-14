"""Compound File Binary (MS-CFB, "OLE2"): the container of Outlook .msg files (and old .doc/.xls/.ppt).

A minimal reader with the standard library: header, DIFAT, FAT, mini FAT, directory tree, and streams read from
regular or mini sectors. Version 3 (512-byte sectors) and 4 (4096). Bounded: chains that loop or point outside the
file raise ValueError rather than spin.
"""
from __future__ import annotations

import struct

VERSION = 1
MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
FREESECT, ENDOFCHAIN = 0xFFFFFFFF, 0xFFFFFFFE
NOSTREAM = 0xFFFFFFFF


class Entry:
    __slots__ = ("sid", "name", "type", "left", "right", "child", "start", "size", "children")

    def __init__(self, sid, name, typ, left, right, child, start, size):
        self.sid, self.name, self.type = sid, name, typ
        self.left, self.right, self.child, self.start, self.size = left, right, child, start, size
        self.children: dict[str, "Entry"] = {}


class CFB:
    def __init__(self, data: bytes):
        if data[:8] != MAGIC or len(data) < 512:
            raise ValueError("not a compound file")
        self.data = data
        (major,) = struct.unpack_from("<H", data, 0x1A)
        self.ss = 1 << struct.unpack_from("<H", data, 0x1E)[0]
        self.mss = 1 << struct.unpack_from("<H", data, 0x20)[0]
        if self.ss not in (512, 4096) or self.mss != 64:
            raise ValueError("unsupported sector size")
        n_fat, first_dir = struct.unpack_from("<II", data, 0x2C)
        self.cutoff, first_mf, n_mf, first_difat, n_difat = struct.unpack_from("<IIIII", data, 0x38)
        difat = list(struct.unpack_from("<109I", data, 0x4C))
        s, seen = first_difat, set()
        per = self.ss // 4 - 1
        while s not in (ENDOFCHAIN, FREESECT) and len(seen) < n_difat + 1:
            if s in seen:
                raise ValueError("DIFAT loop")
            seen.add(s)
            vals = struct.unpack_from(f"<{per + 1}I", self._sector(s))
            difat += vals[:per]
            s = vals[per]
        fat_sids = [x for x in difat if x not in (FREESECT, ENDOFCHAIN)][:n_fat]
        self.fat = []
        for fs in fat_sids:
            self.fat += struct.unpack_from(f"<{self.ss // 4}I", self._sector(fs))
        mf = self._chain_bytes(first_mf) if n_mf and first_mf != ENDOFCHAIN else b""
        self.minifat = list(struct.unpack_from(f"<{len(mf) // 4}I", mf)) if mf else []
        dirdata = self._chain_bytes(first_dir)
        self.entries: list[Entry] = []
        for i in range(len(dirdata) // 128):
            e = dirdata[i * 128:(i + 1) * 128]
            nlen = struct.unpack_from("<H", e, 0x40)[0]
            name = e[:max(0, min(nlen, 64) - 2)].decode("utf-16-le", "replace")
            typ = e[0x42]
            left, right, child = struct.unpack_from("<III", e, 0x44)
            start, size = struct.unpack_from("<IQ", e, 0x74)
            if self.ss == 512:
                size &= 0xFFFFFFFF
            self.entries.append(Entry(i, name, typ, left, right, child, start, size))
        if not self.entries or self.entries[0].type != 5:
            raise ValueError("no root entry")
        root = self.entries[0]
        self.ministream = self._chain_bytes(root.start, root.size) if root.size else b""
        self._link(root, set())
        self.root = root

    def _sector(self, sid: int) -> bytes:
        off = (sid + 1) * self.ss
        if sid >= 0xFFFFFFFA or off + self.ss > len(self.data) + self.ss:   # last sector may be short in some writers
            raise ValueError("sector outside the file")
        return self.data[off:off + self.ss].ljust(self.ss, b"\0")

    def _chain_bytes(self, start: int, size: int | None = None) -> bytes:
        out, s, n = [], start, 0
        limit = len(self.fat) + 1
        while s not in (ENDOFCHAIN, FREESECT):
            if n > limit or s >= len(self.fat) and self.fat:
                raise ValueError("bad FAT chain")
            out.append(self._sector(s))
            s = self.fat[s] if s < len(self.fat) else ENDOFCHAIN
            n += 1
        b = b"".join(out)
        return b[:size] if size is not None else b

    def _mini_bytes(self, start: int, size: int) -> bytes:
        out, s, n = [], start, 0
        while s not in (ENDOFCHAIN, FREESECT) and n <= len(self.minifat):
            off = s * self.mss
            out.append(self.ministream[off:off + self.mss])
            s = self.minifat[s] if s < len(self.minifat) else ENDOFCHAIN
            n += 1
        return b"".join(out)[:size]

    def _link(self, storage: Entry, seen: set) -> None:
        stack = [storage.child]
        while stack:
            sid = stack.pop()
            if sid == NOSTREAM or sid >= len(self.entries) or sid in seen:
                continue
            seen.add(sid)
            e = self.entries[sid]
            storage.children[e.name] = e
            stack += [e.left, e.right]
            if e.type == 1:
                self._link(e, seen)

    def read(self, e: Entry) -> bytes:
        if e.type != 2:
            return b""
        if e.size < self.cutoff:
            return self._mini_bytes(e.start, e.size)
        return self._chain_bytes(e.start, e.size)
