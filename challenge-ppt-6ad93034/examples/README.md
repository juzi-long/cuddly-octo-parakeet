# Example: Paper to Academic Presentation (illustrative only)

This directory is a minimal, **illustrative** runnable input. It is not a formal
case and does not represent any platform score.

```
examples/input/
  paper.md                          # a short example paper (Markdown)
  case.json                         # {"case_id":"demo-concrete","max_slides":10,...}
  task.md                           # a short brief (10 slides, 12 minutes)
  material.json                     # primary paper pointer
  artifacts/slide-workorder.json    # concrete work order: total_slides, time, must_preserve
  output_contract.json              # required output fields
```

A **formal** case also ships, under `artifacts/`, a real `target-template.pptx`
(a master/layout template to inherit) and often a `starting-deck.pptx` to adapt.
Those are binary Office files and are intentionally absent from this text-only
example bundle.

Run it:

```bash
python scripts/run_presentation.py --input ./examples/input --output ./examples/output
```

Example (illustrative) output shape:

```
examples/output/
  presentation.pptx                 # canonical deck
  demo-concrete_presentation.pptx   # case-named copy
  rendered/export.pdf               # real PDF (composed from previews if no LibreOffice)
  rendered/preview/slide_01.png ... contact_sheet.png
  result.json  evidence_map.json  speaker_notes.json  plan.json  change_log.json  REPORT.md
```

The numbers in `paper.md` (R2 0.62, RMSE 10.35 MPa, 1030 samples) are illustrative
example text, not claims about any real dataset or graded case.
