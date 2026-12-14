"""Markdown (uploads, and Google Docs' md export, a fallback rendition of a Doc).

What is changed, and why (searchability; nothing a reader needs is removed):
- Pictures: Google embeds each as a base64 data URI, inline or as a reference definition at the bottom
  ("[image1]: <data:image/png;base64,...>"): thousands of characters of noise. The picture becomes
  "[image: alt]" and the definition goes. Pictures with ordinary URLs: the reference becomes "[image: alt]",
  the definition (a URL, searchable) stays.
- Backslash escapes are removed outside code: Google escapes punctuation that could be read as markup, e.g.
  "Invoice \\#: INV-726400", "(revision 2\\)", "PO-24894 \\- REVISION 2". A grep for "Invoice #" or "2)" must
  match. Measured on 610 Google md exports of the synthetic corpus: 149 files, 193 escapes (162 "\\-", 22 "\\#",
  9 "\\)"); after unescaping, the same lines read as in the Doc's txt export.
- Emphasis markers are removed when they wrap text by CommonMark's flanking rules ("**5,560.69**" ->
  "5,560.69", "*draft*" -> "draft"), so a phrase that crosses bold text matches. Intraword underscores
  (snake_case, file_names) and lone or spaced asterisks ("2 * 3") are left alone. None of the 610 exports has
  emphasis; Google writes headings as "# **Heading**".
- A table's delimiter row ("| :---- | ----: |") goes; rows stay as written, one line each with their pipes.
- Trailing spaces and a trailing backslash (hard line breaks) are removed from each line.
Kept as written: headings' "#", list markers, links "[text](url)" (the URL is searchable), footnotes "[^1]",
HTML, and everything inside code spans and fenced code blocks.
"""
from __future__ import annotations

import re

from core.types import Accepts, Ctx, HandlerSpec, Input, Part, Result
from handlers import _text

_MD_IMG_DEF = re.compile(r"^ {0,3}\[[^\]]+\]:[ \t]*<?data:image/[^>\s]*>?(?:[ \t]+\"([^\"]*)\")?[ \t]*$", re.M)
_MD_IMG_INLINE = re.compile(r"!\[([^\]]*)\]\(\s*<?data:image/[^)\s>]*>?(?:\s+\"[^\"]*\")?\s*\)")
_MD_IMG_REF = re.compile(r"!\[([^\]]*)\]\[[^\]]*\]")

_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_PUNCT = r"""!"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~"""
_ESCAPE = re.compile(r"\\([" + _PUNCT + r"])")
_CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)")
_LINK_DEST = re.compile(r"\]\([^)\s]*(?:\s+\"[^\"]*\")?\)|<[a-zA-Z][a-zA-Z0-9+.-]*:[^>\s]*>")
_STRONG = re.compile(r"(?<![\w*\\])(\*\*|__)(?=\S)(.+?)(?<=\S)\1(?![\w*])")
_EM_STAR = re.compile(r"(?<![\w*\\])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![\w*])")
_EM_UNDER = re.compile(r"(?<![\w\\])_(?=[^\s_])(.+?)(?<=[^\s_])_(?![\w])")
_TABLE_DELIM = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$")
_MASK = "\x00{}\x00"
_UNMASK = re.compile("\x00(\\d+)\x00")


def clean_images(t: str) -> str:
    t = _MD_IMG_DEF.sub("", t)
    t = _MD_IMG_INLINE.sub(lambda m: f"[image: {m.group(1)}]" if m.group(1) else "[image]", t)
    return _MD_IMG_REF.sub(lambda m: f"[image: {m.group(1)}]" if m.group(1) else "[image]", t)


def _clean_line(line: str) -> str:
    saved: list[str] = []

    def keep(s: str) -> str:
        saved.append(s)
        return _MASK.format(len(saved) - 1)

    line = _CODE_SPAN.sub(lambda m: keep(m.group(0)), line)
    line = _LINK_DEST.sub(lambda m: keep(m.group(0)), line)
    line = _ESCAPE.sub(lambda m: keep(m.group(1)), line)          # an escaped * is text, not emphasis
    for rx in (_STRONG, _EM_STAR, _EM_UNDER, _STRONG):
        line = rx.sub(lambda m: m.group(m.lastindex), line)
    while _UNMASK.search(line):
        line = _UNMASK.sub(lambda m: saved[int(m.group(1))], line)
    return line


def clean_markdown(t: str) -> str:
    if "data:image/" in t or "![" in t:
        t = clean_images(t)
    out, fence, prev = [], None, ""
    for line in t.split("\n"):
        m = _FENCE.match(line)
        if fence:
            out.append(line)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line[m.end():].strip():
                fence = None
            prev = line
            continue
        if m:
            fence = m.group(1)
            out.append(line)
            prev = line
            continue
        if _TABLE_DELIM.match(line) and prev.lstrip().startswith("|") and "-" in line:
            prev = line
            continue
        prev = line
        line = line.rstrip(" \t")
        if line.endswith("\\") and not line.endswith("\\\\"):
            line = line[:-1].rstrip(" \t")
        out.append(_clean_line(line) if ("\\" in line or "*" in line or "_" in line) else line)
    return "\n".join(out).rstrip() + "\n"


SPEC = HandlerSpec(
    name="markdown", version=2, uses=("_text",),
    accepts=Accepts(ext=(".md", ".markdown"), mime=("text/markdown",)),
    captures=("text", "image_alt_text", "unescaped", "emphasis_removed"))


def extract(src: Input, ctx: Ctx) -> Result:
    t, enc = _text.decode(open(src.path, "rb").read())
    t = clean_markdown(_text.normalize(t))
    return Result([Part("body", text=t)], "plain", stats=_text.stats(enc))
