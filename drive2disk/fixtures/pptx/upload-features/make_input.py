#!/usr/bin/env python3
"""Builds input.pptx beside this file: a synthetic "uploaded" PowerPoint deck, hand-written PresentationML in a zip
(standard library only), covering what Google's Slides export does not: slide order that differs from part names
past slide 9, a hidden slide, nested groups, alt text, a table with a style GUID and merged cells, a chart, an
Office 2016 chart (chartex), SmartArt, legacy and modern comments, PowerPoint-style notes, fields, line breaks
and tabs, mc:AlternateContent, a layout prompt, and an embedded OLE workbook.

  python3 fixtures/pptx/upload-features/make_input.py      (then tools/new_fixture.py --regen pptx)
Also writes ../upload-strict/input.pptx, the same deck with ISO 29500 strict namespace and relationship URIs.
"""
from __future__ import annotations

import base64
import io
import zipfile
from pathlib import Path

NS = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"')
HDR = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
FIXED = (2026, 12, 11, 0, 0, 0)          # stable zip timestamps


def rels(items: list[tuple[str, str, str]]) -> str:
    body = "".join(f'<Relationship Id="{i}" Type="{t}" Target="{g}"/>' for i, t, g in items)
    return HDR + f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{body}</Relationships>'


def run(t: str) -> str:
    return f'<a:r><a:rPr lang="en-US" dirty="0"/><a:t>{t}</a:t></a:r>'


def para(*runs: str) -> str:
    return f'<a:p>{"".join(runs)}<a:endParaRPr lang="en-US"/></a:p>'


def sp(sid: int, name: str, paras: str, ph: str = "") -> str:
    nvpr = f"<p:nvPr>{ph}</p:nvPr>" if ph else "<p:nvPr/>"
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{sid}" name="{name}"/><p:cNvSpPr/>{nvpr}</p:nvSpPr><p:spPr/>'
            f'<p:txBody><a:bodyPr/><a:lstStyle/>{paras}</p:txBody></p:sp>')


def pic(sid: int, descr: str, rid: str = "rId2") -> str:
    d = f' descr="{descr}"' if descr else ""
    return (f'<p:pic><p:nvPicPr><p:cNvPr id="{sid}" name="Picture {sid}"{d}/><p:cNvPicPr><a:picLocks noChangeAspect="1"/>'
            f'</p:cNvPicPr><p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch>'
            f'</p:blipFill><p:spPr/></p:pic>')


def frame(sid: int, name: str, uri: str, inner: str, descr: str = "") -> str:
    d = f' descr="{descr}"' if descr else ""
    return (f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{sid}" name="{name}"{d}/><p:cNvGraphicFramePr/><p:nvPr/>'
            f'</p:nvGraphicFramePr><p:xfrm><a:off x="0" y="0"/><a:ext cx="100" cy="100"/></p:xfrm>'
            f'<a:graphic><a:graphicData uri="{uri}">{inner}</a:graphicData></a:graphic></p:graphicFrame>')


def slide(shapes: str, show: str = "", extra_ns: str = "") -> str:
    s = f' show="{show}"' if show else ""
    return (HDR + f'<p:sld {NS}{extra_ns}{s}><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/>'
            f'</p:nvGrpSpPr><p:grpSpPr/>{shapes}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>')


TITLE = '<p:ph type="title"/>'
BODY = '<p:ph idx="1"/>'


