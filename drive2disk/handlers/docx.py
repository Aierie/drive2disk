"""Word documents (uploads, and Google Docs exported as docx): WordprocessingML (ECMA-376 Part 1, section 17) to text.

One expat pass per part. What is read and how:
- paragraphs one per line; w:tab / w:ptab -> tab, w:br / w:cr -> newline, w:noBreakHyphen -> "-", w:softHyphen -> "",
  w:sym through the Symbol font's encoding; hyperlinks, smart tags, custom XML and content controls (w:sdt) by their
  content (a control still showing its placeholder text is skipped); math (m:t) as its characters;
- tables: one line per row, cells joined by tabs, a cell's paragraphs joined by spaces; a row with a single cell keeps
  its paragraphs as lines; a merged cell (gridSpan, vMerge continuation) is read once; rows of a nested table follow
  the row that holds it, each on its own line;
- tracked changes: insertions and moveTo are read in place; deletions (w:delText, outside moveFrom) are not in the
  body but in their own part, "Tracked deletions:", one line per paragraph that has any: until a reviewer accepts
  them the words are still in the document (a Google Doc's open suggestions export as tracked changes);
- fields: the shown result only (w:fldSimple content, the runs between "separate" and "end"); instructions
  (w:instrText, "HYPERLINK ...", "PAGE") are never text;
- text boxes (w:txbxContent) after the paragraph that anchors them; of mc:AlternateContent only the Choice is read,
  so a text box with its VML fallback is read once;
- pictures: alt text (wp:docPr descr and title, VML alt) as "[image: ...]";
- headers and footers (every header/footer part, in section order default/first/even, identical texts once),
  footnotes and endnotes (separator notes dropped), comments (text only: author, initials and date are never read).
Parts: body, then "Tracked deletions:", "Header:", "Footer:", "Footnotes:", "Endnotes:", "Comments:".
"""
from __future__ import annotations

import re
import zipfile
from xml.parsers.expat import ExpatError, errors

from core.types import Accepts, Ctx, HandlerSpec, Input, Part, Result
from handlers._ooxml import main_part, new_parser, qn, read_rels


def _has_member(path: str, member: str) -> bool:
    try:
        with zipfile.ZipFile(path) as z:
            return member in z.namelist()
    except (zipfile.BadZipFile, OSError):
        return False


# Symbol font (w:sym w:font="Symbol"): its private-use codes F020-F0FF to Unicode, the printable part of the encoding.
_SYMBOL = dict(zip(range(0x20, 0x7F),
                   " !∀#∃%&∋()∗+,−./0123456789:;<=>?≅"
                   "ΑΒΧΔΕΦΓΗΙϑΚΛΜΝΟ"
                   "ΠΘΡΣΤΥςΩΞΨΖ[∴]⊥_‾"
                   "αβχδεφγηιϕκλμνο"
                   "πθρστυϖωξψζ{|}∼"))
_SYMBOL.update(zip(range(0xA1, 0xBD), "ϒ′≤⁄∞ƒ♣♦♥♠↔←↑"
                                      "→↓°±″≥×∝∂•÷≠≡"
                                      "≈…"))
_SYMBOL.update({0xC0: "ℵ", 0xC4: "⊗", 0xC5: "⊕", 0xC6: "∅", 0xC7: "∩", 0xC8: "∪",
                0xD0: "∠", 0xD1: "∇", 0xD2: "®", 0xD3: "©", 0xD4: "™", 0xD5: "∏",
                0xD6: "√", 0xD7: "⋅", 0xD8: "¬", 0xD9: "∧", 0xDA: "∨", 0xDB: "⇔",
                0xDC: "⇐", 0xDD: "⇑", 0xDE: "⇒", 0xDF: "⇓", 0xE0: "◊", 0xE5: "∑",
                0xF2: "∫"})


def _sym(font: str, char: str) -> str:
    try:
        c = int(char, 16)
    except ValueError:
        return ""
    if font.strip().lower() == "symbol":
        return _SYMBOL.get(c - 0xF000 if c >= 0xF000 else c, "")
    return "" if 0xE000 <= c <= 0xF8FF or c < 0x20 else chr(c)   # other symbol fonts (Wingdings...): pictographs


