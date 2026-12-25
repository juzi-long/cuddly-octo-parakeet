# -*- coding: utf-8 -*-
"""
report.py — deterministically assemble the final deliverables from the
pipeline artifacts, so no number is retyped by hand and no output_contract
field is forgotten.

Reads:  <out>/statistics.json, <out>/cleaning_log.json, <audit>/audit_report.json,
        <audit>/plan.json, optional <work>/contract_fields.json
Writes: <out>/result.json, <out>/final_report.md

Usage:
  python3 report.py --audit /app/work/audit --out /app/output \
      --work /app/work [--case-id ID]

Design goals (map to the challenge rubric):
  * completeness  — every statistic computed by analyze.py appears in result.json
  * correctness   — numbers are copied (not recomputed) from statistics.json
  * verifiability — every result cites its evidence file (figure / statistics row)
  * honesty       — errors, assumption violations, unknown units, missing data
                    and every data change are surfaced, never hidden.
"""
import argparse
import json
import os

DEFAULT_FIELDS = ["case_id", "task_summary", "results", "data_quality",
                  "status", "limitations", "uncertainty", "sources",
                  "change_records"]


def _load(path, default=None):
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def _fmt(x, sig=4):
    """Compact numeric formatting; keeps full value if not a number."""
    import math
    if isinstance(x, bool):
        return x
    if isinstance(x, int):
        return x
    if isinstance(x, float):
        if math.isnan(x) or math.isinf(x):
            return None
        return round(x, sig)
    return x


def _unit_suffix(unit):
    return (" " + unit) if unit else ""


# ---------------------------------------------------------------------------
# per-task result cards
# ---------------------------------------------------------------------------

def card_describe(t, r):
    q = t.get("question") or ("以 %s 的分布为核心做描述统计" % r.get("column"))
    ci = r.get("ci95_mean")
    key = {
        "n_used": r.get("n_used"), "n_missing": r.get("n_missing"),
        "mean": _fmt(r.get("mean")), "sd": _fmt(r.get("sd")),
        "median": _fmt(r.get("median")),
        "q1": _fmt(r.get("q1")), "q3": _fmt(r.get("q3")),
        "iqr": _fmt(r.get("iqr")),
        "min": _fmt(r.get("min")), "max": _fmt(r.get("max")),
        "skewness": _fmt(r.get("skewness"), 3),
        "kurtosis": _fmt(r.get("kurtosis"), 3),
        "shapiro_p": _fmt(r.get("shapiro_p"), 4),
        "unit": r.get("unit") or None,
    }
    return {
        "task_id": t.get("id"), "type": "describe", "question": q,
        "column": r.get("column"),
        "method": "描述统计（均值 t 区间；中位数/IQR；Shapiro–Wilk 正态性）",
        "key_numbers": key,
        "effect_size": None,
        "confidence_interval": {"mean_ci95": [_fmt(ci[0]), _fmt(ci[1])] if ci else None,
                                "meaning": "总体均值的 95% 置信区间（t 分布，非个体取值范围）"},
        "outliers": {"mad": r.get("outliers_mad") or [], "iqr": r.get("outliers_iqr") or []},
        "interpretation": r.get("interpretation"),
        "evidence": {"statistics_row": "tasks[%s].results" % t.get("id"),
                     "figure": r.get("figure")},
        "status": "ok",
    }


def card_compare2_paired(t, r):
    if "error" in r:
        return _errcard(t, r)
    test = r.get("test") or {}
    eff = r.get("effect") or {}
    return {
        "task_id": t.get("id"), "type": "compare2_paired",
        "question": t.get("question") or ("配对比较 %s 的前后变化" % "-".join(r.get("columns") or ["?", "?"])),
        "columns": r.get("columns"),
        "method": r.get("method"),
        "assumptions": {"shapiro_differences_p": _fmt(r.get("shapiro_differences_p"), 4)},
        "key_numbers": {"n_pairs": r.get("n_pairs"),
                         "n_pairs_dropped_for_missing": r.get("n_pairs_dropped_for_missing"),
                         "mean_difference": _fmt(r.get("mean_difference")),
                         "sd_difference": _fmt(r.get("sd_difference")),
                         "test": test},
        "effect_size": {"kind": eff.get("kind", "cohen_dz"), "value": _fmt(eff.get("dz"), 3),
                         "ci95": [_fmt(eff["ci95"][0], 3), _fmt(eff["ci95"][1], 3)]
                         if eff.get("ci95") else None},
        "confidence_interval": {"dz_ci95": [_fmt(eff["ci95"][0], 3), _fmt(eff["ci95"][1], 3)]
                                if eff.get("ci95") else None},
        "interpretation": r.get("interpretation"),
        "evidence": {"statistics_row": "tasks[%s].results" % t.get("id"),
                     "figure": r.get("figure")},
        "status": "ok",
    }


