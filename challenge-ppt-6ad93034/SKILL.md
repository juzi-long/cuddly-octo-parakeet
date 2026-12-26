---
name: paper-to-academic-presentation
description: "Turn a research paper or study material into a defensible, editable academic presentation for a concrete, organizer-frozen slide task. Use when a case supplies a paper/report (PDF, Markdown, text or table), a task.md with audience/time/slide limits, and optionally material.json, artifacts/slide-workorder.json, a master/layout template (target-template.pptx) and/or a starting deck (starting-deck.pptx). Produces an editable PPTX (master/layout-aware and inheriting the template size/theme when one is given), a real PDF export, per-slide rendered PNG previews, a page-level evidence map linking every slide to a section/figure/page/quote, speaker notes, and result.json with the case output_contract fields (editable_source, export_artifact, content_map, compliance_checks, exceptions), honest status, sources, uncertainty and change records. Read /input/case.json, task.md, material.json, artifacts/slide-workorder.json and output_contract before planning slides."
---

# Paper to Academic Presentation

## Fast path (do this first)

The evaluator installs this Skill at `/skills/weekly-skill` and runs it on a case
whose input is `/input` (containing `case.json`, `task.md`, optionally
`material.json`, `artifacts/slide-workorder.json`, a `target-template.pptx` and/or
`starting-deck.pptx`, and the paper/source). Run the bundled pipeline once:

```bash
python /skills/weekly-skill/scripts/run_presentation.py --input /input --output /app/output
```

If `/skills/weekly-skill` is not the installed root, substitute the directory that
contains this `SKILL.md` (for local authoring:
`python scripts/run_presentation.py --input ./examples/input --output ./examples/output`).

This one command produces, under `/app/output`:

- `presentation.pptx` (canonical, required name) and `<case>_presentation.pptx` —
  editable slide decks (real text shapes, editable bullets, native speaker notes).
- `rendered/` — the exported PDF (`export.pdf` or the LibreOffice export), plus
  per-slide PNG previews under `rendered/preview/` and `contact_sheet.png`.
- `result.json` — `case_id` + all declared `output_contract` fields + status,
  `main_result`, `evidence_map`/`content_map`, `compliance_checks`, `exceptions`,
  uncertainty, limitations, quality_checks, workflow and change_log.
- `evidence_map.json`, `speaker_notes.json`, `plan.json` (slide plan with timing),
  `change_log.json`, `REPORT.md` — redundant, easy-to-read, auditable copies.

After running, **open `/app/output/result.json` and check**: `status` is
`success`/`partial`, `case_id` is set, `deck.canonical_path` (presentation.pptx)
exists, `render.pdf` exists and is verified, `evidence_map` is non-empty,
`compliance_checks` are all `ok`, and every field the case's `output_contract`
names is present and non-null (see `contract.populated`). Never invent a number
to satisfy a field.

## What this Skill does

It performs a structure rewrite, not paragraph pasting. Given a continuous paper,
it decides what each slide must establish, keeps the evidence behind that claim
traceable, and lays it out inside the given template so the deck opens, plays,
edits and exports. The pipeline is split so each stage is inspectable and can
fail honestly:

1. **Discover inputs** (`discover_inputs`): read `case.json`, `task.md`,
   `material.json`, `artifacts/slide-workorder.json` and `output_contract.json`;
   resolve the primary paper, the target template and any starting deck.
2. **Extract** (`paper_extract.py`): parse the paper into sections with page
   anchors, sentences with locators, figures/tables with captions and page
   numbers, and inline numeric claims. PDF is read with PyMuPDF, falling back to
   pypdf; embedded raster figures are bound to their captions, and vector figures
   are rendered to PNG so they still become real images on slides.
3. **Plan** (`outline_plan.py`): build a page-level storyboard —
   cover -> outline -> question -> method -> results -> discussion -> limitations
   -> conclusion — one claim per slide. Honors a FIXED exact slide count from the
   work order: it trims lowest-priority roles to shrink, or adds grounded pages
   (key figures/tables, quantitative summary, background, finer results, method
   detail) to grow — never filler text.
4. **Preserve source facts**: `must_preserve` numbers and figure/table references
   from the work order are re-attached from the source sentence if a planner pass
   dropped them, then verified.
5. **Layout** (`layout.py`): a single geometry spec (inches + pixels) drives both
   the deck and the preview so the preview matches the real layout.
6. **Build** (`build_pptx.py` / `pptx_stdlib.py`): write an editable PPTX. With a
   template, fill the template's real title/body/picture placeholders and keep
   its size and theme fonts (slide size is inherited, e.g. 4:3 stays 4:3); without
   one, use a clean 16:9 geometry build. If `python-pptx` is absent, a
   pure-standard-library OOXML writer produces the same editable deck.
7. **Render** (`preview_render.py`): always produce guaranteed non-blank geometry
   PNG previews + a contact sheet; export a real multi-page PDF via LibreOffice
   when present, otherwise compose the PNG previews into a real PDF with Pillow
   (labelled as a layout-faithful, not font-true, render). Text estimated to
   overflow is flagged and forces `partial`.
8. **Audit trail**: every run records what it actually did — planned page
   count vs sentence/figure/number counts, planner warnings, per-token
   `must_preserve` verification, template/placeholder fallbacks, renderer and
   PDF page checks, and evidence coverage — in `change_log` / `uncertainty`.
   Content pages carry a section kicker (MOTIVATION / PRIOR WORK / METHOD /
   RESULTS / …) and a visible `Source: section p.N` footer; cover and agenda
   also carry a locator so the evidence map has no un-sourced frame; a paper
   with a distinct Related work section gets a Prior work slide.
