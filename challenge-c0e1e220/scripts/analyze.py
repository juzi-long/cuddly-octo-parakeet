# -*- coding: utf-8 -*-
"""
analyze.py — deterministic execution of an analysis plan over audited data.

Usage:
  python3 analyze.py --plan /app/work/audit/plan.json \
                     --audit /app/work/audit --out /app/output [--seed N]

Writes: statistics.json, analysis_report.md, figures/*.png, figures_data.json,
cleaning_log.json (rules + bookkeeping), run.log.
"""
import argparse
import datetime
import hashlib
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402
from common import stats  # noqa: E402  (scipy.stats)

if not common._HAS_SCIPY:
    sys.exit("FATAL: scipy is not available. Install scipy (scientific-python) "
             "and re-run. Refusing to compute statistics without it.")

FIG_DIR = "figures"


# ---------------------------------------------------------------------------
# data loading & cleaning
# ---------------------------------------------------------------------------

def resolve_column(names, ref):
    if ref in names:
        return ref
    low = {n.lower(): n for n in names}
    if ref.lower() in low:
        return low[ref.lower()]
    hits = [n for n in names if ref.lower() in n.lower()]
    if len(hits) == 1:
        return hits[0]
    return None


def load_columns(info, plan, audit_report):
    """Return (columns dict of raw strings, meta dict)."""
    cleaning = plan.get("cleaning", {}) or {}
    sentinels = cleaning.get("sentinel_values", {}) or {}
    raw = info.get("raw_columns") or info.get("columns") or {}
    cols = {}
    for cname, vals in raw.items():
        vals2 = [v.strip() if isinstance(v, str) else v for v in vals]
        # conservative label normalisation for categorical grouping columns:
        # collapse values that differ only by case / surrounding whitespace into
        # a single canonical value (mode of the raw spellings). This prevents
        # 'Control' / ' control' / 'CONTROL ' from being split into 3 groups.
        prof = (info.get("columns") or {}).get(cname) or {}
        if prof.get("dtype") == "categorical":
            canonical = common.canonical_labels(vals2)
            if canonical:
                vals2 = [canonical.get(v, v) if isinstance(v, str) else v for v in vals2]
        cols[cname] = vals2
    return cols, sentinels


def apply_duplicate_removal(info, cols):
    """Remove exact duplicate rows (as flagged by audit) from all columns."""
    audit = None
    dup_rows = info.get("exact_duplicate_rows") or []
    if not dup_rows:
        return cols, []
    keep = [i for i in range(info["n_rows"]) if (i + 1) not in set(dup_rows)]
    out = {c: [v[i] for i in keep] for c, v in cols.items()}
    return out, dup_rows


def to_numeric(col, sentinels):
    arr, unit = common.numeric_array(col, sentinels=sentinels)
    return arr, unit


def unit_of(name, prof, detected):
    return prof.get("unit_in_name") or detected or ""


# ---------------------------------------------------------------------------
# task implementations
# ---------------------------------------------------------------------------

def task_describe(task, cols, profs, sentinels, out_dir, seed):
    results, figs = [], {}
    for ref in task["columns"]:
        cname = resolve_column(list(cols.keys()), ref)
        if cname is None:
            results.append({"column": ref, "error": "column not found"})
            continue
        prof = profs[cname]
        arr, unit = to_numeric(cols[cname], sentinels.get(cname, []))
        clean = arr[~np.isnan(arr)]
        n_raw = len(arr)
        n_missing = int(np.isnan(arr).sum())
        n = len(clean)
        r = {"column": cname, "unit": unit_of(cname, prof, unit),
             "n_raw": n_raw, "n_missing": n_missing, "n_used": n}
        if n < 2:
            r["error"] = "fewer than 2 valid observations"
            results.append(r)
            continue
        s = common.mean_ci(clean)
        q1, q3 = np.percentile(clean, [25, 75])
        r.update({
            "mean": s["mean"], "sd": s["sd"], "sem": s["sem"],
            "ci95_mean": [s["ci95_low"], s["ci95_high"]],
            "median": float(np.median(clean)),
            "q1": float(q1), "q3": float(q3), "iqr": float(q3 - q1),
            "min": float(clean.min()), "max": float(clean.max()),
            "skewness": float(stats.skew(clean, bias=False)),
            "kurtosis": float(stats.kurtosis(clean, bias=False, fisher=True)),
            "shapiro_w": float(stats.shapiro(clean).statistic) if 3 <= n <= 5000 else None,
            "shapiro_p": common.shapiro_p(clean),
        })
        fl = prof.get("outliers") or {}
        r["outliers_mad"] = fl.get("mad_outliers", [])
        r["outliers_iqr"] = fl.get("iqr_outliers", [])
        fig = os.path.join(out_dir, FIG_DIR, "fig_describe_%s_%s.png" % (task["id"], common.slug(cname)))
        common.fig_hist(clean, "Distribution of %s" % cname,
                        ("%s (%s)" % (cname, r["unit"])) if r["unit"] else cname, fig)
        figs[fig] = {"task": task["id"], "type": "describe", "column": cname,
                     "values": clean.tolist()}
        r["figure"] = fig
        r["interpretation"] = {
            "zh": "%s：n=%d（缺失 %d 例不计入），均值 %s（95%% CI %s–%s），SD=%s，中位数 %s，Q1–Q3 %s–%s，范围 %s–%s%s；偏度 %s，峰度 %s；Shapiro–Wilk %s；MAD 异常值 %d 个，IQR 异常值 %d 个（仅标记，未删除）。"
                  % (cname, n, n_missing, common.fmt_num(s["mean"]),
                     common.fmt_num(s["ci95_low"]), common.fmt_num(s["ci95_high"]),
                     common.fmt_num(s["sd"]), common.fmt_num(float(np.median(clean))),
                     common.fmt_num(float(q1)), common.fmt_num(float(q3)),
                     common.fmt_num(float(clean.min())), common.fmt_num(float(clean.max())),
                     (" " + r["unit"]) if r["unit"] else "",
                     common.fmt_num(r["skewness"]), common.fmt_num(r["kurtosis"]),
                     common.fmt_p(r["shapiro_p"]), len(r["outliers_mad"]),
                     len(r["outliers_iqr"])),
            "en": ("%s: n=%d (%d missing excluded), mean %s (95%% CI %s-%s), SD=%s, median %s, Q1-Q3 %s-%s, range %s-%s%s; skew %s, kurtosis %s; Shapiro-Wilk %s; MAD outliers %d, IQR outliers %d (flagged only, not removed)."
                   % (cname, n, n_missing, common.fmt_num(s["mean"]),
                      common.fmt_num(s["ci95_low"]), common.fmt_num(s["ci95_high"]),
                      common.fmt_num(s["sd"]), common.fmt_num(float(np.median(clean))),
                      common.fmt_num(float(q1)), common.fmt_num(float(q3)),
                      common.fmt_num(float(clean.min())), common.fmt_num(float(clean.max())),
                      (" " + r["unit"]) if r["unit"] else "",
                      common.fmt_num(r["skewness"]), common.fmt_num(r["kurtosis"]),
                      common.fmt_p(r["shapiro_p"]), len(r["outliers_mad"]),
                      len(r["outliers_iqr"]))),
        }
        results.append(r)
    return {"results": results, "figures": figs}


