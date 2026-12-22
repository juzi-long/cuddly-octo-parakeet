---
name: academic-ppt-template-adaptation
description: "Build an editable, evidence-traceable academic slide deck from a research paper and an organizer-supplied .pptx template. Use when a case provides /input/case.json plus task.md, a source paper (PDF or Markdown/text) and optionally a .pptx/.potx template. Run: python /skills/weekly-skill/scripts/run.py --input /input --output /app/output. Outputs: deck.pptx (real template master/layout inheritance), result.json (case_id, status, main_result, slides, evidence_map, speaker_notes, checks), evidence_map.json, speaker_notes.json, REPORT.md, previews/slide-NN.png. Each slide has a claim-style title derived from real source sentences, bullets extracted verbatim from the paper, per-slide speaker notes (cue + key_evidence + anticipated_question), and verifiable Figure/Table/Section locators."
---

# Academic PPT Template Adaptation Skill

## Fast path — run this first

```bash
python /skills/weekly-skill/scripts/run.py --input /input --output /app/output
```

That one command reads `/input/case.json` + `task.md`, extracts the paper
structure (sections / figures / sentences), builds a per-slide evidence-anchored
plan, writes the editable deck inheriting the organizer template's
masters/layouts/placeholders, renders previews, and assembles `result.json`.

After running, verify:
1. `result.json` → `status` is `success` or the `uncertainty` list explains why not
2. `result.json` → `contract.populated` — all declared fields are `true`
3. `checks.ok` is `true` (no overflow / font-floor / off-slide errors)
4. `evidence_map.coverage.unsupported_locators` is empty
5. Open a preview PNG: title in its box, bullets non-empty on content pages
6. `render_report.json` explains whether PDF was produced or not

---

## What this Skill does

It performs a structure rewrite, not paragraph pasting. The pipeline is split
into inspectable stages so each can fail honestly:

1. **Discover inputs** — read `case.json`, `task.md`, `output_contract`; find
   the primary paper source (PDF or text) and any `.pptx` template.
2. **Extract** (`paper_extract.py`) — parse the paper into a `PaperModel`:
   sections with page anchors, sentences (CJK-aware splitting), figures/tables
   with captions and page numbers, inline numeric claims, sha256 / page_count /
   warnings. PDF uses PyMuPDF; Markdown/text uses heading regex.
3. **Plan** (`outline_plan.py`) — build a `DeckPlan`:
   - Roles: cover → question → method → results → discussion → limitations →
     conclusion (auto-detected from section titles; results auto-splits when ≥3
     figures).
   - Every bullet is drawn from a **real sentence** in the parsed paper, scored
     by informativeness (numbers, figure refs, claim verbs), and
     **deduplicated globally** across all slides — the same sentence never
     appears on two pages.
   - Slide title is a **claim sentence** (preferring a numeric bullet) rather
     than a raw section header.
   - Per-slide speaker notes: `cue` (what to say), `key_evidence` (figures /
     numbers), `anticipated_question` — each slide's notes are unique.
4. **Build** (`build_deck.py`) — create deck from the template: copy masters /
   layouts / theme, add each slide via `prs.slides.add_slide(layout)`, write
   title into title placeholder (XML-element-level, not object-identity), write
   body into the largest non-title, non-metadata placeholder.
5. **Check** (`pptx_tools.py`) — overflow, font floor (12 pt body / 20 pt
   title), off-slide shapes, layout not in template → `status: partial` on
   ERRORs.
6. **Render** (`pptx_tools.py`) — per-slide PNG previews with CJK font
   registration; `export_pdf.py` for real PDF when LibreOffice exists.
7. **Assemble** `result.json` with every `output_contract` field populated,
   honest status, provenance (sha256, versions), and change log.

---

## output_contract fields

| field | content |
|---|---|
| `case_id` | from `case.json` |
| `status` | `success` or `partial` |
| `main_result` | `{title, deck_path, slide_count, template_used}` |
| `slides` | per-slide ledger: layout, title, claim, bullets, evidence, filled, overflow |
| `evidence_map` | per-slide locators + coverage (cited/uncited figures, unsupported numbers) |
| `speaker_notes` | per-slide `{cue, key_evidence, anticipated_question}` |
| `checks` | `{ok, render_rc, issues[]}` |

---

## Exception handling

| situation | behavior |
|---|---|
| no template | `status: partial`, `uncertainty: missing_template`; auto-generates clean 16:9 fallback, records it |
| no source text/PDF | `status: partial`; falls back to task.md text |
| layout for role missing | falls back by normalized type (TITLE/OBJ/SEC_HDR), records `layout_resolution` |
| layout has no body placeholder | adds textbox at fixed rect, recorded as `fallback_textbox: true` |
| overflow detected | ERROR in checks → `status: partial`; never shrinks font below floor |
| soffice absent | previews still produced; `render_report.json` records `pdf: null` with reason |
| PyMuPDF absent | falls back to pypdf, then plain-text regex; recorded in `warnings` |
| script crash | `result.json` written with `status: error` + full traceback |

---

## Minimal example (illustrative — not an official case result)

```bash
# generate a self-test template
python /skills/weekly-skill/scripts/make_template.py /tmp/template.pptx

# prepare input
echo '{"case_id":"demo","template":"template.pptx","slide_count":6,
 "source_text":"# ScaleGNN ...\n## Abstract\n...\n## Methods\n..."}' > /tmp/input/case.json
cp /tmp/template.pptx /tmp/input/

# run
python /skills/weekly-skill/scripts/run.py --input /tmp/input --output /tmp/output
```

Expected output (`result.json`, *illustrative*):
```json
{"case_id": "demo", "status": "success",
 "main_result": {"title": "ScaleGNN...", "deck_path": "deck.pptx", "slide_count": 6},
 "checks": {"ok": true},
 "contract": {"populated": {"case_id": true, "status": true, ...}}}
```

---

## Resources required

Python packages (all pre-installed in the evaluation environment):
`python-pptx`, `pymupdf` (PyMuPDF), `matplotlib`, `Pillow`, `lxml`

Optional for real PDF export: `libreoffice` / `soffice` on PATH.

Scripts: `run.py` (entrypoint), `paper_extract.py`, `outline_plan.py`,
`build_deck.py`, `pptx_tools.py`, `evidence_map.py`, `export_pdf.py`,
`make_template.py`

References: `references/plan_schema.md` — slide plan JSON schema

---

## Skill version history

- **v2.1** (current): global cross-slide sentence dedup; claim-style slide titles
  derived from numeric sentences; cover subtitle writes into Subtitle placeholder;
  Figure 2 / method figures now reliably referenced.
- **v2.0**: added `paper_extract.py` + `outline_plan.py` + single `run.py` entrypoint;
  real paper parsing (PDF/Markdown), per-slide speaker notes.
- **v1.0**: pptx_tools + evidence_map infrastructure; template inheritance guarantee.