def deck() -> dict[str, str | bytes]:
    files: dict[str, str | bytes] = {}
    slides: list[tuple[str, list[tuple[str, str, str]]]] = []     # presentation order: (xml, extra rels)

    # 1: title, line break, tab, fields (slide number with a stale cached value, a date), footer, notes
    slides.append((slide(
        sp(2, "Title 1", para(run("UPLOAD-TITLE-MARK")), TITLE)
        + sp(3, "Content 2", para(run("LINE-ONE-MARK"), '<a:br><a:rPr lang="en-US"/></a:br>', run("LINE-TWO-MARK"))
             + para(run("TAB-LEFT\tTAB-RIGHT")), BODY)
        + sp(4, "Date 3", para('<a:fld id="{B3D2F1A0-1111-4C2B-9A11-000000000001}" type="datetime1"><a:rPr lang="en-US"/>'
                               '<a:t>12/11/2026</a:t></a:fld>'), '<p:ph type="dt" sz="half" idx="10"/>')
        + sp(5, "Footer 4", para(run("FOOTER-MARK")), '<p:ph type="ftr" sz="quarter" idx="11"/>')
        + sp(6, "Slide Number 5", para('<a:fld id="{B3D2F1A0-1111-4C2B-9A11-000000000002}" type="slidenum"><a:rPr lang="en-US"/>'
                                       '<a:t>9999</a:t></a:fld>'), '<p:ph type="sldNum" sz="quarter" idx="12"/>')),
        [("rIdN", f"{R}/notesSlide", "../notesSlides/notesSlide1.xml")]))

    # 2: nested groups, alt text, a picture whose descr is only its file name
    grp = ('<p:grpSp><p:nvGrpSpPr><p:cNvPr id="{0}" name="Group {0}"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{1}</p:grpSp>')
    slides.append((slide(
        sp(2, "Title 1", para(run("Grouped shapes")), TITLE)
        + grp.format(10, sp(11, "TextBox 11", para(run("GROUP-OUTER-MARK")))
                     + grp.format(12, sp(13, "TextBox 13", para(run("GROUP-INNER-MARK"))) + pic(14, "ALT-TEXT-MARK invoice scan")))
        + pic(15, "photo.jpg") + pic(16, "")
        + pic(17, "A screenshot of a computer AUTO-ALT-MARK&#xA;&#xA;Description automatically generated")),
        [("rId2", f"{R}/image", "../media/image1.png")]))

    # 3: a table with a style GUID, a merged header, a two-paragraph cell, a tab inside a cell
    def tc(text: str, attrs: str = "") -> str:
        return f'<a:tc{attrs}><a:txBody><a:bodyPr/><a:lstStyle/>{text}</a:txBody><a:tcPr/></a:tc>'
    tbl = ('<a:tbl><a:tblPr firstRow="1" bandRow="1"><a:tableStyleId>{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}</a:tableStyleId>'
           '</a:tblPr><a:tblGrid><a:gridCol w="1"/><a:gridCol w="1"/><a:gridCol w="1"/></a:tblGrid>'
           '<a:tr h="1">' + tc(para(run("MERGED-HEADER-MARK")), ' gridSpan="2"') + tc(para(), ' hMerge="1"') + tc(para(run("Amount"))) + '</a:tr>'
           '<a:tr h="1">' + tc(para(run("UPLOAD-TABLE-MARK"))) + tc(para(run("first line")) + para(run("second line"))) + tc(para(run("4,321.00"))) + '</a:tr>'
           '<a:tr h="1">' + tc(para()) + tc(para()) + tc(para()) + '</a:tr>'
           '<a:tr h="1">' + tc(para(run("CELL-TAB\tINSIDE"))) + tc(para()) + tc(para(run("17.50"))) + '</a:tr>'
           '</a:tbl>')
    slides.append((slide(sp(2, "Title 1", para(run("Table slide")), TITLE)
                         + frame(4, "Table 3", "http://schemas.openxmlformats.org/drawingml/2006/table", tbl)), []))

    # 4: hidden slide
    slides.append((slide(sp(2, "Title 1", para(run("HIDDEN-SLIDE-MARK 88,888.88")), TITLE), show="0"), []))

    # 5: a chart
    slides.append((slide(sp(2, "Title 1", para(run("Chart slide")), TITLE)
                         + frame(4, "Chart 3", "http://schemas.openxmlformats.org/drawingml/2006/chart",
                                 '<c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" r:id="rId3"/>')),
                   [("rId3", f"{R}/chart", "../charts/chart7.xml")]))

    # 6: SmartArt (data model; the drawing part holds a stale copy that must not be read)
    slides.append((slide(sp(2, "Title 1", para(run("SmartArt slide")), TITLE)
                         + frame(4, "Diagram 3", "http://schemas.openxmlformats.org/drawingml/2006/diagram",
                                 '<dgm:relIds xmlns:dgm="http://schemas.openxmlformats.org/drawingml/2006/diagram" '
                                 'r:dm="rId5" r:lo="rId6" r:qs="rId7" r:cs="rId8"/>')),
                   [("rId5", f"{R}/diagramData", "../diagrams/data1.xml"),
                    ("rId6", f"{R}/diagramLayout", "../diagrams/layout1.xml"),
                    ("rId7", f"{R}/diagramQuickStyle", "../diagrams/quickStyle1.xml"),
                    ("rId8", f"{R}/diagramColors", "../diagrams/colors1.xml"),
                    ("rId9", "http://schemas.microsoft.com/office/2007/relationships/diagramDrawing", "../diagrams/drawing1.xml")]))

    # 7: legacy comments
    slides.append((slide(sp(2, "Title 1", para(run("Legacy comment slide")), TITLE)),
                   [("rId3", f"{R}/comments", "../comments/comment1.xml")]))

    # 8: modern comments with a reply
    slides.append((slide(sp(2, "Title 1", para(run("Modern comment slide")), TITLE)),
                   [("rId3", "http://schemas.microsoft.com/office/2018/10/relationships/comments",
                     "../comments/modernComment_107_2F1A3B4C.xml")]))

    # 9: an empty title placeholder (the layout holds the prompt), mc:AlternateContent
    alt = ('<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
           '<mc:Choice xmlns:p14="http://schemas.microsoft.com/office/powerpoint/2010/main" Requires="p14">'
           + sp(5, "TextBox 4", para(run("ALTCONTENT-CHOICE-MARK"))) +
           '</mc:Choice><mc:Fallback>' + sp(5, "TextBox 4", para(run("ALTCONTENT-FALLBACK-MARK"))) +
           '</mc:Fallback></mc:AlternateContent>')
    slides.append((slide(sp(2, "Title 1", "<a:p><a:endParaRPr lang=\"en-US\"/></a:p>", TITLE)
                         + sp(3, "Content 2", para(run("SLIDE-NINE-MARK")), BODY) + alt), []))

    # 10
    slides.append((slide(sp(2, "Title 1", para(run("SLIDE-TEN-MARK")), TITLE)), []))

    # 11: an embedded workbook (OLE) and an Office 2016 chart (chartex) behind mc:AlternateContent
    ole = ('<p:oleObj spid="_x0000_s1026" name="Worksheet" r:id="rId4" imgW="1" imgH="1" progId="Excel.Sheet.12">'
           '<p:embed/></p:oleObj>')
    cx = ('<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
          '<mc:Choice xmlns:cx1="http://schemas.microsoft.com/office/drawing/2015/9/8/chartex" Requires="cx1">'
          + frame(6, "Chart 5", "http://schemas.microsoft.com/office/drawing/2014/chartex",
                  '<cx:chart xmlns:cx="http://schemas.microsoft.com/office/drawing/2014/chartex" r:id="rId5"/>') +
          '</mc:Choice><mc:Fallback>'
          + sp(6, "Rectangle 5", para(run("This chart isn't available in your version of PowerPoint"))) +
          '</mc:Fallback></mc:AlternateContent>')
    slides.append((slide(sp(2, "Title 1", para(run("SLIDE-ELEVEN-MARK")), TITLE)
                         + frame(4, "Object 3", "http://schemas.openxmlformats.org/presentationml/2006/ole", ole) + cx),
                   [("rId4", f"{R}/package", "../embeddings/Microsoft_Excel_Worksheet.xlsx"),
                    ("rId5", "http://schemas.microsoft.com/office/2014/relationships/chartEx", "../charts/chartEx1.xml")]))

    # part names run backwards against presentation order (presentation slide i is slideN+1-i.xml), so neither
    # name order nor numeric order is the slide order; rIds are not in order either
    n = len(slides)
    pres_rels = [("rId1", f"{R}/slideMaster", "slideMasters/slideMaster1.xml"),
                 ("rId99", "http://schemas.microsoft.com/office/2018/10/relationships/authors", "authors.xml"),
                 ("rId98", f"{R}/commentAuthors", "commentAuthors.xml")]
    sld_ids = []
    for i, (xml, extra) in enumerate(slides, 1):
        fn = f"slide{n + 1 - i}.xml"
        rid = f"rId{100 + (i * 7) % 13}"
        pres_rels.append((rid, f"{R}/slide", f"slides/{fn}"))
        sld_ids.append(f'<p:sldId id="{255 + i}" r:id="{rid}"/>')
        files[f"ppt/slides/{fn}"] = xml
        files[f"ppt/slides/_rels/{fn}.rels"] = rels([("rId1", f"{R}/slideLayout", "../slideLayouts/slideLayout1.xml")] + extra)

    files["ppt/presentation.xml"] = (HDR + f'<p:presentation {NS} saveSubsetFonts="1"><p:sldMasterIdLst>'
                                     '<p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
                                     f'<p:sldIdLst>{"".join(sld_ids)}</p:sldIdLst><p:sldSz cx="12192000" cy="6858000"/>'
                                     '<p:notesSz cx="6858000" cy="9144000"/></p:presentation>')
    files["ppt/_rels/presentation.xml.rels"] = rels(pres_rels)
    files["_rels/.rels"] = rels([("rId1", f"{R}/officeDocument", "ppt/presentation.xml")])

    # layout and master: prompt text that must never be read
    prompt = sp(2, "Title 1", para(run("Click to add title")), TITLE) + sp(3, "Text 2", para(run("Click to add text")), BODY)
    files["ppt/slideLayouts/slideLayout1.xml"] = (HDR + f'<p:sldLayout {NS} type="obj"><p:cSld name="Title and Content"><p:spTree>'
                                                  '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
                                                  f'<p:grpSpPr/>{prompt}</p:spTree></p:cSld></p:sldLayout>')
    files["ppt/slideLayouts/_rels/slideLayout1.xml.rels"] = rels([("rId1", f"{R}/slideMaster", "../slideMasters/slideMaster1.xml")])
    files["ppt/slideMasters/slideMaster1.xml"] = (HDR + f'<p:sldMaster {NS}><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/>'
                                                  '<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
                                                  + sp(2, "Title 1", para(run("Click to edit Master title style")), TITLE)
                                                  + '</p:spTree></p:cSld><p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/>'
                                                  '</p:sldLayoutIdLst></p:sldMaster>')
    files["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = rels([("rId1", f"{R}/slideLayout", "../slideLayouts/slideLayout1.xml")])

    # notes for presentation slide 1, PowerPoint attribute order: the slide image, the body, the slide number
    files["ppt/notesSlides/notesSlide1.xml"] = (
        HDR + f'<p:notes {NS}><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Image Placeholder 1"/><p:cNvSpPr><a:spLocks noGrp="1" noRot="1" noChangeAspect="1"/>'
        '</p:cNvSpPr><p:nvPr><p:ph type="sldImg"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>'
        + sp(3, "Notes Placeholder 2", para(run("UPLOAD-NOTES-MARK 7,654.32")) + para(run("second notes line")), '<p:ph type="body" idx="1"/>')
        + sp(4, "Slide Number Placeholder 3", para('<a:fld id="{B3D2F1A0-1111-4C2B-9A11-000000000003}" type="slidenum">'
                                                   '<a:rPr lang="en-US"/><a:t>9999</a:t></a:fld>'), '<p:ph type="sldNum" sz="quarter" idx="5"/>')
        + sp(5, "Header Placeholder 4", para(run("NOTES-HEADER-NOISE")), '<p:ph type="hdr" sz="quarter"/>')
        + '</p:spTree></p:cSld></p:notes>')
    files["ppt/notesSlides/_rels/notesSlide1.xml.rels"] = rels([("rId1", f"{R}/slide", f"../slides/slide{n}.xml")])

    # chart: cached values with a number format and one raw float artefact; a category axis title
    c = "http://schemas.openxmlformats.org/drawingml/2006/chart"

    def ser(i: int, name: str, vals: list[str]) -> str:
        pts = "".join(f'<c:pt idx="{k}"><c:v>{v}</c:v></c:pt>' for k, v in enumerate(vals))
        cats = "".join(f'<c:pt idx="{k}"><c:v>{v}</c:v></c:pt>' for k, v in enumerate(["Q1-MARK", "Q2", "Q3"]))
        return (f'<c:ser><c:idx val="{i}"/><c:order val="{i}"/><c:tx><c:strRef><c:f>Sheet1!${"BC"[i]}$1</c:f><c:strCache>'
                f'<c:ptCount val="1"/><c:pt idx="0"><c:v>{name}</c:v></c:pt></c:strCache></c:strRef></c:tx>'
                f'<c:cat><c:strRef><c:f>Sheet1!$A$2:$A$4</c:f><c:strCache><c:ptCount val="3"/>{cats}</c:strCache></c:strRef></c:cat>'
                f'<c:val><c:numRef><c:f>Sheet1!${"BC"[i]}$2:${"BC"[i]}$4</c:f><c:numCache><c:formatCode>#,##0.00</c:formatCode>'
                f'<c:ptCount val="3"/>{pts}</c:numCache></c:numRef></c:val></c:ser>')
    files["ppt/charts/chart7.xml"] = (
        HDR + f'<c:chartSpace xmlns:c="{c}" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        f'xmlns:r="{R}"><c:chart><c:title><c:tx><c:rich><a:bodyPr/><a:p><a:r><a:t>CHART-TITLE-MARK</a:t></a:r></a:p></c:rich>'
        '</c:tx><c:overlay val="0"/></c:title><c:autoTitleDeleted val="0"/><c:plotArea><c:layout/><c:barChart>'
        '<c:barDir val="col"/><c:grouping val="clustered"/>'
        + ser(0, "Revenue", ["1234.5", "5560.6899999999996", "-12"]) + ser(1, "SERIES-NAME-MARK", ["0.25", "1000000", "7"])
        + '<c:axId val="1"/><c:axId val="2"/></c:barChart><c:catAx><c:axId val="1"/><c:title><c:tx><c:rich><a:bodyPr/>'
        '<a:p><a:r><a:t>Quarter</a:t></a:r></a:p></c:rich></c:tx></c:title><c:crossAx val="2"/></c:catAx>'
        '<c:valAx><c:axId val="2"/><c:crossAx val="1"/></c:valAx></c:plotArea></c:chart>'
        '<c:externalData r:id="rId1"><c:autoUpdate val="0"/></c:externalData></c:chartSpace>')
    files["ppt/charts/_rels/chart7.xml.rels"] = rels([("rId1", f"{R}/package", "../embeddings/Microsoft_Excel_Worksheet1.xlsx")])

    files["ppt/charts/chartEx1.xml"] = (
        HDR + '<cx:chartSpace xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:cx="http://schemas.microsoft.com/office/drawing/2014/chartex"><cx:chartData><cx:data id="0">'
        '<cx:strDim type="cat"><cx:f>Sheet1!$A$2:$A$3</cx:f><cx:lvl ptCount="2"><cx:pt idx="0">CHARTEX-CAT-MARK</cx:pt>'
        '<cx:pt idx="1">Closing</cx:pt></cx:lvl></cx:strDim><cx:numDim type="val"><cx:f>Sheet1!$B$2:$B$3</cx:f>'
        '<cx:lvl ptCount="2" formatCode="#,##0.00"><cx:pt idx="0">2500</cx:pt><cx:pt idx="1">31415.9</cx:pt></cx:lvl></cx:numDim>'
        '</cx:data></cx:chartData><cx:chart><cx:title pos="t"><cx:tx><cx:txData><cx:v>Waterfall title</cx:v></cx:txData></cx:tx>'
        '</cx:title><cx:plotArea><cx:plotAreaRegion><cx:series layoutId="waterfall"><cx:tx><cx:txData><cx:f>Sheet1!$B$1</cx:f>'
        '<cx:v>Balance</cx:v></cx:txData></cx:tx><cx:dataId val="0"/></cx:series></cx:plotAreaRegion></cx:plotArea></cx:chart>'
        '</cx:chartSpace>')

    # SmartArt: points out of order in ptLst; the connection list's srcOrd gives the order
    d = "http://schemas.openxmlformats.org/drawingml/2006/diagram"

    def pt(mid: str, text: str = "", typ: str = "") -> str:
        t = f' type="{typ}"' if typ else ""
        body = f'<dgm:t><a:bodyPr/><a:lstStyle/>{para(run(text)) if text else "<a:p><a:endParaRPr lang=\"en-US\"/></a:p>"}</dgm:t>'
        return f'<dgm:pt modelId="{mid}"{t}><dgm:prSet/><dgm:spPr/>{body if typ in ("", "node", "doc") else ""}</dgm:pt>'
    files["ppt/diagrams/data1.xml"] = (
        HDR + f'<dgm:dataModel xmlns:dgm="{d}" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><dgm:ptLst>'
        + pt("{00000000-0000-0000-0000-000000000000}", typ="doc")
        + pt("{00000000-0000-0000-0000-00000000000B}", "SMARTART-CHILD-B")
        + pt("{00000000-0000-0000-0000-00000000000A}", "SMARTART-ROOT-MARK")
        + pt("{00000000-0000-0000-0000-00000000000C}", "SMARTART-CHILD-A")
        + pt("{00000000-0000-0000-0000-0000000000F1}", typ="parTrans") + pt("{00000000-0000-0000-0000-0000000000F2}", typ="sibTrans")
        + pt("{00000000-0000-0000-0000-0000000000E1}", typ="pres")
        + '</dgm:ptLst><dgm:cxnLst>'
        '<dgm:cxn modelId="{1}" srcId="{00000000-0000-0000-0000-00000000000A}" destId="{00000000-0000-0000-0000-00000000000B}" srcOrd="1" destOrd="0"/>'
        '<dgm:cxn modelId="{2}" srcId="{00000000-0000-0000-0000-000000000000}" destId="{00000000-0000-0000-0000-00000000000A}" srcOrd="0" destOrd="0"/>'
        '<dgm:cxn modelId="{3}" srcId="{00000000-0000-0000-0000-00000000000A}" destId="{00000000-0000-0000-0000-00000000000C}" srcOrd="0" destOrd="0"/>'
        '<dgm:cxn modelId="{4}" type="presOf" srcId="{00000000-0000-0000-0000-00000000000A}" destId="{00000000-0000-0000-0000-0000000000E1}" srcOrd="0" destOrd="0"/>'
        '</dgm:cxnLst><dgm:bg/><dgm:whole/></dgm:dataModel>')
    files["ppt/diagrams/drawing1.xml"] = (
        HDR + '<dsp:drawing xmlns:dsp="http://schemas.microsoft.com/office/drawing/2008/diagram" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><dsp:spTree><dsp:sp modelId="{1}"><dsp:txBody>'
        + para(run("SMARTART-DRAWING-STALE")) + '</dsp:txBody></dsp:sp></dsp:spTree></dsp:drawing>')
    for nm in ("layout1", "quickStyle1", "colors1"):
        files[f"ppt/diagrams/{nm}.xml"] = HDR + f'<dgm:{nm[:-1]}Def xmlns:dgm="{d}"/>'.replace("quickStyleDef", "styleDef").replace("colorsDef", "colorsDef")

    # comments: authors live in their own parts and are never read
    files["ppt/commentAuthors.xml"] = (HDR + f'<p:cmAuthorLst {NS}><p:cmAuthor id="0" name="Fixture Author" initials="FA" '
                                       'lastIdx="1" clrIdx="0"/></p:cmAuthorLst>')
    files["ppt/comments/comment1.xml"] = (HDR + f'<p:cmLst {NS}><p:cm authorId="0" dt="2026-12-11T10:00:00.000" idx="1">'
                                          '<p:pos x="10" y="10"/><p:text>LEGACY-COMMENT-MARK about 2,222.22</p:text></p:cm></p:cmLst>')
    p188 = "http://schemas.microsoft.com/office/powerpoint/2018/8/main"
    files["ppt/authors.xml"] = (HDR + f'<p188:authorLst xmlns:p188="{p188}"><p188:author id="{{AA000000-0000-0000-0000-000000000001}}" '
                                'name="Fixture Author" initials="FA" userId="Fixture Author" providerId="None"/></p188:authorLst>')
    files["ppt/comments/modernComment_107_2F1A3B4C.xml"] = (
        HDR + f'<p188:cmLst xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="{R}" xmlns:p188="{p188}">'
        '<p188:cm id="{CC000000-0000-0000-0000-000000000001}" authorId="{AA000000-0000-0000-0000-000000000001}" '
        'created="2026-12-11T10:00:00.000"><pc:sldMkLst xmlns:pc="http://schemas.microsoft.com/office/powerpoint/2013/main/command">'
        '<pc:docMk/><pc:sldMk cId="0" sldId="262"/></pc:sldMkLst><p188:replyLst>'
        '<p188:reply id="{CC000000-0000-0000-0000-000000000002}" authorId="{AA000000-0000-0000-0000-000000000001}" '
        'created="2026-12-11T11:00:00.000"><p188:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="en-US"/>'
        '<a:t>MODERN-REPLY-MARK</a:t></a:r></a:p></p188:txBody></p188:reply></p188:replyLst>'
        '<p188:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="en-US"/><a:t>MODERN-COMMENT-MARK 3,333.33</a:t></a:r></a:p>'
        '</p188:txBody></p188:cm></p188:cmLst>')

    # media and embedded workbooks (the OLE one carries a marker that is a known loss)
    files["ppt/media/image1.png"] = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
    files["ppt/embeddings/Microsoft_Excel_Worksheet.xlsx"] = tiny_xlsx("EMBEDDED-OLE-MARK")
    files["ppt/embeddings/Microsoft_Excel_Worksheet1.xlsx"] = tiny_xlsx("chart data")

    ct = ('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/>'
          '<Default Extension="xlsx" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"/>'
          '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
          + "".join(f'<Override PartName="/ppt/slides/slide{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
                    for i in range(1, n + 1))
          + '<Override PartName="/ppt/notesSlides/notesSlide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>'
          '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
          '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>'
          '<Override PartName="/ppt/charts/chart7.xml" ContentType="application/vnd.openxmlformats-officedocument.drawingml.chart+xml"/>'
          '<Override PartName="/ppt/charts/chartEx1.xml" ContentType="application/vnd.ms-office.chartex+xml"/>'
          '<Override PartName="/ppt/diagrams/data1.xml" ContentType="application/vnd.openxmlformats-officedocument.drawingml.diagramData+xml"/>'
          '<Override PartName="/ppt/diagrams/drawing1.xml" ContentType="application/vnd.ms-office.drawingml.diagramDrawing+xml"/>'
          '<Override PartName="/ppt/comments/comment1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.comments+xml"/>'
          '<Override PartName="/ppt/comments/modernComment_107_2F1A3B4C.xml" ContentType="application/vnd.ms-powerpoint.comments+xml"/>'
          '<Override PartName="/ppt/commentAuthors.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.commentAuthors+xml"/>'
          '<Override PartName="/ppt/authors.xml" ContentType="application/vnd.ms-powerpoint.authors+xml"/>'
          '</Types>')
    files["[Content_Types].xml"] = HDR + ct
    return files


def tiny_xlsx(text: str) -> bytes:
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(zipfile.ZipInfo("xl/sharedStrings.xml", FIXED),
                   HDR + '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="1" uniqueCount="1">'
                   f'<si><t>{text}</t></si></sst>')
    return bio.getvalue()


STRICT = [("http://schemas.openxmlformats.org/presentationml/2006/main", "http://purl.oclc.org/ooxml/presentationml/main"),
          ("http://schemas.openxmlformats.org/drawingml/2006/main", "http://purl.oclc.org/ooxml/drawingml/main"),
          ("http://schemas.openxmlformats.org/drawingml/2006/chart", "http://purl.oclc.org/ooxml/drawingml/chart"),
          ("http://schemas.openxmlformats.org/drawingml/2006/diagram", "http://purl.oclc.org/ooxml/drawingml/diagram"),
          ("http://schemas.openxmlformats.org/drawingml/2006/table", "http://purl.oclc.org/ooxml/drawingml/table"),
          ("http://schemas.openxmlformats.org/officeDocument/2006/relationships", "http://purl.oclc.org/ooxml/officeDocument/relationships")]


def main() -> None:
    """input.pptx here (transitional), and ../upload-strict/input.pptx: the same deck in ISO 29500 strict names."""
    here = Path(__file__).resolve().parent
    files = deck()
    write(files, here / "input.pptx")
    strict = {}
    for k, v in files.items():
        if isinstance(v, str):
            for t, s in STRICT:
                v = v.replace(t, s)
        strict[k] = v
    (here.parent / "upload-strict").mkdir(exist_ok=True)
    write(strict, here.parent / "upload-strict" / "input.pptx")


def write(files: dict[str, str | bytes], out: Path) -> None:
    order = ["[Content_Types].xml", "_rels/.rels"] + sorted(k for k in files if k not in ("[Content_Types].xml", "_rels/.rels"))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in order:
            data = files[name]
            z.writestr(zipfile.ZipInfo(name, FIXED), data.encode("utf-8") if isinstance(data, str) else data,
                       compress_type=zipfile.ZIP_DEFLATED)
    print(out, out.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
