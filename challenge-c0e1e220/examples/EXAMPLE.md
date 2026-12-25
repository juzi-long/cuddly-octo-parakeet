# Minimal call example (illustrative)

> 本文件内容为**示意**，所用数据是 10 行的合成玩具数据，输出为示例。
> 不包含、也不冒充任何正式案例的结果。

## Input

A case directory with `task.md`, `case.json` and one CSV file `tiny.csv`:

```
group,value_mg,note
A,1.2,ok
A,1.8,ok
A,,missing
B,2.1,ok
B,2.4,ok
B,2.0,ok
A,1.5,ok
A,1.6,ok
B,2.2,ok
A,1.5,ok
```

## Step 1 — audit

```bash
python3 $SKILL_DIR/scripts/audit.py --input /input --out /app/work/audit
cat /app/work/audit/audit_summary.md
```

Example (illustrative) output:

```
| column  | dtype | n_missing | ... |
| group   | categorical | 0 | ... |
| value_mg| numeric | 1 | ... |
```

## Step 2 — plan

Edit `/app/work/audit/plan.json` (the audit already suggested this plan):

```json
{"tasks": [
  {"id": "t1", "type": "describe", "columns": ["value_mg"], "question": ""},
  {"id": "t2", "type": "compare2", "group": "group",
   "groups": ["A", "B"], "columns": ["value_mg"], "question": ""}
], "seed": 20251214, "cleaning": {}}
```

## Step 3 — analyze + verify + assemble

```bash
python3 $SKILL_DIR/scripts/analyze.py --plan /app/work/audit/plan.json --audit /app/work/audit --out /app/output
python3 $SKILL_DIR/scripts/report.py  --audit /app/work/audit --out /app/output --work /app/work
python3 $SKILL_DIR/scripts/verify.py  --plan /app/work/audit/plan.json --audit /app/work/audit --out /app/output --work /app/work
```

Example (illustrative) snippet of `analysis_report.md`:

```
- method: Welch t-test (unequal variances; safe default)
- test: {"method": "welch_t", "t": -4.11, "df": 6.2, "p": 0.006, ...}
- effect: {"kind": "hedges_g", "g": -2.51, "ci95": [-4.56, -0.46], ...}
- zh: A vs B 在 value_mg 上：Welch t=-4.11, df=6.2, p=0.006；效应量 Hedges' g=-2.51（95% CI -4.56–-0.46）。统计显著且效应量大，证据支持存在该差异；是否具有实际意义需结合领域阈值判断。
```

## Step 4 — result.json (deterministic, no hand-typing)

```bash
python3 $SKILL_DIR/scripts/report.py --audit /app/work/audit --out /app/output --work /app/work
```

`report.py` writes `result.json` **directly from** `statistics.json` /
`cleaning_log.json` / `audit_report.json` — every contract field is filled,
numbers are copied (not retyped), and `verify.py` (V6) asserts each headline
number matches `statistics.json`. It also writes the human-readable
`final_report.md`. (The legacy `result_helper.py` only writes an empty skeleton
and is kept for compatibility.)
