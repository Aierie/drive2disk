"""IFC building models (.ifc: ISO 10303-21 "STEP" text, IFC2x3 and IFC4), read with the standard library.

An IFC file is a text list of numbered entities: `#30=IFCBUILDINGSTOREY('2O2Fr$t4X7Zf8NOew3FLOH',#2,'Level 1',...);`.
Raw, it is mostly GUIDs, references and coordinates, so the plain-text fallback indexed it as noise. This handler
keeps what a person would search for:

- a header part: schema, file name, author, organisation, authoring application and description
  (FILE_DESCRIPTION, FILE_NAME, FILE_SCHEMA);
- one line per named object: every entity whose arguments start like IfcRoot's (GlobalId, OwnerHistory, Name,
  Description), as "Door: D-01 - Fire door, 60 min", in file order, with ObjectType or LongName when present
  (projects, sites, buildings, storeys, spaces, walls, doors, windows, furniture, systems, zones, ...);
- the properties attached to each object through IfcRelDefinesByProperties, as
  "Door D-01 / Pset_DoorCommon / FireRating: EI60" (IfcPropertySingleValue, IfcPropertyEnumeratedValue,
  IfcQuantityLength/Area/Volume/Count/Weight).

Strings are decoded from STEP's escapes (\\X2\\..\\X0\\ UTF-16, \\X\\hh, \\S\\c, '' for a quote). Geometry, placements,
relationships other than property assignment, and unnamed entities are not read (loss geometry_not_read: nothing in
them is text a person types). Files that are not STEP text (ifcXML, ifcZIP) are not claimed.
"""
from __future__ import annotations

import re

from core.types import Accepts, Ctx, HandlerSpec, Input, Part, Result
from handlers import _text

MAX_BYTES = 200_000_000

SPEC = HandlerSpec(
    name="ifc", version=1, uses=("_text",),
    accepts=Accepts(ext=(".ifc",), mime=("application/x-step", "model/ifc", "application/ifc"),
                    sniff=lambda head, path: head.lstrip(b"\xef\xbb\xbf").startswith(b"ISO-10303-21;") and b"IFC" in head.upper()),
    captures=("header", "objects", "properties", "escapes"),
    losses={"geometry_not_read": "geometry, placements and unnamed entities are not read (no typed text in them)"})

_ENT = re.compile(r"#(\d+)\s*=\s*([A-Za-z0-9_]+)\s*\(", re.S)
_HDR = re.compile(r"\b(FILE_DESCRIPTION|FILE_NAME|FILE_SCHEMA)\s*\(", re.S)

# Display names for common entity types; others are shown as their IFC name without the prefix.
_NICE = {"IFCPROJECT": "Project", "IFCSITE": "Site", "IFCBUILDING": "Building", "IFCBUILDINGSTOREY": "Storey",
         "IFCSPACE": "Space", "IFCZONE": "Zone", "IFCWALL": "Wall", "IFCWALLSTANDARDCASE": "Wall", "IFCDOOR": "Door",
         "IFCWINDOW": "Window", "IFCSLAB": "Slab", "IFCROOF": "Roof", "IFCSTAIR": "Stair", "IFCCOLUMN": "Column",
         "IFCBEAM": "Beam", "IFCFURNISHINGELEMENT": "Furniture", "IFCFURNITURE": "Furniture", "IFCCOVERING": "Covering",
         "IFCRAILING": "Railing", "IFCCURTAINWALL": "Curtain wall", "IFCPLATE": "Plate", "IFCMEMBER": "Member",
         "IFCFLOWTERMINAL": "Flow terminal", "IFCSYSTEM": "System", "IFCDISTRIBUTIONSYSTEM": "System",
         "IFCBUILDINGELEMENTPROXY": "Element", "IFCOPENINGELEMENT": "Opening", "IFCGROUP": "Group",
         "IFCANNOTATION": "Annotation", "IFCGRID": "Grid", "IFCTASK": "Task", "IFCACTOR": "Actor"}
# IfcRoot subtypes that are not things a person names (relationships, types, property containers, history).
_SKIP_PREFIX = ("IFCREL", "IFCPROPERTYSET", "IFCELEMENTQUANTITY", "IFCOWNERHISTORY")
_PROPS = ("IFCPROPERTYSINGLEVALUE", "IFCPROPERTYENUMERATEDVALUE", "IFCQUANTITYLENGTH", "IFCQUANTITYAREA",
          "IFCQUANTITYVOLUME", "IFCQUANTITYCOUNT", "IFCQUANTITYWEIGHT", "IFCQUANTITYTIME")
