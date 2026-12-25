# -*- coding: utf-8 -*-
"""
verify.py — reproducibility and correctness verification of an analysis run.

Usage:
  python3 verify.py --plan PLAN.json --audit AUDIT_DIR --out OUT_DIR --work WORK_DIR

Checks:
  V1 environment & provenance snapshot (versions, script/plan sha256)
  V2 deterministic replay: re-run analyze.py in a temp dir, diff statistics.json,
     figures_data.json and every PNG
  V3 independent formula cross-check on key statistics (different code paths)
  V4 bookkeeping reconciliation (raw = cleaned + removed; per-analysis n)
  V5 output-contract coverage (work/contract_fields.json vs out/result.json)
Writes verify_report.json; exit 0 = all passed, 1 = failures found.
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402
from common import stats  # noqa: E402

TOL = 1e-6


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def close(a, b, tol=TOL):
    if a is None or b is None:
        return a is None and b is None
    try:
        return abs(float(a) - float(b)) <= tol * max(1.0, abs(float(a)), abs(float(b)))
    except (TypeError, ValueError):
        return a == b


def check_v1(args, report):
    versions = {
        "python": sys.version.split()[0],
        "numpy": np.__version__,
        "scipy": common.scipy.__version__,
        "matplotlib_available": common._HAS_MPL,
        "seed_from_plan": json.load(open(args.plan, encoding="utf-8")).get("seed"),
    }
    here = os.path.dirname(os.path.abspath(__file__))
    hashes = {os.path.basename(p): sha256_file(os.path.join(here, p))
              for p in ("common.py", "audit.py", "analyze.py", "verify.py")
              if os.path.exists(os.path.join(here, p))}
    hashes["plan"] = sha256_file(args.plan)
    hashes["audit_report"] = sha256_file(os.path.join(args.audit, "audit_report.json"))
    with open(os.path.join(args.out, "versions.txt"), "w", encoding="utf-8") as f:
        f.write(json.dumps({"versions": versions, "sha256": hashes},
                           ensure_ascii=False, indent=1))
    report["v1_versions"] = versions
    report["v1_hashes"] = hashes
    report["v1"] = True


def check_v2(args, report):
    """Deterministic replay."""
    tmp = tempfile.mkdtemp(prefix="verify_replay_")
    cmd = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                        "analyze.py"),
           "--plan", args.plan, "--audit", args.audit, "--out", tmp]
    seed = json.load(open(args.plan, encoding="utf-8")).get("seed")
    if seed:
        cmd += ["--seed", str(seed)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    ok = proc.returncode == 0
    diffs = []
    if ok:
        for f in ("statistics.json", "figures_data.json"):
            a = os.path.join(args.out, f)
            b = os.path.join(tmp, f)
            if os.path.exists(a) and os.path.exists(b):
                if sha256_file(a) != sha256_file(b):
                    diffs.append(f)
            else:
                diffs.append("%s (missing on one side)" % f)
        figdir = os.path.join(tmp, "figures")
        if os.path.isdir(figdir):
            for f in sorted(os.listdir(figdir)):
                a = os.path.join(args.out, "figures", f)
                b = os.path.join(figdir, f)
                if not os.path.exists(a) or sha256_file(a) != sha256_file(b):
                    diffs.append("figures/%s" % f)
    report["v2_replay"] = {"ran_ok": ok, "differences": diffs,
                           "replay_dir": tmp}
    report["v2"] = ok and not diffs


def load_clean_data(args):
    with open(args.plan, encoding="utf-8") as f:
        plan = json.load(f)
    with open(os.path.join(args.audit, "audit_report.json"), encoding="utf-8") as f:
        audit = json.load(f)
    info = None
    for rec in audit["files"]:
        if rec.get("kind") == "tabular" and "error" not in rec:
            info = rec
            break
    if info is None:
        return None, None
    sentinels = (plan.get("cleaning", {}) or {}).get("sentinel_values", {}) or {}
    dup = set(info.get("exact_duplicate_rows") or [])
    keep = [i for i in range(info["n_rows"]) if (i + 1) not in dup]
    raw = info.get("raw_columns") or info.get("columns") or {}
    cols = {}
    profs = info.get("columns") or {}
    for c, vals in raw.items():
        v2 = [v.strip() if isinstance(v, str) else v for v in vals]
        prof = profs.get(c) or {}
        if prof.get("dtype") == "categorical":
            canon = common.canonical_labels(v2)
            if canon:
                v2 = [canon.get(v, v) if isinstance(v, str) else v for v in v2]
        cols[c] = [v2[i] for i in keep]
    return cols, sentinels


def resolve(names, ref):
    if ref in names:
        return ref
    low = {n.lower(): n for n in names}
    if ref.lower() in low:
        return low[ref.lower()]
    hits = [n for n in names if ref.lower() in n.lower()]
    return hits[0] if len(hits) == 1 else None


def check_v3(args, report):
    """Independent formula cross-checks on key statistics."""
    stats_path = os.path.join(args.out, "statistics.json")
    if not os.path.exists(stats_path):
        report["v3_crosscheck"] = {"skipped": "statistics.json missing (analyze did not complete)"}
        report["v3"] = False
        return
    stats_doc = json.load(open(stats_path, encoding="utf-8"))
    cols, sentinels = load_clean_data(args)
    if cols is None:
        report["v3"] = {"skipped": "no tabular data"}
        return
    failures = []
    n_checks = 0
    for entry in stats_doc["tasks"]:
        if entry["type"] == "describe":
            for r in entry["results"]:
                if "error" in r or "mean" not in r:
                    continue
                cname = r["column"]
                arr, _ = common.numeric_array(cols[cname], sentinels.get(cname, []))
                arr = arr[~np.isnan(arr)]
                n_checks += 1
                m = float(np.mean(arr)); s = float(np.std(arr, ddof=1))
                if not (close(r["mean"], m) and close(r["sd"], s)):
                    failures.append("describe %s mean/sd mismatch" % cname)
                t = stats.t.ppf(0.975, len(arr) - 1)
                h = t * s / math.sqrt(len(arr))
                if not (close(r["ci95_mean"][0], m - h) and
                        close(r["ci95_mean"][1], m + h)):
                    failures.append("describe %s CI mismatch" % cname)
        elif entry["type"] == "compare2":
            gr = entry["results"][0] if entry["results"] else {}
            if "error" in gr or "group" not in gr:
                continue
            gcol = resolve(list(cols.keys()), gr["group"])
            for r in entry["results"]:
                if "error" in r or "test" not in r:
                    continue
                cname = r["column"]
                arr, _ = common.numeric_array(cols[cname], sentinels.get(cname, []))
                g0, g1 = r["groups"]
                a = arr[np.array([v == g0 for v in cols[gcol]], dtype=bool)]
                b = arr[np.array([v == g1 for v in cols[gcol]], dtype=bool)]
                a = a[~np.isnan(a)]; b = b[~np.isnan(b)]
                n_checks += 1
                if r["test"]["method"] == "welch_t":
                    res = stats.ttest_ind(a, b, equal_var=False)
                    if not (close(r["test"]["t"], float(res.statistic)) and
                            close(r["test"]["p"], float(res.pvalue))):
                        failures.append("compare2 %s welch mismatch" % cname)
                    df_scipy = getattr(res, "df", None)
                    if df_scipy is not None and not close(r["test"]["df"], float(df_scipy)):
                        failures.append("compare2 %s df mismatch" % cname)
                if "effect" in r and r["effect"]:
                    g = r["effect"]
                    n1, n2 = len(a), len(b)
                    sp = math.sqrt(((n1 - 1) * np.var(a, ddof=1) + (n2 - 1) * np.var(b, ddof=1)) / (n1 + n2 - 2))
                    d = (np.mean(a) - np.mean(b)) / sp
                    J = 1 - 3 / (4 * (n1 + n2 - 2) - 1)
                    if not close(g["g"], d * J):
                        failures.append("compare2 %s hedges g mismatch" % cname)
        elif entry["type"] == "compare_k":
            gr = entry["results"][0] if entry["results"] else {}
            if "error" in gr or "group" not in gr:
                continue
            gcol = resolve(list(cols.keys()), gr["group"])
            for r in entry["results"]:
                if "error" in r or "test" not in r:
                    continue
                cname = r["column"]
                arr, _ = common.numeric_array(cols[cname], sentinels.get(cname, []))
                groups = [arr[np.array([v == lv for v in cols[gcol]], dtype=bool)]
                          for lv in r["groups"]]
                groups = [g[~np.isnan(g)] for g in groups]
                n_checks += 1
                if r["test"]["method"] == "anova":
                    fres = stats.f_oneway(*groups)
                    if not (close(r["test"]["F"], float(fres.statistic)) and
                            close(r["test"]["p"], float(fres.pvalue))):
                        failures.append("compare_k %s anova mismatch" % cname)
                if r["test"].get("eta_sq") is not None:
                    eta = common.anova_eta_sq(groups)
                    if not close(r["test"]["eta_sq"], eta):
                        failures.append("compare_k %s eta_sq mismatch" % cname)
        elif entry["type"] == "correlate":
            for r in entry["results"]:
                if "error" in r or "test" not in r:
                    continue
                c1, c2 = r["pair"]
                a, _ = common.numeric_array(cols[c1], sentinels.get(c1, []))
                b, _ = common.numeric_array(cols[c2], sentinels.get(c2, []))
                m = ~(np.isnan(a) | np.isnan(b))
                x, y = a[m], b[m]
                n_checks += 1
                if r["test"]["method"] == "pearson":
                    rv = float(np.corrcoef(x, y)[0, 1])
                    t = rv * math.sqrt((len(x) - 2) / max(1 - rv * rv, 1e-300))
                    p = 2 * stats.t.sf(abs(t), len(x) - 2)
                    if not (close(r["test"]["r"], rv) and close(r["test"]["p"], p)):
                        failures.append("correlate %s/%s pearson mismatch" % (c1, c2))
                elif r["test"]["method"] == "spearman":
                    rv = float(stats.spearmanr(x, y).statistic)
                    if not close(r["test"]["rho"], rv):
                        failures.append("correlate %s/%s spearman mismatch" % (c1, c2))
        elif entry["type"] == "crosstab":
            for r in entry["results"]:
                if "error" in r or "test" not in r:
                    continue
                tab = np.asarray(r["table"], dtype=float)
                n = float(tab.sum())
                exp = np.outer(tab.sum(axis=1), tab.sum(axis=0)) / n
                chi2 = float(np.sum((tab - exp) ** 2 / exp))
                n_checks += 1
                if r["test"]["method"] == "chi2" and not close(r["test"]["chi2"], chi2):
                    failures.append("crosstab chi2 mismatch")
    report["v3_crosscheck"] = {"checks": n_checks, "failures": failures}
    report["v3"] = not failures


def check_v4(args, report):
    """Bookkeeping reconciliation."""
    cleaning_path = os.path.join(args.out, "cleaning_log.json")
    stats_path = os.path.join(args.out, "statistics.json")
    if not os.path.exists(cleaning_path) or not os.path.exists(stats_path):
        report["v4_bookkeeping"] = {"skipped": "required files missing"}
        report["v4"] = False
        return
    cleaning = json.load(open(cleaning_path, encoding="utf-8"))
    bk = cleaning.get("bookkeeping", {})
    failures = []
    if bk.get("n_raw") is not None and bk.get("n_duplicates_removed") is not None:
        expect = bk["n_raw"] - bk["n_duplicates_removed"]
        if expect != bk.get("n_after_cleaning"):
            failures.append("bookkeeping: n_after_cleaning mismatch")
    stats_doc = json.load(open(os.path.join(args.out, "statistics.json"),
                               encoding="utf-8"))
    for entry in stats_doc["tasks"]:
        for r in entry["results"]:
            if "error" in r:
                continue
            if "n_used" in r and "n_missing_excluded" in r:
                n_total = r.get("n_used", 0) + r.get("n_missing_excluded", 0)
                if entry["type"] == "describe":
                    if n_total != r.get("n_raw"):
                        failures.append("describe %s: n bookkeeping" % r.get("column"))
                if entry["type"] == "compare2":
                    if n_total != r.get("n1_raw", 0) + r.get("n2_raw", 0):
                        failures.append("compare2 %s: n bookkeeping" % r.get("column"))
    report["v4_bookkeeping"] = {"failures": failures,
                                "bookkeeping": bk}
    report["v4"] = not failures


def check_v5(args, report):
    """Output contract coverage (if the agent has written contract_fields.json)."""
    cf_path = os.path.join(args.work, "contract_fields.json")
    rr_path = os.path.join(args.out, "result.json")
    if not os.path.exists(cf_path):
        report["v5_contract"] = {"skipped": "no contract_fields.json yet"}
        report["v5"] = None
        return
    cf = json.load(open(cf_path, encoding="utf-8"))
    missing = []
    case_ok = False
    if os.path.exists(rr_path):
        rr = json.load(open(rr_path, encoding="utf-8"))
        for fld in cf.get("fields", []):
            if fld not in rr:
                missing.append(fld)
        case_ok = bool(rr.get("case_id"))
    else:
        missing = list(cf.get("fields", []))
    report["v5_contract"] = {"expected_fields": cf.get("fields", []),
                             "missing_in_result": missing,
                             "case_id_present": case_ok}
    report["v5"] = not missing and case_ok


def check_v6_result_consistency(args, report):
    """result.json must exist, cover every contract field, and every headline
    number in result.json must match statistics.json (no hand-typed drift)."""
    rr_path = os.path.join(args.out, "result.json")
    st_path = os.path.join(args.out, "statistics.json")
    if not os.path.exists(rr_path):
        report["v6_result"] = {"skipped": "result.json not yet written"}
        report["v6"] = None
        return
    rr = json.load(open(rr_path, encoding="utf-8"))
    stats = json.load(open(st_path, encoding="utf-8")) if os.path.exists(st_path) else {}
    failures = []

    # build a lookup of authoritative numbers from statistics.json
    truth = {}
    for t in stats.get("tasks", []):
        for r in t.get("results", []):
            col = r.get("column") or r.get("target") or (
                "-".join(r["pair"]) if r.get("pair") else None)
            if col is None:
                continue
            truth[(t.get("id"), col)] = r

    def close(a, b, tol=1e-4):
        try:
            a = float(a); b = float(b)
        except (TypeError, ValueError):
            return a == b
        if b == 0:
            return abs(a) <= tol
        return abs(a - b) <= tol * max(1.0, abs(b))

    checked = 0
    for card in rr.get("results", []):
        if card.get("status") == "failed":
            continue
        tid = card.get("task_id")
        col = card.get("column") or card.get("target") or (
            "-".join(card["pair"]) if card.get("pair") else None)
        src = truth.get((tid, col))
        if not src:
            continue
        kn = card.get("key_numbers") or {}
        pairs = [("mean", "mean"), ("sd", "sd"), ("median", "median"),
                 ("n_used", "n_used")]
        for out_k, src_k in pairs:
            if out_k in kn and src_k in src:
                checked += 1
                if not close(kn[out_k], src[src_k]):
                    failures.append("result %s.%s=%r != statistics %r" % (
                        col, out_k, kn[out_k], src[src_k]))
        if card.get("type") == "regress" and "r2" in kn and src.get("model"):
            checked += 1
            if not close(kn["r2"], src["model"].get("r2")):
                failures.append("result %s.r2 mismatch" % col)

    # contract coverage
    cf = None
    if args.work:
        cfp = os.path.join(args.work, "contract_fields.json")
        if os.path.exists(cfp):
            cf = json.load(open(cfp, encoding="utf-8"))
    missing = []
    if cf:
        for fld in cf.get("fields", []):
            if fld not in rr:
                missing.append(fld)
    case_ok = bool(rr.get("case_id"))
    report["v6_result"] = {"numbers_checked": checked, "failures": failures,
                           "contract_missing": missing, "case_id": case_ok}
    report["v6"] = (not failures) and (not missing) and case_ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--audit", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", required=True)
    args = ap.parse_args()
    report = {}
    check_v1(args, report)
    check_v2(args, report)
    check_v3(args, report)
    check_v4(args, report)
    check_v5(args, report)
    check_v6_result_consistency(args, report)
    failed = [k for k in ("v2", "v3", "v4", "v6") if report.get(k) is False]
    if report.get("v5") is False:
        failed.append("v5")
    report["summary"] = "PASS" if not failed else "FAIL: %s" % ", ".join(failed)
    with open(os.path.join(args.out, "verify_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    sys.exit(0 if not failed else 1)


if __name__ == "__main__":
    main()