def card_compare2(t, r):
    if "error" in r:
        return _errcard(t, r)
    ci = r.get("mean_diff_ci95")
    eff = r.get("effect") or {}
    key = {"n1": r.get("n1"), "n2": r.get("n2"),
           "groups": r.get("groups"),
           "mean_diff": _fmt(r.get("mean_diff")),
           "test": r.get("test"), "unit": r.get("unit") or None}
    return {
        "task_id": t.get("id"), "type": "compare2",
        "question": t.get("question") or ("比较 %s 在 %s 两个水平上的差异" % (r.get("column"), r.get("group"))),
        "column": r.get("column"), "group": r.get("group"),
        "method": r.get("method"),
        "assumptions": r.get("assumptions"),
        "key_numbers": key,
        "effect_size": {"kind": eff.get("kind", "hedges_g"), "value": _fmt(eff.get("g"), 3),
                         "ci95": [_fmt(eff.get("ci95_low"), 3), _fmt(eff.get("ci95_high"), 3)]
                         if eff.get("ci95_low") is not None else None},
        "confidence_interval": {"mean_diff_ci95": [_fmt(ci[0]), _fmt(ci[1])] if ci else None},
        "interpretation": r.get("interpretation"),
        "evidence": {"statistics_row": "tasks[%s].results" % t.get("id"),
                     "figure": r.get("figure")},
        "status": "ok",
    }


def card_compare_k(t, r):
    if "error" in r:
        return _errcard(t, r)
    test = r.get("test") or {}
    eff_kind = {"anova": "eta_sq", "welch_anova": "omega_sq", "kruskal": "epsilon_sq"}.get(
        test.get("method"), "effect")
    eff_val = test.get("eta_sq", test.get("omega_sq", test.get("epsilon_sq")))
    posthoc = r.get("posthoc") or {}
    sig_pairs = [p for p in (posthoc.get("pairs") or [])
                 if (p.get("p_holm") is not None and p["p_holm"] < 0.05)]
    return {
        "task_id": t.get("id"), "type": "compare_k",
        "question": t.get("question") or ("比较 %s 在 %s 各水平（≥3 组）上的差异" % (r.get("column"), r.get("group"))),
        "column": r.get("column"), "group": r.get("group"),
        "method": r.get("method"),
        "assumptions": r.get("assumptions"),
        "key_numbers": {"groups": r.get("groups"), "n_per_group": r.get("n_per_group"),
                        "test": test, "unit": r.get("unit") or None},
        "effect_size": {"kind": eff_kind, "value": _fmt(eff_val, 4)},
        "confidence_interval": None,
        "posthoc": {"method": posthoc.get("method"), "significant_pairs_holm": sig_pairs},
        "interpretation": r.get("interpretation"),
        "evidence": {"statistics_row": "tasks[%s].results" % t.get("id"),
                     "figure": r.get("figure")},
        "status": "ok",
    }


def card_correlate(t, r):
    if "error" in r:
        return _errcard(t, r)
    test = r.get("test") or {}
    return {
        "task_id": t.get("id"), "type": "correlate",
        "question": t.get("question") or ("检验 %s 与 %s 的关联" % tuple(r.get("pair") or ["?", "?"])),
        "pair": r.get("pair"), "method": r.get("method"),
        "assumptions": r.get("assumptions"),
        "key_numbers": {"n_used": r.get("n_used"), "test": test},
        "effect_size": {"kind": "r" if test.get("method") == "pearson" else "rho",
                         "value": _fmt(test.get("r", test.get("rho")), 4)},
        "confidence_interval": {"r_ci95_fisher_z": [_fmt(test["ci95"][0], 3), _fmt(test["ci95"][1], 3)]
                                if test.get("ci95") else None},
        "interpretation": r.get("interpretation"),
        "evidence": {"statistics_row": "tasks[%s].results" % t.get("id"),
                     "figure": r.get("figure")},
        "status": "ok",
    }


