"""Number formats (ECMA-376 Part 1, 18.8.30 numFmt and 18.8.31 numFmts): the text a spreadsheet displays for a
stored cell value.

    format_number(v, code, date1904=False) -> str     a number (or date/time serial) under a format code
    format_text(s, code) -> str                       a string under a format code (its text section, "@")
    builtin_code(numFmtId) -> str | None              the code of a built-in format id (en-US, as Excel shows it)

Covered: up to four sections (positive;negative;zero;text) and conditions ([>=100]) choosing them; colours
([Red], [Color12]) ignored; literal text ("...", \\x, and the unquoted characters Excel accepts); _x padding and *x
fill (dropped: they only align); [$sym-locale] currency and locale tags ([$-F800] and [$-x-sysdate] system long
date, [$-F400] and [$-x-systime] system time); digit placeholders 0 # ?, literals between digits (phone and id
formats), thousands separators, scaling by trailing commas, percent, scientific and engineering notation, fractions
(# ?/?, ?/8, # ??/100), General inside a section; dates and times (y m d h s, AM/PM A/P, fractional seconds,
elapsed [h] [m] [s]) in the 1900 system (with its fake 29 Feb 1900) and the 1904 system; "@" text sections.

Display precision: like Excel and Google Sheets, a number is rounded to 15 significant digits before it is
formatted, and rounding is half away from zero on the decimal value (2.675 under 0.00 shows 2.68). So the stored
double 4417000012345678 under "0" shows 4417000012345680, which is what both programs display (and Google's csv
export holds). General shows up to 15 significant digits, in scientific notation from 1E+15 and below 1E-9.

Simplifications, deliberate: a format never makes the text wider to fill a column (* fill, _ padding, ? spaces
collapse to one space), and [DBNum], era (g) and calendar tags are ignored."""
from __future__ import annotations

import datetime as dt
import math
import re
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from functools import lru_cache

VERSION = 3

# 18.8.30. Ids 5-8 and 41-44 depend on the locale; these are en-US, as Excel and other readers assume when a file
# uses the id without writing the code (Excel itself always writes them out).
BUILTIN = {
    0: "General", 1: "0", 2: "0.00", 3: "#,##0", 4: "#,##0.00",
    5: '"$"#,##0_);\\("$"#,##0\\)', 6: '"$"#,##0_);[Red]\\("$"#,##0\\)',
    7: '"$"#,##0.00_);\\("$"#,##0.00\\)', 8: '"$"#,##0.00_);[Red]\\("$"#,##0.00\\)',
    9: "0%", 10: "0.00%", 11: "0.00E+00", 12: "# ?/?", 13: "# ??/??",
    14: "m/d/yyyy", 15: "d-mmm-yy", 16: "d-mmm", 17: "mmm-yy", 18: "h:mm AM/PM", 19: "h:mm:ss AM/PM",
    20: "h:mm", 21: "h:mm:ss", 22: "m/d/yyyy h:mm",
    37: "#,##0 ;(#,##0)", 38: "#,##0 ;[Red](#,##0)", 39: "#,##0.00;(#,##0.00)", 40: "#,##0.00;[Red](#,##0.00)",
    41: '_(* #,##0_);_(* \\(#,##0\\);_(* "-"_);_(@_)', 42: '_("$"* #,##0_);_("$"* \\(#,##0\\);_("$"* "-"_);_(@_)',
    43: '_(* #,##0.00_);_(* \\(#,##0.00\\);_(* "-"??_);_(@_)',
    44: '_("$"* #,##0.00_);_("$"* \\(#,##0.00\\);_("$"* "-"??_);_(@_)',
    # 47: ECMA-376 prints "mmss.0" (an erratum); Excel shows "mm:ss.0" (found by the B8 audit).
    45: "mm:ss", 46: "[h]:mm:ss", 47: "mm:ss.0", 48: "##0.0E+0", 49: "@",
}
# East Asian locale ids (23-36, 50-81): their codes depend on the reader's locale; show the nearest en-US format
# of the same kind (a date stays a date, a time a time), as other readers do.
_LOCALE_IDS = {**{i: 0 for i in (23, 24, 25, 26)}, **{i: 14 for i in (27, 28, 29, 30, 31, 36)},
               **{i: 21 for i in (32, 33, 34, 35)}, **{i: 14 for i in range(50, 59)},
               59: 1, 60: 2, 61: 3, 62: 4, 67: 9, 68: 10, 69: 12, 70: 13, 71: 14, 72: 14, 73: 15, 74: 16, 75: 17,
               76: 20, 77: 21, 78: 22, 79: 45, 80: 46, 81: 47}


