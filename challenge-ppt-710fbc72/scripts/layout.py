#!/usr/bin/env python3
"""Single source of layout truth for a deck.

`build_layouts(deck, media)` turns a DeckPlan into a list of `SlideLayout`
objects expressed in inches (for the OOXML writer) and a parallel pixel
geometry (for the preview renderer). Because the PPTX builder and the PNG
previewer both read these same rectangles, the preview is a faithful render of
the deck's geometry rather than a separately-drawn mock.
"""

from __future__ import annotations

import re
from dataclasses import dataclass as _dataclass, dataclass, field
from typing import Any

from outline_plan import DeckPlan, SlidePlan

# 16:9 canvas in inches (matches 1280x720 at 96 dpi).
SLIDE_W = 13.333
SLIDE_H = 7.5
PX_PER_IN = 96.0

MARGIN_X = 0.62
MARGIN_TOP = 0.5
MARGIN_BOTTOM = 0.55
FOOTER_H = 0.35

# Palette (restrained academic look; not a one-note theme).
INK = (0x1A, 0x1D, 0x24)          # near-black text
SUBINK = (0x50, 0x57, 0x63)       # secondary text
ACCENT = (0x1F, 0x4E, 0x79)       # deep academic blue
ACCENT2 = (0xB4, 0x5F, 0x2A)      # warm accent for rules/markers
LIGHT = (0xF4, 0xF5, 0xF7)        # panel fill
RULE = (0xC9, 0xCE, 0xD6)
BG = (0xFF, 0xFF, 0xFF)
COVER_BG = (0x12, 0x1B, 0x2A)
COVER_INK = (0xF7, 0xF9, 0xFC)
COVER_SUB = (0xC6, 0xD2, 0xE2)


@_dataclass
class Theme:
    title_font: str = "Calibri"
    body_font: str = "Calibri"
    accent: tuple = ACCENT
    accent2: tuple = ACCENT2
    ink: tuple = INK
    subink: tuple = SUBINK
    light: tuple = LIGHT
    bg: tuple = BG
    cover_bg: tuple = COVER_BG
    cover_ink: tuple = COVER_INK
    cover_sub: tuple = COVER_SUB
    slide_w_in: float = SLIDE_W
    slide_h_in: float = SLIDE_H
    template_used: str | None = None
    warnings: list = None


@dataclass
class Box:
    """A rectangle + text in inches."""
    kind: str                 # "title"|"subtitle"|"bullet"|"footnote"|"kicker"|"pagenum"|"label"|"body"
    x: float
    y: float
    w: float
    h: float
    text: str = ""
    font_pt: float = 18.0
    bold: bool = False
    italic: bool = False
    color: tuple = INK
    align: str = "left"        # left|center|right
    anchor: str = "top"        # top|middle|bottom
    level: int = 0
    bullet: bool = False
    lines: list[str] = field(default_factory=list)

    def px(self) -> dict[str, int]:
        return {
            "x": int(round(self.x * PX_PER_IN)),
            "y": int(round(self.y * PX_PER_IN)),
            "w": int(round(self.w * PX_PER_IN)),
            "h": int(round(self.h * PX_PER_IN)),
        }


@dataclass
class ImageBox:
    x: float
    y: float
    w: float
    h: float
    path: str | None
    caption: str = ""

    def px(self) -> dict[str, int]:
        return {
            "x": int(round(self.x * PX_PER_IN)),
            "y": int(round(self.y * PX_PER_IN)),
            "w": int(round(self.w * PX_PER_IN)),
            "h": int(round(self.h * PX_PER_IN)),
        }


@dataclass
class SlideLayout:
    role: str
    bg: tuple
    boxes: list[Box] = field(default_factory=list)
    images: list[ImageBox] = field(default_factory=list)
    notes: dict[str, list[str]] = field(default_factory=dict)
    page_number: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "page_number": self.page_number,
            "bg": list(self.bg),
            "boxes": [
                {"kind": b.kind, "px": b.px(), "text": b.text, "font_pt": b.font_pt,
                 "bold": b.bold, "italic": b.italic, "color": list(b.color),
                 "align": b.align, "anchor": b.anchor, "bullet": b.bullet, "lines": b.lines}
                for b in self.boxes
            ],
            "images": [
                {"px": im.px(), "path": im.path, "caption": im.caption}
                for im in self.images
            ],
        }


# --------------------------------------------------------------------------- #
# Text fitting
# --------------------------------------------------------------------------- #