def card_regress(t, r):
    if "error" in r:
        return _errcard(t, r)
    model = r.get("model") or {}
    return {
        "task_id": t.get("id"), "type": "regress",
        "question": t.get("question") or ("以 %s 为目标的多元线性回归" % r.get("target")),
        "target": r.get("target"), "predictors": r.get("predictors"),
        "method": "OLS 多元线性回归（含残差正态性与异方差诊断）",
        "key_numbers": {"n_used": r.get("n_used"), "r2": _fmt(model.get("r2")),
                         "adj_r2": _fmt(model.get("adj_r2")), "f": _fmt(model.get("f"), 3),
                         "f_p": _fmt(model.get("f_p"), 4),
                         "resid_norm_p": _fmt(model.get("resid_norm_p"), 4),
                         "bp_p": _fmt(model.get("bp_p"), 4),
                         "coefficients": r.get("coefficients")},
        "effect_size": {"kind": "r_squared", "value": _fmt(model.get("r2"))},
        "confidence_interval": None,
        "multicollinearity_flag": r.get("multicollinearity_flag"),
        "interpretation": r.get("interpretation"),
        "evidence": {"statistics_row": "tasks[%s].results" % t.get("id"),
                     "figure": r.get("figure")},
        "status": "ok",
    }


def card_crosstab(t, r):
    if "error" in r:
        return _errcard(t, r)
    test = r.get("test") or {}
    v = test.get("cramers_v", test.get("phi"))
    return {
        "task_id": t.get("id"), "type": "crosstab",
        "question": t.get("question") or ("检验 %s 与 %s 的列联关联" % tuple(r.get("columns") or ["?", "?"])),
        "columns": r.get("columns"), "method": r.get("method"),
        "key_numbers": {"n": r.get("n"), "table": r.get("table"),
                         "levels1": r.get("levels1"), "levels2": r.get("levels2"),
                         "test": test},
        "effect_size": {"kind": "cramers_v", "value": _fmt(v, 3)},
        "confidence_interval": None,
        "interpretation": r.get("interpretation"),
        "evidence": {"statistics_row": "tasks[%s].results" % t.get("id"),
                     "figure": r.get("figure")},
        "status": "ok",
    }


def card_db_query(t, r):
    if "error" in r:
        return _errcard(t, r)
    qr = r.get("query_result") or {}
    return {
        "task_id": t.get("id"), "type": "db_query",
        "question": t.get("question") or "数据库查询",
        "sql": r.get("sql"),
        "key_numbers": {"columns": qr.get("columns"),
                         "n_returned": qr.get("n_returned"),
                         "truncated": qr.get("truncated")},
        "rows_preview": (qr.get("rows") or [])[:20],
        "interpretation": {"zh": "只读 SQLite 查询，返回 %s 行。" % qr.get("n_returned"),
                            "en": "Read-only SQLite query returned %s rows." % qr.get("n_returned")},
        "evidence": {"db": r.get("db")},
        "status": "ok",
    }


def _errcard(t, r):
    return {"task_id": t.get("id"), "type": t.get("type"),
            "question": t.get("question", ""), "status": "failed",
            "error": r.get("error"), "column": r.get("column")}


CARD = {"describe": card_describe, "compare2": card_compare2,
        "compare2_paired": card_compare2_paired, "compare_k": card_compare_k,
        "correlate": card_correlate, "regress": card_regress,
        "crosstab": card_crosstab, "db_query": card_db_query}


# ---------------------------------------------------------------------------
# data quality + limitations
# ---------------------------------------------------------------------------

def build_data_quality(audit_report, cleaning, stats):
    files = []
    for rec in (audit_report or {}).get("files", []):
        if rec.get("kind") != "tabular":
            continue
        cols = rec.get("columns") or {}
        miss = {c: p.get("n_missing", 0) for c, p in cols.items() if p.get("n_missing")}
        outl = {c: (len((p.get("outliers") or {}).get("mad_outliers", [])),
                    len((p.get("outliers") or {}).get("iqr_outliers", [])))
                for c, p in cols.items() if p.get("outliers")}
        files.append({
            "file": os.path.basename(rec.get("path", "?")),
            "n_rows": rec.get("n_rows"),
            "missing_by_column": miss,
            "outliers_mad_iqr_by_column": outl,
            "exact_duplicate_rows": rec.get("n_exact_duplicate_rows", 0),
            "near_duplicate_groups_reported_only": rec.get("n_near_duplicate_groups", 0),
        })
    bk = (cleaning or {}).get("bookkeeping", {})
    return {"files": files,
            "bookkeeping": bk,
            "rules": (cleaning or {}).get("rules", [])}


