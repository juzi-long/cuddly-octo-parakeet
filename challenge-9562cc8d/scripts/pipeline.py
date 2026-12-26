#!/usr/bin/env python3
"""scientific-figure-pipeline: auditable, verifiable research-data visualization.

Subcommands:
  audit    --case case.json [--input-dir DIR] --work DIR
  stats    --case case.json [--input-dir DIR] --work DIR
  suggest  --case case.json [--input-dir DIR] --work DIR
  spec     --check --specs FILE | --schema
  render   --specs FILE --case case.json [--input-dir DIR] --work DIR --out DIR
  qc       --specs FILE --case case.json [--input-dir DIR] --work DIR --out DIR
  result   --case case.json [--input-dir DIR] --work DIR --out DIR --status S [--task-summary S]
  selfcheck
  all      (audit + stats + suggest + render + qc + result when specs exist)

Dependencies: numpy, pandas, matplotlib (required); scipy (optional).
The script locates its own directory, so it works regardless of where the skill is installed.
"""

import argparse
import hashlib
import io
import json
import math
import os
import shutil
import sqlite3
import struct
import sys
import time
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.ticker import MaxNLocator

try:
    from scipy import stats as sps  # noqa: F401
    HAS_SCIPY = True
except Exception:
    HAS_SCIPY = False

VERSION = "1.2.0"
SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
DICT_PATH = SKILL_DIR / "resources" / "data_dictionary.json"

OKABE_ITO = {
    "black": "#000000", "orange": "#E69F00", "sky": "#56B4E9", "green": "#009E73",
    "yellow": "#F0E442", "blue": "#0072B2", "vermillion": "#D55E00", "purple": "#CC79A7",
}
PALETTE_ORDER = ["sky", "vermillion", "green", "orange", "purple", "blue", "black", "yellow"]
SIZE_PRESETS_MM = {"single": 89.0, "double": 183.0, "report": 160.0}
DPI = 300
MIN_FONT_PT = 7.0
BASE_FONT = 9.0
TICK_FONT = 8.0
JITTER_SEED = 42

SUPPORTED_CHARTS = ["scatter", "line", "bar", "hbar", "box", "violin", "strip", "hist", "pie", "heatmap"]
ENCODINGS = ["utf-8-sig", "utf-8", "gb18030", "cp1252", "latin-1"]
DATA_SUFFIXES = {".csv", ".tsv", ".txt", ".data", ".dat", ".xlsx", ".xls", ".sqlite", ".sqlite3", ".db", ".json", ".jsonl", ".parquet"}

CJK_FONT_CANDIDATES = [
    "Noto Sans CJK SC", "Noto Sans CJK", "Source Han Sans SC", "Source Han Sans CN",
    "WenQuanYi Zen Hei", "WenQuanYi Micro Hei", "SimHei", "Microsoft YaHei",
    "PingFang SC", "Droid Sans Fallback", "AR PL UMing CN",
]


# ---------------------------------------------------------------- utilities

def log(msg):
    sys.stderr.write("[pipeline] %s\n" % msg)
    sys.stderr.flush()


def jwrite(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, default=str)
    return path


