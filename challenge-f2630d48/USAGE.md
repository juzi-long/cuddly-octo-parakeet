# Usage

## Runtime paths

The evaluator installs this Skill at `/skills/weekly-skill`. Inputs are read from
`/input`, scratch output goes to `/app/work`, and final artifacts go to
`/app/output`.

## 1. Build the text ledger

```bash
python /skills/weekly-skill/scripts/label_plan.py \
  --input /input \
  --output /app/work/plan
```

This writes:

- `/app/work/plan/label_plan.json`: case identity, input hashes, language mode,
  font rules, contract fields and stable target-text records.
- `/app/work/plan/image_prompt.txt`: a constrained model prompt containing the
  exact replacement pairs and edit invariants.

Use the source image from `label_plan.json` as the image editor's input. Read the
prompt and edit only the specified labels. Do not translate text that is not in the
supplied ledger.

## 2. Render and inspect

Place the edited image under `/app/output` with the path required by the case
contract. Read `output_contract` from the case, not from a hard-coded guess. The
public examples in this challenge use `figure.png` and `labels_check.json`.

Open the revised image and compare it with the original at full resolution. Check
all approved text, language mode, line breaks, symbols, units and collisions. Also
check arrows, node counts, colors and other non-target shapes. Update the plan's
`status`, `observed_text` and `confidence` fields only where visual evidence exists.

## 3. Verify

```bash
python /skills/weekly-skill/scripts/verify_labels.py \
  --input /input \
  --output /app/output \
  --plan /app/work/plan/label_plan.json
```

The verifier writes the contract-required label check, `result.json` and
`report.md`. It checks image dimensions, JSON structure, contract field population
and changes outside declared bboxes. It cannot OCR the final image, so it does not
upgrade an unverified label to `verified`.

## 4. Package check

For local authoring only:

```bash
python scripts/validate_package.py .
python -m unittest discover -s tests -v
```

The submitted package contains text resources only. Runtime PNGs are outputs from
the evaluator and are not embedded in the Skill package.

## Input JSON examples

`terms.json` may contain:

```json
{
  "replacements": [
    {
      "id": "label-a",
      "source": "MAP",
      "target": {"zh": "地图", "en": "MAP"},
      "location": {"bbox": [40, 60, 190, 105], "object_id": "node-a"}
    }
  ]
}
```

A bilingual target map is rendered as the supplied pair. An English-only case
should provide a string target or only the requested language. If no target is
given, keep the source wording and report it as unresolved.

## Requirements and fallbacks

- Python 3.10+ for the scripts.
- Pillow is optional for image-dimension and pixel comparison. Without it, the
  verifier records a limitation instead of claiming a visual check.
- The image-editing capability is supplied by the harness. The Skill does not
  bundle a bitmap or API key.
- Missing image, missing wording, ambiguous location and missing visual inspection
  lead to `partial` or `unresolved`, not fabricated success.