def builtin_code(fid: int) -> str | None:
    if fid in BUILTIN:
        return BUILTIN[fid]
    if fid in _LOCALE_IDS:
        return BUILTIN[_LOCALE_IDS[fid]]
    return None


_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"]
_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_COND = re.compile(r"(<=|>=|<>|<|>|=)\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")
_SYSDATE, _SYSTIME = "dddd, mmmm d, yyyy", "h:mm:ss AM/PM"


# ---------------------------------------------------------------------------------------------- parsing

def _split_sections(code: str) -> list[str]:
    out, cur, i, n = [], [], 0, len(code)
    while i < n:
        c = code[i]
        if c == '"':
            j = code.find('"', i + 1)
            j = n - 1 if j < 0 else j
            cur.append(code[i:j + 1]); i = j + 1
        elif c == "\\" or c in "_*":
            cur.append(code[i:i + 2]); i += 2
        elif c == "[":
            j = code.find("]", i)
            j = n - 1 if j < 0 else j
            cur.append(code[i:j + 1]); i = j + 1
        elif c == ";":
            out.append("".join(cur)); cur = []; i += 1
        else:
            cur.append(c); i += 1
    out.append("".join(cur))
    return out


class _Section:
    __slots__ = ("toks", "kind", "cond", "fmt")

    def __init__(self, toks, kind, cond):
        self.toks, self.kind, self.cond, self.fmt = toks, kind, cond, None


def _tokenize(s: str) -> _Section:
    """Tokens: ("lit", text) ("d", 0|#|?) (".",) (",",) ("%",) ("E", +|-) ("/",) ("@",) ("gen",)
    ("dt", letter, count) ("el", letter, count) ("ampm", text)."""
    toks, cond, sysfmt, i, n = [], None, None, 0, len(s)
    while i < n:
        c = s[i]
        lc = c.lower()
        if c == '"':
            j = s.find('"', i + 1)
            j = n if j < 0 else j
            toks.append(("lit", s[i + 1:j])); i = j + 1
        elif c == "\\":
            toks.append(("lit", s[i + 1:i + 2])); i += 2
        elif c in "_*":
            i += 2                                          # padding to the width of a character / fill
        elif c == "[":
            j = s.find("]", i)
            j = n if j < 0 else j
            body = s[i + 1:j]
            i = j + 1
            m = _COND.fullmatch(body.strip())
            if m:
                cond = (m.group(1), float(m.group(2)))
            elif body.startswith("$"):
                sym, _, loc = body[1:].partition("-")
                if sym:
                    toks.append(("lit", sym))
                loc = loc.upper()
                if loc in ("F800", "X-SYSDATE"):          # the system's long date replaces the section
                    sysfmt = _SYSDATE
                elif loc in ("F400", "X-SYSTIME"):
                    sysfmt = _SYSTIME
            elif body and re.fullmatch(r"h+|m+|s+", body, re.I):
                toks.append(("el", body[0].lower(), len(body)))
            # else a colour, [DBNum1], a calendar tag: nothing to show
        elif lc == "g" and s[i:i + 7].lower() == "general":
            toks.append(("gen",)); i += 7
        elif c in "0#?":
            toks.append(("d", c)); i += 1
        elif c in ".,%/@":
            toks.append((c,)); i += 1
        elif lc == "e" and s[i + 1:i + 2] in ("+", "-"):
            toks.append(("E", s[i + 1])); i += 2
        elif s[i:i + 5].upper() == "AM/PM":
            toks.append(("ampm", s[i:i + 5])); i += 5
        elif s[i:i + 3].upper() == "A/P":
            toks.append(("ampm", s[i:i + 3])); i += 3
        elif lc in "ymdhsbeg":
            j = i
            while j < n and s[j].lower() == lc:
                j += 1
            toks.append(("dt", lc, j - i)); i = j
        else:
            toks.append(("lit", c)); i += 1
    if sysfmt:
        toks = _tokenize(sysfmt).toks
    kinds = {t[0] for t in toks}
    if kinds & {"dt", "el", "ampm"}:
        kind = "date"
    elif "d" in kinds:
        kind = "num"
    elif "gen" in kinds:
        kind = "gen"
    elif "@" in kinds:
        kind = "text"
    else:
        kind = "lit"
    return _Section(toks, kind, cond)


