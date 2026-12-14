#!/usr/bin/env python3
"""Writes the stdlib-generated docx fixtures (synthetic text, hand-written WordprocessingML, fixed zip timestamps):

  upload-word-features/input.docx   what Word writes and Google's export does not: endnotes, comments (with author
                                    metadata that must not be read), tracked changes (ins, del, moveFrom/moveTo, a
                                    deleted row), a text box with its VML fallback, field codes (HYPERLINK, PAGE,
                                    NUMPAGES, DOCPROPERTY, nested IF/MERGEFIELD, fldSimple), merged and nested tables,
                                    first/even/default headers and footers over two sections, content controls, smart
                                    tags, symbols, no-break and soft hyphens, a list, a chart.
  upload-strict-prefix/input.docx   a short document in ISO 29500 Strict namespaces with unusual prefixes, its main
                                    part found through _rels/.rels.

Run from anywhere: python3 fixtures/docx/make_upload_fixtures.py   then   python3 tools/new_fixture.py --regen docx
"""
from __future__ import annotations

import base64
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NSDECL = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
          'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
          'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
          'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" '
          'xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
          'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
          'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
          'xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office" '
          'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '
          'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" mc:Ignorable="w14"')
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


def r(text: str, rpr: str = "") -> str:
    return f'<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r>'


def p(*runs: str, ppr: str = "") -> str:
    return f'<w:p w:rsidR="00A1B2C3">{"<w:pPr>" + ppr + "</w:pPr>" if ppr else ""}{"".join(runs)}</w:p>'


def fld(instr: str, *result: str) -> str:
    return ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            f'<w:r><w:instrText xml:space="preserve">{instr}</w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>' + "".join(result) +
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def tc(*paras: str, pr: str = "") -> str:
    return f'<w:tc><w:tcPr><w:tcW w:w="2000" w:type="dxa"/>{pr}</w:tcPr>{"".join(paras) or p()}</w:tc>'


def tr(*cells: str, pr: str = "") -> str:
    return f'<w:tr>{"<w:trPr>" + pr + "</w:trPr>" if pr else ""}{"".join(cells)}</w:tr>'


def tbl(cols: int, *rows: str) -> str:
    grid = "".join('<w:gridCol w:w="2000"/>' for _ in range(cols))
    return (f'<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblW w:w="0" w:type="auto"/></w:tblPr>'
            f'<w:tblGrid>{grid}</w:tblGrid>{"".join(rows)}</w:tbl>')


INLINE_IMAGE = ('<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="914400" cy="914400"/>'
                '<wp:docPr id="7" name="Picture 7" title="UPLOAD-ALT-TITLE" descr="UPLOAD-ALT-MARK scanned receipt"/>'
                '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic>'
                '<pic:nvPicPr><pic:cNvPr id="0" name="image1.png" descr="UPLOAD-ALT-MARK scanned receipt"/><pic:cNvPicPr/></pic:nvPicPr>'
                '<pic:blipFill><a:blip r:embed="rIdImg"/></pic:blipFill><pic:spPr/></pic:pic></a:graphicData></a:graphic>'
                '</wp:inline></w:drawing></w:r>')

TEXT_BOX = ('<w:r><mc:AlternateContent><mc:Choice Requires="wps"><w:drawing><wp:anchor distT="0" distB="0" distL="0" '
            'distR="0" simplePos="0" relativeHeight="1" behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1">'
            '<wp:simplePos x="0" y="0"/><wp:extent cx="1828800" cy="457200"/><wp:docPr id="8" name="Text Box 8"/>'
            '<a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"><wps:wsp>'
            '<wps:txbx><w:txbxContent>' + p(r("TEXTBOX-MARK remit to account 0042-7781")) + p(r("TEXTBOX-SECOND-LINE")) +
            '</w:txbxContent></wps:txbx><wps:bodyPr/></wps:wsp></a:graphicData></a:graphic></wp:anchor></w:drawing>'
            '</mc:Choice><mc:Choice Requires="wpg"><w:drawing><wp:inline><wp:docPr id="10" name="Group 10"/><a:graphic>'
            '<a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingGroup"><wps:wsp><wps:txbx>'
            '<w:txbxContent>' + p(r("SECOND-CHOICE-COPY")) + '</w:txbxContent></wps:txbx></wps:wsp></a:graphicData>'
            '</a:graphic></wp:inline></w:drawing></mc:Choice><mc:Fallback><w:pict><v:shape id="Text Box 8" type="#_x0000_t202" style="width:144pt;height:36pt">'
            '<v:textbox><w:txbxContent>' + p(r("TEXTBOX-MARK remit to account 0042-7781")) +
            p(r("TEXTBOX-SECOND-LINE"), r(" FALLBACK-COPY")) +
            '</w:txbxContent></v:textbox></v:shape></w:pict></mc:Fallback></mc:AlternateContent></w:r>')

