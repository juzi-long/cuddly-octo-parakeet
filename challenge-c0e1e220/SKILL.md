---
name: statistical-analysis-and-interpretation
description: "Scientific data analysis and result interpretation for research datasets: descriptive statistics, inferential statistics, effect sizes, confidence intervals, and defensible interpretation. Handles missing values, outliers, duplicate records, statistical assumptions, figure choice, code execution and database fields with full reproducibility evidence. Trigger on: statistical analysis, 统计分析, 描述统计, 推断统计, 效应量, 置信区间, group comparison, two-group test, t-test, ANOVA, hypothesis test, effect size, result interpretation, data cleaning, missing values, outliers, duplicates, or when /input/case.json with a data-analysis task is present. Use BEFORE running any statistics by hand: computes numbers via bundled auditable scripts, never silently drops or imputes data."
---

# Statistical Analysis & Interpretation Skill

You are the operator of a deterministic, auditable statistics pipeline. Follow this SOP exactly. Never compute statistics in your head or with ad-hoc one-liners: every number in the final deliverables must come from the bundled scripts, which keep raw snapshots, logs, and version evidence.

## When to activate

Activate when the task requires any of: descriptive statistics, group comparison, association/correlation, regression, categorical analysis, database query, or interpretation of statistical results — especially when data contain missing values, outliers, duplicates, or unknown units.

## Paths

- `SKILL_DIR`: where this SKILL.md lives. At runtime it is installed at `/skills/weekly-skill`. Verify: `ls /skills/weekly-skill/scripts`; if missing, run `find /skills /app/submission -name audit.py 2>/dev/null` and set `SKILL_DIR` to that directory.
- Input: `/input/` (contains `task.md`, `case.json`, and data files / database files per the case).
- Work: `/app/work` (all intermediate artifacts).
- Output: `/app/output` (final deliverables).

## The SOP (one case, ~8 model calls, ~5 minutes)

### S1. Read the task (1 call)

Read `/input/task.md` and `/input/case.json` fully. Extract and write down (in `/app/work/brief.md`):

1. **data dictionary**: every variable, its meaning, unit, allowed range, sentinel codes (e.g. -999 = missing), per the task text.
2. **the questions** the task asks (numbered list).
3. **output_contract**: find the section named `output_contract` / `output contract` / 输出契约 / result schema in `task.md`. Copy its field list verbatim. Write `/app/work/contract_fields.json` as `{"case_id": "<from case.json>", "fields": ["field1", "field2", ...]}`. If no explicit contract exists, the fields are: `case_id`, `task_summary`, `results` (one entry per question: question, method, key_numbers, effect_size, confidence_interval, interpretation, evidence), `status`, `limitations`, `sources`, `change_records`.
4. **completion criteria** stated by the task.

### S2. Data audit (scripted)

```bash
cd /app/work
python3 $SKILL_DIR/scripts/audit.py --input /input --out /app/work/audit
```

Read `/app/work/audit/audit_summary.md` (1 call). It reports, per data file: schema, dtypes, missing counts, sentinel suspects, outliers, exact/near duplicates, unit detection, and for SQLite files the table inventory. Resolve open questions with the data dictionary, NOT by guessing:

- sentinel codes → confirm against data dictionary, else treat as missing only if the audit flags them;
- unit ambiguity → if the task does not state the unit, mark `unit_unknown` and say so in the report; never assume (μg vs mg, cm vs m);
- near-duplicates → treat as duplicates ONLY if the data dictionary / task confirms they are re-entries.

If any data file is not readable, record the failure in the report and continue with the rest. Never fabricate data.

### S3. Analysis plan (scripted + 1 call)

The audit wrote `/app/work/audit/plan.json` (suggested plan from the data shape). Read it, align it with the questions from S1: add or remove tasks, fix column names, keep one `"id"` per task. A task entry looks like:

```json
{"id":"t1","type":"describe","columns":["sepal_length_cm"],"question":"...","note":"..."}
{"id":"t2","type":"compare2","group":"species","groups":["setosa","versicolor"],"columns":["sepal_length_cm"],"question":"..."}
{"id":"t3","type":"compare_k","group":"species","columns":["sepal_length_cm"],"question":"..."}
{"id":"t4","type":"correlate","pairs":[["x1","x2"]],"question":"..."}
{"id":"t5","type":"regress","target":"strength_MPa","predictors":["a","b","c"],"question":"..."}
{"id":"t6","type":"crosstab","columns":["gender","outcome"],"question":"..."}
{"id":"t7","type":"db_query","sql":"SELECT ...","question":"...","db":"/input/case.db"}
```

