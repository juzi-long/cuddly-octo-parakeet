# USAGE — Paper to Academic Presentation Skill (concrete editable task)

## 1. What it does
Converts a research paper / study material into an **editable** academic PPTX with
a **page-level evidence map**, **speaker notes**, a **slide plan with timing**, and
**rendered PNG (and a real PDF) export**, and writes `result.json` with the case's
`output_contract` fields. It is a structure rewrite: one claim per slide, each
claim traced to a source section/figure/page/quote. It is built for a concrete,
organizer-frozen slide task: a master/layout template, an optional starting deck,
a fixed audience/time/slide count, and full-source/uncertainty rules.

## 2. Requirements
- Python 3.10+.
- Core (recommended): `python-pptx`, `pymupdf` (import `fitz` or `pymupdf`),
  `pypdf`, `Pillow`, `matplotlib`.
  Install: `pip install python-pptx pymupdf pypdf Pillow matplotlib`.
- Optional: `soffice`/`libreoffice` on PATH for a *font-true* PDF render of the
  PPTX. Without it, the skill still produces a **real PDF** by composing the
  per-slide PNG previews with Pillow (labelled as layout-faithful, not font-true).
- No network is required at run time.
- If `python-pptx` is missing, the pure-standard-library writer `pptx_stdlib.py`
  still produces a valid editable deck and speaker notes.
- Chinese decks: a CJK font (e.g. Microsoft YaHei/SimHei) is selected automatically
  when present; otherwise a substitute is used and recorded in `uncertainty`.
- See `config/tools.json` for the machine-readable tool contract.

## 3. Inputs (a case directory, default `/input`)
```
/input
  case.json             # case_id, mode, slide_count/total_slides, audience, duration_min, venue
  task.md               # task brief; slide/time/audience limits parsed from here too
  material.json         # optional: {"papers":[{"path":"paper.pdf","role":"primary"}]}
  artifacts/
    slide-workorder.json # concrete task: mode, total_slides, audience, time_minutes,
                         #   template, starting_deck, required_sections, must_preserve
    target-template.pptx # a real master/layout template to inherit (size, fonts, placeholders)
    starting-deck.pptx   # optional starting deck to adapt
  paper.pdf|.md|.txt     # the source paper/material
  output_contract.json   # optional: required output fields
```
A fixed `total_slides` in the work order is treated as an EXACT count. Filenames
containing `template`/`target`/`master` are treated as the template; names with
`starting`/`draft`/`starter` as the starting deck.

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
  presentation.pptx            # canonical editable deck (required name)
  <case>_presentation.pptx     # same deck, case-named copy
  rendered/
    export.pdf                 # real multi-page PDF (or the LibreOffice export)
    preview/slide_XX.png       # per-slide preview
    preview/contact_sheet.png  # contact sheet
  result.json                  # case_id + contract fields + status + evidence + render + logs
  evidence_map.json            # == content_map: per slide page/role/claim/evidence[{section,page,quote}]
  speaker_notes.json           # {page: {cues:[...], sources:[...]}}
  plan.json                    # per-slide plan with planned seconds (time budget)
  change_log.json              # ordered change records
  REPORT.md                    # human-readable summary + evidence table + compliance + limitations
```

### result.json keys
`case_id, status, title, audience, language, input_identity, main_result, evidence,
evidence_map, content_map, deck, render, export_artifact, editable_source, slides,
compliance_checks, uncertainty, exceptions, limitations, quality_checks, workflow,
change_log, runtime, contract`. Declared `output_contract` fields are copied to the
top level and listed in `contract.declared_fields` / `contract.populated`.

### contract field mapping (this task)
| field | maps to |
|---|---|
| `editable_source` | `deck` summary (path, `canonical_path`, editable, build_mode, size) |
| `export_artifact` | `render` summary (pdf path, pages, verified, previews) |
| `content_map` | page-level evidence map (list of {page, role, claim, evidence, figure_refs}) |
| `compliance_checks` | structured checks list (each with check/status/detail) |
| `exceptions` | honest exception list (empty when none) |
| `case_id`, `status` | top-level values |

## 6. Compliance checks
`compliance_checks` records, with pass/fail: `slide_count` (exact vs requested),
`deck_editable`, `template_inherited` (when a template was supplied), `export_pdf`,
`evidence_map`, `speaker_notes`, `text_overflow`, `nonblank_previews`,
`source_preservation` (every `must_preserve` number/reference present). Any `fail`
forces `status: partial`.

## 7. How to verify a run
1. Open `result.json`; confirm `status`, `case_id`, and that every `contract.populated`
   field is non-null.
2. Open `presentation.pptx`; every slide's text is a real editable shape, notes are
   in the notes pane; the slide size matches the supplied template.
3. Check `evidence_map.json` / `content_map`: each slide's claim points to a
   section/page/quote.
4. Open `rendered/export.pdf` and `rendered/preview/`: previews are non-blank and
   the PDF has the same page count as the deck.
5. Read `compliance_checks`; if `status: partial`, read `limitations` (e.g. text
   overflow, no PDF, unknown source type).

## 8. Self-tests
```bash
python scripts/workorder_test.py    # concrete task: exact counts (grow/trim), presentation.pptx, PDF, contract, template inheritance, preservation
python scripts/smoke_test.py        # full pipeline end-to-end on a text paper
python scripts/edge_test.py         # empty / unstructured / Chinese / 4:3 template / corrupt
python scripts/contract_test.py     # unknown output_contract fields handled
python scripts/validate_submission.py .   # Harbor text-resource limits + secret scan
```

## 9. Scope, limits, failure handling
- Works on a single primary paper per case; multi-paper synthesis is out of scope.
- Table-only or figure-only inputs yield a thinner deck (fewer sections) but still
  an honest result.
- Vector/raster figures are bound to their captions and embedded; if a figure
  cannot be located or rendered it is omitted and noted — never replaced with a
  fabricated image.
- A starting deck's hand-made text is not silently kept: content pages are
  regenerated from the paper and the adaptation is recorded in `change_log`.
- Adapters that need to preserve specific existing pages should be extended; the
  current default regenerates content pages while inheriting the master/theme.
- If a claim cannot be grounded in the source, it is not placed on a slide.
- Without LibreOffice the PDF is composed from preview images (layout-faithful).

## 10. Boundary notes
- This skill does not judge whether the paper's science is correct, invent
  measurements, or restyle figures for aesthetics; it converts content to a
  tractable, evidenced, editable talk.
- `examples/` is an illustrative interface example, not a formal case or a score.
