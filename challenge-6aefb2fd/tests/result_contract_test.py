#!/usr/bin/env python3
"""Assert that a produced result.json satisfies the published envelope."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: result_contract_test.py RESULT_JSON", file=sys.stderr)
        return 2
    result = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    required = {
        "schema",
        "skill_version",
        "case_id",
        "status",
        "input_identity",
        "contract",
        "main_result",
        "evidence",
        "uncertainty",
        "exceptions",
        "limitations",
        "quality_checks",
        "workflow",
        "runtime",
    }
    missing = sorted(required - set(result))
    checks = {
        "required_fields_present": not missing,
        "status_valid": result.get("status") in {"success", "partial", "failed", "stuck"},
        "case_id_nonempty": bool(result.get("case_id")),
        "quality_checks_list": isinstance(result.get("quality_checks"), list),
        "exceptions_list": isinstance(result.get("exceptions"), list),
        "limitations_list": isinstance(result.get("limitations"), list),
    }
    print(json.dumps({"checks": checks, "missing": missing, "passed": all(checks.values())}, indent=2))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
