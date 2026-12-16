#!/usr/bin/env python3
"""Read-only SQLite inspection and query with auditable output.

Supports: list tables, describe a table, run a read-only SELECT, and dump
per-column profiles. Refuses anything that is not a single read-only statement.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", required=True)
    ap.add_argument("--query")
    ap.add_argument("--table")
    ap.add_argument("--limit", type=int, default=100)
    ap.add_argument("--output", default="/app/output/sqlite_result.json")
    args = ap.parse_args()
    result: dict = {"db": args.db, "status": "success", "mode": None, "columns": [], "rows": [], "errors": []}
    try:
        conn = connect(Path(args.db))
    except Exception as exc:
        result.update({"status": "failed", "errors": [f"connection failed: {exc}"]})
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1
    try:
        if args.query:
            query = args.query.strip().rstrip(";")
            if ";" in query:
                raise ValueError("only one statement is allowed")
            if not re.match(r"^\s*(select|with)\b", query, re.I):
                raise ValueError("only read-only SELECT/WITH queries are allowed")
            result["mode"] = "query"
            result["query"] = query
            cur = conn.execute(query)
            result["columns"] = [d[0] for d in cur.description or []]
            result["rows"] = [dict(r) for r in cur.fetchmany(args.limit)]
        elif args.table:
            q = '"' + args.table.replace('"', '""') + '"'
            result["mode"] = "table"
            result["table"] = args.table
            cur = conn.execute(f"select * from {q} limit ?", (args.limit,))
            result["columns"] = [d[0] for d in cur.description or []]
            result["rows"] = [dict(r) for r in cur.fetchall()]
            result["row_count"] = conn.execute(f"select count(*) from {q}").fetchone()[0]
            result["schema"] = [dict(r) for r in conn.execute(f"pragma table_info({q})")]
        else:
            result["mode"] = "schema"
            tables = [r[0] for r in conn.execute("select name from sqlite_master where type='table' order by name")]
            result["tables"] = []
            for name in tables:
                q = '"' + name.replace('"', '""') + '"'
                count = conn.execute(f"select count(*) from {q}").fetchone()[0]
                cols = [dict(r) for r in conn.execute(f"pragma table_info({q})")]
                result["tables"].append({"name": name, "row_count": count, "columns": [c["name"] for c in cols], "schema": cols})
    except Exception as exc:
        result.update({"status": "failed", "errors": [str(exc)]})
    finally:
        conn.close()
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"status": result["status"], "mode": result.get("mode"), "columns": result.get("columns", []), "rows": len(result.get("rows", [])), "output": str(out)}, ensure_ascii=False))
    return 0 if result["status"] == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
