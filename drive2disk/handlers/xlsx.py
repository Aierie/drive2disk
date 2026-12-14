"""Spreadsheets (SpreadsheetML, ECMA-376 Part 1 section 18): Excel uploads and Google Sheets exported as xlsx.
Every cell as the spreadsheet displays it.

Output, one part per tab in workbook order ("Tab: <name>", "(hidden)" or "(very hidden)" for hidden tabs,
"(chart)" for a chart sheet), then one "Comments:" part:
- each row with a value is one line, cells joined by tabs at their column positions (empty rows are left out;
  a tab or line break inside a cell becomes a space so the row stays on one line);
- a cell shows what the spreadsheet displays: the number format applied to the stored number (handlers/_numfmt.py:
  15 significant digits, like Excel and Sheets), the cached result of a formula (never the formula), the text of a
  shared or inline string (rich-text runs joined, phonetic guides left out), TRUE/FALSE, error values (#N/A);
- a merged range shows its text once, in its top-left cell (values left in its other cells are not displayed);
- cells hidden from view stay searchable and say so: a row that is hidden ends with a "(hidden row)" cell, a row
  with values in hidden columns ends with "(hidden column D)" or "(hidden columns D, F)";
- after the rows: "Header: ..." and "Footer: ..." (print headers and footers, sections joined by tabs, a page number
  field as "[page]"), and "Formulas without cached values: B8, C9" when the file was saved without
  calculating them (library-written files), since there is nothing to display for those cells;
- comments: "<tab>!<cell>: <text>" from the threaded comments when the file has them (replies say "reply",
  resolved threads "(resolved)"), else the legacy notes, without Excel's "[Threaded comment] Your version of
  Excel..." preamble and without the author's name. Author names are never printed.

XML is read with expat; worksheets and the shared-string table are streamed from the zip, so memory is the text
plus the shared strings, not a DOM."""
from __future__ import annotations

import datetime as dt
import posixpath
import re
import xml.etree.ElementTree as ET
import xml.parsers.expat as expat
import zipfile
from urllib.parse import unquote

from core.types import Accepts, Ctx, HandlerSpec, Input, Part, Result
from handlers import _numfmt

SPEC = HandlerSpec(
    name="xlsx", version=2,
    accepts=Accepts(ext=(".xlsx", ".xlsm"), mime=("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",),
                    sniff=lambda head, path: head[:2] == b"PK" and _has_member(path, "xl/workbook.xml")),
    uses=("_numfmt",),
    captures=("cells_as_displayed", "number_formats", "formula_results", "all_tabs", "hidden_tabs", "hidden_cells",
              "merged_cells", "strings", "comments", "headers_footers", "date1904"),
    losses={"drawings_not_read": "text in charts, text boxes and shapes (drawings, chart sheets) is not read"},
)

_HF = {"oddHeader": "Header", "oddFooter": "Footer", "evenHeader": "Header (even pages)",
       "evenFooter": "Footer (even pages)", "firstHeader": "Header (first page)", "firstFooter": "Footer (first page)"}
_HF_FIELDS = {"P": "[page]", "N": "[pages]", "D": "[date]", "T": "[time]", "F": "[file]", "Z": "[path]",
              "G": "[picture]"}
_XESC = re.compile(r"_x([0-9A-Fa-f]{4})_")
_MAX_LISTED = 20


def _has_member(path: str, member: str) -> bool:
    try:
        with zipfile.ZipFile(path) as z:
            return member in z.namelist()
    except (zipfile.BadZipFile, OSError):
        return False


def _unx(s: str) -> str:
    """ST_Xstring escapes (_x000D_ is a carriage return, _x005F_ an underscore)."""
    return _XESC.sub(lambda m: chr(int(m.group(1), 16)), s) if "_x" in s else s


def _oneline(s: str) -> str:
    if "\t" in s or "\n" in s or "\r" in s:
        s = s.replace("\r\n", " ").replace("\n", " ").replace("\r", " ").replace("\t", " ")
    return s


_COLS: dict[str, int] = {}


def _col(letters: str) -> int:
    n = _COLS.get(letters)
    if n is None:
        n = 0
        for ch in letters.upper():
            n = n * 26 + ord(ch) - 64
        _COLS[letters] = n
    return n


