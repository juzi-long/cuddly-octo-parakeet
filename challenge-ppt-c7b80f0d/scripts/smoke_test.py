#!/usr/bin/env python3
"""Self-contained smoke test: build a demo paper, run the skill, assert outputs.

Usage: python scripts/smoke_test.py [workdir]
Exit 0 on success, 1 on any failed assertion.
"""
from __future__ import annotations
import json, os, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

DEMO = """# Reproducible Concrete Strength Prediction

A. Author, B. Author

## Abstract

We predict concrete compressive strength on 1030 samples. An ordinary least
squares model reaches R2 = 0.62 with RMSE = 10.35 MPa.

## 1. Introduction

Concrete strength governs structural safety, yet manual testing is slow and costly.

## 2. Methods

We fit ordinary least squares on eight input features. See Figure 1 for the pipeline.

## 3. Results

The model reaches R2 = 0.62 and RMSE = 10.35 MPa (Table 2). Water content shows a
strong negative effect (p < 0.01).

## 4. Discussion

The water-cement ratio dominates strength. Limitations include a single 1030-sample dataset.

## 5. Conclusion

We present a reproducible baseline; future work should validate on more data.
"""

def main() -> int:
    work = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="ppt_smoke_"))
    inp = work / "input"; out = work / "output"
    inp.mkdir(parents=True, exist_ok=True)
    (inp / "paper.md").write_text(DEMO, encoding="utf-8")
    (inp / "case.json").write_text(json.dumps({"case_id": "smoke-demo", "max_slides": 10}), encoding="utf-8")
    (inp / "task.md").write_text("Make a 10-slide academic deck with evidence mapping.", encoding="utf-8")

    rc = subprocess.call([sys.executable, str(HERE / "run_presentation.py"),
                          "--input", str(inp), "--output", str(out)])
    failures = []
    if rc != 0:
        failures.append(f"run_presentation exit {rc}")
    res_path = out / "result.json"
    if not res_path.exists():
        failures.append("result.json missing")
        _report(failures); return 1
    d = json.loads(res_path.read_text(encoding="utf-8"))
    checks = [
        ("case_id", d.get("case_id") == "smoke-demo"),
        ("status", d.get("status") in ("success", "partial")),
        ("deck path exists", (out / Path(d.get("deck", {}).get("path", "x")).name).exists()),
        ("deck editable", d.get("deck", {}).get("editable") is True),
        ("slides >= 5", len(d.get("slides", [])) >= 5),
        ("evidence_map non-empty", len(d.get("evidence_map", [])) >= 3),
        ("speaker_notes present", bool(d.get("main_result", {}).get("speaker_notes"))),
        ("previews rendered", len(d.get("render", {}).get("previews", [])) >= 1),
        ("no unhandled exceptions", len(d.get("exceptions", [])) == 0),
    ]
    for name, ok in checks:
        if not ok:
            failures.append(name)
    # Evidence locators must reference a real section.
    for row in d.get("evidence_map", []):
        for ev in row.get("evidence", []):
            if not ev.get("section") and not ev.get("quote"):
                failures.append(f"empty locator on page {row.get('page')}")
    _report(failures, work, d)
    return 0 if not failures else 1


def _report(failures, work=None, d=None):
    if failures:
        print("SMOKE TEST FAILED:")
        for f in failures:
            print("  -", f)
    else:
        print("SMOKE TEST PASSED")
        if d:
            print(f"  slides={len(d.get('slides', []))} status={d.get('status')} "
                  f"build={d.get('deck', {}).get('build_mode')}")
    if work:
        print("  workdir:", work)


if __name__ == "__main__":
    raise SystemExit(main())