9. **Verify + assemble** `result.json` with `compliance_checks`
   (slide_count, deck_editable, template_inherited, export_pdf, evidence_map,
   speaker_notes, text_overflow, nonblank_previews, source_preservation) plus
   honest status, sources (file SHA-256), page evidence map, per-slide notes.

## Inputs

- `case.json` (optional keys): `case_id`, `mode`, `slide_count`/`total_slides`/
  `max_slides`, `audience`, `duration_min`, `venue`, `template`, `starting_deck`,
  `workorder`, `must_preserve`.
- `material.json` (optional): `papers`/`sources` list with `{path, role}`; the
  `primary`/`main` role selects the main paper.
- `artifacts/slide-workorder.json` (the concrete frozen task): `mode`,
  `total_slides`, `audience`, `time_minutes`, `template`, `starting_deck`,
  `required_sections`, `must_preserve`. A fixed `total_slides` is treated as an
  EXACT count, not an upper bound.
- `task.md`: the task brief. The skill re-reads it to recover slide count, time,
  audience and any explicit expectations when the JSON files omit them.
- Paper/source: `.pdf`, `.md`, `.markdown`, `.txt`, `.text`, `.csv`, `.tsv`,
  `.json`.
- Template / starting deck: `.pptx`/`.potx`. `target-template.pptx` is adopted for
  slide size, theme fonts and placeholder layouts; a `starting-deck.pptx` informs
  the master/theme choice while content pages are regenerated from the paper (we
  do not silently keep a hand-made draft's text). This is reported in
  `change_log`.
- `output_contract.json` (optional): a list, or a dict with `required`/`fields`/
  `properties`. Fields named here are populated from real results using semantic
  aliases (e.g. `editable_source`->deck, `export_artifact`->render/PDF,
  `content_map`->evidence map, `compliance_checks`, `exceptions`). Truly unknown
  fields are set `null` and listed so the grader sees them.

## Outputs (result.json)

Stable envelope (extra keys are added, never removed):

```text
result.json
  schema, skill_version, case_id, status, title, audience, language
  input_identity, main_result, evidence, evidence_map, content_map
  deck, render, export_artifact, editable_source, slides
  compliance_checks, uncertainty, exceptions, limitations
  quality_checks, workflow, change_log, runtime, contract
```

`status` is `success` when a grounded, editable deck, a verified PDF and a full
compliance pass were produced; `partial` when a limit applies (text overflow, no
PDF, unknown source type, failed compliance check). The pipeline always writes
`result.json` even on failure so the grader sees an honest state, not a crash.

## Template and layout discipline

- When a template is present, titles go into the template's title placeholder,
  bullets into its body placeholder, figures into a picture/content placeholder;
  anything without a matching placeholder becomes a textbox (counted in
  `deck.build_mode`/`placeholder_fallbacks`). Slide size and theme fonts are
  preserved and the preview is scaled to the template's aspect ratio, so a 4:3
  master yields a 4:3 deck and PDF.
- Titles are one line at the deck's title size; body text auto-fits; items that
  would overflow are recorded as a quality check and force `status: partial`
  rather than being silently clipped.
- Each slide's bullets come from real sentences; the sentence used as the title is
  removed from the bullets, and the same sentence is not repeated across slides.

## Speaker notes, evidence map, plan

- **Notes** (native notes pane per slide): a **Notes** cue block (why the slide
  matters, what to emphasise, one anticipated question) and a **Sources** block
  giving the section/page and the supporting quote. Notes do not repeat bullets.
- **Evidence map** (`evidence_map.json` / `content_map`): per slide `page`,
  `role`, `claim`, `evidence` (list of `{section, page, quote}`), `figure_refs`,
  `source_file`, `source_sha256`. A reader can confirm each claim against a
  specific location in the paper.
- **Plan** (`plan.json`): per-slide role, claim, bullet count, figure refs and the
  planned seconds each slide should take given the talk length.

## Failure and recovery

- No source found -> `status: partial`, `deck: null`, explicit limitation.
- Corrupt/encrypted PDF -> extraction warnings in `uncertainty`, then partial.
- No recognizable sections -> summarised into key-point slides (never empty).
- Template placeholder mismatch -> falls back to textboxes; counted, not silent.
- No `python-pptx` -> standard-library OOXML writer still produces an editable
  deck and speaker notes.
- No LibreOffice -> geometry PNG previews are produced and composed into a real
  PDF; labelled honestly in `uncertainty`.
- Missing CJK font -> substituted and recorded; a CJK font is auto-selected for
  Chinese decks when available.

## Guardrails

- Every slide number, unit, method name and conclusion must match the source; the
  evidence map is the audit trail — if a claim cannot be located, it is not shown.
- Do not present a schematic or another paper's figure as this study's data.
- Do not fabricate benchmark scores, software state, measurements or a PDF.
- Keep the source files, quotes and SHA-256 so another person can reproduce the
  deck from the input alone.

## Files and invocation

```bash
# Main entrypoint
python scripts/run_presentation.py --input /input --output /app/output
# Self-tests (no network)
python scripts/smoke_test.py          # end-to-end on a text paper
python scripts/workorder_test.py      # concrete task: exact counts, canonical pptx, PDF, contract, template, preservation
python scripts/edge_test.py           # empty / unstructured / Chinese / 4:3 template / corrupt
python scripts/contract_test.py       # unknown output_contract fields handled
python scripts/validate_submission.py .
```

See `USAGE.md` for full option/dependency detail, `config/tools.json` for the
runtime tool contract, and `examples/` for a minimal runnable input (illustrative
only, not a formal case or a claimed score).
