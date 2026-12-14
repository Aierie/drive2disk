"""HTML to searchable text with the standard library's html.parser (used by the html and eml handlers).

- head, script, style, noscript, template and comments are dropped; the <title> is kept as the first line.
- Block elements (p, div, h1-h6, li, br, ...) end a line; runs of whitespace collapse to one space, as a browser
  shows them; <pre> keeps its lines. Blank lines are dropped.
- A table row is one line, its cells joined by a tab (the convention of every handler). Paragraphs inside a cell
  are joined by a space so the row stays a row. Layout tables (HTML e-mail, old web pages) are not data: a row
  whose cell holds a nested table or more than MAX_CELL_LINES lines is written cell after cell, line by line.
- Entities are decoded; a no-break space becomes a space and zero-width characters are removed (e-mail preheader
  padding), so "Total: 5,560.69" matches whatever spaces the author typed.
- <img alt="x"> becomes "[image: x]" (title when there is no alt); link targets are not written (Google Docs
  wraps them in redirect URLs with timestamps, which would make two exports of one Doc differ).
"""
from __future__ import annotations

import re
from html.parser import HTMLParser

from handlers import _text

VERSION = 1
MAX_CELL_LINES = 3

_SKIP = {"script", "style", "noscript", "template", "head", "object", "iframe"}
_HEAD_OK = {"title", "meta", "link", "style", "script", "base", "noscript", "template", "object"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
_BLOCK = {"address", "article", "aside", "blockquote", "body", "caption", "center", "dd", "details", "dialog", "div",
          "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6",
          "header", "hr", "html", "legend", "li", "main", "menu", "nav", "ol", "p", "pre", "section", "summary",
          "ul", "option", "textarea", "frameset", "noframes"}
_WS = re.compile(r"[ \t\n\r\f\xa0]+")
_INVISIBLE = re.compile("[\u00ad\u034f\u200b-\u200d\u2060\ufeff]")
_META_CHARSET = re.compile(rb"""<meta[^>]*?charset\s*=\s*["']?\s*([A-Za-z0-9_\-:.]+)""", re.I)


class _Buf:
    """Lines being built; text is whitespace-collapsed unless raw."""

    def __init__(self):
        self.lines: list[str] = []
        self.cur: list[str] = []

    def text(self, s: str, raw: bool = False) -> None:
        if raw:
            first, *rest = s.split("\n")
            self.cur.append(first)
            for ln in rest:
                self.end()
                self.cur.append(ln)
            return
        s = _WS.sub(" ", s)
        if not self.cur or self.cur[-1].endswith(" "):
            s = s.lstrip(" ")
        if s:
            self.cur.append(s)

    def end(self) -> None:
        ln = "".join(self.cur).strip()
        if ln:
            self.lines.append(ln)
        self.cur = []

    def block(self, lines: list[str]) -> None:
        self.end()
        self.lines.extend(lines)

    def result(self) -> list[str]:
        self.end()
        return self.lines


class _Cell:
    def __init__(self):
        self.buf = _Buf()
        self.nested = False


class _Table:
    def __init__(self):
        self.rows: list[list[_Cell]] = []
        self.loose = _Buf()            # text inside the table but outside any cell (caption, stray text)
        self.cell: _Cell | None = None
        self.row: list[_Cell] | None = None

    def new_row(self) -> None:
        self.row = []
        self.rows.append(self.row)
        self.cell = None

    def new_cell(self) -> _Cell:
        if self.row is None:
            self.new_row()
        self.cell = _Cell()
        self.row.append(self.cell)
        return self.cell

    def render(self) -> list[str]:
        out = self.loose.result()
        for row in self.rows:
            cells = [c.buf.result() for c in row]
            filled = [c for c in cells if c]
            if not filled:
                continue
            if len(filled) == 1 or any(c.nested for c in row) or any(len(c) > MAX_CELL_LINES for c in cells):
                for c in filled:
                    out.extend(c)
                continue
            vals = [" ".join(c) for c in cells]
            while vals and not vals[-1]:
                vals.pop()
            out.append("\t".join(v.replace("\t", " ") for v in vals))
        return out


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Buf()
        self.tables: list[_Table] = []
        self.skip: list[str] = []
        self.pre = 0
        self.svg = 0
        self.in_title = False
        self.title: list[str] = []

    @property
    def buf(self) -> _Buf:
        if self.tables:
            t = self.tables[-1]
            return t.cell.buf if t.cell else t.loose
        return self.root

    def handle_starttag(self, tag, attrs):
        if "head" in self.skip and tag not in _HEAD_OK:     # an unclosed <head> ends where the body's content starts
            del self.skip[self.skip.index("head"):]
        if tag == "title" and not self.svg:
            self.in_title = True
            return
        if self.skip:
            if tag in _SKIP and tag not in _VOID:
                self.skip.append(tag)
            return
        if tag in _SKIP:
            self.skip.append(tag)
            return
        if tag == "svg":
            self.svg += 1
        elif tag == "pre":
            self.pre += 1
        if tag == "table":
            self.buf.end()
            self.tables.append(_Table())
        elif tag == "tr" and self.tables:
            self.tables[-1].new_row()
        elif tag in ("td", "th") and self.tables:
            self.tables[-1].new_cell()
        elif tag == "img":
            a = dict(attrs)
            alt = _WS.sub(" ", a.get("alt") or a.get("title") or "").strip()
            if alt:
                self.buf.text(f" [image: {alt}] ")
        elif tag == "br":
            self.buf.end()
        elif tag in _BLOCK:
            self.buf.end()

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
            return
        if self.skip:
            if tag in self.skip:
                del self.skip[len(self.skip) - 1 - self.skip[::-1].index(tag):]
            return
        if tag == "svg" and self.svg:
            self.svg -= 1
        elif tag == "pre" and self.pre:
            self.pre -= 1
        if tag == "table" and self.tables:
            lines = self.tables.pop().render()
            if self.tables and self.tables[-1].cell:
                self.tables[-1].cell.nested = True
            self.buf.block(lines)
        elif tag in ("td", "th") and self.tables:
            self.tables[-1].cell = None
        elif tag == "tr" and self.tables:
            self.tables[-1].row = None
            self.tables[-1].cell = None
        elif tag in _BLOCK:
            self.buf.end()

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
            return
        if self.skip or (self.svg and not data.strip()):
            return
        data = _INVISIBLE.sub("", data)
        if self.pre:
            self.buf.text(data.replace("\xa0", " "), raw=True)
        else:
            self.buf.text(data)

    def result(self) -> tuple[str, list[str]]:
        while self.tables:                                  # unclosed tables
            lines = self.tables.pop().render()
            self.buf.block(lines)
        title = _WS.sub(" ", _INVISIBLE.sub("", "".join(self.title))).strip()
        return title, self.root.result()


def html_to_text(markup: str, title: bool = True) -> str:
    p = _Parser()
    p.feed(_text.normalize(markup))
    p.close()
    t, lines = p.result()
    if title and t and (not lines or lines[0] != t):
        lines.insert(0, t)
    return "\n".join(lines)


def decode_html(data: bytes) -> tuple[str, str]:
    """(markup, encoding): a BOM, else the <meta charset> in the first 4 KiB, else _text.decode()."""
    m = None if _text.bom(data) else _META_CHARSET.search(data[:4096])
    return _text.decode_declared(data, m.group(1).decode("ascii") if m else None)