_GUID = re.compile(r"^[0-9A-Za-z_$]{22}$")


class _Ref(int):
    pass


class _Typed:
    def __init__(self, name: str, args: list):
        self.name, self.args = name, args


def _unescape(s: str) -> str:
    out, i = [], 0
    while i < len(s):
        if s.startswith("\\X2\\", i):
            j = s.find("\\X0\\", i + 4)
            if j < 0:
                break
            h = s[i + 4:j]
            try:
                out.append(bytes.fromhex(h).decode("utf-16-be", "replace"))
            except ValueError:
                out.append(h)
            i = j + 4
        elif s.startswith("\\X4\\", i):
            j = s.find("\\X0\\", i + 4)
            if j < 0:
                break
            h = s[i + 4:j]
            try:
                out.append(bytes.fromhex(h).decode("utf-32-be", "replace"))
            except ValueError:
                out.append(h)
            i = j + 4
        elif s.startswith("\\X\\", i) and i + 5 <= len(s):
            try:
                out.append(bytes.fromhex(s[i + 3:i + 5]).decode("latin-1"))
            except ValueError:
                out.append(s[i:i + 5])
            i += 5
        elif s.startswith("\\S\\", i) and i + 4 <= len(s):
            out.append(chr(ord(s[i + 3]) + 128))
            i += 4
        elif s.startswith("\\P", i) and i + 4 <= len(s) and s[i + 3] == "\\":
            i += 4                                    # code page switch (\PA\): ignored, the text is already decoded
        elif s.startswith("\\\\", i):
            out.append("\\")
            i += 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def _parse_args(t: str, i: int) -> tuple[list, int]:
    """Parse a parenthesised STEP argument list starting just after '('. Returns (values, index after ')')."""
    vals: list = []
    n = len(t)
    while i < n:
        c = t[i]
        if c in " \t\r\n,":
            i += 1
        elif c == ")":
            return vals, i + 1
        elif c == "'":
            j, buf = i + 1, []
            while j < n:
                if t[j] == "'":
                    if j + 1 < n and t[j + 1] == "'":
                        buf.append("'")
                        j += 2
                        continue
                    break
                buf.append(t[j])
                j += 1
            vals.append(_unescape("".join(buf)))
            i = j + 1
        elif c == "(":
            sub, i = _parse_args(t, i + 1)
            vals.append(sub)
        elif c == "#":
            j = i + 1
            while j < n and t[j].isdigit():
                j += 1
            vals.append(_Ref(int(t[i + 1:j] or 0)))
            i = j
        elif c == ".":
            j = t.find(".", i + 1)
            j = n - 1 if j < 0 else j
            vals.append(("enum", t[i + 1:j]))
            i = j + 1
        elif c in "$*":
            vals.append(None)
            i += 1
        elif c.isalpha():
            j = i
            while j < n and (t[j].isalnum() or t[j] == "_"):
                j += 1
            name = t[i:j].upper()
            while j < n and t[j] in " \t\r\n":
                j += 1
            if j < n and t[j] == "(":
                sub, i = _parse_args(t, j + 1)
                vals.append(_Typed(name, sub))
            else:
                vals.append(("enum", name))
                i = j
        else:
            j = i
            while j < n and t[j] not in ",)":
                j += 1
            vals.append(t[i:j].strip())
            i = j
    return vals, i


def _s(v) -> str:
    return v if isinstance(v, str) else ""


def _value(v) -> str:
    if isinstance(v, _Typed):
        return " ".join(_value(a) for a in v.args if a is not None)
    if isinstance(v, list):
        return ", ".join(x for x in (_value(a) for a in v) if x)
    if isinstance(v, tuple):
        return {"T": "true", "F": "false", "U": "unknown"}.get(v[1], v[1])
    if isinstance(v, _Ref) or v is None:
        return ""
    return str(v)


def _clean(s: str) -> str:
    return " ".join(s.split())


def _data(text: str) -> tuple[str, str]:
    up = text.upper()
    h0, d0 = up.find("HEADER;"), up.find("DATA;")
    header = text[h0:d0] if h0 >= 0 and d0 > h0 else ""
    return header, text[d0 + 5:] if d0 >= 0 else ""


def _entities(data: str):
    """Yield (id, TYPE, args) in file order; tolerant of malformed statements (skipped)."""
    for m in _ENT.finditer(data):
        try:
            args, _ = _parse_args(data, m.end())
        except (IndexError, ValueError):
            continue
        yield int(m.group(1)), m.group(2).upper(), args


