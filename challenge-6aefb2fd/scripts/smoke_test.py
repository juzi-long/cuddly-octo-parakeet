#!/usr/bin/env python3
"""Generate a deterministic synthetic case and verify the Skill output contract."""

from __future__ import annotations

import json
import math
import random
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else Path.cwd() / "smoke-run").resolve()
    if root.exists():
        shutil.rmtree(root)
    input_dir = root / "input"
    output_dir = root / "output"
    work_dir = root / "work"
    input_dir.mkdir(parents=True)
    random.seed(7)
    csv_path = input_dir / "measurements.csv"
    rows = ["sample,group,length,width,response"]
    for index in range(60):
        group = ("control", "treated", "high")[index % 3]
        length = round(random.gauss(10 + index % 3, 1.2), 3)
        width = round(random.gauss(4 + (index % 2), 0.5), 3)
        response = round(2.5 * length + 1.8 * width + (index % 3) * 0.5 + random.gauss(0, 0.8), 3)
        rows.append(f"s{index:03d},{group},{length},{width},{response}")
    rows.append(rows[1])
    csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    database = input_dir / "measurements.sqlite"
    conn = sqlite3.connect(database)
    conn.execute("create table observations (sample text, group_name text, length real, width real, response real)")
    conn.executemany(
        "insert into observations values (?, ?, ?, ?, ?)",
        [tuple(line.split(",")) for line in rows[1:]],
    )
    conn.commit()
    conn.close()
    case = {
        "case_id": "smoke-001",
        "group_column": "group",
        "target": "response",
        "output_contract": {
            "required_fields": [
                "case_id",
                "status",
                "main_result",
                "evidence",
                "uncertainty",
                "limitations",
                "exceptions",
                "quality_checks",
            ]
        },
    }
    (input_dir / "case.json").write_text(json.dumps(case, indent=2) + "\n", encoding="utf-8")
    (input_dir / "task.md").write_text("Compare groups, fit response, retain reproducible evidence.\n", encoding="utf-8")
    # Headerless raw file with a non-CSV extension must be picked up too.
    (input_dir / "raw_extra.data").write_text(
        "\n".join(["1.0,2.0,A", "1.5,2.5,A", "3.0,4.0,B", "3.4,4.4,B", "5.0,6.0,C", "5.5,6.5,C"]) + "\n",
        encoding="utf-8")
    env = dict(__import__("os").environ)
    env["PLAYGROUND_WORK"] = str(work_dir)
    env["MPLCONFIGDIR"] = str(root / "matplotlib-cache")
    completed = subprocess.run(
        [sys.executable, str(HERE / "analyze.py"), "--input", str(input_dir), "--output", str(output_dir), "--case-id", "smoke-001"],
        cwd=root,
        env=env,
        text=True,
        capture_output=True,
    )
    print(completed.stdout)
    if completed.stderr:
        print(completed.stderr, file=sys.stderr)
    if completed.returncode != 0:
        return completed.returncode
    result = json.loads((output_dir / "result.json").read_text(encoding="utf-8"))
    checks = {
        "case_id": result.get("case_id") == "smoke-001",
        "success": result.get("status") == "success",
        "rows_preserved": result.get("main_result", {}).get("main_result", {}).get("rows_after_cleaning") == 61,
        "duplicate_reported_not_dropped": result.get("main_result", {}).get("summary", {}).get("duplicate_rows") == 1 and result.get("main_result", {}).get("main_result", {}).get("duplicate_rows_removed") == 0,
        "dedup_variant_saved": any("deduplicated_variant" in (a.get("path") or "") for a in result.get("main_result", {}).get("artifacts", [])),
        "tests": len(result.get("main_result", {}).get("main_result", {}).get("statistical_tests", [])) >= 2,
        "regression": result.get("main_result", {}).get("numeric_analysis", {}).get("regression", {}).get("r_squared") is not None,
        "database": len(result.get("evidence", {}).get("databases", [])) == 1,
        "csv_sqlite_not_double_counted": not any(
            "measurements.csv" in (t.get("source") or "") for t in result.get("evidence", {}).get("tables", [])
        ),
        "answer_bank_present": bool(result.get("main_result", {}).get("answer_bank", {}).get("descriptive_statistics")),
        "cleanup_sensitivity": len(result.get("main_result", {}).get("cleanup_sensitivity", {}).get("policies", [])) >= 3,
        "classification_check": result.get("main_result", {}).get("classification_check", {}).get("status") == "success",
        "raw_data_file_read": any("raw_extra.data" in (t.get("source") or "") for t in result.get("evidence", {}).get("tables", [])),
        "quality": len(result.get("quality_checks", [])) >= 3,
        "result_sha": (output_dir / "provenance.json").is_file(),
    }
    print(json.dumps({"checks": checks, "all_passed": all(checks.values())}, indent=2))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
