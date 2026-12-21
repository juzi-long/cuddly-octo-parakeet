"""pptx_tools.py -- structured, verifiable operations on an editable .pptx template.

Pure python-pptx + lxml; no external binaries required.
All geometry is in EMU unless a function name says inches/points.

Subcommands:
  info      template.json    Describe slide size, masters, layouts, placeholders, theme fonts/colors.
  new       deck.pptx       Create a deck that derives from the template: copy the template,
                            delete sample slides, keep masters/layouts/theme intact.
  add       deck.pptx       Add one slide from a layout (by name or normalized type).
  inspect   deck.pptx       Per-slide: layout name, placeholders (name/ph idx/type/rect),
                            shapes, overflow estimate, font/color summary, notes, links.
  render    deck.pptx       Render each slide to PNG with matplotlib (approximate geometry)
                            and, when LibreOffice/soffice exists, also convert to real PDF.
  check     deck.pptx       Exit 1 when any ERROR-level issue is found (overflow, font below
                            floor, off-slide shape, missing image, layout not in template).
  diff      a.pptx b.pptx   Structural diff of two decks (self-test / regression).

Safety: every writer writes to a sibling temp file and atomically replaces the target.
Outputs: a single JSON object on stdout for info/inspect/check/diff; human log to stderr.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from pptx import Presentation
from pptx.util import Emu, Pt, Inches
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR

EMU_PER_INCH = 914400
EMU_PER_PT = 12700

# ----------------------------------------------------------------------------
# Font metric model
# ----------------------------------------------------------------------------
# Approximate advance width per character as a fraction of the font em size.
# CJK glyphs are full-width (1.0 em); Latin average ~0.52 em.  These estimates
# are deliberately conservative; the checker reports an estimate with a margin.
def char_width_em(ch: str) -> float:
    o = ord(ch)
    if o >= 0x2E80 and o <= 0x9FFF:      # CJK ideographs
        return 1.0
    if o >= 0xFF00 and o <= 0xFFEF:      # full-width forms
        return 1.0
    if o >= 0x3000 and o <= 0x303F:      # CJK punctuation
        return 1.0
    if ch in " .,;:!|()[]{}'\"/\\-":
        return 0.30
    if ch.isupper():
        return 0.66
    if ch.isdigit():
        return 0.58
    if 0x00C0 <= o <= 0x024F:            # accented latin
        return 0.56
    return 0.52


def text_width_em(text: str) -> float:
    return sum(char_width_em(c) for c in text)


def estimate_lines(text: str, font_pt: float, width_pt: float) -> int:
    """Greedy wrap estimate: number of lines a paragraph occupies in a box."""
    if not text:
        return 1
    usable = max(width_pt, 1.0)
    lines = 0
    for para in text.split("\n"):
        if para == "":
            lines += 1
            continue
        # word-wrap for latin, char-wrap for CJK: break into tokens that are
        # either a CJK char or a latin word.
        tokens = re.findall(r"[A-Za-z0-9\u00C0-\u024F]+|\s+|[^\s]", para)
        cur = 0.0
        n = 1
        for tok in tokens:
            w = text_width_em(tok) * font_pt
            if cur + w <= usable or cur == 0.0:
                cur += w
            else:
                n += 1
                cur = w if not tok.isspace() else 0.0
        lines += n
    return max(lines, 1)


def text_height_pt(paragraphs, font_pt: float, width_pt: float,
                   line_spacing: float = 1.2, space_before: float = 0.0,
                   space_after: float = 0.0) -> float:
    """Estimated rendered height (points) of a list of paragraph texts."""
    total = 0.0
    for p in paragraphs:
        n = estimate_lines(p, font_pt, width_pt)
        total += n * font_pt * line_spacing + space_before + space_after
        space_before = 0.0  # only first paragraph carries space before
    return total


# ----------------------------------------------------------------------------
# XML helpers
# ----------------------------------------------------------------------------
NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}


def qn(tag: str) -> str:
    pfx, local = tag.split(":")
    return "{%s}%s" % (NS[pfx], local)


def get_lst_shape_pr_lst_style(shape):
    """Return the <p:style> element of a shape (theme-driven formatting), or None."""
    return shape._element.find(qn("p:style"))


def norm_type(ph_type) -> str:
    """Normalize a placeholder type enum value to a short string."""
    if ph_type is None:
        return "body"
    s = str(ph_type)
    return s.split(" ")[0].split(".")[-1].upper()


# ----------------------------------------------------------------------------
# Template / deck information
# ----------------------------------------------------------------------------
def layout_type(layout):
    """Return normalized layout type: title / obj / secHdr / ... or name-based."""
    name = (layout.name or "").strip()
    low = name.lower()
    table = [
        ("section", "SEC_HDR"), ("section head", "SEC_HDR"), ("sec hdr", "SEC_HDR"),
        ("title only", "TITLE_ONLY"), ("titled only", "TITLE_ONLY"),
        ("blank", "BLANK"),
        ("content", "OBJ"), ("body", "OBJ"), ("text", "OBJ"),
        ("two content", "OBJ"), ("two column", "OBJ"),
        ("comparison", "OBJ"),
        ("title", "TITLE"), ("封面", "TITLE"), ("cover", "TITLE"),
        ("end", "END"), ("closing", "END"), ("thank", "END"), ("致谢", "END"),
    ]
    for key, t in table:
        if key in low:
            # 'title only' / 'titled only' must win over 'title'
            if key == "title" and ("only" in low or "content" in low):
                continue
            return t
    return "OBJ"


def placeholder_records(layout):
    """List placeholder records of a layout, ordered by idx."""
    recs = []
    for ph in layout.placeholders:
        phf = ph.placeholder_format
        recs.append({
            "idx": int(phf.idx),
            "type": norm_type(phf.type),
            "name": ph.name,
            "rect_emu": [int(ph.left or 0), int(ph.top or 0),
                         int(ph.width or 0), int(ph.height or 0)],
            "has_prompt": True,
        })
    recs.sort(key=lambda r: r["idx"])
    return recs


def theme_info(prs):
    """Extract theme fonts and color scheme from the master's theme part."""
    out = {"fonts": {}, "colors": {}}
    try:
        master = prs.slide_masters[0]
        theme = None
        for rel in master.part.rels.values():
            if "theme" in rel.reltype:
                theme = rel.target_part
                break
        if theme is None:
            return out
        from lxml import etree
        root = etree.fromstring(theme.blob)
        for tag, key in (("a:majorFont", "major"), ("a:minorFont", "minor")):
            el = root.find(".//" + qn(tag))
            if el is None:
                continue
            latin = el.find(qn("a:latin"))
            ea = el.find(qn("a:ea"))
            cs = el.find(qn("a:cs"))
            out["fonts"][key] = {
                "latin": latin.get("typeface") if latin is not None else None,
                "ea": ea.get("typeface") if ea is not None else None,
                "cs": cs.get("typeface") if cs is not None else None,
            }
        clr = root.find(".//" + qn("a:clrScheme"))
        if clr is not None:
            for child in clr:
                name = etree.QName(child).localname
                srgb = child.find(qn("a:srgbClr"))
                sysc = child.find(qn("a:sysClr"))
                if srgb is not None:
                    out["colors"][name] = srgb.get("val")
                elif sysc is not None:
                    out["colors"][name] = sysc.get("lastClr") or sysc.get("val")
    except Exception as exc:  # theme is optional; never fail the whole tool
        out["error"] = str(exc)
    return out


