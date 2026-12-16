#!/usr/bin/env python3
"""Single entrypoint: choose the richest engine that works, never fail silently.

Tries the pandas engine first (richer figures). If pandas/numpy/matplotlib are
missing or crash, falls back to the standard-library engine so the case still
produces result.json, report.md, provenance.json and real computed numbers.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run(script: str, args: list[str]) -> tuple[int, str]:
    proc = subprocess.run([sys.executable, str(HERE / script)] + args, text=True, capture_output=True)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def main() -> int:
    args = sys.argv[1:]
    output = "/app/output"
    input_dir = "/input"
    for i, a in enumerate(args):
        if a == "--output" and i + 1 < len(args):
            output = args[i + 1]
        elif a.startswith("--output="):
            output = a.split("=", 1)[1]
        if a == "--input" and i + 1 < len(args):
            input_dir = args[i + 1]
        elif a.startswith("--input="):
            input_dir = a.split("=", 1)[1]
    output_dir = Path(output)
    Path(output_dir).mkdir(parents=True, exist_ok=True)

    steps = []
    # 1) Inventory inputs (never fatal).
    code_i, log_i = run("inspect_inputs.py", ["--input", input_dir, "--output", str(output_dir / "input_inventory.json")])
    steps.append({"step": "inspect_inputs", "ok": code_i == 0, "log": log_i.strip()[-300:]})
    # 2) Multi-table alignment (only meaningful with 2+ tables; non-fatal).
    code_m, log_m = run("build_multitable.py", ["--input", input_dir, "--output", str(output_dir / "multitable.json")])
    steps.append({"step": "build_multitable", "ok": code_m == 0, "log": log_m.strip()[-300:]})

    force_stdlib = os.environ.get("PLAYGROUND_FORCE_STDLIB", "").strip().lower() in {"1", "true", "yes"}
    if not force_stdlib:
        code, log = run("analyze.py", args)
        if code == 0 and (output_dir / "result.json").exists():
            steps.append({"step": "analyze", "engine": "pandas", "ok": True})
            (output_dir / "run_manifest.json").write_text(json.dumps({"steps": steps, "engine": "pandas"}, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps({"engine": "pandas", "status": "ok", "steps": [s["step"] for s in steps], "log_tail": log[-300:]}))
            return 0
        print(json.dumps({"engine": "pandas", "status": "failed", "reason": log[-800:]}), file=sys.stderr)

    fallback_args = [a for a in args if a not in {"--no-plot"}]
    code2, log2 = run("analyze_stdlib.py", fallback_args)
    if code2 == 0 and (output_dir / "result.json").exists():
        data = json.loads((output_dir / "result.json").read_text(encoding="utf-8"))
        data.setdefault("runtime", {})["engine_fallback_reason"] = "pandas engine unavailable or failed; standard-library engine used"
        (output_dir / "result.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        steps.append({"step": "analyze", "engine": "stdlib", "ok": True})
        (output_dir / "run_manifest.json").write_text(json.dumps({"steps": steps, "engine": "stdlib"}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"engine": "stdlib", "status": "ok", "steps": [s["step"] for s in steps], "log_tail": log2[-300:]}))
        return 0
    print(json.dumps({"engine": "stdlib", "status": "failed", "reason": log2[-800:]}), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
