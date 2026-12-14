"""The one test runner for every handler (HANDLERS.md, section 2, "Tests"). No per-handler test code: each
fixtures/<handler>/<case>/ holds input.<ext>, optionally input-2.<ext> (a second export of the same file),
case.json and expected.txt (golden; first line "# <fingerprint>").

case.json:
  origin        upload | gdrive-export | ...
  source        how the input was made (documentation)
  declared      optional: the handler a source adapter would declare; otherwise the registry selects by content
  markers       {name: text}  text must be present. A name is a SPEC.captures entry or "<capture>.<detail>"
  same_line     [[a, b], ...] both on one line (a table row stays a row)
  absent        [text, ...]   must not appear (base64, boilerplate, OCR headings on a text page)
  lost          {loss_code: text}  must NOT appear: a known loss listed in SPEC.losses. When a fix makes it
                appear this fails: remove the loss from SPEC.losses and move the text to markers
  method        expected method (plain, office, text_layer, ocr, mixed)
  xfail         {check_id: reason}  known bugs, strict: a check that starts passing fails until removed here.
                check ids: marker:<name>, same_line:<a>|<b>, absent:<text>, lost:<code>, method, twin
  golden        optional: "skip: <reason>" where the exact text depends on an outside tool's version (OCR);
                markers are still checked
  notes         free text (export-level losses and the like; not checked)

fixtures/<handler>/contract.json (optional): {"untested_captures": {capture: reason}} for SPEC.captures entries
no case has a marker for yet (strict xfail, like the above).
"""
from __future__ import annotations

import json
import sys
import warnings
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import handlers  # noqa: E402
from core.types import Ctx, Input  # noqa: E402

FIXTURES = ROOT / "fixtures"
AUDITS = ROOT / "handlers" / "AUDITS.jsonl"


def _cases():
    for cj in sorted(FIXTURES.glob("*/*/case.json")):
        yield cj.parent, json.loads(cj.read_text())


def _input(d: Path, stem: str = "input") -> Path:
    got = [p for p in d.iterdir() if p.stem == stem]
    assert len(got) == 1, f"{d}: expected one {stem}.<ext>, found {got}"
    return got[0]


_TEXT: dict[str, tuple[str, str, str]] = {}


def run(d: Path, case: dict, stem: str = "input") -> tuple[str, str, str]:
    """(handler selected, text, method) for one input; cached per run."""
    p = _input(d, stem)
    key = str(p)
    if key not in _TEXT:
        src = Input(path=str(p), ext=p.suffix.lower(), declared=case.get("declared"))
        name, res = handlers.extract(src, Ctx())
        _TEXT[key] = (name, res.text() if res else "", res.method if res else "none")
    return _TEXT[key]


def _params():
    out = []
    for d, case in _cases():
        cid = f"{d.parent.name}/{d.name}"
        xf = case.get("xfail", {})
        checks = [("selects", None), ("golden", None), ("deterministic", None)]
        checks += [(f"marker:{k}", v) for k, v in case.get("markers", {}).items()]
        checks += [(f"same_line:{a}|{b}", (a, b)) for a, b in case.get("same_line", [])]
        checks += [(f"absent:{t}", t) for t in case.get("absent", [])]
        checks += [(f"lost:{k}", v) for k, v in case.get("lost", {}).items()]
        if "method" in case:
            checks.append(("method", case["method"]))
        if case.get("twin"):
            checks.append(("twin", case["twin"]))
        for check, arg in checks:
            marks = [pytest.mark.xfail(strict=True, reason=xf[check])] if check in xf else []
            out.append(pytest.param(d, case, check, arg, id=f"{cid}::{check}", marks=marks))
        unknown = set(xf) - {c for c, _ in checks}
        if unknown:
            out.append(pytest.param(d, case, "xfail-ids", sorted(unknown), id=f"{cid}::xfail-ids"))
    return out


