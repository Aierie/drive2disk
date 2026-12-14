"""PowerPoint decks (uploads, and Google Slides exported as pptx): PresentationML (ECMA-376 / ISO 29500) to text.

Self-contained: every part is parsed with xml.etree on expat; tags are mapped to stable prefixes (p: a: c: ...)
whatever prefix the file declares, so transitional and strict OOXML read alike and attribute order never matters.

Output: one Part per slide in presentation order (presentation.xml sldIdLst through its rels, so slide10 follows
slide9), labelled "Slide N" or "Slide N (hidden)", followed by its "Notes:" part (the notes page's body
placeholder only) and its "Comments:" part (legacy and modern comments, text only, never authors). Slide text is
the shapes in document order, groups recursively; tables are tab-joined rows; charts are a title line and a
category x series table of the cached values; SmartArt is the data model's node text in tree order; pictures add
"[image: <alt text>]". Layouts and masters are not read (their placeholder prompts are not content), nor are
slide-number and date fields.
"""
from __future__ import annotations

import datetime
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile

from core.types import Accepts, Ctx, HandlerSpec, Input, Part, Result

_T = "http://schemas.openxmlformats.org/"
_NS = {
    _T + "presentationml/2006/main": "p",
    _T + "drawingml/2006/main": "a",
    _T + "package/2006/relationships": "pr",
    _T + "drawingml/2006/chart": "c",
    "http://schemas.microsoft.com/office/drawing/2014/chartex": "cx",
    _T + "drawingml/2006/diagram": "dgm",
    _T + "markup-compatibility/2006": "mc",
    _T + "officeDocument/2006/math": "m",
    "http://schemas.microsoft.com/office/powerpoint/2018/8/main": "p188",
}
_R = "{" + _T + "officeDocument/2006/relationships}"          # r:id, r:dm ... stay Clark names
# ISO 29500 strict names the same vocabularies under other URIs: rewritten before parsing
_STRICT = [(b"http://purl.oclc.org/ooxml/" + s.encode(), (_T + t).encode()) for s, t in (
    ("presentationml/main", "presentationml/2006/main"), ("drawingml/main", "drawingml/2006/main"),
    ("drawingml/chart", "drawingml/2006/chart"), ("drawingml/diagram", "drawingml/2006/diagram"),
    ("officeDocument/relationships", "officeDocument/2006/relationships"), ("officeDocument/math", "officeDocument/2006/math"))]
_QCACHE: dict[str, str] = {}


def _q(tag) -> str:
    """'{uri}local' -> 'pfx:local' for the namespaces read here, else 'other:local'."""
    v = _QCACHE.get(tag)
    if v is None:
        if isinstance(tag, str) and tag[:1] == "{":
            uri, _, local = tag[1:].partition("}")
            v = f"{_NS.get(uri, 'other')}:{local}"
        else:
            v = str(tag)
        _QCACHE[tag] = v
    return v


def _parse(data: bytes) -> ET.Element:
    if b"purl.oclc.org/ooxml/" in data:
        for strict, trans in _STRICT:
            data = data.replace(strict, trans)
    root = ET.fromstring(data)              # the C parser on expat; tags are mapped in one pass afterwards
    q = _QCACHE
    for el in root.iter():
        t = q.get(el.tag)
        el.tag = t if t is not None else _q(el.tag)
    return root


class _Pkg:
    """The zip as an OPC package: parsed parts and resolved relationships, each read once."""

    def __init__(self, z: zipfile.ZipFile):
        self.z = z
        self.names = set(z.namelist())
        self._xml: dict[str, ET.Element | None] = {}
        self._rels: dict[str, dict[str, tuple[str, str]]] = {}
        self.warnings: list[str] = []

    def xml(self, name: str) -> ET.Element | None:
        if name not in self._xml:
            el = None
            if name in self.names:
                try:
                    el = _parse(self.z.read(name))
                except (ET.ParseError, zipfile.BadZipFile, OSError, ValueError) as e:
                    self.warnings.append(f"{name}: {e}")
            self._xml[name] = el
        return self._xml[name]

    def rels(self, part: str) -> dict[str, tuple[str, str]]:
        """rId -> (type, absolute part name) for the part's internal relationships."""
        if part not in self._rels:
            d, base = posixpath.split(part)
            out: dict[str, tuple[str, str]] = {}
            root = self.xml(posixpath.join(d, "_rels", base + ".rels"))
            for r in (root if root is not None else ()):
                if r.tag != "pr:Relationship" or r.get("TargetMode") == "External":
                    continue
                t = r.get("Target", "")
                t = t[1:] if t.startswith("/") else posixpath.join(d, t)
                out[r.get("Id", "")] = (r.get("Type", ""), posixpath.normpath(t))
            self._rels[part] = out
        return self._rels[part]

    def rel_targets(self, part: str, kind: str) -> list[str]:
        """Targets of relationships whose type ends with /kind, in rId order of appearance."""
        return [t for typ, t in self.rels(part).values() if typ.rsplit("/", 1)[-1] == kind]


