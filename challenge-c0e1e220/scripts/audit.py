# -*- coding: utf-8 -*-
"""
audit.py — audit the input data of one case: schema, dtypes, missing values,
sentinel suspects, outliers, duplicates, units, and SQLite inventory.
Writes audit_report.json, audit_summary.md, cleaning_log.json (initialized),
raw snapshots, and a suggested analysis plan.json.

Usage:
  python3 audit.py --input /input --out /app/work/audit
"""
import argparse
import json
import os
import re
import shutil
import sqlite3
import sys
import hashlib

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def audit_tabular(info):
    """info: result of parse_tabular/parse_excel."""
    if "error" in info:
        return info
    out = {
        "path": info["path"],
        "kind": "tabular",
        "delimiter": info["delimiter"],
        "header": info["header"],
        "n_rows": info["n_rows"],
        "n_cols": info["n_cols"],
        "columns": {},
        "exact_duplicate_rows": [],
        "near_duplicate_rows": [],
    }
    cols = info["columns"]
    names = list(cols.keys())
    n_rows = info["n_rows"]

    # missing counts per column
    missing = {c: sum(1 for v in cols[c] if common.is_missing(v)) for c in names}
    out["raw_columns"] = cols

    # dtype inference
    for c in names:
        prof = common.infer_column(cols[c], n_rows)
        prof["n_missing"] = missing[c]
        prof["n_rows"] = n_rows
        m = common.UNIT_RE.search(c)
        if m:
            prof["unit_in_name"] = m.group(1)
        out["columns"][c] = prof

    # numeric audits (outliers, sentinels)
    for c in names:
        prof = out["columns"][c]
        if prof["dtype"] in ("numeric", "numeric_with_unit"):
            arr, unit = common.numeric_array(cols[c], unit_mode=True)
            prof["detected_unit"] = unit
            flags = common.outlier_flags(arr)
            prof["outliers"] = flags
            suspect = []
            for i, v in enumerate(cols[c]):
                s = str(v).strip()
                f = common.try_float(v)
                if f is not None and f in common.SENTINEL_SUSPECTS:
                    suspect.append({"row": i + 1, "value": s})
            if suspect:
                prof["sentinel_suspects"] = suspect[:20]
                prof["n_sentinel_suspects"] = len(suspect)
            s = common.mean_ci(arr)
            if s:
                clean = arr[~np.isnan(arr)]
                s["median"] = float(np.median(clean))
                s["q1"], s["q3"] = (float(v) for v in np.percentile(clean, [25, 75]))
            prof["summary"] = s

    # duplicates: exact
    seen = {}
    for i in range(n_rows):
        key = tuple(str(cols[c][i]).strip() for c in names)
        seen.setdefault(key, []).append(i + 1)
    dup_groups = {k: v for k, v in seen.items() if len(v) > 1}
    dup_indices = [idx for v in dup_groups.values() for idx in v[1:]]
    out["exact_duplicate_rows"] = dup_indices
    out["n_exact_duplicate_rows"] = len(dup_indices)

    # duplicates: near (same after dropping any single column; heuristic)
    if n_rows <= 5000 and len(names) > 1:
        near_groups = {}
        for i in range(n_rows):
            key = tuple(str(cols[c][i]).strip() for c in names[1:])
            near_groups.setdefault(key, []).append(i + 1)
        near = {k: v for k, v in near_groups.items() if len(v) > 1}
        out["near_duplicate_groups"] = [v for v in list(near.values())[:10]]
        out["n_near_duplicate_groups"] = len(near)
    return out


