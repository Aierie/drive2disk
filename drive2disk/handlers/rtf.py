"""Rich Text Format (WordPad, TextEdit, Word "Rich Text", Google Docs' rtf download): the text, without control
words. Before this handler, .rtf was read by plaintext as raw markup ("{\\fonttbl...", "caf\\'e9").

A small RTF 1.9 reader: groups and destinations; font, colour, style and list tables, document info, pictures,
objects, fields' instructions and every "{\\*\\dest ...}" are skipped; headers and footers, footnotes and field
results are text; headers, footers and footnotes follow the body under "Header:", "Footer:" and "Footnotes:"
as the docx handler writes them. \\par and \\line end a line, \\tab is a tab; in a table \\cell is a tab and
\\row ends the line, so a table row is one line with tab-joined cells (paragraphs in one cell are joined by a
space).
Characters: \\'hh in the document's code page (\\ansicpg, else Windows-1252), \\uN with its \\ucN fallback skipped,
and the named characters (\\emdash, \\lquote, ...); a no-break space (\\~) becomes a space and runs of spaces
collapse, so "Total: 5,560.69" matches.
"""
from __future__ import annotations

import codecs
import re

from core.types import Accepts, Ctx, HandlerSpec, Input, Part, Result

_TOKEN = re.compile(rb"\\([a-zA-Z]{1,32})(-?\d{1,10})? ?|\\'([0-9a-fA-F]{2})|\\([^a-zA-Z])|([{}])|[\r\n]+|([^\\{}\r\n]+)")
_SKIP_DEST = {b"fonttbl", b"colortbl", b"stylesheet", b"info", b"pict", b"object", b"fldinst", b"listtable",
              b"listoverridetable", b"revtbl", b"rsidtbl", b"generator", b"xmlnstbl", b"themedata", b"colorschememapping",
              b"latentstyles", b"datastore", b"filetbl", b"mmathPr", b"pgdsctbl", b"bkmkstart", b"bkmkend",
              b"datafield", b"falt", b"panose", b"objdata", b"blipuid", b"shpinst", b"nonshppict", b"template",
              b"title", b"author", b"operator", b"company", b"keywords", b"comment", b"doccomm", b"subject"}
_CHARS = {b"par": "\n", b"line": "\n", b"sect": "\n", b"page": "\n", b"tab": "\t", b"emdash": "\u2014",
          b"endash": "\u2013", b"lquote": "\u2018", b"rquote": "\u2019", b"ldblquote": "\u201c",
          b"rdblquote": "\u201d", b"bullet": "\u2022", b"emspace": " ", b"enspace": " ", b"qmspace": " "}
_SYMBOLS = {b"~": "\u00a0", b"-": "", b"_": "\u2011", b"\\": "\\", b"{": "{", b"}": "}", b"\n": "\n", b"\r": "\n"}


_TARGETS = {b"header": "Header:", b"headerl": "Header:", b"headerr": "Header:", b"headerf": "Header:",
            b"footer": "Footer:", b"footerl": "Footer:", b"footerr": "Footer:", b"footerf": "Footer:",
            b"footnote": "Footnotes:"}


def _tidy(chunks: list[str]) -> str:
    lines = [re.sub(r"[ \u00a0]+", " ", ln).strip(" ") for ln in "".join(chunks).split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n")


def rtf_to_text(data: bytes) -> str:
    """Body text, then "Header:", "Footer:" and "Footnotes:" sections (as the docx handler writes them)."""
    codepage = "cp1252"
    outs: dict[str, list[str]] = {"": []}
    target = ""                                   # "" the body, else the label of the section being read
    stack: list[tuple[bool, int, str]] = []
    skip, uc, pending_skip = False, 1, 0          # skipping this group; \uc fallback length; fallback chars to drop
    star = False                                  # the last token was \*: the next control word names a destination
    in_cell = False
    raw = bytearray()                             # \'hh bytes waiting to be decoded together (multi-byte code pages)

    for m in _TOKEN.finditer(data):
        word, arg, hexb, sym, brace, text = m.groups()
        out = outs[target]
        if hexb is None and raw:
            out.append(raw.decode(codepage, "replace"))
            raw.clear()
        if pending_skip and (hexb or text is not None or sym):
            if text is not None:
                n = min(pending_skip, len(text))
                pending_skip -= n
                text = text[n:]
                if not text:
                    continue
            else:
                pending_skip -= 1
                continue
        if brace == b"{":
            stack.append((skip, uc, target))
            star = False
        elif brace == b"}":
            skip, uc, target = stack.pop() if stack else (False, 1, "")
            star = False
        elif skip:
            continue
        elif word is not None:
            if star or word in _SKIP_DEST:
                skip, star = True, False
                continue
            if word in _TARGETS:
                target = _TARGETS[word]
                outs.setdefault(target, [])
                if outs[target]:
                    outs[target].append("\n")
            elif word == b"ansicpg" and arg:
                try:
                    codepage = codecs.lookup(f"cp{int(arg)}").name
                except LookupError:
                    pass
            elif word == b"uc" and arg:
                uc = int(arg)
            elif word == b"u" and arg:
                n = int(arg)
                out.append(chr(n + 65536 if n < 0 else n))
                pending_skip = uc
            elif word == b"intbl":
                in_cell = True
            elif word == b"pard":
                in_cell = False
            elif word == b"cell" or word == b"nestcell":
                out.append("\t")
            elif word == b"row" or word == b"nestrow":
                while out and out[-1] in ("\t", " "):
                    out.pop()
                out.append("\n")
                in_cell = False
            elif word == b"par" and in_cell:
                out.append(" ")
            elif word in _CHARS:
                out.append(_CHARS[word])
        elif sym is not None:
            if sym == b"*":
                star = True
            elif sym in _SYMBOLS:
                out.append(_SYMBOLS[sym])
        elif hexb is not None:
            raw.append(int(hexb, 16))
        elif text is not None:
            out.append(text.decode(codepage, "replace"))
    if raw:
        outs[target].append(raw.decode(codepage, "replace"))
    blocks = [_tidy(outs.pop(""))]
    for label in ("Header:", "Footer:", "Footnotes:"):
        t = _tidy(outs.get(label, []))
        if t:
            blocks.append(f"{label}\n{t}")
    return "\n\n".join(b for b in blocks if b)


SPEC = HandlerSpec(
    name="rtf", version=1,
    accepts=Accepts(ext=(".rtf",), mime=("application/rtf", "text/rtf"),
                    sniff=lambda head, path: head.startswith(b"{\\rtf")),
    captures=("text", "tables_as_rows", "characters", "header_footer"),
    losses={"pictures_not_read": "pictures and embedded objects are skipped (not OCRed, no alt text)"})


def extract(src: Input, ctx: Ctx) -> Result:
    return Result([Part("body", text=rtf_to_text(open(src.path, "rb").read()))], "plain")