# ---------------------------------------------------------------- text runs

_NOISY_FIELDS = re.compile(r"slidenum|datetime", re.I)     # a slide number or a date stamp is not content
_SKIP_IN_PARA = {"a:pPr", "a:rPr", "a:endParaRPr", "mc:Fallback", "m:ctrlPr", "m:rPr", "a:extLst"}


def _runs(el: ET.Element, out: list[str]) -> None:
    for ch in el:
        t = ch.tag
        if t == "a:t" or t == "m:t":
            if ch.text:
                out.append(ch.text)
        elif t == "a:br":
            out.append("\n")
        elif t == "a:fld":
            if not _NOISY_FIELDS.search(ch.get("type", "")):
                _runs(ch, out)
        elif t not in _SKIP_IN_PARA:
            _runs(ch, out)


def _para(p: ET.Element) -> str:
    out: list[str] = []
    _runs(p, out)
    return "".join(out)


def _body(tx: ET.Element | None) -> list[str]:
    """Paragraphs of a txBody (a: paragraphs at any depth below it, e.g. inside mc:Choice)."""
    if tx is None:
        return []
    return [_para(p) for p in _iter(tx, "a:p")]


def _iter(el: ET.Element, tag: str):
    """Descendants named tag, not descending into a match or into mc:Fallback."""
    for ch in el:
        if ch.tag == tag:
            yield ch
        elif ch.tag != "mc:Fallback":
            yield from _iter(ch, tag)


def _first(el: ET.Element | None, *path: str) -> ET.Element | None:
    for tag in path:
        if el is None:
            return None
        el = next((c for c in el if c.tag == tag), None)
    return el


def _either(el: ET.Element, a: str, b: str) -> ET.Element | None:
    x = _first(el, a)
    return x if x is not None else _first(el, b)


def _kids(el: ET.Element | None):
    return el if el is not None else ()


def _cell(s: str) -> str:
    return " ".join(s.split())


# ---------------------------------------------------------------- numbers in chart caches

_DATE_TOK = re.compile(r"yyyy|yy|mmmm|mmm|mm|m|dddd|ddd|dd|d", re.I)