def _col_name(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _split_ref(ref: str) -> tuple[int, int]:
    """'AB12' -> (row 12, column 28); either may be 0 when missing."""
    i = 0
    while i < len(ref) and ref[i].isalpha():
        i += 1
    return (int(ref[i:]) if ref[i:].isdigit() else 0), (_col(ref[:i]) if i else 0)


def _local(tag: str) -> str:
    return tag.rpartition("}")[2]


def _rid(attrib: dict) -> str:
    for k, v in attrib.items():
        if k.endswith("}id"):
            return v
    return ""


def _xml(z: zipfile.ZipFile, name: str):
    try:
        return ET.fromstring(z.read(name))
    except (KeyError, ET.ParseError):
        return None


def _resolve(base: str, target: str) -> str:
    target = unquote(target)
    if target.startswith("/"):
        return target[1:]
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), target))


def _rels(z: zipfile.ZipFile, part: str) -> dict[str, tuple[str, str]]:
    """{rId: (relationship type's last path segment, resolved part name)} for a part."""
    d, f = posixpath.split(part)
    root = _xml(z, posixpath.join(d, "_rels", f + ".rels"))
    out = {}
    if root is None:
        return out
    for r in root:
        if _local(r.tag) == "Relationship" and r.get("TargetMode") != "External":
            out[r.get("Id", "")] = (r.get("Type", "").rpartition("/")[2], _resolve(part, r.get("Target", "")))
    return out


def _quote_sheet(name: str) -> str:
    return name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", name) else "'" + name.replace("'", "''") + "'"


# ---------------------------------------------------------------------------------------------- workbook parts

class _Book:
    def __init__(self, z: zipfile.ZipFile):
        self.z = z
        self.warnings: list[str] = []
        self.losses: set[str] = set()
        names = set(z.namelist())
        self.names = names
        wb = "xl/workbook.xml"
        for _, (typ, target) in _rels(z, "").items() if "_rels/.rels" in names else []:
            if typ == "officeDocument" and target in names:
                wb = target
        self.wb_part = wb
        self.wb_rels = _rels(z, wb)
        root = _xml(z, wb)
        self.date1904 = False
        self.sheets: list[tuple[str, str, str, str]] = []           # (name, state, part, rel type)
        if root is not None:
            for el in root.iter():
                tag = _local(el.tag)
                if tag == "workbookPr":
                    self.date1904 = el.get("date1904", "").lower() in ("1", "true")
                elif tag == "sheet":
                    typ, part = self.wb_rels.get(_rid(el.attrib), ("", ""))
                    self.sheets.append((el.get("name", "?"), el.get("state", "visible"), part, typ))
        def num(n):
            m = re.search(r"(\d+)\.xml$", n)
            return int(m.group(1)) if m else 0
        files = sorted((n for n in names if re.fullmatch(r"xl/worksheets/[^/]+\.xml", n)), key=num)
        if not self.sheets:                                          # no workbook: the worksheets in name order
            self.sheets = [(n.rsplit("/", 1)[1][:-4], "visible", n, "worksheet") for n in files]
        elif files and not any(p in names for _, _, p, _ in self.sheets):
            # broken workbook relationships: the worksheets in name order, with the tab names if they pair up
            self.warnings.append("workbook relationships missing: worksheets read in file name order")
            if len(files) == len(self.sheets):
                self.sheets = [(nm, stt, f, "worksheet") for (nm, stt, _, _), f in zip(self.sheets, files)]
            else:
                self.sheets = [(n.rsplit("/", 1)[1][:-4], "visible", n, "worksheet") for n in files]
        part = {t: p for t, p in self.wb_rels.values()}
        self._styles(part.get("styles", "xl/styles.xml"))
        self.shared = self._shared(part.get("sharedStrings", "xl/sharedStrings.xml"))

    def _styles(self, part: str) -> None:
        custom: dict[int, str] = {}
        xfs: list[int] = []
        root = _xml(self.z, part) if part in self.names else None
        if root is not None:
            for el in root:
                tag = _local(el.tag)
                if tag == "numFmts":
                    for nf in el:
                        try:
                            custom[int(nf.get("numFmtId", ""))] = nf.get("formatCode", "General")
                        except ValueError:
                            pass
                elif tag == "cellXfs":
                    for xf in el:
                        try:
                            xfs.append(int(xf.get("numFmtId", "0")))
                        except ValueError:
                            xfs.append(0)
        unknown = set()
        self.codes: list[str] = []
        for fid in xfs:
            code = custom.get(fid) or _numfmt.builtin_code(fid)
            if code is None:
                unknown.add(fid)
                code = "General"
            self.codes.append(code)
        if not self.codes:
            self.codes = ["General"]
        # per style: None for General (the fast path), and the format to apply to strings, if it has a text section
        self.num_code = [None if c in ("General", "") else c for c in self.codes]
        self.text_code = [c if c not in ("General", "@", "") and _numfmt._compile(c).text is not None else None
                          for c in self.codes]
        if unknown:
            self.warnings.append(f"number format ids {sorted(unknown)} are not defined: shown as General")

    def _shared(self, part: str) -> list[str]:
        out: list[str] = []
        if part not in self.names:
            return out
        buf: list[str] = []
        st = {"t": False, "rph": 0}

        def start(name, attrs):
            if ":" in name:
                name = name.rpartition(":")[2]
            if name == "t":
                st["t"] = not st["rph"]
            elif name == "si":
                buf.clear()
            elif name == "rPh":
                st["rph"] += 1

        def end(name):
            if ":" in name:
                name = name.rpartition(":")[2]
            if name == "t":
                st["t"] = False
            elif name == "si":
                out.append(_oneline(_unx("".join(buf))))
            elif name == "rPh":
                st["rph"] -= 1

        def chars(data):
            if st["t"]:
                buf.append(data)

        p = expat.ParserCreate()
        p.buffer_text = True
        p.StartElementHandler, p.EndElementHandler, p.CharacterDataHandler = start, end, chars
        try:
            with self.z.open(part) as f:
                p.ParseFile(f)
        except expat.ExpatError as e:
            self.warnings.append(f"shared strings: {e}")
        return out


