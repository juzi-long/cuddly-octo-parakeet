# Requirements, environment and limits

## Runtime dependencies

The pipeline runs in the challenge runtime environment (Linux container with the
`scientific-python` tool and SQLite). Required packages:

| Package | Requirement | Purpose |
|---|---|---|
| Python | >= 3.9 | runtime |
| numpy | >= 1.24 | arrays, linear algebra |
| scipy | >= 1.10 | hypothesis tests, distributions |
| matplotlib | >= 3.7 | figures (Agg backend, no display needed) |
| sqlite3 | stdlib | SQLite inspection and queries |
| openpyxl (optional) | any recent | .xlsx input support |
| xlrd (optional) | any recent | legacy .xls input support |

No pandas, no statsmodels, no network access, no credentials are required.
If a required package is missing, the scripts exit with a clear error instead of
computing anything by hand; record the missing package in the final report.

## File inventory (submission package)

```
SKILL.md                 main skill (SOP + statistical decision rules)
SUBMISSION.md            submission statement (好任务/好作品/好效果)
REQUIREMENTS.md          this file
GITHUB_URL.txt           public GitHub link of this work
examples/EXAMPLE.md      minimal call example (synthetic data, marked illustrative)
scripts/common.py        shared deterministic utilities
scripts/audit.py         S2 data audit + sentinel/id detection + plan suggestion + SQLite export
scripts/analyze.py       S4 deterministic analysis engine
scripts/verify.py        S5 replay + cross-check + bookkeeping + contract + result-consistency (V6)
scripts/report.py        S6 deterministic result.json + final_report.md from statistics.json
scripts/result_helper.py (legacy) result.json skeleton helper, kept for compatibility
```

All files are UTF-8 text. The package respects the challenge limits: well under
50 text files, 500 KB per file, 2 MB total, no symlinks, no credentials.

## Determinism and reproducibility

- Single RNG seed (default 20251214) for the only randomized part (bootstrap
  CIs); everything else is closed-form.
- `verify.py` re-runs `analyze.py` in a fresh directory and requires
  byte-identical `statistics.json`, `figures_data.json` and PNGs (V2).
- Key statistics are recomputed by independent formulas and compared (V3).
- Row accounting is reconciled: raw = cleaned + duplicate-removed, and every
  analysis records n_used + n_missing_excluded (V4).
- Sentinel / missing codes (`-999/-9999/…`) are auto-detected and mapped to
  missing before any statistic (never fed into a mean or a test).
- Columns that are numeric except for a minority of unparseable cells are
  coerced to numeric (bad cells → missing); thousands separators and full-width
  digits are parsed; header detection scans several rows; categorical labels
  differing only by case/whitespace are canonicalised.
- Every SQLite table is exported (not just the first), empty tables are recorded
  and skipped, and per-table files are uniquely named.
- `report.py` copies numbers straight from `statistics.json` into `result.json`;
  V6 asserts every headline number matches, so nothing is hand-typed.
- Every run records python/numpy/scipy/matplotlib versions, script SHA-256 and
  plan SHA-256 in `versions.txt` and `run.log`.

## Known limits and scope

- Descriptive statistics, two/multi-group comparisons (independent or paired),
  correlation, OLS regression, contingency tables, and read-only SQLite
  queries. Not covered: survival analysis, mixed models, time series,
  Bayesian models, experimental design, sample-size planning, paper writing.
- Outliers are flagged and reported, never silently deleted; the default
  primary analysis keeps them, and both variants can be reported on request.
- Missing values are excluded per analysis (complete-case for the variables
  involved) with the effective n reported; imputation happens only when the
  task explicitly requires it and is then logged as a change record.
- Units are taken from the data dictionary or detected from column/value
  patterns; unresolved units are reported as `unit_unknown`, never guessed.
- SQLite access is read-only (`mode=ro`); every query is logged.

## Maintenance

Bump the version note in `run.log` output when updating scripts; re-run
`verify.py` after any change to `common.py`/`analyze.py`. The scripts are
self-contained: the only import between them is `common` from the same
directory.
