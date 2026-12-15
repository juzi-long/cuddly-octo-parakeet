# Result and Evidence Envelope

The case-specific `output_contract` is authoritative. Preserve all of its keys and
required fields; this document supplies stable fallback evidence and common field
names when the contract is unavailable or sparse.

## Stable fields

`result.json` always contains:

- `case_id`, `status` (`complete` or `partial`)
- `input_identity` with file paths and SHA-256 hashes
- `contract` with the received contract, declared fields, and population status
- `outputs` with produced SVG/PNG/style/mapping paths and their hashes
- `series` with per-figure dimensions, orientation, editable counts, and style
- `asset_mapping` with source-to-output object correspondences
- `style` with palette, fonts, strokes, background, and rendering details
- `quality_checks` with actual parse/render/text/topology checks
- `exceptions`, `limitations`, and `workflow`
- `report` pointing to `report.md`

## Common contract names

When declared, populate these aliases from observed data: `figures`, `figures_ok`,
`output_files`, `svgs`, `pngs`, `style_config`, `asset_map`, `mapping`,
`quality_checks`, `checks`, `summary`, `notes`, `errors`, and `limitations`.
Unknown fields remain present as `null` and are listed in
`contract.unpopulated_fields`; a key that is genuinely not applicable remains
`null`, not fabricated.

## Required outputs

An output field naming an SVG, PNG, JSON style configuration, mapping, or
`result.json` is required if it appears in the explicit contract. For each file,
record the actual relative path, SHA-256, and whether it was validated after the
final write. A preview PNG is required when the case asks for PNG output; use the
case-specified output path and otherwise use the same stem as the SVG.

The rendered PNG may be binary. The submitted Skill package itself remains
UTF-8 text only; generated runtime images are output artifacts, not embedded Skill
resources.