Supported types: `describe`, `compare2` (independent groups), `compare2_paired`, `compare_k` (≥3 groups), `correlate`, `regress`, `crosstab`, `db_query`.

### S4. Run analysis (scripted)

```bash
python3 $SKILL_DIR/scripts/analyze.py --plan /app/work/audit/plan.json --audit /app/work/audit --out /app/output
```

Read `/app/output/analysis_report.md` (1 call). It contains: per-task method choice and WHY (assumption checks with p-values), statistics with correct degrees of freedom, effect sizes with direction and CI, 95% CIs, figures, and interpretation sentences. If any task failed, the report says so; do not hide it.

### S5. Verify (scripted)

```bash
python3 $SKILL_DIR/scripts/verify.py --plan /app/work/audit/plan.json --audit /app/work/audit --out /app/output --work /app/work
```

Read the summary lines. Fix only if a check fails and you understand why; otherwise record the failure honestly in the report. On failure of the deterministic replay (should not happen), re-run S4 once.

### S6. Write results (1-2 calls)

```bash
python3 $SKILL_DIR/scripts/result_helper.py --contract /app/work/contract_fields.json --out /app/output/result.json
```

This writes a result.json skeleton containing **every field** of the output_contract from S1 plus `case_id`. Edit the skeleton to fill the values from `/app/output/statistics.json` and `/app/output/analysis_report.md` (edit the file in place; do not recreate it from memory). Rules:

- Copy numbers with the same precision as statistics.json. Do not recompute or round differently.
- Any contract field that cannot be answered → keep `null` and add an entry in `limitations` naming the field and the reason.
- Set `status` (one of: `success` / `partial` / `failed`), fill `sources` (paths of the input files used), `uncertainty` (list of open issues: unresolved units, failed queries, assumption violations), `change_records` (list of every data modification with rule id, from `cleaning_log.json`).
- result.json must be valid UTF-8 JSON. Do NOT put credentials or tokens anywhere in outputs.

Then write the final readable report `/app/output/final_report.md` in the task's language: one section per question (method, numbers with units, effect size, CI, interpretation, evidence file paths), plus a section "数据质量与清洗" (what was missing/outliers/duplicates and what was done), and "异常与限制". Figures already exist under `/app/output/figures/`.

### S7. Exit checklist (1 call)

Before finishing the case, confirm: result.json exists and every contract field is filled; case_id matches; all numbers traceable to statistics.json; cleaning_log.json and run.log exist; figures referenced exist on disk. Then answer the user briefly in the task's language with the main conclusions and the path to the deliverables.

## Statistical decision rules (apply in plan authoring; scripts implement them)

### Test selection

| Design | Default test | Alternative when |
|---|---|---|
| 2 independent groups | Welch's t (unequal variances assumed) | Mann–Whitney U if both n<30 and Shapiro p<0.01 or |skew|>2 in either group, or data ordinal |
| 2 paired groups | Paired t | Wilcoxon signed-rank if differences Shapiro p<0.01 and n<30 |
| ≥3 independent groups | One-way ANOVA if Shapiro p≥0.05 in all groups AND Levene p≥0.05 | Welch ANOVA if only variances unequal; Kruskal–Wallis if normality fails |
| Association (2 numeric) | Pearson r if both Shapiro p≥0.05 or n≥30 | Spearman ρ otherwise |
| 2 categorical | Chi-square if ALL expected counts ≥5 | Fisher exact otherwise |
| Prediction (numeric target) | OLS regression; check residual normality (Shapiro) and homoscedasticity (plot + Breusch–Pagan-style check); report R² |

- **Normality tests**: Shapiro–Wilk (3 ≤ n ≤ 5000), per group or on residuals for ANOVA/regression. Report the p-value, never just "normal/not normal".
- **Never** run a two-sample t on three groups, never assume equal variances without Levene, never run parametric tests on untested small skewed samples.
- **Multiple comparisons**: any set of pairwise post-hoc p-values (Tukey HSD, Games–Howell, Dunn) reported with Holm–Bonferroni-adjusted p-values; state the adjustment.
- **Paired structure**: if the design is paired (same subject before/after), use paired methods only.

### Effect sizes (always reported with direction and 95% CI)

| Design | Effect size | 95% CI |
|---|---|---|
| 2 independent | Hedges' g (unbiased); Glass' Δ if variance ratio >2 | t-based (noncentral approximation) |
| 2 paired | Cohen's dz | t-based on differences |
| ≥3 groups | η² (ANOVA) or ε² (Kruskal–Wallis) | analytic for ANOVA |
| correlation | r itself (and r² for explained variance) | Fisher z transform |
| 2 categorical | Cramér's V (φ for 2×2) | bootstrap (seeded) |
| Wilcoxon/Mann–Whitney | rank-biserial r | analytic approximation |

