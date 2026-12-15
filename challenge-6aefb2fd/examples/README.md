# Illustrative invocation example

This directory is an interface example, not an official fixed case or a claimed
benchmark result.

Input `case.json`:

```json
{
  "case_id": "illustrative-001",
  "group_column": "group",
  "target": "value",
  "output_contract": {
    "required_fields": ["case_id", "status", "main_result", "evidence", "quality_checks"]
  }
}
```

Input CSV:

```csv
sample,group,value
s1,control,1.2
s2,control,1.4
s3,treated,2.1
s4,treated,2.4
```

Run:

```bash
python ../scripts/analyze.py --input input --output output --case-id illustrative-001
```

Illustrative output excerpt:

```json
{
  "case_id": "illustrative-001",
  "status": "success",
  "main_result": {
    "main_result": {
      "rows_after_cleaning": 4,
      "group_summary": ["computed from these rows"],
      "statistical_tests": ["computed from these rows"]
    }
  }
}
```

The bracketed values are descriptions, not precomputed answers. The analyzer
must calculate the actual numbers from the supplied input.
