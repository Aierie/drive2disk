"""Office Open XML helpers: the regex text helpers (docx@1, pptx@1) and the expat helpers below (docx@2)."""
from __future__ import annotations

import html
import re


VERSION = 1

def _xml_text(x: str, para: str) -> str:
    x = re.sub(rf"</{para}>", "\n", x)
    x = re.sub(r"<w:tab/>|<a:tab/>|<w:br/>|<a:br/>", lambda m: "\t" if "tab" in m.group(0) else "\n", x)
    return html.unescape(re.sub(r"<[^>]+>", "", x))

def _tables_to_rows(x: str, ns: str) -> str:
    """Each table becomes one paragraph per row, cells joined by tabs, so an amount stays on the line of its label.
    (A table inside a table is flattened into its cell.)"""
    def table(m: re.Match) -> str:
        rows = []
        for tr in re.findall(rf"<{ns}:tr[ >].*?</{ns}:tr>", m.group(0), re.S):
            cells = [" ".join(_xml_text(tc, f"{ns}:p").split()) for tc in re.findall(rf"<{ns}:tc[ >].*?</{ns}:tc>", tr, re.S)]
            rows.append("\t".join(cells))
        p = "w:p" if ns == "w" else "a:p"
        return "".join(f"<{p}>{html.escape(r)}</{p}>" for r in rows)
    return re.sub(rf"<{ns}:tbl[ >].*?</{ns}:tbl>", table, x, flags=re.S)


# ---- expat helpers (added for docx@2; the two regex helpers above are unchanged and still used by pptx) ----
# Namespaces by URI, so a prefix other than the usual one, or ISO 29500 Strict URIs, read the same.
NS = {
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main": "w",
    "http://purl.oclc.org/ooxml/wordprocessingml/main": "w",
    "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing": "wp",
    "http://purl.oclc.org/ooxml/drawingml/wordprocessingDrawing": "wp",
    "http://schemas.openxmlformats.org/drawingml/2006/main": "a",
    "http://purl.oclc.org/ooxml/drawingml/main": "a",
    "http://schemas.openxmlformats.org/presentationml/2006/main": "p",
    "http://purl.oclc.org/ooxml/presentationml/main": "p",
    "http://schemas.openxmlformats.org/officeDocument/2006/math": "m",
    "http://purl.oclc.org/ooxml/officeDocument/math": "m",
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships": "r",
    "http://purl.oclc.org/ooxml/officeDocument/relationships": "r",
    "http://schemas.openxmlformats.org/markup-compatibility/2006": "mc",
    "urn:schemas-microsoft-com:vml": "v",
    "urn:schemas-microsoft-com:office:office": "o",
}


def qn(cache: dict, name: str) -> str:
    """An expat name ("<uri> <local>", namespace_separator " ") as a "w:t"-style short name, memoised in cache."""
    q = cache.get(name)
    if q is None:
        uri, _, local = name.rpartition(" ")
        q = cache[name] = f"{NS.get(uri, uri or '')}:{local}" if uri else local
    return q


def new_parser(ns: bool = True):
    """An expat parser; with ns=False names stay as written ("w:t"), for parts that use a prefix they never declare."""
    import xml.parsers.expat
    p = xml.parsers.expat.ParserCreate(namespace_separator=" ") if ns else xml.parsers.expat.ParserCreate()
    p.buffer_text = True
    p.buffer_size = 1 << 16
    return p


def read_rels(z, part: str) -> list[tuple[str, str, str]]:
    """[(rId, type's last path segment, resolved zip member)] of an OPC part; external targets are left out."""
    import posixpath
    d, _, base = part.rpartition("/")
    rels_name = f"{d}/_rels/{base}.rels" if d else f"_rels/{base}.rels"
    try:
        data = z.read(rels_name)
    except KeyError:
        return []
    out = []
    p = new_parser()
    cache: dict = {}

    def start(name, attrs):
        if qn(cache, name).endswith("Relationship") and attrs.get("TargetMode") != "External":
            t = attrs.get("Target", "")
            member = t.lstrip("/") if t.startswith("/") else posixpath.normpath(posixpath.join(d, t))
            out.append((attrs.get("Id", ""), attrs.get("Type", "").rstrip("/").rsplit("/", 1)[-1], member))
    p.StartElementHandler = start
    try:
        p.Parse(data, True)
    except Exception:
        pass
    return out


def main_part(z, default: str) -> str:
    """The package's main part (the officeDocument relationship of _rels/.rels), or default."""
    for _, typ, member in read_rels(z, ""):
        if typ == "officeDocument":
            return member
    return default
