# USAGE — Paper to Academic Presentation Skill

## 1. What it does
Converts a research paper / study material into an **editable** academic PPTX with
a **page-level evidence map**, **speaker notes**, and **rendered PNG (and PDF when
possible) previews**, and writes `result.json` with the case's `output_contract`
fields. It is a structure rewrite: one claim per slide, each claim traced to a
source section/figure/page/quote.

## 2. Requirements
- Python 3.10+.
- Core (recommended): `python-pptx`, `pymupdf` (import `fitz`), `pypdf`,
  `Pillow`, `matplotlib`. Install: `pip install python-pptx pymupdf pypdf Pillow matplotlib`.
- Optional: `soffice`/`libreoffice` on PATH for a true PDF render of the PPTX.
  Without it, geometry PNG previews are generated and the run is marked
  `partial` because the actual Office layout could not be verified.
- No network is required at run time.
- If `python-pptx` is missing, the pure-standard-library writer `pptx_stdlib.py`
  still produces a valid editable deck and speaker notes.
- Chinese decks: a CJK font (e.g. Microsoft YaHei/SimHei) is selected automatically
  when present; otherwise a substitute is used and recorded in `uncertainty`.
- See `config/tools.json` for the machine-readable tool contract.

## 3. Inputs (a case directory, default `/input`)
```
/input
  case.json            # optional: case_id, max_slides, audience, duration_min, venue
  task.md              # task brief; slide/time/audience limits parsed from here too
  paper.pdf|.md|.txt       # the source paper/material
  starting_deck.pptx       # optional: existing editable slides to adapt
  target_template.pptx     # optional: organizer's design template
  output_contract.json # optional: required output fields
```

When both presentations are provided, declare `template_path` and
`starting_deck_path` in `case.json` for unambiguous roles. The pipeline can also
infer roles from filenames and PPTX slide/master/layout structure. The source
presentation's text, embedded figures, and presenter notes are available to the
planner, and matched paper passages are added as slide-level evidence.

## 4. Run
```bash
python scripts/run_presentation.py --input /input --output /app/output
# or locally
python scripts/run_presentation.py --input ./examples/input --output ./examples/output
```
`--case-id` overrides the case id. The skill writes everything to `--output`.

## 5. Outputs
```
/app/output
  <case>_presentation.pptx     # editable deck
  rendered/                    # render_XX.png / preview/slide_XX.png, contact_sheet.png, <deck>.pdf (if renderer)
  result.json                  # case_id + contract fields + status + evidence + render + logs
  evidence_map.json            # per slide: page, role, claim, evidence[{section,page,quote}], figure_refs
  speaker_notes.json           # {page: {cues:[...], sources:[...]}}
  REPORT.md                    # human-readable summary + evidence table + limitations
```

### result.json keys
`case_id, status, title, audience, language, input_identity, main_result, evidence,
evidence_map, deck, render, slides, uncertainty, exceptions, limitations,
quality_checks, workflow, change_log, runtime, contract`. Declared
`output_contract` fields are copied to the top level and listed in
`contract.declared_fields` / `contract.populated`.

## 6. How to verify a run
1. Open `result.json`; confirm `status` and `case_id`.
2. Open the `.pptx`; every slide's text is a real editable shape, notes are in the
   notes pane.
3. Check `evidence_map.json`: each slide's claim points to a section/page/quote.
4. Check `deck.template_audit` in `result.json` when a template was supplied.
   It reports whether generated slides still use the template's masters/layouts.
5. Check `rendered/`: previews are non-blank; compare against the deck. A
   geometry preview has not passed an Office rendering check.
6. If `status: partial`, read `limitations` and `quality_checks` (e.g. text
   overflow, unknown source type).

## 7. Self-tests
```bash
python scripts/smoke_test.py        # full pipeline end-to-end assertions
python scripts/edge_test.py         # empty / unstructured / Chinese / 4:3 template / corrupt
python scripts/contract_test.py     # unknown output_contract fields handled
python scripts/adaptation_test.py   # source deck + paper + target template end-to-end
python scripts/validate_submission.py .   # Harbor text-resource limits + secret scan
```

## 8. Scope, limits, failure handling
- Works on a single primary paper per case; multi-paper synthesis is out of scope.
- Table-only or figure-only inputs yield a thinner deck (fewer sections) but still
  an honest result.
- Vector figures are rendered from their page region; if a figure cannot be located
  or rendered it is omitted and noted — never replaced with a fabricated image.
- If a claim cannot be grounded in the source, it is not placed on a slide.
- Without LibreOffice/soffice, geometry previews are delivered but the run is
  marked `partial` until the actual PPTX can be rendered and checked.
- A material conflict or missing required input that would change the deck is
  surfaced in `limitations` and the result is marked `partial`.

## 9. Boundary notes
- This skill does not judge whether the paper's science is correct, invent
  measurements, or restyle figures for aesthetics; it converts content to a
  tractable, evidenced, editable talk.
- `examples/` is an illustrative interface example, not a formal case or a score.
