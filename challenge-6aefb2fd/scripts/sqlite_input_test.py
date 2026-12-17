#!/usr/bin/env python3
"""Regression test: a SQLite-only case must produce a complete result."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="sqlite-input-test-"))
    input_dir, output_dir = root / "input", root / "output"
    input_dir.mkdir()
    db = input_dir / "data.db"
    conn = sqlite3.connect(db)
    conn.execute("create table measurements (sample_id text, species text, sepal_length real, sepal_width real, petal_length real, petal_width real)")
    rows = []
    for i in range(20):
        species = ("setosa", "versicolor", "virginica")[i % 3]
        rows.append((f"s{i}", species, 5.0 + i * 0.05, 3.0 + (i % 5) * 0.1, 1.5 + i * 0.2, 0.2 + i * 0.1))
    conn.executemany("insert into measurements values (?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    (input_dir / "case.json").write_text(json.dumps({"case_id": "sqlite-case", "group_column": "species"}), encoding="utf-8")
    env = dict(os.environ)
    env["MPLCONFIGDIR"] = str(root / "mpl")
    proc = subprocess.run([sys.executable, str(HERE / "run.py"), "--input", str(input_dir), "--output", str(output_dir)],
                          capture_output=True, text=True, env=env)
    result = json.loads((output_dir / "result.json").read_text(encoding="utf-8"))
    bank = (result.get("main_result") or {}).get("answer_bank") or {}
    checks = {
        "status": result.get("status") == "success",
        "rows": bank.get("n_rows") == 20,
        "group": bank.get("group_column") == "species",
        "tests": len(bank.get("statistical_tests") or {}) >= 4,
        "source_kind_sqlite": any(t.get("source_kind", "").startswith("sqlite") for t in result.get("evidence", {}).get("tables", [])),
        "sqlite_inventory": bool(result.get("evidence", {}).get("databases")),
    }
    print(json.dumps({"checks": checks, "all_passed": all(checks.values())}, indent=2))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