class _Format:
    __slots__ = ("secs", "text", "conditional")

    def __init__(self, code: str):
        raw = _split_sections(code)[:4]
        secs = [_tokenize(r) for r in raw]
        self.text = None                                    # the section strings are shown with
        if len(secs) == 4:
            self.text = secs[3]
        elif secs[-1].kind == "text":
            self.text = secs.pop()
        if not secs:                                        # a text-only format: numbers show as General
            secs = [_tokenize("General")]
        self.secs = secs
        self.conditional = any(s.cond for s in secs[:2])


@lru_cache(maxsize=4096)
def _compile(code: str) -> _Format:
    return _Format(code)


def _test(cond, v: float) -> bool:
    op, x = cond
    return {"<": v < x, "<=": v <= x, ">": v > x, ">=": v >= x, "=": v == x, "<>": v != x}[op]


def _choose(f: _Format, v: float) -> tuple[_Section, bool]:
    """(section, show a minus sign for a negative v)."""
    secs = f.secs
    if f.conditional:
        c1, c2 = secs[0].cond, secs[1].cond if len(secs) > 1 else None
        if c1 is None or _test(c1, v):
            sec = secs[0]
        elif c2 is not None:
            sec = secs[1] if _test(c2, v) else (secs[2] if len(secs) > 2 else None)
        else:
            sec = secs[1] if len(secs) > 1 else None
        if sec is None:
            return _tokenize(""), False
        # a section chosen by a condition that only negative numbers meet is a "negative" section: no sign
        c = sec.cond
        neg_section = c is not None and ((c[0] in ("<", "<=") and c[1] <= 0) or (c[0] == "=" and c[1] < 0))
        return sec, v < 0 and not neg_section
    n = len(secs)
    if v < 0 and n >= 2:
        return secs[1], False
    if v == 0 and n >= 3:
        return secs[2], False
    return secs[0], v < 0


# ---------------------------------------------------------------------------------------------- numbers

def _dec15(x: float) -> Decimal:
    return Decimal(f"{x:.15g}")


def general(v: float) -> str:
    if v != v or v in (math.inf, -math.inf):
        return "#NUM!"
    if v == 0:
        return "0"
    a = abs(v)
    if a < 1e15 and v == int(v):
        return str(int(v))
    if 1e-4 <= a < 1e15:
        g = f"{v:.15g}"
        if "e" not in g:
            return g
    if 1e-9 <= a < 1e15:
        s = format(_dec15(v), "f")
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return s
    m, _, e = f"{v:.14E}".partition("E")
    if "." in m:
        m = m.rstrip("0").rstrip(".")
    ei = int(e)
    return f"{m}E{'+' if ei >= 0 else '-'}{abs(ei):02d}"


