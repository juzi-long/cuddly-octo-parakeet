#!/usr/bin/env python3
"""Dependency-free PPTX writer (standard library only).

Builds a minimal but valid, fully editable .pptx from SlideLayout objects using
only zipfile + XML. Used as a reliability fallback when python-pptx is not
installed in the evaluation environment. Each slide is a 16:9 canvas with an
optional full-bleed background rectangle, thin rule rectangles, text boxes (the
title, bullets, footer, page number) and optional inline pictures. Speaker notes
are written into the notes slide. Everything is real editable OOXML text.
"""

from __future__ import annotations

import os
import struct
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape
from typing import Any

EMU_PER_IN = 914400
EMU_PER_PT = 12700


def _emu(inches: float) -> int:
    return int(round(inches * EMU_PER_IN))


def _rgb(t: tuple) -> str:
    return "%02X%02X%02X" % (t[0], t[1], t[2])


def _has_cjk(text: str) -> bool:
    import re
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


def _image_size(path: str) -> tuple[int, int]:
    with open(path, "rb") as f:
        head = f.read(32)
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", head[16:24])
        return w, h
    if head[:2] == b"\xff\xd8":
        # JPEG: parse markers
        with open(path, "rb") as f:
            data = f.read()
        i = 2
        while i < len(data):
            if data[i] != 0xFF:
                i += 1; continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2):
                h = struct.unpack(">H", data[i + 5:i + 7])[0]
                w = struct.unpack(">H", data[i + 7:i + 9])[0]
                return w, h
            seglen = struct.unpack(">H", data[i + 2:i + 4])[0]
            i += 2 + seglen
    return (1280, 720)


class _ShapeIds:
    def __init__(self) -> None:
        self.n = 1
    def next(self) -> int:
        self.n += 1
        return self.n


def _tx_body(box, theme_title: str, theme_body: str) -> str:
    from layout import INK
    align = {"left": "l", "center": "ctr", "right": "r"}.get(box.align, "l")
    anchor = {"top": "t", "middle": "ctr", "bottom": "b"}.get(box.anchor, "t")
    font = theme_title if box.kind in ("title", "kicker") else theme_body
    sz = int(round(box.font_pt * 100))
    b = ' b="1"' if box.bold else ' b="0"'
    i = ' i="1"' if box.italic else ' i="0"'
    color = _rgb(box.color)
    lines = (box.text or "").split("\n") or [""]
    paras = []
    for ln in lines:
        # Bullet bullet char for bullet boxes.
        if box.bullet:
            ppr = ('<a:pPr marL="274320" indent="-274320" algn="%s">'
                   '<a:buFont typeface="Arial"/><a:buChar char="\u25aa"/></a:pPr>' % align)
            txt = "\u25aa  " + ln
        else:
            ppr = '<a:pPr algn="%s"/>' % align
            txt = ln
        run = ('<a:r><a:rPr lang="en-US" sz="%d"%s%s dirty="0">'
               '<a:solidFill><a:srgbClr val="%s"/></a:solidFill>'
               '<a:latin typeface="%s"/><a:ea typeface="%s"/></a:rPr>'
               '<a:t xml:space="preserve">%s</a:t></a:r>' % (
                   sz, b, i, color, escape(font), escape(font), escape(txt)))
        paras.append('<a:p>%s%s</a:p>' % (ppr, run))
    body = "".join(paras)
    return ('<p:txBody><a:bodyPr wrap="square" lIns="0" rIns="0" tIns="0" bIns="0" anchor="%s">'
            '<a:normAutofit/></a:bodyPr><a:lstStyle/>%s</p:txBody>' % (anchor, body))


def _sp(shape_id: int, name: str, x, y, w, h, body: str) -> str:
    return ('<p:sp><p:nvSpPr><p:cNvPr id="%d" name="%s"/><p:cNvSpPr txBox="1"/>'
            '<p:nvPr/></p:nvSpPr><p:spPr><a:xfrm><a:off x="%d" y="%d"/>'
            '<a:ext cx="%d" cy="%d"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
            '<a:noFill/><a:ln><a:noFill/></a:ln></p:spPr>%s</p:sp>' % (
                shape_id, escape(name), _emu(x), _emu(y), _emu(w), _emu(h), body))