# ---------------------------------------------------------------------------------------------- worksheets

class _Sheet:
    """Streams one worksheet with expat and keeps only the rendered rows."""

    def __init__(self, book: _Book, name: str):
        self.book, self.name = book, name
        self.rows: list[tuple[int, str, str]] = []        # (row number, cells joined by tabs, note)
        self.hidden_cols: set[int] = set()
        self.merges: list[str] = []
        self.missing: list[str] = []
        self.hf: dict[str, str] = {}
        self.has_drawing = False
        self.cells = 0
        self.row_num = 0
        self.row_hidden = False
        self.row_cells: list[tuple[int, str]] = []
        self.col = 0
        self.ref = ""
        self.t = "n"
        self.s = 0
        self.has_f = self.has_v = False
        self.collect = False
        self.in_is = False
        self.rph = 0
        self.buf: list[str] = []
        self.v = ""
        self.inline = ""

    def parse(self, f) -> None:
        p = expat.ParserCreate()
        p.buffer_text = True
        p.StartElementHandler, p.EndElementHandler, p.CharacterDataHandler = self.start, self.end, self.chars
        p.ParseFile(f)
        if self.merges:
            self._apply_merges()

    def chars(self, data):
        if self.collect:
            self.buf.append(data)

    def start(self, name, attrs):
        if ":" in name:
            name = name.rpartition(":")[2]
        if name == "c":
            ref = attrs.get("r")
            if ref:
                self.ref = ref
                letters = ref.rstrip("0123456789")
                self.col = _COLS.get(letters) or (_col(letters) if letters else self.col + 1)
            else:
                self.col += 1
                self.ref = f"{_col_name(self.col)}{self.row_num}"
            self.t = attrs.get("t", "n")
            s = attrs.get("s")
            self.s = int(s) if s else 0
            self.has_f = self.has_v = False
            self.buf = []
            self.inline = ""
        elif name == "v":
            self.collect = True
            self.buf = []
        elif name == "f":
            self.has_f = True
        elif name == "row":
            r = attrs.get("r")
            self.row_num = int(r) if r else self.row_num + 1
            self.row_hidden = attrs.get("hidden") in ("1", "true")
            self.row_cells = []
            self.col = 0
        elif name == "t":
            self.collect = self.in_is and not self.rph
        elif name == "is":
            self.in_is = True
            self.buf = []
        elif name == "rPh":
            self.rph += 1
        elif name == "col":
            if attrs.get("hidden") in ("1", "true"):
                try:
                    lo, hi = int(attrs.get("min", "0")), int(attrs.get("max", "0"))
                except ValueError:
                    return
                self.hidden_cols.update(range(lo, min(hi, 16384) + 1))
        elif name == "mergeCell":
            self.merges.append(attrs.get("ref", ""))
        elif name in _HF:
            self.collect = True
            self.buf = []
        elif name == "drawing":
            self.has_drawing = True

    def end(self, name):
        if ":" in name:
            name = name.rpartition(":")[2]
        if name == "c":
            self._cell()
        elif name == "v":
            self.collect = False
            self.has_v = True
            self.v = "".join(self.buf)
        elif name == "row":
            self._row()
        elif name == "t":
            if self.in_is:
                self.collect = False
        elif name == "is":
            self.in_is = False
            self.inline = "".join(self.buf)
        elif name == "rPh":
            self.rph -= 1
        elif name in _HF:
            self.collect = False
            self.hf[name] = "".join(self.buf)

    def _cell(self):
        t, b = self.t, self.book
        has_v = self.has_v and self.v != ""
        txt = ""
        if t == "s":
            if has_v:
                try:
                    txt = b.shared[int(self.v)]
                except (ValueError, IndexError):
                    txt = ""
                if txt and self.s < len(b.text_code) and b.text_code[self.s]:
                    txt = _numfmt.format_text(txt, b.text_code[self.s])
        elif t == "inlineStr":
            txt = _oneline(_unx(self.inline or self.v))
            if txt and self.s < len(b.text_code) and b.text_code[self.s]:
                txt = _numfmt.format_text(txt, b.text_code[self.s])
            has_v = True
        elif t == "str":
            txt = _oneline(_unx(self.v)) if self.has_v else ""
            if txt and self.s < len(b.text_code) and b.text_code[self.s]:
                txt = _numfmt.format_text(txt, b.text_code[self.s])
            has_v = self.has_v                                 # an empty string is a cached result
        elif t == "b":
            txt = ("TRUE" if self.v.strip() in ("1", "true") else "FALSE") if has_v else ""
        elif t == "e":
            txt = self.v.strip()
        elif has_v:
            code = b.num_code[self.s] if self.s < len(b.num_code) else None
            if t == "d":
                txt = self._iso(self.v.strip(), code)
            else:
                try:
                    x = float(self.v)
                except ValueError:
                    txt = _oneline(self.v.strip())
                else:
                    txt = _numfmt.general(x) if code is None else _numfmt.format_number(x, code, b.date1904)
        if self.has_f and not has_v:
            self.missing.append(self.ref)
        if txt:
            self.cells += 1
            self.row_cells.append((self.col, txt))

    def _iso(self, v: str, code: str | None) -> str:
        """t="d": an ISO 8601 date-time; shown under the cell's format (as is when the format is General)."""
        if code is None:
            return v
        try:
            d = dt.datetime.fromisoformat(v.rstrip("Z"))
        except ValueError:
            return v
        base = dt.datetime(1904, 1, 1) if self.book.date1904 else dt.datetime(1899, 12, 30)
        serial = (d - base).total_seconds() / 86400
        if not self.book.date1904 and serial < 61:
            serial -= 1 if serial >= 1 else 0
        return _numfmt.format_number(serial, code, self.book.date1904)

    def _row(self):
        cells = self.row_cells
        if not cells:
            return
        if any(cells[i][0] <= cells[i - 1][0] for i in range(1, len(cells))):
            cells = sorted(dict(cells).items())
        vals = [""] * cells[-1][0]
        for c, txt in cells:
            vals[c - 1] = txt
        r = self._render(vals, self.row_hidden)
        if r:
            self.rows.append((self.row_num, r[0], r[1]))

    def _render(self, vals: list[str], hidden_row: bool):
        while vals and not vals[-1]:
            vals.pop()
        if not vals:
            return None
        note = ""
        if hidden_row:
            note = "(hidden row)"
        elif self.hidden_cols:
            hc = [_col_name(i + 1) for i, v in enumerate(vals) if v and (i + 1) in self.hidden_cols]
            if hc:
                note = f"(hidden column {hc[0]})" if len(hc) == 1 else f"(hidden columns {', '.join(hc)})"
        return "\t".join(vals), note

    def _apply_merges(self):
        """Only the top-left cell of a merged range is displayed."""
        blank: dict[int, set[int]] = {}
        present = {r[0] for r in self.rows}
        for ref in self.merges:
            a, _, b = ref.partition(":")
            (r1, c1), (r2, c2) = _split_ref(a), _split_ref(b or a)
            if not (r1 and c1 and r2 and c2):
                continue
            for r in present:
                if r1 <= r <= r2:
                    cols = blank.setdefault(r, set())
                    cols.update(c for c in range(c1, min(c2, 16384) + 1) if (r, c) != (r1, c1))
        if not blank:
            return
        out = []
        for num, line, note in self.rows:
            if num in blank:
                vals = line.split("\t")
                if any(vals[c - 1] for c in blank[num] if c <= len(vals)):
                    for c in blank[num]:
                        if c <= len(vals):
                            vals[c - 1] = ""
                    r = self._render(vals, note == "(hidden row)")
                    if not r:
                        continue
                    line, note = r
            out.append((num, line, note))
        self.rows = out

    def text(self) -> str:
        rows = self.rows
        if any(rows[i][0] < rows[i - 1][0] for i in range(1, len(rows))):
            rows = sorted(rows, key=lambda r: r[0])
        lines = [f"{line}\t{note}" if note else line for _, line, note in rows]
        for key, label in _HF.items():
            if key in self.hf:
                t = _hf_text(self.hf[key], self.name)
                if t and not (key.startswith(("even", "first")) and t == _hf_text(self.hf.get("odd" + key[-6:], ""), self.name)):
                    lines.append(f"{label}: {t}")
        if self.missing:
            more = len(self.missing) - _MAX_LISTED
            lines.append("Formulas without cached values: " + ", ".join(self.missing[:_MAX_LISTED])
                         + (f" and {more} more" if more > 0 else ""))
        return "\n".join(lines)


