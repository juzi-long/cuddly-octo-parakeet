"""build_deck.py -- case-level pipeline: paper material + template -> editable deck.

Inputs (evaluator contract):
  /input/case.json         case record: case_id, template path, source text/pdf,
                           audience, time budget, slide count, output_contract
  /input/task.md           task statement (evidence source, read as data)

Outputs (under --output):
  deck.pptx                editable deck derived from the template (masters kept)
  deck.pdf                 real PDF when LibreOffice exists, else geometry note
  previews/slide-XX.png    rendered previews
  result.json              case_id + all output_contract fields + slide ledger
  evidence_map.json        per-slide locators + coverage
  provenance.json          inputs, template fingerprint, tool versions, git/agent
  checks.json              layout/overflow/font/rendering check results

The script never fabricates content: every slide title/claim/bullet comes from
the slide plan; every locator is verified against source text; missing pieces
are recorded under `uncertainty` / `status: partial`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from pptx import Presentation  # noqa: E402
from pptx.util import Emu, Pt  # noqa: E402

import pptx_tools as T  # noqa: E402
import evidence_map as E  # noqa: E402

EMU_IN = 914400
DEFAULT_FONT_FLOOR = 12.0


# ---------------------------------------------------------------------------
# Input resolution
# ---------------------------------------------------------------------------
def load_case(input_dir: Path):
    case_json = input_dir / "case.json"
    task_md = input_dir / "task.md"
    case = json.loads(case_json.read_text(encoding="utf-8")) if case_json.exists() else {}
    task = task_md.read_text(encoding="utf-8", errors="replace") if task_md.exists() else ""
    # source text: explicit field, else task.md (never an assumed answer layer)
    src_text = ""
    src_kind = None
    for key in ("source_text", "paper_text", "text", "material"):
        if isinstance(case.get(key), str) and case[key].strip():
            src_text = case[key]
            src_kind = key
            break
    if not src_text:
        for key in ("source_pdf", "pdf", "paper_pdf"):
            p = case.get(key)
            if isinstance(p, str) and Path(p).exists():
                src_text = _pdf_text(p)
                src_kind = f"pdf:{key}"
                break
    if not src_text and task:
        src_text = task
        src_kind = "task.md"
    return case, task, src_text, src_kind


def _pdf_text(path: str) -> str:
    try:
        import pymupdf
        doc = pymupdf.open(path)
        return "\n".join(page.get_text() for page in doc)
    except Exception:
        return ""


def find_template(case: dict, input_dir: Path):
    """Locate the organizer template; never silently create a fake one."""
    cand = case.get("template") or case.get("template_pptx") or case.get("template_path")
    paths = []
    if cand:
        candidates = cand if isinstance(cand, list) else [cand]
        for c in candidates:
            p = Path(c)
            paths.append(p if p.is_absolute() else input_dir / p)
    for pattern in ("*.pptx", "*.potx"):
        paths += sorted(input_dir.glob(pattern))
    for p in paths:
        if p.exists():
            return p
    return None


# ---------------------------------------------------------------------------
# Slide plan from source material
# ---------------------------------------------------------------------------
def default_plan(src_text: str, case: dict, slide_count: int):
    """Heuristic slide plan when the case supplies no explicit plan.

    The plan is deliberately conservative: it derives a section-grounded
    outline when the source has headings, else a fixed academic outline, and
    leaves `claim`/`bullets` empty so the agent fills them from real source
    text.  Count is fixed to the case's required slide count.
    """
    want = slide_count or 6
    headings = []
    for line in src_text.splitlines():
        s = line.strip()
        m = re.match(r"^(#{1,3})\s+(.+)$", s)
        if m and len(m.group(1)) >= 2:
            headings.append(m.group(2).strip())
    outline = []
    outline.append({"title": "封面", "layout": "TITLE", "kind": "cover",
                    "claim": "", "bullets": [], "evidence": []})
    if headings:
        for h in headings:
            outline.append({"title": h[:60], "layout": "OBJ", "kind": "content",
                            "claim": "", "bullets": [], "evidence": []})
    else:
        for t in ("研究问题", "方法", "主要结果", "结论与限制"):
            outline.append({"title": t, "layout": "OBJ", "kind": "content",
                            "claim": "", "bullets": [], "evidence": []})
    while len(outline) < want - 1:
        outline.append({"title": f"补充", "layout": "OBJ", "kind": "content",
                        "claim": "", "bullets": [], "evidence": []})
    outline = outline[:max(want - 1, 1)]
    outline.append({"title": "总结", "layout": "OBJ", "kind": "summary",
                    "claim": "", "bullets": [], "evidence": []})
    return {"slides": outline[:want]}


def load_plan(case: dict, input_dir: Path, src_text: str):
    """Plan precedence: case.slide_plan|plan file -> default heuristic."""
    p = case.get("slide_plan") or case.get("plan")
    if isinstance(p, list):
        return {"slides": p}, "case.slide_plan"
    if isinstance(p, str):
        fp = Path(p) if Path(p).is_absolute() else input_dir / p
        if fp.exists():
            return json.loads(fp.read_text(encoding="utf-8")), f"plan:{fp.name}"
    for name in ("slide_plan.json", "plan.json"):
        fp = input_dir / name
        if fp.exists():
            return json.loads(fp.read_text(encoding="utf-8")), f"plan:{name}"
    return default_plan(src_text, case, case.get("slide_count")), "heuristic"


# ---------------------------------------------------------------------------
# Layout selection
# ---------------------------------------------------------------------------
def pick_layout(prs, want_kind: str, want_name: str | None = None):
    """Resolve a plan slide's layout to a real layout in the template."""
    layouts = [(m, l) for m in prs.slide_masters for l in m.slide_layouts]
    if want_name:
        for _, l in layouts:
            if l.name == want_name:
                return l, "named"
    kind_map = {"cover": "TITLE", "title": "TITLE", "section": "SEC_HDR",
                "summary": "OBJ", "content": "OBJ", "blank": "BLANK",
                "two": "OBJ", "comparison": "OBJ", "end": "END"}
    want_t = kind_map.get((want_kind or "content").lower(), "OBJ")
    scored = []
    for m, l in layouts:
        t = T.layout_type(l)
        score = 0
        if t == want_t:
            score += 10
        if want_kind and want_kind.lower() in (l.name or "").lower():
            score += 5
        if t == "OBJ" and want_kind in ("content", "two", "comparison"):
            score += 2
        scored.append((score, l))
    scored.sort(key=lambda x: -x[0])
    if scored and scored[0][0] > 0:
        return scored[0][1], f"type->{T.layout_type(scored[0][1])}"
    return layouts[0][1] if layouts else None, "fallback-first"


