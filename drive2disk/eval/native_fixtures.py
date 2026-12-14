#!/usr/bin/env python3
"""Office files carrying one marker string per feature, to be uploaded with conversion to native Google files.

    from native_fixtures import doc_features, sheet_features, slides_features, big_docx, MARKERS

Each feature carries a marker that appears nowhere else, so an export's extracted text shows exactly which features
came across. All content is synthetic.
"""
from __future__ import annotations

import datetime as dt
import io
import random
import re
import struct
import zlib
import zipfile

# feature -> marker text (amount-shaped markers test number formatting)
MARKERS = {
    "doc": {
        "body": "BODY-MARK invoice INV-LAB-0001 total 5,560.69",
        "heading": "HEADING-MARK",
        "table": "TABLE-MARK-CELL",
        "table_amount": "8,123.45",
        "header": "HEADER-MARK",
        "footer": "FOOTER-MARK",
        "footnote": "FOOTNOTE-MARK",
        "link_text": "LINK-MARK",
        "image_alt": "IMAGE-ALT-MARK",
        "comment": "COMMENT-MARK",          # added through the Drive API after conversion
    },
    "sheet": {
        "amount_display": "5,560.69",       # 5560.69 shown with #,##0.00
        "currency_display": "$1,234.50",    # $#,##0.00
        "date_display": "15 Mar 2026",      # d mmm yyyy
        "percent_display": "12.5%",
        "formula_label": "FORMULA-MARK",
        "formula_value": "9,876.54",        # =SUM(...) shown with #,##0.00
        "merged": "MERGED-MARK",
        "long_number": "4417000012345678",  # 16 digits: past float precision
        "leading_zero": "007123",           # text, must keep its zeros
        "second_tab": "SECOND-TAB-MARK",
        "second_amount": "77,777.77",
        "hidden_tab": "HIDDEN-TAB-MARK",
        "hidden_amount": "99,999.99",
        "hidden_col": "HIDDEN-COL-MARK",
        "cross_tab_formula": "77,777.77",   # =Second!B1 on the first tab (same text as second_amount)
        "comment": "SHEET-COMMENT-MARK",    # added through the Drive API
    },
    "slides": {
        "title": "SLIDE-TITLE-MARK",
        "body": "SLIDE-BODY-MARK total 5,560.69",
        "table": "SLIDE-TABLE-MARK",
        "notes": "NOTES-MARK 12,345.67",
        "slide3": "SLIDE3-MARK",
    },
}


def png(w: int, h: int, noise: bool, seed: int = 1) -> bytes:
    """A PNG, flat colour or incompressible noise."""
    rnd = random.Random(seed)
    if noise:
        raw = b"".join(b"\0" + rnd.randbytes(w * 3) for _ in range(h))
    else:
        raw = b"".join(b"\0" + bytes([200, 60, 40]) * w for _ in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


def _add_footnote(docx: bytes, anchor: str, note: str) -> bytes:
    """python-docx has no footnotes: add word/footnotes.xml and a reference after the anchor paragraph's text."""
    zin = zipfile.ZipFile(io.BytesIO(docx))
    out = io.BytesIO()
    W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    foot = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:footnotes {W}>'
            '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
            '<w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>'
            f'<w:footnote w:id="1"><w:p><w:pPr><w:pStyle w:val="FootnoteText"/></w:pPr><w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:footnoteRef/></w:r><w:r><w:t xml:space="preserve"> {note}</w:t></w:r></w:p></w:footnote>'
            '</w:footnotes>')
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for it in zin.infolist():
            data = zin.read(it.filename)
            if it.filename == "word/document.xml":
                s = data.decode()
                i = s.index(anchor)
                j = s.index("</w:r>", i) + len("</w:r>")
                s = s[:j] + '<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:footnoteReference w:id="1"/></w:r>' + s[j:]
                data = s.encode()
            elif it.filename == "word/_rels/document.xml.rels":
                s = data.decode().replace("</Relationships>", '<Relationship Id="rIdFoot1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/></Relationships>')
                data = s.encode()
            elif it.filename == "[Content_Types].xml":
                s = data.decode().replace("</Types>", '<Override PartName="/word/footnotes.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/></Types>')
                data = s.encode()
            z.writestr(it, data)
        z.writestr("word/footnotes.xml", foot)
    return out.getvalue()


