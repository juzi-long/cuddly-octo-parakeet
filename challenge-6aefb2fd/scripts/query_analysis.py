#!/usr/bin/env python3
"""Declarative, auditable analysis of a specific case question.

Reads /input/case_questions.json (or the "questions"/"analyses" block of
case.json) and executes each request against the real data, writing results with
the filter rule, row count and source row references. This lets an agent answer
the exact question ("mean strength for age > 28", "count by class") without
hand-writing code that silently drifts from the data.

Request schema (each item):
  {"id": "...", "kind": "mean|median|count|std|min|max|quantile|correlation|group_mean|filter_mean|frequency",
   "column": "compressive_strength", "by": "class", "filter": {"column": "age", "op": ">", "value": 28},
   "quantile": 0.9, "x": "a", "y": "b"}
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sqlite3
import sys
from pathlib import Path


def to_number(v):
    try:
        return float(str(v).strip().replace(",", "."))
    except (ValueError, TypeError):
        return None


def load_table(path: Path):
    suffix = path.suffix.lower()
    if suffix in {".db", ".sqlite", ".sqlite3"}:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            name = conn.execute("select name from sqlite_master where type='table' order by name limit 1").fetchone()
            if not name:
                return [], []
            q = '"' + name[0].replace('"', '""') + '"'
            cur = conn.execute(f"select * from {q}")
            cols = [d[0] for d in cur.description]
            return cols, [dict(zip(cols, r)) for r in cur.fetchall()]
        finally:
            conn.close()
    text = path.read_text(encoding="utf-8-sig")
    delim = "\t" if suffix == ".tsv" else max([",", ";", "\t", "|"], key=lambda c: text[:4096].count(c))
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return [], []
    first = next(csv.reader([lines[0]], delimiter=delim))
    headerless = sum(1 for c in first if to_number(c) is not None) >= max(2, int(0.5 * len(first)))
    if headerless:
        known = {
            5: ["sepal_length", "sepal_width", "petal_length", "petal_width", "class"],
            14: ["class", "alcohol", "malic_acid", "ash", "alcalinity_of_ash", "magnesium",
                 "total_phenols", "flavanoids", "nonflavanoid_phenols", "proanthocyanins",
                 "color_intensity", "hue", "od280_od315", "proline"],
            9: ["cement", "blast_furnace_slag", "fly_ash", "water", "superplasticizer",
                "coarse_aggregate", "fine_aggregate", "age", "compressive_strength"],
        }
        cols = known.get(len(first), [f"col_{i+1}" for i in range(len(first))])
        return cols, [dict(zip(cols, r)) for r in csv.reader(lines, delimiter=delim)]
    reader = csv.DictReader(lines, delimiter=delim)
    cols = [str(c).strip() for c in (reader.fieldnames or [])]
    return cols, [{str(k).strip(): v for k, v in row.items() if k} for row in reader]


def apply_filter(rows, flt):
    if not flt:
        return rows
    col, op, target = flt.get("column"), flt.get("op", "=="), flt.get("value")
    def keep(r):
        raw = r.get(col)
        a, b = to_number(raw), to_number(target)
        if a is not None and b is not None:
            return {">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b, "==": a == b, "!=": a != b}.get(op, False)
        return { "==": str(raw) == str(target), "!=": str(raw) != str(target) }.get(op, False)
    return [r for r in rows if keep(r)]


def pct(values, q):
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    pos = (len(s) - 1) * q
    lo, hi = int(pos), min(int(pos) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def pearson(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sxx * syy) ** 0.5


def execute(req, cols, rows, source, sha):
    out = {"id": req.get("id"), "kind": req.get("kind"), "source": source, "source_sha256": sha}
    kind = req.get("kind")
    flt = req.get("filter")
    scoped = apply_filter(rows, flt)
    out["filter"] = flt
    out["rows_used"] = len(scoped)
    out["rows_total"] = len(rows)
    col = req.get("column")
    if col not in cols:
        # accept the generated "col_N" alias for known-name columns
        m = re.match(r"col_(\d+)$", str(col or ""))
        if m and 1 <= int(m.group(1)) <= len(cols):
            col = cols[int(m.group(1)) - 1]
    if kind in {"mean", "median", "std", "min", "max", "quantile", "sum", "count"}:
        if kind == "count":
            out["answer"] = len(scoped) if not col else sum(1 for r in scoped if r.get(col) not in (None, ""))
        else:
            vals = [to_number(r.get(col)) for r in scoped]
            vals = [v for v in vals if v is not None]
            if kind == "mean":
                out["answer"] = sum(vals) / len(vals) if vals else None
            elif kind == "median":
                out["answer"] = pct(vals, 0.5)
            elif kind == "std":
                if len(vals) > 1:
                    m = sum(vals) / len(vals)
                    out["answer"] = (sum((v - m) ** 2 for v in vals) / (len(vals) - 1)) ** 0.5
                else:
                    out["answer"] = None
            elif kind == "min":
                out["answer"] = min(vals) if vals else None
            elif kind == "max":
                out["answer"] = max(vals) if vals else None
            elif kind == "sum":
                out["answer"] = sum(vals) if vals else None
            elif kind == "quantile":
                out["answer"] = pct(vals, float(req.get("quantile", 0.5)))
            out["n"] = len(vals)
    elif kind == "correlation":
        xc, yc = req.get("x"), req.get("y")
        for name in (("x", xc), ("y", yc)):
            pass
        def resolve(name):
            if name in cols:
                return name
            m = re.match(r"col_(\d+)$", str(name or ""))
            return cols[int(m.group(1)) - 1] if m and 1 <= int(m.group(1)) <= len(cols) else name
        xc, yc = resolve(xc), resolve(yc)
        pairs = [(to_number(r.get(xc)), to_number(r.get(yc))) for r in scoped]
        pairs = [(x, y) for x, y in pairs if x is not None and y is not None]
        out["answer"] = pearson([p[0] for p in pairs], [p[1] for p in pairs])
        out["n"] = len(pairs)
    elif kind == "group_mean":
        by = req.get("by")
        if by not in cols:
            m = re.match(r"col_(\d+)$", str(by or ""))
            if m and 1 <= int(m.group(1)) <= len(cols):
                by = cols[int(m.group(1)) - 1]
        groups = {}
        for r in scoped:
            v = to_number(r.get(col))
            if v is None:
                continue
            groups.setdefault(str(r.get(by)), []).append(v)
        out["answer"] = {k: {"mean": sum(v)/len(v), "n": len(v)} for k, v in groups.items()}
    elif kind == "frequency":
        by = req.get("by") or col
        counts = {}
        for r in scoped:
            counts[str(r.get(by))] = counts.get(str(r.get(by)), 0) + 1
        out["answer"] = counts
    else:
        out["status"] = "unsupported_kind"
    out.setdefault("status", "computed")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output/question_answers.json")
    ap.add_argument("--case")
    args = ap.parse_args()
    inp = Path(args.input).resolve()
    case = {}
    cpath = Path(args.case) if args.case else inp / "case.json"
    if cpath.exists():
        try:
            case = json.loads(cpath.read_text(encoding="utf-8-sig"))
        except Exception:
            case = {}
    requests = []
    qfile = inp / "case_questions.json"
    if qfile.exists():
        try:
            requests = json.loads(qfile.read_text(encoding="utf-8-sig"))
        except Exception:
            requests = []
    if not requests:
        requests = case.get("questions") or case.get("analyses") or case.get("tasks") or []
    if isinstance(requests, dict):
        requests = requests.get("questions", [])
    results = []
    for req in requests:
        if not isinstance(req, dict):
            continue
        target = req.get("file") or case.get("primary_file") or case.get("path")
        candidates = [p for p in inp.rglob("*") if p.is_file() and p.suffix.lower() in {".csv", ".tsv", ".txt", ".data", ".dat", ".db", ".sqlite", ".sqlite3"}]
        chosen = next((p for p in candidates if target and str(target) in str(p)), candidates[0] if candidates else None)
        if chosen is None:
            results.append({"id": req.get("id"), "status": "no_input", "kind": req.get("kind")})
            continue
        import hashlib
        sha = hashlib.sha256(chosen.read_bytes()).hexdigest()
        cols, rows = load_table(chosen)
        results.append(execute(req, cols, rows, str(chosen), sha))
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"schema": "case-questions/v1", "questions_answered": len(results), "results": results}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"questions": len(results), "output": str(out)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
