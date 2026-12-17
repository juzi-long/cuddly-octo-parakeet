#!/usr/bin/env python3
"""Describe every input before analysis: schemas, keys, joins and SQLite tables.

Agents should run this first. It answers "which table, which column, which key"
without guessing, and writes a machine-readable plan used by the analyzer.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_head(path: Path, limit: int = 200) -> tuple[list[str], list[dict[str, str]]]:
    raw = path.read_bytes()[:65536]
    text = None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("undecodable")
    sample = text[:8192]
    delim = "\t" if path.suffix.lower() == ".tsv" else max([",", ";", "\t", "|"], key=lambda c: sample.count(c))
    rows = list(csv.DictReader(text.splitlines(), delimiter=delim))
    return [str(c).strip() for c in (rows[0].keys() if rows else [])], rows[:limit]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output/input_inventory.json")
    args = ap.parse_args()
    root = Path(args.input).resolve()
    inventory: dict = {"input_dir": str(root), "files": [], "tables": [], "sqlite": [], "suggested_primary": None, "warnings": []}
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = str(path.relative_to(root))
        item = {"path": rel, "bytes": path.stat().st_size, "sha256": sha(path), "kind": path.suffix.lower().lstrip(".") or "unknown"}
        if path.suffix.lower() in {".csv", ".tsv", ".txt", ".data", ".dat"}:
            try:
                columns, rows = read_head(path)
                item.update({"columns": columns, "sample_rows": rows[:5], "sampled_rows": len(rows)})
                unique = {}
                for col in columns:
                    vals = [str(r.get(col, "")).strip() for r in rows[:50]]
                    unique[col] = len(set(vals))
                item["approx_distinct_first50"] = unique
                item["candidate_keys"] = [c for c, n in unique.items() if n == len(rows[:50]) and len(rows) >= 20]
                item["candidate_group_columns"] = [c for c, n in unique.items() if 2 <= n <= 10 and n * 5 < max(len(rows), 1)]
                item["candidate_numeric_columns"] = [
                    c for c in columns
                    if sum(1 for r in rows[:50] if re.fullmatch(r"-?\d+(\.\d+)?([eE][-+]?\d+)?", str(r.get(c, "")).strip())) >= max(3, int(0.6 * min(len(rows), 50)))
                ]
                inventory["tables"].append(item)
            except Exception as exc:
                item["error"] = str(exc)
        elif path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
            entry = {"path": rel, "tables": []}
            try:
                conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
                try:
                    for (name,) in conn.execute("select name from sqlite_master where type='table' order by name"):
                        q = '"' + name.replace('"', '""') + '"'
                        cur = conn.execute(f"select * from {q} limit 3")
                        cols = [d[0] for d in cur.description]
                        count = conn.execute(f"select count(*) from {q}").fetchone()[0]
                        entry["tables"].append({"name": name, "rows": count, "columns": cols, "sample": [dict(zip(cols, r)) for r in cur.fetchall()]})
                finally:
                    conn.close()
                inventory["sqlite"].append(entry)
            except Exception as exc:
                item["error"] = str(exc)
        inventory["files"].append(item)
    # Cross-table key alignment: same column names shared by 2+ tables.
    names = [set(t.get("columns", [])) for t in inventory["tables"]]
    shared = set.intersection(*names) if len(names) > 1 else set()
    inventory["shared_columns"] = sorted(shared)
    inventory["join_keys"] = [c for c in sorted(shared) if any(c in (t.get("candidate_keys") or []) for t in inventory["tables"])]
    if inventory["tables"]:
        inventory["suggested_primary"] = inventory["tables"][0]["path"]
    if len(inventory["tables"]) > 1 and not inventory["join_keys"]:
        inventory["warnings"].append("Multiple tables found but no confident primary-key column was detected; inspect shared_columns before joining.")
    if inventory["sqlite"] and not inventory["tables"]:
        inventory["warnings"].append("Only SQLite inputs found; analysis will read the first table unless the case specifies another.")
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(inventory, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({
        "inventory": str(out), "files": len(inventory["files"]), "tables": len(inventory["tables"]),
        "sqlite_databases": len(inventory["sqlite"]), "join_keys": inventory["join_keys"],
        "warnings": inventory["warnings"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