def _est_lines(text: str, font_pt: float, width_in: float) -> int:
    """Rough estimate of wrapped line count for fitting decisions."""
    # Average glyph width ~0.52 * font size for proportional Latin; CJK ~1.0.
    usable_pt = max(width_in * 72.0, 10)
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin = len(text) - cjk
    eff_len = latin * 0.52 * font_pt + cjk * 1.0 * font_pt
    return max(1, int(eff_len / usable_pt + 0.999))


def _fit_bullets(bullets: list[str], width_in: float, height_in: float,
                 start_pt: float = 20.0, min_pt: float = 12.0) -> tuple[float, int]:
    """Return (font_pt, max_items) that fits the box. Drops trailing bullets if
    even min size cannot fit (caller records the drop)."""
    pt = start_pt
    while pt >= min_pt:
        line_h = pt * 1.28 / 72.0           # inches per line
        gap = pt * 0.5 / 72.0
        total = 0.0
        fit = 0
        for b in bullets:
            n = _est_lines(b, pt, width_in - 0.35)
            need = n * line_h + gap
            if total + need > height_in:
                break
            total += need
            fit += 1
        if fit == len(bullets):
            return pt, fit
        pt -= 1.0
    # At min size, keep as many as fit.
    line_h = min_pt * 1.28 / 72.0
    gap = min_pt * 0.5 / 72.0
    total = 0.0
    fit = 0
    for b in bullets:
        n = _est_lines(b, min_pt, width_in - 0.35)
        need = n * line_h + gap
        if total + need > height_in:
            break
        total += need
        fit += 1
    return min_pt, fit


def _title_pt(title: str, width_in: float) -> float:
    pt = 30.0
    while pt > 20.0 and _est_lines(title, pt, width_in) > 1:
        pt -= 1.0
    return pt


# --------------------------------------------------------------------------- #
# Slide builders
# --------------------------------------------------------------------------- #

def build_layouts(deck: DeckPlan, media: dict[str, Any] | None = None,
                  theme: Any | None = None) -> list[SlideLayout]:
    media = media or {}
    colors = _palette(theme)
    layouts: list[SlideLayout] = []
    n = len(deck.slides)
    for i, slide in enumerate(deck.slides):
        page_no = None if slide.role == "cover" else (i)  # cover unnumbered
        if slide.role == "cover":
            layouts.append(_cover_layout(slide, colors))
        elif slide.role == "agenda":
            layouts.append(_agenda_layout(slide, i, n, colors))
        else:
            layouts.append(_content_layout(slide, i, n, media, colors))
    return layouts


def _palette(theme: Any | None) -> dict[str, tuple]:
    defaults = {
        "ink": INK, "subink": SUBINK, "accent": ACCENT, "accent2": ACCENT2,
        "light": LIGHT, "bg": BG, "cover_bg": COVER_BG,
        "cover_ink": COVER_INK, "cover_sub": COVER_SUB,
    }
    if theme is None:
        return defaults
    for name in defaults:
        value = getattr(theme, name, None)
        if isinstance(value, (tuple, list)) and len(value) == 3:
            defaults[name] = tuple(int(channel) for channel in value)
    return defaults


def apply_theme_colors(theme: Any, xml_text: str) -> list[str]:
    """Read the template's DrawingML color scheme into the presentation theme."""
    import xml.etree.ElementTree as ET

    namespace = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    try:
        root = ET.fromstring(xml_text)
        scheme = root.find(f".//{namespace}clrScheme")
    except ET.ParseError as exc:
        return [f"theme color scheme could not be parsed: {exc}"]
    if scheme is None:
        return ["theme color scheme is missing"]

    def read_color(name: str) -> tuple[int, int, int] | None:
        node = scheme.find(f"{namespace}{name}")
        if node is None or not list(node):
            return None
        color = list(node)[0]
        value = color.attrib.get("val")
        if not value or not re.fullmatch(r"[0-9a-fA-F]{6}", value):
            value = color.attrib.get("lastClr")
        if not value or len(value) != 6:
            return None
        try:
            return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            return None

    mapping = {
        "accent": "accent1", "accent2": "accent2", "ink": "dk1",
        "subink": "dk2", "light": "lt2", "bg": "lt1",
        "cover_bg": "accent1", "cover_ink": "lt1", "cover_sub": "lt2",
    }
    warnings = []
    for attr, scheme_name in mapping.items():
        color = read_color(scheme_name)
        if color is None:
            warnings.append(f"theme color {scheme_name} unavailable; used the academic default")
        else:
            setattr(theme, attr, color)
    return warnings


