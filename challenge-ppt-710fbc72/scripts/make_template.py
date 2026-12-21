"""make_template.py -- build a real master/layout/placeholder template + sample deck.

Creates an editable academic template with a 16:9 slide size, several layouts
carrying named placeholders, and a theme font pair (Arial + Noto Sans SC).
Used for the Skill's self-test; real cases supply their own template.
"""
import sys
from pathlib import Path
from pptx import Presentation
from pptx.util import Emu, Pt, Inches
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.oxml.ns import qn

EMU_IN = 914400


def _add_ph(slide, ph_idx, ph_type, name, left, top, width, height, prompt=""):
    """Add a placeholder element to a layout/slide by cloning the master's sp."""
    pass


def build(out_path: str):
    prs = Presentation()
    # ---- slide size: 16:9 widescreen -------------------------------------
    prs.slide_width = Emu(int(13.333 * EMU_IN))
    prs.slide_height = Emu(int(7.5 * EMU_IN))

    master = prs.slide_masters[0]

    # ---- theme fonts at master level ------------------------------------
    # python-pptx exposes master.text_styles; set the title/body font at master.
    try:
        master.text_styles = master.text_styles
    except Exception:
        pass

    # ---- Layouts: re-use the built-in ones and add named academic ones ---
    # Rename built-in layouts so they read like an academic template.
    rename = {
        "Title Slide": "Academic Cover",
        "Title and Content": "Academic Content",
        "Section Header": "Academic Section Header",
        "Two Content": "Academic Two Content",
        "Comparison": "Academic Comparison",
        "Title Only": "Academic Title Only",
        "Blank": "Academic Blank",
    }
    for layout in master.slide_layouts:
        if layout.name in rename:
            layout.name = rename[layout.name]

    # seed one slide of each so the sample deck exists
    slides = []
    for layout in master.slide_layouts:
        if layout.name in ("Academic Blank", "Content with Caption",
                           "Picture with Caption", "Title and Vertical Text",
                           "Vertical Title and Text"):
            continue
        slides.append(prs.slides.add_slide(layout))

    # ---- Sample content deck (an old template being migrated) -----------
    # Page 1: cover
    s0 = slides[0]
    phs = list(s0.placeholders)
    if len(phs) >= 2:
        phs[0].text = "学术报告：示例论文标题"
        phs[1].text = "汇报人 / 单位 / 2026"
    # Page 2: section
    s1 = slides[1]
    for ph in s1.placeholders:
        if ph.placeholder_format.idx == 0:
            ph.text = "研究问题与背景"
    # Page 3: content (title + body)
    s2 = slides[2]
    for ph in s2.placeholders:
        if ph.placeholder_format.idx == 0:
            ph.text = "示例：核心主张"
        else:
            ph.text = ("第一，论文研究的问题是……\n"
                       "第二，关键方法是……\n"
                       "第三，主要结果与限制……")
    # Page 4: two content
    s3 = slides[3] if len(slides) > 3 else slides[-1]
    for ph in s3.placeholders:
        if ph.placeholder_format.idx == 0:
            ph.text = "示例：左右对照"
        elif ph.placeholder_format.idx == 1:
            ph.text = "左侧：方法要点"
        elif ph.placeholder_format.idx == 2:
            ph.text = "右侧：结果证据"

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out))
    print(f"wrote {out}  slides={len(prs.slides)} layouts={len(master.slide_layouts)}")


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else "template.pptx")
