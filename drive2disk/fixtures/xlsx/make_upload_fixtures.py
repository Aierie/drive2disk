#!/usr/bin/env python3
"""Builds the synthetic xlsx fixtures that are not Google exports, from hand-written SpreadsheetML (stdlib only,
deterministic bytes). Each case gets input.xlsx and case.json; expected.txt comes from
`python3 tools/new_fixture.py --regen xlsx`.

  upload-number-formats   one value per row under a number format (ECMA-376 18.8.30 built-in ids, locale ids,
                          18.8.31 custom codes), with what Excel displays for it
  upload-structure        tab order, hidden and very hidden tabs, a chart sheet, hidden rows and columns, merged
                          cells, rich text and phonetic runs, inline strings, booleans, errors, formulas with and
                          without a cached value, cells without references, a wrong dimension, _xHHHH_ escapes,
                          threaded comments with persons, legacy notes with author prefixes and the threaded-copy
                          preamble, headers and footers, a drawing with a text box, a sheet with prefixed elements
  upload-1904             the 1904 date system
"""
from __future__ import annotations

import datetime as dt
import json
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

HERE = Path(__file__).resolve().parent
NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NSR = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


def write_zip(path: Path, parts: dict[str, str]) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(parts, key=lambda n: (n != "[Content_Types].xml", n)):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, parts[name].encode("utf-8"))


def rels(items: list[tuple[str, str, str]]) -> str:
    body = "".join(f'<Relationship Id="{i}" Type="{t if t.startswith("http") else RT + t}" Target={quoteattr(tg)}/>'
                   for i, t, tg in items)
    return HEAD + f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{body}</Relationships>'


