# -*- coding: utf-8 -*-
"""
common.py — shared, deterministic utilities for the statistical pipeline.
Dependencies: numpy, scipy, matplotlib (scientific-python). No pandas required.
All statistical computations are deterministic; the only randomness is seeded
bootstrap (seed from plan.json "seed" or default 20251214).
"""
import csv
import io
import json
import math
import os
import re
import sqlite3
import sys

import numpy as np

try:
    from scipy import stats
    import scipy
    _HAS_SCIPY = True
except Exception:
    _HAS_SCIPY = False

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _HAS_MPL = True
except Exception:
    _HAS_MPL = False

DEFAULT_SEED = 20251214

MISSING_TOKENS = {
    "", "na", "n/a", "nan", "null", "none", "nil", "missing", "-", "--",
    "?", ".", "..", "n.a.", "na.", "void", "无", "缺失",
}

SENTINEL_SUSPECTS = {-999, -9999, -99999, 999, 9999, 99999, -1, 0}

UNIT_RE = re.compile(r"[\(\[]\s*([^\)\]]{1,40})\s*[\)\]]")
VALUE_UNIT_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*([^\d\s][^\s]{0,15})?$")
DATE_RE = re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?$")

# ---------------------------------------------------------------------------
# I/O and parsing
# ---------------------------------------------------------------------------

def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def decode_bytes(raw):
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def sniff_delimiter(text):
    sample = text[:4096]
    counts = {",": sample.count(","), "\t": sample.count("\t"), ";": sample.count(";")}
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else ","


def is_missing(v):
    if v is None:
        return True
    s = str(v).strip().lower()
    return s in MISSING_TOKENS


