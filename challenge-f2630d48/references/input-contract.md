# Input Contract Discovery

Use this reference when the input layout is nested or the target labels are not
immediately obvious.

## Files to inspect

Start with `/input/case.json` and `task_file`. Read every existing file listed in
`input_files`. Common files are:

| File | Purpose |
|---|---|
| `original.png` or another image named by the case | edit target |
| `task.md` | human request, target labels, placement and language mode |
| `capability_scope.json` | allowed task scope and exclusions |
| `font_rules.json` | allowed font family, weights, minimum size and fallback |
| `terms.json`, `terms.csv`, `replacements.json` | confirmed wording pairs |

Text may be under a nested `case` object. A replacement may be shaped as a list of
`{from,to}`, a map of old-to-new strings, a bilingual map containing `zh` and `en`,
or a label record with `original`, `target`, `language`, `location` and `object_id`.
Preserve the original forms in the ledger as evidence.

## Wording precedence

Use confirmed case text first. Then use bilingual/terminology pairs. Then use
literal quoted text in `task.md`. Never translate or invent missing terms.

If the request says retain English, do not localize it just because the task prompt
is in Chinese. If it asks for bilingual output, include both supplied forms rather
than two separate output images.

## Target location

Prefer a bounding box, center point, connector endpoint, node ID or object ID from
the input. If only prose is supplied, map it to a unique visible object or label;
record the resolution method. Do not guess when two targets fit equally well.

## Missing inputs

Do not fabricate an original figure. If the image is missing, write a truthful
partial result naming the missing path. If the wording is missing, retain the
source text and report the unresolved ID.
