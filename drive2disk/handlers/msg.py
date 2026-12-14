"""Outlook messages (.msg: MS-OXMSG in a compound file), read with the standard library (handlers/_cfb.py).

Text, laid out like the EML handler's so the same searches work on both: the headers Subject, From, To, Cc and
Date, a blank line, then the body.
- From: the sender's display name and SMTP address (PR_SENDER_NAME, PR_SENDER_SMTP_ADDRESS or PR_SENDER_EMAIL_ADDRESS;
  an Exchange "/O=..." address is replaced by the SMTP one from the recipient-style properties or the transport
  headers when present).
- To and Cc: from the recipient table (name and address of each), else PR_DISPLAY_TO / PR_DISPLAY_CC.
- Date: the client submit time, else the delivery time, written as in an e-mail header (RFC 5322, UTC).
- Body: the plain text body; if there is none, the HTML body converted by handlers/_html.py. The compressed RTF
  body, used alone by some old Outlook versions, is not read (loss rtf_only_body).
Strings are UTF-16 (PT_UNICODE) or, in old ANSI files, the message code page (PR_INTERNET_CPID / PR_MESSAGE_CODEPAGE,
else Windows-1252).

Attachments: each is a part labelled "Attachment: <name> (<type>, <size> bytes)". Text attachments (text/*, .txt,
.csv, .eml) have their text under the label, attached Outlook items (embedded messages) are read recursively, and
other attachments are listed by name only (loss attachments_not_read), as in the EML handler.
"""
from __future__ import annotations

import datetime as dt
import email.utils
import struct

from core.types import Accepts, Ctx, HandlerSpec, Input, Part, Result
from handlers import _cfb, _html, _text

MAX_DEPTH = 5
TEXT_ATTACH_EXT = (".txt", ".csv", ".md", ".log", ".eml", ".vtt", ".srt")

SPEC = HandlerSpec(
    name="msg", version=1, uses=("_cfb", "_html", "_text"),
    accepts=Accepts(ext=(".msg",), mime=("application/vnd.ms-outlook",),
                    sniff=lambda head, path: head.startswith(_cfb.MAGIC) and path.lower().endswith(".msg")),
    captures=("headers", "recipients", "date", "body", "html_body", "attachments", "embedded", "ansi"),
    losses={"attachments_not_read": "binary attachments (PDF, Office, pictures) are listed by name, not read",
            "rtf_only_body": "a message whose only body is compressed RTF has no body text here"})

P_SUBJECT, P_SENDER_NAME, P_SENDER_EMAIL, P_SENDER_SMTP = 0x0037, 0x0C1A, 0x0C1F, 0x5D01
P_DISPLAY_TO, P_DISPLAY_CC, P_BODY, P_HTML, P_RTF, P_HEADERS = 0x0E04, 0x0E03, 0x1000, 0x1013, 0x1009, 0x007D
P_SUBMIT, P_DELIVERY, P_CPID, P_MSG_CP = 0x0039, 0x0E06, 0x3FDE, 0x3FFD
P_RECIP_TYPE, P_DISPLAY_NAME, P_EMAIL, P_SMTP = 0x0C15, 0x3001, 0x3003, 0x39FE
P_ATT_LONG, P_ATT_SHORT, P_ATT_MIME, P_ATT_DATA, P_ATT_SIZE = 0x3707, 0x3704, 0x370E, 0x3701, 0x0E20