@pytest.mark.parametrize("d,case,check,arg", _params())
def test_case(d: Path, case: dict, check: str, arg):
    handler = d.parent.name
    name, text, method = run(d, case)
    if check == "xfail-ids":
        pytest.fail(f"xfail names checks that do not exist: {arg}")
    elif check == "selects":
        assert name == handler, f"the registry selects {name!r} for {_input(d).name}, not {handler!r}"
    elif check == "golden":
        if str(case.get("golden", "")).startswith("skip"):
            pytest.skip(case["golden"])
        exp = (d / "expected.txt").read_bytes().decode("utf-8")   # bytes: exports keep CRLF
        head, _, body = exp.partition("\n")
        fp = handlers.fingerprint(handler)
        if head != f"# {fp}":
            pytest.fail(f"expected.txt was made by {head[2:]!r}, the handler is now {fp!r}: "
                        f"run tools/new_fixture.py --regen {handler} and review the diff")
        assert text == body, ("the text changed but the fingerprint did not: bump the handler's VERSION "
                              "(or the shared module's) so stored texts are re-read, then --regen")
    elif check == "deterministic":
        _TEXT.pop(str(_input(d)), None)
        assert run(d, case)[1] == text, "two runs over the same bytes gave different text"
    elif check.startswith("marker:"):
        assert arg in text, f"marker {arg!r} not in the text"
    elif check.startswith("same_line:"):
        a, b = arg
        assert any(a in ln and b in ln for ln in text.splitlines()), f"{a!r} and {b!r} are not on one line"
    elif check.startswith("absent:"):
        assert arg not in text, f"{arg!r} should not be in the text"
    elif check.startswith("lost:"):
        code = check[5:]
        spec = handlers.handlers()[handler].SPEC
        assert code in spec.losses, f"loss {code!r} has a lost marker but is not in {handler}.SPEC.losses"
        assert arg not in text, (f"{arg!r} is now read: remove {code!r} from SPEC.losses and move the text to markers")
    elif check == "method":
        assert method == arg, f"method {method!r}, expected {arg!r}"
    elif check == "twin":
        tname, ttext, _ = run(d, case, Path(arg).stem)
        assert tname == name
        assert ttext == text, "a second export of the same file gives different text"
    else:
        pytest.fail(f"unknown check {check}")


def _contract_params():
    out = []
    by_handler: dict[str, list[dict]] = {}
    for d, case in _cases():
        by_handler.setdefault(d.parent.name, []).append(case)
    for name, mod in sorted(handlers.handlers().items()):
        cases = by_handler.get(name, [])
        contract = FIXTURES / name / "contract.json"
        pending = json.loads(contract.read_text()).get("untested_captures", {}) if contract.exists() else {}
        for cap in mod.SPEC.captures:
            if not cases:
                marks = [pytest.mark.skip(reason=f"{name} has no fixtures yet")]
            elif cap in pending:
                marks = [pytest.mark.xfail(strict=True, reason=pending[cap])]
            else:
                marks = []
            out.append(pytest.param(name, "capture", cap, cases, id=f"{name}::captures:{cap}", marks=marks))
        for code in mod.SPEC.losses:
            out.append(pytest.param(name, "loss", code, cases, id=f"{name}::losses:{code}"))
    return out


@pytest.mark.parametrize("name,kind,item,cases", _contract_params())
def test_contract(name, kind, item, cases):
    """Every SPEC.captures entry has a marker in some case; every SPEC.losses code has a lost marker."""
    if kind == "capture":
        keys = [k for c in cases for k in c.get("markers", {})]
        assert any(k == item or k.startswith(item + ".") for k in keys), f"no fixture marker for capture {item!r}"
    else:
        assert any(item in c.get("lost", {}) for c in cases), f"no fixture 'lost' marker for loss {item!r}"


def test_audits_cover_fingerprints():
    """A fingerprint with fixtures but no line in handlers/AUDITS.jsonl is reported (a warning, not a failure)."""
    done = set()
    if AUDITS.exists():
        done = {json.loads(ln).get("handler") for ln in AUDITS.read_text().splitlines() if ln.strip()}
    missing = sorted({handlers.fingerprint(d.parent.name) for d, _ in _cases()} - done)
    if missing:
        warnings.warn(f"no LLM audit recorded for {', '.join(missing)} (tools/audit_bundle.py)")