def build_limitations(stats, audit_report, plan):
    lims = []
    uniq = set()
    for e in (stats or {}).get("errors", []):
        s = "任务 %s 失败：%s" % (e.get("task"), e.get("error"))
        if s not in uniq:
            uniq.add(s); lims.append(s)
    for t in (stats or {}).get("tasks", []):
        for r in t.get("results", []):
            a = r.get("assumptions") or {}
            if a.get("normality_ok") is False and t["type"] in ("compare2", "compare_k"):
                s = "任务 %s（%s）：正态性假设不满足，已改用非参数/稳健方法。" % (t.get("id"), r.get("column"))
                if s not in uniq:
                    uniq.add(s); lims.append(s)
            if t["type"] == "regress" and r.get("model"):
                if r["model"].get("resid_norm_p") is not None and r["model"]["resid_norm_p"] < 0.05:
                    s = "回归（%s）残差正态性未满足（Shapiro p=%s），系数区间仅供参考。" % (
                        r.get("target"), r["model"].get("resid_norm_p"))
                    if s not in uniq:
                        uniq.add(s); lims.append(s)
                if r["model"].get("bp_p") is not None and r["model"]["bp_p"] < 0.05:
                    s = "回归（%s）存在异方差（BP p=%s），可考虑稳健标准误。" % (
                        r.get("target"), r["model"].get("bp_p"))
                    if s not in uniq:
                        uniq.add(s); lims.append(s)
                for mc in (r.get("multicollinearity_flag") or []):
                    s = "回归预测变量存在共线性：%s–%s r=%.2f" % (mc[0], mc[1], mc[2])
                    if s not in uniq:
                        uniq.add(s); lims.append(s)
            if r.get("unit") in (None, "", "unit_unknown"):
                pass  # unit absence noted once per column below
    # unknown units
    unknown_units = set()
    for t in (stats or {}).get("tasks", []):
        for r in t.get("results", []):
            if r.get("unit") in (None, "", "unit_unknown") and "mean" in r:
                unknown_units.add(r.get("column"))
    if unknown_units:
        lims.append("以下列未标注测量单位（数据字典未提供），单位记为 unknown，未作猜测：%s。"
                    % "，".join(sorted(u for u in unknown_units if u)))
    # plan-level sentinels applied
    sv = (plan.get("cleaning", {}) or {}).get("sentinel_values", {}) or {}
    if sv:
        lims.append("已按缺失处理的哨兵值：%s（视为缺失，不计入统计）。" %
                    "；".join("%s=%s" % (c, v) for c, v in sv.items()))
    return lims