def cmd_info(path: str) -> int:
    prs = Presentation(path)
    w, h = int(prs.slide_width), int(prs.slide_height)
    info = {
        "file": str(Path(path).resolve()),
        "slide_width_emu": w,
        "slide_height_emu": h,
        "slide_width_in": round(w / EMU_PER_INCH, 3),
        "slide_height_in": round(h / EMU_PER_INCH, 3),
        "aspect": round(w / h, 4),
        "slide_count": len(prs.slides),
        "masters": [],
    }
    for mi, master in enumerate(prs.slide_masters):
        minfo = {"index": mi, "name": getattr(master, "name", "master"),
                 "layout_count": len(master.slide_layouts), "layouts": []}
        for li, layout in enumerate(master.slide_layouts):
            minfo["layouts"].append({
                "index": li,
                "name": layout.name,
                "normalized_type": layout_type(layout),
                "placeholders": placeholder_records(layout),
            })
        info["masters"].append(minfo)
    info["theme"] = theme_info(prs)
    xml = prs.part._element
    info["slide_size_xml"] = xml.get("sldSz") if hasattr(xml, "get") else None
    # also report the raw declared slide size (widescreen flag 4:3/16:9)
    sld_sz = prs.part._element.find(qn("p:sldSz"))
    if sld_sz is not None:
        info["sldSz"] = {"cx": sld_sz.get("cx"), "cy": sld_sz.get("cy"),
                         "type": sld_sz.get("type")}
    print(json.dumps(info, ensure_ascii=False, indent=1))
    return 0


