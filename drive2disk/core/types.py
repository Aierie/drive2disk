"""The handler contract (see HANDLERS.md, section 2). Frozen after the registry step: a change here is a change to
every handler, made by the core owner, with a note in HANDLERS.md."""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Callable

TOOL_TIMEOUT = 120          # seconds for one external tool call; a file that hits it is recorded with an error


@dataclass(frozen=True)
class Accepts:
    ext: tuple[str, ...] = ()                       # lower-case, with the dot
    mime: tuple[str, ...] = ()
    sniff: Callable[[bytes, str], bool] | None = None   # (first 4 KiB, path) -> claims the file by content


@dataclass(frozen=True)
class HandlerSpec:
    name: str
    version: int
    accepts: Accepts
    cost: str = "cheap"                             # cheap | process | ocr
    needs: tuple[str, ...] = ()                     # external tools
    uses: tuple[str, ...] = ()                      # shared modules (handlers/_*.py) whose VERSION joins the fingerprint
    captures: tuple[str, ...] = ()                  # features this handler reads (each has a fixture marker)
    losses: dict = field(default_factory=dict)      # code -> what is not read (each has a fixture 'lost' marker)
    fallback: bool = False                          # claims undeclared files that decode as text (plaintext only)


@dataclass
class Input:
    path: str
    ext: str = ""
    mime: str = ""
    origin: str = "upload"                          # upload | gdrive-export | onedrive-convert | ...
    declared: str | None = None                     # handler name the source adapter declares (an export's format)


@dataclass
class Ctx:
    tmpdir: str | None = None
    deadline: float | None = None
    allow: frozenset = frozenset({"cheap", "process", "ocr"})

    def run(self, args: list[str], **kw) -> subprocess.CompletedProcess:
        kw.setdefault("timeout", TOOL_TIMEOUT)
        return subprocess.run(args, capture_output=True, **kw)

    @staticmethod
    def have(tool: str) -> bool:
        return shutil.which(tool) is not None


@dataclass
class Part:
    kind: str                                       # body header footer footnotes endnotes comments tab slide notes page alt ocr_pass
    label: str = ""                                 # heading shown before the text, e.g. "Tab: Second (hidden)"
    text: str = ""
    attrs: dict = field(default_factory=dict)


@dataclass
class Result:
    parts: list[Part]
    method: str                                     # plain | office | text_layer | ocr | mixed | none
    losses: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    deferred: str | None = None
    stats: dict = field(default_factory=dict)

    def text(self) -> str:
        return render(self.parts)


def render(parts: list[Part]) -> str:
    """The one serializer. A single unlabelled part is its text unchanged; otherwise each part is its label line
    (if any) and its text, parts separated by a form feed line."""
    if len(parts) == 1 and not parts[0].label:
        return parts[0].text
    blocks = []
    for p in parts:
        t = p.text.strip("\n")
        blocks.append(f"{p.label}\n{t}" if p.label else t)
    return "\n\f\n".join(b for b in blocks if b.strip())


def run(args: list[str], **kw) -> subprocess.CompletedProcess:
    return Ctx().run(args, **kw)


def have(tool: str) -> bool:
    return Ctx.have(tool)
