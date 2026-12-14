"""Delimited text: CSV (Google Sheets' csv export, Excel "CSV", "CSV UTF-8" and "Unicode text"), TSV.

Each record is one line, cells joined by a tab (the convention of xlsx and every table), as displayed: the csv
quoting is removed, so Google's "5,560.69" reads 5,560.69 and a grep for the amount matches. A line break
inside a quoted cell becomes a space (the row stays a row); trailing empty cells and empty rows are dropped, as
the xlsx handler drops them, so a Sheet's csv export and its first tab in xlsx give the same rows.

Delimiter: tab for .tsv/.tab; otherwise the candidate among , ; tab | that splits the first 50 records into the
most consistent number of fields (more than one), ties to the comma; Excel's "sep=;" first line is obeyed
and dropped. This is csv.Sniffer's idea made deterministic: Sniffer guesses wrongly on short files and on
cells with a comma inside quotes. Encodings as
plaintext (handlers/_text.py): UTF-8 with or without BOM, UTF-16 with BOM (Excel "Unicode text"), cp1252.
A file the csv module cannot parse (a cell over its size limit) is kept as plain text, with a warning.
"""
from __future__ import annotations

import csv
import io
from collections import Counter

from core.types import Accepts, Ctx, HandlerSpec, Input, Part, Result
from handlers import _text

_DELIMS = (",", ";", "\t", "|")
SAMPLE_RECORDS = 50


def _records(text: str, delim: str, limit: int | None = None) -> list[list[str]]:
    out = []
    for row in csv.reader(io.StringIO(text), delimiter=delim, quotechar='"', doublequote=True, strict=False):
        out.append(row)
        if limit and len(out) >= limit:
            break
    return out


def sniff_delimiter(text: str) -> str:
    best, best_score = ",", 0.0
    for d in _DELIMS:
        if d not in text[:65536]:
            continue
        try:
            rows = [r for r in _records(text[:65536], d, SAMPLE_RECORDS) if any(c.strip() for c in r)]
        except csv.Error:
            continue
        if not rows:
            continue
        width, n = Counter(len(r) for r in rows).most_common(1)[0]
        if width < 2:
            continue
        score = n / len(rows) + (0.001 * min(width, 50))     # consistency first, then more columns
        if score > best_score + 1e-9:
            best, best_score = d, score
    return best


def rows_to_text(rows: list[list[str]]) -> str:
    lines = []
    for row in rows:
        cells = [" ".join(c.split("\n")).replace("\t", " ").strip() for c in row]
        while cells and not cells[-1]:
            cells.pop()
        if cells:
            lines.append("\t".join(cells))
    return "\n".join(lines)


SPEC = HandlerSpec(
    name="csv", version=1, uses=("_text",),
    accepts=Accepts(ext=(".csv", ".tsv", ".tab"), mime=("text/csv", "text/tab-separated-values")),
    captures=("cells_as_displayed", "rows_on_one_line", "delimiter", "encoding"),
    losses={"first_tab_only": "a csv holds one sheet: Google's csv export of a Sheet has its first tab only, "
                              "no hidden tabs, no comments (read the xlsx export for those)"})


def extract(src: Input, ctx: Ctx) -> Result:
    raw, enc = _text.decode(open(src.path, "rb").read())
    text = _text.normalize(raw)
    stats = _text.stats(enc)
    first, _, rest = text.partition("\n")
    if len(first) == 5 and first.lower().startswith("sep="):      # Excel's delimiter hint line
        delim, text = first[4], rest
    elif src.ext in (".tsv", ".tab"):
        delim = "\t"
    else:
        delim = sniff_delimiter(text)
    if delim != ",":
        stats["delimiter"] = delim
    try:
        body = rows_to_text(_records(text, delim))
    except csv.Error as e:
        return Result([Part("body", text=text)], "plain", warnings=[f"csv not parsed ({e}); kept as plain text"],
                      stats=stats)
    return Result([Part("body", text=body)], "plain", stats=stats)
