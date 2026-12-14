"""AutoCAD drawings in DXF (.dxf, ASCII), read with the standard library. DWG, the closed binary format, is not read.

A DXF file is pairs of lines: a group code, then a value. Raw, it is mostly coordinates, so the plain-text fallback
indexed it as numbers. This handler keeps the words on the drawing:

- title-block and other block attributes (ATTRIB, with the tag and its ATTDEF prompt):
  "DRAWING_NO (Drawing number): A-201", "REV (Revision): C" - the
  fields a person searches by (drawing number, revision, title, client, date);
- single-line and multi-line text (TEXT, MTEXT), dimension text overrides (DIMENSION), leaders' and tables' text
  (MULTILEADER, ACAD_TABLE cells), in drawing order, each line prefixed with its layer when it is not "0";
- the drawing header's title, subject, author and keywords if set ($TITLE ... in DWGPROPS / the HEADER), and the
  names of layers and blocks (one line each), which often name what is drawn ("A-DOOR", "FIRE EXIT SIGN").

MTEXT formatting is removed (\\P is a line break; fonts, heights, colours, stacking and \\U+XXXX are decoded);
%%c, %%d and %%p become the diameter, degree and plus-minus signs. Text before AutoCAD 2007 is in the code page
named by $DWGCODEPAGE (ANSI_1252 and similar); later files are UTF-8. Binary DXF (rare) is not read
(loss binary_dxf); geometry is not read (loss geometry_not_read).
"""
from __future__ import annotations

import re

from core.types import Accepts, Ctx, HandlerSpec, Input, Part, Result
from handlers import _text

MAX_BYTES = 200_000_000
BINARY_SENTINEL = b"AutoCAD Binary DXF"


def _sniff(head: bytes, path: str) -> bool:
    if head.startswith(BINARY_SENTINEL):
        return True
    h = head.lstrip(b"\xef\xbb\xbf").lstrip()
    return h.startswith(b"0") and b"SECTION" in head[:200] and (b"HEADER" in head or b"ENTITIES" in head or b"TABLES" in head)


SPEC = HandlerSpec(
    name="dxf", version=1, uses=("_text",),
    accepts=Accepts(ext=(".dxf",), mime=("image/vnd.dxf", "application/dxf", "image/x-dxf"), sniff=_sniff),
    captures=("attributes", "text", "mtext", "layers", "blocks", "codepage"),
    losses={"geometry_not_read": "coordinates and geometry are not read",
            "binary_dxf": "binary DXF files are not read"})

_CP = {"ANSI_1250": "cp1250", "ANSI_1251": "cp1251", "ANSI_1252": "cp1252", "ANSI_1253": "cp1253", "ANSI_1254": "cp1254",
       "ANSI_1255": "cp1255", "ANSI_1256": "cp1256", "ANSI_1257": "cp1257", "ANSI_1258": "cp1258", "ANSI_874": "cp874",
       "ANSI_932": "cp932", "ANSI_936": "gbk", "ANSI_949": "cp949", "ANSI_950": "cp950", "DOS437": "cp437", "DOS850": "cp850"}
_SPECIAL = {"%%c": "\u2300", "%%C": "\u2300", "%%d": "\u00b0", "%%D": "\u00b0", "%%p": "\u00b1", "%%P": "\u00b1", "%%%": "%"}
_UNI = re.compile(r"\\U\+([0-9A-Fa-f]{4})")
_TEXT_ENTITIES = ("TEXT", "MTEXT", "ATTRIB", "ATTDEF", "DIMENSION", "MULTILEADER", "MLEADER", "ACAD_TABLE", "INSERT")


def _decode(data: bytes) -> tuple[str, str]:
    m = re.search(rb"\$DWGCODEPAGE\s*\r?\n\s*3\s*\r?\n\s*([A-Za-z0-9_]+)", data[:20000])
    ver = re.search(rb"\$ACADVER\s*\r?\n\s*1\s*\r?\n\s*AC(\d{4})", data[:20000])
    if ver and int(ver.group(1)) >= 1021:              # AutoCAD 2007 and later: UTF-8
        return data.decode("utf-8", "replace").lstrip("\ufeff"), "utf-8"
    if m:
        enc = _CP.get(m.group(1).decode().upper())
        if enc:
            try:
                return data.decode(enc), enc
            except UnicodeDecodeError:
                pass
    text, enc = _text.decode(data)
    return text, enc


def _special(s: str) -> str:
    for k, v in _SPECIAL.items():
        s = s.replace(k, v)
    return _UNI.sub(lambda m: chr(int(m.group(1), 16)), s)


def _mtext(s: str) -> str:
    s = _UNI.sub(lambda m: chr(int(m.group(1), 16)), s)
    out, i, n = [], 0, len(s)
    while i < n:
        c = s[i]
        if c == "\\" and i + 1 < n:
            k = s[i + 1]
            if k in "Pp":
                out.append("\n")
                i += 2
            elif k == "~":
                out.append(" ")
                i += 2
            elif k in "\\{}":
                out.append(k)
                i += 2
            elif k in "LlOoKkNn":
                i += 2
            elif k == "S":                              # stacked fraction \S1/2; or \S1^2;
                j = s.find(";", i)
                j = n if j < 0 else j
                out.append(re.sub(r"[\^#]", "/", s[i + 2:j]))
                i = j + 1
            elif k in "fFHhCcTQWAp":                    # \fArial|b0|i0;  \H2.5x;  \C1;  \T1.2;  \Q15;  \W0.8;  \A1;  \pxi..;
                j = s.find(";", i)
                i = n if j < 0 else j + 1
            else:
                out.append(k)
                i += 2
        elif c in "{}":
            i += 1
        else:
            out.append(c)
            i += 1
    return _special("".join(out))


