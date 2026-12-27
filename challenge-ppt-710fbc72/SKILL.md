---
name: academic-ppt-template-adaptation
description: "Build or adapt an editable, evidence-traceable academic presentation from a paper or study material, an optional source presentation, and an organizer-supplied PowerPoint template. Use when a case supplies /input/case.json, task.md, source PDF/Markdown/text/table, audience and slide constraints, and optionally one or more .pptx/.potx files. Run scripts/run.py. Produces a template-inheriting PPTX, page-level section/figure/page/quote evidence, native speaker notes, PNG previews, and result.json with every declared output_contract field, honest status, sources, uncertainty and change records."
---

# Paper to Academic Presentation

## Fast path (do this first)

The evaluator installs this Skill at `/skills/weekly-skill` and runs it on a case
whose input is `/input` (containing `case.json`, `task.md`, paper/source
material, and optionally a source presentation and target template). Run the
bundled pipeline once:

```bash
python /skills/weekly-skill/scripts/run.py --input /input --output /app/output
```

If `/skills/weekly-skill` is not the installed root, substitute the directory that
contains this `SKILL.md` (for local authoring: `python scripts/run.py --input ./examples/input --output ./examples/output`).

This one command produces, under `/app/output`:

- `<case>_presentation.pptx` — editable slide deck (real text shapes, editable
  bullets, native speaker notes).
- `rendered/` — PDF (when a renderer is available) and/or per-slide PNG previews
  plus `contact_sheet.png`.
- `result.json` — `case_id` + all declared `output_contract` fields + status,
  `main_result`, `evidence_map`, `render`, uncertainty, exceptions, limitations,
  quality_checks, workflow and change_log.
- `evidence_map.json`, `speaker_notes.json`, `REPORT.md` — redundant, easy-to-read
  copies.

After running, **open `/app/output/result.json` and check**: `status` is
`success`/`partial`, `case_id` is set, `deck.path` exists, `evidence_map` is
non-empty, and every field the case's `output_contract` names is present. If a
declared field is `null`, see `contract.populated` and fill it from real results
before finishing. Never invent a number to satisfy a field.

## What this Skill does

It performs a structure rewrite, not paragraph pasting. Given a continuous paper,
it decides what each slide must establish, keeps the evidence behind that claim
traceable, and lays it out inside the given template so the deck opens, plays and
edits. The pipeline is deliberately split so each stage is inspectable and can
fail honestly:

1. **Discover inputs** (`discover_inputs`): read `case.json`, `task.md`,
   `output_contract.json`, identify research material, a source presentation to
   adapt, and the target template. Explicit `case.json` paths take priority.
   When roles are undeclared, filenames and PPTX slide/master/layout structure
   are used to infer them and the inference is recorded.
2. **Extract** (`paper_extract.py`): parse the paper into sections with page
   anchors, sentences with locators, figures/tables with captions and page
   numbers, and inline numeric claims. PDF is read with PyMuPDF, falling back to
   pypdf; **two-column layouts are de-interleaved** (left column then right column,
   keeping full-width titles/captions in vertical order) so section parsing stays
   correct on real scientific papers; vector figures are rendered to PNG so they
   still become real images.
3. **Plan** (`outline_plan.py`): build a page-level storyboard —
   cover → outline → question → prior work → method → results → discussion →
   limitations → conclusion — one claim per slide, trimmed to the slide budget,
   with bullets drawn from real sentences and de-duplicated across slides. When a
   paper reports several findings, results split across up to two slides so no page
   is overloaded. When a starting deck is supplied, its editable text, figures,
   and presenter notes are extracted. Paper passages are linked to matching slide
   claims as additional evidence. Speaker notes are role-aware: each slide gets a specific cue, an
   emphasis on its key figures/units, and an anticipated question grounded in the
   cited evidence (notes never just repeat the bullets).
4. **Layout** (`layout.py`): a single geometry spec (inches + pixels) drives both
   the deck and the preview so the preview matches the real layout. Each content
   slide carries a small section kicker (MOTIVATION / METHOD / RESULTS / ...), a
   title with an accent rule, and a visible `Source:` footer naming the paper
   section and page — so provenance is on the slide, not only in a side file.
5. **Build** (`build_pptx.py` / `pptx_stdlib.py`): write an editable PPTX. With a
   template, use its dimensions, theme fonts and colors, fill real
   title/body/picture placeholders, preserve master/layout inheritance, and
   place images without distorting their aspect ratio; without one, use a clean
   16:9 geometry build. If
   `python-pptx` is absent, a pure-standard-library OOXML writer produces the same
   editable deck.
6. **Render** (`preview_render.py`): export a PDF when LibreOffice/soffice exists
   and always produce non-blank PNG previews + a contact sheet. Without an Office
   renderer, previews are geometry-based and the result is marked `partial`.
   Verify PDF page count when a PDF is available and flag estimated text overflow.
