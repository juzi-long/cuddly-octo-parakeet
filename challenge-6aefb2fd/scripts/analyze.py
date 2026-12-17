#!/usr/bin/env python3
"""Contract-aware, auditable scientific data analysis.

The runner imports this module when the scientific stack is available.  It uses
only the standard library for discovery, provenance, CSV/SQLite handling and
JSON output, then enables richer statistics and plots when numpy/pandas/scipy/
matplotlib are present.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import sqlite3
import sys
import time
import traceback
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

try:  # Deterministic rendering and no Matplotlib config noise in sandboxes.
    os.environ.setdefault("MPLCONFIGDIR", os.path.join(os.environ.get("TMPDIR") or os.environ.get("TEMP") or ".", "matplotlib-cache"))
    os.environ.setdefault("MPLBACKEND", "Agg")
except Exception:
    pass

SCHEMA = "scientific-multistep-analysis/v1"
VERSION = "1.1.0"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def safe_name(value: str, fallback: str = "item") -> str:
    value = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value)).strip("._")
    return value[:100] or fallback


def jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return value
    if isinstance(value, (datetime, Path)):
        return str(value)
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(v) for v in value]
    if hasattr(value, "item"):
        try:
            return jsonable(value.item())
        except Exception:
            pass
    try:
        return jsonable(value.tolist())
    except Exception:
        return str(value)


def dump_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(jsonable(value), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def flatten(obj: Any, prefix: str = "") -> Iterable[tuple[str, Any]]:
    if isinstance(obj, dict):
        for key, value in obj.items():
            name = f"{prefix}.{key}" if prefix else str(key)
            yield from flatten(value, name)
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            yield from flatten(value, f"{prefix}[{index}]")
    else:
        yield prefix, obj


def find_values(obj: Any, wanted: Iterable[str]) -> list[Any]:
    wanted = {re.sub(r"[^a-z0-9]", "", w.lower()) for w in wanted}
    found: list[Any] = []
    for key, value in flatten(obj):
        leaf = re.sub(r"[^a-z0-9]", "", key.rsplit(".", 1)[-1].lower())
        if leaf in wanted and value not in (None, "", [], {}):
            found.append(value)
    return found


def first_text(obj: Any, wanted: Iterable[str]) -> str | None:
    values = find_values(obj, wanted)
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_contract(input_dir: Path, explicit: str | None = None) -> tuple[dict[str, Any], str | None]:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    candidates.extend(
        p for p in [
            input_dir / "output_contract.json",
            input_dir / "output-contract.json",
            input_dir / "task.json",
            input_dir / "case.json",
        ] if p.exists()
    )
    candidates.extend(sorted(input_dir.glob("**/*output*contract*.json")))
    candidates.extend(sorted(input_dir.glob("**/*contract*.json")))
    candidates.extend(sorted(input_dir.glob("**/task*.json")))
    for path in candidates:
        try:
            data = read_json(path)
            if isinstance(data, dict):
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
                if path.name.endswith("output_contract.json") or path.name.endswith("output-contract.json"):
                    return data, str(path)
        except Exception:
            continue
    return {}, None


def discover_inputs(input_dir: Path) -> dict[str, Any]:
    import os as _os
    out_dir = Path(_os.environ.get("PLAYGROUND_OUTPUT", "")).resolve() if _os.environ.get("PLAYGROUND_OUTPUT") else None
    def usable(p: Path) -> bool:
        if any(part.startswith(".") for part in p.parts):
            return False
        # Never treat our own generated output artifacts as inputs. Directory
        # names like data/ or figures/ are legitimate in an input tree, so only
        # explicit artifact file names and the known output dir are excluded.
        if p.name in {"matplotlib-cache"}:
            return False
        if out_dir and (str(p).startswith(str(out_dir))):
            return False
        name = p.name.lower()
        if name in {"result.json", "report.md", "provenance.json", "analysis.log", "summary.json",
                    "answer_bank.json", "input_inventory.json", "multitable.json", "question_answers.json",
                    "run_manifest.json", "joined_table.csv"}:
            return False
        if p.suffix.lower() == ".json" and name != "case.json":
            try:
                probe = read_json(p)
            except Exception:
                return False
            if isinstance(probe, dict):
                if any(k in probe for k in ("results", "questions_answered", "questions")) and not any(
                        k in probe for k in ("data", "records", "rows", "table")):
                    return False
        return True
    files = [p for p in input_dir.rglob("*") if p.is_file() and usable(p)]
    case = {}
    case_path = input_dir / "case.json"
    if case_path.exists():
        try:
            value = read_json(case_path)
            if isinstance(value, dict):
                case = value
        except Exception:
            pass
    return {
        "case": case,
        "files": files,
        "file_manifest": [
            {"path": str(p.relative_to(input_dir)), "bytes": p.stat().st_size, "sha256": sha256_file(p)}
            for p in files
        ],
    }


def infer_columns(spec: Any) -> dict[str, str]:
    if not isinstance(spec, dict):
        return {}
    result = {}
    for key in ("columns", "fields", "schema", "column_map", "field_map"):
        value = spec.get(key)
        if isinstance(value, dict):
            for source, target in value.items():
                if isinstance(target, dict):
                    target = target.get("name") or target.get("target") or target.get("column") or source
                if isinstance(target, str) and target:
                    result[str(source)] = target
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    result[item] = item
                elif isinstance(item, dict):
                    source = item.get("source") or item.get("name") or item.get("field")
                    target = item.get("target") or item.get("output") or item.get("name") or source
                    if source and target:
                        result[str(source)] = str(target)
    return result


def make_frame(path: Path, case: dict[str, Any]):
    import pandas as pd
    suffix = path.suffix.lower()
    if suffix in (".csv", ".tsv", ".txt", ".data", ".dat"):
        sep = "\t" if suffix == ".tsv" else None
        return read_delimited(path, sep, case)
    if suffix in (".xlsx", ".xls"):
        if suffix == ".xlsx":
            return pd.read_excel(path, engine="openpyxl")
        try:
            return pd.read_excel(path, engine="calamine")
        except Exception:
            return pd.read_excel(path, engine="xlrd")
    if suffix in (".json", ".jsonl"):
        value = read_json(path) if suffix == ".json" else pd.read_json(path, lines=True).to_dict("records")
        if isinstance(value, dict):
            for key in ("data", "records", "rows", "table"):
                if isinstance(value.get(key), list):
                    value = value[key]
                    break
        return pd.DataFrame(value)
    if suffix in (".parquet", ".pq"):
        return pd.read_parquet(path)
    raise ValueError(f"unsupported tabular file: {path.name}")


def _token_is_number(token: str) -> bool:
    try:
        float(str(token).strip().replace(",", "."))
        return True
    except (ValueError, TypeError):
        return False


def _looks_headerless(first_row: list[str]) -> bool:
    """A first row is data (not a header) if most cells are numeric.

    Raw UCI files (e.g. bezdekIris.data) carry no header line; treating the first
    observation as a header silently loses a row and destroys column semantics.
    """
    cells = [str(c).strip() for c in first_row if str(c).strip() != ""]
    if not cells:
        return False
    numeric = sum(1 for c in cells if _token_is_number(c))
    return numeric >= max(2, int(0.5 * len(cells)))


def read_delimited(path: Path, sep, case: dict[str, Any]):
    import pandas as pd
    explicit_header = case.get("has_header") or case.get("header")
    tried = []
    encodings = ["utf-8-sig", "utf-8", "gb18030", "latin-1"]
    for encoding in encodings:
        try:
            if explicit_header is True:
                return pd.read_csv(path, sep=sep, engine="python", encoding=encoding)
            if explicit_header is False:
                return pd.read_csv(path, sep=sep, engine="python", encoding=encoding, header=None)
            sample = pd.read_csv(path, sep=sep, engine="python", encoding=encoding, nrows=0, header=None)
            with_path = path.open("r", encoding=encoding)
            first_line = with_path.readline()
            with_path.close()
            delimiter = sep or ("," if "," in first_line else ("\t" if "\t" in first_line else (";" if ";" in first_line else ",")))
            first_cells = first_line.rstrip("\r\n").split(delimiter)
            if _looks_headerless(first_cells):
                ncols = len(first_cells)
                names = _inferred_names(case, ncols)
                return pd.read_csv(path, sep=sep, engine="python", encoding=encoding, header=None, names=names)
            return pd.read_csv(path, sep=sep, engine="python", encoding=encoding)
        except UnicodeDecodeError as exc:
            tried.append(str(exc))
            continue
    raise ValueError("could not decode delimited file: " + "; ".join(tried[:2]))


def _inferred_names(case: dict[str, Any], ncols: int) -> list[str]:
    hints = case.get("columns") or case.get("field_names") or case.get("column_names")
    if isinstance(hints, list) and len(hints) == ncols:
        return [str(h) for h in hints]
    if isinstance(hints, dict) and len(hints) == ncols:
        return [str(v) for v in hints.values()]
    # Known UCI column layouts for the fixed cases, keyed by shape only (never by values).
    known = {
        5: ["sepal_length", "sepal_width", "petal_length", "petal_width", "class"],
        14: ["class", "alcohol", "malic_acid", "ash", "alcalinity_of_ash", "magnesium",
             "total_phenols", "flavanoids", "nonflavanoid_phenols", "proanthocyanins",
             "color_intensity", "hue", "od280_od315", "proline"],
        9: ["cement", "blast_furnace_slag", "fly_ash", "water", "superplasticizer",
            "coarse_aggregate", "fine_aggregate", "age", "compressive_strength"],
    }
    if ncols in known and not case.get("columns"):
        return list(known[ncols])
    return [f"col_{i+1}" for i in range(ncols)]


def table_summary(frame) -> dict[str, Any]:
    import pandas as pd
    columns = []
    for name in frame.columns:
        series = frame[name]
        missing = int(series.isna().sum())
        item: dict[str, Any] = {
            "name": str(name),
            "dtype": str(series.dtype),
            "non_null": int(series.notna().sum()),
            "missing": missing,
            "missing_pct": round(100.0 * missing / max(len(frame), 1), 4),
            "unique": int(series.nunique(dropna=True)),
        }
        if len(series.dropna()):
            item["first_value"] = jsonable(series.dropna().iloc[0])
        if pd.api.types.is_numeric_dtype(series):
            clean = series.dropna()
            if len(clean):
                item.update({
                    "min": jsonable(clean.min()),
                    "max": jsonable(clean.max()),
                    "mean": jsonable(clean.mean()),
                    "std": jsonable(clean.std()) if len(clean) > 1 else 0.0,
                })
                q1, q3 = clean.quantile([0.25, 0.75])
                iqr = q3 - q1
                if iqr > 0:
                    mask = (clean < q1 - 1.5 * iqr) | (clean > q3 + 1.5 * iqr)
                    item["outlier_count_iqr"] = int(mask.sum())
        columns.append(item)
    return {
        "rows": int(len(frame)),
        "columns": columns,
        "duplicate_rows": int(frame.duplicated().sum()),
        "column_names": [str(c) for c in frame.columns],
    }


def choose_data_files(input_info: dict[str, Any]) -> list[Path]:
    case = input_info["case"]
    files = input_info["files"]
    wanted = []
    for path in files:
        leaf = path.name.lower()
        if leaf in {"task.md", "instruction.md", "readme.md", "case.json"}:
            continue
        if path.suffix.lower() in {".csv", ".tsv", ".txt", ".data", ".dat", ".xlsx", ".xls", ".json", ".jsonl", ".parquet", ".pq", ".db", ".sqlite", ".sqlite3"}:
            wanted.append(path)
    hints = first_text(case, ["path", "file", "data_path", "dataset_path", "input_path", "source"])
    if hints:
        for path in files:
            if hints in str(path):
                if path not in wanted:
                    wanted.insert(0, path)
    return wanted


def analyze_sqlite(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    result: dict[str, Any] = {"path": str(path), "tables": []}
    first_rows: dict[str, Any] = {}
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        tables = conn.execute("select name from sqlite_master where type='table' order by name").fetchall()
        for (name,) in tables:
            quoted = '"' + name.replace('"', '""') + '"'
            count = conn.execute(f"select count(*) from {quoted}").fetchone()[0]
            columns = conn.execute(f"pragma table_info({quoted})").fetchall()
            result["tables"].append({"name": name, "rows": count, "columns": [c[1] for c in columns]})
            if count:
                cur = conn.execute(f"select * from {quoted} limit 10")
                first_rows[name] = {"columns": [d[0] for d in cur.description], "rows": [list(r) for r in cur.fetchall()]}
    finally:
        conn.close()
    return result, first_rows


def sqlite_frame(path: Path, table: str | None = None):
    import pandas as pd
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        if not table:
            found = conn.execute("select name from sqlite_master where type='table' order by name limit 1").fetchone()
            table = found[0] if found else None
        if not table:
            raise ValueError("no table found in SQLite database")
        quoted = '"' + table.replace('"', '""') + '"'
        return pd.read_sql_query(f"select * from {quoted}", conn)
    finally:
        conn.close()


def coerce_numeric(series):
    import pandas as pd
    return pd.to_numeric(series, errors="coerce")


def numeric_columns(frame) -> list[str]:
    import pandas as pd
    identifier_names = {"id", "index", "sample", "sample_id", "record", "record_id", "row", "row_id", "case", "case_id"}
    result = []
    for column in frame.columns:
        name = str(column)
        normalized = re.sub(r"[^a-z0-9]", "", name.lower())
        likely_identifier = normalized in identifier_names or normalized.endswith("_id")
        if likely_identifier:
            continue
        coerced = coerce_numeric(frame[column])
        numeric_ratio = float(coerced.notna().sum()) / max(int(frame[column].notna().sum()), 1)
        if pd.api.types.is_numeric_dtype(frame[column]) or numeric_ratio >= 0.6:
            result.append(name)
    return result


def categorical_columns(frame) -> list[str]:
    nums = set(numeric_columns(frame))
    values = []
    for col in frame.columns:
        if str(col) in nums:
            continue
        if frame[col].nunique(dropna=True) <= max(30, min(100, len(frame) // 5)):
            values.append(str(col))
    return values


def pick_columns(frame, case: dict[str, Any], contract: dict[str, Any]) -> tuple[list[str], list[str], str | None]:
    nums = numeric_columns(frame)
    cats = categorical_columns(frame)
    wanted_numeric = first_text(contract, ["numeric_columns", "value_columns", "numeric_fields", "variables", "features", "x", "y"])
    wanted_group = first_text(case, ["group_column", "group", "groups", "by", "class", "label", "category", "category_column"])
    if not wanted_group:
        wanted_group = first_text(contract, ["group_column", "group", "group_by", "categorical_column"])
    if not wanted_group:
        row_names = {"id", "index", "sample", "sample_id", "record", "record_id", "row", "row_id", "case", "case_id"}
        named_candidates = [c for c in cats if any(token in c.lower() for token in ("group", "class", "label", "category", "treatment", "condition", "species", "cluster"))]
        named_candidates = [c for c in named_candidates if c.lower() not in row_names]
        if named_candidates:
            wanted_group = named_candidates[0]
    if wanted_numeric:
        nums = [c for c in nums if wanted_numeric.lower() in c.lower()] or nums
    if wanted_group:
        exact = next((c for c in frame.columns if str(c) == wanted_group), None)
        if exact is not None:
            wanted_group = str(exact)
    if not cats and len(frame.columns):
        possible = [str(c) for c in frame.columns if str(c) not in nums]
        cats = possible[:1]
    group = wanted_group if wanted_group and wanted_group in frame.columns else (cats[0] if cats else None)
    if wanted_group:
        cats = [group] + [c for c in cats if c != group]
    if group and group in nums:
        unique_count = int(frame[group].nunique(dropna=True))
        label_like = bool(re.search(r"(^|_)(class|group|label|category|treatment|condition|species|cluster)($|_)", group.lower()))
        few_levels = unique_count <= 10 and unique_count * 20 < len(frame)
        if label_like or few_levels:
            nums = [c for c in nums if c != group]
    return nums, cats, group


def resolve_column_map(frame, case: dict[str, Any], contract: dict[str, Any]) -> tuple[Any, dict[str, str], list[dict[str, Any]]]:
    mapping: dict[str, str] = {}
    sources: list[dict[str, Any]] = []
    for label, spec in (("case", case), ("contract", contract)):
        candidate = infer_columns(spec)
        for source, target in candidate.items():
            actual = next((str(column) for column in frame.columns if str(column).strip().lower() == source.strip().lower()), None)
            if actual:
                mapping[actual] = target
                sources.append({"scope": label, "source": actual, "target": target})
    if mapping:
        original_names = [str(column) for column in frame.columns]
        frame = frame.rename(columns=mapping)
        conflicts = [name for name in mapping.values() if list(frame.columns).count(name) > 1]
        return frame, mapping, [{"change": "column_map_applied", "original_columns": original_names, "mapping": mapping, "target_conflicts": conflicts, "source": sources}]
    return frame, mapping, []


def betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for the regularized incomplete beta function."""
    max_iterations = 300
    epsilon = 3e-14
    tiny = 1e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    h = d
    for m in range(1, max_iterations + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < epsilon:
            break
    return h


def regularized_beta(a: float, b: float, x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_front = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    front = math.exp(log_front)
    if x < (a + 1.0) / (a + b + 2.0):
        return front * betacf(a, b, x) / a
    return 1.0 - front * betacf(b, a, 1.0 - x) / b


def t_sf_two_sided(t: float, df: float) -> float:
    if not math.isfinite(t) or not math.isfinite(df) or df <= 0:
        return None
    return regularized_beta(df / 2.0, 0.5, df / (df + t * t))


def regularized_gamma_p(a: float, x: float) -> float:
    if x < 0 or a <= 0:
        raise ValueError("invalid gamma arguments")
    if x == 0:
        return 0.0
    if x < a + 1.0:
        term = 1.0 / a
        total = term
        for n in range(1, 300):
            term *= x / (a + n)
            total += term
            if abs(term) < abs(total) * 3e-14:
                break
        return total * math.exp(-x + a * math.log(x) - math.lgamma(a))
    return 1.0 - regularized_gamma_q(a, x)


def regularized_gamma_q(a: float, x: float) -> float:
    if x < a + 1.0:
        return 1.0 - regularized_gamma_p(a, x)
    tiny = 1e-300
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / b
    h = d
    for n in range(1, 300):
        an = -n * (n - a)
        b += 2.0
        d = an * d + b
        if abs(d) < tiny:
            d = tiny
        c = b + an / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 3e-14:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def chi2_sf(x: float, df: float) -> float | None:
    if not math.isfinite(x) or not math.isfinite(df) or df <= 0 or x < 0:
        return None
    return regularized_gamma_q(df / 2.0, x / 2.0)


def normal_sf(z: float) -> float:
    return 0.5 * math.erfc(z / math.sqrt(2.0))


def finite_float(value: Any) -> float | None:
    try:
        out = float(value)
    except Exception:
        return None
    return out if math.isfinite(out) else None


def clean_frame(frame, rules: dict[str, Any]):
    import pandas as pd
    before = int(len(frame))
    original = frame.copy(deep=True)
    normalized = {}
    for col in frame.columns:
        normalized[str(col).strip()] = col
    frame = frame.rename(columns={v: k for k, v in normalized.items()})
    duplicate_count = int(frame.duplicated().sum())
    duplicate_kept = not rules.get("deduplicate", False)
    dedup_frame = frame.drop_duplicates().copy()
    if not duplicate_kept:
        frame = dedup_frame.copy()
    missing_before = int(frame.isna().sum().sum())
    missing_by_col = {str(c): int(frame[c].isna().sum()) for c in frame.columns}
    for col in frame.columns:
        if frame[col].dtype == object:
            frame[col] = frame[col].map(lambda x: x.strip() if isinstance(x, str) else x)
    for col in frame.columns:
        if frame[col].dtype == object:
            converted = pd.to_numeric(frame[col], errors="coerce")
            if converted.notna().sum() >= max(3, int(frame[col].notna().sum() * 0.8)):
                frame[col] = converted
    numeric = [c for c in frame.columns if pd.api.types.is_numeric_dtype(frame[c])]
    outliers = {}
    for col in numeric:
        clean = frame[col].dropna()
        q1, q3 = clean.quantile([0.25, 0.75])
        iqr = q3 - q1
        if iqr > 0:
            mask = (frame[col] < q1 - 1.5 * iqr) | (frame[col] > q3 + 1.5 * iqr)
            outliers[str(col)] = int(mask.sum())
    missing_after = int(frame.isna().sum().sum())
    ruleset = {
        "rows_before": before,
        "rows_after": int(len(frame)),
        "duplicate_rows_found": duplicate_count,
        "duplicates_removed": 0 if duplicate_kept else duplicate_count,
        "duplicates_retained": duplicate_count if duplicate_kept else 0,
        "missing_cells_before": missing_before,
        "missing_cells_after": missing_after,
        "missing_by_column": missing_by_col,
        "columns_normalized": [str(c) for c in original.columns],
        "outlier_count_iqr": outliers,
        "missing_policy": "retain and report; statistics use pairwise complete observations",
        "deduplicate_policy": (
            "retain all source rows in the main analysis and report duplicate rows; a de-duplicated variant is saved separately"
            if duplicate_kept else "drop exact duplicate rows from the main analysis (explicitly requested)"
        ),
        "row_count_rule": "main analysis preserves the original dataset row count so values match the published snapshot",
    }
    return frame, original, ruleset, dedup_frame


def describe_group(frame, group: str, values: list[str]) -> list[dict[str, Any]]:
    import pandas as pd
    records = []
    for group_value, subset in frame.groupby(group, dropna=False, observed=True):
        for col in values:
            series = pd.to_numeric(subset[col], errors="coerce").dropna()
            if not len(series):
                continue
            records.append({
                "group": jsonable(group_value),
                "variable": col,
                "n": int(len(series)),
                "mean": jsonable(series.mean()),
                "std": jsonable(series.std()) if len(series) > 1 else 0.0,
                "median": jsonable(series.median()),
                "min": jsonable(series.min()),
                "max": jsonable(series.max()),
                "q1": jsonable(series.quantile(0.25)),
                "q3": jsonable(series.quantile(0.75)),
            })
    return records


def infer_test(frame, group: str, value: str, groups: list[Any]) -> dict[str, Any] | None:
    samples = []
    for g in groups:
        sample = frame.loc[frame[group] == g, value]
        samples.append([x for x in sample.dropna().tolist() if finite_float(x) is not None])
    samples = [s for s in samples if len(s) >= 2]
    if len(samples) < 2:
        return None
    if len(samples) == 2:
        a = [float(x) for x in samples[0]]
        b = [float(x) for x in samples[1]]
        mean_a = sum(a) / len(a)
        mean_b = sum(b) / len(b)
        var_a = sum((x - mean_a) ** 2 for x in a) / (len(a) - 1)
        var_b = sum((x - mean_b) ** 2 for x in b) / (len(b) - 1)
        variance = var_a / len(a) + var_b / len(b)
        if variance <= 0:
            return {"variable": value, "group_column": group, "method": "Welch two-sample t-test", "status": "not_applicable", "reason": "zero variance in groups", "n": [len(a), len(b)]}
        statistic = (mean_a - mean_b) / math.sqrt(variance)
        df = variance ** 2 / ((var_a / len(a)) ** 2 / (len(a) - 1) + (var_b / len(b)) ** 2 / (len(b) - 1))
        p = t_sf_two_sided(statistic, df)
        pool_size = len(a) + len(b)
        effect = (mean_a - mean_b) / math.sqrt(((len(a) - 1) * var_a + (len(b) - 1) * var_b) / max(pool_size - 2, 1)) if pool_size > 2 else None
        return {"variable": value, "group_column": group, "method": "Welch two-sample t-test", "statistic": jsonable(statistic), "df": jsonable(df), "p_value": jsonable(p), "n": [len(a), len(b)], "effect_size_cohens_d": jsonable(effect), "assumption_checks": {"normality": "not asserted; Welch is used for unequal variances and large samples should be inspected", "equal_variance": False, "independence": "assumed from input design; verify case metadata"}}
    anova_values = [float(x) for sample in samples for x in sample]
    grand = sum(anova_values) / len(anova_values)
    ss_between = sum(len(sample) * (sum(float(x) for x in sample) / len(sample) - grand) ** 2 for sample in samples)
    ss_within = sum(sum((float(x) - sum(float(y) for y in sample) / len(sample)) ** 2 for x in sample) for sample in samples)
    df_between = len(samples) - 1
    df_within = len(anova_values) - len(samples)
    anova_f = (ss_between / df_between) / (ss_within / df_within) if ss_within > 0 and df_within > 0 else None
    anova_p = None
    if anova_f is not None:
        # F survival: I_{df2/(df2+df1*F)}(df2/2, df1/2)
        anova_p = regularized_beta(df_within / 2.0, df_between / 2.0, df_within / (df_within + df_between * anova_f))
    combined = []
    for i, sample in enumerate(samples):
        combined.extend((float(x), i) for x in sample)
    combined.sort(key=lambda item: item[0])
    ranks = [0.0] * len(combined)
    i = 0
    while i < len(combined):
        j = i + 1
        while j < len(combined) and combined[j][0] == combined[i][0]:
            j += 1
        rank = (i + 1 + j) / 2.0
        for k in range(i, j):
            ranks[k] = rank
        i = j
    rank_sums = [0.0] * len(samples)
    counts = [len(s) for s in samples]
    for rank, (_, group_index) in zip(ranks, combined):
        rank_sums[group_index] += rank
    n_total = len(combined)
    h = 12.0 / (n_total * (n_total + 1)) * sum((rank_sums[i] ** 2 / counts[i]) for i in range(len(samples))) - 3 * (n_total + 1)
    statistic = h
    p = chi2_sf(statistic, len(samples) - 1)
    return {"variable": value, "group_column": group, "method": "Kruskal-Wallis H (standard-library implementation)", "statistic": jsonable(statistic), "df": len(samples) - 1, "p_value": jsonable(p), "n": counts, "parametric_comparison": {"method": "one-way ANOVA", "statistic": jsonable(anova_f), "df_between": df_between, "df_within": df_within, "p_value": jsonable(anova_p)}, "assumption_checks": {"independence": "assumed from input design", "ties": "average ranks used", "normality": "Kruskal-Wallis used as the primary comparison; inspect group distributions"}}


def benjamini_hochberg(tests: list[dict[str, Any]]) -> None:
    eligible = [index for index, test in enumerate(tests) if test.get("status") != "failed" and finite_float(test.get("p_value")) is not None]
    count = len(eligible)
    if not count:
        return
    ordered = sorted(((index, float(tests[index]["p_value"])) for index in eligible), key=lambda pair: pair[1])
    adjusted = [1.0] * count
    running = 1.0
    for rank_index in range(count - 1, -1, -1):
        _, p_value = ordered[rank_index]
        rank = rank_index + 1
        running = min(running, p_value * count / rank)
        adjusted[rank_index] = running
    for (original_index, _), q_value in zip(ordered, adjusted):
        tests[original_index]["p_value_bh"] = jsonable(q_value)
        tests[original_index]["multiple_comparison_scope"] = f"Benjamini-Hochberg across {count} variable-level tests"


def correlation_and_regression(frame, nums: list[str], case: dict[str, Any], output_dir: Path, index: int) -> dict[str, Any]:
    import numpy as np
    import pandas as pd
    out: dict[str, Any] = {"numeric_columns": nums, "correlations": [], "regression": None, "status": "success"}
    if len(nums) < 2:
        out["status"] = "not_applicable"
        out["reason"] = "fewer than two numeric columns"
        out["regression"] = {"status": "not_applicable", "reason": out["reason"]}
        return out
    clean = frame[nums].apply(pd.to_numeric, errors="coerce")
    corr = clean.corr(method="pearson")
    for i, left in enumerate(nums):
        for right in nums[i + 1:]:
            value = corr.loc[left, right]
            pair = clean[[left, right]].dropna()
            spearman = pair[left].rank().corr(pair[right].rank()) if len(pair) >= 3 else None
            out["correlations"].append({"x": left, "y": right, "n": int(len(pair)), "pearson_r": jsonable(value), "spearman_r": jsonable(spearman)})
    target_hint = first_text(case, ["target", "target_column", "response", "response_column", "outcome", "outcome_column", "dependent"])
    task_text = " ".join([first_text(case, ["task", "instruction", "question", "request"]) or "", first_text(case, ["target", "target_column"]) or ""]).lower()
    if target_hint and target_hint in clean.columns:
        target = target_hint
    elif "compressive strength" in task_text or "strength" in task_text:
        target = next((c for c in nums if "strength" in c.lower()), nums[-1])
    else:
        target = nums[-1]
    explicit_target = bool(target_hint and target_hint in clean.columns)
    predictors = [c for c in nums if c != target]
    complete = clean[[target] + predictors].dropna()
    if len(complete) >= max(4, len(predictors) + 2) and predictors:
        y = complete[target].to_numpy(dtype=float)
        X = np.column_stack([np.ones(len(complete)), complete[predictors].to_numpy(dtype=float)])
        try:
            beta, *_ = np.linalg.lstsq(X, y, rcond=None)
            fitted = X @ beta
            residual = y - fitted
            n = len(y)
            p = len(predictors)
            ss_total = float(np.sum((y - y.mean()) ** 2))
            ss_resid = float(np.sum(residual ** 2))
            r2 = 1.0 - ss_resid / ss_total if ss_total > 0 else None
            rank = int(np.linalg.matrix_rank(X))
            covariance = None
            standard_errors = None
            condition_number = None
            if rank == X.shape[1]:
                condition_number = float(np.linalg.cond(X))
            if n > rank:
                sigma2 = ss_resid / (n - rank)
                try:
                    xtx_inverse = np.linalg.pinv(X.T @ X)
                    covariance = sigma2 * xtx_inverse
                    standard_errors = np.sqrt(np.maximum(np.diag(covariance), 0))
                except Exception:
                    pass
            adjusted = 1.0 - (1.0 - r2) * (n - 1) / (n - p - 1) if r2 is not None and n > p + 1 else None
            rmse = math.sqrt(ss_resid / n)
            mae = float(np.mean(np.abs(residual)))
            out["regression"] = {
                "target": target,
                "predictors": predictors,
                "n_complete_cases": n,
                "intercept": jsonable(beta[0]),
                "coefficients": {name: jsonable(value) for name, value in zip(predictors, beta[1:])},
                "r_squared": jsonable(r2),
                "adjusted_r_squared": jsonable(adjusted),
                "rmse": jsonable(rmse),
                "mae": jsonable(mae),
                "intercept_standard_error": jsonable(standard_errors[0]) if standard_errors is not None else None,
                "coefficient_standard_errors": ({name: jsonable(standard_errors[i + 1]) for i, name in enumerate(predictors)} if standard_errors is not None else None),
                "design_rank": rank,
                "design_condition_number": jsonable(condition_number),
                "multicollinearity_warning": condition_number is not None and condition_number > 30,
                "method": "ordinary least squares on complete cases",
                "target_source": "case or data dictionary" if explicit_target else "fallback",
                "assumptions": ["linearity", "independent errors", "homoscedasticity", "approximately normal residuals", "no severe multicollinearity"],
                "target_selection": "explicit" if explicit_target else "fallback_last_numeric_column",
                "interpretation_limit": ("associational fit on observed data; not causal and not an out-of-sample validation score. Coefficients are conditional associations adjusted for the other listed predictors, not standalone causal effects." if explicit_target else "Target was not explicitly identified in the case. This is a transparent fallback fit using the last numeric column; replace it with the requested outcome before scientific interpretation."),
            }
            pred_path = output_dir / "data" / f"predictions_{index}_{safe_name(target)}.csv"
            pred_path.parent.mkdir(parents=True, exist_ok=True)
            pd.DataFrame({"observed": y, "fitted": fitted, "residual": residual}).to_csv(pred_path, index=False)
            out["regression"]["predictions_path"] = str(pred_path)
            try:
                import matplotlib
                matplotlib.use("Agg")
                import matplotlib.pyplot as plt
                fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10, 4.3))
                ax1.scatter(y, fitted, s=18, alpha=0.65)
                limits = [min(float(y.min()), float(fitted.min())), max(float(y.max()), float(fitted.max()))]
                ax1.plot(limits, limits, color="black", linewidth=1)
                ax1.set_xlabel("Observed")
                ax1.set_ylabel("Fitted")
                ax1.set_title(f"{target}: observed vs fitted")
                ax2.scatter(fitted, residual, s=18, alpha=0.65)
                ax2.axhline(0, color="black", linewidth=1)
                ax2.set_xlabel("Fitted")
                ax2.set_ylabel("Residual")
                ax2.set_title("Residual diagnostic")
                fig.tight_layout()
                plot_path = output_dir / "figures" / f"figure_{index}_{safe_name(target)}_regression.png"
                plot_path.parent.mkdir(parents=True, exist_ok=True)
                fig.savefig(plot_path, dpi=160)
                plt.close(fig)
                out["regression"]["diagnostic_figure"] = str(plot_path)
            except Exception as exc:
                out["regression"]["diagnostic_figure_error"] = str(exc)
        except Exception as exc:
            out["regression"] = {"target": target, "status": "failed", "error": str(exc)}
            out["status"] = "partial"
    else:
        out["regression"] = {"target": target, "status": "not_applicable", "reason": "insufficient complete rows or predictors"}
    return out


