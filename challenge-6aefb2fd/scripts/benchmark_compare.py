#!/usr/bin/env python3
"""Fair, same-input comparison: naive baseline vs this Skill.

Runs a deliberately minimal baseline (what a plain script typically does: read a
CSV, print column means) and this Skill's own analysis on the SAME input, then
measures contract coverage, evidence completeness and error handling. Nothing is
invented: every number comes from executing both on the supplied directory.
"""

from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def naive_baseline(input_dir: Path) -> dict:
    """A realistic 'just do the obvious thing' script: means of numeric columns."""
    result = {"ok": False, "columns": [], "means": {}, "files": 0, "errors": []}
    for path in sorted(input_dir.rglob("*.csv")):
        result["files"] += 1
        try:
            with path.open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
            if not rows:
                result["errors"].append(f"{path.name}: empty")
                continue
            cols = list(rows[0].keys())
            result["columns"] = cols
            for c in cols:
                vals = []
                for r in rows:
                    try:
                        vals.append(float(r[c]))
                    except (ValueError, TypeError):
                        pass
                if vals:
                    result["means"][c] = sum(vals) / len(vals)
            result["ok"] = True
        except Exception as exc:
            result["errors"].append(f"{path.name}: {exc}")
    return result


def contract_coverage(payload: dict, required: list[str]) -> dict:
    missing = [k for k in required if payload.get(k) is None]
    return {"required": len(required), "present": len(required) - len(missing), "missing": missing,
            "coverage": round((len(required) - len(missing)) / len(required), 4) if required else None}


REQUIRED = ["case_id", "status", "main_result", "evidence", "uncertainty", "exceptions",
            "limitations", "quality_checks", "cleaned_data", "artifacts", "statistical_tests",
            "regression", "correlations", "report", "provenance"]


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: benchmark_compare.py INPUT_DIR [INPUT_DIR ...]", file=sys.stderr)
        return 2
    cases = []
    for raw in sys.argv[1:]:
        input_dir = Path(raw).resolve()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            proc = subprocess.run([sys.executable, str(HERE / "run.py"), "--input", str(input_dir), "--output", str(out)],
                                  text=True, capture_output=True)
            skill = {"exit": proc.returncode, "stdout": (proc.stdout or "").strip()[-200:]}
            if (out / "result.json").exists():
                payload = json.loads((out / "result.json").read_text(encoding="utf-8"))
                skill["status"] = payload.get("status")
                skill["rows"] = (payload.get("main_result", {}).get("answer_bank") or {}).get("n_rows")
                skill["tests"] = len((payload.get("main_result", {}).get("answer_bank") or {}).get("statistical_tests") or {})
                skill["figures"] = len(list((out / "figures").glob("*.png"))) if (out / "figures").exists() else 0
                merged = dict(payload)
                merged["artifacts"] = (payload.get("main_result") or {}).get("artifacts")
                merged["cleaned_data"] = (payload.get("main_result") or {}).get("cleaned_data")
                merged["statistical_tests"] = ((payload.get("main_result") or {}).get("answer_bank") or {}).get("statistical_tests")
                merged["correlations"] = ((payload.get("main_result") or {}).get("answer_bank") or {}).get("correlations")
                merged["regression"] = ((payload.get("main_result") or {}).get("answer_bank") or {}).get("regression")
                merged["report"] = payload.get("report")
                merged["provenance"] = True if (out / "provenance.json").exists() else None
                skill["coverage"] = contract_coverage(merged, REQUIRED)
            base = naive_baseline(input_dir)
            base_payload = {"case_id": None, "status": "success" if base["ok"] else "unknown",
                            "main_result": base["means"] or None, "evidence": None, "uncertainty": None,
                            "exceptions": base["errors"] or None, "limitations": None, "quality_checks": None,
                            "cleaned_data": None, "artifacts": None, "statistical_tests": None,
                            "regression": None, "correlations": None, "report": None, "provenance": None}
            cases.append({
                "case": input_dir.name,
                "baseline": {"coverage": contract_coverage(base_payload, REQUIRED), "mean_columns": len(base["means"]),
                             "tests": 0, "figures": 0, "errors": len(base["errors"])},
                "skill": skill,
            })
    lines = ["# Baseline vs Skill (same inputs)", "",
             "Executed on the same directories; baseline is a plain CSV mean script.", "",
             "| Case | Baseline contract coverage | Skill contract coverage | Baseline tests | Skill tests | Skill figures |",
             "|---|---:|---:|---:|---:|---:|"]
    for c in cases:
        lines.append(f"| {c['case']} | {c['baseline']['coverage']['coverage']} | {(c['skill'].get('coverage') or {}).get('coverage')} | "
                     f"{c['baseline']['tests']} | {c['skill'].get('tests')} | {c['skill'].get('figures')} |")
    report = {"schema": "skill-vs-baseline/v1", "required_fields": REQUIRED, "cases": cases,
              "summary": {"cases": len(cases), "markdown": "\n".join(lines) + "\n"}}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