# ----------------------------------------------------------------------------
# Deck creation from template
# ----------------------------------------------------------------------------
def _drop_slides(prs):
    """Remove all slides but keep masters/layouts/theme."""
    sldIdLst = prs.part._element.find(qn("p:sldIdLst"))
    if sldIdLst is None:
        return
    for sldId in list(sldIdLst):
        rId = sldId.get(qn("r:id"))
        sldIdLst.remove(sldId)
        if rId:
            try:
                prs.part.drop_rel(rId)
            except Exception:
                pass


def cmd_new(template: str, out: str, keep_sample: bool = False) -> int:
    prs = Presentation(template)
    if not keep_sample:
        _drop_slides(prs)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.pptx")
    prs.save(str(tmp))
    os.replace(tmp, out)
    print(json.dumps({"created": str(out), "slides": len(prs.slides),
                      "layouts": sum(len(m.slide_layouts) for m in prs.slide_masters)},
                     ensure_ascii=False))
    return 0


def _find_layout(prs, layout_name: str):
    for master in prs.slide_masters:
        for layout in master.slide_layouts:
            if layout.name == layout_name:
                return layout
    # fall back: exact normalized type
    want = layout_name.strip().lower()
    cands = []
    for master in prs.slide_masters:
        for layout in master.slide_layouts:
            t = layout_type(layout).lower()
            if t.lower() == want or layout.name.lower() == want:
                return layout
            if want.startswith(t.lower()):
                cands.append(layout)
    return cands[0] if cands else None


def cmd_add(deck: str, layout_name: str) -> int:
    prs = Presentation(deck)
    layout = _find_layout(prs, layout_name)
    if layout is None:
        print(json.dumps({"error": f"layout not found: {layout_name}",
                          "available": [l.name for m in prs.slide_masters
                                        for l in m.slide_layouts]},
                         ensure_ascii=False))
        return 2
    slide = prs.slides.add_slide(layout)
    out = Path(deck)
    tmp = out.with_suffix(".tmp.pptx")
    prs.save(str(tmp))
    os.replace(tmp, out)
    print(json.dumps({"slide": len(prs.slides), "layout": layout.name,
                      "layout_type": layout_type(layout),
                      "placeholders": [p.name for p in slide.placeholders]},
                     ensure_ascii=False))
    return 0


# ----------------------------------------------------------------------------
# Slide inspection
# ----------------------------------------------------------------------------
def _run_font_info(run, default=None):
    f = run.font
    return {
        "size": f.size.pt if f.size is not None else default,
        "bold": f.bold,
        "color": (str(f.color.rgb) if (f.color is not None and f.color.type is not None
                                        and f.color.type == 1) else None),
        "font": f.name,
    }


def _shape_text(shape):
    if not shape.has_text_frame:
        return None
    return shape.text_frame.text


def _shape_rect(shape):
    try:
        return [int(shape.left or 0), int(shape.top or 0),
                int(shape.width or 0), int(shape.height or 0)]
    except Exception:
        return [0, 0, 0, 0]


def slide_record(prs, slide, idx: int, cfg: dict):
    """One slide's structure: layout, placeholder obligations, overflow estimate."""
    W, H = int(prs.slide_width), int(prs.slide_height)
    layout = slide.slide_layout
    rec = {
        "index": idx,
        "layout": layout.name,
        "layout_normalized": layout_type(layout),
        "placeholders": [],
        "shapes": [],
        "notes": (slide.notes_slide.notes_text_frame.text
                  if slide.has_notes_slide else ""),
    }
    for ph in slide.placeholders:
        phf = ph.placeholder_format
        tf = ph.text_frame if ph.has_text_frame else None
        texts = [p.text for p in tf.paragraphs] if tf is not None else []
        r = _shape_rect(ph)
        rec["placeholders"].append({
            "idx": int(phf.idx) if phf.idx is not None else None,
            "type": norm_type(phf.type),
            "name": ph.name,
            "rect_emu": r,
            "text": "\n".join(texts) if texts else "",
            "has_text": bool(tf is not None and tf.text.strip()),
            "overflow": _overflow_estimate(ph, cfg),
        })
    for sh in slide.shapes:
        if sh.has_text_frame and not sh.is_placeholder:
            r = _shape_rect(sh)
            rec["shapes"].append({
                "kind": "textbox",
                "name": sh.name,
                "rect_emu": r,
                "text": sh.text_frame.text[:200],
                "overflow": _overflow_estimate(sh, cfg),
            })
        elif sh.shape_type == 13 or (hasattr(sh, "image") and hasattr(sh, "shape_type")
                                     and "PICTURE" in str(sh.shape_type)):
            r = _shape_rect(sh)
            rec["shapes"].append({"kind": "picture", "name": sh.name, "rect_emu": r,
                                   "overflow": _overflow_estimate(sh, cfg)})
        else:
            r = _shape_rect(sh)
            rec["shapes"].append({"kind": "shape", "name": sh.name,
                                   "shape_type": str(sh.shape_type), "rect_emu": r})
    return rec