def _hf_text(s: str, sheet: str) -> str:
    """Header/footer text (18.3.1.39): &L &C &R sections joined by a tab; formatting codes dropped; &A is the tab's
    name, && an ampersand; fields that change per page or print say what they are: [page], [pages], [date]..."""
    secs, cur, i, n = [], [], 0, len(s)
    while i < n:
        c = s[i]
        if c != "&":
            cur.append(c); i += 1
            continue
        nx = s[i + 1:i + 2]
        i += 2
        if nx == "&":
            cur.append("&")
        elif nx in ("L", "C", "R"):
            secs.append("".join(cur)); cur = []
        elif nx == "A":
            cur.append(sheet)
        elif nx in _HF_FIELDS:
            cur.append(_HF_FIELDS[nx])
        elif nx == '"':
            j = s.find('"', i)
            i = n if j < 0 else j + 1
        elif nx.isdigit():
            while i < n and s[i].isdigit():
                i += 1
        elif nx == "K":
            i += 6 if re.match(r"[0-9A-Fa-f]{6}", s[i:i + 6]) else 5
        # B I U E S X Y O H: formatting
    secs.append("".join(cur))
    return "\t".join(" ".join(x.split()) for x in secs if x.strip())


# ---------------------------------------------------------------------------------------------- comments