def task_compare2(task, cols, profs, sentinels, out_dir, seed):
    gcol = resolve_column(list(cols.keys()), task["group"])
    if gcol is None:
        return {"results": [{"error": "group column not found: %s" % task["group"]}]}
    levels = sorted({v for v in cols[gcol] if not common.is_missing(v)})
    want = task.get("groups") or levels[:2]
    if len(want) != 2:
        return {"results": [{"error": "compare2 needs exactly 2 groups"}]}
    results, figs = [], {}
    for ref in task["columns"]:
        cname = resolve_column(list(cols.keys()), ref)
        if cname is None:
            results.append({"column": ref, "error": "column not found"})
            continue
        prof = profs[cname]
        arr, unit = to_numeric(cols[cname], sentinels.get(cname, []))
        a = arr[np.array([v == want[0] for v in cols[gcol]], dtype=bool)]
        b = arr[np.array([v == want[1] for v in cols[gcol]], dtype=bool)]
        a_c = a[~np.isnan(a)]; b_c = b[~np.isnan(b)]
        r = {"column": cname, "group": gcol, "groups": [str(want[0]), str(want[1])],
             "unit": unit_of(cname, prof, unit),
             "n1": len(a_c), "n2": len(b_c),
             "n1_raw": len(a), "n2_raw": len(b),
             "n_missing_excluded": int(np.isnan(a).sum() + np.isnan(b).sum())}
        if len(a_c) < 2 or len(b_c) < 2:
            r["error"] = "group has fewer than 2 valid observations"
            results.append(r)
            continue
        lev = float(stats.levene(a_c, b_c, center="median").pvalue)
        sw1 = common.shapiro_p(a_c); sw2 = common.shapiro_p(b_c)
        sk1 = float(stats.skew(a_c, bias=False)); sk2 = float(stats.skew(b_c, bias=False))
        normal_ok = (sw1 is None or sw1 >= 0.01) and (sw2 is None or sw2 >= 0.01) \
            and abs(sk1) <= 2 and abs(sk2) <= 2
        r["assumptions"] = {"levene_p": lev, "shapiro_p1": sw1, "shapiro_p2": sw2,
                            "skew1": sk1, "skew2": sk2,
                            "normality_ok": bool(normal_ok),
                            "variance_ratio": float(np.var(a_c, ddof=1) / max(np.var(b_c, ddof=1), 1e-300))}
        wt = common.welch_t(a_c, b_c)
        if normal_ok:
            method = "Welch t-test (unequal variances; safe default)"
            r["method"] = method
            r["test"] = wt
            r["test"]["method"] = "welch_t"
        else:
            try:
                mw = stats.mannwhitneyu(a_c, b_c, alternative="two-sided")
                u, p = float(mw.statistic), float(mw.pvalue)
            except Exception:
                u, p = float(stats.mannwhitneyu(a_c, b_c)[0]), float(
                    stats.mannwhitneyu(a_c, b_c)[1])
            r["method"] = ("Mann-Whitney U (normality failed: Shapiro1 %s, Shapiro2 %s; "
                           "skew1=%s, skew2=%s)" % (
                common.fmt_p(sw1), common.fmt_p(sw2),
                common.fmt_num(sk1), common.fmt_num(sk2)))
            r["test"] = {"method": "mann_whitney_u", "U": u, "p": p,
                         "rank_biserial": common.rank_biserial(a_c, b_c, u)}
        g = common.hedges_g(a_c, b_c)
        r["effect"] = g
        r["effect"]["kind"] = "hedges_g"
        vr = r["assumptions"]["variance_ratio"]
        if vr > 2 or vr < 0.5:
            delta = (np.mean(a_c) - np.mean(b_c)) / np.std(a_c, ddof=1)
            r["effect"]["glass_delta_reference_group"] = str(want[0])
            r["effect"]["glass_delta"] = float(delta)
        if wt:
            r["mean_diff_ci95"] = wt["ci95_diff"]
            r["mean_diff"] = wt["mean_diff"]
        fig = os.path.join(out_dir, FIG_DIR, "fig_compare2_%s_%s.png" % (task["id"], common.slug(cname)))
        common.fig_box_compare([a_c, b_c], [str(want[0]), str(want[1])],
                               "%s by %s" % (cname, gcol), fig)
        figs[fig] = {"task": task["id"], "type": "compare2", "column": cname,
                     "groups": [str(want[0]), str(want[1])],
                     "values": [a_c.tolist(), b_c.tolist()]}
        r["figure"] = fig
        if r["test"]["method"] == "welch_t":
            t, df, p = wt["t"], wt["df"], wt["p"]
            es = "Hedges' g=%s (95%% CI %s–%s)" % (
                common.fmt_num(g["g"], 3), common.fmt_num(g["ci95_low"], 3),
                common.fmt_num(g["ci95_high"], 3))
            sig = common.sig_wording(p, "g", g["g"])
            r["interpretation"] = {
                "zh": "%s vs %s 在 %s 上：Welch t=%s, df=%s, %s；均值差 %s%s（95%% CI %s–%s%s）；效应量 %s。%s（显著性结论）"
                      % (str(want[0]), str(want[1]), cname, common.fmt_num(t),
                         common.fmt_num(df), common.fmt_p(p),
                         common.fmt_num(wt["mean_diff"]), (" " + r["unit"]) if r["unit"] else "",
                         common.fmt_num(wt["ci95_diff"][0]),
                         common.fmt_num(wt["ci95_diff"][1]),
                         (" " + r["unit"]) if r["unit"] else "", es, sig[0]),
                "en": ("%s vs %s on %s: Welch t=%s, df=%s, %s; mean difference %s%s (95%% CI %s-%s%s); effect %s. %s"
                       % (str(want[0]), str(want[1]), cname, common.fmt_num(t),
                          common.fmt_num(df), common.fmt_p(p),
                          common.fmt_num(wt["mean_diff"]), (" " + r["unit"]) if r["unit"] else "",
                          common.fmt_num(wt["ci95_diff"][0]), common.fmt_num(wt["ci95_diff"][1]),
                          (" " + r["unit"]) if r["unit"] else "", es, sig[1])),
            }
        else:
            rb = r["test"]["rank_biserial"]
            sig = common.sig_wording(p, "rb", rb)
            r["interpretation"] = {
                "zh": "%s vs %s 在 %s 上：Mann–Whitney U=%s, %s；效应量 rank-biserial r=%s；Hedges' g=%s（参考）。%s"
                      % (str(want[0]), str(want[1]), cname, common.fmt_num(u),
                         common.fmt_p(p), common.fmt_num(rb, 3),
                         common.fmt_num(g["g"], 3), sig[0]),
                "en": ("%s vs %s on %s: Mann-Whitney U=%s, %s; rank-biserial r=%s; Hedges' g=%s (reference). %s"
                       % (str(want[0]), str(want[1]), cname, common.fmt_num(u),
                          common.fmt_p(p), common.fmt_num(rb, 3),
                          common.fmt_num(g["g"], 3), sig[1])),
            }
        results.append(r)
    return {"results": results, "figures": figs}