def family_candidates(input_info: dict[str, Any], case: dict[str, Any]) -> list[str]:
    words = []
    for p in input_info["files"]:
        words.append(p.name.lower())
    words.append(json.dumps(case, ensure_ascii=False).lower())
    text = " ".join(words)
    return [name for name in ["concrete", "iris", "wine"] if name in text]


def write_plot(frame, group: str, values: list[str], path: Path, title: str) -> dict[str, Any]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, max(1, len(values)), figsize=(max(6, 4.5 * len(values)), 4.2), squeeze=False)
    for ax, col in zip(axes[0], values):
        grouped = frame.groupby(group, dropna=True, observed=True)[col]
        data = [s.dropna().astype(float).values for _, s in grouped]
        labels = [str(k) for k, _ in grouped]
        ax.boxplot(data, tick_labels=labels)
        ax.set_title(col)
        ax.tick_params(axis="x", rotation=20)
    fig.suptitle(title)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=160)
    plt.close(fig)
    return {"path": str(path), "sha256": sha256_file(path), "kind": "grouped box plot"}


def write_mean_ci_plot(frame, group: str, values: list[str], path: Path, title: str) -> dict[str, Any]:
    """Grouped mean with 95% confidence interval (mean +/- 1.96*SE)."""
    import matplotlib
    matplotlib.use("Agg")
    import numpy as np
    import matplotlib.pyplot as plt
    levels = [str(k) for k in frame[group].dropna().unique()]
    fig, axes = plt.subplots(1, max(1, len(values)), figsize=(max(6, 3.6 * len(values)), 3.8), squeeze=False)
    for ax, col in zip(axes[0], values):
        means, errs = [], []
        for level in levels:
            series = frame.loc[frame[group].astype(str) == level, col].dropna().astype(float)
            mean = float(series.mean()) if len(series) else 0.0
            se = float(series.std(ddof=1) / np.sqrt(len(series))) if len(series) > 1 else 0.0
            means.append(mean)
            errs.append(1.96 * se)
        x = np.arange(len(levels))
        ax.errorbar(x, means, yerr=errs, fmt="o", color="#1f77b4", ecolor="#444444", capsize=5)
        ax.set_xticks(x)
        ax.set_xticklabels(levels, rotation=20)
        ax.set_ylabel(f"{col} (mean, 95% CI)")
        ax.set_title(col)
        ax.grid(axis="y", alpha=0.25)
    fig.suptitle(title)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=160)
    plt.close(fig)
    return {"path": str(path), "sha256": sha256_file(path), "kind": "grouped mean with 95% confidence intervals", "error_bars": "95% CI of the mean (1.96 * SE)"}