class _Obj:
    """One property object: the message itself, a recipient, an attachment, or an embedded message."""

    def __init__(self, cfb: _cfb.CFB, storage: _cfb.Entry, codepage: str, header_size: int):
        self.cfb, self.st, self.cp = cfb, storage, codepage
        self.fixed: dict[int, tuple[int, bytes]] = {}
        props = storage.children.get("__properties_version1.0")
        if props:
            raw = cfb.read(props)
            for off in range(header_size, len(raw) - 15, 16):
                tag, = struct.unpack_from("<I", raw, off)
                self.fixed[tag >> 16] = (tag & 0xFFFF, raw[off + 8:off + 16])

    def stream(self, pid: int, types=("001F", "001E", "0102")) -> tuple[str, bytes] | None:
        for t in types:
            e = self.st.children.get(f"__substg1.0_{pid:04X}{t}")
            if e is not None:
                return t, self.cfb.read(e)
        return None

    def s(self, pid: int) -> str:
        got = self.stream(pid, ("001F", "001E"))
        if not got:
            return ""
        t, b = got
        if t == "001F":
            return b.decode("utf-16-le", "replace").rstrip("\0")
        try:
            return b.decode(self.cp).rstrip("\0")
        except (LookupError, UnicodeDecodeError):
            return b.decode("cp1252", "replace").rstrip("\0")

    def int32(self, pid: int) -> int | None:
        v = self.fixed.get(pid)
        return struct.unpack_from("<i", v[1])[0] if v and v[0] in (0x0003, 0x000A) else None

    def time(self, pid: int) -> dt.datetime | None:
        v = self.fixed.get(pid)
        if not v or v[0] != 0x0040:
            return None
        ft, = struct.unpack_from("<Q", v[1])
        if not ft:
            return None
        try:
            return dt.datetime(1601, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(microseconds=ft // 10)
        except OverflowError:
            return None


def _codepage(obj: _Obj) -> str:
    for pid in (P_CPID, P_MSG_CP):
        n = obj.int32(pid)
        if n and n not in (1200, 1201):
            return {65001: "utf-8", 20127: "ascii", 28591: "latin-1"}.get(n, f"cp{n}")
    return "cp1252"


def _addr(name: str, address: str) -> str:
    address = "" if address.upper().startswith("/O=") else address
    if name and address and name != address:
        return f"{name} <{address}>"
    return name or address


def _header_from_transport(headers: str, name: str) -> str:
    for line in headers.splitlines():
        if line.lower().startswith(name.lower() + ":"):
            return " ".join(line.split(":", 1)[1].split())
    return ""


def _message(cfb: _cfb.CFB, st: _cfb.Entry, depth: int, top: bool, losses: set) -> list[Part]:
    probe = _Obj(cfb, st, "cp1252", 32 if top else 24)
    m = _Obj(cfb, st, _codepage(probe), 32 if top else 24)
    transport = m.s(P_HEADERS)
    sender_addr = m.s(P_SENDER_SMTP) or m.s(P_SENDER_EMAIL)
    if sender_addr.upper().startswith("/O="):
        sender_addr = _header_from_transport(transport, "From") or sender_addr
    frm = _addr(m.s(P_SENDER_NAME), sender_addr) if "<" not in sender_addr else sender_addr
    to, cc = [], []
    for name, e in sorted(st.children.items()):
        if name.startswith("__recip_version1.0_") and e.type == 1:
            r = _Obj(cfb, e, m.cp, 8)
            who = _addr(r.s(P_DISPLAY_NAME), r.s(P_SMTP) or r.s(P_EMAIL))
            if who:
                (cc if r.int32(P_RECIP_TYPE) == 2 else to if r.int32(P_RECIP_TYPE) in (1, None) else []).append(who)
    when = m.time(P_SUBMIT) or m.time(P_DELIVERY)
    head = [("Subject", m.s(P_SUBJECT)), ("From", frm),
            ("To", ", ".join(to) or m.s(P_DISPLAY_TO)), ("Cc", ", ".join(cc) or m.s(P_DISPLAY_CC)),
            ("Date", email.utils.format_datetime(when) if when else _header_from_transport(transport, "Date"))]
    lines = [f"{k}: {' '.join(v.split())}" for k, v in head if v and v.strip()]
    body = m.s(P_BODY)
    if not body.strip():
        got = m.stream(P_HTML, ("0102", "001F", "001E"))
        if got:
            t, b = got
            raw = b.decode("utf-16-le", "replace") if t == "001F" else _text.decode(b)[0]
            body = _html.html_to_text(raw, title=False)
        elif m.stream(P_RTF, ("0102",)):
            losses.add("rtf_only_body")
    parts = [Part("header" if top else "body", text="\n".join(lines) + "\n\n" + _text.normalize(body).strip())]
    for name, e in sorted(st.children.items()):
        if not (name.startswith("__attach_version1.0_") and e.type == 1):
            continue
        a = _Obj(cfb, e, m.cp, 8)
        fname = a.s(P_ATT_LONG) or a.s(P_ATT_SHORT) or "attachment"
        mime = a.s(P_ATT_MIME) or "application/octet-stream"
        data_e = e.children.get(f"__substg1.0_{P_ATT_DATA:04X}0102")
        obj_e = e.children.get(f"__substg1.0_{P_ATT_DATA:04X}000D")
        if obj_e is not None and obj_e.type == 1 and depth < MAX_DEPTH:
            inner = _message(cfb, obj_e, depth + 1, False, losses)
            label = f"Attachment: {fname} (Outlook item)"
            parts.append(Part("body", label=label, text="\n\n".join(p.text for p in inner)))
            continue
        data = cfb.read(data_e) if data_e is not None else b""
        label = f"Attachment: {fname} ({mime}, {len(data)} bytes)"
        if mime.startswith("text/") or fname.lower().endswith(TEXT_ATTACH_EXT):
            txt, _enc = _text.decode(data)
            if mime == "text/html" or fname.lower().endswith((".htm", ".html")):
                txt = _html.html_to_text(txt, title=False)
            parts.append(Part("body", label=label, text=_text.normalize(txt).strip()))
        else:
            parts.append(Part("body", label=label, text=""))
            losses.add("attachments_not_read")
    return parts


def extract(src: Input, ctx: Ctx) -> Result:
    data = open(src.path, "rb").read()
    losses: set = set()
    try:
        cfb = _cfb.CFB(data)
        parts = _message(cfb, cfb.root, 0, True, losses)
    except (ValueError, struct.error, IndexError, KeyError, OverflowError) as e:     # a damaged compound file
        return Result([Part("body", text="")], "none", warnings=[f"not a readable Outlook message: {e}"])
    return Result(parts, "plain", losses=sorted(losses))
