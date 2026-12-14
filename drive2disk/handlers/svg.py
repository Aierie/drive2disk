"""SVG drawings (Google Drawings' svg download, Inkscape, Illustrator, draw.io, charts): the text a viewer sees,
read with xml.parsers.expat. Path data, styles, scripts and metadata are not text and are not written.

- <text> is one line; inside it a <tspan> with its own y or a non-zero dy starts a new line (Inkscape's
  multi-line text), other tspans (styled words) continue the line.
- <title> and <desc> (the drawing's name and description, accessibility text) are lines of their own.
- draw.io writes each label twice inside a <switch>: as HTML in a <foreignObject> and as a <text> fallback for
  viewers without HTML. Only the first child of a <switch> that has text is written, as a viewer shows one.
- Text inside <foreignObject> (XHTML) is read; its block elements end lines.
- HTML entity names (&nbsp;, &eacute;), undefined in XML, are read as the characters they name.
- A file that is not well-formed XML keeps the text read up to the error, with a warning.
"""
from __future__ import annotations

import os
import re
import xml.parsers.expat
from html.entities import name2codepoint

from core.types import Accepts, Ctx, HandlerSpec, Input, Part, Result

_SNIFF = re.compile(rb"^(?:\xef\xbb\xbf)?\s*(?:<\?xml[^>]*\?>\s*)?(?:(?:<!--.*?-->|<!DOCTYPE[^>\[]*(?:\[.*?\])?\s*>)\s*)*"
                    rb"<(?:[A-Za-z_][\w.-]*:)?svg[\s>]", re.S)
_TEXT_EXT = (".txt", ".md", ".csv", ".tsv", ".json", ".log", ".yaml", ".yml", ".html", ".htm", ".eml", ".rtf")
_LINE_ELEMS = {"text", "title", "desc"}
_SKIP = {"style", "script", "metadata"}
_XHTML_BLOCK = {"div", "p", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol"}
_WS = re.compile(r"\s+")
_ENTITY = re.compile(rb"&([A-Za-z][A-Za-z0-9]{1,31});")
_XML_ENTITIES = {b"amp", b"lt", b"gt", b"quot", b"apos"}
_NUM = re.compile(r"\s*[-+]?(?:\d+\.?\d*|\.\d+)")


def _sniff(head: bytes, path: str) -> bool:
    return os.path.splitext(path)[1].lower() not in _TEXT_EXT and _SNIFF.match(head) is not None


class _Reader:
    def __init__(self):
        self.out: list[list[str]] = [[]]       # stack of line lists: [0] the document, one more per open <switch> child
        self.cur: list[str] = []               # the line being built
        self.depth_text = 0                    # inside text/title/desc/foreignObject
        self.skip = 0
        self.stack: list[str] = []
        self.switch: list[dict] = []           # per open <switch>: its depth, the lines of its first child with text

    def _end_line(self):
        ln = _WS.sub(" ", "".join(self.cur)).strip()
        if ln:
            self.out[-1].append(ln)
        self.cur = []

    def start(self, name, attrs):
        local = name.rsplit(" ", 1)[-1].rsplit(":", 1)[-1]
        depth = len(self.stack)
        self.stack.append(local)
        if self.switch and depth == self.switch[-1]["depth"] + 1:      # a child of the innermost switch
            self._end_line()
            self.out.append([])
        if self.skip or local in _SKIP:
            self.skip += 1
            return
        if local == "switch":
            self.switch.append({"depth": depth, "lines": None})
        elif local in _LINE_ELEMS or local == "foreignObject":
            if self.depth_text == 0:
                self._end_line()
            self.depth_text += 1
        elif local in ("tspan", "textPath") and self.depth_text:
            dy = _NUM.match(attrs.get("dy", ""))
            new_line = "y" in attrs or (dy is not None and float(dy.group()) != 0)
            if new_line and "".join(self.cur).strip():
                self._end_line()
            elif "x" in attrs and self.cur and not self.cur[-1].endswith(" "):
                self.cur.append(" ")
        elif local in _XHTML_BLOCK and self.depth_text:
            self._end_line()

    def end(self, name):
        local = self.stack.pop()
        depth = len(self.stack)
        if self.skip:
            self.skip -= 1
        elif local == "switch" and self.switch and self.switch[-1]["depth"] == depth:
            sw = self.switch.pop()
            self._end_line()
            if sw["lines"]:
                self.out[-1].extend(sw["lines"])
        elif local in _LINE_ELEMS or local == "foreignObject":
            self.depth_text -= 1
            if self.depth_text == 0:
                self._end_line()
        elif local in _XHTML_BLOCK and self.depth_text:
            self._end_line()
        if self.switch and depth == self.switch[-1]["depth"] + 1:      # a switch child ends
            self._end_line()
            lines = self.out.pop()
            if lines and self.switch[-1]["lines"] is None:
                self.switch[-1]["lines"] = lines

    def data(self, s):
        if self.depth_text and not self.skip:
            self.cur.append(s)

    def lines(self) -> list[str]:
        self._end_line()
        while len(self.out) > 1:                 # unclosed elements after a parse error
            lines = self.out.pop()
            self.out[-1].extend(lines)
        return self.out[0]


SPEC = HandlerSpec(
    name="svg", version=1,
    accepts=Accepts(ext=(".svg",), mime=("image/svg+xml",), sniff=_sniff),
    captures=("text", "title_desc", "multiline_text", "foreign_object"),
    losses={"outlined_text": "text converted to outlines (glyph paths) by the exporting program is drawing, not "
                             "text, and is not read; embedded raster pictures are not OCRed"})


def _parse(data: bytes) -> tuple[list[str], str | None]:
    r = _Reader()
    p = xml.parsers.expat.ParserCreate(namespace_separator=" ")
    p.StartElementHandler, p.EndElementHandler, p.CharacterDataHandler = r.start, r.end, r.data
    try:
        p.Parse(data, True)                    # expat reads UTF-8/UTF-16 and the declared single-byte encodings
        return r.lines(), None
    except xml.parsers.expat.ExpatError as e:
        return r.lines(), str(e)


def _html_entities(m: re.Match) -> bytes:
    cp = name2codepoint.get(m.group(1).decode("ascii"))
    return f"&#{cp};".encode("ascii") if cp and m.group(1) not in _XML_ENTITIES else m.group(0)


def extract(src: Input, ctx: Ctx) -> Result:
    data = open(src.path, "rb").read()
    lines, err = _parse(data)
    if err and err.startswith("undefined entity"):      # HTML entities (&nbsp;) in hand-written or exported SVG
        lines, err = _parse(_ENTITY.sub(_html_entities, data))
    warnings = [f"svg not well-formed ({err}); text up to the error kept"] if err else []
    return Result([Part("body", text="\n".join(lines))], "plain", warnings=warnings)