def build_uncertainty(stats, plan):
    """Surface the *precision / scope* uncertainty of the analysis.

    Complements ``limitations`` (assumption violations, units, sentinels,
    failures): here we state how precise each estimate is and what the result
    can and cannot support, so a reader can judge how much to trust it.
    Global statements come first, then only the situation-specific ones.
    """
    glob, spec, seen = [], [], set()

    def add(lst, s):
        if s and s not in seen:
            seen.add(s)
            lst.append(s)

    tasks = (stats or {}).get("tasks", [])
    n_results = 0
    have_ci = have_assoc = have_excl = have_regress = False
    small, low_fit, nonnorm_desc, cross0 = [], [], [], []

    for t in tasks:
        tid, typ = t.get("id"), t.get("type")
        for r in t.get("results", []):
            if "error" in r:
                continue
            n_results += 1
            if r.get("n_missing_excluded"):
                have_excl = True
            tag = (r.get("column") or r.get("target")
                   or "×".join(r.get("pair") or r.get("columns") or [])
                   or "多变量")

            if typ == "describe":
                if r.get("ci95_mean"):
                    have_ci = True
                n = r.get("n_used")
                if n is not None and n < 30:
                    small.append((tid, tag, n))
                sp = r.get("shapiro_p")
                if sp is not None and sp < 0.05:
                    nonnorm_desc.append((tid, tag))
            elif typ == "compare2":
                have_assoc = True
                g = r.get("effect") or {}
                lo, hi = g.get("ci95_low"), g.get("ci95_high")
                if lo is not None and hi is not None:
                    have_ci = True
                    if lo <= 0 <= hi:
                        cross0.append((tid, tag))
                n1, n2 = r.get("n1"), r.get("n2")
                if n1 and n2 and min(n1, n2) < 15:
                    small.append((tid, tag, min(n1, n2)))
            elif typ == "compare2_paired":
                have_assoc = True
                eff = r.get("effect") or {}
                if eff.get("ci95"):
                    have_ci = True
                sd = r.get("shapiro_differences_p")
                if sd is not None and sd < 0.05:
                    add(spec, "任务 %s（配对比较）：差值非正态（Shapiro p=%s），已用 Wilcoxon 符号秩，"
                              "结论基于秩而非均值差。" % (tid, _fmt(sd, 3)))
            elif typ == "compare_k":
                have_assoc = True
                test = r.get("test") or {}
                if test.get("p") is not None and test["p"] >= 0.05:
                    add(spec, "任务 %s（%s）：整体检验 p=%s 未显著，事后两两比较仅供参考，"
                              "不宜过度解读个别配对。" % (tid, tag, _fmt(test["p"], 3)))
                npg = r.get("n_per_group") or []
                if npg and min(npg) < 10:
                    small.append((tid, tag, min(npg)))
            elif typ == "correlate":
                have_assoc = True
                test = r.get("test") or {}
                if test.get("ci95"):
                    have_ci = True
                else:
                    add(spec, "任务 %s（%s）：采用 Spearman 秩相关（未给区间），"
                              "仅表示单调关联，不代表因果或线性。" % (tid, tag))
                n = r.get("n_used")
                if n is not None and n < 30:
                    small.append((tid, tag, n))
            elif typ == "regress":
                have_assoc = True
                have_regress = True
                m = r.get("model") or {}
                r2 = m.get("r2")
                if isinstance(r2, (int, float)) and r2 < 0.3:
                    low_fit.append((tid, tag, r2))
            elif typ == "crosstab":
                have_assoc = True
                test = r.get("test") or {}
                if test.get("caution"):
                    add(spec, "任务 %s（%s）：部分期望频数<5，卡方近似可能不准，p 值与关联强度宜谨慎。"
                              % (tid, tag))
                n = r.get("n")
                if n is not None and n < 30:
                    small.append((tid, tag, n))
            elif typ == "db_query":
                qr = r.get("query_result") or {}
                if qr.get("truncated"):
                    add(spec, "任务 %s：查询结果已截断（仅返回前若干行），完整分布需分页统计。" % tid)

    # ---- global precision/scope statements (most important, stated first) ----
    if n_results:
        if have_ci:
            add(glob, "区间均为 95% 置信区间，仅反映抽样误差，不代表个体取值范围；样本越大区间越窄。")
        if have_assoc:
            add(glob, "组间比较/相关/列联分析只提示统计关联，不等同因果；结论受研究设计"
                      "（是否随机、有无混杂、是否重复测量）限制。")
        if have_excl:
            add(glob, "缺失/哨兵值已按缺失处理并在分析中逐项排除；若缺失并非完全随机(MCAR)，"
                      "估计可能存在系统性偏差。")
        if n_results > 3:
            add(glob, "对大量指标分别检验时，个别“显著”可能来自偶然；除已注明的 Holm 校正事后比较外，"
                      "未对整体错误率另作控制。")
        if cross0:
            add(glob, "部分两组比较的效应量 95%% CI 跨 0（共 %d 项），其差异方向/大小不能确定，"
                      "宜视为“未发现可靠差异”而非证明无差异。" % len(cross0))
        if have_regress:
            add(glob, "回归系数为平均边际效应，个体层面的预测不确定性通常大于其置信区间；"
                      "R² 低时外推与预测尤需谨慎（个别模型的 R² 见 results[].key_numbers.r2）。")

    # ---- aggregate small-n / low-fit into one line each (avoid per-task spam) ----
    if nonnorm_desc:
        tags = list(dict.fromkeys(tag for _tid, tag in nonnorm_desc))
        items = "、".join(tags[:10])
        add(spec, "以下指标的分布明显偏离正态（Shapiro p<0.05），均值/SD 仅作参考，"
                  "集中与离散宜看中位数/IQR：%s%s。" % (items, " 等" if len(tags) > 10 else ""))
    if small:
        items = "，".join("%s(%s,n=%s)" % (tid, tag, n) for tid, tag, n in small[:8])
        add(spec, "以下分析样本量偏小，区间估计较宽、检验功效有限，阴性结果不等于无效应：%s%s。"
                  % (items, "…" if len(small) > 8 else ""))
    if low_fit:
        items = "，".join("%s(%s,R²=%s)" % (tid, tag, _fmt(r2, 3)) for tid, tag, r2 in low_fit[:6])
        add(spec, "以下回归模型解释力偏低(R²<0.3)，用于预测/外推需谨慎：%s。" % items)

    return glob + spec