def _cover_layout(slide: SlidePlan, colors: dict[str, tuple]) -> SlideLayout:
    boxes = [
        Box("kicker", MARGIN_X, 1.55, SLIDE_W - 2 * MARGIN_X, 0.4,
            text="ACADEMIC PRESENTATION", font_pt=13, bold=True, color=colors["accent2"]),
        Box("title", MARGIN_X, 2.0, SLIDE_W - 2 * MARGIN_X, 2.1,
            text=slide.title, font_pt=40, bold=True, color=colors["cover_ink"], anchor="top"),
    ]
    if slide.subtitle:
        boxes.append(Box("subtitle", MARGIN_X, 4.35, SLIDE_W - 2 * MARGIN_X, 0.9,
                         text=slide.subtitle, font_pt=18, color=colors["cover_sub"]))
    # accent rule
    boxes.append(Box("rule", MARGIN_X, 4.2, 2.2, 0.06, color=colors["accent2"]))
    return SlideLayout(role="cover", bg=colors["cover_bg"], boxes=boxes, notes=slide.notes)


def _agenda_layout(slide: SlidePlan, idx: int, n: int,
                   colors: dict[str, tuple]) -> SlideLayout:
    boxes = _base_header(slide, colors)
    # two-column agenda list
    items = slide.bullets
    col_w = (SLIDE_W - 2 * MARGIN_X - 0.4) / 2
    top = 1.95
    half = (len(items) + 1) // 2
    for ci, chunk in enumerate([items[:half], items[half:]]):
        x = MARGIN_X + ci * (col_w + 0.4)
        y = top
        for k, it in enumerate(chunk):
            num = ci * half + k + 1
            boxes.append(Box("body", x, y, 0.5, 0.55,
                             text=f"{num:02d}", font_pt=20, bold=True, color=colors["accent2"]))
            boxes.append(Box("body", x + 0.55, y, col_w - 0.55, 0.55,
                             text=it, font_pt=19, color=colors["ink"], anchor="middle"))
            y += 0.72
    _add_footer(boxes, idx, n, colors)
    return SlideLayout(role="agenda", bg=colors["bg"], boxes=boxes, notes=slide.notes, page_number=idx)


_ROLE_KICKER = {
    "question": "MOTIVATION", "related": "PRIOR WORK", "method": "METHOD",
    "results": "RESULTS", "discussion": "DISCUSSION", "limitations": "LIMITATIONS",
    "conclusion": "CONCLUSIONS",
}


def _source_footer(slide: SlidePlan) -> str:
    locs = []
    for ev in slide.evidence:
        sec = ev.get("section")
        pg = ev.get("page")
        if sec and sec not in [x.split(" p.")[0] for x in locs]:
            locs.append(f"{sec}" + (f" p.{pg}" if pg else ""))
    if slide.figure_refs:
        locs = list(dict.fromkeys(slide.figure_refs + locs))
    return ("Source: " + "; ".join(locs)) if locs else ""