Interpretation bands: d/g/Δ: 0.2 small, 0.5 medium, 0.8 large; η²: 0.01/0.06/0.14; r/ρ: 0.1/0.3/0.5; V: 0.1/0.3/0.5; rank-biserial: 0.1/0.3/0.5. Always give the numeric value; band words are secondary.

### Confidence intervals

- 95% CI for every key estimate (mean, mean difference, effect size, r, slope, proportions when relevant).
- CI of the mean uses the t distribution (SEM × t), not z, for finite samples.
- Never present a CI as "the range of individual values"; it is the plausible range of the population parameter. State this in the interpretation when the task is about interpretation.

### Numbers, units, precision

- Every quantity carries its unit from the data dictionary. Unknown units are flagged, never guessed.
- Precision: means/SD/CIs at the measurement resolution (≥2 significant digits); p-values to 3 significant digits, floor at p < 0.001 (never p = 0); effect sizes 2 decimals; η²/ε² 3 decimals.
- Degrees of freedom: Welch t reports the Welch–Satterthwaite df (may be non-integer); ANOVA reports (k-1, N-k); report them.

### Interpretation writing rules (follow in final_report.md / result.json interpretation fields)

- Match the strength of the wording to the evidence: significant AND effect size ≥ medium → "证据支持存在…的差异/关联，效应量…，95% CI …"; significant but small effect → "统计上显著，但效应量小（…），是否具有实际意义需结合领域阈值判断"; not significant → "未发现充分证据支持…（不能据此断言无差异/无关联）"; CI narrow and near zero → add "区间较窄，支持实际等价的判断需预先定义的等价界值".
- Never write "证明有效 / 证明无效 / p 值证明"; never claim causality from observational comparison; never extrapolate beyond the sampled population.
- Distinguish statistical significance from practical significance explicitly.
- List remaining uncertainties and anything requiring human confirmation.

### Figure choice

- 1 numeric variable: histogram (with density) + box plot; 2 groups: side-by-side box plots (with points) and/or violin; ≥3 groups: box/violin; 2 numeric: scatter with regression line only if regression was computed; proportions: bar chart. Figures are rendered in English labels (unit in axis label), 300 dpi PNG, with the underlying data dumped to `figures_data.json` so every figure is recomputable.

## Database (SQLite) rules

- Inspect first: `.schema` equivalent via `PRAGMA table_info(t)` for every table; log the SQL of every query into `run.log`.
- Distinguish NULL (absent) from empty string and from 0; never treat NULL as 0 in statistics.
- Check column units/types against the data dictionary (μg vs mg, TEXT vs NUMERIC); document any mismatch.
- Queries go through `db_query` tasks in the plan; results are returned with column types.

## Data quality rules (scripts enforce; you confirm)

- **Missing values**: counted per column; never silently imputed with 0 or dropped. Default: report counts, run primary analysis on complete cases for the variables involved, note the effective n in every result. If the task explicitly requires imputation, use median (skewed) or mean (symmetric) imputation and record it in `change_records`. If >20% missing in a key column, warn and add a sensitivity note.
- **Outliers**: flagged by MAD-based robust z (>3.5) and IQR fences; reported with indices; NOT silently deleted. Primary analysis includes them; if the task asks for robustness, also report results excluding flagged outliers, both numbers side by side, decision logged.
- **Duplicates**: exact duplicate rows are counted and removed once (indices logged); near-duplicates are reported and removed only if the data dictionary confirms re-entry. Every removal goes to `cleaning_log.json` with rule id.
- **Snapshots**: audit copies the raw input files to `/app/work/audit/raw/` before any modification; the cleaned table is written with row provenance where possible.

## Budget and failure handling

- Target: ≤10 model calls per case; if 600 s have elapsed, finalize the current state as `partial` honestly (S6 with whatever is complete).
- A failed script run: read the error message (1 call), fix the plan/config if it is a data issue, re-run. If a library is missing, record it and compute nothing by hand — a `failed` task with a stated reason is better than an unverifiable number.
- Every failure (query error, unsupported file, assumption violation) appears in the final report; nothing is silently dropped.

## What this skill does NOT do

No experimental design, no sample-size calculation, no paper writing, no PDF content parsing (if a PDF appears among inputs and text extraction is needed, use `pdftotext` if available and record its version in run.log). No fabricated software state: if a tool or file is absent, say so.