# Subtrees whose content is never text: deletions, moved-from text, field instructions, the fallback of an
# alternate-content block (its Choice was read), ruby annotations, revision records of properties.
_SKIP = frozenset({"w:del", "w:moveFrom", "w:delText", "w:instrText", "w:delInstrText", "mc:Fallback", "w:rt",
                   "w:sdtEndPr", "w:rPrChange", "w:pPrChange", "w:sectPrChange", "w:tblPrChange", "w:trPrChange",
                   "w:tcPrChange", "w:tblGridChange", "w:tblPrExChange", "w:numberingChange"})
_UNBOUND_PREFIX = errors.codes[errors.XML_ERROR_UNBOUND_PREFIX]
_NOTE_SEPARATORS = frozenset({"separator", "continuationSeparator", "continuationNotice"})
_INLINE = {"w:noBreakHyphen": "-", "w:softHyphen": ""}
_START = _SKIP | set(_INLINE) | {
    "w:t", "m:t", "w:p", "w:tab", "w:ptab", "w:br", "w:cr", "w:sym", "w:fldChar", "wp:docPr", "v:shape", "v:imagedata",
    "w:txbxContent", "w:tbl", "w:tr", "w:tc", "w:sdt", "w:showingPlcHdr", "w:sdtContent", "w:footnote", "w:endnote",
    "w:comment", "w:headerReference", "w:footerReference", "w:sectPr", "w:numPr", "mc:AlternateContent", "mc:Choice"}
_END = frozenset({"w:t", "m:t", "w:p", "w:txbxContent", "w:tc", "w:tr", "w:tbl", "w:sdt", "w:footnote", "w:endnote",
                  "w:comment", "v:shape", "mc:AlternateContent"})


def _attr(attrs: dict, local: str) -> str:
    """An attribute by local name, whatever namespace (w:, Strict, or none) it carries."""
    for k, v in attrs.items():
        if k == local or k.endswith((" " + local, ":" + local)):
            return v
    return ""


