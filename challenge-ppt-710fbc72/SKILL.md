---
name: academic-ppt-template-adaptation
description: "Build an editable, evidence-traceable academic slide deck from a research paper (PDF or text) and an organizer-supplied .pptx template. Use when a case supplies /input/case.json plus task.md, a source paper (PDF/Markdown/text) and optionally a .pptx/.potx template, then run: python /skills/weekly-skill/scripts/run.py --input /input --output /app/output. Outputs deck.pptx (master/layout/placeholder inheritance preserved), result.json with case_id/status/main_result/slides/evidence_map/speaker_notes/checks, evidence_map.json, speaker_notes.json with per-slide cues and anticipated questions, REPORT.md, and previews/slide-NN.png. Handles missing template (auto-generates clean 16:9 layout), missing PDF (falls back to text), font floor and overflow checks, and honest partial status."
---

# Academic PPT Template Adaptation Skill (v2)

## Fast path — do this first

```bash
python /skills/weekly-skill/scripts/run.py --input /input --output /app/output
```

One command. It reads `/input/case.json` + `task.md` + paper (PDF or text) + optional `.pptx` template, then produces under `/app/output`:

| File | Contents |
|---|---|
| `deck.pptx` | Editable deck — master/layout/placeholder chain intact |
| `result.json` | `case_id` + all `output_contract` fields + status/main_result/slides/evidence_map/speaker_notes/checks |
| `evidence_map.json` | Per-slide locators verified against source; uncited figures listed |
| `speaker_notes.json` | Per-slide: cue, key_evidence, anticipated_question |
| `REPORT.md` | Per-slide summary table, source coverage, warnings |
| `previews/slide-NN.png` | Geometry-true renders (CJK fonts registered when available) |
| `render_report.json` | PDF export facts (real PDF if LibreOffice present, else `pdf: null` + reason) |

After running, verify:
1. `result.json` → `status` is `"success"` or `"partial"` with `uncertainty` list
2. `result.json` → `checks.ok` is `true`
3. `evidence_map.json` → `coverage.unsupported_locators` is empty
4. `speaker_notes.json` → every slide has non-empty `notes.cue`
5. Open a preview PNG: title in title box, content visible

---

## What the pipeline does

```
discover_inputs  →  paper_extract  →  outline_plan  →  build_deck  →  check+render  →  result.json
```

1. **`discover_inputs`** — reads `case.json`, `task.md`, `output_contract`, finds the source paper (PDF, Markdown, or inline `source_text`), finds the template (`.pptx`/`.potx`).

2. **`paper_extract.py`** — parses the paper into a `PaperModel`:  
   - PDF: PyMuPDF (fallback pypdf) with two-column de-interleaving; extracts title, abstract, sections with page anchors, figure/table locators with captions, inline numeric claims.  
   - Markdown/text: regex heading parser, sentence splitter (CJK-aware).  
   - Output: `sections`, `figures`, `sentences`, `numbers`, `source_sha256`, `page_count`, `warnings`.

3. **`outline_plan.py`** — builds a `DeckPlan` from the `PaperModel`:  
   - Slide roles: cover → question → method → results (split if ≥3 figures) → discussion → limitations → conclusion.  
   - Every `bullet` is drawn directly from a real sentence in the parsed paper; every `evidence` entry is a verifiable locator (Figure N / Table N / section title / page number).  
   - Per-slide `speaker_notes`: `cue` (what to say), `key_evidence` (key numbers/figures), `anticipated_question`.  
   - Trimmed to `slide_count` budget; roles without matching sections are skipped.

4. **`build_deck.py`** — creates the editable PPTX:  
   - Copies the organizer template (keeps masters/layouts/theme); removes sample slides.  
   - Adds slides from real template layouts via `prs.slides.add_slide(layout)`.  
   - Writes title into title/CENTER_TITLE placeholder (XML element-level, not object identity).  
   - Body text goes into body placeholders (DATE/FOOTER/SLIDE_NUMBER excluded).  
   - Figures placed uniformly scaled into picture/content placeholders.  
   - If no template: auto-generates a clean 16:9 academic template via `make_template.py`.