def task_compare2_paired(task, cols, profs, sentinels, out_dir, seed):
    if len(task["columns"]) != 2:
        return {"results": [{"error": "compare2_paired needs exactly 2 columns"}]}
    c1 = resolve_column(list(cols.keys()), task["columns"][0])
    c2 = resolve_column(list(cols.keys()), task["columns"][1])
    if c1 is None or c2 is None:
        return {"results": [{"error": "paired column not found"}]}
    a, _ = to_numeric(cols[c1], sentinels.get(c1, []))
    b, _ = to_numeric(cols[c2], sentinels.get(c2, []))
    m = ~(np.isnan(a) | np.isnan(b))
    a2, b2 = a[m], b[m]
    d = a2 - b2
    n = len(d)
    r = {"columns": [c1, c2], "n_pairs": n,
         "n_pairs_dropped_for_missing": int((~m).sum())}
    if n < 3:
        r["error"] = "fewer than 3 complete pairs"
        return {"results": [r]}
    swd = common.shapiro_p(d)
    if swd is None or swd >= 0.01:
        tr = stats.ttest_rel(a2, b2)
        method = "paired t-test"
        test = {"method": "paired_t", "t": float(tr.statistic), "p": float(tr.pvalue),
                "df": n - 1}
    else:
        wx = stats.wilcoxon(d)
        method = "Wilcoxon signed-rank (differences Shapiro %s)" % common.fmt_p(swd)
        test = {"method": "wilcoxon", "statistic": float(wx.statistic),
                "p": float(wx.pvalue)}
    dz = float(np.mean(d) / max(np.std(d, ddof=1), 1e-300))
    se_dz = math.sqrt((1 + dz * dz / 2) / n)
    r.update({"shapiro_differences_p": swd, "method": method, "test": test,
              "mean_difference": float(np.mean(d)),
              "sd_difference": float(np.std(d, ddof=1)),
              "effect": {"kind": "cohen_dz", "dz": dz,
                         "ci95": [dz - 1.96 * se_dz, dz + 1.96 * se_dz]}})
    fig = os.path.join(out_dir, FIG_DIR, "fig_paired_%s.png" % task["id"])
    common.fig_paired(a2, b2, [c1, c2], "Paired %s vs %s" % (c1, c2), fig)
    figs = {fig: {"task": task["id"], "type": "compare2_paired",
                  "columns": [c1, c2], "values": [a2.tolist(), b2.tolist()]}}
    p = test["p"]
    sig = common.sig_wording(p, "dz", abs(dz))
    r["figure"] = fig
    r["interpretation"] = {
        "zh": "配对比较 %s vs %s：%s, %s；差值均值 %s，差值 SD=%s；效应量 Cohen's dz=%s（95%% CI %s–%s）。%s"
              % (c1, c2, method, common.fmt_p(p),
                 common.fmt_num(float(np.mean(d))), common.fmt_num(float(np.std(d, ddof=1))),
                 common.fmt_num(dz, 3), common.fmt_num(dz - 1.96 * se_dz, 3),
                 common.fmt_num(dz + 1.96 * se_dz, 3), sig[0]),
        "en": ("Paired %s vs %s: %s, %s; mean difference %s, SD=%s; Cohen's dz=%s (95%% CI %s-%s). %s"
               % (c1, c2, method, common.fmt_p(p),
                  common.fmt_num(float(np.mean(d))), common.fmt_num(float(np.std(d, ddof=1))),
                  common.fmt_num(dz, 3), common.fmt_num(dz - 1.96 * se_dz, 3),
                  common.fmt_num(dz + 1.96 * se_dz, 3), sig[1])),
    }
    return {"results": [r], "figures": figs}