def _content_layout(slide: SlidePlan, idx: int, n: int, media: dict[str, Any],
                    colors: dict[str, tuple]) -> SlideLayout:
    boxes = _base_header(slide, colors)
    # Section kicker for orientation (small, above the title rule).
    kicker = _ROLE_KICKER.get(slide.role, "")
    if kicker:
        boxes.append(Box("kicker", MARGIN_X, MARGIN_TOP - 0.02, 6.0, 0.3,
                         text=kicker, font_pt=11, bold=True, color=colors["accent2"]))
    body_top = 1.95
    body_bottom = SLIDE_H - MARGIN_BOTTOM - FOOTER_H
    body_h = body_bottom - body_top

    # Decide whether to show a figure on the right.
    img = _pick_image(slide, media)
    has_img = img is not None

    if has_img:
        text_w = (SLIDE_W - 2 * MARGIN_X) * 0.52
        fig_x = MARGIN_X + text_w + 0.45
        fig_w = SLIDE_W - MARGIN_X - fig_x
        fig_h = body_h * 0.82
        fit_x, fit_y, fit_w, fit_h = _contain_image(img["path"], fig_x, body_top, fig_w, fig_h)
        im = ImageBox(fit_x, fit_y, fit_w, fit_h, img["path"], img.get("caption", ""))
        # frame label
        boxes.append(Box("label", fig_x, body_top + fig_h + 0.02, fig_w, 0.3,
                         text=img.get("label", "Figure"), font_pt=11, italic=True, color=colors["subink"]))
    else:
        text_w = SLIDE_W - 2 * MARGIN_X

    bullets = slide.bullets or []
    pt, fit = _fit_bullets(bullets, text_w, body_h, start_pt=21.0, min_pt=13.0)
    shown = bullets[:fit]
    y = body_top
    for b in shown:
        line_h = pt * 1.28 / 72.0
        nlines = _est_lines(b, pt, text_w - 0.35)
        h = max(line_h * nlines + pt * 0.5 / 72.0, 0.4)
        boxes.append(Box("bullet", MARGIN_X, y, text_w, h, text=b, font_pt=pt,
                         color=colors["ink"], bullet=True, level=0))
        y += h
    # Evidence/citation line if a figure is referenced.
    if slide.figure_refs:
        refs = ", ".join(dict.fromkeys(slide.figure_refs))
        boxes.append(Box("footnote", MARGIN_X, body_bottom - 0.05, text_w, 0.3,
                         text=f"References: {refs}", font_pt=10, italic=True, color=colors["subink"]))

    if has_img:
        layouts_img = [im]
    else:
        layouts_img = []

    _add_footer(boxes, idx, n, colors, source=_source_footer(slide))
    return SlideLayout(role=slide.role, bg=colors["bg"], boxes=boxes, images=layouts_img,
                       notes=slide.notes, page_number=idx)


def _base_header(slide: SlidePlan, colors: dict[str, tuple]) -> list[Box]:
    width = SLIDE_W - 2 * MARGIN_X
    tpt = _title_pt(slide.title, width)
    boxes = [
        Box("title", MARGIN_X, MARGIN_TOP, width, 0.95,
            text=slide.title, font_pt=tpt, bold=True, color=colors["accent"]),
        Box("rule", MARGIN_X, MARGIN_TOP + 0.95, 1.6, 0.05, color=colors["accent2"]),
    ]
    if slide.subtitle:
        boxes.append(Box("subtitle", MARGIN_X, MARGIN_TOP + 1.0, width, 0.35,
                         text=slide.subtitle, font_pt=13, color=colors["subink"]))
    return boxes


def _add_footer(boxes: list[Box], idx: int, n: int, colors: dict[str, tuple],
                source: str = "") -> None:
    y = SLIDE_H - MARGIN_BOTTOM
    if source:
        boxes.append(Box("footnote", MARGIN_X, y, SLIDE_W - 2 * MARGIN_X - 0.8, FOOTER_H,
                         text=source, font_pt=9, italic=True, color=colors["subink"], anchor="middle"))
    boxes.append(Box("pagenum", SLIDE_W - MARGIN_X - 0.6, y, 0.6, FOOTER_H,
                     text=str(idx), font_pt=10, color=colors["subink"], align="right", anchor="middle"))


def _contain_image(path: str, x: float, y: float, width: float,
                   height: float) -> tuple[float, float, float, float]:
    """Fit a figure inside its frame without stretching or cropping it."""
    try:
        from PIL import Image
        with Image.open(path) as image:
            image_width, image_height = image.size
        if image_width <= 0 or image_height <= 0:
            return x, y, width, height
        scale = min(width / image_width, height / image_height)
        fitted_width = image_width * scale
        fitted_height = image_height * scale
        return (x + (width - fitted_width) / 2,
                y + (height - fitted_height) / 2,
                fitted_width, fitted_height)
    except Exception:  # noqa: BLE001
        return x, y, width, height


def _pick_image(slide: SlidePlan, media: dict[str, Any]) -> dict[str, Any] | None:
    # Figures may appear where their evidence lives: results (main) and method
    # (e.g. a workflow/pipeline figure). Other roles should not borrow a
    # results figure just for decoration.
    if slide.role not in ("results", "method"):
        return None
    """Return an image dict {path,label,caption} for this slide if one is
    available and relevant. media maps figure labels -> {path,...} and page
    -> [images]. We only attach an image the slide actually references."""
    by_label = media.get("by_label", {})
    for ref in slide.figure_refs:
        key = ref.strip()
        if key in by_label:
            return by_label[key]
        # try loose match
        for lab, info in by_label.items():
            if lab.lower() == key.lower():
                return info
    # A page-level evidence locator is also a concrete reference. This keeps
    # figures from an existing slide deck attached when its text has no explicit
    # "Figure N" label.
    by_page = media.get("by_page", {})
    evidence_pages = [e.get("page") for e in slide.evidence if e.get("page") is not None]
    for page in evidence_pages:
        images = by_page.get(page) or by_page.get(str(page)) or []
        if images:
            return {"path": images[0], "label": f"Source page {page}", "caption": ""}
    return None


