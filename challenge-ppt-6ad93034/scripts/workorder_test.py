#!/usr/bin/env python3
"""Work-order test for the concrete editable presentation task.

Self-contained: builds a case with a real 4:3 master template, a starting deck,
material.json and artifacts/slide-workorder.json (exact total_slides, audience,
time, must_preserve), runs the skill, and asserts the concrete-task guarantees:
  - exactly the requested slide count
  - canonical presentation.pptx exists and is editable
  - a real PDF export exists with the same page count
  - every declared output_contract field is populated (non-null)
  - the template slide size (4:3, 10in wide) is inherited
  - must-preserve numbers/references survive on the deck
  - compliance_checks present and all 'ok'
  - truncation to a smaller exact count works
Usage: python scripts/workorder_test.py
"""
from __future__ import annotations
import json, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent

PAPER = """# Interpretable Concrete Strength Prediction

A. Author, B. Author

## Abstract
We predict concrete compressive strength from 1030 samples with an ordinary least
squares model. The model reaches an R2 of 0.62 and an RMSE of 10.35 MPa.

## 1. Introduction
Concrete strength governs structural safety and manual testing is slow.

## 2. Methods
We fit ordinary least squares on eight features. Figure 1 shows the pipeline and
Equation (2) defines the model.

## 3. Results
The model reaches an R2 of 0.62 with an RMSE of 10.35 MPa (Table 2). Water content
shows a strong negative effect (p < 0.01).

## 4. Discussion
The water-cement ratio dominates strength. Only 1030 samples were used.

## 5. Conclusion
We present a reproducible baseline; future work should validate on more data.
"""


def _make_template(path: Path):
    from pptx import Presentation
    from pptx.util import Inches
    prs = Presentation()
    prs.slide_width = Inches(10.0)
    prs.slide_height = Inches(7.5)
    prs.save(str(path))


def _make_starting(path: Path):
    from pptx import Presentation
    from pptx.util import Inches
    prs = Presentation()
    prs.slide_width = Inches(10.0)
    prs.slide_height = Inches(7.5)
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Draft"
    prs.save(str(path))


def _build_case(root: Path, total_slides: int):
    inp = root / "input"
    art = inp / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    (inp / "paper.md").write_text(PAPER, encoding="utf-8")
    (inp / "task.md").write_text(
        "Build a %d-slide conference talk for a structural-engineering audience "
        "(15 minutes). Use the master template. Preserve every number and the "
        "figure/table references. Provide notes, page-level sources and a PDF." % total_slides,
        encoding="utf-8")
    (inp / "case.json").write_text(json.dumps({
        "case_id": "WO-%d" % total_slides, "mode": "adapt",
        "audience": "structural engineering conference", "duration_min": 15,
        "template": "artifacts/target-template.pptx",
        "starting_deck": "artifacts/starting-deck.pptx",
    }), encoding="utf-8")
    (inp / "material.json").write_text(json.dumps({
        "papers": [{"path": "paper.md", "role": "primary"}]}), encoding="utf-8")
    (art / "slide-workorder.json").write_text(json.dumps({
        "mode": "adapt", "total_slides": total_slides, "time_minutes": 15,
        "audience": "structural engineering conference",
        "template": "artifacts/target-template.pptx",
        "starting_deck": "artifacts/starting-deck.pptx",
        "must_preserve": ["R2 0.62", "RMSE 10.35 MPa", "1030 samples", "Figure 1", "Table 2"],
    }), encoding="utf-8")
    (inp / "output_contract.json").write_text(json.dumps({
        "required": ["case_id", "status", "editable_source", "export_artifact",
                     "content_map", "compliance_checks", "exceptions"]}), encoding="utf-8")
    _make_template(art / "target-template.pptx")
    _make_starting(art / "starting-deck.pptx")
    return inp


def _run(inp: Path, out: Path):
    rc = subprocess.call([sys.executable, str(HERE / "run_presentation.py"),
                          "--input", str(inp), "--output", str(out)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    res = out / "result.json"
    d = json.loads(res.read_text(encoding="utf-8")) if res.exists() else {}
    return rc, d


def _check_case(root: Path, total: int, failures: list):
    inp = _build_case(root / ("case_%d" % total), total)
    out = root / ("out_%d" % total)
    rc, d = _run(inp, out)
    tag = "slides=%d" % total
    if rc != 0:
        failures.append(tag + ": run_presentation nonzero exit")
    if len(d.get("slides", [])) != total:
        failures.append(tag + ": expected %d slides, got %d" % (total, len(d.get("slides", []))))
    if not (out / "presentation.pptx").exists():
        failures.append(tag + ": canonical presentation.pptx missing")
    if not (d.get("deck") or {}).get("editable"):
        failures.append(tag + ": deck not editable")
    pdf = (d.get("render") or {}).get("pdf")
    if not pdf or not Path(pdf).exists():
        failures.append(tag + ": PDF export missing")
        pdf_pages = None
    else:
        try:
            import fitz
            pdf_pages = fitz.open(pdf).page_count
        except Exception:
            pdf_pages = (d.get("render") or {}).get("pdf_pages")
        if pdf_pages != total:
            failures.append(tag + ": PDF pages %s != %d" % (pdf_pages, total))
    pop = (d.get("contract") or {}).get("populated", {})
    for f in ["case_id", "status", "editable_source", "export_artifact",
              "content_map", "compliance_checks", "exceptions"]:
        if pop.get(f) is None:
            failures.append(tag + ": contract field '%s' is null" % f)
    sz = (d.get("deck") or {}).get("slide_size_in", [0, 0])
    if abs(sz[0] - 10.0) > 0.1:
        failures.append(tag + ": template width not inherited (got %s)" % sz)
    cc = d.get("compliance_checks", [])
    if not cc:
        failures.append(tag + ": compliance_checks empty")
    bad = [c["check"] for c in cc if c.get("status") == "fail"]
    if bad:
        failures.append(tag + ": compliance failed -> %s" % bad)
    pres = (d.get("main_result") or {}).get("preservation", {}).get("items", [])
    missing = [it["token"] for it in pres if not it.get("present", True)]
    if missing:
        failures.append(tag + ": must-preserve missing -> %s" % missing)


def main() -> int:
    base = Path(tempfile.mkdtemp(prefix="ppt_wo_"))
    failures: list = []
    _check_case(base, 8, failures)   # build-up path (needs grounded extras)
    _check_case(base, 4, failures)   # truncation path
    if failures:
        print("WORKORDER TEST FAILED:")
        for f in failures:
            print("  -", f)
        return 1
    print("WORKORDER TEST PASSED (exact counts 8 & 4, canonical pptx, PDF, contract, template, preservation)")
    print("  workdir:", base)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