def _fmt_num(v: str, code: str | None) -> str:
    """A cached chart value as displayed for the common number formats; anything else as Excel's General."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return (v or "").strip()
    code = (code or "General").split(";")[0]
    if code.strip().lower() in ("general", "") or "@" in code:
        return _general(x)
    lit = re.sub(r'"([^"]*)"|\\(.)|\[\$([^\]-]*)[^\]]*\]|\[[^\]]*\]|_.|\*.', lambda m: m.group(1) or m.group(2) or m.group(3) or "", code)
    if re.search(r"[ydm]", lit, re.I) and not re.search(r"[0#?]", lit):
        return _date(x, lit) if re.search(r"[yd]", lit, re.I) or not re.search(r"[hs]", lit, re.I) else _general(x)
    m = re.search(r"[0#?,.]*[0#?][0#?,.]*", lit)
    if not m:
        return _general(x)
    num = m.group(0)
    pct = "%" in lit
    if pct:
        x *= 100
    dec = len(num.split(".", 1)[1].rstrip(",")) if "." in num else 0
    s = f"{abs(x):,.{dec}f}" if "," in num.split(".")[0] else f"{abs(x):.{dec}f}"
    if x < 0 and float(s.replace(",", "")) != 0:
        s = "-" + s
    return lit[:m.start()] + s + lit[m.end():]


def _general(x: float) -> str:
    if x == int(x) and abs(x) < 1e15:
        return str(int(x))
    return f"{x:.10g}"


def _date(x: float, lit: str) -> str:
    try:
        d = datetime.datetime(1899, 12, 30) + datetime.timedelta(days=x)
    except OverflowError:
        return _general(x)

    def tok(m: re.Match) -> str:
        t = m.group(0).lower()
        return {"yyyy": f"{d.year:04d}", "yy": f"{d.year % 100:02d}", "mmmm": d.strftime("%B"), "mmm": d.strftime("%b"),
                "mm": f"{d.month:02d}", "m": str(d.month), "dddd": d.strftime("%A"), "ddd": d.strftime("%a"),
                "dd": f"{d.day:02d}", "d": str(d.day)}[t]
    return _DATE_TOK.sub(tok, lit.split(" h")[0].split(" H")[0]).strip()


# ---------------------------------------------------------------- charts

def _cache(ref: ET.Element | None) -> list[tuple[int, str]]:
    """(idx, displayed text) of a c:tx / c:cat / c:val / c:xVal / c:yVal element's cache."""
    if ref is None:
        return []
    lit = _first(ref, "c:v")
    if lit is not None:
        return [(0, (lit.text or "").strip())]
    out: list[tuple[int, str]] = []
    for src in ref:
        if src.tag == "c:multiLvlStrRef" or src.tag == "c:multiLvlStrLit":
            return _multilevel(_first(src, "c:multiLvlStrCache") if src.tag.endswith("Ref") else src)
        cache = next((c for c in src if c.tag in ("c:strCache", "c:numCache")), None) if src.tag.endswith("Ref") else src
        if cache is None or cache.tag not in ("c:strCache", "c:numCache", "c:strLit", "c:numLit"):
            continue
        fc = _first(cache, "c:formatCode")
        code = fc.text if fc is not None else None
        for pt in cache:
            if pt.tag == "c:pt":
                v = _first(pt, "c:v")
                txt = (v.text or "") if v is not None else ""
                if cache.tag in ("c:numCache", "c:numLit"):
                    txt = _fmt_num(txt, pt.get("formatCode") or code)
                out.append((int(pt.get("idx", len(out))), txt.strip()))
    return out


def _multilevel(cache: ET.Element | None) -> list[tuple[int, str]]:
    if cache is None:
        return []
    levels = []
    for lvl in cache:
        if lvl.tag == "c:lvl":
            levels.append({int(pt.get("idx", 0)): (_first(pt, "c:v").text or "") if _first(pt, "c:v") is not None else ""
                           for pt in lvl if pt.tag == "c:pt"})
    if not levels:
        return []
    n = max((max(lv) + 1 for lv in levels if lv), default=0)
    filled = []
    for lv in levels:
        cur, col = "", []
        for i in range(n):
            cur = lv.get(i, cur)
            col.append(cur)
        filled.append(col)
    return [(i, " / ".join(c[i] for c in filled if c[i])) for i in range(n)]


def _title(t: ET.Element | None) -> str:
    if t is None:
        return ""
    tx = _first(t, "c:tx")
    if tx is None:
        return ""
    rich = _first(tx, "c:rich")
    if rich is not None:
        return " ".join(s for s in (_cell(p) for p in _body(rich)) if s)
    return " ".join(v for _, v in _cache(tx) if v)


def _grid(series: list[tuple[str, list[tuple[int, str]], list[tuple[int, str]]]]) -> list[str]:
    """[(name, categories, values)] -> header row and one row per category; series with their own categories
    (scatter) get their own block."""
    lines: list[str] = []
    shared = [s for s in series if s[1] == series[0][1]] if series else []
    if len(shared) == len(series) and series:
        cats = dict(series[0][1])
        vals = [dict(v) for _, _, v in series]
        idxs = sorted(set(cats) | {i for v in vals for i in v})
        if any(n for n, _, _ in series):
            lines.append("\t".join([""] + [_cell(n) for n, _, _ in series]))
        for i in idxs:
            row = [_cell(cats.get(i, ""))] + [v.get(i, "") for v in vals]
            if any(row):
                lines.append("\t".join(row).rstrip("\t"))
        return lines
    for name, cats, v in series:
        if name:
            lines.append(_cell(name))
        cd, vd = dict(cats), dict(v)
        for i in sorted(set(cd) | set(vd)):
            lines.append(f"{_cell(cd.get(i, ''))}\t{vd.get(i, '')}".strip("\t"))
    return lines