# ---------------------------------------------------------------------------
# final report (markdown)
# ---------------------------------------------------------------------------

def write_final_report(path, case_id, results, data_quality, limitations,
                       uncertainty, status):
    L = ["# 统计分析与结果解读 — 最终报告", "", "- case_id: %s" % case_id,
         "- 状态: %s" % status, ""]
    L.append("## 一、结果（逐问题）")
    for i, c in enumerate(results, 1):
        L.append("")
        L.append("### %d. [%s] %s" % (i, c.get("type"), c.get("question", "")))
        if c.get("status") == "failed":
            L.append("- 失败：%s" % c.get("error"))
            continue
        L.append("- 方法：%s" % c.get("method"))
        kn = c.get("key_numbers") or {}
        L.append("- 关键数字：`%s`" % json.dumps(kn, ensure_ascii=False))
        if c.get("effect_size"):
            L.append("- 效应量：%s" % json.dumps(c["effect_size"], ensure_ascii=False))
        if c.get("confidence_interval"):
            L.append("- 区间：%s" % json.dumps(c["confidence_interval"], ensure_ascii=False))
        it = c.get("interpretation") or {}
        if isinstance(it, dict):
            if it.get("zh"):
                L.append("- 解读：%s" % it["zh"])
        ev = c.get("evidence") or {}
        if ev.get("figure"):
            L.append("- 图：%s" % ev["figure"])
    L.append("")
    L.append("## 二、数据质量与清洗")
    for f in data_quality.get("files", []):
        L.append("- %s：行数=%s，缺失=%s，异常值(MAD/IQR)=%s，精确重复=%s，近似重复(仅报告)=%s" % (
            f["file"], f["n_rows"], f["missing_by_column"] or "无",
            f["outliers_mad_iqr_by_column"] or "无", f["exact_duplicate_rows"],
            f["near_duplicate_groups_reported_only"]))
    bk = data_quality.get("bookkeeping", {})
    if bk:
        L.append("- 行数账目：原始 %s = 去重后 %s（移除重复 %s）" % (
            bk.get("n_raw"), bk.get("n_after_cleaning"), bk.get("n_duplicates_removed")))
    L.append("")
    L.append("## 三、异常与限制")
    if limitations:
        for s in limitations:
            L.append("- %s" % s)
    else:
        L.append("- 无")
    if uncertainty:
        L.append("")
        L.append("## 四、不确定性 / 需人工确认")
        for s in uncertainty:
            L.append("- %s" % s)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audit", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", default=None)
    ap.add_argument("--case-id", default=None)
    args = ap.parse_args()

    stats = _load(os.path.join(args.out, "statistics.json"), {})
    cleaning = _load(os.path.join(args.out, "cleaning_log.json"), {})
    audit_report = _load(os.path.join(args.audit, "audit_report.json"), {})
    plan = _load(os.path.join(args.audit, "plan.json"), {})

    # case_id resolution
    case_id = args.case_id
    if not case_id:
        cj = _load("/input/case.json") or {}
        case_id = cj.get("case_id") or cj.get("id") or plan.get("case_id")
    if not case_id:
        # fall back to case.json in the audited input root (local/self-test)
        root = (audit_report or {}).get("input_root")
        if root:
            cj = _load(os.path.join(root, "case.json")) or {}
            case_id = cj.get("case_id") or cj.get("id")
    case_id = case_id or ""

    # contract fields (if the agent wrote them in S1)
    cf = None
    if args.work:
        cf = _load(os.path.join(args.work, "contract_fields.json"))
    contract_fields = (cf or {}).get("fields") or DEFAULT_FIELDS

    results = []
    for t in stats.get("tasks", []):
        for r in t.get("results", []):
            fn = CARD.get(t.get("type"))
            if fn:
                results.append(fn(t, r))

    data_quality = build_data_quality(audit_report, cleaning, stats)
    limitations = build_limitations(stats, audit_report, plan)
    uncertainty = build_uncertainty(stats, plan)

    n_failed = sum(1 for c in results if c.get("status") == "failed")
    if n_failed == 0 and not (stats.get("errors")) and len(results) > 0:
        status = "success"
    else:
        status = "partial"
        if len(results) == 0:
            limitations.insert(0, "本案例未产出可分析的结果：未检测到可分析的数值/分类变量"
                               "（可能全部为缺失、哨兵码、文本或标识列）。已如实标记为 partial。")

    types = sorted({c.get("type") for c in results if c.get("type")})
    if results:
        desc_map = {
            "describe": "描述统计（均值/中位数/IQR、95% CI、正态性）",
            "compare2": "两组比较（t/ Mann–Whitney、效应量 g 与 95% CI）",
            "compare2_paired": "配对比较（配对 t / Wilcoxon、效应量 dz）",
            "compare_k": "多组比较（ANOVA/Kruskal–Wallis、效应量、事后检验）",
            "correlate": "相关分析（Pearson/Spearman、区间）",
            "regress": "多元线性回归（R²、系数 95% CI、残差诊断）",
            "crosstab": "列联分析（卡方/Fisher、Cramér's V）",
            "db_query": "只读数据库查询",
        }
        present = [desc_map.get(tp, tp) for tp in types]
        task_summary = ("在案例数据上完成 %d 项分析（%s）：%s；全部数字由确定性脚本计算、"
                        "可据 statistics.json 复算。" % (
                            len(results), ", ".join(types), "；".join(present)))
    else:
        task_summary = ("本案例未产出可分析结果：输入中没有可分析的数值或分类变量，"
                        "已在 limitations 中说明，未编造任何数字。")

    result = {
        "case_id": case_id,
        "task_summary": task_summary,
        "results": results,
        "data_quality": data_quality,
        "status": status,
        "limitations": limitations,
        "uncertainty": uncertainty,
        "sources": _collect_sources(audit_report, results),
        "change_records": (cleaning.get("rules") or []),
    }
    # ensure every contract field exists (unknown -> null) so none is forgotten
    for fld in contract_fields:
        result.setdefault(fld, None)
    # For contract fields we could not fill at the top level, explain precisely:
    # per-task fields live inside results[]; anything else is honestly null.
    PER_TASK = {"question", "method", "column", "group", "pair", "target",
                "key_numbers", "effect_size", "confidence_interval",
                "interpretation", "assumptions", "posthoc", "evidence",
                "data_quality", "uncertainty"}
    for fld in contract_fields:
        if result.get(fld) is None:
            if fld in PER_TASK:
                if fld == "data_quality" or fld == "uncertainty":
                    limitations.append(
                        "output_contract 字段 `%s` 已单独填充于同名顶层字段。" % fld)
                else:
                    limitations.append(
                        "output_contract 字段 `%s` 为逐任务字段，见 results[] "
                        "中每个结果卡的 `%s`。" % (fld, fld))
            else:
                limitations.append(
                    "output_contract 字段 `%s` 无法由脚本自动填充，已置 null 并在此说明。" % fld)

    with open(os.path.join(args.out, "result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)

    write_final_report(os.path.join(args.out, "final_report.md"), case_id,
                       results, data_quality, limitations, uncertainty, status)

    print(json.dumps({"status": "ok", "case_id": case_id, "results": len(results),
                      "failed": n_failed, "status_field": status,
                      "out": args.out}, ensure_ascii=False))


def _collect_sources(audit_report, results):
    srcs = []
    for rec in (audit_report or {}).get("files", []):
        if rec.get("path"):
            srcs.append(rec["path"])
    for c in results:
        ev = c.get("evidence") or {}
        if ev.get("figure"):
            srcs.append(ev["figure"])
    # de-dup preserving order
    seen = set()
    out = []
    for s in srcs:
        if s not in seen:
            seen.add(s); out.append(s)
    return out


if __name__ == "__main__":
    main()
