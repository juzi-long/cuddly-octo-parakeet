#!/usr/bin/env python3
"""Check the submitted Skill is a portable, UTF-8, text-only package."""

from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
from pathlib import Path


ALLOWED_SUFFIXES = {".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".csv", ".tex", ".py", ".sh", ".js", ".html", ".css", ".svg"}
FORBIDDEN_PARTS = {"__pycache__", ".git", "output", "generated", ".venv", "venv"
}
CREDENTIAL_PATTERNS = [
    re.compile(r"\b(?:asp|hht)_[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"Authorization\s*:\s*Bearer\s+\S+", re.I),
]


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]).resolve()
    errors: list[dict[str, str]] = []
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or FORBIDDEN_PARTS & set(path.parts):
            continue
        files.append(path)
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            errors.append({"path": relative, "message": "symlink is not permitted"})
        suffix = path.suffix.lower()
        if suffix not in ALLOWED_SUFFIXES and path.name != "LICENSE":
            errors.append({"path": relative, "message": "file type is not permitted: " + suffix})
        if path.stat().st_size > 500 * 1024:
            errors.append({"path": relative, "message": "file exceeds 500 KB"})
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeError, OSError):
            errors.append({"path": relative, "message": "file is not UTF-8 text"})
            continue
        for pattern in CREDENTIAL_PATTERNS:
            if pattern.search(text):
                errors.append({"path": relative, "message": "credential-like value detected"})
                break
        if suffix == ".json":
            try:
                json.loads(text)
            except json.JSONDecodeError as exc:
                errors.append({"path": relative, "message": "invalid JSON: " + str(exc)})
        if suffix == ".py" and not relative.startswith("examples/"):
            try:
                ast.parse(text, filename=relative)
            except SyntaxError as exc:
                errors.append({"path": relative, "message": "invalid Python syntax: " + str(exc)})
    total = sum(path.stat().st_size for path in files)
    if len(files) > 50:
        errors.append({"path": ".", "message": "more than 50 text files"})
    if total > 2 * 1024 * 1024:
        errors.append({"path": ".", "message": "total text exceeds 2 MB"})
    for required in ("SKILL.md", "SUBMISSION.md", "GITHUB_URL.txt"):
        if not (root / required).is_file():
            errors.append({"path": required, "message": "required root file is missing"})
    skill = root / "SKILL.md"
    if skill.is_file():
        text = skill.read_text(encoding="utf-8")
        parts = text.split("---", 2)
        frontmatter = parts[1] if len(parts) == 3 else ""
        if not text.startswith("---\n") or "\nname:" not in frontmatter or "\ndescription:" not in frontmatter:
            errors.append({"path": "SKILL.md", "message": "name and description YAML frontmatter are required"})
        elif not re.search(r"^name:\s*[a-z0-9][a-z0-9-]{0,63}\s*$", frontmatter, re.M):
            errors.append({"path": "SKILL.md", "message": "skill name is not lowercase letters/digits/hyphens"})
        elif re.search(r"\[TODO|TODO:", text):
            errors.append({"path": "SKILL.md", "message": "unfinished scaffold placeholder remains"})
    inventory = [{"path": path.relative_to(root).as_posix(), "bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()} for path in files]
    print(json.dumps({"status": "pass" if not errors else "error", "summary": {"files": len(files), "bytes": total}, "errors": errors, "inventory": inventory}, indent=2, ensure_ascii=False))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
