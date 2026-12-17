#!/usr/bin/env python3
"""Render PNG slide previews from SlideLayout geometry using Pillow.

This is a faithful rasterisation of the exact rectangles the PPTX builder uses,
so the preview reflects the deck's real geometry, text sizes and colors. If a
PDF of the exported PPTX can be produced (LibreOffice or a renderer is present),
that truer render is preferred; otherwise these geometry previews stand in and
are clearly labelled as layout previews in the provenance.

Outputs both per-slide PNGs and a contact sheet, plus a text-fit check report.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from layout import SlideLayout, Box, ImageBox, PX_PER_IN, SLIDE_W, SLIDE_H, _est_lines


W = int(round(SLIDE_W * PX_PER_IN))     # 1280
H = int(round(SLIDE_H * PX_PER_IN))     # 720


_FONT_CANDIDATES_REG = [
    "DejaVuSans.ttf", "DejaVuSansCondensed.ttf", "arial.ttf", "calibri.ttf",
    "LiberationSans-Regular.ttf", "segoeui.ttf",
]
_FONT_CANDIDATES_BOLD = [
    "DejaVuSans-Bold.ttf", "arialbd.ttf", "calibrib.ttf",
    "LiberationSans-Bold.ttf", "segoeuib.ttf",
]
_FONT_CANDIDATES_ITAL = [
    "DejaVuSans-Oblique.ttf", "ariali.ttf", "calibrii.ttf",
    "LiberationSans-Italic.ttf", "segoeuii.ttf",
]


def _font_path(bold: bool, italic: bool) -> str | None:
    base = None
    try:
        import matplotlib
        base = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
    except Exception:  # noqa: BLE001
        base = None
    cands = _FONT_CANDIDATES_BOLD if bold else (_FONT_CANDIDATES_ITAL if italic else _FONT_CANDIDATES_REG)
    if base is not None:
        for name in cands:
            p = base / name
            if p.exists():
                return str(p)
    # System fonts.
    windir = os.environ.get("WINDIR", r"C:\Windows")
    sys_cands = {
        True: [rf"{windir}\Fonts\arialbd.ttf", rf"{windir}\Fonts\calibrib.ttf"],
        False: [rf"{windir}\Fonts\arial.ttf", rf"{windir}\Fonts\calibri.ttf"],
    }
    for p in sys_cands[bold]:
        if Path(p).exists():
            return p
    return None


_CJK_TTF_CACHE = {}
def _cjk_ttf() -> str | None:
    if "p" in _CJK_TTF_CACHE:
        return _CJK_TTF_CACHE["p"]
    import glob
    windir = os.environ.get("WINDIR", r"C:\Windows")
    for name in ("msyh.ttc", "msyh.ttf", "simhei.ttf", "simsun.ttc", "msyhbd.ttc"):
        p = Path(windir) / "Fonts" / name
        if p.exists():
            _CJK_TTF_CACHE["p"] = str(p)
            return str(p)
    _CJK_TTF_CACHE["p"] = None
    return None


def _has_cjk(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


def _load_font(bold: bool, italic: bool, px: float, text: str = ""):
    if _has_cjk(text):
        cjk = _cjk_ttf()
        if cjk:
            try:
                return ImageFont.truetype(cjk, max(6, int(round(px))))
            except Exception:  # noqa: BLE001
                pass
    path = _font_path(bold, italic)
    size = max(6, int(round(px)))
    if path:
        try:
            return ImageFont.truetype(path, size)
        except Exception:  # noqa: BLE001
            pass
    try:
        return ImageFont.load_default(size)
    except Exception:  # noqa: BLE001
        return ImageFont.load_default()


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> list[str]:
    words = text.split(" ")
    # CJK: break by character if no spaces.
    if len(words) == 1:
        words = list(text)
        sep = ""
    else:
        sep = " "
    lines = []
    cur = ""
    for w in words:
        trial = (cur + sep + w) if cur else w
        bbox = draw.textbbox((0, 0), trial, font=font)
        if bbox[2] - bbox[0] <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines or [""]


def render_slide_png(lay: SlideLayout, out_path: str, font_scale: float = 1.0,
                     canvas_w: int = W, canvas_h: int = H) -> dict[str, Any]:
    img = Image.new("RGB", (canvas_w, canvas_h), tuple(lay.bg))
    draw = ImageDraw.Draw(img)
    overflow = []

    # images
    for im in lay.images:
        p = im.px()
        if im.path and Path(im.path).exists():
            try:
                pic = Image.open(im.path).convert("RGB")
                pic.thumbnail((p["w"], p["h"]))
                px = p["x"] + (p["w"] - pic.width) // 2
                py = p["y"] + (p["h"] - pic.height) // 2
                img.paste(pic, (px, py))
                draw.rectangle([p["x"], p["y"], p["x"] + p["w"], p["y"] + p["h"]],
                               outline=(200, 205, 212), width=1)
            except Exception:  # noqa: BLE001
                draw.rectangle([p["x"], p["y"], p["x"] + p["w"], p["y"] + p["h"]],
                               outline=(200, 60, 60), width=2)
        else:
            # Placeholder frame for a referenced-but-missing figure.
            draw.rectangle([p["x"], p["y"], p["x"] + p["w"], p["y"] + p["h"]],
                           outline=(190, 195, 202), width=1, fill=(248, 249, 251))
            draw.text((p["x"] + 12, p["y"] + 12), "(figure)", fill=(120, 125, 132),
                      font=_load_font(False, True, 14 * font_scale))

    # rules (draw before text)
    for b in lay.boxes:
        if b.kind == "rule":
            p = b.px()
            draw.rectangle([p["x"], p["y"], p["x"] + p["w"], p["y"] + max(p["h"], 2)],
                           fill=tuple(b.color))

    for b in lay.boxes:
        if b.kind == "rule":
            continue
        p = b.px()
        px_font = b.font_pt * PX_PER_IN / 72.0 * font_scale
        font = _load_font(b.bold, b.italic, px_font, text=b.text or '')
        text = b.text or ""
        max_w = p["w"]
        if b.bullet:
            text = "\u25AA  " + text
            max_w = p["w"]
        lines = _wrap(draw, text, font, max_w)
        line_h = (px_font * 1.18)
        total_h = len(lines) * line_h
        if total_h > p["h"] + 4:
            overflow.append({"kind": b.kind, "text": text[:60], "need_px": int(total_h), "have_px": p["h"]})
        # vertical anchor
        if b.anchor == "middle":
            ty = p["y"] + max(0, (p["h"] - total_h) / 2)
        elif b.anchor == "bottom":
            ty = p["y"] + max(0, p["h"] - total_h)
        else:
            ty = p["y"]
        for li, line in enumerate(lines):
            tw = draw.textbbox((0, 0), line, font=font)
            lw = tw[2] - tw[0]
            if b.align == "center":
                tx = p["x"] + max(0, (p["w"] - lw) / 2)
            elif b.align == "right":
                tx = p["x"] + max(0, p["w"] - lw)
            else:
                tx = p["x"]
            draw.text((tx, ty + li * line_h), line, font=font, fill=tuple(b.color))

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    return {"path": out_path, "overflow": overflow}


def render_all(layouts: list[SlideLayout], out_dir: str, font_scale: float = 1.0,
               canvas_w_in: float = SLIDE_W, canvas_h_in: float = SLIDE_H) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cw = int(round(canvas_w_in * PX_PER_IN)); ch = int(round(canvas_h_in * PX_PER_IN))
    results = []
    all_overflow = []
    for i, lay in enumerate(layouts, 1):
        path = out / f"slide_{i:02d}.png"
        r = render_slide_png(lay, str(path), font_scale, canvas_w=cw, canvas_h=ch)
        for o in r["overflow"]:
            o["slide"] = i
        all_overflow.extend(r["overflow"])
        results.append(r["path"])
    # contact sheet
    _contact_sheet(results, str(out / "contact_sheet.png"))
    return {"slides": results, "contact_sheet": str(out / "contact_sheet.png"),
            "overflow": all_overflow}


def _contact_sheet(paths: list[str], out_path: str, cols: int = 3) -> None:
    if not paths:
        return
    thumbs = []
    for p in paths:
        im = Image.open(p).convert("RGB")
        im.thumbnail((420, 236))
        thumbs.append(im)
    tw, th = 420, 236
    rows = (len(thumbs) + cols - 1) // cols
    pad = 10
    sheet = Image.new("RGB", (cols * tw + (cols + 1) * pad, rows * th + (rows + 1) * pad),
                      (235, 237, 240))
    for i, im in enumerate(thumbs):
        r, c = divmod(i, cols)
        x = pad + c * (tw + pad)
        y = pad + r * (th + pad)
        sheet.paste(im, (x, y))
    sheet.save(out_path)


if __name__ == "__main__":
    import sys, json
    from paper_extract import extract
    from outline_plan import plan_deck
    from layout import build_layouts
    src = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else "preview"
    m = extract(src)
    d = plan_deck(m, {"max_slides": 10})
    lays = build_layouts(d)
    print(json.dumps(render_all(lays, out), ensure_ascii=False, indent=2)[:1200])