def scale_layout(lay: SlideLayout, target_w: float, target_h: float) -> SlideLayout:
    """Scale a layout authored on the design canvas to a template's slide size."""
    sx = target_w / SLIDE_W
    sy = target_h / SLIDE_H
    boxes = []
    for b in lay.boxes:
        nb = Box(b.kind, b.x * sx, b.y * sy, b.w * sx, b.h * sy, text=b.text,
                 font_pt=b.font_pt, bold=b.bold, italic=b.italic, color=b.color,
                 align=b.align, anchor=b.anchor, level=b.level, bullet=b.bullet, lines=list(b.lines))
        # Scale font modestly with the smaller dimension so text does not overflow.
        nb.font_pt = max(8.0, round(b.font_pt * min(sx, sy), 1))
        boxes.append(nb)
    images = [ImageBox(im.x * sx, im.y * sy, im.w * sx, im.h * sy, im.path, im.caption)
              for im in lay.images]
    return SlideLayout(role=lay.role, bg=lay.bg, boxes=boxes, images=images,
                       notes=lay.notes, page_number=lay.page_number)


def classify_template_layout(layout) -> dict[str, Any]:
    """Describe a template slide layout by its placeholder signature."""
    phs = list(layout.placeholders)
    title_idx = None
    body_idx = None
    subtitle_idx = None
    picture_idx = None
    content_idxs = []
    for p in phs:
        try:
            t = p.placeholder_format.type
            idx = p.placeholder_format.idx
        except Exception:  # noqa: BLE001
            continue
        tname = str(t)
        if "TITLE" in tname and "SUB" not in tname:
            title_idx = idx
        if "SUBTITLE" in tname:
            subtitle_idx = idx
        if "CENTER_TITLE" in tname:
            title_idx = idx
        if "PICTURE" in tname:
            picture_idx = idx
        if "BODY" in tname or "OBJECT" in tname:
            content_idxs.append(idx)
            if body_idx is None:
                body_idx = idx
    return {
        "name": layout.name, "n_ph": len(phs), "title_idx": title_idx,
        "subtitle_idx": subtitle_idx, "body_idx": body_idx,
        "content_idxs": content_idxs, "picture_idx": picture_idx,
        "has_title": title_idx is not None, "n_content": len(content_idxs),
    }


def pick_layouts(layouts_list) -> dict[str, int]:
    """Choose template layout indices for roles: cover, agenda, content,
    content_figure, section. Falls back to any sensible layout."""
    sigs = [(i, classify_template_layout(l)) for i, l in enumerate(layouts_list)]
    picks: dict[str, int] = {}
    # cover: has title + subtitle
    for i, sig in sigs:
        if sig["has_title"] and sig["subtitle_idx"] is not None:
            picks["cover"] = i
            break
    # content: title + exactly ~1 content
    for i, sig in sigs:
        if sig["has_title"] and sig["n_content"] >= 1 and sig["subtitle_idx"] is None:
            if "content" not in picks:
                picks["content"] = i
    # content with two contents (for figure slides)
    for i, sig in sigs:
        if sig["has_title"] and sig["n_content"] >= 2:
            picks["content_figure"] = i
            break
    # picture layout
    for i, sig in sigs:
        if sig["has_title"] and sig["picture_idx"] is not None:
            picks["picture"] = i
            break
    picks.setdefault("content", picks.get("content", 1 if len(sigs) > 1 else 0))
    picks.setdefault("content_figure", picks.get("content", 0))
    picks.setdefault("agenda", picks.get("content", 0))
    picks.setdefault("cover", picks.get("content", 0))
    return picks


if __name__ == "__main__":
    import json, sys
    from paper_extract import extract
    from outline_plan import plan_deck
    src = sys.argv[1]
    m = extract(src)
    d = plan_deck(m, {"max_slides": 10})
    lays = build_layouts(d)
    print(json.dumps([l.to_dict() for l in lays], ensure_ascii=False, indent=2)[:1500])
