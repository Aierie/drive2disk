"""HTML pages (uploads, Google Docs' "Web page" export, saved e-mails): text as a browser shows it, by
handlers/_html.py on the standard library's html.parser. Table rows stay on one line, cells tab-joined; the
title is the first line; picture alt text is kept as "[image: ...]"; scripts, styles and the head are dropped.
Encoding: BOM, then <meta charset>, then the detection of handlers/_text.py.

Files whose name has no extension (or an unknown one) are claimed by content when they start with a doctype or
an <html> element. Google Docs' html export is a zip (the page plus images/); the zip is a container, read by
whoever unpacks it, and this handler reads the page.
"""
from __future__ import annotations

import os
import re

from core.types import Accepts, Ctx, HandlerSpec, Input, Part, Result
from handlers import _html, _text

_HTML_EXT = (".html", ".htm", ".xhtml")
_SNIFF = re.compile(rb"^(?:\xef\xbb\xbf)?\s*(?:<!--.*?-->\s*)*<(?:!doctype\s+html|html[\s>])", re.I | re.S)
_TEXT_EXT = (".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".log", ".yaml", ".yml", ".svg", ".eml", ".rtf")


def _sniff(head: bytes, path: str) -> bool:
    ext = os.path.splitext(path)[1].lower()
    return ext not in _TEXT_EXT and _SNIFF.match(head) is not None


SPEC = HandlerSpec(
    name="html", version=2, uses=("_html", "_text"),
    accepts=Accepts(ext=_HTML_EXT, mime=("text/html", "application/xhtml+xml"), sniff=_sniff),
    captures=("text", "title", "tables_as_rows", "image_alt_text", "entities"),
    losses={"link_targets": "link URLs are not written, only the link text (Google wraps them in redirects with "
                            "timestamps)",
            "images_not_read": "pictures are not OCRed; only their alt text is kept"})


def extract(src: Input, ctx: Ctx) -> Result:
    markup, enc = _html.decode_html(open(src.path, "rb").read())
    text = _html.html_to_text(markup)
    return Result([Part("body", text=text)], "plain", stats=_text.stats(enc))