def _rect(shape_id: int, name: str, x, y, w, h, color) -> str:
    return ('<p:sp><p:nvSpPr><p:cNvPr id="%d" name="%s"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
            '<p:spPr><a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
            '<a:solidFill><a:srgbClr val="%s"/></a:solidFill>'
            '<a:ln><a:noFill/></a:ln></p:spPr></p:sp>' % (
                shape_id, escape(name), _emu(x), _emu(y), _emu(w), _emu(h), _rgb(color)))


def _pic(shape_id: int, rid: str, name: str, x, y, w, h) -> str:
    return ('<p:pic><p:nvPicPr><p:cNvPr id="%d" name="%s"/><p:cNvPicPr><a:picLocks noChangeAspect="1"/>'
            '</p:cNvPicPr><p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed="%s"/>'
            '<a:stretch><a:fillRect/></a:stretch></p:blipFill><p:spPr><a:xfrm><a:off x="%d" y="%d"/>'
            '<a:ext cx="%d" cy="%d"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
            '</p:spPr></p:pic>' % (shape_id, escape(name), rid, _emu(x), _emu(y), _emu(w), _emu(h)))


def build(layouts: list, out_path: str, theme, slide_w_in: float = 13.333,
          slide_h_in: float = 7.5) -> dict[str, Any]:
    out_path = str(out_path)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    cx = _emu(slide_w_in); cy = _emu(slide_h_in)
    n = len(layouts)

    # Global parts
    content_types = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
                     '<Default Extension="xml" ContentType="application/xml"/>',
                     '<Default Extension="png" ContentType="image/png"/>',
                     '<Default Extension="jpeg" ContentType="image/jpeg"/>',
                     '<Default Extension="jpg" ContentType="image/jpeg"/>',
                     '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>',
                     '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>',
                     '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>',
                     '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>',
                     '<Override PartName="/ppt/presProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presProps+xml"/>',
                     '<Override PartName="/ppt/viewProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.viewProps+xml"/>',
                     '<Override PartName="/ppt/tableStyles.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml"/>',
                     '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>',
                     '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>']
    for i in range(1, n + 1):
        content_types.append('<Override PartName="/ppt/slides/slide%d.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>' % i)
        content_types.append('<Override PartName="/ppt/notesSlides/notesSlide%d.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>' % i)
    content_types.append("</Types>")
    content_types_xml = "".join(content_types)

    root_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
                 '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
                 '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
                 '</Relationships>')

    # presentation.xml
    sld_ids = "".join('<p:sldId id="%d" r:id="rId%d"/>' % (256 + i, i + 1) for i in range(n))
    pres = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
            '<p:sldIdLst>%s</p:sldIdLst>'
            '<p:sldSz cx="%d" cy="%d" type="screen16x9"/>'
            '<p:notesSz cx="6858000" cy="9144000"/>'
            '</p:presentation>' % (sld_ids, cx, cy))

    # presentation rels
    pres_rels_items = ['<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>']
    # theme, presProps, viewProps, tableStyles
    base = n + 1
    pres_rels_items.append('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="theme/theme1.xml"/>' % base)
    pres_rels_items.append('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/presProps" Target="presProps.xml"/>' % (base + 1))
    pres_rels_items.append('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/viewProps" Target="viewProps.xml"/>' % (base + 2))
    pres_rels_items.append('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/tableStyles" Target="tableStyles.xml"/>' % (base + 3))
    for i in range(n):
        pres_rels_items.append('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide%d.xml"/>' % (i + 1, i + 1))
    pres_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
                 "".join(pres_rels_items) + '</Relationships>')

    master = _slide_master(theme)
    layout_xml = _slide_layout(theme)
    theme_xml = _theme(theme)
    pres_props = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                  '<p:presentationPr xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                  'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                  'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>')
    view_props = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                  '<p:viewPr xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                  'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                  'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>')
    table_styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<a:tblStyleLst xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                    'def="{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}"/>')
    core = _core_props()
    app = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
           'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
           '<Application>paper-to-presentation stdlib writer</Application>'
           '<Slides>%d</Slides></Properties>' % n)

    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types_xml)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("ppt/presentation.xml", pres)
        z.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        z.writestr("ppt/slideMasters/slideMaster1.xml", master)
        z.writestr("ppt/slideMasters/_rels/slideMaster1.xml.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
                   '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>'
                   '</Relationships>')
        z.writestr("ppt/slideLayouts/slideLayout1.xml", layout_xml)
        z.writestr("ppt/slideLayouts/_rels/slideLayout1.xml.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>'
                   '</Relationships>')
        z.writestr("ppt/theme/theme1.xml", theme_xml)
        z.writestr("ppt/presProps.xml", pres_props)
        z.writestr("ppt/viewProps.xml", view_props)
        z.writestr("ppt/tableStyles.xml", table_styles)
        z.writestr("docProps/core.xml", core)
        z.writestr("docProps/app.xml", app)
        # slides
        for i, lay in enumerate(layouts, 1):
            slide_xml, media = _slide_xml(lay, i, theme, cx, cy)
            z.writestr("ppt/slides/slide%d.xml" % i, slide_xml)
            # slide rels (layout + notes + images)
            rels = ['<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>',
                    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide%d.xml"/>' % i]
            for k, (rid, path) in enumerate(media, start=3):
                ext = Path(path).suffix.lstrip(".").lower()
                target = "../media/slide%d_img%d.%s" % (i, k - 2, ext)
                rels.append('<Relationship Id="%s" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="%s"/>' % (rid, target))
                z.writestr("ppt/media/slide%d_img%d.%s" % (i, k - 2, ext), Path(path).read_bytes())
            z.writestr("ppt/slides/_rels/slide%d.xml.rels" % i,
                       '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                       '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
                       "".join(rels) + '</Relationships>')
            # notes slide
            z.writestr("ppt/notesSlides/notesSlide%d.xml" % i, _notes_xml(lay, i))
            z.writestr("ppt/notesSlides/_rels/notesSlide%d.xml.rels" % i,
                       '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                       '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                       '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="../slides/slide%d.xml"/>'
                       '</Relationships>' % i)
    return {"out": out_path, "slides": n, "mode": "stdlib"}


def _slide_xml(lay, idx, theme, cx, cy):
    ids = _ShapeIds()
    tt = getattr(theme, "title_font", "Calibri")
    tb = getattr(theme, "body_font", "Calibri")
    shapes = []
    media = []
    # background full-bleed
    shapes.append(_rect(ids.next(), "Background", 0, 0, cx / EMU_PER_IN, cy / EMU_PER_IN, lay.bg))
    # images
    for im in lay.images:
        if im.path and Path(im.path).exists():
            rid = "rId%d" % (len(media) + 3 + 100)
            shapes.append(_pic(ids.next(), rid, "Picture", im.x, im.y, im.w, im.h))
            media.append((rid, im.path))
    # rules first
    for b in lay.boxes:
        if b.kind == "rule":
            shapes.append(_rect(ids.next(), "Rule", b.x, b.y, b.w, max(b.h, 0.02), b.color))
    for b in lay.boxes:
        if b.kind == "rule":
            continue
        shapes.append(_sp(ids.next(), b.kind, b.x, b.y, b.w, b.h, _tx_body(b, tt, tb)))
    tree = ('<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
            + "".join(shapes) + '</p:spTree>')
    xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
           'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
           'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
           '<p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="%s"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
           '%s</p:cSld><p:clrMapOvr><a:overrideClrMapping bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2"/></p:clrMapOvr></p:sld>'
           % (_rgb(lay.bg), tree))
    return xml, media