VML_BOX = ('<w:r><w:pict><v:shape id="legacy1" type="#_x0000_t202" alt="VML-ALT-MARK" style="width:100pt;height:30pt">'
           '<v:textbox><w:txbxContent>' + p(r("VML-TEXTBOX-MARK")) + '</w:txbxContent></v:textbox></v:shape></w:pict></w:r>')

CHART = ('<w:r><w:drawing><wp:inline><wp:extent cx="914400" cy="914400"/><wp:docPr id="9" name="Chart 9"/><a:graphic>'
         '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart"><c:chart r:id="rIdChart"/>'
         '</a:graphicData></a:graphic></wp:inline></w:drawing></w:r>')


def document() -> str:
    body = [
        p(r("UPLOAD-HEADING-MARK Supplier agreement"), ppr='<w:pStyle w:val="Heading1"/>'),
        # split runs, tab and line break, tab stops in the paragraph properties (not text)
        p(r("Invoice INV"), '<w:r><w:noBreakHyphen/></w:r>', r("4812 total"), '<w:r><w:tab/></w:r>', r("5,560.69"),
          ppr='<w:tabs><w:tab w:val="right" w:pos="9000"/></w:tabs>'),
        p(r("LINEBREAK-ONE"), '<w:r><w:br/></w:r>', r("LINEBREAK-TWO"), '<w:r><w:cr/></w:r>', r("LINEBREAK-THREE")),
        p(r("Co"), '<w:r><w:softHyphen/></w:r>', r("operation"), r(" and rate "),
          '<w:r><w:sym w:font="Symbol" w:char="F061"/></w:r>', r(" "), '<w:r><w:sym w:font="Symbol" w:char="F0A3"/></w:r>',
          r(" 5% "), '<w:r><w:sym w:font="Wingdings" w:char="F0FC"/></w:r>', r(" ok "), '<w:r><w:sym w:char="2013"/></w:r>',
          r(" done")),
        # hyperlink element, HYPERLINK field, fldSimple, nested field in the instruction part
        p(r("See "), f'<w:hyperlink r:id="rIdLink" w:history="1">{r("UPLOAD-LINK-MARK")}</w:hyperlink>', r(" and "),
          fld(' HYPERLINK "https://example.invalid/hidden-url" \\o "tip" ', r("FIELD-LINK-MARK"))),
        p(r("Title: "), f'<w:fldSimple w:instr=" DOCPROPERTY Title \\* MERGEFORMAT ">{r("FLDSIMPLE-MARK")}</w:fldSimple>'),
        p(r("Clause: "),
          '<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> IF </w:instrText></w:r>'
          + fld(" MERGEFIELD Region ", r("NESTED-INSTR-RESULT")) +
          '<w:r><w:instrText xml:space="preserve"> = "North" "a" "b" </w:instrText></w:r>'
          '<w:r><w:fldChar w:fldCharType="separate"/></w:r>' + r("NESTED-FIELD-RESULT") +
          '<w:r><w:fldChar w:fldCharType="end"/></w:r>'),
        # tracked changes
        p(r("Amount due "), f'<w:ins w:id="1" w:author="Fixture Author" w:date="2026-01-01T00:00:00Z">{r("INSERTED-MARK 1,250.00")}</w:ins>',
          f'<w:del w:id="2" w:author="Fixture Author" w:date="2026-01-01T00:00:00Z"><w:r><w:delText>DELETED-MARK 9,999.99</w:delText></w:r></w:del>',
          r(" payable")),
        p(r("MOVEFROM-ANCHOR "), '<w:moveFromRangeStart w:id="3" w:name="move1"/>',
          f'<w:moveFrom w:id="4" w:author="Fixture Author">{r("MOVED-MARK")}</w:moveFrom>', '<w:moveFromRangeEnd w:id="3"/>'),
        p(r("MOVETO-ANCHOR "), '<w:moveToRangeStart w:id="5" w:name="move1"/>',
          f'<w:moveTo w:id="6" w:author="Fixture Author">{r("MOVED-MARK")}</w:moveTo>', '<w:moveToRangeEnd w:id="5"/>'),
        # smart tag, custom XML, content controls (block, run, placeholder, drop-down)
        p(r("Ship to "), f'<w:smartTag w:uri="urn:schemas-microsoft-com:office:smarttags" w:element="place">{r("SMARTTAG-MARK")}</w:smartTag>',
          r(" via "), f'<w:customXml w:element="carrier">{r("CUSTOMXML-MARK")}</w:customXml>'),
        '<w:sdt><w:sdtPr><w:alias w:val="ALIAS-NOT-TEXT"/><w:tag w:val="TAG-NOT-TEXT"/><w:id w:val="11"/></w:sdtPr>'
        '<w:sdtContent>' + p(r("SDT-BLOCK-MARK")) + '</w:sdtContent></w:sdt>',
        p(r("Approver: "), '<w:sdt><w:sdtPr><w:alias w:val="ALIAS-NOT-TEXT"/><w:id w:val="12"/></w:sdtPr><w:sdtContent>'
          + r("SDT-RUN-MARK") + '</w:sdtContent></w:sdt>'),
        p(r("Remarks: "), '<w:sdt><w:sdtPr><w:id w:val="13"/><w:placeholder><w:docPart w:val="DefaultPlaceholder"/></w:placeholder>'
          '<w:showingPlcHdr/></w:sdtPr><w:sdtContent>' + r("Click or tap here to enter text.") + '</w:sdtContent></w:sdt>'),
        p(r("Terms: "), '<w:sdt><w:sdtPr><w:id w:val="14"/><w:dropDownList><w:listItem w:displayText="LISTITEM-NOT-CHOSEN" w:value="x"/>'
          '<w:listItem w:displayText="Net 30" w:value="30"/></w:dropDownList></w:sdtPr><w:sdtContent>' + r("Net 30")
          + '</w:sdtContent></w:sdt>'),
        p(r("Pronounced "), f'<w:ruby><w:rubyPr><w:rubyAlign w:val="center"/></w:rubyPr><w:rt>{r("RUBY-ANNOTATION")}</w:rt>'
          f'<w:rubyBase>{r("RUBYBASE-MARK")}</w:rubyBase></w:ruby>'),
        p(r("Formula: "), '<m:oMath><m:r><m:t>x=2y</m:t></m:r></m:oMath>'),
        # a list item (its number "1." is computed by Word, not stored)
        p(r("LIST-ITEM-MARK first obligation"), ppr='<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'),
        # notes and comment anchors
        p(r("Footnote anchor"), '<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteReference w:id="1"/></w:r>',
          r(" and endnote anchor"), '<w:r><w:rPr><w:rStyle w:val="EndnoteReference"/></w:rPr><w:endnoteReference w:id="1"/></w:r>'),
        p('<w:commentRangeStart w:id="0"/>', r("COMMENTED-TEXT 3,300.00"), '<w:commentRangeEnd w:id="0"/>',
          '<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr><w:commentReference w:id="0"/></w:r>',
          '<w:r><w:commentReference w:id="1"/></w:r>'),
        # pictures, text boxes, a chart
        p(r("Picture: "), INLINE_IMAGE),
        p(r("TEXTBOX-ANCHOR paragraph"), TEXT_BOX),
        p(r("VML-ANCHOR paragraph"), VML_BOX),
        p(r("Chart below"), CHART),
        # first section ends here (its own default header)
        p(r("END-OF-SECTION-ONE"), ppr='<w:sectPr><w:headerReference w:type="default" r:id="rIdH1"/>'
          '<w:pgSz w:w="12240" w:h="15840"/></w:sectPr>'),
        # merged and nested tables
        tbl(3,
            tr(tc(p(r("Item"))), tc(p(r("Qty"))), tc(p(r("Amount")))),
            tr(tc(p(r("SPAN-MARK consulting")), pr='<w:gridSpan w:val="2"/>'), tc(p(r("1,000.00")))),
            tr(tc(p(r("VMERGE-MARK hardware")), pr='<w:vMerge w:val="restart"/>'), tc(p(r("Widget A"))), tc(p(r("2,500.00")))),
            tr(tc(p(), pr='<w:vMerge/>'), tc(p(r("Widget B"))), tc(p(r("3,000.00")))),
            tr(tc(p(r("DELETED-ROW-MARK"))), tc(p(r("0"))), tc(p(r("0.00"))),
               pr='<w:del w:id="20" w:author="Fixture Author" w:date="2026-01-01T00:00:00Z"/>'),
            tr(tc(p(r("NESTED-OUTER-MARK")), p(r("second paragraph"))),
               tc(p(r("Breakdown")), tbl(2, tr(tc(p(r("NESTED-INNER-MARK labour"))), tc(p(r("42.00")))),
                                         tr(tc(p(r("parts"))), tc(p(r("58.00"))))), p()),
               tc(p(r("100.00"))))),
        tbl(1, tr(tc(p(r("BOX-LINE-ONE")), p(r("BOX-LINE-TWO 7,000.00"))))),
        p(r("End of upload document.")),
        '<w:sectPr><w:headerReference w:type="even" r:id="rIdH3"/><w:headerReference w:type="default" r:id="rIdH1"/>'
        '<w:footerReference w:type="default" r:id="rIdF1"/><w:headerReference w:type="first" r:id="rIdH2"/>'
        '<w:footerReference w:type="first" r:id="rIdF2"/><w:titlePg/><w:pgSz w:w="12240" w:h="15840"/></w:sectPr>',
    ]
    return HEAD + f'<w:document {NSDECL}><w:body>{"".join(body)}</w:body></w:document>'


