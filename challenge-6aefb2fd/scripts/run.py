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


def _pick_output_dir(preferred: str) -> Path:
    """Honour the requested output dir; if unwritable, fall back to known roots.

    The Harbor sandbox has used both /app/output and /app/outputs across versions.
    Writing to whichever exists is safer than failing on a missing directory.
    """
    candidates = [preferred]
    if preferred == "/app/output":
        candidates += ["/app/outputs", "/output", "/workspace/outputs"]
    for raw in candidates:
        try:
            p = Path(raw)
            p.mkdir(parents=True, exist_ok=True)
            probe = p / ".write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return p
        except Exception:
            continue
    p = Path(preferred)
    p.mkdir(parents=True, exist_ok=True)
    return p


def run(script: str, args: list[str]) -> tuple[int, str]:
    proc = subprocess.run([sys.executable, str(HERE / script)] + args, text=True, capture_output=True)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def _case_has_questions(input_dir: str) -> bool:
    try:
        data = json.loads((Path(input_dir) / "case.json").read_text(encoding="utf-8-sig"))
        return isinstance(data, dict) and bool(data.get("questions") or data.get("analyses") or data.get("tasks"))
    except Exception:
        return False


def _merge_question_answers(output_dir: Path) -> None:
    """Attach explicit-question answers into result.json (never fatal)."""
    qa = output_dir / "question_answers.json"
    rpath = output_dir / "result.json"
    if not qa.exists() or not rpath.exists():
        return
    try:
        answers = json.loads(qa.read_text(encoding="utf-8"))
        result = json.loads(rpath.read_text(encoding="utf-8"))
        result["question_answers"] = answers
        result.setdefault("answers", [])
        for item in answers.get("results", []):
            result["answers"].append({
                "question": f"case question {item.get('id')} ({item.get('kind')})",
                "answer": item.get("answer"),
                "evidence": {"question_answers_id": item.get("id"), "source": item.get("source"),
                             "source_sha256": item.get("source_sha256"),
                             "rows_used": item.get("rows_used"), "filter": item.get("filter")},
                "status": item.get("status"),
            })
        rpath.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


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
    output_dir = _pick_output_dir(output)

    steps = []
    # 1) Inventory inputs (never fatal).
    code_i, log_i = run("inspect_inputs.py", ["--input", input_dir, "--output", str(output_dir / "input_inventory.json")])
    steps.append({"step": "inspect_inputs", "ok": code_i == 0, "log": log_i.strip()[-300:]})
    # 2) Multi-table alignment (only meaningful with 2+ tables; non-fatal).
    code_m, log_m = run("build_multitable.py", ["--input", input_dir, "--output", str(output_dir / "multitable.json")])
    steps.append({"step": "build_multitable", "ok": code_m == 0, "log": log_m.strip()[-300:]})
    # 3) Answer explicitly declared case questions (only if the case carries them).
    try:
        if (Path(input_dir) / "case_questions.json").exists() or _case_has_questions(input_dir):
            code_q, log_q = run("query_analysis.py", ["--input", input_dir, "--output", str(output_dir / "question_answers.json")])
            steps.append({"step": "answer_questions", "ok": code_q == 0, "log": log_q.strip()[-300:]})
    except Exception as exc:
        steps.append({"step": "answer_questions", "ok": False, "error": str(exc)[:200]})

    force_stdlib = os.environ.get("PLAYGROUND_FORCE_STDLIB", "").strip().lower() in {"1", "true", "yes"}
    if not force_stdlib:
        code, log = run("analyze.py", args)
        if code == 0 and (output_dir / "result.json").exists():
            _merge_question_answers(output_dir)
            steps.append({"step": "analyze", "engine": "pandas", "ok": True})
            (output_dir / "run_manifest.json").write_text(json.dumps({"steps": steps, "engine": "pandas"}, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps({"engine": "pandas", "status": "ok", "steps": [s["step"] for s in steps], "log_tail": log[-300:]}))
            return 0
        print(json.dumps({"engine": "pandas", "status": "failed", "reason": log[-800:]}), file=sys.stderr)

    fallback_args = [a for a in args if a not in {"--no-plot"}]
    code2, log2 = run("analyze_stdlib.py", fallback_args)
    if code2 == 0 and (output_dir / "result.json").exists():
        _merge_question_answers(output_dir)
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
