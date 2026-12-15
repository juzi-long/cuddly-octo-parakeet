# Usage and method notes

## Purpose and boundary

This Skill converts a supplied scientific tabular case into an auditable
analysis run. It is intended for ordinary observational tables, grouped
measurements, and SQLite snapshots. It does not identify a molecule from a name,
simulate a physical system, or recover values that were not supplied. A large or
domain-specific model may be required for those tasks, and that requirement must
be reported as a limitation.

## Inputs

- `/input/case.json`: case identity, optional group/target/column-map hints, and
  an optional `output_contract`.
- `/input/task.md`: the case-specific request and definitions.
- One or more `.csv`, `.tsv`, `.xlsx`, `.xls`, `.json`, `.jsonl`, `.parquet`, or
  `.sqlite`/`.sqlite3`/`.db` files. The analyzer reads the actual files rather
  than assuming values from a filename.
- Optional data dictionary, `output_contract.json`, `output-contract.json`, or
  case fields with the same information.

## Outputs

All paths are configurable with `--input` and `--output`:

```text
/app/output/result.json          structured answer and evidence envelope
/app/output/report.md            narrative report generated from result.json
/app/output/provenance.json      input/report/result hashes and runtime versions
/app/output/analysis.log         same result as JSON, useful for inspection
/app/output/data/*.csv           cleaned tables, regression predictions
/app/output/figures/*.png        grouped boxes and regression diagnostics
```

The stable envelope always includes `case_id`, `status`, `input_identity`,
`contract`, `main_result`, `evidence`, `uncertainty`, `exceptions`,
`limitations`, `quality_checks`, `workflow`, `change_log`, and `runtime`.
Contract-declared keys are copied from those actual values where a matching
meaning exists.

## Run

```bash
python /skills/weekly-skill/scripts/analyze.py --input /input --output /app/output
```

Typical options:

```bash
python /skills/weekly-skill/scripts/analyze.py --input /input --output /app/output --case-id CASE-42
python /skills/weekly-skill/scripts/analyze.py --input /input --output /app/output --no-plot
python /skills/weekly-skill/scripts/analyze.py --input /input --output /app/output --contract /input/output_contract.json

For local authoring, replace `/skills/weekly-skill` with `/app/submission` or
the directory containing this file.
```

`--deduplicate` is enabled by default. Exact duplicate rows are removed and the
number removed is recorded. Missing values are retained and reported; numeric
summaries and tests use pairwise complete observations. IQR outliers are counted
but not silently deleted.

## Dependencies

Required for full functionality: Python 3.10+, pandas, numpy, matplotlib. For
Excel, use `openpyxl` for `.xlsx`, `python-calamine` and/or `xlrd` for `.xls`.
SQLite uses Python's standard library. Statistical inference and plotting have
explicit error paths instead of silently changing the answer.

Recommended installation:

```bash
python -m pip install pandas numpy matplotlib openpyxl python-calamine xlrd
```

Pin the versions in the evaluation environment when exact numerical
reproduction is required. The runtime versions are recorded in
`provenance.json`.

## Method

1. Discover and hash every input file; read the case/contract.
2. Parse tabular files and SQLite tables. Read-only SQLite access prevents
   accidental mutation.
3. Profile types, missingness, duplicates, ranges, and IQR outlier counts.
4. Clean whitespace, coerce numeric-looking fields, remove exact duplicates,
   and preserve an audit trail for every row change.
5. Select groups and numeric fields from explicit case hints, task wording, and
   field semantics. Never turn an identifier into a measurement.
6. Run group summaries and an appropriate two-group or multi-group test with
   effect/premise notes and BH correction where multiple variables are tested.
7. Run Pearson/Spearman correlations and a complete-case OLS association model.
   Report coefficient uncertainty when estimable and explicitly avoid causal
   or out-of-sample claims.
8. Generate figures from the cleaned frame, then a Markdown report from the
   resulting JSON and artifact paths.
9. Write quality checks, exceptions, limitations, hashes, and change records.

## Failure behavior

| Input/condition | Behavior |
|---|---|
| Empty directory | `partial`; no fabricated result; limitation recorded |
| Empty CSV | `partial`; zero-row limitation recorded |
| Missing requested column | field is not fabricated; explicit status/exception |
| Unreadable `xls`/`xlsx` | exception recorded; other sources continue |
| Corrupt SQLite | `sqlite_failure`/`sqlite_analysis_failure` recorded |
| Optional plotting failure | JSON/cleaned data remain; failure recorded |
| Fewer than two numeric fields | regression marked `not_applicable` |
| Multiple comparisons | BH q-values added to eligible tests |

## Reproduction checks

```bash
python scripts/smoke_test.py ./smoke-run
python scripts/edge_test.py
python scripts/contract_test.py
python scripts/check_png.py ./output/figures/*.png
```

The smoke test creates a synthetic input under a new temporary directory. It
does not submit or claim a score for a formal case.