def hdr(tag: str, *paras: str) -> str:
    return HEAD + f'<w:{tag} {NSDECL}>{"".join(paras)}</w:{tag}>'


def notes(tag: str, *items: tuple[str, str]) -> str:
    seps = (f'<w:{tag} w:type="separator" w:id="-1">' + p('<w:r><w:separator/></w:r>') + f'</w:{tag}>'
            f'<w:{tag} w:type="continuationSeparator" w:id="0">' + p('<w:r><w:continuationSeparator/></w:r>') + f'</w:{tag}>')
    body = "".join(f'<w:{tag} w:id="{i}">' + p(f'<w:r><w:{tag}Ref/></w:r>', r(" " + t)) + f'</w:{tag}>' for i, t in items)
    return HEAD + f'<w:{tag}s {NSDECL}>{seps}{body}</w:{tag}s>'


COMMENTS = HEAD + (f'<w:comments {NSDECL}>'
                   '<w:comment w:id="0" w:author="Fixture Author" w:date="2026-01-02T03:04:05Z" w:initials="FA">'
                   + p('<w:r><w:annotationRef/></w:r>', r("COMMENT-MARK please confirm the 3,300.00 figure")) +
                   p(r("COMMENT-SECOND-PARAGRAPH")) + '</w:comment>'
                   '<w:comment w:id="1" w:author="Fixture Author" w:date="2026-01-02T03:05:05Z" w:initials="FA">'
                   + p('<w:r><w:annotationRef/></w:r>', r("COMMENT-REPLY-MARK confirmed")) + '</w:comment></w:comments>')

