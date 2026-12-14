"""Registry rules (HANDLERS.md, section 2, "Selection"): no two handlers claim one extension, MIME type or file
by content, and every handler and shared module carries a version."""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import handlers  # noqa: E402


def test_one_handler_per_extension_and_mime():
    specs = [h.SPEC for h in handlers.handlers().values()]
    for attr in ("ext", "mime"):
        c = Counter(x for s in specs for x in getattr(s.accepts, attr))
        assert not [k for k, n in c.items() if n > 1], f"{attr} claimed twice: {[k for k, n in c.items() if n > 1]}"


def test_one_sniff_per_fixture_input():
    specs = [h.SPEC for h in handlers.handlers().values() if h.SPEC.accepts.sniff]
    for p in sorted((ROOT / "fixtures").glob("*/*/input*")):
        head = p.read_bytes()[:4096]
        claim = [s.name for s in specs if s.accepts.sniff(head, str(p))]
        assert len(claim) <= 1, f"{p}: claimed by {claim}"


def test_fingerprints_and_versions():
    for name, mod in handlers.handlers().items():
        assert mod.SPEC.name == name and isinstance(mod.SPEC.version, int)
        fp = handlers.fingerprint(name)            # raises if a 'uses' module is missing or has no VERSION
        assert fp.startswith(f"{name}@{mod.SPEC.version}")
        assert mod.SPEC.cost in ("cheap", "process", "ocr")
