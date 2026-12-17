#!/usr/bin/env python3
"""Validate the Skill submission package against Harbor text-resource limits and
basic hygiene rules. No network. Prints a report and exits non-zero on error.

Rules checked:
  - SKILL.md exists with valid YAML frontmatter (name + description)
  - SUBMISSION.md and GITHUB_URL.txt at root
  - only text files; <=50 files, <=500KB each, <=2MB total, no symlinks
  - no obvious secrets (token/api key/password patterns)
Usage: python scripts/validate_submission.py [submission_dir]
"""
from __future__ import annotations
import re, sys
from pathlib import Path

TEXT_EXT = {".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".csv", ".tsv",
            ".tex", ".py", ".sh", ".ps1", ".js", ".mjs", ".html", ".css", ".svg",
            ".rst", ".cfg", ".ini", ""}  # '' = no extension (e.g. LICENSE)
SECRET_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|secret|password|passwd|token)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{12,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
]

def parse_frontmatter(text: str):
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    if end < 0:
        return None
    block = text[3:end]
    data = {}
    for line in block.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            data[k.strip()] = v.strip().strip("'\"")
    return data

def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
    errors, warnings = [], []
    IGNORE_DIRS = {"__pycache__", ".git", ".pytest_cache", "node_modules", ".ipynb_checkpoints"}
    files = [p for p in root.rglob("*") if p.is_file()
             and not any(part in IGNORE_DIRS for part in p.relative_to(root).parts)]
    total = 0
    for p in files:
        if p.is_symlink():
            errors.append(f"symlink not allowed: {p}")
        ext = p.suffix.lower()
        if ext not in TEXT_EXT:
            errors.append(f"non-text file: {p.relative_to(root)}")
        size = p.stat().st_size
        total += size
        if size > 500 * 1024:
            errors.append(f"file >500KB: {p.relative_to(root)} ({size} bytes)")
        try:
            txt = p.read_text(encoding="utf-8")
        except Exception:
            txt = ""
        for pat in SECRET_PATTERNS:
            m = pat.search(txt)
            if m:
                errors.append(f"possible secret in {p.relative_to(root)}: '{m.group(0)[:20]}...'")
    if len(files) > 50:
        errors.append(f"too many files: {len(files)} (>50)")
    if total > 2 * 1024 * 1024:
        errors.append(f"total size {total} bytes > 2MB")

    skill = root / "SKILL.md"
    if not skill.exists():
        errors.append("SKILL.md missing")
    else:
        fm = parse_frontmatter(skill.read_text(encoding="utf-8"))
        if not fm:
            errors.append("SKILL.md missing YAML frontmatter")
        else:
            if not fm.get("name"):
                errors.append("SKILL.md frontmatter missing 'name'")
            if not fm.get("description"):
                errors.append("SKILL.md frontmatter missing 'description'")
    for req in ("SUBMISSION.md", "GITHUB_URL.txt"):
        if not (root / req).exists():
            errors.append(f"{req} missing at root")

    print(f"Checked {len(files)} files, total {total/1024:.1f} KB")
    if warnings:
        print("WARNINGS:")
        for w in warnings:
            print("  -", w)
    if errors:
        print("ERRORS:")
        for e in errors:
            print("  -", e)
        print(f"RESULT: FAIL ({len(errors)} errors)")
        return 1
    print("RESULT: PASS")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