NUMBERING = HEAD + (f'<w:numbering {NSDECL}><w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:start w:val="1"/>'
                    '<w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl></w:abstractNum>'
                    '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>')

CHART_XML = HEAD + ('<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
                    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><c:chart><c:title><c:tx><c:rich>'
                    '<a:p><a:r><a:t>CHART-MARK quarterly spend</a:t></a:r></a:p></c:rich></c:tx></c:title></c:chart></c:chartSpace>')

CORE = HEAD + ('<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
               'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Supplier agreement</dc:title>'
               '<dc:creator>Fixture Author</dc:creator><cp:lastModifiedBy>Fixture Author</cp:lastModifiedBy></cp:coreProperties>')

PEOPLE = HEAD + ('<w15:people xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml"><w15:person w15:author="Fixture Author">'
                 '<w15:presenceInfo w15:providerId="None" w15:userId="Fixture Author"/></w15:person></w15:people>')

REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_RELS = HEAD + ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   f'<Relationship Id="rId1" Type="{REL}/officeDocument" Target="word/document.xml"/>'
                   '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
                   '</Relationships>')


def doc_rels() -> str:
    rels = [("rIdH1", "header", "header1.xml"), ("rIdH2", "header", "header2.xml"), ("rIdH3", "header", "header3.xml"),
            ("rIdF1", "footer", "footer1.xml"), ("rIdF2", "footer", "footer2.xml"), ("rIdFn", "footnotes", "footnotes.xml"),
            ("rIdEn", "endnotes", "endnotes.xml"), ("rIdCm", "comments", "comments.xml"), ("rIdNum", "numbering", "numbering.xml"),
            ("rIdImg", "image", "media/image1.png"), ("rIdChart", "chart", "charts/chart1.xml")]
    out = "".join(f'<Relationship Id="{i}" Type="{REL}/{t}" Target="{tg}"/>' for i, t, tg in rels)
    out += f'<Relationship Id="rIdLink" Type="{REL}/hyperlink" Target="https://example.invalid/link" TargetMode="External"/>'
    out += '<Relationship Id="rIdPpl" Type="http://schemas.microsoft.com/office/2011/relationships/people" Target="people.xml"/>'
    return HEAD + f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{out}</Relationships>'