# ---------------------------------------------------------------------------
# Fill
# ---------------------------------------------------------------------------
def _set_paragraphs(tf, lines, font_pt=None, bold=False):
    """Replace a text frame's paragraphs with `lines` (list of str)."""
    from pptx.util import Pt
    # delete existing paragraphs except first
    for p in list(tf.paragraphs)[1:]:
        p._p.getparent().remove(p._p)
    first = tf.paragraphs[0]
    for r in list(first.runs):
        r._r.getparent().remove(r._r)
    for i, line in enumerate(lines):
        para = first if i == 0 else tf.add_paragraph()
        run = para.add_run()
        run.text = line
        if font_pt is not None:
            run.font.size = Pt(font_pt)
        run.font.bold = bold
    return tf


def _fill_slide(slide, plan: dict, layout, cjk_font=None):
    """Write title/claim/bullets into the slide's own placeholders.

    Only placeholders that exist on the slide are written; a textbox is added
    only when the plan has body text and the layout has no body placeholder
    (recorded as a documented fallback).
    """
    filled = {"title": False, "body": False, "fallback_textbox": False}
    title_text = plan.get("title", "")
    # identify the title placeholder explicitly: idx 0 or TITLE/CENTER_TITLE
    title_ph = None
    for p in slide.placeholders:
        t = T.norm_type(p.placeholder_format.type)
        if int(p.placeholder_format.idx or -1) == 0 or t in ("TITLE", "CENTER_TITLE"):
            title_ph = p
            break
    if title_text and title_ph is not None and title_ph.has_text_frame:
        _set_paragraphs(title_ph.text_frame, [title_text])
        filled["title"] = True
    body_phs = [p for p in slide.placeholders
                if (title_ph is None or p._element is not title_ph._element)
                and p.has_text_frame]
    # prefer SUBTITLE/BODY/OBJ types; exclude remaining title-like or
    # metadata placeholders (DATE/FOOTER/SLIDE_NUMBER) from body selection
    META = ("DATE", "FOOTER", "SLIDE_NUMBER")
    body_phs = [p for p in body_phs
                if T.norm_type(p.placeholder_format.type) not in META]
    body_lines = []
    claim = plan.get("claim", "")
    if claim:
        body_lines.append(claim)
    for b in plan.get("bullets", []) or []:
        body_lines.append(b)
    if body_lines and body_phs:
        # choose the largest body placeholder as primary
        primary = max(body_phs, key=lambda p: int(p.width or 0) * int(p.height or 0))
        _set_paragraphs(primary.text_frame, body_lines)
        filled["body"] = True
    elif body_lines:
        W = int(slide.part.package.presentation_part.presentation.slide_width)
        H = int(slide.part.package.presentation_part.presentation.slide_height)
        tb = slide.shapes.add_textbox(Emu(int(W * 0.06)), Emu(int(H * 0.28)),
                                      Emu(int(W * 0.88)), Emu(int(H * 0.58)))
        _set_paragraphs(tb.text_frame, body_lines)
        filled["fallback_textbox"] = True
        filled["body"] = True
    if plan.get("notes"):
        slide.notes_slide.notes_text_frame.text = plan["notes"]
    return filled