def _fill_int(digits: str, ph: list[str]) -> list[str]:
    """Integer digits into placeholders, right to left; the leftmost placeholder takes any digits left over."""
    out = [""] * len(ph)
    k = len(digits)
    for idx in range(len(ph) - 1, -1, -1):
        if idx == 0 and k > 0:
            out[0] = digits[:k]
        elif k > 0:
            out[idx] = digits[k - 1]; k -= 1
        else:
            out[idx] = {"0": "0", "?": " ", "#": ""}[ph[idx]]
    return out


def _fill_dec(digits: str, ph: list[str]) -> list[str]:
    out = list(digits)
    for idx in range(len(ph) - 1, -1, -1):                 # trailing zeros: # drops them, ? turns them to space
        if out[idx] != "0" or ph[idx] == "0":
            break
        out[idx] = "" if ph[idx] == "#" else " "
    return out


def _group(digits: str) -> str:
    head = len(digits) % 3 or 3
    return ",".join([digits[:head]] + [digits[i:i + 3] for i in range(head, len(digits), 3)])


def _num_layout(toks):
    """Indices of the integer, decimal, exponent placeholders, and what each comma does."""
    dot = next((i for i, t in enumerate(toks) if t[0] == "."), None)
    ex = next((i for i, t in enumerate(toks) if t[0] == "E"), None)
    end_int = min(x for x in (dot, ex, len(toks)) if x is not None)
    end_dec = ex if ex is not None else len(toks)
    int_ph = [i for i in range(end_int) if toks[i][0] == "d"]
    dec_ph = [i for i in range(end_int, end_dec) if toks[i][0] == "d"] if dot is not None and dot < end_dec else []
    exp_ph = [i for i in range(ex + 1, len(toks)) if toks[i][0] == "d"] if ex is not None else []
    grouping, scale, comma_role = False, 0, {}
    num_end = end_dec
    for i in range(num_end):
        if toks[i][0] != ",":
            continue
        before = any(toks[j][0] == "d" for j in range(i))
        after_int = any(toks[j][0] == "d" for j in range(i + 1, end_int)) if i < end_int else False
        if before and after_int:
            grouping = True; comma_role[i] = ""
        elif before:
            scale += 1; comma_role[i] = ""
        else:
            comma_role[i] = ","
    pct = sum(1 for t in toks if t[0] == "%")
    plan = None
    digits = int_ph + dec_ph + ([dot] if dot is not None else [])
    if (ex is None and digits and not any(t[0] in ("/", "gen") for t in toks)
            and sum(1 for t in toks if t[0] == ".") <= 1):
        lo, hi = min(digits), max(digits)
        iph = [toks[i][1] for i in int_ph]
        zeros = next((len(iph) - k for k, c in enumerate(iph) if c == "0"), 0)
        if (all(toks[i][0] in ("d", ",", ".") for i in range(lo, hi + 1)) and zeros <= 1
                and not any(toks[i][1] == "?" for i in int_ph + dec_ph)):
            def lit(rng):
                return "".join(toks[i][1] if toks[i][0] == "lit" else comma_role.get(i, ",") if toks[i][0] == ","
                               else toks[i][0] if toks[i][0] == "%" else "" for i in rng)
            plan = (lit(range(lo)), lit(range(hi + 1, len(toks))), Decimal(1).scaleb(-len(dec_ph)), zeros,
                    "".join(toks[i][1] for i in dec_ph))
    return dot, ex, int_ph, dec_ph, exp_ph, grouping, scale, comma_role, pct, plan


