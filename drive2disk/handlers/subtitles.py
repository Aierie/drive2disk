"""Transcripts and captions: WebVTT (.vtt), SubRip (.srt) and YouTube SBV (.sbv), read with the standard library.

These are how a recording's words are stored beside it: a caption file downloaded from a video service, exported
from a meeting tool, or made by any speech-to-text tool (drive2disk does not transcribe). Raw, the
plain-text fallback indexed cue numbers and timing lines with every sentence. This handler keeps one line per cue:

    [12:04] Maya: the retaining wall on the north side needs a second survey

- the cue's start time as [m:ss] or [h:mm:ss], so a hit says where in the recording to look;
- the speaker, from WebVTT voice tags (<v Maya>) or a leading "NAME:" already in the text;
- the words, with markup removed (<b>, <i>, <c.x>, <00:00:01.000> karaoke times, {\\an8} positioning, &amp;).

A cue that repeats the previous one's text (rolling captions) is kept once. WebVTT NOTE, STYLE and REGION blocks are
not read (loss notes_not_read). Which recording a transcript belongs to is decided by search (same folder, same
name: talk.mp4 with talk.vtt, talk.en.vtt or talk.mp4.vtt), not here.
"""
from __future__ import annotations

import html
import re

from core.types import Accepts, Ctx, HandlerSpec, Input, Part, Result
from handlers import _text

SPEC = HandlerSpec(
    name="subtitles", version=1, uses=("_text",),
    accepts=Accepts(ext=(".vtt", ".srt", ".sbv"), mime=("text/vtt", "application/x-subrip", "text/srt"),
                    sniff=lambda head, path: head.lstrip(b"\xef\xbb\xbf").startswith(b"WEBVTT")),
    captures=("cues", "timestamps", "speakers", "markup"),
    losses={"notes_not_read": "WebVTT NOTE, STYLE and REGION blocks are not read"})

_TIME = re.compile(r"^\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*(?:-->|,)\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,]\d{1,3}")
_VOICE = re.compile(r"<v(?:\.[^ >]*)?\s+([^>]+)>")
_TAG = re.compile(r"</?[^>]*>")
_ASS = re.compile(r"\{\\[^}]*\}")
_LEAD_SPEAKER = re.compile(r"^([A-Z][\w .'\-]{0,30}):\s+")


def _stamp(h: str | None, m: str, s: str) -> str:
    h_i, m_i, s_i = int(h or 0), int(m), int(s)
    h_i += m_i // 60
    m_i %= 60
    return f"[{h_i}:{m_i:02d}:{s_i:02d}]" if h_i else f"[{m_i}:{s_i:02d}]"


def _clean(line: str) -> tuple[str, str]:
    speaker = ""
    v = _VOICE.search(line)
    if v:
        speaker = v.group(1).strip()
    line = _ASS.sub("", _TAG.sub("", line))
    return " ".join(html.unescape(line).split()), speaker


def extract(src: Input, ctx: Ctx) -> Result:
    data = open(src.path, "rb").read()
    text, enc = _text.decode(data)
    text = _text.normalize(text)
    blocks = re.split(r"\n\s*\n", text)
    out: list[str] = []
    prev = ""
    for b in blocks:
        lines = [l for l in b.split("\n") if l.strip()]
        if not lines:
            continue
        head = lines[0].strip()
        if head.startswith("WEBVTT"):
            lines = lines[1:]                           # header block may run straight into a cue on some exporters
            if not lines:
                continue
            head = lines[0].strip()
        if head.startswith(("NOTE", "STYLE", "REGION")):
            continue
        ti = next((i for i, l in enumerate(lines[:3]) if _TIME.match(l)), None)
        if ti is None:
            continue
        m = _TIME.match(lines[ti])
        stamp = _stamp(m.group(1), m.group(2), m.group(3))
        words, speaker = [], ""
        for l in lines[ti + 1:]:
            w, sp = _clean(l)
            speaker = speaker or sp
            if w:
                words.append(w)
        said = " ".join(words)
        if not said:
            continue
        if not speaker:
            ms = _LEAD_SPEAKER.match(said)
            if ms and not ms.group(1).isdigit():
                speaker, said = ms.group(1).strip(), said[ms.end():]
        if said == prev:
            continue
        prev = said
        out.append(f"{stamp} {speaker}: {said}" if speaker else f"{stamp} {said}")
    return Result([Part("body", text="\n".join(out))], "plain", losses=["notes_not_read"], stats=_text.stats(enc))
