# Usage

This Skill operates on a figure-series case directory. It expects the runtime
case at `/input` and writes final artifacts to `/app/output`; local runs may pass
any input and output directory.

```bash
python scripts/figure_series.py --input /input --output /app/output
python scripts/verify_series.py --input /input --output /app/output
```

The Skill is installed at `/skills/weekly-skill`. The case ID is read from
`case.json` unless `--case-id` is supplied.

## Input shapes

The case typically provides editable SVGs under `inputs/series/`, plus optional
`style.json`, asset-mapping JSON, object SVGs, and `terms.csv`. Paths can be
relative to a nested case directory. An output contract may be a map, a schema,
a list, or a nested object; it is discovered from JSON and JSONL inputs.

## Outputs

- Editable SVGs under `figures/`, retaining source canvas and topology.
- PNG previews with the SVG stem when the renderer is available.
- `style.json` with resolved style decisions.
- `assets_map.json` with the mapping supplied or observed and source hashes.
- `result.json` with contract fields and evidence.
- `report.md` with observed outcomes and limitations.

The script does not invent missing source files, rewrite unapproved terminology,
or claim that a placeholder preview is a complete visual render. Use the verifier
to inspect output artifacts and warnings.