def _fmt_num(sec: _Section, x: float) -> str:
    toks = sec.toks
    lay = sec.fmt
    if lay is None:
        lay = sec.fmt = _num_layout(toks)
    dot, ex, int_ph, dec_ph, exp_ph, grouping, scale, comma_role, pct, plan = lay
    if pct:
        x *= 100 ** pct
    if scale:
        x /= 1000 ** scale
    if plan is not None:                                    # one run of digits with literals around it
        prefix, suffix, q, int_digits, dec_kinds = plan
        ip, _, fp = format(_dec15(x).quantize(q, ROUND_HALF_UP), ",f" if grouping else "f").partition(".")
        if ip == "0" and not int_digits:
            ip = ""
        k = len(fp)
        while k and dec_kinds[k - 1] == "#" and fp[k - 1] == "0":
            k -= 1
        return prefix + ip + ("." + fp[:k] if dot is not None else "") + suffix
    if ex is None and any(t[0] == "/" for t in toks):
        return _fmt_frac(toks, x)
    q = Decimal(1).scaleb(-len(dec_ph))
    out: dict = {}
    d = _dec15(x)
    if ex is not None:
        ni = len(int_ph)
        eng = ni > 1 and any(toks[i][1] == "#" for i in int_ph)
        e = 0
        if d != 0:
            e0 = d.adjusted()                                # floor(log10(x))
            e = e0 - (e0 % ni) if eng else (e0 - ni + 1 if ni else e0 + 1)
            if d.scaleb(-e).quantize(q, ROUND_HALF_UP) >= Decimal(10) ** ni:
                e += ni if eng else 1
        d = d.scaleb(-e)
        for i, s in zip(exp_ph, _fill_int(str(abs(e)), [toks[j][1] for j in exp_ph])):
            out[i] = s
        out[ex] = "E" + ("-" if e < 0 else "+" if toks[ex][1] == "+" else "")
    ip, _, fp = format(d.quantize(q, ROUND_HALF_UP), "f").partition(".")
    fp = fp.ljust(len(dec_ph), "0")[:len(dec_ph)]
    ip = ip.lstrip("0")
    iph = [toks[i][1] for i in int_ph]
    if grouping and int_ph:
        zeros = next((len(iph) - k for k, c in enumerate(iph) if c == "0"), 0)
        out[int_ph[0]] = _group(ip.rjust(zeros, "0")) if (ip or zeros) else ""
        for i in int_ph[1:]:
            out[i] = ""
    elif int_ph:
        for i, s in zip(int_ph, _fill_int(ip, iph)):
            out[i] = s
    for i, s in zip(dec_ph, _fill_dec(fp, [toks[i][1] for i in dec_ph])):
        out[i] = s
    res = []
    for i, t in enumerate(toks):
        k = t[0]
        if i in out:
            res.append(out[i])
        elif k == "lit":
            res.append(t[1])
        elif k == ".":
            res.append((ip if not int_ph else "") + "." if i == dot else ".")
        elif k == ",":
            res.append(comma_role.get(i, ","))
        elif k in ("%", "/"):
            res.append(k)
        elif k == "gen":
            res.append(general(x))
    return "".join(res)


def _fmt_frac(toks, x: float) -> str:
    sl = next(i for i, t in enumerate(toks) if t[0] == "/")
    j = sl
    while j > 0 and toks[j - 1][0] == "d":
        j -= 1
    num_ph = list(range(j, sl))
    int_ph = [i for i in range(j) if toks[i][0] == "d"]
    k = sl + 1
    while k < len(toks) and (toks[k][0] == "d" or (toks[k][0] == "lit" and toks[k][1].isdigit())):
        k += 1
    den_toks = range(sl + 1, k)
    fixed = any(toks[i][0] == "lit" for i in den_toks)
    x = float(_dec15(x))
    ip = math.floor(x) if int_ph else 0
    frac = x - ip
    if fixed:
        den = int("".join("0" if toks[i][0] == "d" else toks[i][1] for i in den_toks))
        num = int(Decimal(frac * den).quantize(Decimal(1), ROUND_HALF_UP))
    else:
        fr = Fraction(frac).limit_denominator(10 ** max(len(den_toks), 1) - 1)
        num, den = fr.numerator, fr.denominator
    if int_ph and num == den:
        ip, num = ip + 1, 0
    whole = num == 0
    res = []
    if int_ph:
        filled = dict(zip(int_ph, _fill_int(str(ip) if ip else ("0" if whole else ""), [toks[i][1] for i in int_ph])))
    else:
        filled = {}
    for i in range(j):                                      # integer part and what precedes the numerator
        t = toks[i]
        if i in filled:
            res.append(filled[i])
        elif t[0] == "lit" and not (whole and int_ph and i > int_ph[-1]):
            res.append(t[1])
    if whole and not int_ph:
        res.append("0")
    elif not whole:
        res.append("".join(_fill_int(str(num), [toks[i][1] for i in num_ph])) + "/" + str(den))
    for t in toks[k:]:
        if t[0] == "lit":
            res.append(t[1])
        elif t[0] in ("%", ","):
            res.append(t[0])
    return "".join(res)


