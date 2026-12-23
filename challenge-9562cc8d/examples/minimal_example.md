# Minimal usage example

**All outputs below are illustrative examples marked as such.** They are not results from
any formal case; they show the interface and the complete flow only.

## Input (illustrative)

A CSV file `example.csv` (synthetic data, two groups, marked EXAMPLE):

```csv
group,response
A,1.2
A,1.5
A,1.4
A,2.0
A,1.6
B,3.1
B,2.8
B,3.3
B,3.0
B,2.6
```

And a `case.json` (EXAMPLE) pointing at it:

```json
{"case_id": "example-001", "data": "/input/example.csv"}
```

## Commands (EXAMPLE)

```bash
python3 /skills/weekly-skill/scripts/pipeline.py audit --case /input/case.json --input-dir /input --work /app/work
python3 /skills/weekly-skill/scripts/pipeline.py stats --case /input/case.json --input-dir /input --work /app/work
python3 /skills/weekly-skill/scripts/pipeline.py suggest --case /input/case.json --input-dir /input --work /app/work
```

After reading the reports, the agent writes `/app/work/figure_specs.json` (EXAMPLE):

```json
{"figures": [
  {"figure_id": "fig1", "chart": "box", "data": "example", 
   "x": {"column": "group", "label": "Group", "unit": null},
   "y": {"column": "response", "label": "Response", "unit": null},
   "errors": "sd", "caption_summary": "Response by group (synthetic example data)"}
]}
```

```bash
python3 /skills/weekly-skill/scripts/pipeline.py spec --check --specs /app/work/figure_specs.json
python3 /skills/weekly-skill/scripts/pipeline.py render --specs /app/work/figure_specs.json --case /input/case.json --input-dir /input --work /app/work --out /app/output
python3 /skills/weekly-skill/scripts/pipeline.py qc --specs /app/work/figure_specs.json --case /input/case.json --input-dir /input --work /app/work --out /app/output
python3 /skills/weekly-skill/scripts/pipeline.py result --case /input/case.json --input-dir /input --work /app/work --out /app/output --status complete
```

Shortcut: the same flow in one command (after writing `/app/work/figure_specs.json`):

```bash
python3 /skills/weekly-skill/scripts/pipeline.py all --case /input/case.json --input-dir /input \
  --work /app/work --specs /app/work/figure_specs.json --out /app/output \
  --status complete --task-summary "Response by group (synthetic example)." --compare
```

`--compare` additionally writes `/app/output/comparison/comparison_report.md` (EXAMPLE): the
Skill path vs a naive default-matplotlib path on the same data and spec, per rule.

## Illustrative outputs (EXAMPLE, abbreviated)

- `/app/output/figures/figure_fig1.png` — 300 dpi raster (EXAMPLE).
- `/app/output/figures/figure_fig1.pdf` — vector, fonts embedded (EXAMPLE).
- `/app/output/figures/figure_fig1.caption.md` — caption with units, n per group, error-bar
  definition (SD), source and reproducibility note (EXAMPLE).
- `/app/output/figures/figure_fig1.elements.json` — per-element value map (EXAMPLE).
- `/app/output/result.json` — case_id, status, sources, cleaning rules, figures, quality
  checks, anomalies, uncertainty, change log, code (EXAMPLE).
