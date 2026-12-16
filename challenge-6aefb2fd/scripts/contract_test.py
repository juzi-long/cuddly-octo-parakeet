#!/usr/bin/env python3
"""Verify that declared contract paths are populated from actual results."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="scientific-skill-contract-"))
    input_dir = root / "input"
    output_dir = root / "output"
    input_dir.mkdir()
    (input_dir / "data.csv").write_text("Arm,Measure,Other\nA,1,2\nA,2,4\nB,3,7\nB,4,9\n", encoding="utf-8")
    contract = {
        "required_fields": [
            "case_id",
            "status",
            "main_result",
            "evidence",
            "uncertainty",
            "limitations",
            "exceptions",
            "quality_checks",
            "regression",
            "correlations",
            "row_count",
            "duplicate_count",
            "mean_value",
            "group_p_value",
            "value_correlation",
        ]
    }
    (input_dir / "case.json").write_text(json.dumps({"case_id": "contract-1", "group_column": "group", "target": "value", "column_map": {"Arm": "group", "Measure": "value"}, "output_contract": contract}), encoding="utf-8")
    env = dict(os.environ)
    env["PLAYGROUND_WORK"] = str(root / "work")
    env["MPLCONFIGDIR"] = str(root / "matplotlib-cache")
    completed = subprocess.run([sys.executable, str(HERE / "analyze.py"), "--input", str(input_dir), "--output", str(output_dir)], env=env, text=True, capture_output=True)
    print(completed.stdout)
    if completed.stderr:
        print(completed.stderr, file=sys.stderr)
    result = json.loads((output_dir / "result.json").read_text(encoding="utf-8"))
    checks = {
        "exit": completed.returncode == 0,
        "all_contract_keys_present": all(key in result for key in contract["required_fields"]),
        "case_id": result.get("case_id") == "contract-1",
        "column_map_applied": result.get("main_result", {}).get("summary", {}).get("selected_group_column") == "group",
        "semantic_row_count": result.get("row_count") == 4,
        "semantic_mean_value": isinstance(result.get("mean_value"), (int, float)),
        "semantic_p_value": isinstance(result.get("group_p_value"), (int, float)),
        "report_exists": (output_dir / "report.md").exists(),
        "provenance_exists": (output_dir / "provenance.json").exists(),
    }
    print(json.dumps({"checks": checks, "all_passed": all(checks.values())}, indent=2))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
