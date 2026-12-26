---
name: scientific-figure-pipeline
description: >-
  Publication-quality scientific data visualization pipeline. Use whenever a task requires
  auditing and cleaning research data (CSV/TSV/Excel/SQLite), computing statistics, choosing
  chart types, or exporting verifiable figures. Enforces chart-selection rules, visual
  encoding standards, captions with units and error-bar definitions, colorblind-safe palettes,
  300 dpi PNG plus font-embedded PDF export, automated quality checks and a reproducibility
  record from raw data to final figure. Includes a single-command pipeline (all) and an
  optional skill-vs-naive comparison (compare) for verifiable gain evidence.
---

# scientific-figure-pipeline

A declarative, verifiable pipeline from raw research data to submission-ready figures.
You (the agent) read the case, choose what to plot, and write one JSON spec file; the
pipeline computes, renders, annotates, exports and verifies everything else.

## 1. When to use / not use

- **Use** when the case provides research data (tables, Excel, or SQLite databases) and asks
  for data cleaning, statistical analysis, figures, or database queries whose results must be
  re-verified.
- **Do not use** for image post-editing, experimental design, statistical method innovation,
  or paper writing. This skill produces figures and verifiable records, not prose.

## 2. Runtime contract (read once, follow exactly)

- Original input is `/input/case.json` and `/input/task.md`. **Read both fully first.** The
  case files are the source of truth; never assume dataset content from file names or labels.
- Material and artifacts are provided according to the topic. If the task mentions a PDF,
  parse the actual PDF; do not rely on labels about its content.
- Work under `/app/work` (create if missing). Final results and editable artifacts belong
  under `/app/output` (create if missing), including `result.json` with **case_id** and
  **every field of the output_contract** declared by the case, filled with real computed
  values.
- Be honest: status is one of `complete | partial | failed`, with reasons. Record missing
  data, anomalies, failed queries and unexplained results explicitly. Never silently modify
  data. Never fabricate missing software state, statistics, or scientific data. A partial
  result must identify its limits.
- Budget: **64 model requests, 900 seconds** total. Follow §10 strictly.
- All skill resources are text files under the directory that contains this SKILL.md.
  Call that directory `SKILL_DIR` (usually `/skills/weekly-skill`; verify with
  `ls "$SKILL_DIR/SKILL.md"`). Scripts live in `$SKILL_DIR/scripts/`.

## 3. Pipeline overview

```
audit  ->  stats  ->  suggest  ->  spec  ->  render  ->  qc  ->  compare (optional)  ->  result
```

`scripts/pipeline.py` implements every step. Each subcommand is idempotent, writes JSON plus
human-readable Markdown reports, and never mutates raw input files (a snapshot copy is kept
in `/app/work/snapshot/`).

One-command path (runs audit, stats, suggest, and — when a spec file exists — spec check,
render, qc, and result; add `--compare` for the baseline comparison):

```bash
python3 "$SKILL_DIR/scripts/pipeline.py" all --case /input/case.json --input-dir /input \
  --work /app/work --specs /app/work/figure_specs.json --out /app/output \
  --status complete --task-summary "one-paragraph summary" --compare
```

## 4. Step-by-step instructions

Run the commands below with `python3` (fall back to `python` if `python3` is missing).
All paths below use `$SKILL_DIR`, `/input`, `/app/work`, `/app/output`.

### Step 0 — Read the case
Read `/input/task.md` and `/input/case.json` completely. Extract: the analysis questions,
the data location fields, the data dictionary, and the `output_contract` (if present).
Record the case id. If `case.json` defines an `output_contract` object, copy its field
names — `result.json` must contain all of them.

### Step 1 — Audit the data
```bash
mkdir -p /app/work/snapshot /app/output
python3 "$SKILL_DIR/scripts/pipeline.py" audit --case /input/case.json --input-dir /input --work /app/work
```
Read `/app/work/audit_report.md`. It reports, per data source: format, encoding, rows,
columns, dtypes, missing counts, duplicate rows, constant columns, value ranges, outlier
flags and categorical cardinality, plus the cleaning rules applied to the working copy:

- exact-duplicate rows are removed from the working copy only (count logged; originals
  untouched in `snapshot/`);
- missing values are **never imputed**; they are counted and reported;
- outlier rows are flagged but **kept** (analysis runs on the full working copy);
- every applied rule is listed in `audit.json` with counts and justification.