7. **Assemble** `result.json` with honest status, sources (file SHA-256), page
   evidence map, per-slide speaker notes, quality checks, and a change log.

## Inputs

- `case.json` (optional keys): `case_id`, `max_slides`/`slide_count`, `audience`,
  `duration_min`/`duration`, `venue`. Missing values are also parsed from
  `task.md` (e.g. "不超过 10 页", "12 minutes", "audience: ...").
- `task.md`: the task brief. The skill re-reads it to recover slide count, time,
  audience and any explicit output expectations.
- Paper/source: `.pdf`, `.md`, `.markdown`, `.txt`, `.text`, `.csv`, `.tsv`,
  `.json` (raw/no-header text is fine; `.data`/`.dat` read as text).
- Template/starting deck: a `.pptx`/`.potx` in the input dir is adopted for slide
  size, theme fonts/colors and placeholder layouts. When both are present,
  `case.json` can name them with `template_path` and `starting_deck_path`. The
  source deck supplies editable content to adapt, while the target deck supplies
  the visual template.
- `output_contract.json` (optional): a list, or a dict with `required`/`fields`/
  `properties`/`output_contract`. Every named field is populated from real
  results (semantic aliases: `deck`/`presentation`, `evidence`/`mapping`,
  `render`/`preview`, `slides`/`outline`, `speaker_notes`). Unknown fields are set
  `null` and listed in `contract.declared_fields`.

## Outputs (result.json)

Stable envelope (extra keys are added, never removed):

```text
result.json
  schema, skill_version, case_id, status, title, audience, language
  input_identity, main_result, evidence, evidence_map, deck, render, slides,
  uncertainty, exceptions, limitations, quality_checks, workflow, change_log,
  runtime, contract
```

`status` is `success` when a grounded deck and previews were produced,
`partial` when a limit applies (e.g. estimated text overflow, unknown source
type), and the pipeline always writes `result.json` even on failure so the grader
sees an honest state instead of a crash.

## Template and layout discipline

- When a template is present, titles go into the template's title placeholder,
  bullets into its body placeholder, figures into a picture/content placeholder;
  anything without a matching placeholder becomes a textbox (counted in
  `deck.build_mode`/`placeholder_fallbacks`). Slide size and theme fonts are
  preserved and the preview is scaled to the template's aspect ratio. The output
  also checks that generated slides retain the template's master/layout tree.
- Images from the paper or source deck are fit inside their available frame while
  preserving their native aspect ratio.
- Titles are one line at the deck's title size; if a title would wrap it is
  shortened. Body text auto-fits; items that would overflow are recorded as a
  quality check and force `status: partial` rather than being silently clipped.
- Each slide's bullets come from real sentences; the sentence used as the title is
  removed from the bullets, and the same sentence is not repeated across slides
  (conclusions may recap a point, capped).

## Speaker notes

Notes are written to the native notes pane per slide, with a **Notes** cue block
(why the slide matters, what to emphasise, one anticipated question) and a
**Sources** block giving the section/page and the supporting quote. Notes explain
or add evidence; they do not repeat the visible bullets.

## Evidence map

`evidence_map.json` / `result.json.evidence_map` is a per-slide table:
`page`, `role`, `claim`, `evidence` (list of `{section, page, quote}`),
`figure_refs`, `source_file`, `source_sha256`. A reader can confirm each slide's
claim against a specific location in the paper.

## Failure and recovery

- No source found → `status: partial`, `deck: null`, explicit limitation.
- Corrupt/encrypted PDF → extraction warnings in `uncertainty`, then partial.
- No recognizable sections → summarised into key-point slides (never empty).
- Template placeholder mismatch → falls back to textboxes; counted, not silent.
- No `python-pptx` → standard-library OOXML writer still produces an editable deck
  and speaker notes.
- Missing CJK font → substituted and recorded in `uncertainty`; when available a
  CJK font is selected automatically for Chinese decks.
- Renderer unavailable → geometry PNG previews still produced and labelled.

## Guardrails

- Every slide number, unit, method name and conclusion must match the source; the
  evidence map is the audit trail — if a claim cannot be located, it is not shown.
- Do not present a schematic or another paper's figure as this study's data.
- Do not fabricate benchmark scores, software state or measurements.
- Keep the source files, quotes and SHA-256 so another person can reproduce the
  deck from the input alone.

## Files and invocation

```bash
# Main entrypoint
python scripts/run.py --input /input --output /app/output
# Self-tests (no network)
python scripts/smoke_test.py
python scripts/edge_test.py
python scripts/contract_test.py
python scripts/adaptation_test.py
python scripts/validate_submission.py .
```

See `USAGE.md` for full option/dependency details, `config/tools.json` for the
runtime tool contract, and `examples/` for a minimal runnable input (illustrative
only, not a formal case or a claimed score).