def content_types(overrides: dict[str, str]) -> str:
    o = "".join(f'<Override PartName="/{p}" ContentType="{c}"/>' for p, c in sorted(overrides.items()))
    return HEAD + ('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   f'<Default Extension="xml" ContentType="application/xml"/>{o}</Types>')


CT = "application/vnd.openxmlformats-officedocument.spreadsheetml."


class Styles:
    """cellXfs built on demand: style(code_or_builtin_id) -> xf index."""

    def __init__(self):
        self.custom: dict[str, int] = {}
        self.xfs: list[int] = [0]

    def __call__(self, fmt) -> int:
        if isinstance(fmt, int):
            fid = fmt
        else:
            fid = self.custom.setdefault(fmt, 164 + len(self.custom))
        if fid not in self.xfs:
            self.xfs.append(fid)
        return self.xfs.index(fid)

    def xml(self) -> str:
        nf = "".join(f'<numFmt numFmtId="{i}" formatCode={quoteattr(c)}/>' for c, i in self.custom.items())
        apply = ' applyNumberFormat="1"'
        xf = "".join(f'<xf numFmtId="{i}" fontId="0" fillId="0" borderId="0" xfId="0"{apply if i else ""}/>'
                     for i in self.xfs)
        return HEAD + (f'<styleSheet xmlns="{NS}"><numFmts count="{len(self.custom)}">{nf}</numFmts>'
                       '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
                       '<fills count="1"><fill><patternFill patternType="none"/></fill></fills>'
                       '<borders count="1"><border/></borders>'
                       '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
                       f'<cellXfs count="{len(self.xfs)}">{xf}</cellXfs>'
                       '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
                       '</styleSheet>')


class SST:
    def __init__(self):
        self.items: list[str] = []          # raw <si> inner XML

    def add(self, text: str | None = None, raw: str | None = None) -> int:
        self.items.append(raw if raw is not None else f"<t xml:space=\"preserve\">{escape(text)}</t>")
        return len(self.items) - 1

    def xml(self) -> str:
        return HEAD + (f'<sst xmlns="{NS}" count="{len(self.items)}" uniqueCount="{len(self.items)}">'
                       + "".join(f"<si>{i}</si>" for i in self.items) + "</sst>")


def sheet(rows: str, before: str = "", after: str = "", dim: str = "A1") -> str:
    return HEAD + (f'<worksheet xmlns="{NS}" xmlns:r="{NSR}"><dimension ref="{dim}"/>{before}'
                   f'<sheetData>{rows}</sheetData>{after}</worksheet>')


def workbook(sheets: list[tuple[str, str, str]], pr: str = "<workbookPr/>") -> str:
    s = "".join(f'<sheet name={quoteattr(n)} sheetId="{k + 1}"' + (f' state="{st}"' if st else "") + f' r:id="{rid}"/>'
                for k, (n, st, rid) in enumerate(sheets))
    return HEAD + f'<workbook xmlns="{NS}" xmlns:r="{NSR}">{pr}<bookViews><workbookView/></bookViews><sheets>{s}</sheets></workbook>'


def case_json(d: Path, case: dict) -> None:
    (d / "case.json").write_text(json.dumps(case, indent=1, ensure_ascii=False) + "\n")


# ------------------------------------------------------------------------------------------- number formats

FORMATS = [  # (label, value, format: built-in id or code, what Excel displays)
    ("nf-builtin-2", 1234.5, 2, "1234.50"),
    ("nf-builtin-3", 1234567.891, 3, "1,234,568"),
    ("nf-builtin-4", 5560.69, 4, "5,560.69"),
    ("nf-builtin-7-currency-negative", -1234.5, 7, "($1,234.50)"),
    ("nf-builtin-9", 0.256, 9, "26%"),
    ("nf-builtin-10", 0.12345, 10, "12.35%"),
    ("nf-builtin-11", 123456, 11, "1.23E+05"),
    ("nf-builtin-12", 1.25, 12, "1 1/4"),
    ("nf-builtin-13", 0.3125, 13, "5/16"),
    ("nf-builtin-14", 46096, 14, "3/15/2026"),
    ("nf-builtin-15", 46096, 15, "15-Mar-26"),
    ("nf-builtin-18", 0.75, 18, "6:00 PM"),
    ("nf-builtin-22", 46096.5, 22, "3/15/2026 12:00"),
    ("nf-builtin-37-negative", -1234, 37, "(1,234)"),
    ("nf-builtin-43-negative", -1234.5, 43, "(1,234.50)"),
    ("nf-builtin-44-zero", 0, 44, "$-"),
    ("nf-builtin-44", 1234.5, 44, "$1,234.50"),
    ("nf-builtin-46-elapsed", 1.5, 46, "36:00:00"),
    ("nf-builtin-47", 1.5 / 86400, 47, "0001.5"),
    ("nf-builtin-48", 12345, 48, "12.3E+3"),
    ("nf-builtin-49-text", 7123, 49, "7123"),
    ("nf-locale-id-31", 46096, 31, "3/15/2026"),
    ("nf-red-negative", -42.5, "#,##0.00;[Red]-#,##0.00", "-42.50"),
    ("nf-paren-negative", -42.5, "#,##0.00_);[Red](#,##0.00)", "(42.50)"),
    ("nf-zero-section", 0, '#,##0.00;-#,##0.00;"zero"', "zero"),
    ("nf-condition-big", 1500, '[>=1000]"big "#,##0;[<0]"neg "0;"small "0', "big 1,500"),
    ("nf-condition-negative", -7, '[>=1000]"big "#,##0;[<0]"neg "0;"small "0', "neg 7"),
    ("nf-condition-else", 7, '[>=1000]"big "#,##0;[<0]"neg "0;"small "0', "small 7"),
    ("nf-quoted-literal", 12.5, '"Total: "0.0" units"', "Total: 12.5 units"),
    ("nf-escaped-literal", 12.5, "0.0\\ \\k\\g", "12.5 kg"),
    ("nf-thousands", 9876543.21, "#,##0.00", "9,876,543.21"),
    ("nf-scale-thousands", 1234567, '#,##0,"K"', "1,235K"),
    ("nf-scale-millions", 1234567, '0.0,,"M"', "1.2M"),
    ("nf-percent", 0.0525, "0.00%", "5.25%"),
    ("nf-scientific-small", 0.000123, "0.00E+00", "1.23E-04"),
    ("nf-fraction-eighths", 2.375, "# ?/8", "2 3/8"),
    ("nf-currency-euro-locale", 1234.5, "[$€-407]#,##0.00", "€1,234.50"),
    ("nf-currency-code-suffix", 1234.5, "#,##0.00 [$GBP]", "1,234.50 GBP"),
    ("nf-currency-euro2", 1234.5, "[$€-x-euro2] #,##0.00", "€ 1,234.50"),
    ("nf-date-long", 46096, "dddd, mmmm d, yyyy", "Sunday, March 15, 2026"),
    ("nf-date-time", 46096.75, "yyyy-mm-dd hh:mm:ss", "2026-03-15 18:00:00"),
    ("nf-system-long-date", 46096, "[$-F800]dddd\\,\\ mmmm\\ dd\\,\\ yyyy", "Sunday, March 15, 2026"),
    ("nf-time-ampm", 0.6041666666666666, "h:mm AM/PM", "2:30 PM"),
    ("nf-elapsed-minutes", 0.0625, "[mm]:ss", "90:00"),
    ("nf-fractional-seconds", 1.25 / 86400, "mm:ss.00", "00:01.25"),
    ("nf-month-then-minute", 46096.5104166667, "m/d h:mm", "3/15 12:15"),
    ("nf-1900-leap-day", 60, "yyyy-mm-dd", "1900-02-29"),
    ("nf-phone-literals", 5551234567, "(000) 000-0000", "(555) 123-4567"),
    ("nf-leading-zeros", 2134, "00000", "02134"),
    ("nf-colour-index", 5, "[Color10]0.0", "5.0"),
    ("nf-padding", 1234, "#,##0_);(#,##0)", "1,234"),
    ("nf-general-float", 0.30000000000000004, 0, "0.3"),
    ("nf-general-big", 1e20, 0, "1E+20"),
    ("nf-15-digits", 4417000012345678, 1, "4417000012345680"),
    ("nf-round-half-up", 2.675, "0.00", "2.68"),
]
TEXT_FORMAT = ("nf-text-section", "TEXT-FMT-MARK", '0.00;-0.00;0.00;"Ref: "@', "Ref: TEXT-FMT-MARK")


def number_formats() -> None:
    d = HERE / "upload-number-formats"
    d.mkdir(exist_ok=True)
    st, sst = Styles(), SST()
    rows = []
    for r, (label, value, fmt, _) in enumerate(FORMATS, start=1):
        rows.append(f'<row r="{r}"><c r="A{r}" t="s"><v>{sst.add(label)}</v></c>'
                    f'<c r="B{r}" s="{st(fmt)}"><v>{value!r}</v></c></row>')
    r = len(FORMATS) + 1
    label, text, code, _ = TEXT_FORMAT
    rows.append(f'<row r="{r}"><c r="A{r}" t="s"><v>{sst.add(label)}</v></c>'
                f'<c r="B{r}" s="{st(code)}" t="s"><v>{sst.add(text)}</v></c></row>')
    parts = {
        "[Content_Types].xml": content_types({"xl/workbook.xml": CT + "sheet.main+xml",
                                              "xl/worksheets/sheet1.xml": CT + "worksheet+xml",
                                              "xl/styles.xml": CT + "styles+xml",
                                              "xl/sharedStrings.xml": CT + "sharedStrings+xml"}),
        "_rels/.rels": rels([("rId1", RT + "officeDocument", "xl/workbook.xml")]),
        "xl/workbook.xml": workbook([("Formats", "", "rId1")]),
        "xl/_rels/workbook.xml.rels": rels([("rId1", "worksheet", "worksheets/sheet1.xml"),
                                            ("rId2", "styles", "styles.xml"),
                                            ("rId3", "sharedStrings", "sharedStrings.xml")]),
        "xl/worksheets/sheet1.xml": sheet("".join(rows), dim=f"A1:B{r}"),
        "xl/styles.xml": st.xml(),
        "xl/sharedStrings.xml": sst.xml(),
    }
    write_zip(d / "input.xlsx", parts)
    allf = FORMATS + [TEXT_FORMAT]
    case_json(d, {
        "origin": "upload",
        "source": "stdlib-generated by fixtures/xlsx/make_upload_fixtures.py (synthetic): one number per row under a "
                  "built-in id (no numFmt written, as Excel files leave them out), a locale id, or a custom code",
        "markers": {f"number_formats.{label[3:]}": f"{label}\t{exp}" for label, _, _, exp in allf},
        "method": "office",
        "notes": "Expected values are what Excel (en-US) displays. Built-in ids 5-8 and 41-44 depend on the locale; "
                 "the handler uses en-US, as Excel writes those codes out in its own files anyway.",
    })


# ------------------------------------------------------------------------------------------- structure

BOILERPLATE = ("[Threaded comment]\n\nYour version of Excel allows you to read this threaded comment; however, any "
               "edits to it will get removed if the file is opened in a newer version of Excel. Learn more: "
               "https://go.microsoft.com/fwlink/?linkid=870924\n\nComment:\n    LEGACY-THREAD-MARK\nReply:\n    "
               "LEGACY-REPLY-MARK")


def structure() -> None:
    d = HERE / "upload-structure"
    d.mkdir(exist_ok=True)
    st, sst = Styles(), SST()
    s2, sgen = st(4), st(0)
    S = lambda text: sst.add(text)   # noqa: E731
    rich = sst.add(raw='<r><rPr><b/></rPr><t>RICH-</t></r><r><t>TEXT-MARK</t></r>'
                       '<rPh sb="0" eb="1"><t>PHONETIC-MUST-NOT-APPEAR</t></rPh><phoneticPr fontId="0"/>')
    escaped = sst.add(raw="<t>LINE-ONE_x000D_\nLINE-TWO and UNDER_x005F_x0041_SCORE</t>")
    data_rows = (
        f'<row r="1"><c r="A1" t="s"><v>{S("Item")}</v></c><c r="B1" t="s"><v>{S("Amount")}</v></c>'
        f'<c r="C1" t="s"><v>{S("Internal")}</v></c><c r="D1" t="s"><v>{S("Flag")}</v></c></row>'
        f'<row r="2"><c r="A2" t="s"><v>{rich}</v></c><c r="B2" s="{s2}"><v>1234.5</v></c>'
        f'<c r="C2" t="s"><v>{S("HIDDEN-COL-VALUE")}</v></c><c r="D2" t="b"><v>1</v></c></row>'
        f'<row r="3" hidden="1"><c r="A3" t="s"><v>{S("HIDDEN-ROW-MARK")}</v></c><c r="B3" s="{s2}"><v>99.5</v></c>'
        f'<c r="D3" t="b"><v>0</v></c></row>'
        '<row r="4"><c r="A4" t="inlineStr"><is><r><t>INLINE-</t></r><r><rPr><i/></rPr><t>MARK</t></r>'
        '<rPh sb="0" eb="1"><t>INLINE-PHONETIC</t></rPh></is></c><c r="B4" t="e"><v>#N/A</v></c>'
        '<c r="D4" t="e"><v>#DIV/0!</v></c></row>'
        f'<row r="5"><c r="A5" t="s"><v>{S("MERGED-ANCHOR")}</v></c><c r="B5" t="s"><v>{S("STRAY-MERGED-VALUE")}</v></c>'
        f'<c r="D5" t="s"><v>{S("AFTER-MERGE")}</v></c></row>'
        f'<row r="6"><c r="A6" t="s"><v>{S("FORMULA-CACHED")}</v></c><c r="B6" s="{s2}"><f>SUM(B2:B3)</f><v>1334</v></c>'
        '<c r="D6" t="str"><f>UPPER(A6)&amp;"-RESULT"</f><v>STR-RESULT-MARK</v></c></row>'
        f'<row r="7"><c r="A7" t="s"><v>{S("FORMULA-NO-CACHE")}</v></c><c r="B7" s="{s2}"><f>B2*2</f></c></row>'
        f'<row><c t="s"><v>{S("NO-REF-A")}</v></c><c s="{sgen}"><v>0.30000000000000004</v></c></row>'
        f'<row r="12"><c r="F12" t="s"><v>{S("FAR-CELL")}</v></c></row>'
        f'<row r="13"><c r="A13" t="s"><v>{escaped}</v></c></row>'
    )
    data = sheet(data_rows, dim="A1:B2",
                 before='<cols><col min="3" max="3" width="9" hidden="1" customWidth="1"/></cols>',
                 after='<mergeCells count="1"><mergeCell ref="A5:C5"/></mergeCells><legacyDrawing r:id="rId2"/>')
    legacy = HEAD + (f'<comments xmlns="{NS}"><authors><author>Fixture Author</author><author>tc={{00000000-0000-0000-0000-000000000002}}</author></authors>'
                     '<commentList>'
                     '<comment ref="B2" authorId="0"><text><r><rPr><b/></rPr><t>Fixture Author:</t></r>'
                     '<r><t xml:space="preserve">\nNOTE-MARK about the amount</t></r></text></comment>'
                     f'<comment ref="D2" authorId="1"><text><t xml:space="preserve">{escape(BOILERPLATE)}</t></text></comment>'
                     '</commentList></comments>')
    summary_rows = (f'<row r="1"><c r="A1" t="s"><v>{S("SUMMARY-MARK")}</v></c><c r="B1" s="{s2}"><v>77777.77</v></c></row>')
    summary = sheet(summary_rows, dim="A1:B1",
                    after='<headerFooter><oddHeader>&amp;L&amp;"Arial,Bold"HEADER-MARK&amp;RPage &amp;P of &amp;N</oddHeader>'
                          '<oddFooter>&amp;CFOOTER-MARK &amp;A &amp;&amp; more</oddFooter></headerFooter>'
                          '<drawing r:id="rId3"/><legacyDrawing r:id="rId4"/>')
    tid = "{00000000-0000-0000-0000-000000000001}"
    pid = "{00000000-0000-0000-0000-0000000000aa}"
    threaded = HEAD + ('<ThreadedComments xmlns="http://schemas.microsoft.com/office/spreadsheetml/2018/threadedcomments">'
                       f'<threadedComment ref="A1" dT="2026-01-02T03:04:05.00" personId="{pid}" id="{tid}" done="1">'
                       '<text>THREADED-MARK on the summary</text></threadedComment>'
                       f'<threadedComment ref="A1" dT="2026-01-02T03:05:05.00" personId="{pid}" '
                       'id="{00000000-0000-0000-0000-000000000003}" parentId="' + tid + '"><text>THREAD-REPLY-MARK</text>'
                       '</threadedComment></ThreadedComments>')
    legacy_copy = HEAD + (f'<comments xmlns="{NS}"><authors><author>tc={tid}</author></authors><commentList>'
                          f'<comment ref="A1" authorId="0"><text><t>{escape(BOILERPLATE.replace("LEGACY-", "COPY-"))}</t>'
                          '</text></comment></commentList></comments>')
    persons = HEAD + ('<personList xmlns="http://schemas.microsoft.com/office/spreadsheetml/2018/threadedcomments">'
                      f'<person displayName="Fixture Author" id="{pid}" userId="fixture@example.invalid" providerId="None"/>'
                      '</personList>')
    drawing = HEAD + ('<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
                      'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><xdr:twoCellAnchor>'
                      '<xdr:from><xdr:col>3</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>1</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from>'
                      '<xdr:to><xdr:col>6</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>5</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:to>'
                      '<xdr:sp><xdr:nvSpPr><xdr:cNvPr id="2" name="TextBox 1"/><xdr:cNvSpPr txBox="1"/></xdr:nvSpPr>'
                      '<xdr:spPr/><xdr:txBody><a:bodyPr/><a:p><a:r><a:t>DRAWING-TEXTBOX-MARK</a:t></a:r></a:p></xdr:txBody>'
                      '</xdr:sp><xdr:clientData/></xdr:twoCellAnchor></xdr:wsDr>')
    secret = sheet(f'<row r="1"><c r="A1" t="s"><v>{S("SECRET-TAB-MARK")}</v></c></row>')
    deep = HEAD + (f'<x:worksheet xmlns:x="{NS}" xmlns:r="{NSR}"><x:sheetData><x:row r="2">'
                   '<x:c r="B2" t="inlineStr"><x:is><x:t>VERY-HIDDEN-MARK</x:t></x:is></x:c>'
                   f'<x:c r="C2" s="{s2}"><x:v>4321</x:v></x:c></x:row></x:sheetData></x:worksheet>')
    chartsheet = HEAD + f'<chartsheet xmlns="{NS}" xmlns:r="{NSR}"><sheetViews><sheetView workbookViewId="0"/></sheetViews></chartsheet>'
    tc = "http://schemas.microsoft.com/office/2017/10/relationships/threadedComment"
    parts = {
        "[Content_Types].xml": content_types({"xl/workbook.xml": CT + "sheet.main+xml",
                                              **{f"xl/worksheets/sheet{i}.xml": CT + "worksheet+xml" for i in (1, 2, 3, 4)},
                                              "xl/chartsheets/sheet1.xml": CT + "chartsheet+xml",
                                              "xl/styles.xml": CT + "styles+xml", "xl/sharedStrings.xml": CT + "sharedStrings+xml",
                                              "xl/comments1.xml": CT + "comments+xml", "xl/comments2.xml": CT + "comments+xml",
                                              "xl/threadedComments/threadedComment1.xml": "application/vnd.ms-excel.threadedcomments+xml",
                                              "xl/persons/person.xml": "application/vnd.ms-excel.person+xml",
                                              "xl/drawings/drawing1.xml": "application/vnd.openxmlformats-officedocument.drawing+xml"}),
        "_rels/.rels": rels([("rId1", RT + "officeDocument", "xl/workbook.xml")]),
        "xl/workbook.xml": workbook([("Summary & <Notes>", "", "rId3"), ("Data", "", "rId1"), ("Secret", "hidden", "rId2"),
                                     ("Deep", "veryHidden", "rId4"), ("Chart1", "", "rId5")]),
        "xl/_rels/workbook.xml.rels": rels([("rId1", "worksheet", "worksheets/sheet1.xml"),
                                            ("rId2", "worksheet", "/xl/worksheets/sheet2.xml"),
                                            ("rId3", "worksheet", "worksheets/sheet3.xml"),
                                            ("rId4", "worksheet", "worksheets/sheet4.xml"),
                                            ("rId5", "chartsheet", "chartsheets/sheet1.xml"),
                                            ("rId6", "styles", "/xl/styles.xml"),
                                            ("rId7", "sharedStrings", "sharedStrings.xml"),
                                            ("rId8", "http://schemas.microsoft.com/office/2017/10/relationships/person", "persons/person.xml")]),
        "xl/worksheets/sheet1.xml": data,
        "xl/worksheets/_rels/sheet1.xml.rels": rels([("rId1", "comments", "../comments1.xml"),
                                                     ("rId2", "vmlDrawing", "../drawings/vmlDrawing1.vml")]),
        "xl/worksheets/sheet2.xml": secret,
        "xl/worksheets/sheet3.xml": summary,
        "xl/worksheets/_rels/sheet3.xml.rels": rels([("rId1", "comments", "../comments2.xml"),
                                                     ("rId2", tc, "../threadedComments/threadedComment1.xml"),
                                                     ("rId3", "drawing", "../drawings/drawing1.xml"),
                                                     ("rId4", "vmlDrawing", "../drawings/vmlDrawing2.vml")]),
        "xl/worksheets/sheet4.xml": deep,
        "xl/chartsheets/sheet1.xml": chartsheet,
        "xl/comments1.xml": legacy,
        "xl/comments2.xml": legacy_copy,
        "xl/threadedComments/threadedComment1.xml": threaded,
        "xl/persons/person.xml": persons,
        "xl/drawings/drawing1.xml": drawing,
        "xl/styles.xml": st.xml(),
        "xl/sharedStrings.xml": sst.xml(),
    }
    write_zip(d / "input.xlsx", parts)
    case_json(d, {
        "origin": "upload",
        "source": "stdlib-generated by fixtures/xlsx/make_upload_fixtures.py (synthetic, Excel-style parts)",
        "markers": {
            "all_tabs.order": "Tab: Summary & <Notes>\nSUMMARY-MARK\t77,777.77",
            "all_tabs.escaped_name": "Tab: Summary & <Notes>",
            "all_tabs.chart_sheet": "Tab: Chart1 (chart)",
            "hidden_tabs.hidden": "Tab: Secret (hidden)\nSECRET-TAB-MARK",
            "hidden_tabs.very_hidden": "Tab: Deep (very hidden)\n\tVERY-HIDDEN-MARK\t4,321.00",
            "hidden_cells.column": "Internal\tFlag\t(hidden column C)",
            "hidden_cells.column_value": "HIDDEN-COL-VALUE\tTRUE\t(hidden column C)",
            "hidden_cells.row": "HIDDEN-ROW-MARK\t99.50\t\tFALSE\t(hidden row)",
            "merged_cells.once": "MERGED-ANCHOR\t\t\tAFTER-MERGE",
            "strings.rich_text": "RICH-TEXT-MARK\t1,234.50",
            "strings.inline": "INLINE-MARK\t#N/A\t\t#DIV/0!",
            "strings.escapes": "LINE-ONE LINE-TWO and UNDER_x0041_SCORE",
            "cells_as_displayed.boolean": "TRUE",
            "cells_as_displayed.error": "#DIV/0!",
            "cells_as_displayed.no_reference": "NO-REF-A\t0.3",
            "cells_as_displayed.outside_dimension": "\t\t\t\t\tFAR-CELL",
            "formula_results.number": "FORMULA-CACHED\t1,334.00\t\tSTR-RESULT-MARK",
            "formula_results.no_cached_value": "Formulas without cached values: B7",
            "headers_footers.header": "Header: HEADER-MARK\tPage [page] of [pages]",
            "headers_footers.footer": "Footer: FOOTER-MARK Summary & <Notes> & more",
            "comments.threaded": "'Summary & <Notes>'!A1 (resolved): THREADED-MARK on the summary",
            "comments.reply": "'Summary & <Notes>'!A1 reply: THREAD-REPLY-MARK",
            "comments.note_without_author": "Data!B2: NOTE-MARK about the amount",
            "comments.legacy_thread": "Data!D2: LEGACY-THREAD-MARK",
            "comments.legacy_reply": "Data!D2 reply: LEGACY-REPLY-MARK",
        },
        "absent": ["PHONETIC-MUST-NOT-APPEAR", "INLINE-PHONETIC", "STRAY-MERGED-VALUE", "B2*2", "SUM(", "UPPER(",
                   "Fixture Author", "Your version of Excel", "[Threaded comment]", "COPY-THREAD-MARK", "tc={",
                   "example.invalid", "_x000D_"],
        "lost": {"drawings_not_read": "DRAWING-TEXTBOX-MARK"},
        "method": "office",
        "notes": "Data's comments are legacy only (a note whose text starts with its author's name, and a threaded "
                 "comment's legacy copy with no threaded part); Summary has threaded comments, so its legacy copy "
                 "(COPY-THREAD-MARK) is skipped. The dimension says A1:B2; cells reach F12.",
    })


# ------------------------------------------------------------------------------------------- 1904

def date1904() -> None:
    d = HERE / "upload-1904"
    d.mkdir(exist_ok=True)
    st, sst = Styles(), SST()
    fmt = st("d mmm yyyy")
    vals = [("d1904-zero", 0), ("d1904-serial", 44000), ("d1904-datetime", 44000.5)]
    rows = []
    exp = {}
    for r, (label, v) in enumerate(vals, start=1):
        code = fmt if label != "d1904-datetime" else st("yyyy-mm-dd hh:mm")
        rows.append(f'<row r="{r}"><c r="A{r}" t="s"><v>{sst.add(label)}</v></c><c r="B{r}" s="{code}"><v>{v}</v></c></row>')
        when = dt.datetime(1904, 1, 1) + dt.timedelta(days=v)
        exp[label] = when.strftime("%Y-%m-%d %H:%M") if label == "d1904-datetime" else f"{when.day} {when:%b %Y}"
    parts = {
        "[Content_Types].xml": content_types({"xl/workbook.xml": CT + "sheet.main+xml",
                                              "xl/worksheets/sheet1.xml": CT + "worksheet+xml",
                                              "xl/styles.xml": CT + "styles+xml",
                                              "xl/sharedStrings.xml": CT + "sharedStrings+xml"}),
        "_rels/.rels": rels([("rId1", RT + "officeDocument", "xl/workbook.xml")]),
        "xl/workbook.xml": workbook([("Mac", "", "rId1")], pr='<workbookPr date1904="1"/>'),
        "xl/_rels/workbook.xml.rels": rels([("rId1", "worksheet", "worksheets/sheet1.xml"),
                                            ("rId2", "styles", "styles.xml"),
                                            ("rId3", "sharedStrings", "sharedStrings.xml")]),
        "xl/worksheets/sheet1.xml": sheet("".join(rows), dim="A1:B3"),
        "xl/styles.xml": st.xml(),
        "xl/sharedStrings.xml": sst.xml(),
    }
    write_zip(d / "input.xlsx", parts)
    case_json(d, {
        "origin": "upload",
        "source": "stdlib-generated by fixtures/xlsx/make_upload_fixtures.py (synthetic): workbookPr date1904=\"1\" "
                  "(old Excel for Mac files); serial 0 is 1 Jan 1904",
        "markers": {f"date1904.{k[6:]}": f"{k}\t{v}" for k, v in exp.items()},
        "method": "office",
    })


if __name__ == "__main__":
    number_formats()
    structure()
    date1904()
    print("wrote", ", ".join(p.name for p in sorted(HERE.iterdir()) if p.is_dir() and p.name.startswith("upload-")))