# ---------------------------------------------------------------------------------------------- dates

def _date_parts(days: int, d1904: bool):
    """(year, month, day, weekday Monday=0) of a day serial, as Excel and Google Sheets show it."""
    if d1904:
        d = dt.date(1904, 1, 1) + dt.timedelta(days=days)
        return d.year, d.month, d.day, d.weekday()
    if 0 <= days <= 60:                                    # Excel: 1 = 1 Jan 1900, 0 = "0 Jan 1900", 60 = 29 Feb 1900
        wd = (days + 5) % 7                                # Excel's weekdays here are a day off; keep them
        if days == 0:
            return 1900, 1, 0, wd
        if days == 60:
            return 1900, 2, 29, wd
        d = dt.date(1899, 12, 31) + dt.timedelta(days=days)
        return d.year, d.month, d.day, wd
    d = dt.date(1899, 12, 30) + dt.timedelta(days=days)   # below 0: Google Sheets' dates before 1900
    return d.year, d.month, d.day, d.weekday()


def _fmt_date(sec: _Section, v: float, d1904: bool) -> str:
    toks = sec.toks
    lay = sec.fmt
    if lay is None:
        fd = 0                                             # fractional-second digits
        for i, t in enumerate(toks):
            if t[0] == "." and i + 1 < len(toks) and toks[i + 1] == ("d", "0"):
                k = i + 1
                while k < len(toks) and toks[k] == ("d", "0"):
                    k += 1
                fd = max(fd, k - i - 1)
        ampm = any(t[0] == "ampm" for t in toks)
        minute = set()
        named = [(i, t) for i, t in enumerate(toks) if t[0] in ("dt", "el")]
        for n, (i, t) in enumerate(named):
            if t[0] == "dt" and t[1] == "m" and t[2] <= 2:
                prev = named[n - 1][1] if n else None
                nxt = named[n + 1][1] if n + 1 < len(named) else None
                if (prev and prev[1] == "h") or (nxt and nxt[1] == "s"):
                    minute.add(i)
        lay = sec.fmt = (fd, ampm, minute)
    fd, ampm, minute = lay
    neg = v < 0 and any(t[0] == "el" for t in toks)
    if neg:
        v = -v
    scale = 10 ** fd
    upd = 86400 * scale
    total = math.floor(v * upd + 0.5)
    days, rem = divmod(total, upd)
    y = mo = dd = wd = None
    secs_total, frac = divmod(rem, scale)
    hh, r2 = divmod(secs_total, 3600)
    mi, ss = divmod(r2, 60)
    out = []
    i = 0
    while i < len(toks):
        t = toks[i]
        k = t[0]
        if k == "dt":
            c, n = t[1], t[2]
            if c in "ymdbe" and y is None and not (c == "m" and i in minute):
                y, mo, dd, wd = _date_parts(days, d1904)
            if c == "y" or c == "e":
                out.append(f"{y % 100:02d}" if (c == "y" and n <= 2) else f"{y:04d}" if y >= 0 else str(y))
            elif c == "b":
                out.append(f"{(y + 543) % 100:02d}" if n <= 2 else str(y + 543))
            elif c == "m" and i in minute:
                out.append(f"{mi:02d}" if n >= 2 else str(mi))
            elif c == "m":
                out.append(str(mo) if n == 1 else f"{mo:02d}" if n == 2 else _MONTHS[mo - 1][:3] if n == 3
                           else _MONTHS[mo - 1][0] if n == 5 else _MONTHS[mo - 1])
            elif c == "d":
                out.append(str(dd) if n == 1 else f"{dd:02d}" if n == 2 else _DAYS[wd][:3] if n == 3 else _DAYS[wd])
            elif c == "h":
                h = (hh % 12 or 12) if ampm else hh
                out.append(f"{h:02d}" if n >= 2 else str(h))
            elif c == "s":
                out.append(f"{ss:02d}" if n >= 2 else str(ss))
            # g (era): nothing
        elif k == "el":
            c, n = t[1], t[2]
            val = total // scale // (3600 if c == "h" else 60 if c == "m" else 1)
            out.append(("-" if neg else "") + str(val).rjust(n, "0"))
            neg = False
        elif k == "ampm":
            pm = hh >= 12
            txt = t[1]
            if txt.upper() == "AM/PM":
                s = "PM" if pm else "AM"
                out.append(s.lower() if txt == "am/pm" else s)
            else:
                s = "P" if pm else "A"
                out.append(s.lower() if txt[0].islower() else s)
        elif k == "." and i + 1 < len(toks) and toks[i + 1] == ("d", "0") and fd:
            j = i + 1
            while j < len(toks) and toks[j] == ("d", "0"):
                j += 1
            out.append("." + str(frac).rjust(fd, "0")[:j - i - 1])
            i = j
            continue
        elif k == "lit":
            out.append(t[1])
        elif k == "d":
            out.append(t[1] if t[1] != "?" else " ")
        elif k in (".", ",", "%", "/"):
            out.append(k)
        i += 1
    return "".join(out)