5. **Check + render** — `pptx_tools.py check` (overflow / font floor / off-slide), `pptx_tools.py render` (CJK-aware geometry PNG), `export_pdf.py` (LibreOffice PDF or honest `pdf: null`).

6. **`result.json`** — all `output_contract` fields populated from real run data; `null` only when genuinely absent, never fabricated.

---

## Inputs / case.json fields

| field | meaning |
|---|---|
| `template` / `template_pptx` | organizer template path (absolute or relative to `/input`) |
| `source_text` / `paper_text` | inline paper text |
| `source_pdf` / `pdf` | PDF path |
| `slide_count` | required deck length (default 7) |
| `audience` | `"academic"` / `"conference"` / `"committee"` |
| `language` | `"en"` / `"zh"` (auto-detected if absent) |
| `output_contract` | dict of fields that must appear in `result.json` |

---

## output_contract fields (always populated)

| field | type | description |
|---|---|---|
| `case_id` | string | from input |
| `status` | `"success"` or `"partial"` | partial when errors found |
| `main_result` | dict | `title`, `deck_path`, `slide_count`, `template_used` |
| `slides` | list | per-slide ledger: layout, layout_resolution, title, filled, figure_placed |
| `evidence_map` | dict | per-slide locators + coverage (uncited figures) |
| `speaker_notes` | dict | per-slide: cue, key_evidence, anticipated_question |
| `checks` | dict | `ok`, error list, render_rc |

---

## Exception handling

| situation | behavior |
|---|---|
| no template | auto-generates clean 16:9 template; recorded in `uncertainty` |
| no source text/PDF | `status: partial`, `uncertainty: missing_source`; never invents content |
| layout name not in template | normalized-type fallback; `layout_resolution` per slide |
| no body placeholder | documented textbox fallback; `fallback_textbox: true` in ledger |
| figure file missing | `figure_placed: false` in ledger; slide keeps text |
| soffice absent | `render_report.json` explains no real PDF; PNG previews still produced |
| text overflow | ERROR in checks; `status: partial`; solver should split/cut, not shrink below floor |
| PyMuPDF absent | falls back to pypdf then plain text; `warnings` list records this |

---

## Minimal example (illustrative — not an official case result)

```bash
# input dir contains case.json, template.pptx, paper.pdf (or source_text in case.json)
python scripts/run.py --input ./demo_input --output ./demo_output
```

Result (`result.json`, abridged — *example output*):
```json
{
  "case_id": "demo-002",
  "status": "success",
  "main_result": {"title": "ScaleGNN", "deck_path": "deck.pptx", "slide_count": 5},
  "checks": {"ok": true},
  "speaker_notes": {
    "2": {"notes": {"cue": "...", "key_evidence": ["91.2%", "Figure 1"], "anticipated_question": "..."}}
  }
}
```

---

## Self-check after every run

1. `result.json` → `status` is `"success"` or `"partial"` (never `"error"` without explanation)
2. `result.json` → `checks.ok` is `true`
3. `evidence_map.json` → `coverage.unsupported_locators` is empty
4. `speaker_notes.json` → all slide entries have `notes.cue` non-empty
5. `REPORT.md` → opens and lists one line per slide
6. At least one `previews/slide-NN.png` exists and is non-blank

---

## Limits

- matplotlib previews approximate geometry (not PowerPoint-identical render); authoritative PDF requires LibreOffice.
- Evidence verification is lexical: locators and numbers are checked against source text, not semantically validated — the pipeline never invents a claim.
- Figure scaling is aspect-preserving centered fit; tall figures in wide placeholders are centered with margins, not cropped.
- Overflow model is a CJK-aware width estimate; eyeball the preview PNGs for tight slides.