def extract(src: Input, ctx: Ctx) -> Result:
    data = open(src.path, "rb").read(MAX_BYTES)
    text, enc = _text.decode(data)
    header_txt, body = _data(text)
    lines_h: list[str] = []
    for m in _HDR.finditer(header_txt):
        args, _ = _parse_args(header_txt, m.end())
        kind = m.group(1)
        if kind == "FILE_SCHEMA":
            lines_h.append("Schema: " + _value(args))
        elif kind == "FILE_NAME":
            labels = ("File name", "Saved", "Author", "Organisation", "Preprocessor", "Application", "Authorisation")
            for lab, v in zip(labels, args):
                s = _clean(_value(v))
                if s and lab != "Saved":
                    lines_h.append(f"{lab}: {s}")
                elif s:
                    lines_h.append(f"Saved: {s}")
        elif kind == "FILE_DESCRIPTION":
            s = _clean(_value(args[0] if args else ""))
            if s:
                lines_h.append("Description: " + s)

    ents = {}
    order = []
    for eid, typ, args in _entities(body):
        ents[eid] = (typ, args)
        order.append(eid)

    objects: list[str] = []
    label: dict[int, str] = {}
    for eid in order:
        typ, args = ents[eid]
        if typ.startswith(_SKIP_PREFIX) or typ in _PROPS:
            continue
        if len(args) < 3 or not (isinstance(args[0], str) and _GUID.match(args[0])):
            continue
        name, desc = _clean(_s(args[2])), _clean(_s(args[3]) if len(args) > 3 else "")
        extra = ""
        if len(args) > 4 and isinstance(args[4], str):
            extra = _clean(args[4])                    # ObjectType (objects)
        if typ in ("IFCSITE", "IFCBUILDING", "IFCBUILDINGSTOREY", "IFCSPACE", "IFCPROJECT") and len(args) > 7:
            ln = args[7] if typ != "IFCPROJECT" else args[5]
            if isinstance(ln, str):
                extra = _clean(ln)                     # LongName (spatial elements; IfcProject: LongName is arg 5)
        if not (name or desc or extra):
            continue
        nice = _NICE.get(typ) or (typ[3:].capitalize() if typ.startswith("IFC") else typ)
        shown = " - ".join(x for x in (name, extra if extra and extra != name else "", desc) if x)
        objects.append(f"{nice}: {shown}")
        label[eid] = f"{nice} {name or extra or desc}"

    props: list[str] = []
    for eid in order:
        typ, args = ents[eid]
        if typ != "IFCRELDEFINESBYPROPERTIES" or len(args) < 6:
            continue
        targets = args[4] if isinstance(args[4], list) else [args[4]]
        pset = ents.get(int(args[5])) if isinstance(args[5], _Ref) else None
        if not pset or len(pset[1]) < 5:
            continue
        pname = _clean(_s(pset[1][2]))
        mi = 5 if pset[0] == "IFCELEMENTQUANTITY" else 4          # IfcElementQuantity has MethodOfMeasurement first
        members = pset[1][mi] if len(pset[1]) > mi and isinstance(pset[1][mi], list) else []
        values = []
        for r in members:
            p = ents.get(int(r)) if isinstance(r, _Ref) else None
            if not p or p[0] not in _PROPS or not p[1]:
                continue
            pn = _clean(_s(p[1][0]))
            if p[0] == "IFCPROPERTYSINGLEVALUE":
                pv = _value(p[1][2]) if len(p[1]) > 2 else ""
            elif p[0] == "IFCPROPERTYENUMERATEDVALUE":
                pv = _value(p[1][2]) if len(p[1]) > 2 else ""
            else:
                pv = _value(p[1][3]) if len(p[1]) > 3 else ""
            pv = _clean(pv)
            if pn and pv:
                values.append((pn, pv))
        for t in targets:
            who = label.get(int(t)) if isinstance(t, _Ref) else None
            if not who:
                continue
            for pn, pv in values:
                props.append(f"{who} / {pname} / {pn}: {pv}" if pname else f"{who} / {pn}: {pv}")

    parts = [Part("header", label="IFC file", text="\n".join(lines_h))] if lines_h else []
    parts.append(Part("body", label="Objects", text="\n".join(objects)))
    if props:
        parts.append(Part("body", label="Properties", text="\n".join(props)))
    return Result(parts, "plain", losses=["geometry_not_read"], stats=_text.stats(enc))
