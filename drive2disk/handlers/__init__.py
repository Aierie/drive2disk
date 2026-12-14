"""Handler registry (HANDLERS.md, section 2). Every module in this package that defines SPEC and extract() is a
handler; modules whose name starts with "_" are shared helpers with a VERSION. Adding a handler edits no file here."""
from __future__ import annotations

import importlib
import os
import pkgutil
from types import ModuleType

from core.types import Ctx, Input, Result

_HANDLERS: dict[str, ModuleType] = {}
_HELPERS: dict[str, ModuleType] = {}


def _load() -> None:
    if _HANDLERS:
        return
    for m in pkgutil.iter_modules(__path__):
        mod = importlib.import_module(f"{__name__}.{m.name}")
        if m.name.startswith("_"):
            _HELPERS[m.name] = mod
        elif hasattr(mod, "SPEC") and hasattr(mod, "extract"):
            _HANDLERS[mod.SPEC.name] = mod


def handlers() -> dict[str, ModuleType]:
    _load()
    return dict(_HANDLERS)


def fingerprint(name: str) -> str:
    """e.g. xlsx@1+_numfmt@1: changes when the handler or any shared module it uses changes version."""
    _load()
    spec = _HANDLERS[name].SPEC
    return "+".join([f"{spec.name}@{spec.version}"] + [f"{u}@{_HELPERS[u].VERSION}" for u in spec.uses])


def select(src: Input) -> str | None:
    """First match wins: declared format, content sniff, extension, MIME type, then plaintext fallback."""
    _load()
    if src.declared and src.declared in _HANDLERS:
        return src.declared
    try:
        with open(src.path, "rb") as f:
            head = f.read(4096)
    except OSError:
        head = b""
    specs = [h.SPEC for h in _HANDLERS.values()]
    for s in specs:
        if s.accepts.sniff and head and s.accepts.sniff(head, src.path):
            return s.name
    for s in specs:
        if src.ext and src.ext in s.accepts.ext:
            return s.name
    for s in specs:
        if src.mime and src.mime in s.accepts.mime:
            return s.name
    for name, h in _HANDLERS.items():
        if h.SPEC.fallback and getattr(h, "decodes_as_text", lambda p: False)(src.path):
            return name
    return None


def extract(src: Input, ctx: Ctx | None = None) -> tuple[str | None, Result | None]:
    name = select(src)
    if name is None:
        return None, None
    return name, _HANDLERS[name].extract(src, ctx or Ctx())


def extract_file(path: str, mime: str = "", declared: str | None = None) -> tuple[str, str, dict]:
    """(text, method, extra) as drive2disk.py has always recorded it; extra gains handler and fingerprint."""
    src = Input(path=path, ext=os.path.splitext(path)[1].lower(), mime=mime, declared=declared)
    name, res = extract(src)
    if res is None:
        return "", "none", {"handler": None}
    extra = dict(res.stats)
    extra.update(handler=fingerprint(name))
    if res.losses:
        extra["losses"] = res.losses
    if res.warnings:
        extra["warnings"] = res.warnings
    return res.text(), res.method, extra
