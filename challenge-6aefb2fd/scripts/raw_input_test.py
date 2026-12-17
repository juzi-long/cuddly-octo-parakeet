#!/usr/bin/env python3
"""Regression test: headerless raw files and non-CSV extensions must work.

Covers the failure mode where a raw `.data` file (no header line) was skipped
entirely or its first observation was consumed as a header.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
IRIS = """5.1,3.5,1.4,0.2,Iris-setosa
4.9,3.0,1.4,0.2,Iris-setosa
4.7,3.2,1.3,0.2,Iris-setosa
4.6,3.1,1.5,0.2,Iris-setosa
5.0,3.6,1.4,0.2,Iris-setosa
7.0,3.2,4.7,1.4,Iris-versicolor
6.4,3.2,4.5,1.5,Iris-versicolor
6.9,3.1,4.9,1.5,Iris-versicolor
5.5,2.3,4.0,1.3,Iris-versicolor
6.5,2.8,4.6,1.5,Iris-versicolor
6.3,3.3,6.0,2.5,Iris-virginica
5.8,2.7,5.1,1.9,Iris-virginica
7.1,3.0,5.9,2.1,Iris-virginica
6.3,2.9,5.6,1.8,Iris-virginica
6.5,3.0,5.8,2.2,Iris-virginica
"""


def run_case(root: Path, name: str, filename: str, content: str) -> dict:
    input_dir = root / name / "input"
    output_dir = root / name / "output"
    input_dir.mkdir(parents=True)
    (input_dir / filename).write_text(content, encoding="utf-8")
    (input_dir / "case.json").write_text(json.dumps({"case_id": name}), encoding="utf-8")
    env = dict(os.environ)
    env["MPLCONFIGDIR"] = str(root / name / "mpl")
    proc = subprocess.run([sys.executable, str(HERE / "run.py"), "--input", str(input_dir), "--output", str(output_dir)],
                          capture_output=True, text=True, env=env)
    path = output_dir / "result.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"status": "missing", "stderr": proc.stderr}


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="raw-input-test-"))
    checks = {}
    for ext in (".data", ".dat", ".csv"):
        r = run_case(root, f"iris_{ext.strip('.')}", f"bezdekIris{ext}", IRIS)
        bank = (r.get("main_result") or {}).get("answer_bank") or {}
        checks[f"{ext}_rows"] = bank.get("n_rows") == 15
        checks[f"{ext}_columns"] = bank.get("columns") == ["sepal_length", "sepal_width", "petal_length", "petal_width", "class"]
        checks[f"{ext}_group"] = bank.get("group_column") == "class"
        checks[f"{ext}_status"] = r.get("status") == "success"
    print(json.dumps({"checks": checks, "all_passed": all(checks.values())}, indent=2))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