class _Story:
    """Text of one WordprocessingML part (document, header, footer, footnotes, endnotes, comments)."""

    def __init__(self) -> None:
        self.names: dict = {}
        self.stack: list[str] = []
        self.skip = 0
        self.frames: list[list] = [["story", []]]   # [kind, lines]; kind: story cell txbx note
        self.paras: list[list] = []                 # [chunks, lines that follow it (text boxes)]
        self.tables: list[dict] = []
        self.fields: list[bool] = []                # True while in a field's instruction part
        self.instr = False
        self.in_t = False
        self.sdts: list[bool] = []                  # content control is showing its placeholder
        self.alts: list[bool] = []                  # mc:AlternateContent has had its Choice
        self.vml_alt = False
        self.notes: list[list[str]] = []
        self.refs: list[tuple[int, str, str, str]] = []   # (section, header|footer, type, rId)
        self.section = 0
        self.numbered = False
        self.error = ""

    # -- output helpers
    def _emit(self, s: str) -> None:
        if self.paras:
            if not self.instr:
                self.paras[-1][0].append(s)
        elif s:
            self.frames[-1][1].append(s)

    def _alt(self, *texts: str) -> None:
        seen = []
        for t in texts:
            t = " ".join(t.split())
            if t and t not in seen:
                seen.append(t)
        if seen:
            self._emit(f"\x01[image: {' - '.join(seen)}]\x01")     # spaced from its neighbours by _clean

    # -- expat callbacks
    def start(self, name: str, attrs: dict) -> None:
        if self.skip:
            self.skip += 1
            return
        n = self.names.get(name) or qn(self.names, name)
        parent = self.stack[-1] if self.stack else ""
        self.stack.append(n)
        if n not in _START:
            return
        if n in ("w:t", "m:t"):
            self.in_t = True
        elif n == "w:p":
            self.paras.append([[], []])
        elif n in ("w:tab", "w:ptab"):
            if parent == "w:r":
                self._emit("\t")
        elif n in ("w:br", "w:cr"):
            if parent == "w:r":
                self._emit("\n")
        elif n in _INLINE:
            self._emit(_INLINE[n])
        elif n == "w:sym":
            self._emit(_sym(_attr(attrs, "font"), _attr(attrs, "char")))
        elif n == "w:fldChar":
            t = _attr(attrs, "fldCharType")
            if t == "begin":
                self.fields.append(True)
            elif t == "separate" and self.fields:
                self.fields[-1] = False
            elif t == "end" and self.fields:
                self.fields.pop()
            self.instr = any(self.fields)
        elif n in _SKIP:
            if n == "w:del" and parent == "w:trPr" and self.tables and self.tables[-1]["row"] is not None:
                self.tables[-1]["row"]["deleted"] = True
            self.skip = 1
        elif n == "wp:docPr":
            self._alt(_attr(attrs, "title"), _attr(attrs, "descr"))
        elif n == "v:shape":
            alt = _attr(attrs, "alt")
            self.vml_alt = bool(alt.strip())
            self._alt(alt)
        elif n == "v:imagedata":
            if not self.vml_alt:
                self._alt(_attr(attrs, "title"))
        elif n == "w:txbxContent":
            self.frames.append(["txbx", []])
        elif n == "w:tbl":
            self.tables.append({"rows": [], "row": None})
        elif n == "w:tr":
            if self.tables:
                self.tables[-1]["row"] = {"cells": [], "after": [], "deleted": False}
        elif n == "w:tc":
            self.frames.append(["cell", []])
        elif n == "mc:AlternateContent":
            self.alts.append(False)
        elif n == "mc:Choice":
            if self.alts and self.alts[-1]:              # only the first Choice is read (ECMA-376 Part 3)
                self.skip = 1
            elif self.alts:
                self.alts[-1] = True
        elif n == "w:sdt":
            self.sdts.append(False)
        elif n == "w:showingPlcHdr":
            if self.sdts:
                self.sdts[-1] = True
        elif n == "w:sdtContent":
            if self.sdts and self.sdts[-1]:
                self.skip = 1
        elif n in ("w:footnote", "w:endnote", "w:comment"):
            if _attr(attrs, "type") in _NOTE_SEPARATORS:
                self.skip = 1
            else:
                self.frames.append(["note", []])
                self.fields, self.instr = [], False
        elif n in ("w:headerReference", "w:footerReference"):
            self.refs.append((self.section, n[2:8], _attr(attrs, "type") or "default", _attr(attrs, "id")))
        elif n == "w:sectPr":
            self.section += 1
        elif n == "w:numPr":
            self.numbered = True

    def end(self, name: str) -> None:
        if self.skip:
            self.skip -= 1
            if self.skip:
                return
            self.stack.pop()
            return
        n = self.stack.pop() if self.stack else ""
        if n not in _END:
            return
        if n in ("w:t", "m:t"):
            self.in_t = False
        elif n == "w:p":
            if not self.paras:
                return
            chunks, after = self.paras.pop()
            lines = self.frames[-1][1]
            lines.append("".join(chunks))
            lines.extend(after)
        elif n == "w:txbxContent":
            if len(self.frames) > 1:
                lines = self.frames.pop()[1]
                (self.paras[-1][1] if self.paras else self.frames[-1][1]).extend(lines)
        elif n == "w:tc":
            if len(self.frames) > 1 and self.tables and self.tables[-1]["row"] is not None:
                self.tables[-1]["row"]["cells"].append(self.frames.pop()[1])
        elif n == "w:tr":
            if self.tables and self.tables[-1]["row"] is not None:
                self.tables[-1]["rows"].append(self.tables[-1]["row"])
                self.tables[-1]["row"] = None
        elif n == "w:tbl":
            if not self.tables:
                return
            rows = _table_lines(self.tables.pop()["rows"])
            top = self.frames[-1]
            if top[0] == "cell":
                top[1].append(("table", rows))      # placed by the row that holds it (_table_lines)
            else:
                top[1].extend(rows)
        elif n == "w:sdt":
            if self.sdts:
                self.sdts.pop()
        elif n == "mc:AlternateContent":
            if self.alts:
                self.alts.pop()
        elif n in ("w:footnote", "w:endnote", "w:comment"):
            if len(self.frames) > 1:
                self.notes.append(self.frames.pop()[1])
        elif n == "v:shape":
            self.vml_alt = False

    def chars(self, data: str) -> None:
        if self.in_t and not self.skip and not self.instr and self.paras:
            self.paras[-1][0].append(data)

    def feed(self, data: bytes, ns: bool = True) -> "_Story":
        p = new_parser(ns)
        p.StartElementHandler = self.start
        p.EndElementHandler = self.end
        p.CharacterDataHandler = self.chars
        try:
            p.Parse(data, True)
        except ExpatError as e:
            if ns and e.code == _UNBOUND_PREFIX:          # "w:" used but never declared: read the names as written
                self.__init__()
                return self.feed(data, ns=False)
            self.error = f"XML error at line {e.lineno}: text after it is not read"
            while self.paras:                           # keep what was read before the error
                chunks, after = self.paras.pop()
                self.frames[-1][1].append("".join(chunks))
                self.frames[-1][1].extend(after)
            while len(self.frames) > 1:
                f = self.frames.pop()
                self.frames[-1][1].extend(x for x in f[1] if isinstance(x, str))
        if self.instr and not self.error:
            self.error = "a field code is never closed: the text after its start is not read"
        return self

    def lines(self) -> list[str]:
        return [x for x in self.frames[0][1] if isinstance(x, str)]