def _chart(pkg: _Pkg, part: str) -> list[str]:
    root = pkg.xml(part)
    if root is None:
        return []
    chart = _first(root, "c:chart")
    if chart is None:
        return []
    plot = _first(chart, "c:plotArea")
    out = []
    title = _title(_first(chart, "c:title"))
    out.append(f"Chart: {title}" if title else "Chart:")
    series = []
    for kind in (plot if plot is not None else ()):
        for ser in kind:
            if ser.tag != "c:ser":
                continue
            name = " ".join(v for _, v in _cache(_first(ser, "c:tx")) if v)
            cats = _cache(_either(ser, "c:cat", "c:xVal"))
            vals = _cache(_either(ser, "c:val", "c:yVal"))
            series.append((name, cats, vals))
    out += _grid(series)
    for ax in (plot if plot is not None else ()):
        if ax.tag in ("c:catAx", "c:valAx", "c:dateAx", "c:serAx"):
            t = _title(_first(ax, "c:title"))
            if t:
                out.append(f"Axis: {t}")
    return out


def _chartex(pkg: _Pkg, part: str) -> list[str]:
    """Office 2016 charts (waterfall, treemap, histogram ...): cx:chartData dimensions by data id."""
    root = pkg.xml(part)
    if root is None:
        return []
    data: dict[str, tuple[list[tuple[int, str]], list[tuple[int, str]]]] = {}
    for d in _kids(_first(root, "cx:chartData")):
        if d.tag != "cx:data":
            continue
        cats: list[tuple[int, str]] = []
        vals: list[tuple[int, str]] = []
        for dim in d:
            lvl = _first(dim, "cx:lvl")
            if lvl is None:
                continue
            pts = [(int(pt.get("idx", 0)), (pt.text or "").strip()) for pt in lvl if pt.tag == "cx:pt"]
            if dim.tag == "cx:numDim":
                code = lvl.get("formatCode")
                pts = [(i, _fmt_num(v, code)) for i, v in pts]
                if dim.get("type", "val") in ("val", "size") and not vals:
                    vals = pts
            elif not cats:
                cats = pts
        data[d.get("id", "")] = (cats, vals)
    chart = _first(root, "cx:chart")
    title = ""
    t = _first(chart, "cx:title", "cx:tx")
    if t is not None:
        rich = _first(t, "cx:rich")
        title = " ".join(s for s in (_cell(p) for p in _body(rich)) if s) if rich is not None else \
            " ".join((v.text or "") for v in t.iter("cx:v"))
    out = [f"Chart: {title}" if title else "Chart:"]
    series = []
    for ser in _kids(_first(chart, "cx:plotArea", "cx:plotAreaRegion")):
        if ser.tag != "cx:series":
            continue
        tx = _first(ser, "cx:tx")
        name = " ".join((v.text or "").strip() for v in tx.iter("cx:v")) if tx is not None else ""
        did = _first(ser, "cx:dataId")
        cats, vals = data.get(did.get("val", "") if did is not None else "", ([], []))
        series.append((name, cats, vals))
    return out + _grid(series)


# ---------------------------------------------------------------- SmartArt

def _smartart(pkg: _Pkg, part: str) -> list[str]:
    root = pkg.xml(part)
    if root is None:
        return []
    pts: dict[str, tuple[str, str]] = {}
    order: list[str] = []
    for pt in _kids(_first(root, "dgm:ptLst")):
        if pt.tag != "dgm:pt":
            continue
        mid, typ = pt.get("modelId", ""), pt.get("type", "node")
        text = " ".join(s for s in (_cell(p) for p in _body(_first(pt, "dgm:t"))) if s)
        pts[mid] = (typ, text)
        order.append(mid)
    kids: dict[str, list[tuple[int, str]]] = {}
    for cx in _kids(_first(root, "dgm:cxnLst")):
        if cx.tag == "dgm:cxn" and cx.get("type", "parOf") == "parOf":
            kids.setdefault(cx.get("srcId", ""), []).append((int(cx.get("srcOrd", 0) or 0), cx.get("destId", "")))
    seen: set[str] = set()
    out: list[str] = []

    def walk(mid: str) -> None:
        for _, dest in sorted(kids.get(mid, [])):
            if dest in seen:
                continue
            seen.add(dest)
            typ, text = pts.get(dest, ("", ""))
            if typ in ("node", "asst") and text:
                out.append(text)
            walk(dest)
    for mid in order:
        if pts[mid][0] == "doc":
            seen.add(mid)
            walk(mid)
    for mid in order:                       # nodes the connection list does not reach, in file order
        if mid not in seen and pts[mid][0] in ("node", "asst") and pts[mid][1]:
            out.append(pts[mid][1])
    return out


# ---------------------------------------------------------------- shapes