def _hyperlink(paragraph, text: str, url: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    part = paragraph.part
    rid = part.relate_to(url, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink", is_external=True)
    h = OxmlElement("w:hyperlink"); h.set(qn("r:id"), rid)
    r = OxmlElement("w:r"); t = OxmlElement("w:t"); t.text = text; r.append(t); h.append(r)
    paragraph._p.append(h)


def doc_features() -> bytes:
    import docx
    from docx.shared import Inches
    m = MARKERS["doc"]
    d = docx.Document()
    sec = d.sections[0]
    sec.header.paragraphs[0].text = f"{m['header']} Harrowgate Tools Inc"
    sec.footer.paragraphs[0].text = f"{m['footer']} confidential"
    d.add_heading(f"{m['heading']} Lab invoice", 1)
    d.add_paragraph(m["body"])
    p = d.add_paragraph("See the source: ")
    _hyperlink(p, m["link_text"], "https://example.com/lab")
    t = d.add_table(rows=3, cols=3)
    t.style = "Table Grid"
    for i, row in enumerate([("Item", "Qty", "Amount"), (m["table"], "2", m["table_amount"]), ("Freight", "1", "120.00")]):
        for j, v in enumerate(row):
            t.cell(i, j).text = v
    d.add_paragraph("Picture follows.")
    pic = d.add_picture(io.BytesIO(png(400, 300, noise=True, seed=7)), width=Inches(3))
    # alt text on the picture
    docpr = pic._inline.docPr
    docpr.set("descr", m["image_alt"]); docpr.set("title", m["image_alt"])
    d.add_paragraph("Footnote anchor here.")
    d.add_paragraph("End of document.")
    bio = io.BytesIO(); d.save(bio)
    return _add_footnote(bio.getvalue(), "Footnote anchor here.", m["footnote"])


def sheet_features() -> bytes:
    import openpyxl
    m = MARKERS["sheet"]
    wb = openpyxl.Workbook()
    ws = wb.active; ws.title = "Ledger"
    ws["A1"], ws["B1"], ws["C1"], ws["D1"] = "Label", "Value", "Note", "Extra"
    rows = [
        ("amount", 5560.69, "#,##0.00"),
        ("currency", 1234.5, '"$"#,##0.00'),
        ("date", dt.datetime(2026, 3, 15), "d mmm yyyy"),
        ("percent", 0.125, "0.0%"),
    ]
    for i, (lab, v, fmt) in enumerate(rows, 2):
        ws.cell(i, 1, lab); c = ws.cell(i, 2, v); c.number_format = fmt
    ws["A6"] = "part1"; ws["B6"] = 9000.00; ws["B6"].number_format = "#,##0.00"
    ws["A7"] = "part2"; ws["B7"] = 876.54; ws["B7"].number_format = "#,##0.00"
    ws["A8"] = m["formula_label"]; ws["B8"] = "=SUM(B6:B7)"; ws["B8"].number_format = "#,##0.00"
    ws["A9"] = "cross-tab"; ws["B9"] = "=Second!B1"; ws["B9"].number_format = "#,##0.00"
    ws["A10"] = m["merged"]; ws.merge_cells("A10:C10")
    ws["A11"] = "long"; ws["B11"] = m["long_number"]          # as text: a 16-digit number would lose digits
    ws["A12"] = "long-as-number"; ws["B12"] = int(m["long_number"]); ws["B12"].number_format = "0"
    ws["A13"] = "zero"; ws["B13"] = m["leading_zero"]
    ws["D2"] = m["hidden_col"]; ws.column_dimensions["D"].hidden = True
    s2 = wb.create_sheet("Second")
    s2["A1"] = m["second_tab"]; s2["B1"] = 77777.77; s2["B1"].number_format = "#,##0.00"
    s3 = wb.create_sheet("Hidden")
    s3["A1"] = m["hidden_tab"]; s3["B1"] = 99999.99; s3["B1"].number_format = "#,##0.00"
    s3.sheet_state = "hidden"
    bio = io.BytesIO(); wb.save(bio)
    return bio.getvalue()


def slides_features() -> bytes:
    from pptx import Presentation
    from pptx.util import Inches
    m = MARKERS["slides"]
    pr = Presentation()
    s = pr.slides.add_slide(pr.slide_layouts[1])
    s.shapes.title.text = m["title"]
    s.placeholders[1].text = m["body"]
    s = pr.slides.add_slide(pr.slide_layouts[5])
    s.shapes.title.text = "Table slide"
    tb = s.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(6), Inches(1.5)).table
    tb.cell(0, 0).text = "Item"; tb.cell(0, 1).text = "Amount"
    tb.cell(1, 0).text = m["table"]; tb.cell(1, 1).text = "3,210.00"
    s = pr.slides.add_slide(pr.slide_layouts[5])
    s.shapes.title.text = m["slide3"]
    s.shapes.add_picture(io.BytesIO(png(300, 200, noise=False)), Inches(1), Inches(2))
    s.notes_slide.notes_text_frame.text = m["notes"]
    bio = io.BytesIO(); pr.save(bio)
    return bio.getvalue()


def big_docx(images: int = 4, side: int = 1150) -> bytes:
    """A docx with incompressible images, to push a Doc's exports past Google's export size limit."""
    import docx
    from docx.shared import Inches
    d = docx.Document()
    d.add_paragraph("BIG-DOC-MARK invoice INV-BIG-0001 total 4,321.00")
    for i in range(images):
        d.add_picture(io.BytesIO(png(side, side, noise=True, seed=100 + i)), width=Inches(6))
    bio = io.BytesIO(); d.save(bio)
    return bio.getvalue()


def found(text: str, kind: str) -> dict[str, bool]:
    """Which of a kind's markers appear in text (amount markers: exact string)."""
    return {k: (v in text) for k, v in MARKERS[kind].items()}