def _flat(cell: list) -> tuple[list[str], list[str]]:
    """A cell's own lines, and the rows of tables nested in it."""
    text, nested = [], []
    for x in cell:
        if isinstance(x, str):
            text.append(x)
        else:
            nested.extend(x[1])
    return text, nested


def _table_lines(rows: list[dict]) -> list[str]:
    out = []
    for row in rows:
        if row["deleted"]:
            continue
        cells = row["cells"]
        if len(cells) == 1:                                    # nothing to keep on one line with: keep the lines
            for x in cells[0]:
                if isinstance(x, str):
                    out.append(x)
                else:
                    out.extend(x[1])
            continue
        texts, nested = [], []
        for c in cells:
            t, sub = _flat(c)
            texts.append(" ".join(" ".join(t).split()))
            nested.extend(sub)
        if any(texts):
            out.append("\t".join(texts))
        out.extend(nested)
    return out


_ALT_GAP = re.compile(r" *\x01+ *")


def _clean(lines: list[str]) -> str:
    t = "\n".join(_ALT_GAP.sub(" ", ln.replace("\u00a0", " ")).strip(" ").rstrip() for ln in lines)
    return re.sub(r"\n{3,}", "\n\n", t).strip("\n")


_HF_ORDER = {"default": 0, "first": 1, "even": 2}
_LABELS = (("header", "Header:"), ("footer", "Footer:"), ("footnotes", "Footnotes:"), ("endnotes", "Endnotes:"),
           ("comments", "Comments:"))
_FALLBACK = {"header": r"word/header\d*\.xml", "footer": r"word/footer\d*\.xml", "footnotes": r"word/footnotes\.xml",
             "endnotes": r"word/endnotes\.xml", "comments": r"word/comments\.xml"}


def _deletions(data: bytes) -> list[str]:
    """Text of tracked deletions (w:delText, not inside w:moveFrom: moved text is read where it moved to), one line per
    paragraph that has any, in document order."""
    names: dict = {}
    out: list[str] = []
    cur: list[str] = []
    st = {"t": 0, "move": 0}

    def start(name, attrs):
        n = names.get(name) or qn(names, name)
        if n == "w:delText":
            st["t"] += 1
        elif n == "w:moveFrom":
            st["move"] += 1

    def end(name):
        n = names.get(name) or qn(names, name)
        if n == "w:delText":
            st["t"] -= 1
        elif n == "w:moveFrom":
            st["move"] -= 1
        elif n == "w:p" and cur:
            t = " ".join("".join(cur).split())
            if t:
                out.append(t)
            cur.clear()

    def chars(d):
        if st["t"] and not st["move"]:
            cur.append(d)

    for ns in (True, False):
        p = new_parser(ns)
        p.StartElementHandler, p.EndElementHandler, p.CharacterDataHandler = start, end, chars
        try:
            p.Parse(data, True)
            break
        except ExpatError as e:
            if ns and e.code == _UNBOUND_PREFIX:
                out.clear(); cur.clear(); st.update(t=0, move=0)
                continue
            break
    t = " ".join("".join(cur).split())
    if t:
        out.append(t)
    return out


