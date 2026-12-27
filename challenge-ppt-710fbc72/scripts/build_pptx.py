#!/usr/bin/env python3
"""Build an editable PPTX from SlideLayout objects using python-pptx.

Every visible element is a native editable shape with real text (not an image of
text), so the deck opens and edits slide by slide. Optional template: if a .pptx
is supplied, we reuse its slide size and its Theme fonts/colors by editing the
default template in place (python-pptx preserves the theme part). We do not
clone arbitrary vendor masters (unreliable), but we do adopt the size, title and
body fonts, and the accent color from the supplied deck when available.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.util import Inches, Pt, Emu
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE
from pptx.oxml.ns import qn

from layout import (SlideLayout, Box, ImageBox, SLIDE_W, SLIDE_H, INK, SUBINK,
                    ACCENT, ACCENT2, LIGHT, RULE, BG, COVER_BG, COVER_INK, COVER_SUB,
                    scale_layout, pick_layouts, classify_template_layout,
                    apply_theme_colors, Theme)


# --------------------------------------------------------------------------- #
# Theme / template adaptation
# --------------------------------------------------------------------------- #

def _available_fonts() -> set[str]:
    """Best-effort font availability check (Windows fonts dir + fc-list)."""
    fonts = set()
    try:
        import matplotlib.font_manager as fm
        for f in fm.fontManager.ttflist:
            fonts.add(f.name)
    except Exception:  # noqa: BLE001
        pass
    # Common fallback set is assumed present even if probe fails.
    fonts.update({"Calibri", "Arial", "Helvetica", "DejaVu Sans", "Liberation Sans"})
    return fonts


def resolve_font(preferred: str, fallback: str = "Arial") -> tuple[str, str | None]:
    avail = _available_fonts()
    if preferred in avail:
        return preferred, None
    if fallback in avail:
        return fallback, f"font '{preferred}' unavailable; substituted '{fallback}'"
    return "DejaVu Sans", f"fonts '{preferred}/{fallback}' unavailable; substituted 'DejaVu Sans'"


def _cjk_font_available() -> str | None:
    try:
        import matplotlib.font_manager as fm
        names = {f.name for f in fm.fontManager.ttflist}
        for cand in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "Source Han Sans SC",
                     "Microsoft JhengHei", "STSong", "SimSun"):
            if cand in names:
                return cand
    except Exception:  # noqa: BLE001
        pass
    return None


def load_theme(template_path: str | None, language: str = "en") -> Theme:
    theme = Theme(warnings=[])
    if template_path and Path(template_path).exists():
        try:
            prs = Presentation(template_path)
            theme.slide_w_in = prs.slide_width / 914400.0
            theme.slide_h_in = prs.slide_height / 914400.0
            theme.template_used = template_path
            # Try to read theme fonts from the theme part.
            try:
                part = prs.slide_masters[0].part
                for rel in part.rels.values():
                    if "theme" in rel.reltype:
                        import re as _re
                        xml = rel.target_part.blob.decode("utf-8", "ignore")
                        theme.warnings.extend(apply_theme_colors(theme, xml))
                        m = _re.search(r'<a:majorFont>.*?typeface="([^"]+)"', xml, _re.S)
                        if m:
                            theme.title_font = m.group(1) or theme.title_font
                        m2 = _re.search(r'<a:minorFont>.*?typeface="([^"]+)"', xml, _re.S)
                        if m2:
                            theme.body_font = m2.group(1) or theme.body_font
                        break
            except Exception as exc:  # noqa: BLE001
                theme.warnings.append(f"theme font read failed: {exc}")
        except Exception as exc:  # noqa: BLE001
            theme.warnings.append(f"template load failed ({exc}); using default theme")
    title_font, w1 = resolve_font(theme.title_font)
    body_font, w2 = resolve_font(theme.body_font)
    theme.title_font = title_font
    theme.body_font = body_font
    for w in (w1, w2):
        if w:
            theme.warnings.append(w)
    if language == "zh":
        cjk = _cjk_font_available()
        if cjk:
            theme.title_font = cjk
            theme.body_font = cjk
        else:
            theme.warnings.append("Chinese content but no CJK font found; text may not render.")
    return theme


# --------------------------------------------------------------------------- #
# Build
# --------------------------------------------------------------------------- #

def _rgb(t: tuple) -> RGBColor:
    return RGBColor(t[0], t[1], t[2])


def _set_line_spacing(paragraph, spacing: float) -> None:
    pPr = paragraph._p.get_or_add_pPr()
    lnSpc = pPr.find(qn("a:lnSpc"))
    if lnSpc is None:
        lnSpc = pPr.makeelement(qn("a:lnSpc"), {})
        pPr.append(lnSpc)
    pct = lnSpc.makeelement(qn("a:spcPct"), {"val": str(int(spacing * 100000))})
    lnSpc.append(pct)


def _set_slide_background(slide, fallback_color: tuple) -> None:
    """Keep an explicit template background, otherwise apply the extracted theme fill."""
    for owner in (slide.slide_layout, slide.slide_layout.slide_master):
        try:
            fill = owner.background.fill
            if fill.type is not None and "SOLID" in str(fill.type):
                rgb = fill.fore_color.rgb
                if rgb is not None:
                    slide.background.fill.solid()
                    slide.background.fill.fore_color.rgb = rgb
                    return
        except Exception:  # noqa: BLE001
            continue
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = _rgb(fallback_color)


def _add_bullet_char(paragraph, color: tuple) -> None:
    pPr = paragraph._p.get_or_add_pPr()
    # Remove any existing bullet defs.
    for tag in ("a:buNone", "a:buChar", "a:buAutoNum"):
        el = pPr.find(qn(tag))
        if el is not None:
            pPr.remove(el)
    buClr = pPr.makeelement(qn("a:buClr"), {})
    srgb = buClr.makeelement(qn("a:srgbClr"), {"val": "%02X%02X%02X" % color})
    buClr.append(srgb)
    pPr.append(buClr)
    buFont = pPr.makeelement(qn("a:buFont"), {"typeface": "Arial"})
    pPr.append(buFont)
    buChar = pPr.makeelement(qn("a:buChar"), {"char": "\u25AA"})
    pPr.append(buChar)


def _style_run(run, font_pt, bold, italic, color, font_name):
    run.font.size = Pt(font_pt)
    run.font.bold = bold
    run.font.italic = italic
    run.font.name = font_name
    run.font.color.rgb = _rgb(color)


def _add_textbox(slide, box: Box, theme: Theme, is_cover: bool):
    tb = slide.shapes.add_textbox(Inches(box.x), Inches(box.y), Inches(box.w), Inches(box.h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = {"top": MSO_ANCHOR.TOP, "middle": MSO_ANCHOR.MIDDLE,
                          "bottom": MSO_ANCHOR.BOTTOM}[box.anchor]
    tf.margin_left = Emu(0); tf.margin_right = Emu(0)
    tf.margin_top = Emu(0); tf.margin_bottom = Emu(0)
    p = tf.paragraphs[0]
    p.alignment = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER,
                   "right": PP_ALIGN.RIGHT}[box.align]
    if box.kind == "bullet":
        _set_line_spacing(p, 1.15)
    font_name = theme.title_font if box.kind in ("title", "kicker") else theme.body_font
    run = p.add_run()
    run.text = box.text
    _style_run(run, box.font_pt, box.bold, box.italic, box.color, font_name)
    if box.bullet:
        _add_bullet_char(p, box.color)
        pPr = p._p.get_or_add_pPr()
        pPr.set("marL", str(int(0.30 * 914400)))
        pPr.set("indent", str(int(-0.30 * 914400)))
    if is_cover and box.kind == "title":
        tf.word_wrap = True
    return tb


def _add_rule(slide, box: Box):
    shp = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(box.x), Inches(box.y),
                                 Inches(box.w), Inches(box.h))
    shp.fill.solid()
    shp.fill.fore_color.rgb = _rgb(box.color)
    shp.line.fill.background()
    shp.shadow.inherit = False
    return shp


def _add_bg(slide, color: tuple):
    # Full-bleed rectangle behind everything.
    shp = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0,
                                 Inches(SLIDE_W), Inches(SLIDE_H))
    shp.fill.solid(); shp.fill.fore_color.rgb = _rgb(color)
    shp.line.fill.background(); shp.shadow.inherit = False
    return shp


def _add_image(slide, im: ImageBox):
    if not im.path or not Path(im.path).exists():
        return None
    try:
        return _add_picture_contain(slide, im.path, im.x, im.y, im.w, im.h)
    except Exception:  # noqa: BLE001
        return None


def _image_size(path: str) -> tuple[int, int] | None:
    try:
        from PIL import Image
        with Image.open(path) as image:
            return image.size
    except Exception:  # noqa: BLE001
        return None


def _add_picture_contain(slide, path: str, x: float, y: float,
                         width: float, height: float):
    """Add a complete image inside a frame while preserving its aspect ratio."""
    size = _image_size(path)
    if not size or not size[0] or not size[1]:
        return slide.shapes.add_picture(path, Inches(x), Inches(y), Inches(width), Inches(height))
    scale = min(width / size[0], height / size[1])
    fitted_width = size[0] * scale
    fitted_height = size[1] * scale
    left = x + (width - fitted_width) / 2
    top = y + (height - fitted_height) / 2
    return slide.shapes.add_picture(path, Inches(left), Inches(top),
                                    Inches(fitted_width), Inches(fitted_height))


def _set_notes(slide, notes: dict[str, list[str]]):
    cues = notes.get("cues") or []
    sources = notes.get("sources") or []
    lines = []
    if cues:
        lines.append("Notes")
        for c in cues:
            lines.append(f"- {c}")
    if sources:
        if lines:
            lines.append("")
            lines.append("")
        lines.append("Sources")
        for s in sources:
            lines.append(f"- {s}")
    if not lines:
        return
    tf = slide.notes_slide.notes_text_frame
    tf.clear()
    # First paragraph = "Notes" heading bold; subsequent as plain lines.
    first = True
    for ln in lines:
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        run = p.add_run(); run.text = ln
        if ln in ("Notes", "Sources"):
            run.font.bold = True


def _set_bg_fill(slide, color: tuple):
    # Set the slide background fill (behind shapes) via XML.
    from pptx.oxml.ns import qn as _qn
    bg = slide.background
    bg.fill.solid()
    bg.fill.fore_color.rgb = _rgb(color)


def build_pptx(layouts: list[SlideLayout], out_path: str, theme: Theme,
               base_prs_path: str | None = None) -> dict[str, Any]:
    warnings = list(theme.warnings or [])
    if base_prs_path and Path(base_prs_path).exists():
        prs = Presentation(base_prs_path)
        # Remove existing slides so we author fresh pages but keep the theme.
        _remove_all_slides(prs)
    else:
        prs = Presentation()
    # Force 16:9 unless a template dictated a size.
    if theme.template_used is None:
        prs.slide_width = Inches(SLIDE_W)
        prs.slide_height = Inches(SLIDE_H)

    # Use blank layout (index 6 in default template) to avoid placeholder clash.
    blank = _blank_layout(prs)
    for lay in layouts:
        slide = prs.slides.add_slide(blank)
        _set_bg_fill(slide, lay.bg)
        # images first (under text)
        for im in lay.images:
            _add_image(slide, im)
        # then boxes; rules first for correct z-order
        for box in lay.boxes:
            if box.kind == "rule":
                _add_rule(slide, box)
        for box in lay.boxes:
            if box.kind == "rule":
                continue
            _add_textbox(slide, box, theme, is_cover=(lay.role == "cover"))
        _set_notes(slide, lay.notes)

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    prs.save(out_path)
    return {"out": out_path, "slides": len(layouts), "warnings": warnings}


def _blank_layout(prs):
    for layout in prs.slide_layouts:
        if layout.name.lower() in ("blank", "title only") and len(layout.placeholders) == 0:
            return layout
    # Fallback: last layout.
    for layout in prs.slide_layouts:
        if len(layout.placeholders) == 0:
            return layout
    return prs.slide_layouts[6] if len(prs.slide_layouts) > 6 else prs.slide_layouts[-1]


def _remove_all_slides(prs):
    xml_slides = prs.slides._sldIdLst
    slides = list(xml_slides)
    for sld in slides:
        rId = sld.get(qn("r:id"))
        prs.part.drop_rel(rId)
        xml_slides.remove(sld)


def _ph_by_idx(slide, idx):
    for p in slide.placeholders:
        if p.placeholder_format.idx == idx:
            return p
    return None


def _fill_placeholder_text(ph, text: str, font_pt: float | None, bold: bool,
                           color: tuple | None, font_name: str, bullet: bool = False,
                           italic: bool = False):
    tf = ph.text_frame
    tf.word_wrap = True
    tf.clear()
    p = tf.paragraphs[0]
    run = p.add_run(); run.text = text
    if font_pt:
        run.font.size = Pt(font_pt)
    run.font.bold = bold
    run.font.italic = italic
    run.font.name = font_name
    if color is not None:
        run.font.color.rgb = _rgb(color)
    if bullet:
        _add_bullet_char(p, color or INK)


def _fill_placeholder_bullets(ph, bullets: list[str], theme: "Theme", color: tuple,
                              font_pt: float | None = None):
    tf = ph.text_frame
    tf.word_wrap = True
    tf.clear()
    first = True
    for b in bullets:
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        run = p.add_run(); run.text = b
        if font_pt:
            run.font.size = Pt(font_pt)
        run.font.name = theme.body_font
        run.font.color.rgb = _rgb(color)
        _add_bullet_char(p, color)
        pPr = p._p.get_or_add_pPr()
        pPr.set("marL", str(int(0.30 * 914400)))
        pPr.set("indent", str(int(-0.30 * 914400)))


def _add_slide_number(slide, idx: int, layout_sig: dict, theme: "Theme"):
    # Reuse a slide-number placeholder if the layout has one.
    for p in slide.placeholders:
        try:
            if "SLIDE_NUMBER" in str(p.placeholder_format.type):
                p.text_frame.text = str(idx)
                return
        except Exception:  # noqa: BLE001
            pass
    # else small textbox bottom-right (scaled to slide)
    W = theme.slide_w_in; H = theme.slide_h_in
    tb = slide.shapes.add_textbox(Inches(W - 0.8), Inches(H - 0.5), Inches(0.6), Inches(0.35))
    tf = tb.text_frame; tf.clear()
    r = tf.paragraphs[0].add_run(); r.text = str(idx)
    r.font.size = Pt(10); r.font.name = theme.body_font
    r.font.color.rgb = _rgb(SUBINK)
    tf.paragraphs[0].alignment = PP_ALIGN.RIGHT


def _add_speaker_track(slide, notes):
    _set_notes(slide, notes)


def build_pptx_template(layouts: list[SlideLayout], out_path: str, theme: "Theme",
                        template_path: str) -> dict[str, Any]:
    """Build a deck that respects a supplied template's masters and layouts by
    filling real placeholders, with non-fatal fallback to textboxes when a
    placeholder is missing."""
    warnings = list(theme.warnings or [])
    prs = Presentation(template_path)
    _remove_all_slides(prs)
    target_w = prs.slide_width / 914400.0
    target_h = prs.slide_height / 914400.0
    picks = pick_layouts(prs.slide_layouts)
    fallbacks = 0
    image_placeholder_fallbacks = 0

    for i, lay in enumerate(layouts, 1):
        # Choose a template layout for this role.
        if lay.role == "cover":
            li = picks["cover"]
        elif lay.role in ("results",) and lay.images and "content_figure" in picks:
            li = picks["content_figure"]
        else:
            li = picks["content"]
        tpl_layout = prs.slide_layouts[li]
        sig = classify_template_layout(tpl_layout)
        slide = prs.slides.add_slide(tpl_layout)
        _set_slide_background(slide, lay.bg)

        # Scale the authored boxes to this template's slide size.
        scaled = scale_layout(lay, target_w, target_h)

        placed = set()
        # Title
        title_box = next((b for b in scaled.boxes if b.kind == "title"), None)
        if sig["title_idx"] is not None and title_box is not None:
            ph = _ph_by_idx(slide, sig["title_idx"])
            if ph is not None:
                _fill_placeholder_text(ph, title_box.text, title_box.font_pt, True,
                                       title_box.color, theme.title_font)
                placed.add(id(title_box))
        # Subtitle
        sub_box = next((b for b in scaled.boxes if b.kind == "subtitle"), None)
        if sig["subtitle_idx"] is not None and sub_box is not None:
            ph = _ph_by_idx(slide, sig["subtitle_idx"])
            if ph is not None:
                _fill_placeholder_text(ph, sub_box.text, sub_box.font_pt, False,
                                       sub_box.color, theme.body_font)
                placed.add(id(sub_box))
        # Body bullets -> first content placeholder.
        bullet_boxes = [b for b in scaled.boxes if b.kind == "bullet"]
        if bullet_boxes and sig["body_idx"] is not None:
            ph = _ph_by_idx(slide, sig["body_idx"])
            if ph is not None:
                nb = len(bullet_boxes)
                pt = 22.0 if nb <= 2 else (19.0 if nb == 3 else 16.0)
                # Shrink a touch when the template is small.
                if theme.slide_w_in < 12:
                    pt -= 2.0
                _fill_placeholder_bullets(ph, [b.text for b in bullet_boxes], theme,
                                          bullet_boxes[0].color, font_pt=pt)
                for b in bullet_boxes:
                    placed.add(id(b))
        # Images -> a content/picture placeholder if available, else floating.
        img_placed = False
        if lay.images:
            photo_ph = None
            for p in slide.placeholders:
                try:
                    if "PICTURE" in str(p.placeholder_format.type):
                        photo_ph = p; break
                except Exception:  # noqa: BLE001
                    pass
            im = lay.images[0]
            if photo_ph is not None and im.path and Path(im.path).exists():
                try:
                    size = _image_size(im.path)
                    placeholder_ratio = photo_ph.width / max(photo_ph.height, 1)
                    image_ratio = size[0] / size[1] if size else 0
                    ratio_match = image_ratio and abs(image_ratio / placeholder_ratio - 1.0) <= 0.05
                    if ratio_match:
                        photo_ph.insert_picture(im.path)
                        img_placed = True
                    else:
                        _add_picture_contain(
                            slide, im.path,
                            photo_ph.left / 914400.0, photo_ph.top / 914400.0,
                            photo_ph.width / 914400.0, photo_ph.height / 914400.0)
                        img_placed = True
                        image_placeholder_fallbacks += 1
                except Exception:  # noqa: BLE001
                    img_placed = False
            if not img_placed:
                # Use the scaled geometry for the figure area, but compute from target size.
                s_im = scaled.images[0] if scaled.images else None
                if s_im and s_im.path and Path(s_im.path).exists():
                    try:
                        _add_picture_contain(slide, s_im.path, s_im.x, s_im.y, s_im.w, s_im.h)
                        img_placed = True
                        image_placeholder_fallbacks += 1
                    except Exception:  # noqa: BLE001
                        img_placed = False

        # Any boxes not placed in a placeholder -> textboxes (fallback).
        for b in scaled.boxes:
            if id(b) in placed:
                continue
            if b.kind in ("rule", "pagenum"):
                if b.kind == "rule":
                    _add_rule(slide, b)
                continue
            _add_textbox(slide, b, theme, is_cover=(lay.role == "cover"))
            fallbacks += 1

        # Slide number for non-cover.
        if lay.role != "cover":
            _add_slide_number(slide, i, sig, theme)

        _set_notes(slide, lay.notes)

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    prs.save(out_path)
    return {"out": out_path, "slides": len(layouts), "warnings": warnings,
            "mode": "template", "placeholder_fallbacks": fallbacks,
            "image_placeholder_fallbacks": image_placeholder_fallbacks,
            "template_layouts": picks,
            "slide_layout_names": [slide.slide_layout.name for slide in prs.slides],
            "master_count": len(prs.slide_masters),
            "layout_count": sum(len(master.slide_layouts) for master in prs.slide_masters)}


if __name__ == "__main__":
    import json, sys
    from paper_extract import extract
    from outline_plan import plan_deck
    from layout import build_layouts
    src = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else "out.pptx"
    m = extract(src)
    d = plan_deck(m, {"max_slides": 10})
    lays = build_layouts(d)
    th = load_theme(None)
    print(json.dumps(build_pptx(lays, out, th), ensure_ascii=False))