def try_float(v):
    """Parse a cell to float, tolerating thousands separators ('1,234'),
    surrounding spaces, and full-width digits. Returns None if not numeric."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        try:
            f = float(v)
            return f if math.isfinite(f) else None
        except Exception:
            return None
    s = str(v).strip()
    if s == "":
        return None
    # normalise unicode minus / full-width digits
    s = s.replace("\u2212", "-").replace("，", ",").translate(
        {0xFF10 + i: 0x30 + i for i in range(10)})
    try:
        return float(s)
    except (TypeError, ValueError):
        pass
    # thousands separators: 1,234 or 1,234.5 (only if a valid grouping pattern)
    if "," in s:
        cand = s.replace(",", "")
        if re.fullmatch(r"[+-]?\d+(\.\d+)?", cand):
            try:
                return float(cand)
            except ValueError:
                return None
    return None


def is_number(v):
    f = try_float(v)
    return f is not None and math.isfinite(f)


def canonical_labels(values):
    """Return {raw_value: canonical_value} collapsing labels that differ only by
    case and surrounding whitespace. Never merges distinct strings. None if no
    collapsing is needed."""
    from collections import defaultdict, Counter
    groups = defaultdict(Counter)
    for v in values:
        if not isinstance(v, str):
            continue
        key = v.strip().lower()
        if key == "":
            continue
        groups[key][v.strip()] += 1
    mapping = {}
    changed = False
    for key, counts in groups.items():
        canon = counts.most_common(1)[0][0]
        for raw in counts:
            if raw != canon:
                changed = True
            mapping[raw] = canon
    return mapping if changed else None


def looks_date(v):
    return bool(DATE_RE.match(str(v).strip()))


def parse_value_unit(v):
    """Return (numeric, unit) if the cell is '12.5 mg'-style, else None."""
    m = VALUE_UNIT_RE.match(str(v).strip())
    if m and m.group(2):
        try:
            return float(m.group(1)), m.group(2)
        except ValueError:
            return None
    return None


def infer_column(col_values, n_rows):
    """Classify a column of raw strings into a dtype profile."""
    vals = [v for v in col_values if not is_missing(v)]
    n = len(vals)
    if n == 0:
        return {"dtype": "empty", "n_nonmissing": 0}
    num_ok = sum(1 for v in vals if is_number(v))
    date_ok = sum(1 for v in vals if looks_date(v))
    vu = [parse_value_unit(v) for v in vals]
    vu_ok = sum(1 for x in vu if x is not None)
    uniq = {}
    for v in vals:
        uniq[str(v).strip()] = uniq.get(str(v).strip(), 0) + 1
    n_uniq = len(uniq)
    if num_ok == n:
        floats = np.array([try_float(v) if try_float(v) is not None else np.nan
                           for v in vals], dtype=float)
        floats = floats[np.isfinite(floats)]
        is_int = bool(len(floats) > 0 and np.all(np.abs(floats - np.round(floats)) < 1e-9))
        if is_int and n_uniq <= 10:
            # integer codes with few distinct values: nominal/ordinal, not metric
            return {"dtype": "categorical", "n_nonmissing": n, "n_unique": n_uniq,
                    "levels": sorted(uniq, key=lambda k: -uniq[k])[:30],
                    "counts": {k: uniq[k] for k in sorted(uniq, key=lambda k: -uniq[k])[:30]},
                    "note": "integer-valued, <=10 distinct values"}
        return {"dtype": "numeric", "integer": is_int,
                "n_nonmissing": n, "n_unique": n_uniq}
    # Coerce columns that are numeric except for a minority of unparseable cells
    # (e.g. '12.5 mg' units among bare numbers, or stray text): treat as numeric,
    # the unparseable cells become missing. This keeps a single dirty cell from
    # demoting a whole measurement column to text and silencing its analysis.
    if n >= 3 and num_ok / n >= 0.8:
        return {"dtype": "numeric", "integer": False,
                "n_nonmissing": n, "n_unique": n_uniq,
                "coerced_numeric": True,
                "unparseable_cells": n - num_ok}
    if vu_ok >= max(0.5 * n, 1) and vu_ok / max(n, 1) >= 0.5:
        units = {}
        for x in vu:
            if x is not None:
                units[x[1]] = units.get(x[1], 0) + 1
        return {"dtype": "numeric_with_unit", "unit": max(units, key=units.get),
                "n_nonmissing": n, "n_unique": n_uniq}
    if date_ok >= 0.8 * n:
        return {"dtype": "date", "n_nonmissing": n, "n_unique": n_uniq}
    if n_uniq <= max(2, min(30, n_rows * 0.5)):
        return {"dtype": "categorical", "n_nonmissing": n, "n_unique": n_uniq,
                "levels": sorted(uniq, key=lambda k: -uniq[k])[:30],
                "counts": {k: uniq[k] for k in sorted(uniq, key=lambda k: -uniq[k])[:30]}}
    return {"dtype": "text", "n_nonmissing": n, "n_unique": n_uniq}


def _looks_like_header(rows, n_cols):
    """Robust header detection: the first row is a header if it is all
    non-numeric labels AND at least one later row (within the first few) has a
    numeric cell in the same column. Scanning several rows avoids mistaking a
    header for data when row 2 happens to be all text (e.g. 'ctrl,NA')."""
    if not rows:
        return False
    first = rows[0]
    if any(is_number(c) for c in first):
        return False
    if len(first) != n_cols:
        return False
    later = rows[1:6]
    for c in range(n_cols):
        col_vals = [r[c] for r in later if c < len(r)]
        if any(is_number(v) for v in col_vals):
            return True
    return False


def parse_tabular(path):
    """Return dict with columns (list of lists of raw strings) and header."""
    raw = read_bytes(path)
    text = decode_bytes(raw)
    delim = sniff_delimiter(text)
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    rows = [r for r in rows if any(str(c).strip() != "" for c in r)]
    if not rows:
        return {"error": "no rows", "path": path}
    n_cols = max(len(r) for r in rows)
    rows = [r + [""] * (n_cols - len(r)) for r in rows]
    header = _looks_like_header(rows, n_cols)
    if header:
        names = [str(c).strip() or ("V%d" % (i + 1)) for i, c in enumerate(rows[0])]
        body = rows[1:]
    else:
        names = ["V%d" % (i + 1) for i in range(n_cols)]
        body = rows
    n_rows = len(body)
    columns = {names[i]: [r[i] for r in body] for i in range(n_cols)}
    return {"path": path, "delimiter": delim, "header": header,
            "n_rows": n_rows, "n_cols": n_cols, "columns": columns}


def parse_excel(path):
    data = None
    try:
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb.active
        rows = [[("" if c.value is None else str(c.value)) for c in row] for row in ws.iter_rows()]
        data = rows
    except Exception as e:
        try:
            import xlrd
            wb = xlrd.open_workbook(path)
            ws = wb.sheet_by_index(0)
            rows = [[str(ws.cell_value(r, c)) for c in range(ws.ncols)]
                    for r in range(ws.nrows)]
            data = rows
        except Exception as e2:
            return {"error": "excel parse failed: %s | %s" % (e, e2), "path": path}
    rows = [r for r in data if any(str(c).strip() != "" for c in r)]
    if not rows:
        return {"error": "no rows", "path": path}
    n_cols = max(len(r) for r in rows)
    rows = [r + [""] * (n_cols - len(r)) for r in rows]
    header = _looks_like_header(rows, n_cols)
    if header:
        names = [str(c).strip() or ("V%d" % (i + 1)) for i, c in enumerate(rows[0])]
        body = rows[1:]
    else:
        names = ["V%d" % (i + 1) for i in range(n_cols)]
        body = rows
    return {"path": path, "delimiter": None, "header": header,
            "n_rows": len(body), "n_cols": n_cols,
            "columns": {names[i]: [r[i] for r in body] for i in range(n_cols)}}


def find_data_files(root):
    exts = {".csv", ".tsv", ".txt", ".xlsx", ".xls", ".db", ".sqlite", ".sqlite3"}
    out = []
    for base, _dirs, files in os.walk(root):
        for f in sorted(files):
            ext = os.path.splitext(f)[1].lower()
            if ext in exts:
                out.append(os.path.join(base, f))
    return out


# ---------------------------------------------------------------------------
# Numeric helpers
# ---------------------------------------------------------------------------

def numeric_array(col_values, sentinels=None, unit_mode=False):
    """Convert raw strings to float array; missing -> np.nan.
    Returns (arr, unit) where unit is detected value-unit or None.
    ``sentinels`` may be a list of numeric codes (e.g. -999); any cell equal to
    one of them is treated as missing (np.nan)."""
    sentinels = sentinels or []
    # Normalise sentinel codes to floats once for numeric comparison.
    sent_float = set()
    for sv in sentinels:
        f = try_float(sv)
        if f is not None:
            sent_float.add(f)
    out = []
    unit = None
    for v in col_values:
        s = str(v).strip()
        if is_missing(v) or s in sentinels:
            out.append(np.nan)
            continue
        pvu = parse_value_unit(v)
        if pvu is not None:
            out.append(pvu[0])
            unit = unit or pvu[1]
            continue
        f = try_float(v)
        if f is None:
            out.append(np.nan)
        elif f in sent_float:
            out.append(np.nan)
        else:
            out.append(f)
    return np.asarray(out, dtype=float), unit


def slug(s, maxlen=60):
    """Filesystem-safe token from a column name / label.

    Replaces any character that is not [A-Za-z0-9._-] (including '/', '\\',
    ':', spaces, unicode punctuation) with '_', collapses repeats, and trims.
    Prevents column names like 'od280/od315_of_diluted_wines' from turning a
    figure path into a bogus sub-directory."""
    if s is None:
        return "NA"
    out = re.sub(r"[^0-9A-Za-z._-]+", "_", str(s)).strip("._-")
    out = re.sub(r"_+", "_", out)
    return (out or "col")[:maxlen]


def fmt_num(x, sig=4):
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return "NA"
    if isinstance(x, int):
        return str(x)
    ax = abs(x)
    if ax == 0:
        return "0"
    if ax >= 1e6 or ax < 1e-4:
        return "%.*g" % (sig, x)
    digits = max(2, sig - int(math.floor(math.log10(ax))) - 1)
    return ("%%.%df" % digits) % x


def fmt_p(p):
    if p is None or (isinstance(p, float) and (math.isnan(p) or math.isinf(p))):
        return "NA"
    if p < 0.001:
        return "p<0.001"
    if p < 0.01:
        return "p=%.3f" % p
    if p < 1:
        return "p=%.3f" % p
    return "p=%.2f" % p


def sem(sd, n):
    return sd / math.sqrt(max(n, 1))


def mean_ci(arr):
    arr = arr[~np.isnan(arr)]
    n = len(arr)
    if n < 2:
        return None
    m = float(np.mean(arr))
    s = float(np.std(arr, ddof=1))
    t = stats.t.ppf(0.975, n - 1) if _HAS_SCIPY else 1.96
    h = t * sem(s, n)
    return {"n": n, "mean": m, "sd": s, "sem": sem(s, n),
            "ci95_low": m - h, "ci95_high": m + h}


def robust_mad(arr):
    arr = arr[~np.isnan(arr)]
    if len(arr) == 0:
        return np.nan
    med = np.median(arr)
    mad = np.median(np.abs(arr - med))
    return med, mad


def outlier_flags(arr):
    arr_clean = arr[~np.isnan(arr)]
    n = len(arr_clean)
    if n < 4:
        return {"mad_outliers": [], "iqr_outliers": [], "n": n}
    med, mad = robust_mad(arr_clean)
    mad_out, iqr_out = [], []
    if mad > 0:
        z = 0.6745 * (arr - med) / mad
        mad_out = [int(i) + 1 for i in np.where(np.abs(z) > 3.5)[0]]
    q1, q3 = np.percentile(arr_clean, [25, 75])
    iqr = q3 - q1
    if iqr > 0:
        lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        iqr_out = [int(i) + 1 for i in np.where((arr < lo) | (arr > hi))[0]]
    return {"mad_outliers": mad_out, "iqr_outliers": iqr_out, "n": n,
            "mad_threshold": 3.5, "robust_median": float(med), "mad": float(mad),
            "iqr_fences": [float(q1 - 1.5 * iqr) if iqr > 0 else None,
                           float(q3 + 1.5 * iqr) if iqr > 0 else None]}


def shapiro_p(arr):
    arr = arr[~np.isnan(arr)]
    if not _HAS_SCIPY or len(arr) < 3 or len(arr) > 5000:
        return None
    try:
        return float(stats.shapiro(arr).pvalue)
    except Exception:
        return None


def fishers_z_ci(r, n):
    z = math.atanh(r)
    se = 1.0 / math.sqrt(max(n - 3, 1))
    return math.tanh(z - 1.96 * se), math.tanh(z + 1.96 * se)


def hedges_g(a, b):
    """Unbiased standardized mean difference (Hedges' g) with 95% CI."""
    a = np.asarray(a, dtype=float); a = a[~np.isnan(a)]
    b = np.asarray(b, dtype=float); b = b[~np.isnan(b)]
    n1, n2 = len(a), len(b)
    if n1 < 2 or n2 < 2:
        return None
    m1, m2 = np.mean(a), np.mean(b)
    s1, s2 = np.std(a, ddof=1), np.std(b, ddof=1)
    sp = math.sqrt(((n1 - 1) * s1 * s1 + (n2 - 1) * s2 * s2) / (n1 + n2 - 2))
    if sp == 0:
        return None
    d = (m1 - m2) / sp
    J = 1.0 - 3.0 / (4.0 * (n1 + n2 - 2) - 1)
    g = d * J
    se = math.sqrt((n1 + n2) / (n1 * n2) + g * g / (2.0 * (n1 + n2)))
    return {"g": float(g), "d": float(d), "n1": n1, "n2": n2,
            "ci95_low": g - 1.96 * se, "ci95_high": g + 1.96 * se,
            "se": se}


def welch_t(a, b):
    a = np.asarray(a, dtype=float); a = a[~np.isnan(a)]
    b = np.asarray(b, dtype=float); b = b[~np.isnan(b)]
    n1, n2 = len(a), len(b)
    if n1 < 2 or n2 < 2:
        return None
    m1, m2 = np.mean(a), np.mean(b)
    s1, s2 = np.std(a, ddof=1), np.std(b, ddof=1)
    v1, v2 = s1 * s1 / n1, s2 * s2 / n2
    se = math.sqrt(v1 + v2)
    if se == 0:
        return None
    t = (m1 - m2) / se
    df = (v1 + v2) ** 2 / (v1 * v1 / (n1 - 1) + v2 * v2 / (n2 - 1))
    p = float(stats.t.sf(abs(t), df) * 2) if _HAS_SCIPY else None
    tc = stats.t.ppf(0.975, df) if _HAS_SCIPY else 1.96
    return {"t": float(t), "df": float(df), "p": p,
            "mean_diff": float(m1 - m2), "se_diff": float(se),
            "ci95_diff": [float(m1 - m2 - tc * se), float(m1 - m2 + tc * se)],
            "n1": n1, "n2": n2, "mean1": float(m1), "mean2": float(m2),
            "sd1": float(s1), "sd2": float(s2)}


def rank_biserial(a, b, u1):
    n1, n2 = len(a), len(b)
    denom = n1 * n2
    if denom == 0:
        return None
    return float(1.0 - 2.0 * min(u1, denom - u1) / denom)


def holm(pvals):
    """Holm-Bonferroni adjusted p-values."""
    ps = np.asarray(pvals, dtype=float)
    order = np.argsort(ps)
    m = len(ps)
    adj = np.ones(m)
    for rank, idx in enumerate(order):
        adj[idx] = min(1.0, ps[idx] * (m - rank))
    for i in range(1, m):
        idx = order[i]
        adj[idx] = max(adj[idx], adj[order[i - 1]])
    return adj.tolist()


def anova_eta_sq(groups):
    groups = [np.asarray(g, dtype=float)[~np.isnan(np.asarray(g, dtype=float))]
              for g in groups]
    allv = np.concatenate(groups)
    gm = np.mean(allv)
    ss_b = sum(len(g) * (np.mean(g) - gm) ** 2 for g in groups)
    ss_w = sum(float(np.sum((g - np.mean(g)) ** 2)) for g in groups)
    if ss_b + ss_w == 0:
        return None
    return float(ss_b / (ss_b + ss_w))


def welch_anova(groups):
    k = len(groups)
    means = [float(np.mean(g)) for g in groups]
    s2 = [float(np.var(g, ddof=1)) for g in groups]
    n = [len(g) for g in groups]
    w = [n[i] / s2[i] for i in range(k)]
    W = sum(w)
    ybar = sum(w[i] * means[i] for i in range(k)) / W
    F = sum(w[i] * (means[i] - ybar) ** 2 for i in range(k)) / (k - 1)
    lam = sum((1 - w[i] / W) ** 2 / (n[i] - 1) for i in range(k))
    F /= (1 + 2 * (k - 2) / (k * k - 1) * lam)
    df1 = k - 1
    df2 = (k * k - 1) / (3 * lam) if lam > 0 else float("inf")
    p = float(stats.f.sf(F, df1, df2))
    return {"F": float(F), "df1": df1, "df2": float(df2), "p": p, "method": "Welch ANOVA"}


def games_howell(groups):
    k = len(groups)
    pairs = []
    for i in range(k):
        for j in range(i + 1, k):
            gi, gj = groups[i], groups[j]
            ni, nj = len(gi), len(gj)
            mi, mj = float(np.mean(gi)), float(np.mean(gj))
            si2, sj2 = float(np.var(gi, ddof=1)), float(np.var(gj, ddof=1))
            se = math.sqrt(si2 / ni + sj2 / nj)
            if se == 0:
                pairs.append({"i": i, "j": j, "diff": mi - mj, "p": None, "t": None})
                continue
            t = (mi - mj) / se
            df = (si2 / ni + sj2 / nj) ** 2 / ((si2 / ni) ** 2 / (ni - 1) +
                                               (sj2 / nj) ** 2 / (nj - 1))
            p = float(stats.t.sf(abs(t), df) * 2)
            pairs.append({"i": i, "j": j, "diff": mi - mj, "t": float(t),
                          "df": float(df), "p": p})
    pvals = [q["p"] if q["p"] is not None else 1.0 for q in pairs]
    adj = holm(pvals)
    for q, a in zip(pairs, adj):
        q["p_holm"] = a
    return pairs


def dunn_test(groups):
    k = len(groups)
    allv = np.concatenate(groups)
    ranks = stats.rankdata(allv)
    N = len(allv)
    start = 0
    rmeans = []
    for g in groups:
        n = len(g)
        rmeans.append(float(np.mean(ranks[start:start + n])))
        start += n
    pairs = []
    for i in range(k):
        for j in range(i + 1, k):
            ni, nj = len(groups[i]), len(groups[j])
            se = math.sqrt((N * (N + 1) / 12.0) * (1.0 / ni + 1.0 / nj))
            z = (rmeans[i] - rmeans[j]) / se
            p = float(2 * (1 - stats.norm.cdf(abs(z))))
            pairs.append({"i": i, "j": j, "z": float(z), "p": p,
                          "mean_rank_i": rmeans[i], "mean_rank_j": rmeans[j]})
    pvals = [q["p"] for q in pairs]
    adj = holm(pvals)
    for q, a in zip(pairs, adj):
        q["p_holm"] = a
    return pairs


def ols(X, y):
    """OLS with intercept; X is (n,p) float array, y is (n,) float array."""
    n, p = X.shape
    Xd = np.column_stack([np.ones(n), X])
    try:
        beta, *_ = np.linalg.lstsq(Xd, y, rcond=None)
    except np.linalg.LinAlgError:
        return {"error": "singular design matrix"}
    yhat = Xd @ beta
    resid = y - yhat
    ss_res = float(np.sum(resid ** 2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else float("nan")
    dof = n - p - 1
    sigma2 = ss_res / dof if dof > 0 else float("nan")
    try:
        cov = sigma2 * np.linalg.inv(Xd.T @ Xd)
    except np.linalg.LinAlgError:
        cov = np.full((p + 1, p + 1), np.nan)
    se = np.sqrt(np.diag(cov))
    tvals = beta / se
    pvals = 2 * stats.t.sf(np.abs(tvals), dof)
    adj_r2 = 1 - (1 - r2) * (n - 1) / dof if dof > 0 else float("nan")
    f_stat = (r2 / p) / ((1 - r2) / dof) if (dof > 0 and r2 < 1) else float("nan")
    f_p = float(stats.f.sf(f_stat, p, dof)) if math.isfinite(f_stat) else None
    resid_norm_p = shapiro_p(resid)
    # Breusch-Pagan style heteroscedasticity check: regress squared residuals on X
    e2 = resid ** 2
    if np.any(e2 > 0):
        try:
            bp_res, *_ = np.linalg.lstsq(Xd, e2, rcond=None)
            e2hat = Xd @ bp_res
            sst = float(np.sum((e2 - np.mean(e2)) ** 2))
            sse = float(np.sum((e2 - e2hat) ** 2))
            bp_r2 = 1 - sse / sst if sst > 0 else 0.0
            bp_stat = n * bp_r2
            bp_p = float(stats.chi2.sf(bp_stat, p))
        except Exception:
            bp_stat, bp_p = None, None
    else:
        bp_stat, bp_p = None, None
    return {"n": n, "p": p, "r2": r2, "adj_r2": adj_r2, "f": float(f_stat) if math.isfinite(f_stat) else None,
            "f_p": f_p, "dof": dof, "beta": beta.tolist(), "se": se.tolist(),
            "t": tvals.tolist(), "p": [float(x) for x in pvals],
            "resid_norm_p": resid_norm_p, "bp_stat": bp_stat, "bp_p": bp_p,
            "residuals": resid.tolist(), "fitted": yhat.tolist()}


def cramers_v(chi2, n, r, c):
    denom = n * min(r - 1, c - 1)
    return math.sqrt(max(chi2, 0) / denom) if denom > 0 else None


# ---------------------------------------------------------------------------
# Figures
# ---------------------------------------------------------------------------

def save_fig(fig, path):
    fig.savefig(path, dpi=300, bbox_inches="tight")
    plt.close(fig)


def fig_box_compare(groups, labels, title, path):
    fig, ax = plt.subplots(figsize=(max(4, 1.6 * len(groups)), 3.6))
    data = [np.asarray(g, dtype=float)[~np.isnan(np.asarray(g, dtype=float))]
            for g in groups]
    bp = ax.boxplot(data, patch_artist=True, showfliers=True)
    ax.set_xticklabels([str(x) for x in labels])
    colors = plt.cm.Set2(np.linspace(0, 1, max(len(groups), 1)))
    for patch, c in zip(bp["boxes"], colors):
        patch.set_facecolor(c)
    ax.set_title(title)
    save_fig(fig, path)


def fig_hist(arr, title, xlabel, path):
    arr = np.asarray(arr, dtype=float); arr = arr[~np.isnan(arr)]
    fig, ax = plt.subplots(figsize=(5.5, 3.4))
    ax.hist(arr, bins="auto", density=True, alpha=0.65, color="#4C72B0")
    if _HAS_SCIPY and len(arr) >= 10 and np.std(arr) > 0:
        try:
            from scipy.stats import gaussian_kde
            xs = np.linspace(arr.min(), arr.max(), 300)
            ax.plot(xs, gaussian_kde(arr)(xs), color="#C44E52", lw=1.5)
        except Exception:
            pass
    ax.set_title(title); ax.set_xlabel(xlabel); ax.set_ylabel("Density")
    save_fig(fig, path)


def fig_scatter(x, y, title, xlabel, ylabel, path, fit=False):
    x = np.asarray(x, dtype=float); y = np.asarray(y, dtype=float)
    m = ~(np.isnan(x) | np.isnan(y))
    fig, ax = plt.subplots(figsize=(5.5, 3.8))
    ax.scatter(x[m], y[m], s=14, alpha=0.6, color="#4C72B0")
    if fit and np.sum(m) >= 3:
        b, a = np.polyfit(x[m], y[m], 1)
        xs = np.linspace(x[m].min(), x[m].max(), 50)
        ax.plot(xs, a + b * xs, color="#C44E52", lw=1.5)
    ax.set_title(title); ax.set_xlabel(xlabel); ax.set_ylabel(ylabel)
    save_fig(fig, path)


def fig_residuals(fitted, resid, path):
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.4))
    axes[0].scatter(fitted, resid, s=14, alpha=0.6, color="#4C72B0")
    axes[0].axhline(0, color="gray", lw=0.8)
    axes[0].set_title("Residuals vs Fitted")
    axes[0].set_xlabel("Fitted"); axes[0].set_ylabel("Residual")
    axes[1].hist(resid, bins="auto", density=True, alpha=0.65, color="#55A868")
    axes[1].set_title("Residual Distribution")
    axes[1].set_xlabel("Residual")
    save_fig(fig, path)


def fig_paired(a, b, labels, title, path):
    a = np.asarray(a, dtype=float); b = np.asarray(b, dtype=float)
    m = ~(np.isnan(a) | np.isnan(b))
    fig, ax = plt.subplots(figsize=(4.6, 3.6))
    for i, (x0, x1) in enumerate(zip(a[m], b[m])):
        ax.plot([0, 1], [x0, x1], color="#888888", lw=0.7, alpha=0.6)
    ax.scatter(np.zeros(m.sum()), a[m], s=16, color="#4C72B0", label=labels[0])
    ax.scatter(np.ones(m.sum()), b[m], s=16, color="#C44E52", label=labels[1])
    ax.set_xticks([0, 1]); ax.set_xticklabels(labels)
    ax.set_title(title)
    save_fig(fig, path)


def fig_bar(cats, counts, title, xlabel, path):
    fig, ax = plt.subplots(figsize=(max(4, 0.9 * len(cats)), 3.4))
    ax.bar(cats, counts, color="#55A868")
    ax.set_title(title); ax.set_xlabel(xlabel); ax.set_ylabel("Count")
    save_fig(fig, path)


# ---------------------------------------------------------------------------
# Interpretation sentences
# ---------------------------------------------------------------------------

def effect_band(kind, value):
    """Return ('small'|'medium'|'large', zh label)."""
    if value is None:
        return None, "无法判断"
    av = abs(value)
    if kind in ("d", "g", "dz", "delta"):
        if av < 0.2: return "small", "小"
        if av < 0.5: return "medium", "中"
        return "large", "大"
    if kind == "eta":
        if av < 0.01: return "small", "小"
        if av < 0.06: return "medium", "中"
        if av < 0.14: return "large", "大"
        return "very_large", "很大"
    if kind in ("r", "rho", "rb"):
        if av < 0.1: return "small", "小"
        if av < 0.3: return "medium", "中"
        return "large", "大"
    if kind == "v":
        if av < 0.1: return "small", "小"
        if av < 0.3: return "medium", "中"
        return "large", "大"
    return None, "—"


def sig_wording(p, effect_kind, effect_val):
    if p is None:
        return ("(p 无法计算，不做显著性结论)", "(p not computable)")
    if p < 0.05:
        band, zh = effect_band(effect_kind, effect_val)
        if band in ("medium", "large", "very_large"):
            return ("统计显著（%s）且效应量为%s效应，证据支持存在该差异/关联；是否具有实际意义需结合领域阈值判断。"
                    % (fmt_p(p), zh),
                    "Statistically significant (%s) with a %s effect; evidence supports the difference/association; practical importance depends on domain thresholds." % (fmt_p(p), band))
        return ("统计显著（%s），但效应量小（%s）；建议结合领域判断实际意义，并报告置信区间。"
                % (fmt_p(p), zh),
                "Statistically significant (%s) but a small effect (%s); interpret practical importance with domain context and report the CI." % (fmt_p(p), band))
    return ("未发现充分证据支持该差异/关联（%s）。注意：不能据此断言“无差异/无关联”，仅表明现有样本量下证据不足。"
            % fmt_p(p),
            "No sufficient evidence for the difference/association (%s). This does NOT prove absence; the data are inconclusive at this sample size." % fmt_p(p))


# ---------------------------------------------------------------------------
# SQLite
# ---------------------------------------------------------------------------

def sqlite_inspect(path):
    try:
        uri = "file:%s?mode=ro" % path.replace("\\", "/")
        con = sqlite3.connect(uri, uri=True)
        cur = con.cursor()
        tables = [r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        out = {"path": path, "tables": []}
        for t in tables:
            cols = [(r[1], r[2]) for r in cur.execute("PRAGMA table_info(%s)" % t)]
            n = cur.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]
            nulls = {}
            for cname, _ct in cols:
                try:
                    n_null = cur.execute(
                        'SELECT COUNT(*) FROM "%s" WHERE "%s" IS NULL' % (t, cname)).fetchone()[0]
                except Exception:
                    n_null = None
                nulls[cname] = n_null
            out["tables"].append({"name": t, "columns": cols, "n_rows": n,
                                  "null_counts": nulls})
        con.close()
        return out
    except Exception as e:
        return {"path": path, "error": "sqlite inspect failed: %s" % e}


def sqlite_query(path, sql):
    try:
        uri = "file:%s?mode=ro" % path.replace("\\", "/")
        con = sqlite3.connect(uri, uri=True)
        cur = con.cursor()
        cur.execute(sql)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = cur.fetchmany(1001)
        truncated = len(rows) > 1000
        rows = rows[:1000]
        con.close()
        return {"columns": cols, "rows": [list(r) for r in rows],
                "n_returned": len(rows), "truncated": truncated}
    except Exception as e:
        return {"error": "query failed: %s" % e, "sql": sql}