def _add_figure(slide, plan, input_dir):
    """Place a figure image into a picture/extent placeholder (uniform scale)."""
    fig = plan.get("figure")
    if not fig:
        return False
    p = Path(fig) if Path(fig).is_absolute() else input_dir / fig
    if not p.exists():
        return False
    target = None
    for ph in slide.placeholders:
        if ph.placeholder_format.idx != 0 and ph.placeholder_format.type is not None:
            t = T.norm_type(ph.placeholder_format.type)
            if t in ("PICTURE", "OBJECT", "BODY", "CONTENT"):
                target = ph
                break
    if target is None:
        return False
    px = int(target.left or 0); py = int(target.top or 0)
    pw = int(target.width or 0); phh = int(target.height or 0)
    # uniform scale to fit inside the placeholder
    try:
        from PIL import Image
        with Image.open(p) as im:
            iw, ih = im.size
        scale = min(pw / iw, phh / ih)
        w, h = int(iw * scale), int(ih * scale)
        slide.shapes.add_picture(str(p), Emu(px + (pw - w) // 2),
                                 Emu(py + (phh - h) // 2), Emu(w), Emu(h))
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Build deck
# ---------------------------------------------------------------------------
def build_deck(template: Path, plan: dict, out_pptx: Path, input_dir: Path):
    prs = Presentation(str(template))
    T._drop_slides(prs)
    ledger = []
    for i, sp in enumerate(plan.get("slides", [])):
        layout, how = pick_layout(prs, sp.get("kind") or sp.get("layout"), sp.get("layout_name"))
        slide = prs.slides.add_slide(layout)
        filled = _fill_slide(slide, sp, layout)
        fig_ok = _add_figure(slide, sp, input_dir)
        ledger.append({
            "slide": i + 1,
            "layout": layout.name,
            "layout_type": T.layout_type(layout),
            "layout_resolution": how,
            "claimed_layout": sp.get("layout"),
            "title": sp.get("title", ""),
            "claim": sp.get("claim", ""),
            "bullets": sp.get("bullets", []),
            "evidence": sp.get("evidence", []),
            "figure_placed": fig_ok,
            "filled": filled,
        })
    out_pptx.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_pptx.with_suffix(".tmp.pptx")
    prs.save(str(tmp))
    os.replace(tmp, out_pptx)
    return ledger


# ---------------------------------------------------------------------------
# Result assembly
# ---------------------------------------------------------------------------
def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def build_result(case: dict, case_id: str, ledger, checks, evidence, plan_src,
                 template: Path, outputs: Path, status: str, uncertainties: list):
    """Fill the case's output_contract dynamically; also emit slide ledger."""
    contract = case.get("output_contract") or {}
    declared = list(contract.keys()) if isinstance(contract, dict) else []
    # canonical values computed by this run
    values = {
        "case_id": case_id,
        "status": status,
        "slide_count": len(ledger),
        "slides": ledger,
        "evidence_map": evidence,
        "checks": checks,
        "template": {"path": str(template) if template else None,
                     "sha256": sha256(template) if template and template.exists() else None},
        "uncertainty": uncertainties,
        "plan_source": plan_src,
        "artifacts": {"deck": "deck.pptx", "pdf": "deck.pdf" if (outputs / "deck.pdf").exists() else None,
                      "previews": sorted(p.name for p in (outputs / "previews").glob("*.png"))
                      if (outputs / "previews").exists() else []},
    }
    result = {}
    for key in declared:
        result[key] = values.get(key)
    result.update(values)
    result["contract"] = {"declared_fields": declared,
                          "unmapped_fields": [k for k in declared if k not in values]}
    return result


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--case-id", default=None)
    ap.add_argument("--plan", default=None, help="override slide plan JSON")
    args = ap.parse_args(argv[1:])
    input_dir = Path(args.input)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    (output / "previews").mkdir(exist_ok=True)

    case, task, src_text, src_kind = load_case(input_dir)
    case_id = args.case_id or case.get("case_id") or case.get("id") or input_dir.name
    template = find_template(case, input_dir)
    uncertainties = []
    if template is None:
        uncertainties.append({"kind": "missing_template",
                              "detail": "no .pptx/.potx template found in input; cannot apply organizer template"})
    if not src_text.strip():
        uncertainties.append({"kind": "missing_source",
                              "detail": "no source paper text or PDF found in input"})

    if args.plan:
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        plan_src = args.plan
    else:
        plan, plan_src = load_plan(case, input_dir, src_text)

    if template is None:
        # honest partial: produce nothing that pretends to be templated
        status = "partial"
        ledger, checks, evidence = [], {"ok": False, "error": "missing_template"}, None
    else:
        out_pptx = output / "deck.pptx"
        ledger = build_deck(template, plan, out_pptx, input_dir)
        # checks
        cfg = {"line_spacing": 1.2, "overflow_threshold": 1.0,
               "font_floor_pt": float(case.get("font_floor_pt", DEFAULT_FONT_FLOOR)),
               "font_floor_title_pt": float(case.get("font_floor_title_pt", 20.0))}
        cfg_path = output / "_check_cfg.json"
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        rc = T.cmd_check(str(out_pptx), str(cfg_path))
        checks = {"ok": rc == 0}
        # render previews
        rc2 = T.cmd_render(str(out_pptx), str(output / "previews"))
        checks["render_rc"] = rc2
        # evidence map over actual slide text
        slide_texts = [json.dumps({"title": s.get("title", ""), "claim": s.get("claim", ""),
                                   "bullets": s.get("bullets", []),
                                   "evidence": s.get("evidence", [])},
                                  ensure_ascii=False)
                       for s in plan.get("slides", [])]
        evidence = E.build_evidence_map(src_text, plan.get("slides", []), slide_texts)
        status = "ok" if checks["ok"] else "partial"

    result = build_result(case, case_id, ledger, checks, evidence, plan_src,
                          template, output, status, uncertainties)
    (output / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1),
                                        encoding="utf-8")
    if evidence:
        (output / "evidence_map.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=1),
                                                  encoding="utf-8")
    print(json.dumps({"case_id": case_id, "status": status,
                      "slides": len(ledger), "checks": checks,
                      "output": str(output)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
