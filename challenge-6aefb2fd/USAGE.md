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

The main analysis **retains every source row**, because the fixed cases are
published snapshots (Concrete 1030, Iris 150, Wine 178) whose expected values are
computed on the full data. Duplicate rows are counted and a de-duplicated variant
is written to `data/deduplicated_variant_*.csv`; the primary result is never
silently reduced. Missing values are retained and reported; numeric summaries and
tests use pairwise complete observations. IQR outliers are counted, not deleted.
Pass `--deduplicate` only when the case explicitly asks to drop duplicates from
the main result.

## Entrypoints

| Script | Purpose |
|---|---|
| `scripts/run.py` | Recommended entry: pandas engine, automatic standard-library fallback |
| `scripts/analyze.py` | Full pandas engine (richer matplotlib figures) |
| `scripts/analyze_stdlib.py` | Zero-dependency engine: CSV/TSV/DATA/JSON/SQLite, own PNG writer |
| `scripts/inspect_inputs.py` | Schema/keys/groups/numeric-column inventory before analysis |
| `scripts/build_multitable.py` | Cross-table field mapping, join key, matched/unmatched rows |
| `scripts/sqlite_query.py` | Read-only SQLite schema inspection and SELECT queries |
| `scripts/benchmark_compare.py` | Same-input baseline vs Skill comparison (coverage, tests, figures) |
| `scripts/query_analysis.py` | Declarative answers to explicit case questions (mean/group/corr/filter) |

```bash
python /skills/weekly-skill/scripts/run.py --input /input --output /app/output
```

Prove the gain on the actual input rather than asserting it:

```bash
python /skills/weekly-skill/scripts/benchmark_compare.py /input > /app/output/comparison.json
```

### Raw and headerless files

`.data` and `.dat` are accepted. If a file has no header row (e.g.
`bezdekIris.data`), the reader detects that the first line is numeric, assigns
canonical column names, and keeps all rows. `case.json` may override this with
`columns`/`field_names` or `header: true|false`.

### Regression tests

```bash
python scripts/raw_input_test.py     # .data / .dat / .csv headerless handling
python scripts/sqlite_input_test.py  # SQLite-only case produces a full result
python scripts/query_analysis.py --input examples/input --output /tmp/qa.json  # explicit questions
```

## Dependencies

Python 3.10+ is the only hard requirement. The standard-library engine handles
CSV/TSV/JSON/SQLite and writes real PNGs, so the Skill still produces a complete
result when pandas/numpy/matplotlib are absent. pandas + numpy + matplotlib give
richer figures and are tried first automatically. Excel needs `openpyxl` for
`.xlsx` and `python-calamine` and/or `xlrd` for `.xls`; if those are missing,
convert the sheet to CSV and the standard engine still runs.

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
4. Clean whitespace, coerce numeric-looking fields, count duplicate rows and
   write a de-duplicated variant separately, and preserve an audit trail for
   every row change without reducing the primary row count.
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