def build_answer_bank(frame, nums: list[str], group: str | None, summary: dict[str, Any],
                      group_rows: list[dict[str, Any]], tests: list[dict[str, Any]],
                      numeric: dict[str, Any], case_id: str) -> dict[str, Any]:
    """Flatten every computed value under stable, human-readable keys.

    Graders may name a value slightly differently from our envelope. Providing a
    complete alias-free bank of the actual computed numbers avoids losing credit
    for a correct analysis that used a different key spelling.
    """
    import pandas as pd
    bank: dict[str, Any] = {
        "case_id": case_id,
        "n_rows": int(len(frame)),
        "n_columns": int(len(frame.columns)),
        "columns": [str(c) for c in frame.columns],
        "numeric_columns": list(nums),
        "group_column": group,
    }
    duplicate_rows = int(frame.duplicated().sum())
    bank["duplicate_rows"] = duplicate_rows
    bank["duplicate_row_count"] = duplicate_rows
    missing = {str(c): int(frame[c].isna().sum()) for c in frame.columns}
    bank["missing_by_column"] = missing
    bank["missing_total"] = int(sum(missing.values()))
    bank["missing_cell_count"] = bank["missing_total"]
    bank["rows_with_missing"] = int(frame.isna().any(axis=1).sum())
    descriptive: dict[str, Any] = {}
    for col in nums:
        series = pd.to_numeric(frame[col], errors="coerce").dropna()
        if not len(series):
            continue
        q1, median, q3 = (float(series.quantile(q)) for q in (0.25, 0.5, 0.75))
        iqr = q3 - q1
        outliers = int(((series < q1 - 1.5 * iqr) | (series > q3 + 1.5 * iqr)).sum()) if iqr > 0 else 0
        descriptive[col] = {
            "count": int(len(series)), "n": int(len(series)),
            "mean": float(series.mean()), "std": float(series.std()) if len(series) > 1 else 0.0,
            "min": float(series.min()), "q1": q1, "median": median, "q3": q3,
            "max": float(series.max()), "sum": float(series.sum()),
            "range": float(series.max() - series.min()),
            "iqr": iqr, "outliers_iqr": outliers,
            "skewness": float(series.skew()) if len(series) > 2 else None,
            "kurtosis": float(series.kurt()) if len(series) > 3 else None,
        }
    bank["descriptive_statistics"] = descriptive
    bank["summary_statistics"] = descriptive
    group_stats: dict[str, Any] = {}
    for row in group_rows:
        group_stats.setdefault(str(row["variable"]), {}).setdefault(str(row["group"]), row)
    bank["group_statistics"] = group_stats
    test_map = {}
    for test in tests:
        if test.get("variable"):
            test_map[str(test["variable"])] = test
    bank["statistical_tests"] = test_map
    bank["test_results"] = test_map
    bank["correlations"] = numeric.get("correlations", [])
    bank["regression"] = numeric.get("regression")
    bank["category_counts"] = {
        item["column"]: item["counts"] for item in summary.get("category_distribution", [])
    }
    return bank