CT = HEAD + ('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/>'
             '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
             '</Types>')

PNG_1X1 = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def write_zip(path: Path, members: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data.encode("utf-8") if isinstance(data, str) else data)


def upload_word_features() -> None:
    page = fld(" PAGE \\* MERGEFORMAT ", r("1"))
    pages = fld(" NUMPAGES ", r("3"))
    write_zip(HERE / "upload-word-features" / "input.docx", {
        "[Content_Types].xml": CT,
        "_rels/.rels": PKG_RELS,
        "docProps/core.xml": CORE,
        "word/document.xml": document(),
        "word/_rels/document.xml.rels": doc_rels(),
        "word/header1.xml": hdr("hdr", p(r("UPLOAD-HEADER-MARK Harrowgate Tools Inc"))),
        "word/header2.xml": hdr("hdr", p(r("TITLEPG-HEADER-MARK"))),
        "word/header3.xml": hdr("hdr", p(r("UPLOAD-HEADER-MARK Harrowgate Tools Inc"))),      # even = default
        "word/footer1.xml": hdr("ftr", p(r("UPLOAD-FOOTER-MARK Page "), page, r(" of "), pages)),
        "word/footer2.xml": hdr("ftr", p()),
        "word/footnotes.xml": notes("footnote", ("1", "UPLOAD-FOOTNOTE-MARK see schedule 2")),
        "word/endnotes.xml": notes("endnote", ("1", "ENDNOTE-MARK 4,400.00 net of tax")),
        "word/comments.xml": COMMENTS,
        "word/numbering.xml": NUMBERING,
        "word/people.xml": PEOPLE,
        "word/charts/chart1.xml": CHART_XML,
        "word/media/image1.png": PNG_1X1,
    })


STRICT_W = "http://purl.oclc.org/ooxml/wordprocessingml/main"


def upload_strict_prefix() -> None:
    doc = HEAD + (f'<x:document xmlns:x="{STRICT_W}" xmlns:rr="http://purl.oclc.org/ooxml/officeDocument/relationships"><x:body>'
                  '<x:p><x:r><x:t>STRICT-BODY-MARK invoice INV</x:t></x:r><x:r><x:noBreakHyphen/></x:r>'
                  '<x:r><x:t>777</x:t></x:r><x:r><x:tab/></x:r><x:r><x:t>6,100.00</x:t></x:r></x:p>'
                  '<x:tbl><x:tr><x:tc><x:p><x:r><x:t>STRICT-CELL-MARK</x:t></x:r></x:p></x:tc>'
                  '<x:tc><x:p><x:r><x:t>12.50</x:t></x:r></x:p></x:tc></x:tr></x:tbl>'
                  '<x:sectPr><x:footerReference x:type="default" rr:id="rId1"/></x:sectPr></x:body></x:document>')
    ftr = HEAD + f'<x:ftr xmlns:x="{STRICT_W}"><x:p><x:r><x:t>STRICT-FOOTER-MARK</x:t></x:r></x:p></x:ftr>'
    srel = "http://purl.oclc.org/ooxml/officeDocument/relationships"
    write_zip(HERE / "upload-strict-prefix" / "input.docx", {
        "[Content_Types].xml": CT,
        "_rels/.rels": HEAD + ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                               f'<Relationship Id="rId1" Type="{srel}/officeDocument" Target="/word/document.xml"/></Relationships>'),
        "word/document.xml": doc,
        "word/_rels/document.xml.rels": HEAD + ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                                f'<Relationship Id="rId1" Type="{srel}/footer" Target="page-foot.xml"/></Relationships>'),
        "word/page-foot.xml": ftr,
    })


if __name__ == "__main__":
    upload_word_features()
    upload_strict_prefix()
    print("wrote", HERE / "upload-word-features" / "input.docx", "and", HERE / "upload-strict-prefix" / "input.docx")