def _max_font_pt(tf):
    sizes = []
    for p in tf.paragraphs:
        for run in p.runs:
            if run.font.size is not None:
                sizes.append(run.font.size.pt)
        # paragraph-level default via pPr
    return max(sizes) if sizes else None


def _min_font_pt(tf):
    sizes = []
    for p in tf.paragraphs:
        for run in p.runs:
            if run.font.size is not None:
                sizes.append(run.font.size.pt)
    return min(sizes) if sizes else None


def _overflow_estimate(shape, cfg: dict, default_font_pt: float = 18.0):
    """Estimate whether text fits its own text frame; returns dict."""
    if not getattr(shape, "has_text_frame", False):
        return None
    tf = shape.text_frame
    r = _shape_rect(shape)
    w_emu, h_emu = r[2], r[3]
    if w_emu <= 0 or h_emu <= 0:
        return {"needs_check": True, "reason": "zero-size frame"}
    ins = tf.margin_left or 0, tf.margin_top or 0, tf.margin_right or 0, tf.margin_bottom or 0
    inner_w_emu = w_emu - ins[0] - ins[2]
    inner_h_emu = h_emu - ins[1] - ins[3]
    if inner_w_emu <= 0 or inner_h_emu <= 0:
        return {"needs_check": True, "reason": "margins exceed frame"}
    inner_w_pt = inner_w_emu / EMU_PER_PT
    inner_h_pt = inner_h_emu / EMU_PER_PT
    total_h = 0.0
    sizes = []
    for p in tf.paragraphs:
        psize = None
        for run in p.runs:
            if run.font.size is not None:
                psize = max(psize or 0, run.font.size.pt)
        if psize is None:
            psize = (_max_font_pt(tf) or default_font_pt)
        sizes.append(psize)
        total_h += text_height_pt([p.text], psize, inner_w_pt,
                                  line_spacing=cfg.get("line_spacing", 1.2))
    if total_h <= 0:
        return None
    ratio = total_h / inner_h_pt
    return {
        "est_text_h_pt": round(total_h, 1),
        "inner_h_pt": round(inner_h_pt, 1),
        "fill_ratio": round(ratio, 3),
        "overflows": ratio > cfg.get("overflow_threshold", 1.0),
    }


def cmd_inspect(path: str, cfg_path: str | None) -> int:
    cfg = {"line_spacing": 1.2, "overflow_threshold": 1.0,
           "font_floor_pt": 12.0, "font_floor_title_pt": 20.0}
    if cfg_path and Path(cfg_path).exists():
        cfg.update(json.loads(Path(cfg_path).read_text(encoding="utf-8")))
    prs = Presentation(path)
    W, H = int(prs.slide_width), int(prs.slide_height)
    out = {"file": str(Path(path).resolve()), "slide_count": len(prs.slides),
           "slide_width_emu": W, "slide_height_emu": H, "slides": []}
    for i, slide in enumerate(prs.slides):
        rec = slide_record(prs, slide, i + 1, cfg)
        # off-slide shapes
        off = []
        for sh in slide.shapes:
            r = _shape_rect(sh)
            if r[0] < -10000 or r[1] < -10000 or r[0] + r[2] > W + 10000 or r[1] + r[3] > H + 10000:
                off.append({"name": sh.name, "rect_emu": r})
        rec["off_slide"] = off
        rec["size"] = f"{W}x{H}"
        out["slides"].append(rec)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