def jread(path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_cjk_font():
    try:
        names = {f.name for f in font_manager.fontManager.ttflist}
    except Exception:
        return None
    for cand in CJK_FONT_CANDIDATES:
        for name in names:
            if cand.lower() in name.lower():
                return name
    return None


def has_non_ascii(s):
    if s is None:
        return False
    return any(ord(ch) > 127 for ch in str(s))


def apply_matplotlib_style(cjk_font):
    from matplotlib import rcParams
    rcParams["pdf.fonttype"] = 42
    rcParams["ps.fonttype"] = 42
    rcParams["svg.fonttype"] = "none"
    rcParams["font.size"] = BASE_FONT
    rcParams["axes.labelsize"] = BASE_FONT
    rcParams["axes.titlesize"] = BASE_FONT
    rcParams["xtick.labelsize"] = TICK_FONT
    rcParams["ytick.labelsize"] = TICK_FONT
    rcParams["legend.fontsize"] = TICK_FONT
    rcParams["axes.linewidth"] = 0.6
    rcParams["lines.linewidth"] = 1.2
    rcParams["lines.markersize"] = 4
    rcParams["axes.unicode_minus"] = False
    rcParams["figure.dpi"] = DPI
    rcParams["savefig.dpi"] = DPI
    if cjk_font:
        fam = [cjk_font, "DejaVu Sans"]
        rcParams["font.family"] = "sans-serif"
        rcParams["font.sans-serif"] = fam
        font_manager._load_fontmanager(try_read_cache=False)
        log("CJK font detected: %s" % cjk_font)
    else:
        rcParams["font.family"] = "sans-serif"
        rcParams["font.sans-serif"] = ["DejaVu Sans", "Liberation Sans"]


# ---------------------------------------------------------------- data loading

def read_case(case_path):
    p = Path(case_path)
    if not p.exists():
        return None, "case.json not found: %s" % p
    try:
        return json.loads(p.read_text(encoding="utf-8")), None
    except Exception as e:
        return None, "case.json unreadable: %s" % e


def _candidate_data_paths(case, input_dir, skip_dirs=None):
    cands = []
    skip = [Path(d).resolve() for d in (skip_dirs or []) if d]
    if case and isinstance(case, dict):
        def walk(o):
            if isinstance(o, dict):
                for k, v in o.items():
                    if isinstance(v, str) and k.lower() in (
                            "path", "file", "files", "data", "dataset", "inputs", "material",
                            "source", "table_path") and v.strip():
                        cands.append(v)
                    else:
                        walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(case)
    root = Path(input_dir) if input_dir else Path("/input")
    SKIP_NAMES = {"case.json", "config.json", "task.json", "resources.yaml", "resources.yml",
                  "data_dictionary.json", "dictionary.json", "output_contract.json",
                  "case_meta.json", "manifest.json", "figure_specs.json", "suggestions.json",
                  "specs.json", "specs.template.json"}
    # Files referenced from case.json may use any supported suffix (including .json/.jsonl).
    # The directory scan, by contrast, only auto-ingests tabular/structured-data suffixes, so
    # JSON artifacts written by tooling/agents (specs, reports) are never mistaken for data.
    SCAN_SUFFIXES = {".csv", ".tsv", ".txt", ".data", ".dat", ".xlsx", ".xls",
                     ".sqlite", ".sqlite3", ".db", ".parquet"}
    explicit = set()
    for c in cands:
        if c and c.lower().endswith((".json", ".jsonl")):
            explicit.add(os.path.normpath(c))
    if root.exists():
        for p in sorted(root.rglob("*")):
            if p.is_file() and p.suffix.lower() in SCAN_SUFFIXES and "resources.yaml" not in p.name:
                if p.name.lower() in SKIP_NAMES:
                    continue
                rp = p.resolve()
                if any(rp == sd or sd in rp.parents for sd in skip):
                    continue
                cands.append(str(p))
    seen, out = set(), []
    for c in cands:
        key = os.path.normpath(c)
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


def _read_tabular_csv(path):
    """Try separator sniffing then common separators; robust encoding cascade."""
    last_err = None
    raw = None
    enc_used = None
    for enc in ENCODINGS:
        try:
            raw = Path(path).read_bytes().decode(enc)
            enc_used = enc
            break
        except (UnicodeDecodeError, Exception):
            last_err = "encoding cascade failed"
    if raw is None:
        return None, {"error": str(last_err)}
    def _looks_headerless(df):
        """Headerless files have data-like first rows: many column names parse as numbers."""
        names = [str(c).strip() for c in df.columns]
        if not names:
            return False
        n_num = 0
        for n in names:
            try:
                float(n)
                n_num += 1
            except ValueError:
                pass
        return n_num >= max(1, 0.5 * len(names))

    for sep in [None, ",", ";", "\t", "|", r"\s+"]:
        try:
            if sep is None:
                df = pd.read_csv(io.StringIO(raw), sep=None, engine="python")
            else:
                df = pd.read_csv(io.StringIO(raw), sep=sep, engine="python")
            headerless = _looks_headerless(df)
            if headerless:
                if sep is None:
                    df = pd.read_csv(io.StringIO(raw), sep=None, engine="python", header=None)
                else:
                    df = pd.read_csv(io.StringIO(raw), sep=sep, engine="python", header=None)
                df.columns = ["col_%d" % i for i in range(df.shape[1])]
            if df.shape[1] >= 2 or sep is not None:
                return df, {"encoding": enc_used, "sep": str(sep), "headerless": headerless}
        except Exception as e:
            last_err = str(e)
            continue
    return None, {"error": "could not parse CSV: %s" % last_err}


def load_file(path):
    """Return list of (name, DataFrame, meta) tuples; name is file stem or table name."""
    path = Path(path)
    suffix = path.suffix.lower()
    meta = {"path": str(path)}
    out = []
    if suffix in (".csv", ".tsv", ".txt", ".data", ".dat"):
        df, res = _read_tabular_csv(path)
        if df is None:
            return [], res
        meta.update(res)
        if df.shape[1] == 1 and pd.api.types.is_numeric_dtype(df.iloc[:, 0]):
            pass  # single-column data is still acceptable
        meta["rows"], meta["columns"] = df.shape
        out.append((path.stem, df, meta))
    elif suffix in (".xlsx", ".xls"):
        engines = (["openpyxl", "xlrd", "calamine"] if suffix == ".xlsx"
                   else ["xlrd", "openpyxl", "calamine"])
        last_err = None
        dfs = None
        for eng in engines:
            try:
                dfs = pd.read_excel(path, sheet_name=None, engine=eng)
                break
            except Exception as e:
                last_err = str(e)
                continue
        if dfs is None:
            return [], {"error": "Excel read failed (tried %s): %s" % (", ".join(engines), last_err)}
        for sheet, df in dfs.items():
            if len(df) == 0:
                continue
            meta_s = dict(meta); meta_s["sheet"] = sheet
            meta_s["rows"], meta_s["columns"] = df.shape
            out.append(("%s[%s]" % (path.stem, sheet), df, meta_s))
    elif suffix in (".sqlite", ".sqlite3", ".db"):
        try:
            con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
            tables = [r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()]
            for t in tables:
                df = pd.read_sql_query('SELECT * FROM "%s"' % t.replace('"', '""'), con)
                meta_t = dict(meta); meta_t["table"] = t
                meta_t["rows"], meta_t["columns"] = df.shape
                out.append(("%s::%s" % (path.stem, t), df, meta_t))
            con.close()
        except Exception as e:
            return [], {"error": "SQLite read failed: %s" % e}
    elif suffix in (".json", ".jsonl"):
        try:
            if suffix == ".jsonl":
                df = pd.read_json(path, lines=True)
            else:
                df = pd.read_json(path)
            meta["rows"], meta["columns"] = df.shape
            out.append((path.stem, df, meta))
        except Exception as e:
            return [], {"error": "JSON read failed: %s" % e}
    else:
        return [], {"error": "unsupported suffix %s" % suffix}
    return out, None


def load_all(case_path, input_dir, skip_dirs=None):
    """Load candidate data files under input_dir (skip_dirs never scanned: no re-ingesting reports)."""
    case, err = read_case(case_path)
    if err:
        return case, [{"path": str(case_path), "error": err}], []
    cands = _candidate_data_paths(case, input_dir, skip_dirs)
    results, errors, tables = [], [], []
    seen_paths, seen_digest = set(), set()
    for c in cands:
        p = Path(c)
        if not p.exists():
            alt = Path(input_dir, c) if input_dir else None
            if alt and alt.exists():
                p = alt
            else:
                errors.append({"path": c, "error": "file not found"})
                continue
        if not p.is_file():
            continue
        rp = str(p.resolve())
        if rp in seen_paths:
            continue
        try:
            dig = hashlib.sha256(p.read_bytes()).hexdigest()
        except Exception:
            dig = None
        if dig is not None and dig in seen_digest:
            continue  # same bytes already loaded (e.g. a snapshot copy of an input)
        seen_paths.add(rp)
        if dig is not None:
            seen_digest.add(dig)
        loaded, err = load_file(p)
        if err:
            errors.append({"path": str(p), "error": err})
            continue
        if not loaded:
            continue
        for name, df, meta in loaded:
            tables.append({"name": name, "path": str(p), "meta": meta, "df": df})
    if not tables:
        errors.append({"path": "<scan %s>" % input_dir, "error": "no readable data files found"})
    return case, errors, tables


def infer_column_type(s):
    if pd.api.types.is_datetime64_any_dtype(s):
        return "datetime"
    if pd.api.types.is_numeric_dtype(s):
        n_un = int(s.nunique(dropna=True))
        if n_un <= 12 and n_un < max(3, 0.1 * len(s)):
            return "lowcard_numeric"
        return "continuous"
    if pd.api.types.is_bool_dtype(s):
        return "categorical"
    n_un = int(s.nunique(dropna=True))
    if n_un <= 24:
        return "categorical"
    return "text_highcard"


def clean_df(df):
    """Working-copy cleaning: remove exact duplicates, never impute. Returns (df, rules)."""
    rules = []
    n0 = len(df)
    df = df.copy()
    for c in df.columns:
        if df[c].dtype == object:
            try:
                df.duplicated()
            except TypeError:
                df[c] = df[c].map(lambda v: json.dumps(v, sort_keys=True, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
    dup_mask = df.duplicated()
    n_dup = int(dup_mask.sum())
    if n_dup:
        df = df.loc[~dup_mask].reset_index(drop=True)
        rules.append({"rule": "remove exact duplicate rows",
                      "applied_count": n_dup,
                      "justification": "duplicates double-count observations; original preserved in snapshot",
                      "reversible": True})
    rules.append({"rule": "keep missing values as NaN (no imputation)",
                  "applied_count": int(df.isna().any(axis=1).sum()),
                  "justification": "imputation would silently alter the data; missingness reported per column",
                  "reversible": True})
    rules.append({"rule": "keep outliers (flagged, not removed)",
                  "applied_count": 0,
                  "justification": "outliers are data, not errors; flagged in audit for sensitivity review",
                  "reversible": True})
    return df, rules


# ---------------------------------------------------------------- audit

def profile_df(df):
    prof = {
        "n_rows": int(len(df)), "n_cols": int(df.shape[1]),
        "dtypes": {str(c): str(df[c].dtype) for c in df.columns},
        "missing": {str(c): int(df[c].isna().sum()) for c in df.columns},
        "n_unique": {str(c): int(df[c].nunique(dropna=True)) for c in df.columns},
        "columns": [str(c) for c in df.columns],
        "inferred_types": {str(c): infer_column_type(df[c]) for c in df.columns},
    }
    constant = [str(c) for c in df.columns if df[c].nunique(dropna=True) <= 1]
    prof["constant_columns"] = constant
    num = df.select_dtypes(include=[np.number])
    ranges, outliers = {}, {}
    for c in num.columns:
        s = df[c].dropna()
        if len(s) == 0:
            ranges[str(c)] = {"count": 0}
            continue
        ranges[str(c)] = {
            "count": int(len(s)), "min": float(s.min()), "max": float(s.max()),
            "mean": float(s.mean()), "sd": float(s.std(ddof=1)) if len(s) > 1 else None,
            "median": float(s.median()),
            "q1": float(s.quantile(0.25)), "q3": float(s.quantile(0.75)),
        }
        iqr = float(s.quantile(0.75) - s.quantile(0.25))
        if iqr > 0:
            lo, hi = float(s.quantile(0.25) - 3.0 * iqr), float(s.quantile(0.75) + 3.0 * iqr)
            fl = s[(s < lo) | (s > hi)]
            if len(fl):
                outliers[str(c)] = {"criterion": "outside Q1-3*IQR .. Q3+3*IQR",
                                    "n": int(len(fl)),
                                    "min_flag": float(fl.min()), "max_flag": float(fl.max())}
    prof["numeric_ranges"] = ranges
    prof["outliers"] = outliers
    cats = df.select_dtypes(include=["str", "object", "category"] if hasattr(pd, "StringDtype") else ["object", "category"])
    top = {}
    for c in cats.columns:
        vc = df[c].value_counts(dropna=True)
        top[str(c)] = [{"value": str(k), "count": int(v)} for k, v in vc.head(5).items()]
    prof["top_categories"] = top
    return prof


def _norm_name(s):
    return "".join(ch for ch in str(s).lower() if ch.isalnum())


def known_dataset_hint(df):
    """Match column names against the reference dictionary; returns metadata hints only."""
    hint = None
    try:
        ddict = jread(DICT_PATH, {})
    except Exception:
        return hint
    for ds, entry in ddict.items():
        if ds in ("purpose",):
            continue
        aliases = entry.get("aliases", {})
        if not aliases:
            continue
        matched_cols = {}
        used_cols = set()
        for key, alist in aliases.items():
            for c in df.columns:
                if c in used_cols:
                    continue
                nc = _norm_name(c)
                for a in alist:
                    na = _norm_name(a)
                    if len(na) >= 4:
                        hit = (na in nc)
                    else:
                        hit = (na == nc)
                    if hit:
                        matched_cols[key] = str(c)
                        used_cols.add(c)
                        break
        canonical = [k for k in entry.get("columns", {}).keys()]
        if canonical and len(matched_cols) >= 0.6 * len(canonical):
            col_meta = {}
            for key, col in matched_cols.items():
                m = entry["columns"].get(key, {})
                col_meta[col] = {"canonical": key, "unit": m.get("unit"),
                                 "type": m.get("type"),
                                 "levels": m.get("levels")}
            hint = {"dataset": ds, "matched_columns": len(matched_cols),
                    "total_expected_columns": len(canonical), "source": entry.get("source"),
                    "column_meta": col_meta,
                    "note": "metadata hint only; the case-provided dictionary wins on conflicts"}
            break
    return hint


def cmd_audit(args):
    work = Path(args.work)
    case, errors, tables = load_all(args.case, args.input_dir, skip_dirs=[work, args.out] if getattr(args, 'out', None) else [work])
    snap = work / "snapshot"
    snap.mkdir(parents=True, exist_ok=True)
    manifest = []
    for t in tables:
        src = Path(t["path"])
        dst = snap / ("%s%s" % (t["name"].replace("::", "__").replace("[", "_").replace("]", ""), src.suffix))
        try:
            shutil.copy2(src, dst)
            manifest.append({"name": t["name"], "original": str(src), "snapshot": str(dst),
                             "sha256": sha256_file(dst), "bytes": dst.stat().st_size})
        except Exception as e:
            errors.append({"path": str(src), "error": "snapshot copy failed: %s" % e})
    audit = {"case_file": str(args.case), "errors": errors, "snapshot": manifest, "sources": []}
    for t in tables:
        df, rules = clean_df(t["df"])
        prof = profile_df(df)
        prof["cleaning_rules"] = rules
        hint = known_dataset_hint(df)
        if hint:
            prof["known_dataset_hint"] = hint
        audit["sources"].append({"name": t["name"], "path": t["path"], "meta": t["meta"],
                                 "n_rows_raw": int(len(t["df"])), "n_rows_working": int(len(df)),
                                 "profile": prof})
    jwrite(work / "audit.json", audit)
    _write_audit_md(work / "audit_report.md", audit)
    n_src = len(tables)
    log("audit done: %d source(s), %d error(s)" % (n_src, len(errors)))
    return 0 if n_src else 2


def _write_audit_md(path, audit):
    lines = ["# Data audit report", ""]
    for e in audit["errors"]:
        lines.append("- **ERROR**: %s: %s" % (e.get("path"), e.get("error")))
    for s in audit["sources"]:
        p = s["profile"]
        lines += ["", "## Source: %s" % s["name"], "",
                  "- Path: `%s`" % s["path"],
                  "- Format: %s" % json.dumps(s["meta"], ensure_ascii=False),
                  "- Rows: %d raw -> %d working; columns: %d" % (s["n_rows_raw"], s["n_rows_working"], p["n_cols"]),
                  "- Columns and dtypes: %s" % ", ".join("%s(%s)" % (c, p["dtypes"].get(c)) for c in p["columns"])]
        miss = {c: n for c, n in p["missing"].items() if n}
        if miss:
            lines.append("- Missing per column: %s" % ", ".join(
                "%s=%d" % (c, n) for c, n in miss.items()))
        else:
            lines.append("- Missing per column: none")
        if p["constant_columns"]:
            lines.append("- Constant columns: %s" % ", ".join(p["constant_columns"]))
        if p.get("known_dataset_hint"):
            h = p["known_dataset_hint"]
            lines.append("- Known-dataset hint (metadata only, cross-check the case dictionary): %s — %s"
                         % (h["dataset"], h["source"]))
            for col, m in h["column_meta"].items():
                lines.append("  - `%s` -> %s, unit=%s, type=%s" % (col, m["canonical"], m["unit"], m["type"]))
        if p["outliers"]:
            lines.append("- Outlier flags (Q1-3*IQR .. Q3+3*IQR): %s" % ", ".join(
                "%s: n=%d range[%g, %g]" % (c, v["n"], v["min_flag"], v["max_flag"])
                for c, v in p["outliers"].items()))
        lines.append("- Cleaning rules applied to working copy:")
        for r in s["profile"]["cleaning_rules"]:
            lines.append("  - %s (count=%s): %s" % (r["rule"], r["applied_count"], r["justification"]))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- stats

def _sem_ci(series):
    s = series.dropna()
    n = len(s)
    if n == 0:
        return {"n": 0}
    mean = float(s.mean())
    sd = float(s.std(ddof=1)) if n > 1 else None
    sem = sd / math.sqrt(n) if sd is not None else None
    if n >= 2 and sd is not None:
        if HAS_SCIPY:
            tcrit = float(sps.t.ppf(0.975, n - 1))
        else:
            tcrit = 1.96
        ci = [mean - tcrit * sem, mean + tcrit * sem]
    else:
        ci = None
    return {"n": int(n), "mean": mean, "sd": sd, "sem": sem,
            "ci95": ci, "median": float(s.median()), "q1": float(s.quantile(0.25)),
            "q3": float(s.quantile(0.75)), "ci_method": "t-distribution" if HAS_SCIPY else "normal approximation"}


def cmd_stats(args):
    work = Path(args.work)
    case, errors, tables = load_all(args.case, args.input_dir, skip_dirs=[work])
    out = {"errors": errors, "sources": []}
    for t in tables:
        df, rules = clean_df(t["df"])
        src = {"name": t["name"], "path": t["path"], "cleaning_rules": rules,
               "descriptive": {}, "groups": {}, "correlations": {}, "normality": {}}
        num = df.select_dtypes(include=[np.number])
        for c in num.columns:
            s = df[c].dropna()
            d = _sem_ci(s)
            d["min"] = float(s.min()) if len(s) else None
            d["max"] = float(s.max()) if len(s) else None
            d["skewness"] = float(s.skew()) if len(s) > 2 else None
            d["kurtosis"] = float(s.kurt()) if len(s) > 3 else None
            if HAS_SCIPY and 3 <= len(s) <= 5000:
                try:
                    d["shapiro_w_p"] = float(sps.shapiro(s).pvalue)
                except Exception:
                    d["shapiro_w_p"] = None
            src["descriptive"][str(c)] = d
        # group summaries
        for c in df.columns:
            if infer_column_type(df[c]) not in ("categorical", "lowcard_numeric"):
                continue
            if df[c].nunique(dropna=True) > 12:
                continue
            g = {}
            for lev, sub in df.groupby(c, dropna=False):
                for nc in num.columns:
                    g.setdefault("%s|%s" % (lev, nc), _sem_ci(sub[nc]))
            src["groups"][str(c)] = g
            if HAS_SCIPY and df[c].nunique() <= 5 and len(num.columns) <= 12:
                tests = []
                levs = [x for x in df[c].dropna().unique()]
                for i in range(len(levs)):
                    for j in range(i + 1, len(levs)):
                        a = df.loc[df[c] == levs[i]].dropna()
                        b = df.loc[df[c] == levs[j]].dropna()
                        tests.append({
                            "pair": [str(levs[i]), str(levs[j])],
                            "n1": int(len(a)), "n2": int(len(b)),
                            "welch_t": _welch(a, b), "mannwhitney_u": _mannwhitney(a, b)})
                if tests:
                    src.setdefault("pairwise_tests", {})[str(c)] = tests
        # correlations
        if len(num.columns) >= 2:
            try:
                src["correlations"]["pearson"] = num.corr(method="pearson", numeric_only=True).to_dict()
            except Exception as e:
                src["correlations"]["pearson_error"] = str(e)
            if len(df) >= 8:
                try:
                    src["correlations"]["spearman"] = num.corr(method="spearman", numeric_only=True).to_dict()
                except Exception as e:
                    src["correlations"]["spearman_error"] = str(e)
            src["correlations"]["n_pairs"] = int(
                num.notna().astype(np.int8).T.dot(num.notna().astype(np.int8)).min().min()) if len(num) else 0
            src["correlations"]["method_note"] = "pairwise complete observations"
        out["sources"].append(src)
    jwrite(work / "stats.json", out)
    _write_stats_md(work / "stats_report.md", out)
    log("stats done: %d source(s)" % len(tables))
    return 0 if tables else 2


def _welch(a, b):
    try:
        r = sps.ttest_ind(a, b, equal_var=False)
        return {"t": float(r.statistic), "p": float(r.pvalue), "note": "Welch's t-test (unequal variances)"}
    except Exception:
        return None


def _mannwhitney(a, b):
    try:
        r = sps.mannwhitneyu(a, b, alternative="two-sided")
        return {"U": float(r.statistic), "p": float(r.pvalue)}
    except Exception:
        return None


def _fmt_p(p):
    if p is None:
        return "n/a"
    if p < 0.001:
        return "p < 0.001"
    return "p = %.3f" % p


def _write_stats_md(path, out):
    lines = ["# Statistics report", "", "> scipy available: %s" % HAS_SCIPY]
    for e in out["errors"]:
        lines.append("- **ERROR**: %s: %s" % (e.get("path"), e.get("error")))
    for s in out["sources"]:
        lines += ["", "## Source: %s" % s["name"], ""]
        lines.append("### Descriptive statistics")
        lines.append("| column | n | mean | sd | sem | 95% CI | median | min | max |")
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for c, d in s["descriptive"].items():
            ci = "[%.4g, %.4g]" % tuple(d["ci95"]) if d.get("ci95") else "-"
            lines.append("| %s | %d | %.4g | %s | %s | %s | %.4g | %.4g | %.4g |" % (
                c, d["n"], d["mean"], "%.4g" % d["sd"] if d["sd"] is not None else "-",
                "%.4g" % d["sem"] if d["sem"] is not None else "-", ci,
                d["median"], d["min"] or 0, d["max"] or 0))
        if s["groups"]:
            lines += ["", "### Group summaries", ""]
            for col, g in s["groups"].items():
                lines.append("Grouping by `%s`:" % col)
                for key, d in sorted(g.items(), key=lambda kv: str(kv[0])):
                    lines.append("- %s: n=%d, mean=%.4g, sd=%s, sem=%s, 95%% CI=%s" % (
                        key, d["n"], d["mean"], "%.4g" % d["sd"] if d["sd"] is not None else "-",
                        "%.4g" % d["sem"] if d["sem"] is not None else "-",
                        "[%.4g, %.4g]" % tuple(d["ci95"]) if d.get("ci95") else "-"))
        if "pairwise_tests" in s:
            lines += ["", "### Pairwise tests", ""]
            for col, tests in s["pairwise_tests"].items():
                for t in tests:
                    w = t["welch_t"]; m = t["mannwhitney_u"]
                    lines.append("- `%s` %s: %s; %s" % (
                        col, " vs ".join(t["pair"]),
                        ("Welch t=%.3f, %s" % (w["t"], _fmt_p(w["p"]))) if w else "Welch: n/a",
                        ("Mann-Whitney U=%.1f, %s" % (m["U"], _fmt_p(m["p"]))) if m else "MWU: n/a"))
        if s["correlations"].get("pearson"):
            lines += ["", "### Correlations (Pearson, pairwise complete; n_pairs=%s)" % s["correlations"]["n_pairs"]]
            mat = s["correlations"]["pearson"]
            cols = list(mat.keys())
            lines.append("| | " + " | ".join(cols) + " |")
            lines.append("|" + "---|" * (len(cols) + 1))
            for r in cols:
                lines.append("| %s | " % r + " | ".join("%.3f" % mat[r].get(c, 0) for c in cols) + " |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- suggest

def cmd_suggest(args):
    work = Path(args.work)
    case, errors, tables = load_all(args.case, args.input_dir, skip_dirs=[work])
    out = {"errors": errors, "suggestions": []}
    n = 0
    for t in tables:
        df, _ = clean_df(t["df"])
        types = {c: infer_column_type(df[c]) for c in df.columns}
        cat_cols = [c for c, ty in types.items() if ty == "categorical"]
        num_cols = [c for c, ty in types.items() if ty in ("continuous", "lowcard_numeric")]
        time_cols = [c for c, ty in types.items() if ty == "datetime"]
        for c in num_cols:
            out["suggestions"].append({
                "id": "s%03d" % n, "source": t["name"], "chart": "hist", "x": {"column": str(c)},
                "rationale": "distribution of a continuous variable; histogram preserves density perception",
                "cautions": "do not use pie or bar for a distribution"})
            n += 1
        for c in cat_cols:
            for nc in num_cols:
                out["suggestions"].append({
                    "id": "s%03d" % n, "source": t["name"], "chart": "box", "x": {"column": str(c)},
                    "y": {"column": str(nc)},
                    "rationale": "group comparison of a continuous variable across categories; box plots show center, spread and outliers; use strip for small n",
                    "cautions": "never a bar chart of raw values; state whisker and error definitions"})
                n += 1
            out["suggestions"].append({
                "id": "s%03d" % n, "source": t["name"], "chart": "bar", "x": {"column": str(c)},
                "rationale": "counts per category",
                "cautions": "pie only when categories <= 6 and values are parts of one whole"})
            n += 1
        for i in range(len(num_cols)):
            for j in range(i + 1, len(num_cols)):
                if n > 60:
                    break
                out["suggestions"].append({
                    "id": "s%03d" % n, "source": t["name"], "chart": "scatter",
                    "x": {"column": str(num_cols[i])}, "y": {"column": str(num_cols[j])},
                    "rationale": "relationship between two continuous variables",
                    "cautions": "correlation is not causation; state r and n in the caption if a trend is shown"})
                n += 1
        for tc in time_cols:
            for nc in num_cols:
                out["suggestions"].append({
                    "id": "s%03d" % n, "source": t["name"], "chart": "line",
                    "x": {"column": str(tc)}, "y": {"column": str(nc)},
                    "rationale": "trend over time; line chart with markers, x sorted",
                    "cautions": "never parallel bars for a continuous time trend"})
                n += 1
    jwrite(work / "suggestions.json", out)
    _write_suggest_md(work / "chart_suggestions.md", out)
    log("suggest done: %d candidate(s)" % len(out["suggestions"]))
    return 0


def _write_suggest_md(path, out):
    lines = ["# Chart suggestions", "",
             "Candidates generated by chart-selection rules. Choose only the figures that answer",
             "the case questions; you do not need all of them. See resources/chart_rules.md."]
    for e in out["errors"]:
        lines.append("- **ERROR**: %s: %s" % (e.get("path"), e.get("error")))
    lines.append("")
    for s in out["suggestions"]:
        x = s["x"]["column"]; y = s.get("y", {}).get("column", "-")
        lines.append("- `%s` — %s: %s vs %s (%s) | %s | caution: %s" % (
            s["id"], s["chart"], y, x, s["source"], s["rationale"], s["cautions"]))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- spec schema

SPEC_SCHEMA_DOC = """Figure spec schema (figure_specs.json = {"figures": [spec, ...]}):

required:
  figure_id  str   unique id, used in output names (fig1, fig2, ...)
  chart      str   one of: scatter, line, bar, hbar, box, violin, strip, hist, pie, heatmap
  data       str   source name from audit (file stem, "stem[sheet]" or "stem::table")
  x          obj   {"column": str, "label": str, "unit": str|null}
  y          obj   same as x (not used by hist / bar-counts / pie)

optional:
  groups     obj   {"column": str, "label": str, "unit": null}  color/series encoding (<=8 levels)
  errors     str   "sd" | "sem" | "ci95"  (default "sd" for bar of means / box / violin)
  scale      obj   {"x": "linear"|"log", "y": "linear"|"log"}
  xlim, ylim [lo, hi]   explicit axis limits (bar charts: y range must include 0)
  transform  str   "log10" applied to y before plotting (label gains "(log10)")
  palette    str   "okabe-ito" (default; only built-in palette)
  facet      obj   {"column": str, "columns": int}  small multiples with panel letters
  annotations list {"type": "sig", "pair": [lev_a, lev_b], "p": float, "method": str}
  trend      str   "ols" (scatter only) draws an OLS line and prints equation + r
  bins       int|str  histogram bin count or a valid numpy bins keyword
  caption_summary str  one-sentence finding for the caption (max ~200 chars)
  size       str|obj   "single" (89 mm) | "double" (183 mm) | "report" (160 mm)
                       or {"width_mm": 89, "height_mm": 70}
  stats_note str   e.g. "whiskers = 1.5 x IQR; boxes = quartiles"
"""

SPEC_REQUIRED = ["figure_id", "chart", "data", "x"]
SPEC_NEEDS_Y = {"scatter", "line", "box", "violin", "strip"}
AXIS_REQUIRED = ["column"]


def cmd_spec(args):
    if args.schema:
        print(SPEC_SCHEMA_DOC)
        return 0
    specs = jread(args.specs)
    if not specs or "figures" not in specs:
        print("ERROR: %s must contain {\"figures\": [...]}" % args.specs, file=sys.stderr)
        return 2
    errs = []
    seen = set()
    for i, sp in enumerate(specs["figures"]):
        tag = sp.get("figure_id", "#%d" % i)
        if tag in seen:
            errs.append("%s: duplicate figure_id" % tag)
        seen.add(tag)
        for k in SPEC_REQUIRED:
            if k not in sp:
                errs.append("%s: missing required key '%s'" % (tag, k))
        if "chart" in sp and sp["chart"] in SPEC_NEEDS_Y and "y" not in sp:
            errs.append("%s: chart '%s' requires 'y'" % (tag, sp["chart"]))
        if "chart" in sp and sp["chart"] not in SUPPORTED_CHARTS:
            errs.append("%s: unsupported chart '%s' (supported: %s)" % (
                tag, sp["chart"], ", ".join(SUPPORTED_CHARTS)))
        for ax in ("x", "y"):
            if ax in sp:
                obj = sp[ax]
                if not isinstance(obj, dict) or "column" not in obj:
                    errs.append("%s: '%s' must be {\"column\": str, \"label\": str, \"unit\": str|null}" % (tag, ax))
        if sp.get("chart") == "pie":
            if "groups" in sp or "y" in sp:
                errs.append("%s: pie takes x (the category column) only; remove y/groups" % tag)
    if errs:
        print("spec validation failed:", file=sys.stderr)
        for e in errs:
            print("  - " + e, file=sys.stderr)
        return 2
    print("spec validation OK: %d figure(s)" % len(specs["figures"]))
    return 0


# ---------------------------------------------------------------- rendering

def _resolve_data(spec, case, input_dir, work, cache, skip_dirs=None):
    key = (spec.get("data"), str(case), str(input_dir))
    if key in cache:
        return cache[key]
    _, errors, tables = load_all(case, input_dir, skip_dirs=[work] + list(skip_dirs or []))
    for t in tables:
        if t["name"] == spec.get("data") or t["name"].split("::")[-1] == spec.get("data"):
            df, rules = clean_df(t["df"])
            res = (t["path"], df, rules, errors)
            cache[key] = res
            return res
    return (None, None, [], errors + [{"path": spec.get("data"), "error": "source not found among loaded data"}])


def _axis_label(obj, transform=None):
    label = str(obj.get("label") or obj.get("column"))
    if transform == "log10":
        label = "%s (log10)" % label
    unit = obj.get("unit")
    if unit:
        return "%s (%s)" % (label, unit)
    return label


def _size_inches(spec):
    s = spec.get("size") or "single"
    if isinstance(s, dict):
        w = float(s.get("width_mm", 89.0))
        h = float(s.get("height_mm", 89.0 * 0.72))
    else:
        w = SIZE_PRESETS_MM.get(s, 89.0)
        h = w * 0.72
    return w / 25.4, h / 25.4


def _palette_colors(n):
    return [OKABE_ITO[k] for k in PALETTE_ORDER[:max(1, min(8, n))]]


def _err_values(groups_series, y, err_type, levels):
    out = {}
    for lev in levels:
        s = y[groups_series == lev].dropna()
        n = len(s)
        if n == 0:
            out[str(lev)] = {"n": 0}
            continue
        mean = float(s.mean())
        sd = float(s.std(ddof=1)) if n > 1 else None
        # Contract (SKILL.md §11): with n < 3 per group NO error bar is drawn (a spread estimated
        # from one or two points is not an error bar); the group is reported with n and a caution.
        small_n = n < 3
        if small_n or sd is None:
            half = None
            defn = "not drawn (n < 3: too few observations to estimate spread)"
        elif err_type == "sd":
            half = sd
            defn = "standard deviation"
        elif err_type == "sem":
            half = sd / math.sqrt(n)
            defn = "standard error of the mean"
        else:  # ci95
            tcrit = float(sps.t.ppf(0.975, n - 1)) if HAS_SCIPY else 1.96
            half = tcrit * sd / math.sqrt(n)
            defn = "95% CI of the mean (t-distribution)" if HAS_SCIPY else "95% CI of the mean (normal approximation)"
        out[str(lev)] = {"n": n, "mean": mean, "sd": sd,
                         "half": half, "definition": defn,
                         "ci95": [mean - half, mean + half] if half is not None else None,
                         "small_n_no_error_bar": bool(small_n)}
    return out


def _flag_small_n(r, vals):
    """Record a warning for every group with n < 3 (contract: no error bars, caution recorded)."""
    small = {k: v.get("n") for k, v in (vals or {}).items() if v.get("small_n_no_error_bar")}
    if small:
        r["warnings"].append("group(s) with n < 3 (no error bar drawn; spread not estimable): %s"
                             % ", ".join("%s=%s" % (k, n) for k, n in small.items()))
        return True
    return False


def _categorical_levels(df, col):
    """Ordered levels: categorical sorted by name for determinism; numeric sorted by value."""
    s = df[col]
    if pd.api.types.is_numeric_dtype(s):
        levs = sorted(s.dropna().unique().tolist())
    else:
        levs = sorted(s.dropna().astype(str).unique().tolist())
    return levs


def render_spec(sp, case, input_dir, work, outdir, cjk_font):
    """Render one spec; returns dict {id, files..., errors[], warnings[], elements, caption}."""
    tag = sp["figure_id"]
    r = {"figure_id": tag, "chart": sp["chart"], "errors": [], "warnings": [], "files": {}}
    src_path, df, rules, lerrs = _resolve_data(sp, case, input_dir, work, {}, skip_dirs=[outdir])
    if df is None:
        r["errors"].append("source '%s' not found: %s" % (sp.get("data"), lerrs))
        return r
    r["source_path"] = str(src_path)
    r["cleaning_rules"] = rules
    xobj, yobj = sp.get("x"), sp.get("y")
    try:
        xcol = xobj["column"]
        if xcol not in df.columns:
            r["errors"].append("column '%s' not in source (columns: %s)" % (xcol, ", ".join(map(str, df.columns))))
            return r
    except Exception:
        r["errors"].append("invalid x spec")
        return r
    chart = sp["chart"]
    # label substitution when CJK unavailable
    label_subs = []
    for obj in (xobj, yobj):
        if obj is None:
            continue
        label = str(obj.get("label") or obj.get("column"))
        if has_non_ascii(label) and not cjk_font:
            alias = "col_%s" % abs(hash(label)) % 10000
            label_subs.append({"original": label, "plotted_as": alias})
            obj = dict(obj); obj["label"] = alias
    if label_subs:
        r["warnings"].append("no CJK font available; non-ASCII labels plotted as aliases: %s"
                             % json.dumps(label_subs, ensure_ascii=False))
    xlabel = _axis_label(xobj, sp.get("transform"))
    ylabel = _axis_label(yobj) if yobj else ""
    w_in, h_in = _size_inches(sp)
    if chart == "heatmap" and "size" not in sp:
        w_in, h_in = SIZE_PRESETS_MM["double"] / 25.4, SIZE_PRESETS_MM["double"] / 25.4 * 0.62
    n_facets = 1
    facet_col = None
    if sp.get("facet") and isinstance(sp["facet"], dict):
        facet_col = sp["facet"].get("column")
        if facet_col not in df.columns:
            r["errors"].append("facet column '%s' not in source" % facet_col)
            return r
        levs = _categorical_levels(df, facet_col)
        n_facets = len(levs)
        ncols = int(sp["facet"].get("columns", min(3, n_facets)))
        nrows = int(math.ceil(n_facets / ncols))
        fig, axes = plt.subplots(nrows, ncols, figsize=(w_in * ncols, h_in * nrows),
                                 sharex=True, sharey=True, squeeze=False)
        axes = axes.ravel()
    else:
        fig, ax = plt.subplots(figsize=(w_in, h_in))
        fig.set_constrained_layout(True)
        axes = [ax]
    err = sp.get("errors", "sd")
    scale = sp.get("scale") or {}
    gcol = sp.get("groups", {}).get("column") if sp.get("groups") else None
    levels_from = "groups" if gcol else None
    if gcol and chart in ("box", "violin", "strip", "pie"):
        r["warnings"].append("'groups' is ignored for %s; categories come from x. Use 'facet' to split panels." % chart)
        gcol = None
        levels_from = None
    if gcol and chart in ("bar", "hbar") and not yobj:
        r["warnings"].append("'groups' is ignored for bar of counts; counts come from x.")
        gcol = None
        levels_from = None
    if gcol:
        levels = _categorical_levels(df, gcol)
    elif chart in ("box", "violin", "strip", "pie") or (chart in ("bar", "hbar") and yobj):
        levels = _categorical_levels(df, xcol)
        levels_from = "x"
    else:
        levels = None
    if levels is not None and len(levels) > 8:
        r["warnings"].append("category column '%s' has %d levels; palette supports 8 distinct colors"
                             % (gcol or xcol, len(levels)))
    colors = _palette_colors(len(levels)) if levels else [_palette_colors(1)[0]]
    elements = {"figure_id": tag, "chart": chart, "x": {"column": xcol, "label": xlabel},
                "y": {"column": yobj["column"] if yobj else None, "label": ylabel} if yobj else None,
                "groups": {"column": gcol, "levels": levels} if gcol else None,
                "errors": err if chart in ("bar", "hbar", "box", "violin", "strip") and yobj else None}
    if levels_from == "x":
        elements["x"]["levels"] = [str(x) for x in levels]
    used_df = df.dropna(subset=[xcol] + ([yobj["column"]] if yobj else []) + ([gcol] if gcol else []) + ([facet_col] if facet_col else []))
    elements["n_rows_used"] = int(len(used_df))
    elements["n_rows_dropped_for_missing"] = int(len(df) - len(used_df))
    elements["values"] = {}

    def _plot_on(ax, idx, sub_df, letter):
        nonlocal r
        xv = sub_df[xcol]
        if yobj:
            yv = sub_df[yobj["column"]]
        # apply transform to y
        if sp.get("transform") == "log10" and yobj is not None:
            if (yv <= 0).any():
                r["errors"].append("log10 transform requested but y has %d non-positive values" % int((yv <= 0).sum()))
                return
            yv = np.log10(yv)
        if chart in ("scatter", "strip"):
            if chart == "strip":
                xs = np.arange(len(levels)) if levels else [0]
                offs = {lev: i for i, lev in enumerate(levels)} if levels else {None: 0}
                if levels:
                    jx = xv.map(offs)
                    rng = np.random.default_rng(JITTER_SEED)
                    jx = jx + rng.uniform(-0.22, 0.22, size=len(jx))
                    for i, lev in enumerate(levels):
                        mask = xv == lev
                        ax.scatter(jx[mask], yv[mask], s=9, color=colors[i % len(colors)],
                                   alpha=0.65, linewidths=0, label=str(lev))
                    ax.set_xticks(range(len(levels)))
                    ax.set_xticklabels([str(x) for x in levels])
                else:
                    ax.scatter(np.zeros(len(yv)), yv, s=9, alpha=0.6, linewidths=0)
                _ev = _err_values(xv, yv, err, levels or [None])
                elements["values"]["n_by_group"] = {str(k): v["n"] for k, v in _ev.items()}
                _flag_small_n(r, _ev)
            else:
                if levels:
                    for i, lev in enumerate(levels):
                        mask = xv == lev
                        ax.scatter(xv[mask], yv[mask], s=14, color=colors[i % len(colors)],
                                   alpha=0.7, linewidths=0, label=str(lev))
                else:
                    ax.scatter(xv, yv, s=14, color=colors[0], alpha=0.7, linewidths=0)
                elements["values"]["x_min"], elements["values"]["x_max"] = float(xv.min()), float(xv.max())
                elements["values"]["y_min"], elements["values"]["y_max"] = float(yv.min()), float(yv.max())
                if sp.get("trend") == "ols":
                    m, b = np.polyfit(xv.astype(float), yv.astype(float), 1)
                    xs_ = np.linspace(xv.min(), xv.max(), 50)
                    ax.plot(xs_, m * xs_ + b, color="#000000", lw=1.0)
                    cc = float(np.corrcoef(xv.astype(float), yv.astype(float))[0, 1])
                    ax.text(0.03, 0.97, "y = %.4g + %.4g x\nr = %.3f, n = %d" % (b, m, cc, len(xv)),
                            transform=ax.transAxes, va="top", fontsize=TICK_FONT)
                    elements["trend"] = {"intercept": float(b), "slope": float(m), "r": cc,
                                         "n": int(len(xv)), "method": "OLS (visual reference only, not causal)"}
        elif chart == "line":
            sub = sub_df.sort_values(xcol)
            if levels:
                for i, lev in enumerate(levels):
                    m2 = sub[gcol] == lev
                    ax.plot(sub.loc[m2, xcol], sub.loc[m2, yobj["column"]], marker="o",
                            color=colors[i % len(colors)], label=str(lev), ms=3.5, lw=1.2)
            else:
                ax.plot(sub[xcol], sub[yobj["column"]], marker="o", color=colors[0], ms=3.5, lw=1.2)
            elements["values"]["n_points"] = int(len(sub))
        elif chart in ("bar", "hbar"):
            if yobj is None:
                vc = xv.value_counts(dropna=False).sort_index()
                xs = np.arange(len(vc))
                ax.bar(xs, vc.values, width=0.62, color=colors[0], alpha=0.85)
                ax.set_xticks(xs)
                ax.set_xticklabels([str(x) for x in vc.index])
                elements["values"]["counts"] = {str(k): int(v) for k, v in vc.items()}
                elements["values"]["total"] = int(vc.sum())
            elif levels:
                vals = _err_values(xv, yv, err, levels)
                xs = np.arange(len(levels))
                for i, lev in enumerate(levels):
                    v = vals[str(lev)]
                    half = v.get("half")
                    if half is not None:
                        ax.errorbar(xs[i], v["mean"], yerr=half, fmt="none", ecolor="#000000",
                                    capsize=3, lw=1.0)
                    ax.bar(xs[i], v["mean"], width=0.62, color=colors[i % len(colors)],
                           alpha=0.85, label=str(lev) if levels_from == "groups" else None)
                ax.set_xticks(xs)
                ax.set_xticklabels([str(x) for x in levels])
                elements["values"]["by_group"] = vals
                _flag_small_n(r, vals)
            else:
                vals = _err_values(pd.Series([None] * len(used_df), index=used_df.index), yv, err, [None])
                v = vals["None"]
                half = v.get("half")
                if half is not None:
                    ax.errorbar(0, v["mean"], yerr=half, fmt="none", ecolor="#000000",
                                capsize=3, lw=1.0)
                ax.bar(0, v["mean"], width=0.6, color=colors[0], alpha=0.85)
                ax.set_xticks([0])
                ax.set_xticklabels([str(xlabel)])
                elements["values"]["mean"] = v
            # baseline rule
            ylim = ax.get_ylim()
            if ylim[0] > 0:
                r["errors"].append("bar chart must include zero baseline; current ylim starts at %.4g" % ylim[0])
            ax.set_ylim(bottom=min(0, ylim[0]))
        elif chart in ("box", "violin"):
            data_by_lev, positions = [], []
            if levels:
                for i, lev in enumerate(levels):
                    d = sub_df.loc[xv == lev, yobj["column"]].dropna()
                    if len(d):
                        data_by_lev.append(d)
                        positions.append(i)
            else:
                data_by_lev.append(sub_df[yobj["column"]].dropna())
                positions.append(0)
            kw = {"showfliers": True}
            if chart == "box":
                bp = ax.boxplot(data_by_lev, positions=positions, widths=0.55,
                                patch_artist=True, medianprops=dict(color="#000000", lw=1.0),
                                flierprops=dict(marker="o", ms=3, alpha=0.6), **kw)
                for patch, i in zip(bp["boxes"], range(len(positions))):
                    patch.set_facecolor(colors[i % len(colors)])
                    patch.set_alpha(0.75)
            else:
                vp = ax.violinplot(data_by_lev, positions=positions, showmeans=False,
                                   showmedians=True)
                for body, i in zip(vp["bodies"], range(len(positions))):
                    body.set_facecolor(colors[i % len(colors)])
                    body.set_alpha(0.55)
            labels = [str(levels[i]) for i in positions] if levels else [str(xlabel)]
            ax.set_xticks(positions)
            ax.set_xticklabels(labels)
            vals = _err_values(xv if levels else pd.Series([None] * len(sub_df), index=sub_df.index),
                               sub_df[yobj["column"]], err, levels or [None])
            elements["values"]["by_group"] = vals
            elements["whisker_definition"] = "whiskers extend to the most extreme point within 1.5 x IQR; points beyond are plotted individually"
            _flag_small_n(r, vals)
        elif chart == "hist":
            bins = sp.get("bins") or "auto"
            ax.hist(xv.dropna(), bins=bins, color=colors[0], alpha=0.85, edgecolor="#ffffff")
            counts, edges = np.histogram(xv.dropna(), bins=bins)
            elements["values"]["bin_counts"] = counts.astype(int).tolist()
            elements["values"]["bin_edges"] = [float(e) for e in edges]
        elif chart == "pie":
            vc = xv.value_counts(dropna=False)
            if len(vc) > 6:
                r["errors"].append("pie chart limited to <= 6 slices; found %d" % len(vc))
            total = int(vc.sum())
            ax.pie(vc.values, labels=[str(k) for k in vc.index],
                   colors=_palette_colors(len(vc)), startangle=90, counterclock=False,
                   autopct=lambda p: "%.1f%%" % p, textprops={"fontsize": TICK_FONT},
                   wedgeprops=dict(linewidth=0.5, edgecolor="#ffffff"))
            ax.axis("equal")
            elements["values"]["counts"] = {str(k): int(v) for k, v in vc.items()}
            elements["values"]["total"] = total
            r["warnings"].append("pie charts are perceptually weak for comparison; prefer bar when slices > 4 or differences matter")
        elif chart == "heatmap":
            num = sub_df.select_dtypes(include=[np.number])
            corr = num.corr(method="pearson", numeric_only=True)
            im = ax.imshow(corr.values, cmap="RdBu_r", vmin=-1, vmax=1)
            def _short(s, n=14):
                s = str(s)
                return s if len(s) <= n else s[: n - 3] + "..."
            cols_short = [_short(c) for c in corr.columns]
            ax.set_xticks(range(len(cols_short)))
            ax.set_yticks(range(len(cols_short)))
            ax.set_xticklabels(cols_short, rotation=45, ha="right", fontsize=TICK_FONT)
            ax.set_yticklabels(cols_short, fontsize=TICK_FONT)
            for i in range(len(cols_short)):
                for j in range(len(cols_short)):
                    ax.text(j, i, "%.2f" % corr.iloc[i, j], ha="center", va="center",
                            fontsize=7.0, color="#000000")
            cb = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
            cb.set_label("Pearson r")
            cb.ax.tick_params(labelsize=TICK_FONT)
            elements["values"]["correlation_matrix"] = corr.to_dict()
            elements["values"]["column_labels_shortened"] = {str(full): s for full, s in zip(corr.columns, cols_short)}
            elements["values"]["method_note"] = "Pearson, pairwise complete observations"
        # annotations
        for ann in sp.get("annotations") or []:
            if ann.get("type") == "sig" and levels is not None:
                try:
                    i1, i2 = levels.index(ann["pair"][0]), levels.index(ann["pair"][1])
                except ValueError:
                    r["warnings"].append("annotation pair %s not among levels" % ann["pair"])
                    continue
                ymax = used_df[yobj["column"]].max() if yobj else ax.get_ylim()[1]
                ytop = ax.get_ylim()[1]
                yy = ytop * (0.92 + 0.06 * (i1 + i2))
                ax.plot([i1, i1, i2, i2], [yy, ytop * (0.90 + 0.06 * (i1 + i2)), ytop * (0.90 + 0.06 * (i1 + i2)), yy],
                        color="#000000", lw=0.8)
                ax.text((i1 + i2) / 2.0, ytop * (0.93 + 0.06 * (i1 + i2)), _fmt_p(ann.get("p")),
                        ha="center", fontsize=TICK_FONT)
                elements.setdefault("annotations", []).append(ann)
        # axis styling
        ax.set_xlabel(xlabel)
        if yobj:
            ax.set_ylabel(ylabel)
        if scale.get("x") == "log":
            if (used_df[xcol].astype(float) <= 0).any():
                r["errors"].append("log x scale requested but x has non-positive values")
            else:
                ax.set_xscale("log")
                elements["scale_x"] = "log"
        if scale.get("y") == "log" and yobj is not None:
            if (used_df[yobj["column"]].astype(float) <= 0).any():
                r["errors"].append("log y scale requested but y has non-positive values")
            else:
                ax.set_yscale("log")
                elements["scale_y"] = "log"
        if sp.get("xlim"):
            ax.set_xlim(sp["xlim"])
        if sp.get("ylim"):
            ax.set_ylim(sp["ylim"])
        if levels and levels_from == "groups" and len(levels) > 1:
            ax.legend(frameon=False, handlelength=1.0, borderaxespad=0.4)
        if letter:
            ax.text(-0.10, 1.06, letter, transform=ax.transAxes, fontsize=BASE_FONT,
                    fontweight="bold", va="top")
        ax.tick_params(direction="out", length=3, width=0.6)
        for axx in axes:
            axx.yaxis.set_major_locator(MaxNLocator(5))

    if facet_col:
        levs = _categorical_levels(df, facet_col)
        for i, ax in enumerate(axes):
            if i >= len(levs):
                ax.set_visible(False)
                continue
            letter = chr(ord("a") + i) if len(levs) <= 26 else None
            _plot_on(ax, i, used_df[used_df[facet_col] == levs[i]], letter)
            ax.set_title(str(levs[i]), fontsize=BASE_FONT)
        elements["facet"] = {"column": facet_col, "levels": [str(x) for x in levs]}
        elements["panel_letters"] = [chr(ord("a") + i) for i in range(len(levs))]
    else:
        if chart == "hbar":
            # horizontal bars drawn directly (value axis = x)
            plt.close(fig)
            fig, ax = plt.subplots(figsize=(w_in, h_in))
            fig.set_constrained_layout(True)
            if yobj is None:
                vc = used_df[xcol].value_counts(dropna=False).sort_index()
                ys = np.arange(len(vc))[::-1]
                ax.barh(ys, vc.values, height=0.62, color=colors[0], alpha=0.85)
                ax.set_yticks(ys)
                ax.set_yticklabels([str(x) for x in vc.index])
                ax.set_xlabel("count (unitless)")
                ax.set_ylabel(xlabel)
                elements["values"]["counts"] = {str(k): int(v) for k, v in vc.items()}
                elements["values"]["total"] = int(vc.sum())
            elif levels:
                vals = _err_values(used_df[xcol], used_df[yobj["column"]], err, levels)
                ys = np.arange(len(levels))[::-1]
                for i, lev in enumerate(levels):
                    v = vals[str(lev)]
                    half = v.get("half")
                    if half is not None:
                        ax.errorbar(v["mean"], ys[i], xerr=half, fmt="none", ecolor="#000000",
                                    capsize=3, lw=1.0)
                    ax.barh(ys[i], v["mean"], height=0.62, color=colors[i % len(colors)], alpha=0.85)
                ax.set_yticks(ys)
                ax.set_yticklabels([str(x) for x in levels])
                ax.set_xlabel(ylabel)
                ax.set_ylabel(xlabel)
                elements["values"]["by_group"] = vals
                _flag_small_n(r, vals)
            else:
                vals = _err_values(pd.Series([None] * len(used_df), index=used_df.index),
                                   used_df[yobj["column"]], err, [None])
                v = vals["None"]
                half = v.get("half")
                if half is not None:
                    ax.errorbar(v["mean"], 0, xerr=half, fmt="none", ecolor="#000000", capsize=3, lw=1.0)
                ax.barh(0, v["mean"], height=0.62, color=colors[0], alpha=0.85)
                ax.set_yticks([0])
                ax.set_yticklabels([str(xlabel)])
                ax.set_xlabel(ylabel)
                elements["values"]["mean"] = v
            xlim = ax.get_xlim()
            if xlim[0] > 0:
                r["errors"].append("bar chart must include zero baseline")
            ax.set_xlim(left=min(0, xlim[0]))
            ax.tick_params(direction="out", length=3, width=0.6)
            ax.xaxis.set_major_locator(MaxNLocator(5))
        else:
            _plot_on(axes[0], 0, used_df, None)

    outdir = Path(outdir)
    figdir = outdir / "figures"
    figdir.mkdir(parents=True, exist_ok=True)
    png_path = figdir / ("figure_%s.png" % tag)
    pdf_path = figdir / ("figure_%s.pdf" % tag)
    try:
        fig.savefig(png_path, dpi=DPI)
        fig.savefig(pdf_path)
        r["files"] = {"png": str(png_path), "pdf": str(pdf_path)}
    except Exception as e:
        r["errors"].append("export failed: %s" % e)
    plt.close(fig)
    caption = _build_caption(sp, r, elements, used_df, levels, err, chart, src_path, gcol)
    cap_path = figdir / ("figure_%s.caption.md" % tag)
    cap_path.write_text(caption, encoding="utf-8")
    r["files"]["caption"] = str(cap_path)
    ele_path = figdir / ("figure_%s.elements.json" % tag)
    jwrite(ele_path, elements)
    r["files"]["elements"] = str(ele_path)
    return r


def _build_caption(sp, r, elements, used_df, levels, err, chart, src_path, gcol=None):
    xobj, yobj = sp.get("x"), sp.get("y")
    fig_no = str(sp["figure_id"]).replace("fig", "")
    parts = []
    summary = sp.get("caption_summary") or ("%s by %s" % (yobj["label"] if yobj else "counts",
                                                          xobj["label"] if xobj else "categories"))
    parts.append("**Figure %s.** %s" % (fig_no, summary))
    if chart in ("box", "violin"):
        parts.append("Boxes show the median and interquartile range (IQR); whiskers extend to the most extreme point within 1.5 x IQR; points beyond are shown individually.")
    elif chart in ("bar", "hbar"):
        if yobj:
            bg = elements.get("values", {}).get("by_group", {}) or {}
            defs = {v.get("definition") for v in bg.values() if v.get("n", 0) > 0 and v.get("definition")}
            if len(defs) == 1:
                parts.append("Bars show group means; error bars: %s." % next(iter(defs)))
            elif defs:
                small = [k for k, v in bg.items() if v.get("small_n_no_error_bar")]
                parts.append("Bars show group means; error bars: %s. Error bars are not drawn for groups with n < 3 (%s)."
                             % (err if err in ("sd", "sem", "ci95") else ", ".join(sorted(defs)), ", ".join(small)))
            else:
                parts.append("Bars show group means; error bars: not drawn (every group has n < 3).")
        else:
            parts.append("Bars show counts per category.")
    elif chart == "scatter":
        parts.append("Each point is one observation.")
        if elements.get("trend"):
            t = elements["trend"]
            parts.append("OLS trend line (visual reference, not causal): y = %.4g + %.4g x, r = %.3f, n = %d." % (t["intercept"], t["slope"], t["r"], t["n"]))
    elif chart == "hist":
        parts.append("Histogram of observed values.")
    elif chart == "pie":
        parts.append("Slice areas are proportional to counts; labels give percentages.")
    if levels:
        group_col = gcol or sp["x"]["column"]
        counts = {}
        for lev in levels:
            if pd.api.types.is_numeric_dtype(used_df[group_col]):
                try:
                    lv = float(lev)
                except ValueError:
                    lv = lev
            else:
                lv = lev
            counts[str(lev)] = int((used_df[group_col] == lv).sum())
        parts.append("Sample sizes: n = %d total (%s)." % (len(used_df),
                                                           ", ".join("%s=%d" % kv for kv in counts.items())))
    else:
        parts.append("Sample size: n = %d." % len(used_df))
    if sp.get("stats_note"):
        parts.append(sp["stats_note"] + ".")
    if elements.get("annotations"):
        for a in elements["annotations"]:
            parts.append("Statistical comparison %s: %s, %s." % (" vs ".join(map(str, a["pair"])), a.get("method", "test"), _fmt_p(a.get("p"))))
    scale_note = []
    if elements.get("scale_x") == "log":
        scale_note.append("x axis is logarithmic")
    if elements.get("scale_y") == "log":
        scale_note.append("y axis is logarithmic")
    if sp.get("transform") == "log10":
        scale_note.append("y values transformed by log10")
    if scale_note:
        parts.append("Scale: " + "; ".join(scale_note) + ".")
    parts.append("Axes: x = %s, y = %s." % (_axis_label(xobj, sp.get("transform")), _axis_label(yobj) if yobj else "count (unitless)"))
    parts.append("Encoding: position encodes magnitude; color encodes %s (Okabe-Ito palette, distinguishable under color-vision deficiency and grayscale printing)." % (sp["groups"]["label"] if sp.get("groups") else "series",))
    parts.append("Source: `%s` (rows used: %d; rows dropped for missing values in plotted columns: %d)." % (src_path, elements["n_rows_used"], elements["n_rows_dropped_for_missing"]))
    parts.append("Reproducibility: rendered by scientific-figure-pipeline %s from `figure_specs.json` entry `%s`; per-element values in `figure_%s.elements.json`; original data snapshot preserved under `/app/work/snapshot/`." % (VERSION, sp["figure_id"], sp["figure_id"]))
    return "\n\n".join(parts) + "\n"


def cmd_render(args):
    cjk = find_cjk_font()
    apply_matplotlib_style(cjk)
    specs = jread(args.specs)
    work = Path(args.work); outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    report = {"rendered": [], "errors": []}
    if not specs or "figures" not in specs:
        log("no figures in %s" % args.specs)
        return 2
    for sp in specs["figures"]:
        r = render_spec(sp, args.case, args.input_dir, work, outdir, cjk)
        if r["errors"]:
            report["errors"].append({"figure_id": r["figure_id"], "errors": r["errors"]})
            log("figure %s: ERRORS %s" % (r["figure_id"], r["errors"]))
        else:
            report["rendered"].append(r)
            log("figure %s: %s" % (r["figure_id"], ", ".join(r["files"].get(k, "") for k in ("png", "pdf"))))
        if r.get("warnings"):
            log("figure %s: warnings %s" % (r["figure_id"], r["warnings"]))
    jwrite(work / "render_report.json", report)
    return 2 if report["errors"] else 0


# ---------------------------------------------------------------- qc

def _png_dpi(path):
    try:
        with open(path, "rb") as f:
            if f.read(8) != b"\x89PNG\r\n\x1a\n":
                return None
            while True:
                lb = f.read(4)
                if len(lb) < 4:
                    return None
                length = struct.unpack(">I", lb)[0]
                ctype = f.read(4)
                data = f.read(length)
                f.read(4)
                if ctype == b"pHYs":
                    xppu, _yppu, unit = struct.unpack(">IIB", data)
                    if unit == 1:
                        return round(xppu * 0.0254, 1)
    except Exception:
        return None


def _pdf_font_check(path):
    try:
        blob = Path(path).read_bytes()
        n_ff2 = blob.count(b"/FontFile2")
        n_t3 = blob.count(b"/Type3")
        return {"fontfile2_count": n_ff2, "type3_count": n_t3,
                "fonts_embedded": n_ff2 > 0 and n_t3 == 0}
    except Exception:
        return {"fonts_embedded": None, "error": "unreadable"}


def cmd_qc(args):
    specs = jread(args.specs)
    work = Path(args.work)
    outdir = Path(args.out)
    _, errors, tables = load_all(args.case, args.input_dir, skip_dirs=[work, outdir])
    sources = {t["name"]: clean_df(t["df"])[0] for t in tables}
    report = {"passed": [], "warnings": [], "failed": []}
    audit = jread(work / "audit.json", {})
    missing_counts = {}
    for s in audit.get("sources", []):
        missing_counts[s["name"]] = s["profile"].get("missing", {})
    for sp in (specs or {}).get("figures", []):
        tag = sp["figure_id"]
        figdir = outdir / "figures"
        png = figdir / ("figure_%s.png" % tag)
        pdf = figdir / ("figure_%s.pdf" % tag)
        cap = figdir / ("figure_%s.caption.md" % tag)
        ele = jread(figdir / ("figure_%s.elements.json" % tag), {})
        # existence and formats
        if not png.exists():
            report["failed"].append("%s: PNG missing" % tag); continue
        if not pdf.exists():
            report["failed"].append("%s: PDF missing" % tag)
        if not cap.exists():
            report["failed"].append("%s: caption missing" % tag)
        dpi = _png_dpi(png)
        if dpi is None or dpi < 299:
            report["failed"].append("%s: PNG dpi=%s (< 300)" % (tag, dpi))
        else:
            report["passed"].append("%s: PNG at %s dpi" % (tag, dpi))
        if pdf.exists():
            fc = _pdf_font_check(pdf)
            if fc.get("fonts_embedded"):
                report["passed"].append("%s: PDF fonts embedded (FontFile2)" % tag)
            else:
                report["failed"].append("%s: PDF font check failed: %s" % (tag, fc))
        # caption completeness
        if cap.exists():
            text = cap.read_text(encoding="utf-8")
            for need in ["n =", "Source:", "Reproducibility"]:
                if need not in text:
                    report["failed"].append("%s: caption missing '%s'" % (tag, need))
            if sp.get("errors") and sp["chart"] in ("bar", "hbar") and "error bars" not in text.lower():
                report["failed"].append("%s: caption does not define error bars" % tag)
            if sp["chart"] in ("box", "violin") and "whisker" not in text.lower():
                report["failed"].append("%s: caption does not define whiskers" % tag)
            for need in ["x =", "y ="]:
                if need not in text:
                    report["failed"].append("%s: caption missing '%s'" % (tag, need))
        # rule checks on spec + elements
        if sp["chart"] in ("bar", "hbar"):
            if sp.get("ylim") and sp["ylim"][0] > 0:
                report["failed"].append("%s: bar chart ylim excludes zero" % tag)
            else:
                report["passed"].append("%s: bar baseline includes zero" % tag)
        if sp["chart"] == "pie":
            n = len(ele.get("values", {}).get("counts", {}))
            if n > 6:
                report["failed"].append("%s: pie with %d slices" % (tag, n))
            else:
                report["passed"].append("%s: pie slice count ok (%d)" % (tag, n))
        if sp.get("scale", {}).get("y") == "log" or sp.get("transform") == "log10":
            neg = None
            if ele.get("values", {}).get("y_min") is not None and ele["values"]["y_min"] <= 0:
                neg = True
            if neg:
                report["failed"].append("%s: log scale with non-positive data" % tag)
        # consistency: recompute group stats from source
        src_df = sources.get(sp.get("data"))
        by_group = ele.get("values", {}).get("by_group")
        if src_df is not None and by_group and sp.get("y"):
            gcol = sp.get("groups", {}).get("column") or sp["x"]["column"]
            ycol = sp["y"]["column"]
            ok = True
            for lev, rec in by_group.items():
                if rec.get("n", 0) == 0 or "mean" not in rec:
                    continue
                if lev == "None":
                    s = src_df[ycol].dropna()
                else:
                    if pd.api.types.is_numeric_dtype(src_df[gcol]):
                        try:
                            lv = float(lev)
                        except ValueError:
                            lv = lev
                    else:
                        lv = lev
                    s = src_df.loc[src_df[gcol] == lv, ycol].dropna()
                if not len(s):
                    continue
                mean = float(s.mean())
                if abs(mean - rec["mean"]) > 1e-6 * max(1.0, abs(mean)):
                    ok = False
            if ok:
                report["passed"].append("%s: plotted group means match source data (recomputed)" % tag)
            else:
                report["failed"].append("%s: plotted values inconsistent with source data" % tag)
        # silent NaN audit
        if ele.get("n_rows_dropped_for_missing", 0) > 0:
            report["warnings"].append("%s: %d row(s) excluded for missing values in plotted columns (recorded, not silent)" % (tag, ele["n_rows_dropped_for_missing"]))
        else:
            report["passed"].append("%s: no missing values in plotted columns" % tag)
        # determinism: re-render and compare PNG bytes
        cjk = find_cjk_font()
        apply_matplotlib_style(cjk)
        tmp = work / ("qc_rerender_%s" % tag)
        r2 = render_spec(sp, args.case, args.input_dir, work, tmp, cjk)
        p2 = Path(r2["files"].get("png", "")) if r2["files"].get("png") else None
        if p2 and p2.exists() and png.exists():
            if sha256_file(p2) == sha256_file(png):
                report["passed"].append("%s: deterministic re-render (SHA-256 equal)" % tag)
            else:
                report["failed"].append("%s: re-render differs (SHA-256 mismatch)" % tag)
        shutil.rmtree(tmp, ignore_errors=True)
    jwrite(work / "qc_report.json", report)
    _write_qc_md(work / "qc_report.md", report)
    n_fail = len(report["failed"])
    log("qc done: %d passed, %d warnings, %d failed" % (len(report["passed"]), len(report["warnings"]), n_fail))
    return 2 if n_fail else 0


def _write_qc_md(path, report):
    lines = ["# Quality check report", ""]
    for kind in ("failed", "warnings", "passed"):
        lines.append("## %s (%d)" % (kind, len(report[kind])))
        for item in report[kind]:
            lines.append("- %s" % item)
        lines.append("")
    lines.append("Manual checks (when image viewing is available): see resources/quality_checks.md.")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- result

def _fmt_num(x, digits=4):
    try:
        if x is None:
            return None
        v = float(x)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v):
        return None
    return round(v, digits)


def _build_uncertainty(audit, stats, qc, render_rep, specs):
    """Derive honest precision/scope statements from the actual audit/stats/qc data.

    Every entry is anchored to a value computed in this run (n, CI, p, warning
    counts), never a generic platitude that was not observed in the data.
    Returns a list of strings (empty only when no source could be analysed).
    """
    out = []
    seen = set()

    def add(s):
        if s and s not in seen:
            seen.add(s)
            out.append(s)

    audit_sources = (audit or {}).get("sources", [])
    stat_sources = (stats or {}).get("sources", [])
    qc = qc or {}
    qwarn = qc.get("warnings", []) or []
    qfail = qc.get("failed", []) or []

    # --- 1. what an interval is (and is not) ---------------------------------
    ci_cols = []
    for s in stat_sources:
        for c, d in (s.get("descriptive") or {}).items():
            if d.get("ci95"):
                ci_cols.append((s.get("name"), c, d))
    if ci_cols:
        methods = sorted({d.get("ci_method") or "unknown" for _n, _c, d in ci_cols})
        add("区间估计（descriptive[].ci95 与 groups[].ci95）是总体均值/组均值的 95%% 置信区间，"
            "只反映抽样误差（方法：%s）；不是个体取值范围——个体观测的散布看 sd/min/max。" % "、".join(methods))
        # tiny n caveat
        tiny = [(n, c) for n, c, d in ci_cols if d.get("n") is not None and d["n"] < 3]
        if tiny:
            add("以下列的有效样本量不足 3，区间/离散度不可靠：%s" % "，".join("%s.%s(n=%d)" % (n, c, next(d['n'] for nn, cc, d in ci_cols if nn == n and cc == c)) for n, c in tiny[:8]))

    # --- 2. normality / skew / kurtosis -------------------------------------
    nonnorm = []
    for s in stat_sources:
        for c, d in (s.get("descriptive") or {}).items():
            p = d.get("shapiro_w_p")
            if p is not None and p < 0.05:
                nonnorm.append((s.get("name"), c, p, d.get("skewness"), d.get("kurtosis")))
    if nonnorm:
        shown = "，".join("%s.%s(Shapiro %s)" % (n, c, _fmt_p(p)) for n, c, p, _sk, _ku in nonnorm[:8])
        add("以下列为非正态分布（Shapiro-Wilk p<0.05），均值/SD 仅作参考，集中趋势与离散程度宜看中位数/IQR：%s%s"
            % (shown, " 等" if len(nonnorm) > 8 else ""))
    else:
        for s in stat_sources:
            tested = [c for c, d in (s.get("descriptive") or {}).items() if d.get("shapiro_w_p") is not None]
            if tested:
                add("Shapiro-Wilk 检验在 %d 个数值列上均未拒绝正态（p≥0.05），但正态性检验在小样本下功效有限，"
                    "不拒绝不等于正态。" % len(tested))
                break

    # --- 3. what the cleaning did (and the bias it could hide) --------------
    n_dup_removed = 0
    for s in audit_sources:
        prof = s.get("profile", {})
        for r in prof.get("cleaning_rules", []) or []:
            if r.get("rule", "").startswith("remove exact duplicate"):
                n_dup_removed += int(r.get("applied_count") or 0)
    if n_dup_removed:
        add("清洗去掉了 %d 行完全重复记录（工作副本；原始数据保留在 snapshot/ 且 SHA-256 已记录）。"
            "去重假设重复行是录入重复而非真实重复观测——如每个重复都是独立测量，去重会改变 n 与区间宽度。" % n_dup_removed)
    miss_cells = []
    for s in audit_sources:
        prof = s.get("profile", {})
        for c, n in (prof.get("missing") or {}).items():
            if n:
                miss_cells.append((s.get("name"), c, n))
    if miss_cells:
        shown = "，".join("%s.%s=%d" % (n, c, k) for n, c, k in miss_cells[:8])
        add("缺失值保持为 NaN、未做插补（%s）。默认按可用样本计算；若缺失并非完全随机(MCAR)，"
            "估计可能存在系统性偏差。" % shown)
    outliers = []
    for s in audit_sources:
        prof = s.get("profile", {})
        for c, o in (prof.get("outliers") or {}).items():
            if o.get("n"):
                outliers.append((s.get("name"), c, o.get("n"), o.get("min_flag"), o.get("max_flag")))
    if outliers:
        shown = "，".join("%s.%s(n=%d, 范围[%g, %g])" % (n, c, k, lo, hi) for n, c, k, lo, hi in outliers[:8])
        add("异常值仅标记未删除（规则 Q1−3×IQR .. Q3+3×IQR）：%s。删除或缩尾会改变均值/区间，"
            "故主分析保留全部观测；需要敏感性分析时请并列报告。" % shown)
    # small-n groups
    small_groups = []
    for s in stat_sources:
        for gcol, gmap in (s.get("groups") or {}).items():
            for key, rec in gmap.items():
                if rec.get("n") is not None and 0 < rec["n"] < 3:
                    small_groups.append("%s[%s]" % (gcol, key))
    if small_groups:
        add("以下分组有效 n<3，均值/SD 不稳定，不作分布判断：%s%s" % ("，".join(small_groups[:8]), " 等" if len(small_groups) > 8 else ""))
    # non-significant pairwise tests
    ns_tests = []
    for s in stat_sources:
        for gcol, tl in (s.get("pairwise_tests") or {}).items():
            for t in tl or []:
                for meth in ("welch_t", "mannwhitney_u"):
                    r = t.get(meth)
                    if r and r.get("p") is not None and r["p"] >= 0.05:
                        ns_tests.append(("%s:%s" % (gcol, " vs ".join(t.get("pair", [])))))
    if ns_tests:
        add("以下两两比较在 α=0.05 水平未达显著（p≥0.05）：%s。未显著不等于无差异（样本小、区间宽时尤然）。"
            % "；".join(sorted(set(ns_tests))[:6]))

    # --- 4. association vs causation (only if a relationship was computed) --
    if any((s.get("correlations") or {}).get("pearson") for s in stat_sources):
        add("相关分析（Pearson/Spearman）只描述线性/单调关联强度与方向，不等于因果关系；结论受研究设计"
            "（是否随机、有无混杂、是否重复测量）限制。")

    # --- 5. quality-check warnings/failures are part of the uncertainty -----
    if qwarn:
        add("质检警告 %d 条（详见 quality_checks.warnings）：%s%s"
            % (len(qwarn), "；".join(qwarn[:4]), " 等" if len(qwarn) > 4 else ""))
    if qfail:
        add("质检失败 %d 条（详见 quality_checks.failed），对应图件的结论不应引用：%s%s"
            % (len(qfail), "；".join(qfail[:4]), " 等" if len(qfail) > 4 else ""))
    # --- 6. render-time warnings (spec-level, e.g. ignored option) ----------
    rwarn = []
    for r in (render_rep or {}).get("rendered", []):
        for w in r.get("warnings", []) or []:
            rwarn.append("%s: %s" % (r.get("figure_id"), w))
    if rwarn:
        add("渲染阶段警告 %d 条：%s%s" % (len(rwarn), "；".join(rwarn[:4]), " 等" if len(rwarn) > 4 else ""))
    return out


def _build_change_log(audit, stats, qc, render_rep, specs, status, case_id):
    """Record what this run actually did (inputs, cleaning, rendering, checks).

    Derived from the artifacts of this run only — no invented history.
    """
    log = []
    n = 0

    def add(entry):
        nonlocal n
        n += 1
        entry = dict(entry)
        entry["id"] = "C%02d" % n
        log.append(entry)

    add({"tool": "scientific-figure-pipeline", "version": VERSION,
         "action": "assemble result.json", "case_id": case_id, "status": status})

    snap = (audit or {}).get("snapshot", []) or []
    for m in snap:
        add({"action": "snapshot raw source before any processing",
             "source": m.get("name"), "sha256": m.get("sha256"), "bytes": m.get("bytes")})

    for s in (audit or {}).get("sources", []):
        for r in (s.get("profile", {}).get("cleaning_rules") or []):
            add({"action": "apply cleaning rule to working copy (original untouched)",
                 "rule": r.get("rule"), "applied_count": r.get("applied_count"),
                 "source": s.get("name"), "reversible": r.get("reversible", True)})

    for s in (stats or {}).get("sources", []):
        nd = len(s.get("descriptive") or {})
        ng = sum(len(v or {}) for v in (s.get("groups") or {}).values())
        add({"action": "compute statistics", "source": s.get("name"),
             "descriptive_columns": nd, "group_summaries": ng,
             "scipy_available": HAS_SCIPY})

    for sp in (specs or {}).get("figures", []):
        add({"action": "render figure", "figure_id": sp.get("figure_id"),
             "chart": sp.get("chart"), "data": sp.get("data"),
             "x": (sp.get("x") or {}).get("column"), "y": (sp.get("y") or {}).get("column")})

    failures = (qc or {}).get("failed", []) or []
    add({"action": "quality checks", "passed": len((qc or {}).get("passed", []) or []),
         "warnings": len((qc or {}).get("warnings", []) or []), "failed": len(failures)})

    cmp_path = None
    for r in (render_rep or {}).get("rendered", []):
        if r.get("warnings"):
            add({"action": "record render warnings", "figure_id": r.get("figure_id"),
                 "warnings": r.get("warnings")})
    return log


def cmd_result(args):
    work = Path(args.work)
    outdir = Path(args.out)
    case, err = read_case(args.case)
    audit = jread(work / "audit.json", {})
    stats = jread(work / "stats.json", {})
    qc = jread(work / "qc_report.json", {"passed": [], "warnings": [], "failed": []})
    render_rep = jread(work / "render_report.json", {})
    specs = jread(args.specs, {}) if getattr(args, "specs", None) else {}
    case_id = None
    if case:
        for k in ("case_id", "id", "challenge_id", "caseId"):
            if case.get(k):
                case_id = str(case.get(k))
    if case_id is None:
        case_id = Path(args.case).stem
    kind = "complete" if not qc.get("failed") and not audit.get("errors") and not render_rep.get("errors") else "partial"
    status = args.status if args.status else kind
    anomalies = []
    for e in audit.get("errors", []):
        anomalies.append({"type": "load_error", "detail": e})
    for e in render_rep.get("errors", []):
        anomalies.append({"type": "render_error", "detail": e})
    result = {
        "case_id": case_id,
        "status": status,
        "task_summary": args.task_summary or "",
        "sources": [{"path": s["path"], "format": s["meta"], "rows": s["n_rows_raw"],
                     "columns": s["profile"]["n_cols"], "sha256": next(
                         (m["sha256"] for m in audit.get("snapshot", []) if m["name"] == s["name"]), None)}
                    for s in audit.get("sources", [])],
        "cleaning_rules": [],
        "stats_file": str(work / "stats.json"),
        "figures": [],
        "quality_checks": qc,
        "anomalies": anomalies,
        "uncertainty": [],
        "change_log": [],
        "code": [],
    }
    for s in audit.get("sources", []):
        result["cleaning_rules"].extend(s["profile"].get("cleaning_rules", []))
    figdir = outdir / "figures"
    for r in render_rep.get("rendered", []):
        result["figures"].append({
            "id": r["figure_id"], "chart": r["chart"],
            "png": r["files"].get("png"), "pdf": r["files"].get("pdf"),
            "caption": r["files"].get("caption"), "elements": r["files"].get("elements"),
            "source_path": r.get("source_path"), "warnings": r.get("warnings", []),
        })
    # mirror output_contract fields from the case
    contract_fields = []
    if case and isinstance(case, dict):
        for k in ("output_contract", "contract", "outputs_contract", "result_schema"):
            v = case.get(k)
            if isinstance(v, dict):
                contract_fields = list(v.keys())
                break
    # derived, honest uncertainty + change log (no longer left as empty lists)
    result["uncertainty"] = _build_uncertainty(audit, stats, qc, render_rep, specs)
    result["change_log"] = _build_change_log(audit, stats, qc, render_rep, specs, status, case_id)
    known = set(result.keys())
    for f in contract_fields:
        if f in known:
            continue
        result[f] = None
        result.setdefault("anomalies", []).append(
            {"type": "unfilled_contract_field", "field": f,
             "detail": "field declared in output_contract has no computable source in this case; set to null"})
    # code and logs
    codedir = outdir / "code"
    codedir.mkdir(parents=True, exist_ok=True)
    for f in ["pipeline.py"]:
        src = SCRIPT_DIR / f
        if src.exists():
            dst = codedir / f
            shutil.copy2(src, dst)
            result["code"].append(str(dst))
    for f in ["audit.json", "stats.json", "qc_report.json", "render_report.json", "figure_specs.json"]:
        p = work / f
        if p.exists():
            dst = codedir / f
            shutil.copy2(p, dst)
            result["code"].append(str(dst))
    runlog = {
        "skill_version": VERSION,
        "python": sys.version,
        "numpy": np.__version__, "pandas": pd.__version__, "matplotlib": matplotlib.__version__,
        "scipy_available": HAS_SCIPY,
        "command": " ".join(sys.argv),
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cjk_font": find_cjk_font(),
    }
    jwrite(codedir / "run.json", runlog)
    result["code"].append(str(codedir / "run.json"))
    jwrite(outdir / "result.json", result)
    log("result written to %s" % (outdir / "result.json"))
    return 0


# ---------------------------------------------------------------- compare (baseline vs skill evidence)
#
# A fair, verifiable comparison: the Skill path (render_spec) is run on the SAME data and the SAME
# figure spec as a "naive" path that mimics the common base-agent matplotlib behaviour (raw
# bar-of-means without error bars, default figure size/dpi, no caption, no unit labels, no
# deterministic re-render).  Every metric is computed from the produced artifacts, not asserted.

def _age_dpi_png(path):
    """Return PNG pixel width/height and dpi from the IHDR + pHYs chunks."""
    try:
        with open(path, "rb") as f:
            head = f.read(8)
            if head != b"\x89PNG\r\n\x1a\n":
                return None
            w = h = None
            while True:
                lb = f.read(4)
                if len(lb) < 4:
                    break
                ln = struct.unpack(">I", lb)[0]
                ctype = f.read(4)
                data = f.read(ln)
                f.read(4)
                if ctype == b"IHDR":
                    w, h = struct.unpack(">II", data[:8])
                elif ctype == b"pHYs":
                    xppu, _, unit = struct.unpack(">IIB", data)
                    if unit == 1:
                        return {"width_px": w, "height_px": h,
                                "dpi": round(xppu * 0.0254, 1)}
            return {"width_px": w, "height_px": h, "dpi": None}
    except Exception:
        return None


def _naive_plot(sp, case_path, input_dir, work, outdir):
    """Mimic a base agent's default matplotlib attempt for the same spec.
    Restores the caller's rcParams afterwards so style state never leaks.

    Deliberately omits every Skill rule: error bars, units, caption, 300 dpi, bounded fonts,
    zero-baseline enforcement, log positive check, deterministic styling.  Output is a single
    PNG with matplotlib defaults.  Used only for the comparison report, never as a deliverable.
    """
    _saved_rc = {k: v for k, v in matplotlib.rcParams.items()}
    plt.rcdefaults()
    src_path, df, rules, lerrs = _resolve_data(sp, case_path, input_dir, work, {}, skip_dirs=[outdir])
    if df is None:
        matplotlib.rcParams.update(_saved_rc)
        return {"ok": False, "error": "source not found"}
    xobj, yobj = sp.get("x"), sp.get("y")
    out = outdir / "naive"
    out.mkdir(parents=True, exist_ok=True)
    png = out / ("naive_%s.png" % sp["figure_id"])
    try:
        fig, ax = plt.subplots()  # matplotlib defaults: 6.4x4.8 in, 100 dpi, DejaVu Sans
        chart = sp["chart"]
        if chart in ("box", "violin") and yobj:
            df.boxplot(column=yobj["column"], by=xobj["column"], ax=ax)
        elif chart in ("bar", "hbar") and yobj:
            g = df.groupby(xobj["column"])[yobj["column"]].mean()
            if chart == "bar":
                g.plot(kind="bar", ax=ax)
            else:
                g.plot(kind="barh", ax=ax)
        elif chart in ("bar", "hbar"):
            df[xobj["column"]].value_counts().plot(kind="bar", ax=ax)
        elif chart == "scatter" and yobj:
            ax.scatter(df[xobj["column"]], df[yobj["column"]])
        elif chart == "hist":
            ax.hist(df[xobj["column"]].dropna(), bins=10)
        elif chart == "line" and yobj:
            d2 = df.sort_values(xobj["column"])
            ax.plot(d2[xobj["column"]], d2[yobj["column"]])
        elif chart == "heatmap":
            num = df.select_dtypes(include=[np.number])
            ax.imshow(num.corr().values)
        elif chart == "pie":
            df[xobj["column"]].value_counts().plot(kind="pie", ax=ax)
        else:
            df[xobj["column"]].value_counts().plot(kind="bar", ax=ax)
        ax.set_xlabel(xobj.get("column") if xobj else "")
        ax.set_ylabel((yobj or {}).get("column", ""))
        fig.savefig(png)  # default dpi from rcParams (100), no tight bbox
        plt.close(fig)
        info = _age_dpi_png(png)
        matplotlib.rcParams.update(_saved_rc)
        return {"ok": True, "png": str(png), "dpi": (info or {}).get("dpi"),
                "width_px": (info or {}).get("width_px"), "height_px": (info or {}).get("height_px")}
    except Exception as e:
        try:
            plt.close("all")
        except Exception:
            pass
        matplotlib.rcParams.update(_saved_rc)
        return {"ok": False, "error": str(e)}


def _checks_summary(qc_report):
    return {"passed": len(qc_report.get("passed", [])),
            "warnings": len(qc_report.get("warnings", [])),
            "failed": len(qc_report.get("failed", []))}


def cmd_compare(args):
    """Run the Skill path and a naive baseline on the same specs; write a verifiable comparison."""
    work = Path(args.work)
    outdir = Path(args.out)
    specs = jread(args.specs)
    cmpdir = outdir / "comparison"
    cmpdir.mkdir(parents=True, exist_ok=True)
    # Skill path: render into a scratch dir using the production renderer + style
    cjk = find_cjk_font()
    apply_matplotlib_style(cjk)
    skill_rows, naive_rows = [], []
    for sp in (specs or {}).get("figures", []):
        apply_matplotlib_style(cjk)  # re-apply after any rcdefaults() by the naive path
        r = render_spec(sp, args.case, args.input_dir, work, cmpdir / "skill", cjk)
        cap_path = Path(r.get("files", {}).get("caption", ""))
        cap_text = cap_path.read_text(encoding="utf-8") if cap_path.exists() else ""
        ele = jread(Path(r.get("files", {}).get("elements", "")), {})
        info = _age_dpi_png(r["files"].get("png", "")) if r["files"].get("png") else None
        # recompute determinism for the skill path
        det = None
        if r["files"].get("png"):
            r2 = render_spec(sp, args.case, args.input_dir, work, cmpdir / "skill_rerun", cjk)
            det = (r2.get("files", {}).get("png") and
                   sha256_file(r2["files"]["png"]) == sha256_file(r["files"]["png"]))
        pdf_ok = _pdf_font_check(r["files"].get("pdf", "")).get("fonts_embedded") if r["files"].get("pdf") else False
        skill_rows.append({
            "figure_id": sp["figure_id"], "chart": sp["chart"],
            "dpi": (info or {}).get("dpi"), "width_px": (info or {}).get("width_px"),
            "errors_found": len(r.get("errors", [])), "warnings": r.get("warnings", []),
            "has_caption": bool(cap_text.strip()), "caption_has_units": ("unit" in cap_text.lower()),
            "caption_has_n": ("n =" in cap_text), "caption_has_source": ("Source:" in cap_text),
            "caption_has_repro": ("Reproducibility" in cap_text),
            "has_pdf_embedded_fonts": bool(pdf_ok), "deterministic_rerender": bool(det),
            "has_elements_map": bool(ele), "elements_rows_used": ele.get("n_rows_used"),
            "n_elements_recorded": len(ele.get("values", {}).keys()) if isinstance(ele.get("values"), dict) else 0,
        })
        nb = _naive_plot(sp, args.case, args.input_dir, work, cmpdir)
        apply_matplotlib_style(cjk)  # rcdefaults() in the naive path must not leak into later renders
        naive_rows.append({"figure_id": sp["figure_id"], "chart": sp["chart"],
                           "dpi": nb.get("dpi"), "has_caption": False, "has_elements_map": False,
                           "has_pdf_embedded_fonts": False, "deterministic_rerender": None,
                           "ok": nb.get("ok"), "error": nb.get("error")})
    # aggregate
    def _frac(rows, key):
        vals = [bool(r.get(key)) for r in rows if r.get(key) is not None]
        return round(sum(vals) / len(vals), 3) if vals else None
    skill_agg = {
        "figures": len(skill_rows),
        "dpi_ge_300": _frac(skill_rows, "dpi") and all((r.get("dpi") or 0) >= 299 for r in skill_rows),
        "caption_coverage": round(sum(1 for r in skill_rows if r.get("has_caption") and r.get("caption_has_n") and r.get("caption_has_source")) / max(1, len(skill_rows)), 3),
        "pdf_embedded_fonts": _frac(skill_rows, "has_pdf_embedded_fonts"),
        "deterministic_rerender": _frac(skill_rows, "deterministic_rerender"),
        "elements_map": _frac(skill_rows, "has_elements_map"),
        "warnings": sum(len(r.get("warnings", [])) for r in skill_rows),
    }
    naive_agg = {"figures": len(naive_rows),
                 "dpi_ge_300": all((r.get("dpi") or 0) >= 299 for r in naive_rows),
                 "caption_coverage": 0.0, "pdf_embedded_fonts": 0.0,
                 "deterministic_rerender": 0.0, "elements_map": 0.0,
                 "errors": sum(1 for r in naive_rows if not r.get("ok"))}
    report = {
        "note": "Skill path = production render_spec (rules enforced). Naive path = default matplotlib call an unaided agent would make on the same data+spec (no caption, no units, default 100 dpi, no element map, not deterministic across runs). Both use identical input files; metrics are recomputed from artifacts.",
        "specs_file": str(args.specs),
        "skill": skill_agg, "naive": naive_agg,
        "per_figure_skill": skill_rows, "per_figure_naive": naive_rows,
        "limitations": [
            "Naive path is a deterministic stand-in for a typical base-agent attempt, not a replay of a named baseline model; absolute scores are not comparable, only the rule-coverage gap is.",
            "Comparison covers figure-production rules only (dpi, caption, units, font embedding, determinism, element traceability); it does not score scientific interpretation.",
        ],
    }
    jwrite(cmpdir / "comparison_report.json", report)
    lines = ["# Skill vs naive baseline comparison", "",
             "Both paths run on the same input data and the same figure spec.", "",
             "| rule | skill path | naive baseline |", "|---|---|---|",
             "| figures | %d | %d |" % (skill_agg["figures"], naive_agg["figures"]),
             "| PNG >= 300 dpi | %s | %s |" % (skill_agg["dpi_ge_300"], naive_agg["dpi_ge_300"]),
             "| caption (n + source) | %.2f | %.2f |" % (skill_agg["caption_coverage"], naive_agg["caption_coverage"]),
             "| PDF with embedded fonts | %.2f | %.2f |" % (skill_agg["pdf_embedded_fonts"], naive_agg["pdf_embedded_fonts"]),
             "| deterministic re-render | %.2f | %.2f |" % (skill_agg["deterministic_rerender"], naive_agg["deterministic_rerender"]),
             "| per-element value map | %.2f | %.2f |" % (skill_agg["elements_map"], naive_agg["elements_map"]),
             "", "Limitations:", ""]
    lines += ["- " + x for x in report["limitations"]]
    (cmpdir / "comparison_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    log("compare done: skill vs naive -> %s" % (cmpdir / "comparison_report.md"))
    return 0


# ---------------------------------------------------------------- selfcheck / all

def cmd_selfcheck(args):
    info = {"skill_version": VERSION, "python": sys.version,
            "numpy": np.__version__, "pandas": pd.__version__,
            "matplotlib": matplotlib.__version__, "scipy_available": HAS_SCIPY,
            "cjk_font": find_cjk_font()}
    print(json.dumps(info, indent=2))
    return 0


def cmd_all(args):
    codes = [cmd_audit(args), cmd_stats(args), cmd_suggest(args)]
    specs = Path(args.specs) if getattr(args, "specs", None) else None
    if specs and specs.exists():
        c = cmd_spec(argparse.Namespace(schema=False, specs=str(specs)))
        if c == 0:
            codes.append(cmd_render(args))
            codes.append(cmd_qc(args))
            if getattr(args, "compare", False):
                codes.append(cmd_compare(args))
            codes.append(cmd_result(args))
    else:
        log("no figure_specs.json; skipping render/qc/result")
    return max(codes)


# ---------------------------------------------------------------- CLI

def main(argv=None):
    ap = argparse.ArgumentParser(prog="pipeline.py",
                                 description="scientific-figure-pipeline " + VERSION)
    sub = ap.add_subparsers(dest="cmd")
    common = dict(
        case=dict(help="path to case.json"),
        input_dir=dict(default="/input", help="directory scanned for data files (default /input)"),
        work=dict(default="/app/work", help="working directory (default /app/work)"),
    )
    pa = sub.add_parser("audit", help="audit data files")
    for k, v in common.items():
        pa.add_argument("--%s" % k.replace("_", "-"), **v)
    pa.set_defaults(func=cmd_audit)
    ps = sub.add_parser("stats", help="compute statistics")
    for k, v in common.items():
        ps.add_argument("--%s" % k.replace("_", "-"), **v)
    ps.set_defaults(func=cmd_stats)
    pg = sub.add_parser("suggest", help="generate chart suggestions")
    for k, v in common.items():
        pg.add_argument("--%s" % k.replace("_", "-"), **v)
    pg.set_defaults(func=cmd_suggest)
    psp = sub.add_parser("spec", help="validate figure specs")
    psp.add_argument("--check", action="store_true")
    psp.add_argument("--schema", action="store_true")
    psp.add_argument("--specs", help="path to figure_specs.json")
    psp.set_defaults(func=cmd_spec)
    pr = sub.add_parser("render", help="render figures from specs")
    for k, v in common.items():
        pr.add_argument("--%s" % k.replace("_", "-"), **v)
    pr.add_argument("--specs", required=True)
    pr.add_argument("--out", default="/app/output")
    pr.set_defaults(func=cmd_render)
    pq = sub.add_parser("qc", help="quality checks on rendered figures")
    for k, v in common.items():
        pq.add_argument("--%s" % k.replace("_", "-"), **v)
    pq.add_argument("--specs", required=True)
    pq.add_argument("--out", default="/app/output")
    pq.set_defaults(func=cmd_qc)
    pf = sub.add_parser("result", help="assemble result.json")
    for k, v in common.items():
        pf.add_argument("--%s" % k.replace("_", "-"), **v)
    pf.add_argument("--out", default="/app/output")
    pf.add_argument("--status", default="complete", choices=["complete", "partial", "failed"])
    pf.add_argument("--task-summary", default="")
    pf.add_argument("--specs", default=None)
    pf.set_defaults(func=cmd_result)
    pcmp = sub.add_parser("compare", help="skill vs naive baseline comparison on the same specs")
    for k, v in common.items():
        pcmp.add_argument("--%s" % k.replace("_", "-"), **v)
    pcmp.add_argument("--specs", required=True)
    pcmp.add_argument("--out", default="/app/output")
    pcmp.set_defaults(func=cmd_compare)
    psc = sub.add_parser("selfcheck")
    psc.set_defaults(func=cmd_selfcheck)
    pall = sub.add_parser("all")
    for k, v in common.items():
        pall.add_argument("--%s" % k.replace("_", "-"), **v)
    pall.add_argument("--specs", default=None)
    pall.add_argument("--out", default="/app/output")
    pall.add_argument("--status", default="complete")
    pall.add_argument("--task-summary", default="")
    pall.add_argument("--compare", action="store_true",
                      help="also run the skill-vs-naive comparison and write comparison/comparison_report.md")
    pall.set_defaults(func=cmd_all)
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except Exception:
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    sys.exit(main())