def omega_sq(groups):
    allv = np.concatenate(groups)
    gm = np.mean(allv)
    ss_b = sum(len(g) * (np.mean(g) - gm) ** 2 for g in groups)
    ss_w = sum(float(np.sum((g - np.mean(g)) ** 2)) for g in groups)
    ms_w = ss_w / (len(allv) - len(groups))
    denom = ss_b + ss_w + ms_w
    return float((ss_b - (len(groups) - 1) * ms_w) / denom) if denom else None


def task_compare_k(task, cols, profs, sentinels, out_dir, seed):
    gcol = resolve_column(list(cols.keys()), task["group"])
    if gcol is None:
        return {"results": [{"error": "group column not found"}]}
    levels = sorted({v for v in cols[gcol] if not common.is_missing(v)})
    if len(levels) < 3:
        return {"results": [{"error": "compare_k needs >=3 groups, found %d" % len(levels)}]}
    results, figs = [], {}
    for ref in task["columns"]:
        cname = resolve_column(list(cols.keys()), ref)
        if cname is None:
            results.append({"column": ref, "error": "column not found"})
            continue
        prof = profs[cname]
        arr, unit = to_numeric(cols[cname], sentinels.get(cname, []))
        groups = [arr[np.array([v == lv for v in cols[gcol]], dtype=bool)]
                  for lv in levels]
        groups = [g[~np.isnan(g)] for g in groups]
        r = {"column": cname, "group": gcol, "groups": [str(x) for x in levels],
             "unit": unit_of(cname, prof, unit),
             "n_per_group": [int(len(g)) for g in groups],
             "n_missing_excluded": int(np.isnan(arr).sum())}
        if min(len(g) for g in groups) < 2:
            r["error"] = "a group has fewer than 2 valid observations"
            results.append(r)
            continue
        sw = [common.shapiro_p(g) for g in groups]
        lev = float(stats.levene(*groups, center="median").pvalue)
        normal_ok = all((p is None or p >= 0.05) for p in sw)
        r["assumptions"] = {"shapiro_p_per_group": sw,
                            "levene_p": lev,
                            "normality_ok": bool(normal_ok)}
        posthoc = None
        if normal_ok and lev >= 0.05:
            f_res = stats.f_oneway(*groups)
            eta = common.anova_eta_sq(groups)
            r["method"] = "one-way ANOVA (normality & homogeneity satisfied)"
            r["test"] = {"method": "anova", "F": float(f_res.statistic),
                         "p": float(f_res.pvalue),
                         "df1": len(groups) - 1, "df2": int(sum(len(g) for g in groups) - len(groups)),
                         "eta_sq": eta}
            try:
                th = stats.tukey_hsd(*groups)
                posthoc = [{"pair": [str(levels[i]), str(levels[j])],
                            "diff": float(th.statistic[i, j]), "p": float(th.pvalue[i, j])}
                           for i in range(len(levels)) for j in range(i + 1, len(levels))]
                pvals = [q["p"] for q in posthoc]
                adj = common.holm(pvals)
                for q, a in zip(posthoc, adj):
                    q["p_holm"] = a
                r["posthoc"] = {"method": "Tukey HSD (Holm-corrected)", "pairs": posthoc}
            except Exception as e:
                r["posthoc"] = {"method": "none", "error": "tukey_hsd unavailable: %s" % e}
            eff_kind, eff_val = "eta", eta
        elif normal_ok and lev < 0.05:
            wa = common.welch_anova(groups)
            om = omega_sq(groups)
            r["method"] = "Welch ANOVA (Levene %s: variances unequal)" % common.fmt_p(lev)
            r["test"] = {"method": "welch_anova", "F": wa["F"], "p": wa["p"],
                         "df1": wa["df1"], "df2": wa["df2"], "omega_sq": om}
            gh = common.games_howell(groups)
            posthoc = [{"pair": [str(levels[q["i"]]), str(levels[q["j"]])],
                        "diff": q["diff"], "t": q["t"], "df": q["df"], "p": q["p"],
                        "p_holm": q["p_holm"]} for q in gh]
            r["posthoc"] = {"method": "Games-Howell (Holm-corrected)", "pairs": posthoc}
            eff_kind, eff_val = "eta", om
        else:
            kw = stats.kruskal(*groups)
            eps = float((kw.statistic - (len(groups) - 1)) / (
                sum(len(g) for g in groups) - len(groups))) if (
                    sum(len(g) for g in groups) > len(groups)) else None
            r["method"] = "Kruskal-Wallis (normality failed in >=1 group)"
            r["test"] = {"method": "kruskal", "H": float(kw.statistic),
                         "p": float(kw.pvalue), "epsilon_sq": eps}
            dn = common.dunn_test(groups)
            posthoc = [{"pair": [str(levels[q["i"]]), str(levels[q["j"]])],
                        "z": q["z"], "p": q["p"], "p_holm": q["p_holm"]} for q in dn]
            r["posthoc"] = {"method": "Dunn (Holm-corrected)", "pairs": posthoc}
            eff_kind, eff_val = "eta", eps
        pw_es = []
        for i in range(len(levels)):
            for j in range(i + 1, len(levels)):
                g = common.hedges_g(groups[i], groups[j])
                if g:
                    pw_es.append({"pair": [str(levels[i]), str(levels[j])],
                                  "hedges_g": g["g"], "ci95": [g["ci95_low"], g["ci95_high"]]})
        r["pairwise_effect_sizes"] = pw_es
        fig = os.path.join(out_dir, FIG_DIR, "fig_compare_k_%s_%s.png" % (task["id"], common.slug(cname)))
        common.fig_box_compare(groups, [str(x) for x in levels],
                               "%s by %s" % (cname, gcol), fig)
        figs[fig] = {"task": task["id"], "type": "compare_k", "column": cname,
                     "groups": [str(x) for x in levels],
                     "values": [g.tolist() for g in groups]}
        r["figure"] = fig
        p = r["test"]["p"]
        sig = common.sig_wording(p, eff_kind, eff_val)
        eff_label = {"anova": "η²", "welch_anova": "ω²", "kruskal": "ε²"}.get(
            r["test"]["method"], "效应量")
        post_str = ""
        if posthoc:
            sig_pairs = [q for q in posthoc if q.get("p_holm", 1) < 0.05]
            if sig_pairs:
                post_str = (" 显著配对（Holm 校正后）：" + "；".join(
                    "%s vs %s (%s, %s)" % (q["pair"][0], q["pair"][1],
                                           common.fmt_p(q.get("p_holm")),
                                           common.fmt_num(next((e["hedges_g"] for e in pw_es
                                                               if e["pair"] == q["pair"]), 0.0), 3))
                    for q in sig_pairs[:6]) + ("…" if len(sig_pairs) > 6 else "")) + "。"
        r["interpretation"] = {
            "zh": "%s 在 %s 各水平间：%s，%s；效应量 %s=%s。%s%s"
                  % (cname, gcol, r["method"], common.fmt_p(p),
                     eff_label,
                     common.fmt_num(eff_val, 3), sig[0], post_str),
            "en": ("%s across %s levels: %s, %s; effect %s=%s. %s"
                   % (cname, gcol, r["method"], common.fmt_p(p), eff_label,
                      common.fmt_num(eff_val, 3), sig[1])),
        }
        results.append(r)
    return {"results": results, "figures": figs}