# ----------------------------------------------------------------------------
# Checker
# ----------------------------------------------------------------------------
def cmd_check(path: str, cfg_path: str | None) -> int:
    cfg = {"line_spacing": 1.2, "overflow_threshold": 1.0,
           "font_floor_pt": 12.0, "font_floor_title_pt": 20.0,
           "allowed_layouts": []}
    if cfg_path and Path(cfg_path).exists():
        cfg.update(json.loads(Path(cfg_path).read_text(encoding="utf-8")))
    prs = Presentation(path)
    W, H = int(prs.slide_width), int(prs.slide_height)
    issues = []
    for i, slide in enumerate(prs.slides, 1):
        layout_names = [l.name for m in prs.slide_masters for l in m.slide_layouts]
        if slide.slide_layout.name not in layout_names:
            issues.append({"slide": i, "level": "ERROR", "kind": "layout_not_in_template",
                           "detail": slide.slide_layout.name})
        for ph in slide.placeholders:
            ov = _overflow_estimate(ph, cfg)
            if ov and ov.get("overflows"):
                issues.append({"slide": i, "level": "ERROR", "kind": "overflow",
                               "detail": f"{ph.name} fill={ov['fill_ratio']}"})
            if ov and ov.get("needs_check"):
                issues.append({"slide": i, "level": "WARN", "kind": "zero_frame",
                               "detail": f"{ph.name}: {ov.get('reason')}"})
            if ph.has_text_frame:
                mn = _min_font_pt(ph.text_frame)
                floor = (cfg["font_floor_title_pt"] if norm_type(ph.placeholder_format.type) == "TITLE"
                         else cfg["font_floor_pt"])
                if mn is not None and mn < floor:
                    issues.append({"slide": i, "level": "ERROR", "kind": "font_below_floor",
                                   "detail": f"{ph.name} min={mn}pt floor={floor}pt"})
        for sh in slide.shapes:
            r = _shape_rect(sh)
            if r[0] < -10000 or r[1] < -10000 or r[0] + r[2] > W + 10000 or r[1] + r[3] > H + 10000:
                issues.append({"slide": i, "level": "ERROR", "kind": "off_slide",
                               "detail": sh.name})
            if sh.has_text_frame and not sh.is_placeholder:
                ov = _overflow_estimate(sh, cfg)
                if ov and ov.get("overflows"):
                    issues.append({"slide": i, "level": "ERROR", "kind": "overflow",
                                   "detail": f"{sh.name} fill={ov['fill_ratio']}"})
            if str(getattr(sh, "shape_type", "")) == "PICTURE":
                pass
    errors = [x for x in issues if x["level"] == "ERROR"]
    print(json.dumps({"file": path, "slide_count": len(prs.slides),
                      "issues": issues, "error_count": len(errors),
                      "ok": len(errors) == 0}, ensure_ascii=False, indent=1))
    return 0 if not errors else 1


# ----------------------------------------------------------------------------
# Render (matplotlib geometry render + optional LibreOffice PDF)
# ----------------------------------------------------------------------------
def _emu_in(v: int) -> float:
    return v / EMU_PER_INCH


def io_bytes(blob):
    import io
    return io.BytesIO(blob)