When column names match the reference UCI dictionaries in `resources/data_dictionary.json`,
the report flags the match with units and column roles as **metadata hints only** — the
case-provided dictionary always wins on conflicts.

If a data source cannot be read (encoding, format, permission), the report records it as an
error with the reason; continue with the readable sources and set status `partial`.

### Step 2 — Statistics
```bash
python3 "$SKILL_DIR/scripts/pipeline.py" stats --case /input/case.json --input-dir /input --work /app/work
```
Read `/app/work/stats_report.md`. It contains descriptive statistics, per-group summaries
(n, mean, SD, SEM, 95% CI of the mean, median, IQR), Pearson and Spearman correlations
(pairwise-complete), skewness/kurtosis, and — when scipy is available — Shapiro-Wilk tests
and pairwise Welch t / Mann-Whitney U tests for group comparisons.

### Step 3 — Chart suggestions
```bash
python3 "$SKILL_DIR/scripts/pipeline.py" suggest --case /input/case.json --input-dir /input --work /app/work
```
Read `/app/work/chart_suggestions.md`: candidates per variable type and purpose with
rationale and cautions, generated by the rules in `resources/chart_rules.md`. Choose the
figures that answer the case questions. You are not required to plot everything.

### Step 4 — Write the figure specs
Write `/app/work/figure_specs.json` as `{"figures": [ ... ]}`, one object per figure.
Schema (see `resources/spec_schema.md`; print it with `spec --schema`):
required keys `figure_id`, `chart`, `data` (source name or table), `x`, `y`;
optional `groups`, `errors`, `scale`, `xlim`, `ylim`, `transform`, `palette`, `facet`,
`annotations`, `caption_summary`, `size`, `trend`, `bins`.

```bash
python3 "$SKILL_DIR/scripts/pipeline.py" spec --check --specs /app/work/figure_specs.json
```
Fix any validation errors before rendering. Supported chart types: `scatter`, `line`,
`bar` (vertical), `hbar`, `box`, `violin`, `strip`, `hist`, `pie`, `heatmap`.

### Step 5 — Render
```bash
python3 "$SKILL_DIR/scripts/pipeline.py" render --specs /app/work/figure_specs.json \
  --case /input/case.json --input-dir /input --work /app/work --out /app/output
```
Per figure this writes `figure_<id>.png` (300 dpi), `figure_<id>.pdf` (fonts embedded),
`figure_<id>.caption.md` (standalone caption), and `figure_<id>.elements.json`
(per-element mapping of every plotted value to source columns — for independent
re-verification). The renderer enforces the encoding rules (zero baseline for bars,
positive data for log axes, palette capacity, minimum font sizes).

### Step 6 — Quality checks
```bash
python3 "$SKILL_DIR/scripts/pipeline.py" qc --specs /app/work/figure_specs.json \
  --case /input/case.json --input-dir /input --work /app/work --out /app/output
```
Read `/app/work/qc_report.md`. Hard failures (e.g. PNG below 300 dpi, missing caption,
bar without zero baseline, figure values inconsistent with the source data) must be fixed
by editing the specs and re-rendering, at most 2 iterations (§10). Warnings (e.g. missing
CJK font, outlier count) are recorded and do not require re-rendering.

### Step 6b — Optional: verifiable baseline comparison (`compare`)
```bash
python3 "$SKILL_DIR/scripts/pipeline.py" compare --specs /app/work/figure_specs.json \
  --case /input/case.json --input-dir /input --work /app/work --out /app/output
```
Runs the Skill path and a naive default-matplotlib path on the **same data and the same
specs**, then writes `comparison/comparison_report.{json,md}`: per-rule coverage (>=300 dpi,
caption with n+source, embedded-font PDF, deterministic re-render, per-element value map)
for both paths, computed from the produced files. The naive path is a deterministic stand-in
for a typical unaided-agent attempt (no caption, 100 dpi, no element map, not deterministic),
not a replay of a named model; the report states this limitation. Run it only when the
budget allows; it changes no deliverable.