def _pairs(text: str):
    lines = text.splitlines()
    for i in range(0, len(lines) - 1, 2):
        code = lines[i].strip()
        try:
            yield int(code), lines[i + 1]
        except ValueError:
            continue


def extract(src: Input, ctx: Ctx) -> Result:
    data = open(src.path, "rb").read(MAX_BYTES)
    if data.startswith(BINARY_SENTINEL):
        return Result([Part("body", text="")], "none", losses=["binary_dxf"], warnings=["binary DXF; not read"])
    text, enc = _decode(data)

    section = ""
    entity = None                                       # (type, dict of code -> [values])
    header_vars: list[str] = []
    var = None
    layers: list[str] = []
    blocks: list[str] = []
    out: list[str] = []
    attdef_prompt: dict[str, str] = {}
    table = ""
    expect_section_name = False

    def flush(ent):
        if not ent:
            return
        typ, g = ent
        layer = (g.get(8) or [""])[0].strip()
        pre = f"[{layer}] " if layer and layer != "0" else ""
        if typ == "TEXT":
            s = _special((g.get(1) or [""])[0]).strip()
            if s:
                out.append(pre + s)
        elif typ == "MTEXT":
            s = _mtext("".join(g.get(3, [])) + "".join(g.get(1, []))).strip()
            if s:
                out.extend(pre + l.strip() for l in s.splitlines() if l.strip())
        elif typ == "ATTRIB":
            tag = (g.get(2) or [""])[0].strip()
            val = _special((g.get(1) or [""])[0]).strip()
            if val:
                prompt = attdef_prompt.get(tag, "")
                name = f"{tag} ({prompt})" if prompt and prompt.casefold() != tag.casefold() else tag
                out.append(f"{pre}{name}: {val}" if tag else pre + val)
        elif typ == "ATTDEF":
            tag = (g.get(2) or [""])[0].strip()
            prompt = (g.get(3) or [""])[0].strip()
            if tag and prompt:
                attdef_prompt[tag] = prompt
        elif typ == "DIMENSION":
            s = (g.get(1) or [""])[0]
            if s and s != "<>":
                out.append(pre + _mtext(s.replace("<>", "")).strip())
        elif typ in ("MULTILEADER", "MLEADER"):
            s = _mtext((g.get(304) or [""])[0]).strip()
            if s:
                out.extend(pre + l.strip() for l in s.splitlines() if l.strip())
        elif typ == "ACAD_TABLE":
            for s in g.get(1, []) + g.get(302, []):
                s = _mtext(s).strip()
                if s:
                    out.append(pre + s)

    for code, val in _pairs(text):
        v = val.strip()
        if code == 0:
            if section in ("ENTITIES", "BLOCKS"):
                flush(entity)
            entity = None
            if v == "SECTION":
                expect_section_name = True
                continue
            if v == "ENDSEC":
                section = ""
                continue
            if section in ("ENTITIES", "BLOCKS") and v in _TEXT_ENTITIES:
                entity = (v, {})
            elif section == "TABLES":
                if v == "TABLE":
                    table = "?"
                entity = (v, {})
            elif section == "BLOCKS" and v == "BLOCK":
                entity = (v, {})
            continue
        if expect_section_name and code == 2:
            section, expect_section_name = v, False
            continue
        if section == "HEADER":
            if code == 9:
                var = v
            elif var in ("$TITLE", "$SUBJECT", "$AUTHOR", "$KEYWORDS", "$COMMENTS", "$LASTSAVEDBY", "$PROJECTNAME") and v:
                lab = {"$LASTSAVEDBY": "Last saved by", "$PROJECTNAME": "Project name"}.get(var, var[1:].capitalize())
                header_vars.append(f"{lab}: {_special(val.strip())}")
            continue
        if section == "TABLES" and entity:
            typ = entity[0]
            if typ == "TABLE" and code == 2:
                table = v
            elif typ == "LAYER" and code == 2 and v and v not in ("0", "Defpoints"):
                layers.append(v)
            continue
        if section == "BLOCKS" and entity and entity[0] == "BLOCK":
            if code == 2 and v and not v.startswith(("*", "_")):       # *Model_Space, _ARCHTICK (built-in arrowheads)
                blocks.append(v)
            continue
        if entity is not None:
            entity[1].setdefault(code, []).append(val.rstrip("\r\n"))
    if section in ("ENTITIES", "BLOCKS"):
        flush(entity)

    parts = []
    if header_vars:
        parts.append(Part("header", label="Drawing properties", text="\n".join(header_vars)))
    parts.append(Part("body", label="Text on the drawing", text="\n".join(out)))
    names = [f"Layer: {l}" for l in dict.fromkeys(layers)] + [f"Block: {b}" for b in dict.fromkeys(blocks)]
    if names:
        parts.append(Part("body", label="Layers and blocks", text="\n".join(names)))
    stats = {"encoding": enc}
    return Result(parts, "plain", losses=["geometry_not_read"], stats=stats)