def suggest_plan(audit_files, db_files):
    """Heuristic plan generation from the data shape (agent reviews it)."""
    tasks = []
    tids = []
    data_file = None
    for af in audit_files:
        if af.get("kind") == "tabular" and "error" not in af:
            data_file = af["path"]
            break
    if not data_file:
        return {"data_file": None, "db_file": db_files[0] if db_files else None,
                "tasks": [], "seed": common.DEFAULT_SEED, "note": "no tabular data"}

    def add(task):
        task["id"] = "t%d" % (len(tids) + 1)
        tids.append(task["id"])
        tasks.append(task)

    info = None
    for af in audit_files:
        if af.get("kind") == "tabular" and "error" not in af and af.get("columns"):
            info = af
            break
    if not info:
        return {"data_file": data_file, "db_file": db_files[0] if db_files else None,
                "tasks": [], "seed": common.DEFAULT_SEED}

    numeric_cols = []
    categorical_cols = []
    for cname, prof in info["columns"].items():
        if prof["dtype"] in ("numeric", "numeric_with_unit"):
            numeric_cols.append(cname)
        elif prof["dtype"] == "categorical":
            categorical_cols.append(cname)

    for c in numeric_cols[:20]:
        add({"type": "describe", "columns": [c], "question": ""})

    for gcol in categorical_cols:
        prof = info["columns"][gcol]
        levels = prof.get("levels") or []
        if len(levels) == 2 and numeric_cols:
            for c in numeric_cols[:15]:
                add({"type": "compare2", "group": gcol,
                     "groups": levels[:2], "columns": [c], "question": ""})
        elif len(levels) >= 3 and numeric_cols:
            for c in numeric_cols[:15]:
                add({"type": "compare_k", "group": gcol, "columns": [c],
                     "question": ""})
        if len(levels) >= 2 and len(categorical_cols) > 1:
            for g2 in categorical_cols:
                if g2 != gcol:
                    add({"type": "crosstab", "columns": [gcol, g2], "question": ""})

    # target detection for regression / correlation (token-level match only)
    target_keywords = {"target", "strength", "outcome", "label", "y", "quality",
                       "score", "class", "grade", "value"}
    target = None
    for c in numeric_cols:
        low = c.lower()
        tokens = set(re.split(r"[_\-\s]+", low))
        if low in target_keywords or (tokens & target_keywords):
            target = c
            break
    if target and len(numeric_cols) >= 2 and info["n_rows"] >= 30:
        preds = [c for c in numeric_cols if c != target]
        pairs = [[c, target] for c in preds[:30]]
        add({"type": "correlate", "pairs": pairs, "question": ""})
        add({"type": "regress", "target": target, "predictors": preds[:20],
             "question": ""})
    elif len(numeric_cols) >= 2 and len(numeric_cols) <= 12:
        pairs = [[a, b] for i, a in enumerate(numeric_cols)
                 for b in numeric_cols[i + 1:]][:30]
        add({"type": "correlate", "pairs": pairs, "question": ""})

    return {"data_file": data_file, "db_file": db_files[0] if db_files else None,
            "tasks": tasks, "seed": common.DEFAULT_SEED,
            "note": "suggested by heuristic; review against the task questions",
            "cleaning": {}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    os.makedirs(os.path.join(args.out, "raw"), exist_ok=True)
    report = {"input_root": args.input, "files": [], "errors": []}
    tabulars, dbs = [], []
    for path in common.find_data_files(args.input):
        ext = os.path.splitext(path)[1].lower()
        snap = os.path.join(args.out, "raw",
                            os.path.basename(path) + "." + sha256_file(path)[:12])
        try:
            shutil.copy2(path, snap)
        except Exception as e:
            report["errors"].append({"path": path, "error": "snapshot failed: %s" % e})
            continue
        rec = {"path": path, "snapshot": snap, "sha256": sha256_file(path)}
        try:
            if ext in (".db", ".sqlite", ".sqlite3"):
                inv = common.sqlite_inspect(path)
                inv.update(rec)
                report["files"].append(inv)
                dbs.append(path)
                # export each table to CSV and audit it too, so DB-only cases
                # get the full tabular analysis pipeline
                export_dir = os.path.join(args.out, "exported_tables")
                os.makedirs(export_dir, exist_ok=True)
                try:
                    import csv as _csv
                    uri = "file:%s?mode=ro" % path.replace("\\", "/")
                    _con = sqlite3.connect(uri, uri=True)
                    for t in (inv.get("tables") or []):
                        tname = t["name"]
                        csv_path = os.path.join(
                            export_dir, "%s__%s.csv" % (
                                os.path.basename(path), tname))
                        cur2 = _con.cursor()
                        cur2.execute("SELECT * FROM %s" % tname)
                        colnames = [d[0] for d in cur2.description]
                        with open(csv_path, "w", newline="",
                                  encoding="utf-8") as fo:
                            w = _csv.writer(fo)
                            w.writerow(colnames)
                            for row in cur2:
                                w.writerow(
                                    ["" if v is None else str(v) for v in row])
                        _con.close()
                        sub = audit_tabular(common.parse_tabular(csv_path))
                        sub["source_db"] = path
                        sub["source_table"] = tname
                        sub["snapshot"] = snap
                        sub["sha256"] = sha256_file(csv_path)
                        report["files"].append(sub)
                        tabulars.append(sub)
                except Exception as e:
                    report["errors"].append(
                        {"path": path,
                         "error": "table export failed: %s" % e})
            elif ext in (".xlsx", ".xls"):
                info = common.parse_excel(path)
                aud = audit_tabular(info)
                aud.update(rec)
                report["files"].append(aud)
                tabulars.append(aud)
            else:
                info = common.parse_tabular(path)
                aud = audit_tabular(info)
                aud.update(rec)
                report["files"].append(aud)
                tabulars.append(aud)
        except Exception as e:
            rec["error"] = "audit failed: %s" % e
            report["errors"].append(rec)
            report["files"].append(rec)

    plan = suggest_plan(tabulars, dbs)
    with open(os.path.join(args.out, "audit_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    with open(os.path.join(args.out, "plan.json"), "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=1)
    with open(os.path.join(args.out, "cleaning_log.json"), "w", encoding="utf-8") as f:
        json.dump({"case_input": args.input, "rules": []}, f, ensure_ascii=False, indent=1)

    # summary markdown
    lines = ["# Data Audit Summary", ""]
    if not report["files"]:
        lines.append("No data files found under %s." % args.input)
    for rec in report["files"]:
        lines.append("## %s" % os.path.basename(rec.get("path", "?")))
        if "error" in rec and "kind" not in rec:
            lines.append("ERROR: %s" % rec.get("error"))
            continue
        if rec.get("kind") == "tabular":
            lines.append("rows=%d cols=%d header=%s delimiter=%s" % (
                rec["n_rows"], rec["n_cols"], rec["header"], rec["delimiter"]))
            lines.append("exact_duplicate_rows=%d %s" % (
                rec.get("n_exact_duplicate_rows", 0),
                str(rec.get("exact_duplicate_rows")[:20])))
            if rec.get("n_near_duplicate_groups"):
                lines.append("near_duplicate_groups=%d (report only, confirm before removing): %s"
                             % (rec["n_near_duplicate_groups"],
                                str(rec.get("near_duplicate_groups"))))
            lines.append("")
            lines.append("| column | dtype | n_missing | n_unique | unit | outliers(MAD/IQR) | sentinel_suspects |")
            lines.append("|---|---|---|---|---|---|---|")
            for cname, prof in rec["columns"].items():
                unit = prof.get("unit_in_name") or prof.get("detected_unit") or ""
                o = prof.get("outliers") or {}
                lines.append("| %s | %s | %d | %s | %s | %s/%s | %s |" % (
                    cname, prof["dtype"], prof.get("n_missing", 0),
                    prof.get("n_unique", "?"), unit,
                    len(o.get("mad_outliers", [])), len(o.get("iqr_outliers", [])),
                    prof.get("n_sentinel_suspects", 0)))
            lines.append("")
            for cname, prof in rec["columns"].items():
                s = prof.get("summary")
                if s:
                    lines.append("- %s: n=%d mean=%s sd=%s median=%s q1=%s q3=%s (complete cases)"
                                 % (cname, s["n"], common.fmt_num(s["mean"]),
                                    common.fmt_num(s["sd"]), common.fmt_num(s["median"]),
                                    common.fmt_num(s["q1"]), common.fmt_num(s["q3"])))
        elif "tables" in rec:
            lines.append("SQLite database. tables=%d" % len(rec["tables"]))
            for t in rec["tables"]:
                lines.append("- table `%s`: rows=%d columns=%s" % (
                    t["name"], t["n_rows"],
                    ", ".join("%s:%s" % (c[0], c[1]) for c in t["columns"])))
            lines.append("")
        lines.append("")
    with open(os.path.join(args.out, "audit_summary.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(json.dumps({"status": "ok", "files": len(report["files"]),
                      "errors": len(report["errors"]),
                      "plan_tasks": len(plan["tasks"]),
                      "out": args.out}, ensure_ascii=False))


if __name__ == "__main__":
    main()