def _notes_paras_body(notes) -> str:
    lines = []
    if notes.get("cues"):
        lines.append(("Notes", True))
        lines += [("- " + c, False) for c in notes["cues"]]
    if notes.get("sources"):
        if lines:
            lines += [("", False), ("", False)]
        lines.append(("Sources", True))
        lines += [("- " + s, False) for s in notes["sources"]]
    if not lines:
        lines = [("", False)]
    body = []
    for ln, bold in lines:
        b = ' b="1"' if bold else ' b="0"'
        body.append('<a:p><a:r><a:rPr lang="en-US" sz="1200"%s dirty="0"/><a:t xml:space="preserve">%s</a:t></a:r></a:p>' % (b, escape(ln)))
    return "".join(body)


def _notes_xml(lay, idx):
    notes = lay.notes or {}
    paras = _notes_paras_body(notes)
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:notes xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr/>'
            '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Notes Placeholder"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
            '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/>'
            '<p:txBody><a:bodyPr/><a:lstStyle/>%s</p:txBody></p:sp>'
            '</p:spTree></p:cSld></p:notes>' % paras)


def _slide_master(theme):
    tt = getattr(theme, "title_font", "Calibri")
    tb = getattr(theme, "body_font", "Calibri")
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:sldMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            '<p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg>'
            '<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr/></p:spTree></p:cSld>'
            '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
            'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
            '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>'
            '<p:txStyles><p:titleStyle><a:lvl1pPr><a:defRPr sz="3200"><a:latin typeface="%s"/><a:ea typeface="%s"/></a:defRPr></a:lvl1pPr></p:titleStyle>'
            '<p:bodyStyle><a:lvl1pPr><a:defRPr sz="2000"><a:latin typeface="%s"/><a:ea typeface="%s"/></a:defRPr></a:lvl1pPr></p:bodyStyle>'
            '<p:otherStyle><a:lvl1pPr><a:defRPr sz="1800"><a:latin typeface="%s"/></a:defRPr></a:lvl1pPr></p:otherStyle></p:txStyles>'
            '</p:sldMaster>' % (escape(tt), escape(tt), escape(tb), escape(tb), escape(tb)))


