#!/usr/bin/env python3
"""Analyze multi-table inputs: key alignment, join, and per-table field profiles."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_table(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    text = path.read_text(encoding="utf-8-sig")
    delim = "\t" if path.suffix.lower() == ".tsv" else max([",", ";", "\t", "|"], key=lambda c: text[:4096].count(c))
    reader = csv.DictReader(text.splitlines(), delimiter=delim)
    columns = [str(c).strip() for c in (reader.fieldnames or [])]
    return columns, [{str(k).strip(): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k} for row in reader]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output/multitable.json")
    ap.add_argument("--left")
    ap.add_argument("--right")
    ap.add_argument("--key")
    args = ap.parse_args()
    root = Path(args.input).resolve()
    report: dict = {"tables": [], "field_mapping": [], "join": None, "warnings": []}
    paths = [p for p in sorted(root.rglob("*")) if p.suffix.lower() in {".csv", ".tsv", ".txt", ".data", ".dat"}]
    loaded = []
    for path in paths:
        try:
            columns, rows = read_table(path)
        except Exception as exc:
            report["warnings"].append(f"cannot read {path.name}: {exc}")
            continue
        counts = {c: len({str(r.get(c, '')) for r in rows}) for c in columns}
        report["tables"].append({"path": str(path.relative_to(root)), "rows": len(rows), "columns": columns,
                                 "distinct": counts, "sha256": sha(path),
                                 "primary_key_candidates": [c for c, n in counts.items() if n == len(rows) > 0]})
        loaded.append((path, columns, rows, counts))
    if len(loaded) >= 2:
        left_path, left_cols, left_rows, left_counts = loaded[0]
        right_path, right_cols, right_rows, right_counts = loaded[1]
        shared = [c for c in left_cols if c in right_cols]
        key = args.key or next((c for c in shared if left_counts[c] == len(left_rows) and right_counts[c] == len(right_rows)), None)
        mapping = []
        for c in shared:
            mapping.append({"column": c, "left_type_sample": next((r.get(c) for r in left_rows if r.get(c)), None),
                            "right_type_sample": next((r.get(c) for r in right_rows if r.get(c)), None),
                            "left_distinct": left_counts[c], "right_distinct": right_counts[c]})
        report["field_mapping"] = mapping
        if key:
            left_keys = {str(r.get(key)) for r in left_rows}
            right_keys = {str(r.get(key)) for r in right_rows}
            only_left = sorted(left_keys - right_keys)[:20]
            only_right = sorted(right_keys - left_keys)[:20]
            joined = []
            lookup = {str(r.get(key)): r for r in right_rows}
            for r in left_rows:
                k = str(r.get(key))
                if k in lookup:
                    merged = dict(r)
                    for c, v in lookup[k].items():
                        merged[c if c not in merged else f"{c}__right"] = v
                    joined.append(merged)
            out_path = Path(args.output).with_name("joined_table.csv")
            if joined:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                with out_path.open("w", newline="", encoding="utf-8") as f:
                    w = csv.DictWriter(f, fieldnames=list(joined[0].keys()))
                    w.writeheader()
                    w.writerows(joined)
            report["join"] = {"key": key, "left": str(left_path.relative_to(root)), "right": str(right_path.relative_to(root)),
                              "left_rows": len(left_rows), "right_rows": len(right_rows), "matched_rows": len(joined),
                              "unmatched_left": len(left_rows) - len(joined), "unmatched_right": len(right_rows) - len(joined),
                              "only_left_keys_sample": only_left, "only_right_keys_sample": only_right,
                              "joined_table": str(out_path) if joined else None}
        else:
            report["warnings"].append("No confident join key found; per-table analysis only.")
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"tables": len(report["tables"]), "join_key": (report["join"] or {}).get("key"),
                      "matched_rows": (report["join"] or {}).get("matched_rows"), "output": str(out)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