def _num(name: str) -> int:
    d = re.findall(r"\d+", name.rsplit("/", 1)[-1])
    return int(d[-1]) if d else 0


def extract_docx(z: zipfile.ZipFile) -> tuple[list[Part], list[str], list[str]]:
    names = set(z.namelist())
    main = main_part(z, "word/document.xml")
    if main not in names:
        main = "word/document.xml"
    rels = read_rels(z, main)
    warnings, losses = [], []

    def story(member: str) -> _Story | None:
        if member not in names:
            return None
        s = _Story().feed(z.read(member))
        if s.error:
            warnings.append(f"{member}: {s.error}")
        return s

    body = story(main)
    parts = [Part("body", text=_clean(body.lines()))] if body else []
    if body and b"delText" in (raw := z.read(main)):
        dels = _deletions(raw)
        if dels:
            parts.append(Part("tracked_deletions", label="Tracked deletions:", text="\n".join(dels)))
    by_type: dict[str, list[str]] = {}
    for rid, typ, member in rels:
        by_type.setdefault(typ, []).append(member)
    for typ, rx in _FALLBACK.items():                         # a package without relationships: the usual names
        if typ not in by_type:
            by_type[typ] = sorted((n for n in names if re.fullmatch(rx, n)), key=_num)
    rid_member = {rid: member for rid, _, member in rels}
    for typ, label in _LABELS:
        if typ in ("header", "footer"):
            refs = sorted((sec, _HF_ORDER.get(t, 3), rid) for sec, kind, t, rid in (body.refs if body else []) if kind == typ)
            members = [rid_member[r] for _, _, r in refs if r in rid_member]
            members += sorted((m for m in by_type.get(typ, []) if m not in members), key=_num)   # not referenced
            texts = []
            for m in dict.fromkeys(members):
                s = story(m)
                t = _clean(s.lines()) if s else ""
                if t and t not in texts:
                    texts.append(t)
        else:
            texts = []
            for m in dict.fromkeys(by_type.get(typ, [])):
                s = story(m)
                for note in (s.notes if s else []):
                    t = _clean([x for x in note if isinstance(x, str)])
                    if t:
                        texts.append(t)
        if texts:
            parts.append(Part(typ, label=label, text="\n".join(texts)))
    if body and body.numbered:
        losses.append("list_numbers_not_read")
    if any(typ in ("chart", "diagramData") for _, typ, _ in rels):
        losses.append("charts_not_read")
    return parts, losses, warnings


SPEC = HandlerSpec(
    name="docx", version=3,
    accepts=Accepts(ext=(".docx",), mime=("application/vnd.openxmlformats-officedocument.wordprocessingml.document",),
                    sniff=lambda head, path: head[:2] == b"PK" and _has_member(path, "word/document.xml")),
    uses=("_ooxml",),
    captures=("body", "tables_as_rows", "headers", "footers", "footnotes", "endnotes", "comments", "image_alt_text",
              "tracked_changes", "text_boxes", "fields", "symbols", "content_controls"),
    losses={"list_numbers_not_read": "automatic list numbers and bullets (1., a), •) are not in the text; the items are",
            "charts_not_read": "text inside charts and SmartArt diagrams is not read"},
)


def extract(src: Input, ctx: Ctx) -> Result:
    with zipfile.ZipFile(src.path) as z:
        parts, losses, warnings = extract_docx(z)
    parts = [p for p in parts if p.text.strip()]
    if not parts:
        return Result([Part("body", text="")], "none", losses=losses, warnings=warnings)
    return Result(parts, "office", losses=losses, warnings=warnings)