def _plain(el) -> str:
    """Text of a comment <text> element: its runs, without phonetic guides."""
    out = []

    def walk(e, rph=False):
        tag = _local(e.tag)
        rph = rph or tag == "rPh"
        if tag == "t" and not rph and e.text:
            out.append(e.text)
        for ch in e:
            walk(ch, rph)
    walk(el)
    return _unx("".join(out))


_BOILER = re.compile(r"\A\s*\[Threaded comment\].*?(?:^\s*Comment:\s*$)(.*)\Z", re.S | re.M)


def _comments(book: _Book, name: str, part: str, rels: dict) -> list[str]:
    z = book.z
    out: list[str] = []
    sheet = _quote_sheet(name)
    threaded_refs = set()
    for typ, target in rels.values():
        if typ == "threadedComment" and target in book.names:
            root = _xml(z, target)
            if root is None:
                continue
            for el in root:
                if _local(el.tag) != "threadedComment":
                    continue
                ref = el.get("ref", "")
                threaded_refs.add(ref)
                txt = next((" ".join(_unx(t.text or "").split()) for t in el if _local(t.tag) == "text"), "")
                if not txt:
                    continue
                if el.get("parentId"):
                    out.append(f"{sheet}!{ref} reply: {txt}")
                else:
                    done = " (resolved)" if el.get("done") in ("1", "true") else ""
                    out.append(f"{sheet}!{ref}{done}: {txt}")
    for typ, target in rels.values():
        if typ != "comments" or target not in book.names:
            continue
        root = _xml(z, target)
        if root is None:
            continue
        authors = [a.text or "" for el in root if _local(el.tag) == "authors" for a in el]
        for el in root.iter():
            if _local(el.tag) != "comment":
                continue
            ref = el.get("ref", "")
            if ref in threaded_refs:                    # the legacy copy of a threaded comment
                continue
            body = next((_plain(t) for t in el if _local(t.tag) == "text"), "")
            m = _BOILER.match(body)
            if m:                                        # threaded comment copy without its threaded part
                pieces = re.split(r"^\s*Repl(?:y|ies):\s*$", m.group(1), flags=re.M)
                for k, piece in enumerate(pieces):
                    txt = " ".join(piece.split())
                    if txt:
                        out.append(f"{sheet}!{ref}{' reply' if k else ''}: {txt}")
                continue
            try:
                author = authors[int(el.get("authorId", "-1"))].strip()
            except (ValueError, IndexError):
                author = ""
            if author and body.lstrip().startswith(author + ":"):   # Excel starts a note with "Author:"
                body = body.lstrip()[len(author) + 1:]
            txt = " ".join(body.split())
            if txt:
                out.append(f"{sheet}!{ref}: {txt}")
    return out


