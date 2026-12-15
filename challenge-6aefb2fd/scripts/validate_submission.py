#!/usr/bin/env python3
"""Validate the portable Skill bundle without network access."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

MAX_FILES = 50
MAX_EACH = 500 * 1024
MAX_TOTAL = 2 * 1024 * 1024
CREDENTIAL_PATTERNS = [
    re.compile(r"\basp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bhht_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"Authorization\s*:\s*Bearer\s+\S+", re.I),
]


def is_text(path: Path) -> bool:
    try:
        path.read_text(encoding="utf-8")
        return True
    except (UnicodeDecodeError, OSError):
        return False


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]).resolve()
    findings: list[dict[str, str]] = []
    files = sorted(path for path in root.rglob("*") if path.is_file() and "__pycache__" not in path.parts)
    total = 0
    for path in files:
        rel = str(path.relative_to(root))
        size = path.stat().st_size
        total += size
        if path.is_symlink():
            findings.append({"severity": "error", "path": rel, "message": "symlink is not permitted"})
        if size > MAX_EACH:
            findings.append({"severity": "error", "path": rel, "message": f"text file exceeds {MAX_EACH} bytes"})
        if not is_text(path):
            findings.append({"severity": "error", "path": rel, "message": "binary or non-UTF-8 file is not permitted"})
            continue
        content = path.read_text(encoding="utf-8")
        for pattern in CREDENTIAL_PATTERNS:
            if pattern.search(content):
                findings.append({"severity": "error", "path": rel, "message": "credential-like value detected"})
                break
        if path.suffix.lower() == ".json":
            try:
                json.loads(content)
            except Exception as exc:
                findings.append({"severity": "error", "path": rel, "message": f"invalid JSON: {exc}"})
    caches = sorted(str(path.relative_to(root)) for path in root.rglob("__pycache__") if path.is_dir())
    for cache in caches:
        findings.append({"severity": "warning", "path": cache, "message": "generated cache is excluded from the submission inventory; remove it before publishing"})
    if len(files) > MAX_FILES:
        findings.append({"severity": "error", "path": ".", "message": f"{len(files)} files exceeds {MAX_FILES}"})
    if total > MAX_TOTAL:
        findings.append({"severity": "error", "path": ".", "message": f"{total} bytes exceeds {MAX_TOTAL}"})
    skill = root / "SKILL.md"
    if not skill.exists():
        findings.append({"severity": "error", "path": "SKILL.md", "message": "missing entrypoint"})
    else:
        text = skill.read_text(encoding="utf-8")
        if not text.startswith("---\n") or "\nname:" not in text.split("---", 2)[1] or "\ndescription:" not in text.split("---", 2)[1]:
            findings.append({"severity": "error", "path": "SKILL.md", "message": "invalid YAML frontmatter shape"})
    for required in ["USAGE.md", "SUBMISSION.md", "scripts/analyze.py", "schema/result-envelope.schema.json", "tests/result_contract_test.py"]:
        if not (root / required).exists():
            findings.append({"severity": "error", "path": required, "message": "required file is missing"})
    inventory = [
        {"path": str(path.relative_to(root)), "bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        for path in files
    ]
    report = {
        "status": "pass" if not findings else "error",
        "root": str(root),
        "summary": {"files": len(files), "total_bytes": total, "limits": {"files": MAX_FILES, "each_bytes": MAX_EACH, "total_bytes": MAX_TOTAL}},
        "findings": findings,
        "inventory": inventory,
    }
    print(json.dumps(report, indent=2))
    return 0 if not findings else 1


if __name__ == "__main__":
    raise SystemExit(main())
