# Output Contract and Evidence

The case `output_contract` is authoritative. Preserve all declared keys in
`result.json` and populate them from actual run data.

## Stable fallback envelope

`result.json` contains:

- `case_id`
- `status`: `complete` or `partial`
- `language`
- `input_identity`: path, bytes and SHA-256 for every source
- `contract`: received fields and any unresolved fields
- `labels`: normalized source-to-target ledger
- `outputs`: actual output paths, dimensions, hashes and validation status
- `quality_checks`: dimensions, text plan, non-target comparison and notices
- `exceptions`, `limitations`, `workflow`, `report`

If the contract contains a path field, copy its exact relative path. The common
paths in this topic are `figure.png` and `labels_check.json`; do not create a
contract field with a guessed name when the case already gives one.

## Labels check

`labels_check.json` must be JSON and should contain a schema/version, `case_id`,
language, item count, an `items` array and a summary. Each item carries its stable
ID, source/target text, location, language, `status` (`verified`, `unresolved` or
`not_applicable`), observed text, confidence and evidence. An unresolved item must
be repeated in `limitations`; do not mark it verified without visual evidence.

## Honest completion

The verifier can prove file shape, image dimensions, hash binding and absence of
large changes outside the declared edit region. It cannot prove OCR accuracy.
Therefore exact-text status must be based on an actual image inspection. Never
claim a score or a check that was not performed.