def _drawing_has_objects(book: _Book, part: str) -> bool:
    try:
        data = book.z.read(part)
    except KeyError:
        return False
    return any(t in data for t in (b"twoCellAnchor", b"oneCellAnchor", b"absoluteAnchor"))


# ---------------------------------------------------------------------------------------------- entry point

def extract(src: Input, ctx: Ctx) -> Result:
    try:
        z = zipfile.ZipFile(src.path)
    except (zipfile.BadZipFile, OSError) as e:
        return Result([], "none", warnings=[f"not a readable xlsx: {e}"])
    _numfmt.format_number.fallbacks = 0
    with z:
        book = _Book(z)
        parts: list[Part] = []
        comments: list[str] = []
        cells = 0
        for name, state, part, typ in book.sheets:
            label = f"Tab: {name}"
            if state == "hidden":
                label += " (hidden)"
            elif state == "veryHidden":
                label += " (very hidden)"
            if typ == "chartsheet":
                book.losses.add("drawings_not_read")
                parts.append(Part("tab", label + " (chart)", "", {"state": state}))
                continue
            if part not in book.names:
                book.warnings.append(f"tab {name!r}: part {part!r} is missing")
                continue
            sh = _Sheet(book, name)
            try:
                with z.open(part) as f:
                    sh.parse(f)
            except expat.ExpatError as e:
                book.warnings.append(f"tab {name!r}: {e}; text up to the error kept")
            rels = _rels(z, part)
            if sh.has_drawing and any(t == "drawing" and _drawing_has_objects(book, p) for t, p in rels.values()):
                book.losses.add("drawings_not_read")
            if sh.missing:
                book.warnings.append(f"tab {name!r}: {len(sh.missing)} formulas have no cached value")
            cells += sh.cells
            parts.append(Part("tab", label, sh.text(), {"state": state, "rows": len(sh.rows)}))
            comments += _comments(book, name, part, rels)
        if comments:
            parts.append(Part("comments", "Comments:", "\n".join(comments)))
    if _numfmt.format_number.fallbacks:
        book.warnings.append(f"{_numfmt.format_number.fallbacks} numbers shown as General (format not rendered)")
        _numfmt.format_number.fallbacks = 0
    return Result(parts, "office" if parts else "none", losses=sorted(book.losses), warnings=book.warnings,
                  stats={"tabs": len(book.sheets), "cells": cells})