_AUTO_ALT = re.compile(r"[\s.]*Description automatically generated(?: with (?:low|medium|high) confidence)?\.?$", re.I)
_IMG_NAME = re.compile(r"^[^/\\\n]{1,120}\.(png|jpe?g|gif|bmp|tiff?|emf|wmf|svg|webp|heic)$", re.I)


class _Slide:
    def __init__(self, pkg: _Pkg, part: str):
        self.pkg, self.part = pkg, part
        self.lines: list[str] = []
        self.losses: set[str] = set()
        self.stats: dict[str, int] = {}

    def count(self, k: str) -> None:
        self.stats[k] = self.stats.get(k, 0) + 1

    def tree(self, el: ET.Element) -> None:
        for ch in el:
            t = ch.tag
            if t == "p:sp":
                self.lines += _body(_first(ch, "p:txBody"))
            elif t == "p:grpSp":
                self.tree(ch)
            elif t == "p:graphicFrame":
                self.frame(ch)
            elif t == "p:pic":
                self.alt(_first(ch, "p:nvPicPr", "p:cNvPr"))
            elif t == "mc:AlternateContent":
                choice = _first(ch, "mc:Choice")
                fb = _first(ch, "mc:Fallback")
                self.tree(choice if choice is not None else fb if fb is not None else ET.Element("x"))

    def alt(self, nv: ET.Element | None) -> None:
        if nv is None:
            return
        descr = _AUTO_ALT.sub("", _cell(nv.get("descr", "") or nv.get("title", ""))).strip()
        if descr and not _IMG_NAME.match(descr):     # a bare file name is what tools write when nobody wrote alt text
            self.lines.append(f"[image: {descr}]")

    def frame(self, gf: ET.Element) -> None:
        gd = _first(gf, "a:graphic", "a:graphicData")
        if gd is None:
            return
        kind = gd.get("uri", "").rsplit("/", 1)[-1]
        rels = self.pkg.rels(self.part)
        if kind == "table":
            tbl = _first(gd, "a:tbl")
            if tbl is not None:
                self.count("tables")
                for tr in tbl:
                    if tr.tag != "a:tr":
                        continue
                    cells = ["" if tc.get("hMerge") in ("1", "true") or tc.get("vMerge") in ("1", "true")
                             else _cell(" ".join(_body(_first(tc, "a:txBody")))) for tc in tr if tc.tag == "a:tc"]
                    if any(cells):
                        self.lines.append("\t".join(cells).rstrip("\t"))
        elif kind == "chart":
            c = _first(gd, "c:chart")
            target = rels.get(c.get(_R + "id", "") if c is not None else "", ("", ""))[1]
            if target:
                self.count("charts")
                self.lines += _chart(self.pkg, target)
        elif kind == "chartex":
            c = next((e for e in gd if e.tag == "cx:chart"), None)
            target = rels.get(c.get(_R + "id", "") if c is not None else "", ("", ""))[1]
            if target:
                self.count("charts")
                self.lines += _chartex(self.pkg, target)
        elif kind == "diagram":
            ids = _first(gd, "dgm:relIds")
            target = rels.get(ids.get(_R + "dm", "") if ids is not None else "", ("", ""))[1]
            if target:
                self.count("smartart")
                self.lines += _smartart(self.pkg, target)
        elif kind == "ole":
            self.losses.add("embedded_objects_not_read")
            self.alt(_first(gf, "p:nvGraphicFramePr", "p:cNvPr"))
        else:
            self.alt(_first(gf, "p:nvGraphicFramePr", "p:cNvPr"))


def _ph(sp: ET.Element) -> ET.Element | None:
    return _first(sp, "p:nvSpPr", "p:nvPr", "p:ph")


def _notes(pkg: _Pkg, part: str) -> list[str]:
    """The notes page's body placeholder (type="body", or untyped, which defaults to the body/object), never the
    slide image, number, header, footer or date placeholders."""
    root = pkg.xml(part)
    out: list[str] = []
    if root is None:
        return out
    for sp in root.iter("p:sp"):
        ph = _ph(sp)
        if ph is not None and ph.get("type", "obj") in ("body", "obj"):
            out += _body(_first(sp, "p:txBody"))
    return out