### Step 7 — Assemble result.json
```bash
python3 "$SKILL_DIR/scripts/pipeline.py" result --case /input/case.json --input-dir /input \
  --work /app/work --out /app/output --status complete
```
This writes `/app/output/result.json` containing: `case_id`, `status`, `task_summary`,
`sources` (paths, rows, columns, SHA-256), `cleaning_rules`, `stats_file`, `figures`
(list of ids, paths, captions, element maps), `quality_checks`, `anomalies`,
`uncertainty`, `change_log`, `code`, plus **every output_contract field** from the case
(mirrored at the top level). Also copies the pipeline script, specs, audit/stats/qc
reports and a `run.log` into `/app/output/code/` so the whole chain can be re-run and
re-checked by a third party. Use `--status partial` (with reasons appended) if any step
failed or any contract field could not be computed.

## 5. Chart selection rules (summary)

Full decision matrix and anti-patterns: `resources/chart_rules.md`. Hard rules:

- One continuous variable, distribution: `hist` (bins `auto`); add `box` when skew matters.
- Continuous vs categorical (group comparison): `box` (n>=8 per group) or `strip`
  (small n, jittered). **Never** a bar chart of raw values.
- Continuous vs continuous (relationship): `scatter`; `trend: ols` only with the fitted
  equation and r stated in the figure and caption.
- Time series (trend over ordered x): `line` with markers, x sorted. **Never** parallel bars.
- Counts/composition of one categorical variable: `bar` (counts); `pie` only when slices
  <= 6 **and** the values are parts of a single whole, labeled with percentages.
- Aggregated means: `bar` with error bars; the error definition (SD/SEM/95% CI) is mandatory.
- Correlation matrix: `heatmap` with annotated r values, diverging colormap fixed to
  [-1, 1], pairwise-complete n stated in the caption.
- **Never**: pie for unordered comparison; dual y-axes (use faceting, inset, or ratios);
  truncated bar baselines; log axes for data with zeros or negatives; >8 distinct hues;
  jet/rainbow palettes; error bars without a stated definition; figures without units,
  caption, or source.

## 6. Encoding rules

- Position/length for magnitudes; color/shape only for categorical identity (<=8 levels).
- Palette: Okabe-Ito (colorblind-safe, grayscale-distinguishable), enforced by the renderer.
- Faceting: use `facet` (small multiples with shared axes and panel letters a, b, c…)
  instead of overloading one panel.
- Log transform only via `scale: {x|y: log}` or `transform: log10` when all plotted values
  are > 0 and span multiple orders of magnitude; the caption states the log scale.
- Axis labels always include units: `"label": "Strength", "unit": "MPa"` renders
  "Strength (MPa)"; if the source provides no unit, set `unit: null` and the caption says
  "units: not specified in the source".

## 7. Captions

Template and requirements: `resources/captions.md`. Every caption must contain: panel
letters (for faceted figures), what is plotted with units, sample sizes (total and per
group), error-bar definition, whisker definition, statistical tests with p-values,
encoding description, palette note, source file/table, and the reproducibility command.
The caption must be understandable without the paper body.

## 8. Publication-grade export

Specs: `resources/export_specs.md`. Enforced by the renderer: 300 dpi PNG; PDF with
embedded fonts (`pdf.fonttype=42`); figure width presets `single` = 89 mm (default),
`double` = 183 mm, `report` = 160 mm; base font 9 pt, ticks/legend 8 pt, minimum 7 pt;
line widths >= 0.5 pt; deterministic output (same data + spec -> byte-identical PNG,
verified by `qc`).

## 9. Quality checks

Automated checks in `qc` plus the manual checklist in `resources/quality_checks.md`
(use when you can view images; otherwise rely on the automated numeric checks). The
automated checks cover: file existence and formats; PNG dpi; PDF font embedding;
caption completeness; zero baseline for bars; palette capacity; plotted values vs
source-data consistency (recomputed means/SDs/CIs, counts, ranges); silent-NaN audit;
and deterministic re-rendering (SHA-256 equality).

## 10. Budget discipline (64 requests / 900 s)

- Prefer the single `all` call (it runs every step once); use the subcommands individually
  only when iterating on a spec. Do not re-run `audit`/`stats`/`suggest` unless the inputs
  changed. `compare` is optional and costs extra renders (one per figure + one naive).
- Fix figure problems by editing `/app/work/figure_specs.json`, never by editing the
  pipeline script.
- Allow at most 2 render+fix iterations in total; then record remaining issues in
  `anomalies` and set the corresponding contract field to the best available value.