def _slide_layout(theme):
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:sldLayout xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" type="blank" preserve="1">'
            '<p:cSld name="Blank"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr/></p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>')


def _theme(theme):
    tt = getattr(theme, "title_font", "Calibri")
    tb = getattr(theme, "body_font", "Calibri")
    accent = getattr(theme, "accent", (0x1F, 0x4E, 0x79))
    accent2 = getattr(theme, "accent2", (0xB4, 0x5F, 0x2A))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Academic">'
            '<a:themeElements><a:clrScheme name="Academic">'
            '<a:dk1><a:srgbClr val="1A1D24"/></a:dk1><a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>'
            '<a:dk2><a:srgbClr val="1F4E79"/></a:dk2><a:lt2><a:srgbClr val="F4F5F7"/></a:lt2>'
            '<a:accent1><a:srgbClr val="%s"/></a:accent1><a:accent2><a:srgbClr val="%s"/></a:accent2>'
            '<a:accent3><a:srgbClr val="5B7A99"/></a:accent3><a:accent4><a:srgbClr val="8AA1B8"/></a:accent4>'
            '<a:accent5><a:srgbClr val="C9CED6"/></a:accent5><a:accent6><a:srgbClr val="505763"/></a:accent6>'
            '<a:hlink><a:srgbClr val="1F4E79"/></a:hlink><a:folHlink><a:srgbClr val="5B7A99"/></a:folHlink>'
            '</a:clrScheme>'
            '<a:fontScheme name="Academic"><a:majorFont><a:latin typeface="%s"/><a:ea typeface="%s"/><a:cs typeface=""/></a:majorFont>'
            '<a:minorFont><a:latin typeface="%s"/><a:ea typeface="%s"/><a:cs typeface=""/></a:minorFont></a:fontScheme>'
            '<a:fmtScheme name="Academic"><a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
            '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>'
            '<a:lnStyleLst><a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
            '<a:ln w="25400"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
            '<a:ln w="38100"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>'
            '<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>'
            '<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst>'
            '</a:fmtScheme></a:themeElements></a:theme>' % (
                _rgb(accent), _rgb(accent2), escape(tt), escape(tt), escape(tb), escape(tb)))


def _core_props():
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            '<dc:title>Academic Presentation</dc:title><dc:creator>paper-to-presentation</dc:creator>'
            '<dcterms:created xsi:type="dcterms:W3CDTF">%s</dcterms:created>'
            '<dcterms:modified xsi:type="dcterms:W3CDTF">%s</dcterms:modified>'
            '</cp:coreProperties>' % (now, now))