def _comments(pkg: _Pkg, part: str) -> list[str]:
    root = pkg.xml(part)
    out: list[str] = []
    if root is None:
        return out
    for cm in root:
        if cm.tag == "p:cm":                                    # legacy: p:cmLst/p:cm/p:text
            t = _first(cm, "p:text")
            if t is not None and t.text and t.text.strip():
                out.append(_cell(t.text))
        elif cm.tag == "p188:cm":                               # modern: p188:cm/p188:txBody, replies below
            txt = _cell(" ".join(_body(_first(cm, "p188:txBody"))))
            if txt:
                out.append(txt)
            for r in _kids(_first(cm, "p188:replyLst")):
                rt = _cell(" ".join(_body(_first(r, "p188:txBody"))))
                if rt:
                    out.append("Reply: " + rt)
    return out


def _clean(lines: list[str]) -> str:
    """One line per paragraph (or line break); empty paragraphs and trailing blanks dropped."""
    return "\n".join(ln.rstrip() for ln in "\n".join(lines).split("\n") if ln.strip())


def _slides(pkg: _Pkg) -> tuple[str, list[str]]:
    pres = (pkg.rel_targets("", "officeDocument") or ["ppt/presentation.xml"])[0]
    root = pkg.xml(pres)
    rels = pkg.rels(pres)
    order = []
    lst = _first(root, "p:sldIdLst")
    for s in (lst if lst is not None else ()):
        if s.tag == "p:sldId":
            target = rels.get(s.get(_R + "id", ""), ("", ""))[1]
            if target:
                order.append(target)
    if not order:                                               # no slide list: file-name order, numerically
        num = lambda n: int((re.findall(r"\d+", n) or ["0"])[-1])
        order = sorted((n for n in pkg.names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=num)
    return pres, order


def _has_member(path: str, member: str) -> bool:
    try:
        with zipfile.ZipFile(path) as z:
            return member in z.namelist()
    except (zipfile.BadZipFile, OSError):
        return False


SPEC = HandlerSpec(
    name="pptx", version=2,
    accepts=Accepts(ext=(".pptx", ".pptm", ".ppsx", ".ppsm", ".potx", ".potm"),
                    mime=("application/vnd.openxmlformats-officedocument.presentationml.presentation",
                          "application/vnd.ms-powerpoint.presentation.macroEnabled.12",
                          "application/vnd.openxmlformats-officedocument.presentationml.slideshow",
                          "application/vnd.openxmlformats-officedocument.presentationml.template"),
                    sniff=lambda head, path: head[:2] == b"PK" and _has_member(path, "ppt/presentation.xml")),
    captures=("slides", "slide_order", "hidden_slides", "groups", "tables_as_rows", "charts", "smartart",
              "alt_text", "notes", "comments", "line_breaks"),
    losses={"embedded_objects_not_read": "the content of embedded OLE objects (an embedded workbook or document) is not read"},
)


def extract(src: Input, ctx: Ctx) -> Result:
    with zipfile.ZipFile(src.path) as z:
        pkg = _Pkg(z)
        _, order = _slides(pkg)
        parts: list[Part] = []
        losses: set[str] = set()
        stats = {"slides": 0, "hidden": 0, "notes": 0, "comments": 0}
        content = False
        for i, part in enumerate(order, 1):
            root = pkg.xml(part)
            if root is None:
                pkg.warnings.append(f"slide {i} ({part}) is missing or unreadable")
                continue
            hidden = root.get("show") in ("0", "false")
            sl = _Slide(pkg, part)
            tree = _first(root, "p:cSld", "p:spTree")
            if tree is not None:
                sl.tree(tree)
            losses |= sl.losses
            for k, v in sl.stats.items():
                stats[k] = stats.get(k, 0) + v
            stats["slides"] += 1
            stats["hidden"] += hidden
            text = _clean(sl.lines)
            content |= bool(text)
            parts.append(Part("slide", label=f"Slide {i}" + (" (hidden)" if hidden else ""), text=text,
                              attrs={"n": i, "hidden": hidden}))
            notes = _clean([ln for n in pkg.rel_targets(part, "notesSlide") for ln in _notes(pkg, n)])
            if notes:
                stats["notes"] += 1
                content = True
                parts.append(Part("notes", label="Notes:", text=notes, attrs={"slide": i}))
            comments = [c for n in pkg.rel_targets(part, "comments") for c in _comments(pkg, n)]
            if comments:
                stats["comments"] += len(comments)
                content = True
                parts.append(Part("comments", label="Comments:", text="\n".join(comments), attrs={"slide": i}))
        warnings = list(pkg.warnings)
    if not content:
        return Result([Part("body", text="")], "none", sorted(losses), warnings, stats=stats)
    return Result(parts, "office", sorted(losses), warnings, stats=stats)