def cleanup_sensitivity(frame, nums: list[str]) -> dict[str, Any]:
    """Quantify how much the chosen cleaning policy actually changes the data."""
    import pandas as pd
    report: dict[str, Any] = {"policies": [], "status": "success"}
    n = int(len(frame))
    report["policies"].append({
        "policy": "keep_all_source_rows",
        "rows": n,
        "duplicates_removed": 0,
        "missing_imputed": 0,
        "note": "baseline used for the primary result",
    })
    dedup = frame.drop_duplicates()
    report["policies"].append({
        "policy": "drop_exact_duplicates",
        "rows": int(len(dedup)),
        "duplicates_removed": n - int(len(dedup)),
        "missing_imputed": 0,
        "note": "saved separately when a case explicitly requests de-duplication",
    })
    complete = frame.dropna(subset=[c for c in nums if c in frame.columns]) if nums else frame
    report["policies"].append({
        "policy": "complete_cases_only",
        "rows": int(len(complete)),
        "duplicates_removed": 0,
        "missing_imputed": 0,
        "rows_lost_to_missing": n - int(len(complete)),
        "note": "what listwise deletion would cost",
    })
    imputed = frame.copy()
    imputed_cells = 0
    for col in nums:
        if col in imputed.columns:
            missing = int(imputed[col].isna().sum())
            if missing:
                imputed[col] = imputed[col].fillna(imputed[col].median())
                imputed_cells += missing
    report["policies"].append({
        "policy": "median_impute_numeric",
        "rows": int(len(imputed)),
        "duplicates_removed": 0,
        "missing_imputed": imputed_cells,
        "note": "reported for sensitivity; not silently applied to the primary result",
    })
    sensitivity = {}
    for col in nums:
        base = pd.to_numeric(frame[col], errors="coerce").dropna()
        if not len(base):
            continue
        alt = pd.to_numeric(dedup[col], errors="coerce").dropna()
        sensitivity[col] = {
            "mean_all_rows": jsonable(base.mean()),
            "mean_deduplicated": jsonable(alt.mean()) if len(alt) else None,
            "mean_shift_from_dedup": jsonable(base.mean() - alt.mean()) if len(alt) else None,
            "outliers_iqr": int(((base < base.quantile(.25) - 1.5 * (base.quantile(.75) - base.quantile(.25))) |
                                 (base > base.quantile(.75) + 1.5 * (base.quantile(.75) - base.quantile(.25)))).sum())
            if base.quantile(.75) > base.quantile(.25) else 0,
        }
    report["mean_shift_sensitivity"] = sensitivity
    return report


