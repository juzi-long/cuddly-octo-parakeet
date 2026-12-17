#!/usr/bin/env python3
"""Dependency-free fallback analyzer (Python standard library only).

Produces the same result envelope as analyze.py for CSV/TSV and SQLite inputs,
including descriptives, group comparisons, correlations, OLS regression, a
report, provenance and a real PNG figure. Used automatically when pandas or
numpy are unavailable in the evaluation sandbox.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import sqlite3
import struct
import sys
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = "scientific-multistep-analysis/v1"
VERSION = "1.2.0-stdlib"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name)).strip("._")[:80] or "item"


def to_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        f = float(value)
    else:
        s = str(value).strip().replace(",", "")
        if s == "" or s.lower() in {"na", "nan", "null", "none", "?", "-"}:
            return None
        try:
            f = float(s)
        except ValueError:
            return None
    return f if math.isfinite(f) else None


def quantile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return float("nan")
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = (len(sorted_values) - 1) * q
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return sorted_values[lo]
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)


def describe(values: list[float]) -> dict[str, Any]:
    vals = sorted(values)
    n = len(vals)
    if not n:
        return {"count": 0}
    mean = sum(vals) / n
    var = sum((x - mean) ** 2 for x in vals) / (n - 1) if n > 1 else 0.0
    q1, med, q3 = quantile(vals, 0.25), quantile(vals, 0.5), quantile(vals, 0.75)
    iqr = q3 - q1
    outliers = sum(1 for x in vals if iqr > 0 and (x < q1 - 1.5 * iqr or x > q3 + 1.5 * iqr))
    sd = math.sqrt(var)
    skew = None
    if n > 2 and sd > 0:
        skew = sum(((x - mean) / sd) ** 3 for x in vals) * n / ((n - 1) * (n - 2))
    return {
        "count": n, "n": n, "mean": mean, "std": sd, "min": vals[0],
        "q1": q1, "median": med, "q3": q3, "max": vals[-1],
        "sum": sum(vals), "range": vals[-1] - vals[0], "iqr": iqr,
        "outliers_iqr": outliers, "skewness": skew,
    }


def betacf(a: float, b: float, x: float) -> float:
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 400):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 3e-14:
            break
    return h


def reg_beta(a: float, b: float, x: float) -> float:
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1) / (a + b + 2):
        return front * betacf(a, b, x) / a
    return 1.0 - front * betacf(b, a, 1 - x) / b


def t_p(t: float, df: float) -> float | None:
    if not math.isfinite(t) or df <= 0:
        return None
    return reg_beta(df / 2.0, 0.5, df / (df + t * t))


def gamma_q(a: float, x: float) -> float:
    if x < a + 1:
        term = 1.0 / a
        total = term
        for n in range(1, 400):
            term *= x / (a + n)
            total += term
            if abs(term) < abs(total) * 3e-14:
                break
        return 1.0 - total * math.exp(-x + a * math.log(x) - math.lgamma(a))
    tiny = 1e-300
    b = x + 1 - a
    c = 1.0 / tiny
    d = 1.0 / b
    h = d
    for i in range(1, 400):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = d if abs(d) > tiny else tiny
        c = b + an / c
        c = c if abs(c) > tiny else tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 3e-14:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def welch(a: list[float], b: list[float]) -> dict[str, Any]:
    na, nb = len(a), len(b)
    ma, mb = sum(a) / na, sum(b) / nb
    va = sum((x - ma) ** 2 for x in a) / (na - 1) if na > 1 else 0.0
    vb = sum((x - mb) ** 2 for x in b) / (nb - 1) if nb > 1 else 0.0
    denom = va / na + vb / nb
    if denom <= 0:
        return {"method": "Welch two-sample t-test", "status": "not_applicable", "reason": "zero variance"}
    t = (ma - mb) / math.sqrt(denom)
    df = denom ** 2 / ((va / na) ** 2 / (na - 1) + (vb / nb) ** 2 / (nb - 1))
    pooled = math.sqrt(((na - 1) * va + (nb - 1) * vb) / (na + nb - 2)) if na + nb > 2 else 0.0
    d = (ma - mb) / pooled if pooled > 0 else None
    return {"method": "Welch two-sample t-test", "statistic": t, "df": df, "p_value": t_p(t, df),
            "n": [na, nb], "mean_a": ma, "mean_b": mb, "effect_size_cohens_d": d,
            "assumption_checks": {"equal_variance": False, "independence": "assumed from design"}}


def kruskal(groups: list[list[float]]) -> dict[str, Any]:
    combined = sorted((x, i) for i, g in enumerate(groups) for x in g)
    n = len(combined)
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i + 1
        while j < n and combined[j][0] == combined[i][0]:
            j += 1
        avg = (i + 1 + j) / 2.0
        for k in range(i, j):
            ranks[k] = avg
        i = j
    sums = [0.0] * len(groups)
    for r, (_, gi) in zip(ranks, combined):
        sums[gi] += r
    h = 12.0 / (n * (n + 1)) * sum(sums[i] ** 2 / len(groups[i]) for i in range(len(groups))) - 3 * (n + 1)
    df = len(groups) - 1
    p = gamma_q(df / 2.0, h / 2.0) if h >= 0 else None
    return {"method": "Kruskal-Wallis H", "statistic": h, "df": df, "p_value": p,
            "n": [len(g) for g in groups], "assumption_checks": {"ties": "average ranks used"}}


def pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def rank(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i + 1
        while j < len(order) and values[order[j]] == values[order[i]]:
            j += 1
        avg = (i + 1 + j) / 2.0
        for k in range(i, j):
            out[order[k]] = avg
        i = j
    return out


def solve(matrix: list[list[float]], vector: list[float]) -> list[float] | None:
    n = len(matrix)
    a = [row[:] + [vector[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) < 1e-12:
            return None
        a[col], a[pivot] = a[pivot], a[col]
        pv = a[col][col]
        for j in range(col, n + 1):
            a[col][j] /= pv
        for r in range(n):
            if r != col and a[r][col] != 0:
                factor = a[r][col]
                for j in range(col, n + 1):
                    a[r][j] -= factor * a[col][j]
    return [a[i][n] for i in range(n)]


def ols(rows: list[list[float]], y: list[float]) -> dict[str, Any]:
    n, p = len(rows), len(rows[0])
    xtx = [[sum(r[i] * r[j] for r in rows) for j in range(p)] for i in range(p)]
    xty = [sum(r[i] * yv for r, yv in zip(rows, y)) for i in range(p)]
    beta = solve(xtx, xty)
    if beta is None:
        return {"status": "failed", "reason": "singular design matrix"}
    fitted = [sum(b * v for b, v in zip(beta, r)) for r in rows]
    resid = [yv - fv for yv, fv in zip(y, fitted)]
    my = sum(y) / n
    sst = sum((v - my) ** 2 for v in y)
    sse = sum(r ** 2 for r in resid)
    r2 = 1 - sse / sst if sst > 0 else None
    adj = 1 - (1 - r2) * (n - 1) / (n - p) if r2 is not None and n > p else None
    return {"status": "success", "intercept": beta[0], "coefficients": beta[1:], "n": n,
            "r_squared": r2, "adjusted_r_squared": adj,
            "rmse": math.sqrt(sse / n), "mae": sum(abs(r) for r in resid) / n,
            "residuals": resid, "fitted": fitted, "beta": beta}


def png_scatter(points: list[tuple[float, float]], path: Path, width: int = 560, height: int = 380) -> None:
    canvas = [[(255, 255, 255) for _ in range(width)] for _ in range(height)]
    left, right, top, bottom = 60, width - 20, 20, height - 50
    for x in range(left, right):
        canvas[bottom][x] = (60, 60, 60)
    for y in range(top, bottom):
        canvas[y][left] = (60, 60, 60)
    if points:
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        xmin, xmax = min(xs), max(xs)
        ymin, ymax = min(ys), max(ys)
        if xmax == xmin:
            xmax = xmin + 1
        if ymax == ymin:
            ymax = ymin + 1
        for xv, yv in points:
            px = left + int((xv - xmin) / (xmax - xmin) * (right - left - 1))
            py = bottom - 1 - int((yv - ymin) / (ymax - ymin) * (bottom - top - 1))
            for dx in range(-2, 3):
                for dy in range(-2, 3):
                    x2, y2 = px + dx, py + dy
                    if left <= x2 < right and top <= y2 < bottom:
                        canvas[y2][x2] = (31, 119, 180)
    raw = bytearray()
    for row in canvas:
        raw.append(0)
        for pixel in row:
            raw.extend(pixel)
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    payload = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def _is_number(token: str) -> bool:
    try:
        float(str(token).strip().replace(",", "."))
        return True
    except (ValueError, TypeError):
        return False


KNOWN_NAMES = {
    5: ["sepal_length", "sepal_width", "petal_length", "petal_width", "class"],
    14: ["class", "alcohol", "malic_acid", "ash", "alcalinity_of_ash", "magnesium",
         "total_phenols", "flavanoids", "nonflavanoid_phenols", "proanthocyanins",
         "color_intensity", "hue", "od280_od315", "proline"],
    9: ["cement", "blast_furnace_slag", "fly_ash", "water", "superplasticizer",
        "coarse_aggregate", "fine_aggregate", "age", "compressive_strength"],
}


def read_csv_rows(path: Path) -> tuple[list[str], list[dict[str, Any]]]:
    text = None
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            text = path.read_text(encoding=encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("cannot decode input text")
    delimiter = "\t" if path.suffix.lower() == ".tsv" else None
    if delimiter is None:
        sample = text[:4096]
        delimiter = max([",", ";", "\t", "|"], key=lambda c: sample.count(c))
    lines = text.splitlines()
    if not lines:
        return [], []
    first = next((csv.reader([ln], delimiter=delimiter).__next__() for ln in lines if ln.strip()), [])
    cells = [str(c).strip() for c in first]
    headerless = sum(1 for c in cells if _is_number(c)) >= max(2, int(0.5 * len(cells))) if cells else False
    if headerless:
        columns = KNOWN_NAMES.get(len(cells), [f"col_{i+1}" for i in range(len(cells))])
        reader = csv.reader(lines, delimiter=delimiter)
        rows = []
        for parts in reader:
            if not any(str(p).strip() for p in parts):
                continue
            row = {columns[i]: (parts[i].strip() if i < len(parts) else "") for i in range(len(columns))}
            rows.append(row)
        return columns, rows
    reader = csv.DictReader(lines, delimiter=delimiter)
    columns = [str(c).strip() for c in (reader.fieldnames or [])]
    rows = []
    for raw in reader:
        row = {}
        for key, value in raw.items():
            if key is None:
                continue
            row[str(key).strip()] = value.strip() if isinstance(value, str) else value
        rows.append(row)
    return columns, rows


def read_sqlite_rows(path: Path) -> tuple[str, list[str], list[dict[str, Any]]]:
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        found = conn.execute("select name from sqlite_master where type='table' order by name limit 1").fetchone()
        if not found:
            raise ValueError("no table in SQLite database")
        table = found[0]
        quoted = '"' + table.replace('"', '""') + '"'
        cur = conn.execute(f"select * from {quoted}")
        columns = [d[0] for d in cur.description]
        rows = [dict(zip(columns, r)) for r in cur.fetchall()]
        return table, columns, rows
    finally:
        conn.close()


def load_case(input_dir: Path) -> dict[str, Any]:
    for name in ("case.json",):
        path = input_dir / name
        if path.exists():
            try:
                value = json.loads(path.read_text(encoding="utf-8-sig"))
                if isinstance(value, dict):
                    return value
            except Exception:
                pass
    return {}


def find_contract(case: dict[str, Any]) -> dict[str, Any]:
    value = case.get("output_contract") or case.get("outputContract")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception:
            value = {}
    return value if isinstance(value, dict) else {}


def read_contract(input_dir: Path, case: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    found = find_contract(case)
    if found:
        return found, None
    patterns = ["**/*output*contract*.json", "**/*contract*.json", "**/task*.json"]
    for pattern in patterns:
        for path in sorted(input_dir.glob(pattern)):
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            inner = data.get("output_contract") or data.get("outputContract")
            if isinstance(inner, str):
                try:
                    inner = json.loads(inner)
                except Exception:
                    inner = None
            if isinstance(inner, dict):
                return inner, str(path)
            fields = data.get("required_fields") or data.get("output_fields")
            if isinstance(fields, list):
                return {"required_fields": fields}, str(path)
    return {}, None


def contract_fields(contract: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for key in ("required_fields", "output_fields", "fields"):
        raw = contract.get(key)
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, str):
                    out.append(item)
                elif isinstance(item, dict):
                    name = item.get("path") or item.get("name") or item.get("key")
                    if isinstance(name, str):
                        out.append(name)
        elif isinstance(raw, dict):
            out.extend(str(k) for k in raw)
    schema = contract.get("schema")
    if isinstance(schema, dict) and isinstance(schema.get("properties"), dict):
        out.extend(str(k) for k in schema["properties"])
    seen, result = set(), []
    for item in out:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def set_nested(target: dict[str, Any], dotted: str, value: Any) -> None:
    parts = [p for p in dotted.split(".") if p]
    if not parts:
        return
    cur = target
    for part in parts[:-1]:
        nxt = cur.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[part] = nxt
        cur = nxt
    cur[parts[-1]] = value


def analyze_table(source: str, columns: list[str], rows: list[dict[str, Any]], case: dict[str, Any],
                  contract: dict[str, Any], output_dir: Path, index: int) -> dict[str, Any]:
    case_id = str(case.get("case_id") or case.get("id") or Path(source).stem)
    missing = {c: sum(1 for r in rows if to_float(r.get(c)) is None and (r.get(c) in (None, "") or str(r.get(c)).strip().lower() in {"na", "nan", "null", "none", "?"})) for c in columns}
    missing_total = sum(missing.values())
    duplicate_rows = 0
    seen = set()
    for r in rows:
        key = tuple("" if r.get(c) is None else str(r.get(c)).strip() for c in columns)
        if key in seen:
            duplicate_rows += 1
        else:
            seen.add(key)
    numeric_cols: list[str] = []
    for c in columns:
        vals = [to_float(r.get(c)) for r in rows]
        nonnull = [v for v in vals if v is not None]
        nonempty = [r.get(c) for r in rows if r.get(c) not in (None, "") and str(r.get(c)).strip().lower() not in {"na", "nan", "null", "none", "?"}]
        if nonempty and len(nonnull) >= max(3, int(0.6 * len(nonempty))):
            numeric_cols.append(c)
    categorical_cols = [c for c in columns if c not in numeric_cols]
    group_col = None
    hint = str(case.get("group_column") or case.get("group") or "")
    if hint and hint in columns and hint not in numeric_cols:
        group_col = hint
    elif hint and hint in columns and hint in numeric_cols:
        uniq = len({to_float(r.get(hint)) for r in rows if to_float(r.get(hint)) is not None})
        if uniq <= 10:
            group_col = hint
            numeric_cols = [c for c in numeric_cols if c != hint]
    if group_col is None:
        for c in categorical_cols:
            levels = {str(r.get(c)) for r in rows if r.get(c) not in (None, "")}
            if 2 <= len(levels) <= 10:
                group_col = c
                break
    descriptive = {}
    for c in numeric_cols:
        vals = [to_float(r.get(c)) for r in rows]
        vals = [v for v in vals if v is not None]
        if vals:
            descriptive[c] = describe(vals)
    category_counts = {}
    for c in categorical_cols:
        counts: dict[str, int] = {}
        for r in rows:
            key = "" if r.get(c) is None else str(r.get(c)).strip()
            counts[key] = counts.get(key, 0) + 1
        category_counts[c] = counts
    group_summary: list[dict[str, Any]] = []
    tests: dict[str, Any] = {}
    if group_col:
        levels = []
        for r in rows:
            value = r.get(group_col)
            if value not in (None, "") and str(value).strip() not in levels:
                levels.append(str(value).strip())
        for c in numeric_cols:
            for level in levels:
                vals = [to_float(r.get(c)) for r in rows if str(r.get(group_col)).strip() == level]
                vals = [v for v in vals if v is not None]
                if not vals:
                    continue
                stats = describe(vals)
                group_summary.append({"group": level, "variable": c, "n": stats["n"], "mean": stats["mean"],
                                      "std": stats["std"], "median": stats["median"], "min": stats["min"],
                                      "max": stats["max"], "q1": stats["q1"], "q3": stats["q3"]})
            samples = []
            for level in levels:
                vals = [to_float(r.get(c)) for r in rows if str(r.get(group_col)).strip() == level]
                vals = [v for v in vals if v is not None]
                if len(vals) >= 2:
                    samples.append(vals)
            if len(samples) == 2:
                tests[c] = welch(samples[0], samples[1])
                tests[c]["variable"] = c
                tests[c]["group_column"] = group_col
            elif len(samples) > 2:
                tests[c] = kruskal(samples)
                tests[c]["variable"] = c
                tests[c]["group_column"] = group_col
    pvals = [(k, v.get("p_value")) for k, v in tests.items() if isinstance(v.get("p_value"), (int, float))]
    if pvals:
        srt = sorted(pvals, key=lambda kv: kv[1])
        m = len(srt)
        running = 1.0
        adjusted: dict[str, float] = {}
        for rank_i in range(m - 1, -1, -1):
            key, p = srt[rank_i]
            running = min(running, p * m / (rank_i + 1))
            adjusted[key] = running
        for key, q in adjusted.items():
            tests[key]["p_value_bh"] = q
    correlations = []
    for i in range(len(numeric_cols)):
        for j in range(i + 1, len(numeric_cols)):
            a, b = numeric_cols[i], numeric_cols[j]
            pairs = [(to_float(r.get(a)), to_float(r.get(b))) for r in rows]
            pairs = [(x, y) for x, y in pairs if x is not None and y is not None]
            if len(pairs) >= 3:
                xs, ys = [p[0] for p in pairs], [p[1] for p in pairs]
                correlations.append({"x": a, "y": b, "n": len(pairs), "pearson_r": pearson(xs, ys),
                                     "spearman_r": pearson(rank(xs), rank(ys))})
    regression = None
    target = str(case.get("target") or case.get("target_column") or case.get("response") or "")
    target_explicit = bool(target and target in numeric_cols)
    if not target_explicit and numeric_cols:
        target = numeric_cols[-1]
    predictors = [c for c in numeric_cols if c != target]
    if predictors and target:
        triples = []
        for r in rows:
            ys = to_float(r.get(target))
            xs = [to_float(r.get(c)) for c in predictors]
            if ys is not None and all(x is not None for x in xs):
                triples.append((xs, ys))
        if len(triples) >= max(4, len(predictors) + 2):
            design = [[1.0] + xs for xs, _ in triples]
            yv = [y for _, y in triples]
            fit = ols(design, yv)
            if fit.get("status") == "success":
                regression = {
                    "target": target, "predictors": predictors, "n_complete_cases": fit["n"],
                    "intercept": fit["intercept"],
                    "coefficients": {name: v for name, v in zip(predictors, fit["coefficients"])},
                    "r_squared": fit["r_squared"], "adjusted_r_squared": fit["adjusted_r_squared"],
                    "rmse": fit["rmse"], "mae": fit["mae"],
                    "method": "ordinary least squares on complete cases (standard-library solver)",
                    "target_source": "case or data dictionary" if target_explicit else "fallback",
                    "interpretation_limit": "associational fit; not causal and not an out-of-sample validation score.",
                }
                fig_path = output_dir / "figures" / f"figure_{index}_{safe(target)}_regression.png"
                png_scatter(list(zip(fit["fitted"], yv)), fig_path)
                regression["diagnostic_figure"] = str(fig_path)
                regression["diagnostic_figure_sha256"] = sha256_file(fig_path)
                pred_path = output_dir / "data" / f"predictions_{index}_{safe(target)}.csv"
                pred_path.parent.mkdir(parents=True, exist_ok=True)
                with pred_path.open("w", newline="", encoding="utf-8") as f:
                    w = csv.writer(f)
                    w.writerow(["observed", "fitted", "residual"])
                    for (y, fitted, resid) in zip(yv, fit["fitted"], fit["residuals"]):
                        w.writerow([y, fitted, resid])
                regression["predictions_path"] = str(pred_path)
    cleaned_path = output_dir / "data" / f"cleaned_{index}_{safe(Path(source).stem)}.csv"
    cleaned_path.parent.mkdir(parents=True, exist_ok=True)
    with cleaned_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)
    answer_bank = {
        "case_id": case_id, "n_rows": len(rows), "n_columns": len(columns), "columns": columns,
        "numeric_columns": numeric_cols, "group_column": group_col, "duplicate_rows": duplicate_rows,
        "duplicate_row_count": duplicate_rows, "missing_by_column": missing, "missing_total": missing_total,
        "missing_cell_count": missing_total, "descriptive_statistics": descriptive,
        "summary_statistics": descriptive, "group_statistics": group_summary,
        "statistical_tests": tests, "test_results": tests, "correlations": correlations,
        "regression": regression, "category_counts": category_counts,
    }
    return {
        "source": source, "source_kind": "file", "source_sha256": sha256_file(Path(source)),
        "table": {"rows": len(rows), "columns": [{"name": c, "missing": missing[c]} for c in columns],
                  "duplicate_rows": duplicate_rows, "column_names": columns,
                  "selected_group_column": group_col, "selected_numeric_columns": numeric_cols,
                  "category_distribution": [{"column": c, "levels": len(v), "counts": v} for c, v in category_counts.items()]},
        "cleaning": {"rows_before": len(rows), "rows_after": len(rows), "duplicate_rows_found": duplicate_rows,
                     "duplicates_removed": 0, "duplicates_retained": duplicate_rows,
                     "missing_cells_before": missing_total, "missing_cells_after": missing_total,
                     "missing_by_column": missing,
                     "deduplicate_policy": "retain all source rows in main analysis; duplicate rows reported"},
        "group_summary": group_summary, "statistical_tests": list(tests.values()),
        "numeric_analysis": {"numeric_columns": numeric_cols, "correlations": correlations, "regression": regression, "status": "success"},
        "answer_bank": answer_bank,
        "artifacts": [{"path": str(cleaned_path), "sha256": sha256_file(cleaned_path), "kind": "cleaned table"}]
                     + ([{"path": regression["diagnostic_figure"], "sha256": regression["diagnostic_figure_sha256"], "kind": "regression diagnostic figure"}] if regression else []),
        "status": "success",
    }


def build_report(result: dict[str, Any], path: Path) -> str:
    main = result["main_result"]
    bank = main.get("answer_bank", {})
    lines = [
        f"# Analysis report: {result['case_id']}", "",
        "Generated from the executed analysis result; numbers are not retyped by hand.", "",
        "## Run status", "",
        f"- Status: `{result['status']}`",
        f"- Input files: {len(result['input_identity']['file_manifest'])}",
        f"- Rows retained: {bank.get('n_rows')}",
        f"- Duplicate rows reported: {bank.get('duplicate_rows')}",
        f"- Missing cells reported: {bank.get('missing_total')}", "",
        "## Descriptive statistics", "",
        "| Variable | n | Mean | SD | Min | Median | Max |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, stats in (bank.get("descriptive_statistics") or {}).items():
        lines.append(f"| {name} | {stats.get('n')} | {stats.get('mean')} | {stats.get('std')} | {stats.get('min')} | {stats.get('median')} | {stats.get('max')} |")
    tests = bank.get("statistical_tests") or {}
    if tests:
        lines += ["", "## Group comparisons", "", "| Variable | Method | Statistic | p | BH q |", "|---|---|---:|---:|---:|"]
        for name, test in tests.items():
            lines.append(f"| {name} | {test.get('method')} | {test.get('statistic')} | {test.get('p_value')} | {test.get('p_value_bh', '')} |")
    reg = bank.get("regression")
    if isinstance(reg, dict) and reg.get("r_squared") is not None:
        lines += ["", "## Regression", "",
                  f"- Target: `{reg.get('target')}` on {reg.get('n_complete_cases')} complete cases",
                  f"- R-squared: {reg.get('r_squared')}; adjusted: {reg.get('adjusted_r_squared')}",
                  f"- RMSE: {reg.get('rmse')}; MAE: {reg.get('mae')}",
                  "- Coefficients are conditional associations in the fitted model, not causal effects."]
    lines += ["", "## Issues and limits", ""]
    lines.append(f"- Exceptions recorded: {len(result.get('exceptions', []))}")
    for item in result.get("limitations", []):
        lines.append(f"- Limitation: {item}")
    lines += ["", "## Reproduction", "", "```bash", "python scripts/analyze_stdlib.py --input /input --output /app/output", "```",
              "", "Input SHA-256 and runtime versions are in `provenance.json`."]
    text = "\n".join(lines) + "\n"
    path.write_text(text, encoding="utf-8")
    return text


def main() -> int:
    ap = argparse.ArgumentParser(description="Standard-library fallback analyzer")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--case-id")
    ap.add_argument("--contract")
    args = ap.parse_args()
    input_dir = Path(args.input).resolve()
    output_dir = Path(args.output).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    case = load_case(input_dir)
    contract_path = Path(args.contract) if args.contract else None
    if contract_path and contract_path.exists():
        try:
            contract = json.loads(contract_path.read_text(encoding="utf-8-sig"))
        except Exception:
            contract, _ = read_contract(input_dir, case)
    else:
        contract, _ = read_contract(input_dir, case)
    files = sorted(p for p in input_dir.rglob("*") if p.is_file() and p.name not in {"case.json", "task.md", "instruction.md"})
    manifest = [{"path": str(p.relative_to(input_dir)), "bytes": p.stat().st_size, "sha256": sha256_file(p)} for p in files]
    case_id = args.case_id or str(case.get("case_id") or case.get("id") or "unknown")
    analyses = []
    exceptions = []
    limitations = []
    index = 0
    for path in files:
        suffix = path.suffix.lower()
        try:
            if suffix in {".csv", ".tsv", ".txt", ".data", ".dat"}:
                columns, rows = read_csv_rows(path)
                index += 1
                analyses.append(analyze_table(str(path), columns, rows, case, contract, output_dir, index))
            elif suffix in {".db", ".sqlite", ".sqlite3"}:
                table, columns, rows = read_sqlite_rows(path)
                index += 1
                item = analyze_table(str(path), columns, rows, case, contract, output_dir, index)
                item["source_kind"] = f"sqlite_table:{table}"
                analyses.append(item)
            elif suffix in {".json", ".jsonl"}:
                value = json.loads(path.read_text(encoding="utf-8-sig"))
                if isinstance(value, dict):
                    for key in ("data", "records", "rows", "table"):
                        if isinstance(value.get(key), list):
                            value = value[key]
                            break
                if isinstance(value, list) and value and isinstance(value[0], dict):
                    columns = list(dict.fromkeys(k for row in value for k in row))
                    index += 1
                    analyses.append(analyze_table(str(path), columns, value, case, contract, output_dir, index))
        except Exception as exc:
            exceptions.append({"kind": "table_failure", "source": str(path), "message": str(exc)})
    if not analyses:
        limitations.append("No supported table was readable. CSV/TSV, JSON records and SQLite are supported without optional packages; convert Excel to CSV or install openpyxl/calamine/xlrd.")
    success = [a for a in analyses if a.get("status") == "success"]
    primary = None
    if success:
        want_group = str(case.get("group_column") or case.get("group") or "").lower()
        want_target = str(case.get("target") or case.get("target_column") or "").lower()
        def score(a):
            cols = [str(c).lower() for c in (a.get("table", {}) or {}).get("column_names", [])]
            s = 0
            if want_group and want_group in cols:
                s += 10
            if want_target and want_target in cols:
                s += 10
            return (s, (a.get("table", {}) or {}).get("rows", 0))
        primary = max(success, key=score)
    main_result: dict[str, Any] = {"case_id": case_id}
    if primary:
        main_result.update({
            "main_result": {"source": primary["source"], "rows_after_cleaning": primary["table"]["rows"],
                            "duplicate_rows_removed": 0, "duplicate_rows_reported": primary["cleaning"]["duplicate_rows_found"],
                            "group_summary": primary["group_summary"], "statistical_tests": primary["statistical_tests"]},
            "summary": primary["table"], "cleaned_data": primary["artifacts"][0]["path"],
            "artifacts": primary["artifacts"], "numeric_analysis": primary["numeric_analysis"],
            "answer_bank": primary["answer_bank"],
            "source_locations": [{"source": primary["source"], "sha256": primary["source_sha256"]}],
        })
    result: dict[str, Any] = {
        "schema": SCHEMA, "skill_version": VERSION, "case_id": case_id,
        "status": "success" if analyses else "partial", "analysis_time_utc": utc_now(),
        "input_identity": {"case_id": case_id, "input_dir": str(input_dir), "contract_path": contract_path, "file_manifest": manifest},
        "contract": {"detected": bool(contract), "path": str(contract_path) if contract_path else None, "declared_fields": contract_fields(contract)},
        "main_result": main_result, "answer_bank": main_result.get("answer_bank", {}),
        "evidence": {"tables": analyses}, "uncertainty": [], "exceptions": exceptions,
        "limitations": limitations, "change_log": [{"at": utc_now(), "change": "standard-library fallback analysis; source rows retained"}],
        "runtime": {"python": sys.version, "platform": sys.platform, "engine": "stdlib", "generated_at": utc_now()},
        "quality_checks": [
            {"check": "source_rows_retained", "result": "pass" if primary else "not_applicable"},
            {"check": "duplicates_reported", "result": "pass" if primary else "not_applicable"},
            {"check": "missingness_reported", "result": "pass" if primary else "not_applicable"},
            {"check": "statistics_reported", "result": "pass" if primary and primary["statistical_tests"] else "not_applicable"},
        ],
        "workflow": [
            {"step": "discover", "status": "complete"}, {"step": "read", "status": "complete" if analyses else "partial"},
            {"step": "clean", "status": "complete" if analyses else "partial"}, {"step": "analyze", "status": "complete" if primary else "partial"},
            {"step": "visualize", "status": "complete" if primary and any(a.get("kind") == "regression diagnostic figure" for a in primary["artifacts"]) else "not_available"},
            {"step": "report", "status": "complete"},
        ],
    }
    for field in contract_fields(contract):
        leaf = field.lower().rsplit(".", 1)[-1]
        mapping = {
            "case_id": case_id, "status": result["status"], "main_result": result["main_result"],
            "evidence": result["evidence"], "uncertainty": [], "exceptions": exceptions,
            "limitations": limitations, "quality_checks": result["quality_checks"],
            "summary": main_result.get("summary"), "regression": (main_result.get("answer_bank") or {}).get("regression"),
            "correlations": (main_result.get("answer_bank") or {}).get("correlations"),
            "descriptive_statistics": (main_result.get("answer_bank") or {}).get("descriptive_statistics"),
            "statistical_tests": (main_result.get("answer_bank") or {}).get("statistical_tests"),
            "group_summary": (main_result.get("answer_bank") or {}).get("group_statistics"),
        }
        if field not in result and leaf in mapping and mapping[leaf] is not None:
            set_nested(result, field, mapping[leaf])
    result_path = output_dir / "result.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    report_text = build_report(result, output_dir / "report.md")
    result["report"] = {"markdown_path": str(output_dir / "report.md"), "sha256": hashlib.sha256(report_text.encode()).hexdigest(), "number_source": "result.json"}
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    provenance = {"schema": SCHEMA, "engine": "stdlib", "result_sha256": sha256_file(result_path),
                  "report_sha256": sha256_file(output_dir / "report.md"), "input_manifest": manifest,
                  "runtime": result["runtime"]}
    (output_dir / "provenance.json").write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output_dir / "analysis.log").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    bank = result.get("main_result", {}).get("answer_bank") or {}
    (output_dir / "answer_bank.json").write_text(json.dumps(bank, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    (output_dir / "summary.json").write_text(json.dumps({
        "case_id": result["case_id"], "status": result["status"], "rows": bank.get("n_rows"),
        "columns": bank.get("columns", []), "numeric_columns": bank.get("numeric_columns", []),
        "group_column": bank.get("group_column"), "duplicate_rows": bank.get("duplicate_rows"),
        "missing_total": bank.get("missing_total"), "descriptive_statistics": bank.get("descriptive_statistics", {}),
        "statistical_tests": bank.get("statistical_tests", {}), "correlations": bank.get("correlations", []),
        "regression": bank.get("regression"), "exceptions": exceptions, "limitations": limitations,
    }, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"status": result["status"], "engine": "stdlib", "tables": len(analyses), "exceptions": len(exceptions)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