# ---------------------------------------------------------------------------------------------- entry points

def format_number(v: float, code: str, date1904: bool = False) -> str:
    """The text a spreadsheet shows for number v under format code. Anything it cannot render falls back to
    General (format_number.fallbacks counts those)."""
    if not code or code == "General":
        return general(v)
    try:
        f = _compile(code)
        sec, sign = _choose(f, v)
        kind = sec.kind
        if kind == "gen":
            body = "".join(general(abs(v) if not sign and v < 0 else v) if t[0] == "gen" else
                           t[1] if t[0] == "lit" else "" for t in sec.toks)
            return " ".join(body.split())
        if kind == "date":
            return _fmt_date(sec, v, date1904)
        if kind == "lit":
            return " ".join("".join(t[1] if t[0] == "lit" else t[0] if t[0] in (".", ",", "%", "/") else ""
                                    for t in sec.toks).split())
        if kind == "text":                                  # "@" applied to a number: shown as General
            return general(v)
        s = _fmt_num(sec, abs(v))
        if " " in s:
            s = " ".join(s.split())
        if sign and any(ch in "123456789" for ch in s):
            s = "-" + s
        return s
    except (ArithmeticError, ValueError, OverflowError, IndexError, KeyError, StopIteration):
        format_number.fallbacks += 1
        return general(v)


format_number.fallbacks = 0


def format_text(s: str, code: str) -> str:
    """A string under a format code: its text section with "@" replaced by the string; else the string."""
    if not code or code == "General" or code == "@":
        return s
    try:
        f = _compile(code)
    except (ValueError, IndexError):
        return s
    if f.text is None:
        return s
    out = []
    for t in f.text.toks:
        if t[0] == "@":
            out.append(s)
        elif t[0] == "lit":
            out.append(t[1])
    return "".join(out).strip(" ") if "@" in code else s