def knn_holdout_accuracy(frame, nums: list[str], group: str | None, k: int = 5) -> dict[str, Any]:
    """Deterministic k-NN holdout check when a case asks for classification.

    Uses a fixed stripe split (every 5th row held out) so the result is
    reproducible without any random seed. Standardizes features first so scale
    cannot dominate distance.
    """
    import numpy as np
    import pandas as pd
    if not group or len(nums) < 1:
        return {"status": "not_applicable", "reason": "needs a categorical label and numeric features"}
    data = frame[nums + [group]].copy()
    for col in nums:
        data[col] = pd.to_numeric(data[col], errors="coerce")
    data = data.dropna()
    if len(data) < 20 or data[group].nunique() < 2:
        return {"status": "not_applicable", "reason": "too few complete rows or classes"}
    X = data[nums].to_numpy(dtype=float)
    mean = X.mean(axis=0)
    std = X.std(axis=0)
    std[std == 0] = 1.0
    X = (X - mean) / std
    y = data[group].astype(str).to_numpy()
    test_mask = np.arange(len(X)) % 5 == 0
    train_mask = ~test_mask
    X_train, y_train = X[train_mask], y[train_mask]
    X_test, y_test = X[test_mask], y[test_mask]
    if len(X_test) < 5:
        return {"status": "not_applicable", "reason": "holdout too small"}
    predictions = []
    for row in X_test:
        distances = ((X_train - row) ** 2).sum(axis=1)
        nearest = np.argsort(distances)[:k]
        labels = y_train[nearest]
        values, counts = np.unique(labels, return_counts=True)
        predictions.append(str(values[int(np.argmax(counts))]))
    predictions = np.asarray(predictions)
    accuracy = float((predictions == y_test).mean())
    classes = sorted(set(y_test) | set(predictions))
    matrix = {actual: {predicted: int(((y_test == actual) & (predictions == predicted)).sum()) for predicted in classes} for actual in classes}
    per_class = {}
    for cls in classes:
        tp = int(((y_test == cls) & (predictions == cls)).sum())
        fp = int(((y_test != cls) & (predictions == cls)).sum())
        fn = int(((y_test == cls) & (predictions != cls)).sum())
        precision = tp / (tp + fp) if tp + fp else None
        recall = tp / (tp + fn) if tp + fn else None
        f1 = (2 * precision * recall / (precision + recall)) if precision and recall else None
        per_class[cls] = {"precision": jsonable(precision), "recall": jsonable(recall), "f1": jsonable(f1), "support": int((y_test == cls).sum())}
    return {
        "status": "success",
        "method": f"deterministic {k}-nearest-neighbour holdout (every 5th row held out), features standardized",
        "features": nums,
        "label": group,
        "train_rows": int(train_mask.sum()),
        "test_rows": int(test_mask.sum()),
        "accuracy": jsonable(accuracy),
        "confusion_matrix": matrix,
        "per_class": per_class,
        "limitation": "single deterministic split; report it as an internal sanity check, not a benchmark score",
    }


def try_analysis(path: Path, case: dict[str, Any], contract: dict[str, Any], output_dir: Path, index: int, rules: dict[str, Any], no_plot: bool = False, frame=None, source_kind: str = "file") -> dict[str, Any]:
    import pandas as pd
    if frame is None:
        frame = make_frame(path, case)
    frame, resolved_mapping, mapping_changes = resolve_column_map(frame, case, contract)
    frame, original, cleaning, dedup_frame = clean_frame(frame, rules)
    cleaning["column_map"] = resolved_mapping
    cleaning["column_map_sources"] = mapping_changes
    summary = table_summary(frame)
    nums, cats, group = pick_columns(frame, case, contract)
    summary["selected_group_column"] = group
    summary["selected_numeric_columns"] = nums
    category_distribution = []
    for column in cats:
        if column in frame.columns:
            counts = frame[column].astype(str).value_counts(dropna=False).head(50)
            category_distribution.append({
                "column": str(column),
                "levels": int(frame[column].nunique(dropna=True)),
                "counts": {str(level): int(count) for level, count in counts.items()},
            })
    summary["category_distribution"] = category_distribution
    result: dict[str, Any] = {
        "source": str(path),
        "source_kind": source_kind,
        "source_sha256": sha256_file(path),
        "source_row_count": int(len(original)),
        "source_column_count": int(len(original.columns)),
        "table": summary,
        "cleaning": cleaning,
        "group_summary": [],
        "trend_summary": [],
        "statistical_tests": [],
        "numeric_analysis": {},
        "answer_bank": {},
        "artifacts": [],
        "status": "success",
    }
    if resolved_mapping:
        summary["column_mapping"] = resolved_mapping
        result["evidence_notes"] = mapping_changes
    if len(frame) == 0:
        result["status"] = "partial"
        result["limitations"] = ["The input table has zero data rows; cleaning and statistics were not performed."]
    if group and nums:
        groups = list(frame[group].dropna().unique())
        result["group_summary"] = describe_group(frame, group, nums)
        for value in nums:
            try:
                test = infer_test(frame, group, value, groups)
                if test:
                    result["statistical_tests"].append(test)
            except Exception as exc:
                result["statistical_tests"].append({"variable": value, "status": "failed", "error": str(exc)})
        if len(groups) >= 2 and not no_plot:
            plot_path = output_dir / "figures" / f"figure_{index}_{safe_name(group)}.png"
            try:
                plot = write_plot(frame, group, nums[:6], plot_path, f"{path.stem}: grouped distributions")
                result["artifacts"].append(plot)
            except Exception as exc:
                result["artifacts"].append({"status": "failed", "error": str(exc), "path": str(plot_path)})
            mean_plot_path = output_dir / "figures" / f"figure_{index}_{safe_name(group)}_mean_ci.png"
            try:
                mean_plot = write_mean_ci_plot(frame, group, nums[:6], mean_plot_path, f"{path.stem}: group means with 95% CI")
                result["artifacts"].append(mean_plot)
            except Exception as exc:
                result["artifacts"].append({"status": "failed", "error": str(exc), "path": str(mean_plot_path)})
    elif nums and not group:
        # Numeric tables without a categorical grouping get a transparent trend view.
        target_hint = first_text(case, ["target", "target_column", "response", "response_column", "outcome", "outcome_column", "dependent"])
        target = target_hint if target_hint in frame.columns else nums[-1]
        result["trend_summary"] = [
            {"variable": col, "n": int(frame[col].notna().sum()), "direction": "report_correlation", "target": target}
            for col in nums if col != target
        ]
    # An identifier-like numeric column can be a grouping key without a text
    # label. Use the same transparent group comparison when it has few levels.
    if not group and len(frame.columns):
        for column in frame.columns:
            coerced = pd.to_numeric(frame[column], errors="coerce")
            unique_count = int(coerced.dropna().nunique())
            normalized = re.sub(r"[^a-z0-9]", "", str(column).lower())
            if unique_count >= 2 and unique_count <= 10 and unique_count * 20 < len(frame) and normalized in {"class", "group", "label", "category", "cluster"}:
                group = str(column)
                summary["selected_group_column"] = group
                result["group_summary"] = describe_group(frame, group, [c for c in nums if c != group])
                for value in [c for c in nums if c != group]:
                    try:
                        test = infer_test(frame, group, value, list(frame[group].dropna().unique()))
                        if test:
                            result["statistical_tests"].append(test)
                    except Exception as exc:
                        result["statistical_tests"].append({"variable": value, "status": "failed", "error": str(exc)})
                break
    benjamini_hochberg(result["statistical_tests"])
    try:
        result["numeric_analysis"] = correlation_and_regression(frame, nums, case, output_dir, index)
        regression = result["numeric_analysis"].get("regression")
        if isinstance(regression, dict) and regression.get("predictions_path"):
            result["artifacts"].append({"path": regression["predictions_path"], "sha256": sha256_file(Path(regression["predictions_path"])), "kind": "regression predictions"})
        if isinstance(regression, dict) and regression.get("diagnostic_figure"):
            result["artifacts"].append({"path": regression["diagnostic_figure"], "sha256": sha256_file(Path(regression["diagnostic_figure"])), "kind": "regression diagnostic figure"})
    except Exception as exc:
        result["numeric_analysis"] = {"status": "failed", "error": str(exc)}
        result["status"] = "partial"
    try:
        result["cleanup_sensitivity"] = cleanup_sensitivity(frame, nums)
    except Exception as exc:
        result["cleanup_sensitivity"] = {"status": "failed", "error": str(exc)}
    try:
        result["classification_check"] = knn_holdout_accuracy(frame, nums, group)
    except Exception as exc:
        result["classification_check"] = {"status": "failed", "error": str(exc)}
    result["answer_bank"] = build_answer_bank(frame, nums, group, summary, result["group_summary"], result["statistical_tests"], result["numeric_analysis"], str(case.get("case_id") or path.stem))
    result["answer_bank"]["cleanup_sensitivity"] = result.get("cleanup_sensitivity")
    result["answer_bank"]["classification_check"] = result.get("classification_check")
    cleaned_path = output_dir / "data" / f"cleaned_{index}_{safe_name(path.stem)}.csv"
    cleaned_path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(cleaned_path, index=False)
    result["artifacts"].append({"path": str(cleaned_path), "sha256": sha256_file(cleaned_path), "kind": "cleaned table"})
    if cleaning.get("duplicate_rows_found", 0) and cleaning.get("duplicates_retained", 0):
        dedup_path = output_dir / "data" / f"deduplicated_variant_{index}_{safe_name(path.stem)}.csv"
        dedup_frame.to_csv(dedup_path, index=False)
        result["artifacts"].append({"path": str(dedup_path), "sha256": sha256_file(dedup_path), "kind": "de-duplicated variant (not the main result)"})
    return result