- Save `result.json` early (status `partial`) after Step 1, and refresh it after Step 7.
- Do not open images with tools that cost many tokens; rely on `qc` and the element maps.

## 11. Exception handling

| Situation | Action |
|---|---|
| Data file missing / unreadable | Record in anomalies; run on remaining sources; status `partial`. |
| Unknown encoding | The loader tries UTF-8 -> GB18030 -> cp1252 -> latin-1 and records the winner. |
| All-NaN column | Excluded from analysis; reported by name. |
| Duplicate rows | Removed in working copy only; count reported. |
| Outliers | Kept; flagged with values; a sensitivity note goes into `uncertainty`. |
| > 12 categories | Lumping is NOT automatic; choose top categories yourself in the spec or facet; renderer warns. |
| n < 3 per group | No error bars; group reported with n and a caution in `uncertainty`. |
| SQLite database | All non-internal tables are listed with schemas; load by table name in `data`. |
| Chinese column names | Preserved. If a CJK font is unavailable, labels fall back to ASCII column aliases and the substitution is recorded in the caption and elements map; captions remain full text. |
| scipy missing | Parametric CIs fall back to the normal approximation (recorded); Shapiro-Wilk and pairwise tests are skipped and recorded. |
| Export failure (disk/permission) | Captured, reported in anomalies; retry once with a different output path under /app/output. |
| Report/spec JSON sitting next to the data files | The directory scan only auto-ingests tabular/structured suffixes (.csv/.tsv/.xlsx/.sqlite/.parquet...); .json/.jsonl are ingested only when named in case.json, so specs and reports are never mistaken for data. |
| Group with n < 3 | No error bar is drawn (`half: null`, `small_n_no_error_bar: true`); the caption says so and a warning is recorded. |
| Object-valued cells in a text column | Serialized to canonical strings before duplicate detection so pandas never raises unhashable-type errors. |

## 12. Default result.json schema

When the case declares no explicit contract, `result.json` contains:

```json
{
  "case_id": "<from case.json>",
  "status": "complete|partial|failed",
  "task_summary": "<one paragraph>",
  "sources": [{"path": "...", "format": "csv", "rows": 1030, "columns": 9, "sha256": "..."}],
  "cleaning_rules": [{"rule": "...", "applied_count": 0, "justification": "...", "reversible": true}],
  "stats_file": "/app/output/code/stats.json",
  "figures": [{"id": "fig1", "png": "...", "pdf": "...", "caption": "...", "elements": "..."}],
  "quality_checks": {"passed": [], "warnings": [], "failed": []},
  "anomalies": [],
  "uncertainty": [],
  "change_log": [],
  "code": ["/app/output/code/pipeline.py", "..."]
}
```

If `case.json` (or `task.md`) declares an `output_contract`, **all its field names appear
at the top level of result.json**, filled with real values; a field with no computable
source is set to `null` and the reason is recorded in `anomalies`.

## 13. Minimal example

A complete synthetic two-group example (input -> commands -> spec -> outputs), with the
output clearly marked as an illustrative example: `examples/minimal_example.md`.

## 14. Version

- **1.2.0** (current): `result.json` now populates `uncertainty` and `change_log` (they were
  empty lists in 1.0/1.1). `uncertainty` is derived from this run's own numbers: interval
  meaning (95% CI of the mean, not a prediction range), Shapiro-Wilk non-normal columns,
  duplicate/missing/outlier handling and what it could bias, small-n groups (n<3), pairwise
  tests with p>=0.05, association != causation, plus any QC/render warnings. `change_log`
  records snapshot hashes, every cleaning rule applied with its count, the statistics and
  renders actually computed, and QC pass/warn/fail counts. Both are deterministic and
  re-derivable from `code/*.json` (audit.json, stats.json, qc_report.json,
  render_report.json) — nothing is typed by hand.
- 1.1.0: `all --compare` single-command path; `compare` subcommand (skill vs naive baseline on
  identical data+specs, report with limitations); n < 3 groups draw no error bars (§11);
  work/output directories are excluded from the data scan (a byte-identical data source is
  never loaded twice, e.g. an input plus its snapshot copy); tool-generated JSON is never
  auto-ingested as data; robust to pandas 3 string dtypes and object-valued cells; CJK labels
  verified end-to-end (SimHei).
- 1.0.0: first complete pipeline (audit, stats, suggest, spec, render, qc, result).
