# Example: Paper to Academic Presentation (illustrative only)

This directory is a minimal, **illustrative** runnable input. It is not a formal
case and does not represent any platform score.

```
examples/input/
  paper.md        # a short example paper (Markdown)
  case.json       # {"case_id":"demo-concrete","max_slides":10,...}
  task.md         # a short brief (10 slides, 12 minutes)
```

Run it:

```bash
python scripts/run_presentation.py --input ./examples/input --output ./examples/output
```

Example (illustrative) output shape:

```
examples/output/
  demo-concrete_presentation.pptx
  rendered/preview/slide_01.png ... contact_sheet.png
  result.json
  evidence_map.json
  speaker_notes.json
  REPORT.md
```

The numbers in `paper.md` (R2 0.62, RMSE 10.35 MPa, 1030 samples) are illustrative
example text, not claims about any real dataset or graded case.