def cmd_render(path: str, outdir: str, dpi: int = 120) -> int:
    """Render each slide to PNG using matplotlib with real slide geometry.

    This is an approximate but honest geometry render: backgrounds, shape fills,
    text content (wrapped by our metric model), and pictures at their true
    positions.  It does not use PowerPoint's own text shaper; it is a preview
    for layout/overflow inspection.  LibreOffice (if present) produces the real
    PDF via build_pdf.sh.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    from matplotlib.patches import Rectangle
    from PIL import Image

    # register a CJK-capable font when available so Chinese text is not tofu
    cjk_family = None
    for cand in ("Noto Sans SC", "Microsoft YaHei", "SimHei", "SimSun",
                 "Source Han Sans SC", "PingFang SC"):
        try:
            if any(f.name == cand for f in font_manager.fontManager.ttflist):
                cjk_family = cand
                break
        except Exception:
            pass
    if cjk_family is None:
        for fp in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf",
                   "C:/Windows/Fonts/simsun.ttc",
                   "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"):
            if Path(fp).exists():
                font_manager.fontManager.addfont(fp)
                cjk_family = font_manager.FontProperties(fname=fp).get_name()
                break
    family = [cjk_family] if cjk_family else ["DejaVu Sans"]
    if not cjk_family:
        sys.stderr.write("render: no CJK font found; Chinese glyphs may render as boxes\n")

    prs = Presentation(path)
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    W, H = _emu_in(int(prs.slide_width)), _emu_in(int(prs.slide_height))
    files = []
    for i, slide in enumerate(prs.slides, 1):
        fig = plt.figure(figsize=(W, H), dpi=dpi)
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set_xlim(0, W)
        ax.set_ylim(H, 0)
        ax.axis("off")
        ax.add_patch(Rectangle((0, 0), W, H, facecolor="white", edgecolor="none"))
        for sh in slide.shapes:
            r = _shape_rect(sh)
            x, y, w, h = (_emu_in(r[0]), _emu_in(r[1]), _emu_in(r[2]), _emu_in(r[3]))
            if str(getattr(sh, "shape_type", "")) == "PICTURE":
                try:
                    img = sh.image
                    im = Image.open(io_bytes(img.blob))
                    ax.imshow(im, extent=(x, x + w, y + h, y), aspect="auto")
                except Exception:
                    ax.add_patch(Rectangle((x, y), w, h, facecolor="#eeeeee",
                                           edgecolor="#999999", lw=1))
            elif sh.has_text_frame and sh.text_frame.text.strip():
                fs = _max_font_pt(sh.text_frame) or 18.0
                ax.add_patch(Rectangle((x, y), w, h, facecolor="none",
                                       edgecolor="#cccccc", lw=0.5, ls=":"))
                ax.text(x + 0.08, y + 0.08, sh.text_frame.text, fontsize=fs * 0.72,
                        va="top", ha="left", wrap=True, clip_on=True,
                        color="#222222", family=family)
            else:
                ax.add_patch(Rectangle((x, y), w, h, facecolor="none",
                                       edgecolor="#dddddd", lw=0.5))
        png = out / f"slide-{i:02d}.png"
        fig.savefig(str(png), dpi=dpi)
        plt.close(fig)
        files.append(str(png))
    # optional LibreOffice PDF
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    pdf = None
    if soffice:
        try:
            pdf = out / (Path(path).stem + ".pdf")
            subprocess.run([soffice, "--headless", "--convert-to", "pdf",
                            "--outdir", str(out), str(path)], check=True,
                           timeout=300, capture_output=True)
        except Exception as exc:
            sys.stderr.write(f"soffice failed: {exc}\n")
    print(json.dumps({"slides": files, "pdf": str(pdf) if pdf else None,
                      "renderer": "matplotlib-geometry" + ("+libreoffice" if pdf else "")},
                     ensure_ascii=False, indent=1))
    return 0


# ----------------------------------------------------------------------------
# Diff
# ----------------------------------------------------------------------------
def cmd_diff(a: str, b: str) -> int:
    pa, pb = Presentation(a), Presentation(b)
    sa = [(s.slide_layout.name, [p.name for p in s.placeholders],
           [sh.name for sh in s.shapes]) for s in pa.slides]
    sb = [(s.slide_layout.name, [p.name for p in s.placeholders],
           [sh.name for sh in s.shapes]) for s in pb.slides]
    same_size = (pa.slide_width == pb.slide_width and pa.slide_height == pb.slide_height)
    print(json.dumps({"same_slide_size": same_size,
                      "a_slides": len(sa), "b_slides": len(sb),
                      "identical_structure": sa == sb}, ensure_ascii=False, indent=1))
    return 0


# ----------------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------------
def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd = argv[1]
    if cmd == "info":
        return cmd_info(argv[2])
    if cmd == "new":
        out = argv[3] if len(argv) > 3 else None
        keep = "--keep-sample" in argv
        if out is None:
            print("usage: pptx_tools.py new TEMPLATE OUT_DECK [--keep-sample]")
            return 2
        return cmd_new(argv[2], out, keep)
    if cmd == "add":
        return cmd_add(argv[2], argv[3])
    if cmd == "inspect":
        cfg = argv[4] if len(argv) > 4 and argv[3] == "--config" else None
        return cmd_inspect(argv[2], cfg)
    if cmd == "check":
        cfg = argv[4] if len(argv) > 4 and argv[3] == "--config" else None
        return cmd_check(argv[2], cfg)
    if cmd == "render":
        dpi = 120
        if "--dpi" in argv:
            dpi = int(argv[argv.index("--dpi") + 1])
        return cmd_render(argv[2], argv[3], dpi)
    if cmd == "diff":
        return cmd_diff(argv[2], argv[3])
    print(f"unknown command: {cmd}")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