def task_correlate(task, cols, profs, sentinels, out_dir, seed):
    results, figs = [], {}
    for pair in task["pairs"]:
        c1 = resolve_column(list(cols.keys()), pair[0])
        c2 = resolve_column(list(cols.keys()), pair[1])
        if c1 is None or c2 is None:
            results.append({"pair": pair, "error": "column not found"})
            continue
        a, _ = to_numeric(cols[c1], sentinels.get(c1, []))
        b, _ = to_numeric(cols[c2], sentinels.get(c2, []))
        m = ~(np.isnan(a) | np.isnan(b))
        x, y = a[m], b[m]
        n = int(m.sum())
        r = {"pair": [c1, c2], "n_used": n,
             "n_missing_excluded": int((~m).sum())}
        if n < 3:
            r["error"] = "fewer than 3 complete pairs"
            results.append(r)
            continue
        sw1, sw2 = common.shapiro_p(x), common.shapiro_p(y)
        pr = stats.pearsonr(x, y)
        sp = stats.spearmanr(x, y)
        r["assumptions"] = {"shapiro_p1": sw1, "shapiro_p2": sw2}
        use_pearson = ((sw1 is None or sw1 >= 0.05) and (sw2 is None or sw2 >= 0.05)) or n >= 30
        r["method"] = ("Pearson r" if use_pearson else
                       "Spearman rho (normality failed: %s, %s)" % (
                           common.fmt_p(sw1), common.fmt_p(sw2)))
        if use_pearson:
            rv = float(pr.statistic); pv = float(pr.pvalue)
            r["test"] = {"method": "pearson", "r": rv, "p": pv,
                         "ci95": list(common.fishers_z_ci(rv, n)),
                         "r_squared": rv * rv}
            eff = rv
        else:
            rv = float(sp.statistic); pv = float(sp.pvalue)
            r["test"] = {"method": "spearman", "rho": rv, "p": pv,
                         "r_squared": rv * rv}
            eff = rv
        sig = common.sig_wording(pv, "r", eff)
        fig = os.path.join(out_dir, FIG_DIR, "fig_correlate_%s_%s_%s.png" % (task["id"], common.slug(c1), common.slug(c2)))
        common.fig_scatter(x, y, "%s vs %s (r=%s)" % (c1, c2, common.fmt_num(rv, 3)),
                           c1, c2, fig, fit=use_pearson)
        figs[fig] = {"task": task["id"], "type": "correlate", "pair": [c1, c2],
                     "x": x.tolist(), "y": y.tolist()}
        r["figure"] = fig
        r["interpretation"] = {
            "zh": "%s 与 %s：%s，%s=%s，%s；%s。%s"
                  % (c1, c2, r["method"], "r" if use_pearson else "ρ",
                     common.fmt_num(rv, 3), common.fmt_p(pv),
                     ("r²=%.3f，即约 %.1f%% 的方差可由线性关系解释" % (
                         rv * rv, rv * rv * 100)) if use_pearson else "（单调相关强度）",
                     sig[0]),
            "en": ("%s vs %s: %s, %s=%s, %s. %s"
                   % (c1, c2, r["method"], "r" if use_pearson else "rho",
                      common.fmt_num(rv, 3), common.fmt_p(pv), sig[1])),
        }
        results.append(r)
    return {"results": results, "figures": figs}