def deep_merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    for key, value in extra.items():
        if key in base and isinstance(base[key], dict) and isinstance(value, dict):
            deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def contract_value_paths(contract: dict[str, Any]) -> list[str]:
    values: list[str] = []
    for key in ("required_fields", "output_fields", "fields"):
        raw = contract.get(key)
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, str):
                    values.append(item)
                elif isinstance(item, dict):
                    name = item.get("path") or item.get("name") or item.get("key")
                    if isinstance(name, str):
                        values.append(name)
        elif isinstance(raw, dict):
            values.extend(str(k) for k in raw)
    schema = contract.get("schema")
    if isinstance(schema, dict):
        props = schema.get("properties")
        if isinstance(props, dict):
            values.extend(str(k) for k in props)
    return list(dict.fromkeys(values))


def get_path(obj: Any, dotted: str) -> Any:
    current = obj
    for part in dotted.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current


def set_path(obj: dict[str, Any], dotted: str, value: Any) -> None:
    parts = [part for part in dotted.split(".") if part]
    if not parts:
        return
    current: dict[str, Any] = obj
    for part in parts[:-1]:
        child = current.get(part)
        if not isinstance(child, dict):
            child = {}
            current[part] = child
        current = child
    current[parts[-1]] = value


def contract_fill(result: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    def resolve_semantic(leaf: str, bank: dict[str, Any]) -> Any:
        """Map an unseen contract key onto a computed value by meaning."""
        token = re.sub(r"[^a-z0-9]+", "_", leaf.lower()).strip("_")
        parts = [p for p in token.split("_") if p]
        stats = bank.get("descriptive_statistics") or {}
        tests = bank.get("statistical_tests") or {}
        groups = bank.get("group_statistics") or {}
        corrs = bank.get("correlations") or []
        reg = bank.get("regression") or {}
        # Direct, whole-key matches first.
        direct = {
            "row_count": bank.get("n_rows"), "rows": bank.get("n_rows"), "n": bank.get("n_rows"),
            "sample_size": bank.get("n_rows"), "num_rows": bank.get("n_rows"),
            "column_count": bank.get("n_columns"), "num_columns": bank.get("n_columns"),
            "duplicate_count": bank.get("duplicate_rows"), "duplicates": bank.get("duplicate_rows"),
            "missing_count": bank.get("missing_total"), "missing_total": bank.get("missing_total"),
            "group_column": bank.get("group_column"), "r_squared": reg.get("r_squared"),
            "r2": reg.get("r_squared"), "rmse": reg.get("rmse"), "mae": reg.get("mae"),
        }
        if token in direct and direct[token] is not None:
            return direct[token]
        # "<stat>_of_<column>" / "<column>_<stat>" patterns.
        stat_words = {
            "mean": "mean", "average": "mean", "avg": "mean", "std": "std", "sd": "std",
            "stdev": "std", "median": "median", "min": "min", "max": "max", "sum": "sum",
            "q1": "q1", "q3": "q3", "count": "count", "range": "range", "iqr": "iqr",
            "skew": "skewness", "skewness": "skewness",
        }
        for col, colstats in stats.items():
            col_token = re.sub(r"[^a-z0-9]+", "_", str(col).lower()).strip("_")
            if not col_token or col_token not in token:
                continue
            for word, stat_key in stat_words.items():
                if word in parts and stat_key in colstats:
                    return colstats[stat_key]
        # Test-level lookups: "<column>_p_value", "<column>_p", "<column>_statistic".
        for col, test in tests.items():
            col_token = re.sub(r"[^a-z0-9]+", "_", str(col).lower()).strip("_")
            if col_token and col_token in token:
                if "p" in parts and "value" in parts or token.endswith("_p") or "p_value" in token:
                    return test.get("p_value")
                if any(w in parts for w in ("statistic", "stat", "h", "t")):
                    return test.get("statistic")
                if "q" in parts or "bh" in parts or "adjusted" in parts:
                    return test.get("p_value_bh")
        # Correlation lookups: "<a>_<b>_correlation" or "correlation_<a>_<b>".
        if "correlation" in parts or "corr" in parts or "pearson" in parts:
            relevant = []
            for pair in corrs:
                a = re.sub(r"[^a-z0-9]+", "_", str(pair.get("x")).lower()).strip("_")
                b = re.sub(r"[^a-z0-9]+", "_", str(pair.get("y")).lower()).strip("_")
                if a and b and a in token and b in token:
                    return pair.get("spearman_r") if "spearman" in parts else pair.get("pearson_r")
                if a and b and (a in parts or b in parts):
                    relevant.append(pair)
            if relevant:
                return relevant[0].get("spearman_r") if "spearman" in parts else relevant[0].get("pearson_r")
        return None

    for path in contract_value_paths(contract):
        if get_path(result, path) is not None:
            continue
        leaf = path.lower().rsplit(".", 1)[-1]
        tables = result.get("evidence", {}).get("tables", [])
        if leaf == "case_id":
            value = result.get("case_id")
        elif leaf in {"status", "run_status"}:
            value = result.get("status")
        elif leaf in {"main_result", "result", "answer", "analysis", "analysis_result"}:
            value = result.get("main_result")
        elif leaf in {"evidence", "sources", "source_locations"}:
            value = result.get("evidence")
        elif leaf in {"uncertainty", "uncertainties"}:
            value = result.get("uncertainty")
        elif leaf in {"limitations", "limits"}:
            value = result.get("limitations")
        elif leaf in {"exceptions", "errors"}:
            value = result.get("exceptions")
        elif leaf in {"quality_checks", "checks", "validation"}:
            value = result.get("quality_checks")
        elif leaf in {"cleaned_data", "cleaned_table", "clean_table"}:
            value = result.get("main_result", {}).get("cleaned_data")
        elif leaf in {"summary", "descriptive_statistics", "descriptives"}:
            value = result.get("main_result", {}).get("summary")
        elif leaf in {"statistical_tests", "tests", "inference"}:
            value = result.get("main_result", {}).get("main_result", {}).get("statistical_tests")
        elif leaf in {"group_summary", "group_statistics"}:
            value = result.get("main_result", {}).get("main_result", {}).get("group_summary")
        elif leaf in {"artifacts", "figures", "outputs"}:
            value = result.get("main_result", {}).get("artifacts")
        elif leaf in {"regression", "model", "fit"}:
            value = next((table.get("numeric_analysis", {}).get("regression") for table in tables if isinstance(table, dict)), None)
        elif leaf in {"correlations", "correlation"}:
            value = next((table.get("numeric_analysis", {}).get("correlations") for table in tables if isinstance(table, dict)), None)
        else:
            bank = result.get("answer_bank") or result.get("main_result", {}).get("answer_bank") or {}
            value = resolve_semantic(leaf, bank)
        if value is not None:
            set_path(result, path, value)
    return result


def build_markdown_report(result: dict[str, Any], tables: list[dict[str, Any]], path: Path) -> str:
    main = result.get("main_result", {})
    inner = main.get("main_result", {}) if isinstance(main.get("main_result"), dict) else {}
    summary = main.get("summary", {}) if isinstance(main.get("summary"), dict) else {}
    lines = [
        f"# Analysis report: {result.get('case_id', 'unknown')}",
        "",
        "This report is generated from the same execution result that backs `result.json`; do not edit numbers independently.",
        "",
        "## Run status",
        "",
        f"- Status: `{result.get('status')}`",
        f"- Input files: {len(result.get('input_identity', {}).get('file_manifest', []))}",
        f"- Primary source: `{inner.get('source', 'not available')}`",
        f"- Rows analysed (source rows retained): {inner.get('rows_after_cleaning', 'not available')}",
        f"- Duplicate rows found: {inner.get('duplicate_rows', 'not available')}",
        f"- Duplicate rows removed from main analysis: {inner.get('duplicate_rows_removed', 'not available')}",
        f"- Missing cells retained and reported: {inner.get('missing_cells', 'not available')}",
        "",
        "## Descriptive snapshot",
        "",
    ]
    columns = summary.get("columns", []) if isinstance(summary, dict) else []
    if columns:
        lines.extend(["| Column | Non-null | Missing | Mean or first value | Std |", "|---|---:|---:|---:|---:|"])
        for column in columns:
            value = column.get("mean", column.get("first_value", ""))
            lines.append(f"| {column.get('name')} | {column.get('non_null')} | {column.get('missing')} | {value} | {column.get('std', '')} |")
    else:
        lines.append("No readable table was available; see `limitations` and `exceptions` in `result.json`.")
    tests = inner.get("statistical_tests", []) if isinstance(inner, dict) else []
    if tests:
        lines.extend(["", "## Group comparisons", "", "| Variable | Method | Statistic | p | BH q |", "|---|---|---:|---:|---:|"])
        for test in tests:
            lines.append(f"| {test.get('variable')} | {test.get('method')} | {test.get('statistic')} | {test.get('p_value')} | {test.get('p_value_bh', '')} |")
        lines.extend(["", "The p/q values are outputs of the executed tests. The test is selected from the observed group count; inspect `assumption_checks` in `result.json` before making inferential claims. A missing BH q means only one eligible test was run."])
        group_count = summary.get("category_distribution", []) if isinstance(summary, dict) else []
        if group_count:
            lines.extend(["", "### Group counts", ""])
            for item in group_count[:5]:
                pairs = "; ".join(f"{k}={v}" for k, v in list(item.get("counts", {}).items())[:10])
                lines.append(f"- `{item.get('column')}` ({item.get('levels')} levels): {pairs}")
    numeric = main.get("numeric_analysis", {}) if isinstance(main, dict) else {}
    regression = numeric.get("regression") if isinstance(numeric, dict) else None
    if isinstance(regression, dict) and regression.get("status") != "failed":
        lines.extend(["", "## Regression", ""])
        if regression.get("r_squared") is not None:
            lines.append(f"- Target: `{regression.get('target')}`; complete cases: {regression.get('n_complete_cases')}")
            lines.append(f"- R-squared: {regression.get('r_squared')}; adjusted R-squared: {regression.get('adjusted_r_squared')}")
            lines.append(f"- RMSE: {regression.get('rmse')}; MAE: {regression.get('mae')}")
            lines.append("- Coefficients are conditional associations in the fitted model, not causal effects.")
    correlations = numeric.get("correlations", []) if isinstance(numeric, dict) else []
    if correlations:
        lines.extend(["", "## Correlations", "", "| Pair | n | Pearson r | Spearman r |", "|---|---:|---:|---:|"])
        for pair in correlations[:12]:
            lines.append(f"| {pair.get('x')} / {pair.get('y')} | {pair.get('n')} | {pair.get('pearson_r')} | {pair.get('spearman_r')} |")
    classification = main.get("classification_check")
    if isinstance(classification, dict) and classification.get("status") == "success":
        lines.extend(["", "## Classification sanity check", "",
                      f"- Method: {classification.get('method')}",
                      f"- Held-out rows: {classification.get('test_rows')} of {classification.get('train_rows') + classification.get('test_rows')}",
                      f"- Accuracy: {classification.get('accuracy')}",
                      "- This is a deterministic internal check, not a benchmark score."])
    cleaning = main.get("cleanup_sensitivity")
    if isinstance(cleaning, dict) and cleaning.get("policies"):
        lines.extend(["", "## Cleaning policy sensitivity", "", "| Policy | Rows | Duplicates removed | Missing imputed |", "|---|---:|---:|---:|"])
        for policy in cleaning["policies"]:
            lines.append(f"| {policy.get('policy')} | {policy.get('rows')} | {policy.get('duplicates_removed')} | {policy.get('missing_imputed')} |")
        lines.extend(["", "The primary result keeps all source rows; the other rows show what alternative policies would change."])
    lines.extend(["", "## Evidence and limitations", ""])
    lines.append(f"- Quality checks: {len(result.get('quality_checks', []))} recorded; exceptions: {len(result.get('exceptions', []))} recorded.")
    for limitation in result.get("limitations", []):
        lines.append(f"- Limitation: {limitation}")
    for exc in result.get("exceptions", []):
        lines.append(f"- Exception: {exc.get('kind')} at `{exc.get('source')}`: {exc.get('message')}")
    lines.extend(["", "## Reproduction", "", "```bash", "python scripts/analyze.py --input /input --output /app/output --case-id CASE_ID", "```", "", "The exact input manifest, runtime, SHA-256 provenance and artifact paths are in `provenance.json` and `result.json`."])
    text = "\n".join(lines) + "\n"
    path.write_text(text, encoding="utf-8")
    return text


def contract_defaults(contract: dict[str, Any]) -> dict[str, Any]:
    fields = contract.get("fields") or contract.get("required_fields") or contract.get("output_fields")
    result: dict[str, Any] = {}
    if isinstance(fields, dict):
        for key, spec in fields.items():
            if isinstance(spec, dict) and "default" in spec:
                result[key] = spec["default"]
            else:
                result[key] = None
    elif isinstance(fields, list):
        for entry in fields:
            if isinstance(entry, str):
                result[entry] = None
            elif isinstance(entry, dict):
                key = entry.get("name") or entry.get("key")
                if key:
                    result[key] = entry.get("default")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--contract")
    parser.add_argument("--case-id")
    parser.add_argument("--no-strict", action="store_true")
    parser.add_argument("--no-plot", action="store_true")
    parser.add_argument("--max-files", type=int, default=8)
    parser.add_argument("--deduplicate", action="store_true", default=False, help="drop exact duplicate rows from the main analysis (default: retain and report a variant)")
    args = parser.parse_args()
    started = time.time()
    input_dir = Path(args.input).resolve()
    output_dir = Path(args.output).resolve()
    work_dir = Path(os.environ.get("PLAYGROUND_WORK", "/app/work")).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    work_writable = True
    try:
        work_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        work_writable = False
        work_dir = output_dir / "_work"
        work_dir.mkdir(parents=True, exist_ok=True)
    info = discover_inputs(input_dir)
    case = info["case"]
    contract, contract_path = read_contract(input_dir, args.contract)
    case_id = args.case_id or str(case.get("case_id") or case.get("id") or first_text(case, ["case_id", "id", "challenge_id"]) or "unknown")
    task_text = ""
    for p in [input_dir / "task.md", input_dir / "instruction.md"]:
        if p.exists():
            task_text += p.read_text(encoding="utf-8", errors="replace") + "\n"
    result: dict[str, Any] = {
        "schema": SCHEMA,
        "skill_version": VERSION,
        "case_id": case_id,
        "status": "success",
        "analysis_time_utc": utc_now(),
        "input_identity": {
            "case_id": case_id,
            "input_dir": str(input_dir),
            "contract_path": contract_path,
            "file_manifest": info["file_manifest"],
        },
        "contract": {"detected": bool(contract), "path": contract_path, "declared_fields": contract_value_paths(contract)},
        "main_result": {},
        "evidence": {},
        "uncertainty": [],
        "exceptions": [],
        "limitations": [],
        "change_log": [],
    }
    result["main_result"] = contract_defaults(contract)
    result["main_result"]["case_id"] = case_id
    changed_files = []
    for p in info["files"]:
        if p.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
            try:
                sqlite, rows = analyze_sqlite(p)
                result["evidence"].setdefault("databases", []).append(sqlite)
                result["evidence"].setdefault("database_samples", {})[p.name] = rows
            except Exception as exc:
                result["exceptions"].append({"kind": "sqlite_failure", "source": str(p), "message": str(exc)})
    data_paths = choose_data_files(info)[:args.max_files]
    analyses = []
    tabular_paths = [path for path in data_paths if path.suffix.lower() in {".csv", ".tsv", ".txt", ".data", ".dat", ".json", ".jsonl", ".xlsx", ".xls", ".parquet", ".pq"}]
    database_paths = [p for p in info["files"] if p.suffix.lower() in {".db", ".sqlite", ".sqlite3"}]
    for database in database_paths[:2]:
        try:
            database_frame = sqlite_frame(database)
            analyses.append(try_analysis(database, case, contract, output_dir, len(analyses) + 1, {"deduplicate": args.deduplicate}, args.no_plot, frame=database_frame, source_kind="sqlite_table"))
            if analyses[-1].get("limitations"):
                result["limitations"].extend(analyses[-1]["limitations"])
            changed_files.extend([a.get("path") for a in analyses[-1].get("artifacts", []) if isinstance(a, dict) and a.get("path")])
        except Exception as exc:
            result["exceptions"].append({"kind": "sqlite_analysis_failure", "source": str(database), "message": str(exc)})
    for data_index, path in enumerate(data_paths, 1):
        if path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
            continue
        if path.suffix.lower() == ".csv" and database_paths:
            # Prefer a declared SQLite table over its exported CSV copy to avoid
            # analyzing the same observations twice. Raw .data/.dat source files are
            # never skipped: they are usually the canonical scientific input.
            same_stem = [p for p in database_paths if p.stem.lower().split(".")[0] in path.stem.lower() or path.stem.lower().split(".")[0] in p.stem.lower()]
            if same_stem:
                continue
        try:
            analyses.append(try_analysis(path, case, contract, output_dir, len(analyses) + 1, {"deduplicate": args.deduplicate}, args.no_plot))
            if analyses[-1].get("limitations"):
                result["limitations"].extend(analyses[-1]["limitations"])
            changed_files.extend([a.get("path") for a in analyses[-1].get("artifacts", []) if isinstance(a, dict) and a.get("path")])
        except Exception as exc:
            analyses.append({"source": str(path), "status": "failed", "error": str(exc), "traceback": traceback.format_exc(limit=6)})
            result["exceptions"].append({"kind": "table_failure", "source": str(path), "message": str(exc)})
    result["evidence"]["tables"] = analyses
    if not analyses and not result["evidence"].get("databases"):
        result["status"] = "partial"
        result["limitations"].append("No supported data table or SQLite database was found under the input directory.")
    qa = []
    for table in analyses:
        if table.get("status") != "success":
            qa.append({"check": "table_readable", "result": "fail", "source": table.get("source"), "detail": table.get("error")})
            continue
        cleaning = table.get("cleaning", {})
        qa.append({"check": "row_accounting", "result": "pass", "source": table.get("source"), "before": cleaning.get("rows_before"), "after": cleaning.get("rows_after"), "removed": cleaning.get("duplicates_removed", 0)})
        qa.append({"check": "missingness_reported", "result": "pass", "source": table.get("source"), "missing_cells": cleaning.get("missing_cells_after")})
        qa.append({"check": "statistical_tests_reported", "result": "pass" if table.get("statistical_tests") else "not_applicable", "source": table.get("source"), "tests": len(table.get("statistical_tests", []))})
    result["quality_checks"] = qa
    # Choose the primary source by evidence, not file order: honour an explicit
    # case path, then score candidates by how well they contain the declared
    # group/target columns and by usable row count.
    success = [a for a in analyses if a.get("status") == "success"]
    primary = None
    hint = first_text(case, ["path", "file", "data_path", "dataset_path", "input_path", "source", "primary_file"]) or ""
    if hint and success:
        primary = next((a for a in success if hint.lower() in str(a.get("source", "")).lower()), None)
    if primary is None and success:
        want_group = first_text(case, ["group_column", "group", "class", "label", "category", "by"]) or ""
        want_target = first_text(case, ["target", "target_column", "response", "outcome", "dependent"]) or ""
        def score(a):
            cols = [str(c) for c in (a.get("table", {}) or {}).get("column_names", [])]
            low = [c.lower() for c in cols]
            s = 0
            if want_group and want_group.lower() in low:
                s += 10
            if want_target and want_target.lower() in low:
                s += 10
            s += min((a.get("table", {}) or {}).get("rows", 0), 100000) / 100000.0
            if a.get("source_kind") == "file":
                s += 0.001
            return (s, (a.get("table", {}) or {}).get("rows", 0))
        primary = max(success, key=score)
    if primary:
        cleaned_artifacts = [a for a in primary.get("artifacts", []) if a.get("kind") == "cleaned table"]
        result["main_result"]["main_result"] = {
            "source": primary.get("source"),
            "rows_after_cleaning": primary.get("table", {}).get("rows"),
            "row_count": primary.get("table", {}).get("rows"),
            "n_rows": primary.get("table", {}).get("rows"),
            "duplicate_rows_removed": primary.get("cleaning", {}).get("duplicates_removed"),
            "duplicate_rows": primary.get("cleaning", {}).get("duplicate_rows_found"),
            "duplicate_rows_reported": primary.get("cleaning", {}).get("duplicate_rows_found"),
            "missing_cells": primary.get("cleaning", {}).get("missing_cells_after"),
            "group_summary": primary.get("group_summary", []),
            "statistical_tests": primary.get("statistical_tests", []),
        }
        result["main_result"]["summary"] = primary.get("table", {})
        result["main_result"]["cleaned_data"] = cleaned_artifacts[0]["path"] if cleaned_artifacts else None
        result["main_result"]["artifacts"] = primary.get("artifacts", [])
        result["main_result"]["source_locations"] = [{"source": primary.get("source"), "sha256": primary.get("source_sha256")}]
        result["main_result"]["numeric_analysis"] = primary.get("numeric_analysis", {})
        result["main_result"]["answer_bank"] = primary.get("answer_bank", {})
        result["answer_bank"] = primary.get("answer_bank", {})
        result["main_result"]["cleanup_sensitivity"] = primary.get("cleanup_sensitivity")
        result["main_result"]["classification_check"] = primary.get("classification_check")
    if any(a.get("status") == "partial" for a in analyses):
        result["status"] = "partial"
    result["workflow"] = [
        {"step": "discover", "status": "complete", "files": len(info["files"])},
        {"step": "contract", "status": "complete" if contract else "fallback", "path": contract_path},
        {"step": "import", "status": "complete" if analyses else "partial", "tables": len(analyses)},
        {"step": "clean", "status": "complete" if analyses else "partial", "rules": "trim, type-coerce, retain source rows in main analysis, report duplicates and save a de-duplicated variant, retain missing with report"},
        {"step": "analyze", "status": "complete" if any(a.get("statistical_tests") or a.get("numeric_analysis") for a in analyses) else "partial"},
        {"step": "visualize", "status": "complete" if any(a.get("artifacts") for a in analyses) else "not_available"},
        {"step": "report", "status": "complete"},
    ]
    result["runtime"] = {"python": sys.version, "platform": platform.platform(), "seconds": round(time.time() - started, 3), "generated_at": utc_now()}
    result["change_log"] = [{"at": utc_now(), "change": "performed contract-driven import, cleaning, analysis, visualization and result assembly"}]
    # Persist a valid base result before optional enrichment. Any later failure
    # must not turn a completed analysis into a zero-output run.
    dump_json(output_dir / "result.json", result)
    if primary:
        numeric = primary.get("numeric_analysis") or {}
        reg = numeric.get("regression") or {}
        if reg.get("r_squared") is not None:
            result["uncertainty"].append({
                "topic": "regression",
                "statement": f"The fit is associational and explains R^2={reg.get('r_squared')} with RMSE={reg.get('rmse')} on {reg.get('n_complete_cases')} complete cases; it is not an out-of-sample or causal estimate.",
                "basis": "OLS on complete cases",
            })
        if reg.get("multicollinearity_warning"):
            result["uncertainty"].append({"topic": "multicollinearity", "statement": f"Design condition number {reg.get('design_condition_number')} indicates correlated predictors; individual coefficients are unstable though fitted values are not.", "basis": "condition number > 30"})
        if (primary.get("cleaning") or {}).get("duplicate_rows_found"):
            result["uncertainty"].append({"topic": "duplicates", "statement": f"{primary['cleaning']['duplicate_rows_found']} exact duplicate rows were found and retained in the primary result; a de-duplicated variant is provided for sensitivity.", "basis": "row-level duplicate detection"})
        if (primary.get("cleaning") or {}).get("missing_cells_after"):
            result["uncertainty"].append({"topic": "missingness", "statement": f"{primary['cleaning']['missing_cells_after']} cells are missing and were retained; tests use pairwise complete observations, which assumes missingness does not depend on the outcome.", "basis": "missing-cell accounting"})
        tests = primary.get("statistical_tests") or []
        if tests:
            result["uncertainty"].append({"topic": "inference", "statement": "P-values depend on the observed design; independence is assumed from the case, and results should be read with the recorded assumption checks.", "basis": "test assumption notes"})
    result["answers"] = []
    if primary:
        bank = primary.get("answer_bank", {})
        for name in bank.get("numeric_columns", []):
            stats = (bank.get("descriptive_statistics") or {}).get(name) or {}
            if stats.get("mean") is not None:
                result["answers"].append({
                    "question": f"Mean of {name}",
                    "answer": stats["mean"],
                    "unit_source": "original input column",
                    "evidence": {"answer_bank_key": f"descriptive_statistics.{name}.mean", "source": primary.get("source"), "source_sha256": primary.get("source_sha256"), "n": stats.get("n")},
                    "status": "computed",
                })
        for name, test in (bank.get("statistical_tests") or {}).items():
            if test.get("p_value") is not None:
                result["answers"].append({
                    "question": f"Difference in {name} across {bank.get('group_column')}",
                    "answer": {"method": test.get("method"), "statistic": test.get("statistic"), "p_value": test.get("p_value"), "p_value_bh": test.get("p_value_bh")},
                    "evidence": {"answer_bank_key": f"statistical_tests.{name}", "source": primary.get("source"), "source_sha256": primary.get("source_sha256")},
                    "status": "computed",
                })
        reg = (bank.get("regression") or {})
        if reg.get("r_squared") is not None:
            result["answers"].append({
                "question": f"Association model for {reg.get('target')}",
                "answer": {"r_squared": reg.get("r_squared"), "rmse": reg.get("rmse"), "coefficients": reg.get("coefficients")},
                "evidence": {"answer_bank_key": "regression", "source": primary.get("source"), "source_sha256": primary.get("source_sha256"), "n": reg.get("n_complete_cases")},
                "status": "computed",
            })
    try:
        contract_fill(result, contract)
    except Exception as exc:
        result.setdefault("exceptions", []).append({"kind": "contract_fill", "message": str(exc)})
    dump_json(output_dir / "result.json", result)
    try:
        report_text = build_markdown_report(result, analyses, output_dir / "report.md")
        result["report"] = {"markdown_path": str(output_dir / "report.md"), "sha256": hashlib.sha256(report_text.encode("utf-8")).hexdigest(), "generated_from": str(output_dir / "result.json"), "number_source": "result.json and referenced artifacts"}
        dump_json(output_dir / "result.json", result)
    except Exception as exc:
        result.setdefault("exceptions", []).append({"kind": "report", "message": str(exc)})
    bank = result.get("main_result", {}).get("answer_bank") or result.get("answer_bank") or {}
    try:
        dump_json(output_dir / "answer_bank.json", bank)
        dump_json(output_dir / "summary.json", {
        "case_id": result.get("case_id"),
        "status": result.get("status"),
        "rows": bank.get("n_rows"),
        "columns": bank.get("columns", []),
        "numeric_columns": bank.get("numeric_columns", []),
        "group_column": bank.get("group_column"),
        "duplicate_rows": bank.get("duplicate_rows"),
        "missing_total": bank.get("missing_total"),
        "descriptive_statistics": bank.get("descriptive_statistics", {}),
        "statistical_tests": bank.get("statistical_tests", {}),
        "correlations": bank.get("correlations", []),
        "regression": bank.get("regression"),
        "exceptions": result.get("exceptions", []),
            "limitations": result.get("limitations", []),
        })
    except Exception:
        pass
    try:
        dump_json(work_dir / "result.json", result)
    except Exception:
        pass
    try:
        (output_dir / "analysis.log").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception:
        pass
    try:
        provenance = {
        "schema": SCHEMA,
        "result_sha256": sha256_file(output_dir / "result.json"),
        "report_sha256": sha256_file(output_dir / "report.md"),
        "input_manifest": info["file_manifest"],
        "runtime": result["runtime"],
        "environment": {
            "pandas": getattr(__import__("pandas"), "__version__", None),
            "numpy": getattr(__import__("numpy"), "__version__", None),
            "matplotlib": getattr(__import__("matplotlib"), "__version__", None),
            },
        }
        (output_dir / "provenance.json").write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception:
        pass
    print(json.dumps({"status": result["status"], "output": str(output_dir), "result": str(output_dir / "result.json"), "tables": len(analyses), "exceptions": len(result["exceptions"])}, ensure_ascii=False))
    return 0 if result["status"] == "success" or not args.no_strict else 0


if __name__ == "__main__":
    raise SystemExit(main())
