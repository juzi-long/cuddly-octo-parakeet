#!/usr/bin/env python3
"""Exercise negative and boundary inputs; every case must leave an honest result."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run_case(root: Path, name: str, files: dict[str, str], case: dict) -> tuple[int, dict]:
    directory = root / name
    input_dir = directory / "input"
    output_dir = directory / "output"
    work_dir = directory / "work"
    input_dir.mkdir(parents=True)
    (input_dir / "case.json").write_text(json.dumps(case), encoding="utf-8")
    for filename, content in files.items():
        path = input_dir / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    env = dict(os.environ)
    env["MPLCONFIGDIR"] = str(directory / "matplotlib-cache")
    env["PLAYGROUND_WORK"] = str(work_dir)
    completed = subprocess.run(
        [sys.executable, str(HERE / "analyze.py"), "--input", str(input_dir), "--output", str(output_dir), "--case-id", name],
        env=env,
        text=True,
        capture_output=True,
    )
    result_path = output_dir / "result.json"
    result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else {}
    return completed.returncode, result


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="scientific-skill-edge-"))
    checks: dict[str, bool] = {}
    try:
        code, result = run_case(root, "empty", {}, {"case_id": "empty"})
        checks["empty_input_is_partial"] = code == 0 and result.get("status") == "partial" and result.get("limitations")
        code, result = run_case(root, "empty_csv", {"empty.csv": "a,b\n"}, {"case_id": "empty_csv"})
        checks["empty_csv_is_partial_or_honest_error"] = code == 0 and result.get("status") in {"partial", "failed"} and (result.get("exceptions") or result.get("limitations"))
        code, result = run_case(root, "missing_column", {"data.csv": "a,b\n1,2\n3,\n"}, {"case_id": "missing_column", "group_column": "does_not_exist"})
        checks["missing_column_does_not_fabricate_group"] = code == 0 and not result.get("main_result", {}).get("main_result", {}).get("statistical_tests")
        database = root / "broken.db"
        database.write_bytes(b"not a sqlite database")
        code, result = run_case(root, "broken_sqlite", {"broken.db": database.read_bytes()}, {"case_id": "broken_sqlite"})
        checks["broken_sqlite_reported"] = code == 0 and bool(result.get("exceptions"))
        numeric = "x,y,z\n" + "\n".join(f"{i},{i*2},{i*3}" for i in range(1, 20)) + "\n"
        code, result = run_case(root, "numeric_only", {"numeric.csv": numeric}, {"case_id": "numeric_only", "target": "z"})
        checks["numeric_only_regression"] = code == 0 and result.get("status") == "success" and result.get("main_result", {}).get("numeric_analysis", {}).get("regression", {}).get("r_squared") is not None
        code, result = run_case(root, "unicode_column", {"data.csv": "组别,数值\n甲,1\n乙,2\n甲,3\n乙,4\n"}, {"case_id": "unicode_column", "group_column": "组别"})
        checks["unicode_column_names"] = code == 0 and result.get("main_result", {}).get("summary", {}).get("selected_group_column") == "组别"
        print(json.dumps({"root": str(root), "checks": checks, "all_passed": all(checks.values())}, indent=2))
        return 0 if all(checks.values()) else 1
    finally:
        if all(checks.values()):
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