def task_regress(task, cols, profs, sentinels, out_dir, seed):
    c_target = resolve_column(list(cols.keys()), task["target"])
    if c_target is None:
        return {"results": [{"error": "target column not found"}]}
    preds = []
    for p in task["predictors"]:
        pc = resolve_column(list(cols.keys()), p)
        if pc is None:
            return {"results": [{"error": "predictor column not found: %s" % p}]}
        preds.append(pc)
    y_arr, uy = to_numeric(cols[c_target], sentinels.get(c_target, []))
    X = np.column_stack([to_numeric(cols[p], sentinels.get(p, []))[0] for p in preds])
    m = ~(np.isnan(y_arr) | np.any(np.isnan(X), axis=1))
    y, Xm = y_arr[m], X[m]
    n, p = Xm.shape
    r = {"target": c_target, "predictors": preds, "unit": uy or "",
         "n_used": int(m.sum()), "n_missing_excluded": int((~m).sum())}
    if n <= p + 2:
        r["error"] = "insufficient complete cases for regression"
        return {"results": [r]}
    # multicollinearity flag
    if p > 1:
        C = np.corrcoef(Xm.T)
        mc = [(preds[i], preds[j], float(C[i, j]))
              for i in range(p) for j in range(i + 1, p) if abs(C[i, j]) > 0.95]
        r["multicollinearity_flag"] = mc
    o = common.ols(Xm, y)
    r["model"] = {k: o[k] for k in o if k not in ("residuals", "fitted")}
    r["coefficients"] = [{
        "term": "(Intercept)" if i == 0 else preds[i - 1],
        "beta": o["beta"][i], "se": o["se"][i], "t": o["t"][i],
        "p": o["p"][i],
        "ci95": [o["beta"][i] - stats.t.ppf(0.975, o["dof"]) * o["se"][i],
                 o["beta"][i] + stats.t.ppf(0.975, o["dof"]) * o["se"][i]],
    } for i in range(p + 1)]
    fig = os.path.join(out_dir, FIG_DIR, "fig_regress_%s_resid.png" % task["id"])
    common.fig_residuals(o["fitted"], o["residuals"], fig)
    figs = {fig: {"task": task["id"], "type": "regress", "fitted": o["fitted"],
                  "residuals": o["residuals"]}}
    r["figure"] = fig
    sig_preds = [c for c in r["coefficients"][1:] if c["p"] < 0.05]
    sig_str = ("；显著预测变量：" + "，".join(
        "%s（β=%s, 95%% CI %s–%s, %s）" % (c["term"], common.fmt_num(c["beta"]),
        common.fmt_num(c["ci95"][0]), common.fmt_num(c["ci95"][1]),
        common.fmt_p(c["p"])) for c in sig_preds[:8]) + (
        "…" if len(sig_preds) > 8 else "")) if sig_preds else "；无统计显著的预测变量"
    note = "；注意：存在共线性（%s）" % ", ".join("%s–%s" % (a, b) for a, b, _ in mc) if mc else ""
    r["interpretation"] = {
        "zh": "以 %s 为目标的多元线性回归：n=%d，R²=%s，调整 R²=%s，整体 F=%s（%s）%s%s。残差正态性 Shapiro %s；异方差检验（Breusch–Pagan 型）%s。解释：R² 表示模型可解释的方差比例；系数区间为回归参数 95%% CI，不表示个体取值范围。"
              % (c_target, n, common.fmt_num(o["r2"], 4), common.fmt_num(o["adj_r2"], 4),
                 common.fmt_num(o["f"], 3), common.fmt_p(o["f_p"]), sig_str, note,
                 common.fmt_p(o["resid_norm_p"]), common.fmt_p(o["bp_p"])),
        "en": ("Regression of %s: n=%d, R2=%s, adjusted R2=%s, overall F=%s (%s)%s%s. Residual normality Shapiro %s; heteroscedasticity check %s."
               % (c_target, n, common.fmt_num(o["r2"], 4), common.fmt_num(o["adj_r2"], 4),
                  common.fmt_num(o["f"], 3), common.fmt_p(o["f_p"]),
                  ("; significant predictors: " + ", ".join(
                      "%s (beta=%s, CI %s-%s, %s)" % (c["term"], common.fmt_num(c["beta"]),
                      common.fmt_num(c["ci95"][0]), common.fmt_num(c["ci95"][1]),
                      common.fmt_p(c["p"])) for c in sig_preds[:8])) if sig_preds else "",
                  note, common.fmt_p(o["resid_norm_p"]), common.fmt_p(o["bp_p"]))),
    }
    return {"results": [r], "figures": figs}


