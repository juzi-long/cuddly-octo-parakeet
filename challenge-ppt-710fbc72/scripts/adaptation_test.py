#!/usr/bin/env python3
"""End-to-end regression for adapting a starting deck to a target template."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches

import layout
from build_pptx import load_theme


HERE = Path(__file__).resolve().parent

PAPER = """# Concrete Strength Study

## Abstract
The model achieved R2 0.62 across 1030 samples.

## 1 Introduction
Concrete strength prediction supports safer structural design.
The study asks whether a compact regression model can predict compressive strength.

## 2 Methods
We used 1030 observations and eight input features.
The model was trained with an ordinary least squares regression.

## 3 Results
The model achieved R2 0.62 across 1030 samples.
The root mean square error was 10.35 MPa on the held-out test set.
Water cement ratio was the strongest predictor in the model.

## 4 Discussion
The results support screening use but do not establish causal effects.
The dataset comes from a limited range of mixture designs.

## 5 Conclusion
The baseline is reproducible and provides a comparison point for future models.
Future work should validate the model on new mixture datasets.
"""


def _replace_template_accent(path: Path) -> bool:
    temp_path = path.with_suffix(".patched.pptx")
    changed = False
    with zipfile.ZipFile(path, "r") as source, zipfile.ZipFile(temp_path, "w") as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename.startswith("ppt/theme/") and item.filename.endswith(".xml"):
                xml = data.decode("utf-8")
                xml, count = re.subn(
                    r'(<a:accent1>\s*<a:srgbClr\s+val=")[0-9A-Fa-f]{6}',
                    r"\g<1>123456", xml, count=1)
                changed = changed or count > 0
                data = xml.encode("utf-8")
            target.writestr(item, data)
    if changed:
        temp_path.replace(path)
    else:
        temp_path.unlink(missing_ok=True)
    return changed


def _make_starting_deck(path: Path, chart_path: Path) -> None:
    prs = Presentation()
    slide_wide = prs.slide_layouts[0]
    cover = prs.slides.add_slide(slide_wide)
    cover.placeholders[0].text = "Concrete Strength Study"
    cover.placeholders[1].text = "Structural Engineering Lab"

    content_layout = next(layout for layout in prs.slide_layouts
                          if layout.name == "Title and Content")
    rows = [
        ("Motivation and research question", [
            "Concrete strength prediction supports safer structural design.",
            "The study asks whether a compact regression model can predict compressive strength."]),
        ("Methods", [
            "We used 1030 observations and eight input features.",
            "The model was trained with an ordinary least squares regression."]),
        ("Results", [
            "The model achieved R2 0.62 across 1030 samples.",
            "The root mean square error was 10.35 MPa on the held-out test set.",
            "Water cement ratio was the strongest predictor in the model."]),
        ("Discussion and limitations", [
            "The results support screening use but do not establish causal effects.",
            "The dataset comes from a limited range of mixture designs."]),
        ("Conclusion", [
            "The baseline is reproducible and provides a comparison point for future models.",
            "Future work should validate the model on new mixture datasets."]),
    ]
    for title, bullets in rows:
        slide = prs.slides.add_slide(content_layout)
        slide.placeholders[0].text = title
        slide.placeholders[1].text = "\n".join(bullets)
        if title == "Results":
            slide.shapes.add_picture(str(chart_path), Inches(6.8), Inches(2.2),
                                     width=Inches(5.4))
            slide.notes_slide.notes_text_frame.text = "Point out the held-out error and the sample count."
    prs.save(path)


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="ppt_adaptation_"))
    inputs = root / "input"
    inputs.mkdir()
    (inputs / "paper.md").write_text(PAPER, encoding="utf-8")
    (inputs / "task.md").write_text(
        "Adapt the starting_deck.pptx to the target_template.pptx. "
        "Create exactly 6 slides for a 12 minute lab meeting.", encoding="utf-8")
    (inputs / "case.json").write_text(json.dumps({
        "case_id": "adaptation-test", "slide_count": 6,
        "audience": "structural engineering lab meeting", "duration_min": 12,
    }), encoding="utf-8")

    target = inputs / "target_template.pptx"
    Presentation().save(target)
    accent_changed = _replace_template_accent(target)

    chart = root / "wide_chart.png"
    Image.new("RGB", (1000, 400), (215, 90, 70)).save(chart)
    start = inputs / "starting_deck.pptx"
    _make_starting_deck(start, chart)

    theme = load_theme(str(target))
    if accent_changed and theme.accent != (18, 52, 86):
        print(f"theme accent was not read from target template: {theme.accent}")
        return 1

    output = root / "output"
    process = subprocess.run(
        [sys.executable, str(HERE / "run_presentation.py"),
         "--input", str(inputs), "--output", str(output)],
        capture_output=True, text=True, timeout=180)
    result_path = output / "result.json"
    if process.returncode != 0 or not result_path.exists():
        print(process.stdout)
        print(process.stderr[-2000:])
        return 1

    result = json.loads(result_path.read_text(encoding="utf-8"))
    identity = result["input_identity"]
    if identity.get("template") != target.name or identity.get("starting_deck") != start.name:
        print("target template and starting deck were not distinguished")
        return 1
    if identity.get("primary_source", {}).get("kind") != "presentation":
        print("starting presentation content was not used for planning")
        return 1
    if result["deck"]["slide_count"] != 6:
        print(f"exact slide count was not honored: {result['deck']['slide_count']}")
        return 1
    if not result["deck"]["template_audit"]["ok"]:
        print("output did not retain the target template's masters and layouts")
        return 1

    evidence = [entry for row in result["evidence_map"] for entry in row["evidence"]]
    if not any(entry.get("source_file") == "paper.md" for entry in evidence):
        print("paper evidence was not linked to starting-deck slide claims")
        return 1
    notes = json.dumps(result["speaker_notes"], ensure_ascii=False)
    if "Preserved presenter note" not in notes:
        print("source-deck presenter notes were not retained")
        return 1

    output_pptx = Presentation(result["deck"]["path"])
    pictures = [shape for slide in output_pptx.slides for shape in slide.shapes
                if shape.shape_type == 13]
    if not pictures:
        print("source-deck figure was not carried into the adapted presentation")
        return 1
    source_ratio = 1000 / 400
    output_ratio = pictures[0].width / pictures[0].height
    if abs(output_ratio / source_ratio - 1.0) > 0.08:
        print(f"source figure aspect ratio changed: {source_ratio} -> {output_ratio}")
        return 1

    if accent_changed:
        title_colors = []
        for slide in list(output_pptx.slides)[1:]:
            for shape in slide.shapes:
                if not shape.has_text_frame:
                    continue
                for paragraph in shape.text_frame.paragraphs:
                    for run in paragraph.runs:
                        try:
                            title_colors.append(run.font.color.rgb)
                        except Exception:
                            pass
        if RGBColor(18, 52, 86) not in title_colors:
            print(f"generated content title did not use template accent: {title_colors}")
            return 1

    print("ADAPTATION TEST PASSED")
    print(f"slides={result['deck']['slide_count']} | paper citations={sum(e.get('source_file') == 'paper.md' for e in evidence)}")
    print(f"template audit={result['deck']['template_audit']['ok']} | preview={result['render']['kind']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
