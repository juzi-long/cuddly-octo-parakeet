# Field dictionary

## Case fields

| Field | Meaning | Use |
|---|---|---|
| `case_id` | Stable identifier for this input case | copied to result |
| `group_column` / `group` | Categorical grouping variable | group summaries and tests |
| `target` / `target_column` | Response variable | label semantic OLS target |
| `column_map` | Source-to-normalized column names | future field alignment |
| `output_contract` | Required result keys or schema | dynamic result fill |
| `notes` | Case-specific caveats | inspect, never fabricate around them |

## Result fields

| Field | Meaning |
|---|---|
| `status` | `success`, `partial`, `failed`, or `stuck` |
| `main_result` | Contract envelope, primary source and numeric answer |
| `evidence.tables` | Per-source table profile, cleaning audit, tests and artifacts |
| `evidence.databases` | Read-only SQLite table inventory and sample rows |
| `quality_checks` | Explicit row accounting, missingness and test coverage checks |
| `uncertainty` | Unresolved scientific uncertainty; empty means none explicitly identified |
| `exceptions` | Concrete failures with source and message |
| `limitations` | Bounds on what the completed analysis can support |
| `workflow` | Ordered discover/import/clean/analyze/visualize/report status |
| `change_log` | What the run changed in its evaluation artifacts |
| `provenance.json` | Input/report/result SHA-256 and runtime versions |

## Missing and outlier policy

Missing cells are retained by default and counted by column. Numeric summaries use
pairwise complete observations. IQR outliers are counted, not deleted. Exact
duplicate rows are counted and a de-duplicated variant is written separately; the
primary analysis keeps every source row so results match the published snapshot.
A case-specific policy is written into the case/task and reflected in the run
record; the skill does not silently change the primary row count.