def task_crosstab(task, cols, profs, sentinels, out_dir, seed):
    c1 = resolve_column(list(cols.keys()), task["columns"][0])
    c2 = resolve_column(list(cols.keys()), task["columns"][1])
    if c1 is None or c2 is None:
        return {"results": [{"error": "column not found"}]}
    pairs = [(str(a), str(b)) for a, b in zip(cols[c1], cols[c2])
             if not common.is_missing(a) and not common.is_missing(b)]
    if len(pairs) < 5:
        return {"results": [{"error": "too few complete pairs"}]}
    lv1 = sorted({a for a, _ in pairs})
    lv2 = sorted({b for _, b in pairs})
    tab = np.zeros((len(lv1), len(lv2)), dtype=int)
    for a, b in pairs:
        tab[lv1.index(a), lv2.index(b)] += 1
    n = len(pairs)
    exp = stats.contingency.expected_freq(tab)
    r = {"columns": [c1, c2], "levels1": lv1, "levels2": lv2,
         "table": tab.tolist(), "n": n}
    all_ge5 = bool(np.all(exp >= 5))
    if all_ge5 or min(tab.shape) > 2:
        chi2, p, dof, _ = stats.chi2_contingency(tab, correction=False)
        r["method"] = "chi-square (all expected counts >= 5)"
        r["test"] = {"method": "chi2", "chi2": float(chi2), "p": float(p),
                     "df": int(dof),
                     "cramers_v": common.cramers_v(chi2, n, len(lv1), len(lv2))}
    else:
        try:
            if tab.shape == (2, 2):
                odd, p = stats.fisher_exact(tab)
                r["method"] = "Fisher exact (expected counts < 5)"
                r["test"] = {"method": "fisher", "odds_ratio": float(odd),
                             "p": float(p),
                             "phi": common.cramers_v(
                                 stats.chi2_contingency(tab, correction=False)[0],
                                 n, 2, 2)}
            else:
                chi2, p, dof, _ = stats.chi2_contingency(tab, correction=False)
                r["method"] = ("chi-square with caution (some expected counts < 5; "
                               "report as approximate)")
                r["test"] = {"method": "chi2", "chi2": float(chi2), "p": float(p),
                             "df": int(dof), "caution": "expected counts < 5",
                             "cramers_v": common.cramers_v(chi2, n, len(lv1), len(lv2))}
        except Exception as e:
            r["error"] = "crosstab computation failed: %s" % e
            return {"results": [r]}
    v = r["test"].get("cramers_v") or r["test"].get("phi")
    sig = common.sig_wording(r["test"]["p"], "v", v)
    fig = os.path.join(out_dir, FIG_DIR, "fig_crosstab_%s.png" % task["id"])
    cats = ["%s/%s" % (a, b) for a in lv1 for b in lv2]
    counts = tab.flatten().tolist()
    common.fig_bar(cats, counts, "%s x %s" % (c1, c2), "category", fig)
    figs = {fig: {"task": task["id"], "type": "crosstab", "columns": [c1, c2],
                  "table": tab.tolist(), "levels1": lv1, "levels2": lv2}}
    r["figure"] = fig
    r["interpretation"] = {
        "zh": "%s × %s：%s，χ²=%s, df=%s, %s；关联强度 Cramér's V=%s。%s"
              % (c1, c2, r["method"], common.fmt_num(r["test"].get("chi2", 0), 3),
                 r["test"].get("df", "?"), common.fmt_p(r["test"]["p"]),
                 common.fmt_num(v, 3), sig[0]),
        "en": ("%s x %s: %s, chi2=%s, df=%s, %s; Cramer's V=%s. %s"
               % (c1, c2, r["method"], common.fmt_num(r["test"].get("chi2", 0), 3),
                  r["test"].get("df", "?"), common.fmt_p(r["test"]["p"]),
                  common.fmt_num(v, 3), sig[1])),
    }
    return {"results": [r], "figures": figs}


def task_db_query(task, cols, profs, sentinels, out_dir, seed, db_file):
    if not db_file:
        return {"results": [{"error": "no database file found for db_query"}]}
    res = common.sqlite_query(db_file, task["sql"])
    return {"results": [{"db": db_file, "sql": task["sql"], "query_result": res}]}


TASK_FUNCS = {
    "describe": task_describe,
    "compare2": task_compare2,
    "compare2_paired": task_compare2_paired,
    "compare_k": task_compare_k,
    "correlate": task_correlate,
    "regress": task_regress,
    "crosstab": task_crosstab,
}


