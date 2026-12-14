"""E-mail messages (.eml, RFC 5322 with MIME), read with the standard library's email package.

Text: the headers Subject, From, To, Cc, Date (decoded from RFC 2047; names and addresses are search terms),
a blank line, then the body. Quoted-printable and base64 are decoded and each part's charset is honoured
(handlers/_text.py decides when it is missing or wrong). multipart/alternative: the text/plain version, unless
it is much shorter than the HTML one (a "view this in your browser" stub), then the HTML converted by
handlers/_html.py; never both (the same words twice). text/html alone goes through _html as well.

Attachments: each is a part labelled "Attachment: <name> (<type>, <size> bytes)". Text attachments (text/*:
plain, csv, html; and attached messages, message/rfc822, read recursively) have their text under the label;
binary attachments (PDF, Office, pictures) are listed by name only (loss attachments_not_read).
"""
from __future__ import annotations

import email
import email.header
import email.policy
from email.message import Message

from core.types import Accepts, Ctx, HandlerSpec, Input, Part, Result
from handlers import _html, _text

HEADERS = ("Subject", "From", "To", "Cc", "Date")
PLAIN_MIN_SHARE = 0.3       # a text/plain alternative shorter than this share of the HTML text is a stub
BINARY_RATIO = 0.02         # as plaintext: a "text" part this full of control characters is binary, not indexed
MAX_DEPTH = 5               # attached messages inside attached messages


def _header(msg: Message, name: str) -> str:
    try:
        v = msg.get(name)
        v = "" if v is None else str(v)
    except Exception:                                   # malformed header: raw value, RFC 2047 decoded leniently
        raw = msg.get_all(name, failobj=[""])[0] if hasattr(msg, "get_all") else ""
        try:
            v = str(email.header.make_header(email.header.decode_header(str(raw))))
        except Exception:
            v = str(raw)
    return " ".join(v.split())


def _part_text(part: Message) -> str:
    payload = part.get_payload(decode=True) or b""
    text, _ = _text.decode_declared(payload, part.get_content_charset())
    if _text.control_ratio(text) > BINARY_RATIO:        # binary bytes under a text type (or not an e-mail at all)
        return ""
    text = _text.normalize(text)
    if part.get_content_type() == "text/html":
        return _html.html_to_text(text, title=False)
    return text.strip("\n")


def _is_attachment(part: Message) -> bool:
    """Content-Disposition: attachment; or no disposition but a file name, except a picture with a Content-ID (an
    inline picture of an HTML body, multipart/related). Inline parts are body text or pictures, not listed."""
    disp = (part.get_content_disposition() or "").lower()
    if disp in ("attachment", "inline"):
        return disp == "attachment"
    if not part.get_filename():
        return False
    return part.get_content_maintype() == "text" or not part.get("Content-ID")


def _body(msg: Message, attachments: list) -> str:
    """Body text of msg; attachment parts found on the way are appended to attachments."""
    if msg.is_multipart():
        ctype = msg.get_content_type()
        subs = [p for p in msg.iter_parts()] if hasattr(msg, "iter_parts") else msg.get_payload()
        if ctype == "multipart/alternative":
            texts = {}
            for p in subs:
                if _is_attachment(p):
                    attachments.append(p)
                elif p.is_multipart():
                    texts.setdefault("multipart", _body(p, attachments))
                elif p.get_content_type() in ("text/plain", "text/html"):
                    texts.setdefault(p.get_content_type(), _part_text(p))
            plain, html = texts.get("text/plain", ""), texts.get("text/html", "") or texts.get("multipart", "")
            if plain.strip() and len(plain.strip()) >= PLAIN_MIN_SHARE * len(html.strip()):
                return plain
            return html or plain
        out = []
        for i, p in enumerate(subs):
            if ctype == "multipart/related" and i > 0 and p.get("Content-ID") and p.get_content_maintype() != "text":
                continue                        # a picture the HTML body shows (cid:), whatever its disposition
            if _is_attachment(p) or p.get_content_type() == "message/rfc822":
                attachments.append(p)
            else:
                t = _body(p, attachments)
                if t.strip():
                    out.append(t)
        return "\n\n".join(out)
    if _is_attachment(msg):
        attachments.append(msg)
        return ""
    if msg.get_content_maintype() == "text":
        return _part_text(msg)
    return ""


def _message_text(msg: Message, depth: int, parts: list[Part], losses: set) -> str:
    head = [f"{h}: {v}" for h in HEADERS if (v := _header(msg, h))]
    attachments: list[Message] = []
    body = _body(msg, attachments)
    for a in attachments:
        name = a.get_filename() or ("message.eml" if a.get_content_type() == "message/rfc822" else "unnamed")
        name = " ".join(str(name).split())
        ctype = a.get_content_type()
        if ctype == "message/rfc822":
            p = Part("attachment", label=f"Attachment: {name} ({ctype})")
            parts.append(p)                     # before the attached message's own attachments
            inner = a.get_payload()
            inner = inner[0] if isinstance(inner, list) and inner else inner
            if isinstance(inner, Message) and depth < MAX_DEPTH:
                p.text = _message_text(inner, depth + 1, parts, losses)
            continue
        data = a.get_payload(decode=True) or b""
        label = f"Attachment: {name} ({ctype}, {len(data):,} bytes)"
        if a.get_content_maintype() == "text":
            parts.append(Part("attachment", label=label, text=_part_text(a)))
        else:
            parts.append(Part("attachment", label=label))
            losses.add("attachments_not_read")
    return "\n\n".join(b for b in ("\n".join(head), body.strip("\n")) if b.strip())


SPEC = HandlerSpec(
    name="eml", version=1, uses=("_html", "_text"),
    accepts=Accepts(ext=(".eml",), mime=("message/rfc822",)),
    captures=("headers", "body_plain", "body_html", "transfer_decoding", "charset", "attachment_names",
              "text_attachments", "attached_message"),
    losses={"attachments_not_read": "binary attachments (PDF, Office, pictures) are listed by file name, type and "
                                    "size; their content is not read"})


def extract(src: Input, ctx: Ctx) -> Result:
    with open(src.path, "rb") as f:
        msg = email.message_from_binary_file(f, policy=email.policy.default)
    parts: list[Part] = []
    losses: set = set()
    main = _message_text(msg, 0, parts, losses)
    return Result([Part("body", text=main)] + parts, "plain", losses=sorted(losses))
