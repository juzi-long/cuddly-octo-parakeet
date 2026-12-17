#!/usr/bin/env python3
"""Contract test: an output_contract must be honored even if its field names are
not known in advance. Also checks the result envelope carries case_id and the
core fields. Uses a synthetic 4-field contract with some unknown keys.
"""
from __future__ import annotations
import json, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEMO = """# Contract Case Study
## Abstract
We measure 200 samples and reach R2 0.75.
## 1 Introduction
Background motivation.
## 2 Methods
A simple linear model.
## 3 Results
R2 is 0.75.
## 4 Conclusion
Reproducible.
"""

def main():
    base = Path(tempfile.mkdtemp(prefix="ppt_contract_"))
    inp = base / "in"; out = base / "out"; inp.mkdir()
    (inp / "paper.md").write_text(DEMO, encoding="utf-8")
    (inp / "case.json").write_text('{"case_id":"contract-demo"}', encoding="utf-8")
    # A mixed contract with known + unknown fields.
    contract = {
        "required": ["case_id", "deck", "evidence_map", "render",
                     "presentation_file", "slide_outline", "my_custom_field"]
    }
    (inp / "output_contract.json").write_text(json.dumps(contract), encoding="utf-8")
    rc = subprocess.call([sys.executable, str(HERE / "run_presentation.py"),
                          "--input", str(inp), "--output", str(out)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    d = json.loads((out / "result.json").read_text(encoding="utf-8"))
    fails = []
    if d.get("case_id") != "contract-demo":
        fails.append("case_id wrong")
    for f in ["case_id", "deck", "evidence_map", "render"]:
        if f not in d:
            fails.append(f"top-level field '{f}' missing")
    decl = d.get("contract", {}).get("declared_fields", [])
    if "my_custom_field" not in decl:
        fails.append("declared_fields not recorded")
    # 'presentation_file' should map semantically to the deck; unknown -> null but still present in populated.
    pop = d.get("contract", {}).get("populated", {})
    if "my_custom_field" not in pop:
        fails.append("unknown contract field not surfaced in populated")
    if fails:
        print("CONTRACT TEST FAILED:", fails); return 1
    print("CONTRACT TEST PASSED")
    print("  declared:", decl)
    print("  workdir:", base)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