def sha256_text(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--audit", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args()

    with open(args.plan, encoding="utf-8") as f:
        plan = json.load(f)
    with open(os.path.join(args.audit, "audit_report.json"), encoding="utf-8") as f:
        audit_report = json.load(f)
    seed = args.seed or plan.get("seed") or common.DEFAULT_SEED
    np.random.seed(seed)

    os.makedirs(os.path.join(args.out, FIG_DIR), exist_ok=True)
    log_lines = ["# run.log", "time=%s" % datetime.datetime.now().isoformat(),
                 "plan=%s sha256=%s" % (args.plan, sha256_text(open(args.plan, encoding="utf-8").read())),
                 "seed=%d" % seed,
                 "python=%s" % sys.version.split()[0],
                 "numpy=%s scipy=%s" % (np.__version__, common.scipy.__version__),
                 "matplotlib_available=%s" % common._HAS_MPL]

    data_file = plan.get("data_file")
    info = None
    for rec in audit_report["files"]:
        if rec.get("kind") == "tabular" and rec.get("path") == data_file and "error" not in rec:
            info = rec
            break
    if info is None:
        for rec in audit_report["files"]:
            if rec.get("kind") == "tabular" and "error" not in rec:
                info = rec
                data_file = rec["path"]
                break
    if info is None:
        # allow db_query-only plans (no tabular file)
        if all(t.get("type") == "db_query" for t in plan.get("tasks", [])):
            info = None
        else:
            sys.exit("FATAL: no tabular data file available for analysis")
    if info is None:
        cols, sentinels, profs = {}, {}, {}
        n_raw = n_cleaned = 0
        dup_rows = []
        cleaning_log = {"case_input": plan.get("case_input", ""),
                        "data_file": None,
                        "rules": [],
                        "bookkeeping": {"n_raw": 0, "n_duplicates_removed": 0,
                                        "n_after_cleaning": 0}}
        with open(os.path.join(args.out, "cleaning_log.json"), "w",
                  encoding="utf-8") as f:
            json.dump(cleaning_log, f, ensure_ascii=False, indent=1)
    else:
        cols, sentinels = load_columns(info, plan, audit_report)
        n_raw = info["n_rows"]
        cols_clean, dup_rows = apply_duplicate_removal(info, cols)
        cols = cols_clean
        n_cleaned = n_raw - len(dup_rows)
        sentinel_note = ""
        if sentinels:
            sentinel_note = "sentinels applied: %s" % json.dumps(
                sentinels, ensure_ascii=False)

        cleaning_log = {"case_input": plan.get("case_input", ""),
                        "data_file": data_file,
                        "rules": [
                            {"id": "R1", "action": "strip whitespace on string cells",
                             "rows_affected": n_raw},
                            {"id": "R2", "action": "remove exact duplicate rows",
                             "rows_removed": len(dup_rows),
                             "indices": dup_rows},
                        ]}
        if sentinel_note:
            cleaning_log["rules"].append({"id": "R3", "action": sentinel_note,
                                          "note": "values treated as missing per plan"})
        cleaning_log["bookkeeping"] = {"n_raw": n_raw,
                                       "n_duplicates_removed": len(dup_rows),
                                       "n_after_cleaning": n_cleaned}
        with open(os.path.join(args.out, "cleaning_log.json"), "w",
                  encoding="utf-8") as f:
            json.dump(cleaning_log, f, ensure_ascii=False, indent=1)

        profs = {c: info["columns"][c] for c in cols}
    all_figs = {}
    stats_out = {"plan": {k: plan[k] for k in plan if k != "tasks"},
                 "tasks": []}
    db_file = plan.get("db_file")
    errors = []

    for task in plan["tasks"]:
        tid = task.get("id", "?")
        log_lines.append("[%s] type=%s" % (tid, task.get("type")))
        try:
            if task["type"] == "db_query":
                res = task_db_query(task, cols, profs, sentinels, args.out,
                                    seed, db_file)
            else:
                f = TASK_FUNCS.get(task["type"])
                if f is None:
                    raise ValueError("unknown task type: %s" % task.get("type"))
                res = f(task, cols, profs, sentinels, args.out, seed)
            entry = {"id": tid, "type": task["type"], "question": task.get("question", ""),
                     "results": res.get("results", []),
                     "figure": res.get("figure")}
            stats_out["tasks"].append(entry)
            for figpath, fdata in (res.get("figures") or {}).items():
                all_figs[figpath] = fdata
            for r in res.get("results", []):
                if "error" in r:
                    errors.append({"task": tid, "error": r["error"]})
                    log_lines.append("[%s] ERROR %s" % (tid, r["error"]))
        except Exception as e:
            errors.append({"task": tid, "error": str(e)})
            stats_out["tasks"].append({"id": tid, "type": task.get("type"),
                                       "results": [{"error": str(e)}]})
            log_lines.append("[%s] EXCEPTION %s" % (tid, e))

    stats_out["errors"] = errors
    stats_out["cleaning"] = cleaning_log
    # normalize figure paths to out-dir-relative so runs are byte-comparable
    all_figs = {os.path.relpath(k, args.out): v for k, v in all_figs.items()}
    for entry in stats_out["tasks"]:
        for r in entry["results"]:
            if r.get("figure"):
                r["figure"] = os.path.relpath(r["figure"], args.out)
    with open(os.path.join(args.out, "statistics.json"), "w", encoding="utf-8") as f:
        json.dump(stats_out, f, ensure_ascii=False, indent=1)
    with open(os.path.join(args.out, "figures_data.json"), "w", encoding="utf-8") as f:
        json.dump(all_figs, f, ensure_ascii=False, indent=1)

    # analysis_report.md
    lines = ["# Analysis Report", "",
             "- data file: %s" % (data_file or "(none, database-only plan)"),
             "- cleaned rows: %d (raw %d, exact duplicates removed %d)" % (
                 n_cleaned, n_raw, len(dup_rows)),
             "- seed: %d" % seed, ""]
    if errors:
        lines.append("## Errors")
        for e in errors:
            lines.append("- task `%s`: %s" % (e["task"], e["error"]))
        lines.append("")
    for entry in stats_out["tasks"]:
        lines.append("## %s — %s" % (entry["id"], entry["type"]))
        if entry.get("question"):
            lines.append("question: %s" % entry["question"])
        lines.append("")
        for r in entry["results"]:
            if "error" in r:
                lines.append("- ERROR: %s" % r["error"])
                continue
            if "method" in r:
                lines.append("- method: %s" % r["method"])
            if "assumptions" in r:
                lines.append("- assumptions: %s" % json.dumps(r["assumptions"], ensure_ascii=False))
            if "test" in r:
                t = {k: v for k, v in r["test"].items()}
                lines.append("- test: %s" % json.dumps(t, ensure_ascii=False))
            if "effect" in r:
                lines.append("- effect: %s" % json.dumps(r["effect"], ensure_ascii=False))
            if "coefficients" in r:
                lines.append("- coefficients:")
                for c in r["coefficients"]:
                    lines.append("  - %s: beta=%s, se=%s, t=%s, %s, ci95=%s"
                                 % (c["term"], common.fmt_num(c["beta"]),
                                    common.fmt_num(c["se"]), common.fmt_num(c["t"]),
                                    common.fmt_p(c["p"]),
                                    [common.fmt_num(x) for x in c["ci95"]]))
            if "query_result" in r:
                qr = r["query_result"]
                lines.append("- query columns: %s" % json.dumps(qr.get("columns", [])))
                lines.append("- query rows returned: %s%s" % (
                    qr.get("n_returned", len(qr.get("rows", []))),
                    " (truncated at 1000)" if qr.get("truncated") else ""))
            if "interpretation" in r:
                lines.append("- zh: %s" % r["interpretation"]["zh"])
                lines.append("- en: %s" % r["interpretation"]["en"])
            if "figure" in r:
                lines.append("- figure: %s" % os.path.join(args.out, r["figure"]))
            lines.append("")
    with open(os.path.join(args.out, "analysis_report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    log_lines.append("errors=%d figures=%d tasks=%d" % (
        len(errors), len(all_figs), len(plan["tasks"])))
    with open(os.path.join(args.out, "run.log"), "w", encoding="utf-8") as f:
        f.write("\n".join(log_lines) + "\n")

    print(json.dumps({"status": "ok", "tasks": len(plan["tasks"]),
                      "errors": len(errors), "figures": len(all_figs),
                      "out": args.out}, ensure_ascii=False))


if __name__ == "__main__":
    main()
