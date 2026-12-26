---
name: scientific-data-cleaning
description: "Use when a research task supplies /input/case.json and task.md and asks for cleaning, auditing, or quality reporting of tabular scientific data. Handles missing/sentinel values, outliers, duplicate records, encoding and unit conversion, and produces /app/output/result.json with every output_contract field plus reproducible evidence. Trigger on: 科研数据清洗, scientific data cleaning, data quality audit, 缺失值/异常值/重复记录处理, 单位换算, 数据质量报告."
---

# 科研数据清洗与处理 Skill

## 0. 这个 Skill 解决什么

把一份“脏”的科研表格转成**可下游统计、可逐字段复核、可复跑**的清洗结果：

- 先读数据字典、字段语义和任务约束，再动数据。
- 只做清洗，不做统计建模、假设检验、图表美化、数据库运维或实验设计。
- 不猜测、不静默修改、不编造缺失的科学数据。
- 每个输出数字都能从清洗后的表复算出来；质量报告与结果表零漂移。

## 1. 运行位置与输入

Harbor 环境中的固定路径：

| 路径 | 用途 |
| --- | --- |
| `/input/case.json` | 案例契约：`case_id`、`output_contract`、数据字典、规则、数据表引用或内联内容 |
| `/input/task.md` | 本案例的具体清洗工单与验收说明 |
| `/input/` 下其他文件 | 案例材料（CSV/TSV/JSON/文本等）；以实际列出的文件为准 |
| `/skills/weekly-skill/` | 本 Skill 的安装目录；脚本和 references 都在这里 |
| `/app/work/` | 中间结果、脚本副本、日志 |
| `/app/output/` | 最终交付：`result.json`、清洗表、质量报告、变更记录 |

**开始前必须做的一件事**：完整读 `/input/case.json` 与 `/input/task.md`，并列出 `/input/` 实际文件；不要根据题目标签假设内容，不要假设 `case.json` 的具体 schema。若文件不存在或读不出，按“异常处理”记录，不伪造。

如果 `/input/` 或 `/skills/weekly-skill/references/` 中出现 `interface-example`、`execution-contract`、`resources.yaml` 等平台提供的文件，**先读它们**；它们描述本案例的真实字段契约，优先级高于本文件里的通用模板。`resources.yaml` 列出平台实际提供的材料（PDF/数据/工具），以实际文件为准。

## 2. 不可违反的硬规则

1. **合同字段一字不差**：`output_contract` 里的每个字段名都必须出现在 `/app/output/result.json`，缺失时显式写 `null` 并说明原因，不能省略、不能改名。
2. **保留原始值**：原文件不覆盖、不删除；清洗表保留 `原始值`/审计列，或在 `change_log.json` 中逐条记录“行号、列名、原值、新值、规则、原因”。
3. **不插补**：不按均值/中位数/回归/近邻填补缺失，不推断总体统计量；缺失、未检测、低于检出限、录入缺失、真值 0 必须分开标记。
4. **异常只标记不擅自删除**：除非 `task.md` 的工单明确要求剔除或盖帽；否则保留原值并写入 `anomalies`，说明依据（物理上下限/字典规则/稳健分布诊断）。
5. **单位换算可逆**：先记录原单位与原值，再换算到目标单位；换算系数和映射写入 `rules_applied.json`。无法识别的单位不得猜，标 `uncertainty`。
6. **报告数字必须来自结果表**：质量报告的缺失率、行数、异常数、重复组、转换数必须由同一份清洗结果计算；交付前运行 `verify_outputs.py` 做零漂移校验。
7. **失败要如实说明**：空表、全列缺失、编码乱码、主键冲突、文件损坏、权限不足，分别记录状态；部分完成标 `partial`，不要假装 `ok`。

## 3. 五类处理的字段级策略

### 3.1 缺失值

识别并按原因分类，不填补：

| 原始写法（示例） | 分类 | 清洗值 |
| --- | --- | --- |
| 空串、空格、`NA`、`N/A`、`null`、`None`、`未测` | `not_measured` / `blank` | `null` |
| `ND`、`n.d.`、`not detected`、`未检出` | `below_lod` | `null` |
| `<LOD`、`<DL`、`below detection limit` | `below_lod` | `null` |
| `-999`、`-9999`、`-1e9` 等哨兵值 | `sentinel_missing` | `null` |
| `0`、`0.0` | 真值 0（不是缺失） | `0` |

每列输出：`missing_count`、`missing_rate`、按原因计数。若字典给出 `missing_codes`，优先使用字典定义。

### 3.2 异常值

1. 优先用字典/工单给出的物理范围（`min`/`max`、`valid_min`/`valid_max`）判 `physical_bound`。
2. 没有范围时，用稳健统计诊断：中位数 ± 3.5×MAD（MAD 为 0 时改用 IQR 1.5 倍），只标记 `distribution_outlier`。
3. 负浓度、负计数等物理不可能值标 `impossible_negative`。
4. 默认动作是 `retained`（保留并标记）；只有工单明确写“剔除/盖帽”才改值，并记录。
5. 每条异常写明：表、行号、列、原值、判据、动作、依据来源。

### 3.3 重复记录

1. 主键优先取字典/工单中的 `primary_key`、`key`、`sample_id`、`sample`、`subject_id`、`timestamp`、`time` 等字段。
2. 主键先做规范化再比较：Unicode NFKC、去首尾空格、压缩连续空格、统一大小写、统一连字符/下划线、统一单位写法。
3. 保留策略按工单：`keep first` / `keep last` / `keep most complete`；没有写明时用“非空字段最多 → 时间最新 → 原始顺序第一条”。
4. 不合并同组内冲突的测量值；冲突写入 `duplicate_conflicts` 和 `uncertainty`。
5. 记录每组：规范化键、保留行、丢弃行、保留理由、原行号。
6. 多张表共享主键时，额外生成 `cross_table_alignment.json`，报告键交集/差集；**除非工单明确要求合并，否则不静默跨表合并**。

### 3.4 格式与单位转换

- 编码：UTF-8/GB18030/CP1252 等按可打印率和 BOM 选择；常见 mojibake（`Ã`、`Â`、`â€`、`ï¿½`）先尝试 Latin-1→UTF-8 修复，修复不了就标 `encoding_unresolved`。
- 分隔符：逗号/制表符/分号/竖线按表头计数选择，保留原始分隔符记录。
- 数值：千分位逗号、科学计数法（`1.2e-3`、`1.2×10^3`）、Unicode 负号、全角数字、百分号都要能解析；解析失败记 `numeric_parse_error`，不猜值。
- 日期：保留原值，同时输出 ISO 8601（`YYYY-MM-DD` 或带时区 `...T...+08:00`）；歧义日期（如 03/04/2024）记录 `date_ambiguous`。
- 单位：按字典/工单的目标单位换算；质量浓度中 `mg/L` 与 `μg/mL` 等价；换算系数写入映射表。有效位不静默截断，原值和精度都保留。

### 3.5 数据质量报告

必须包含字段级清单：

- 每表：`rows_in`、`rows_out`、`columns`、`row_count_check`。
- 每列：`missing_count`、`missing_rate`、`missing_reasons`、`anomaly_count`、`conversion_count`、`parse_errors`。
- 重复：`duplicate_groups`、`duplicate_rows_removed`、`duplicate_conflicts`。
- 转换：`unit_conversions`、`format_conversions`、`encoding_repairs`。
- 一致性：`consistency_check.passed = true` 且 `report_equals_table = true`，并写出复算公式/校验命令。

## 4. 执行流程（按顺序）

先解析 Skill 目录（兼容 `/skills/weekly-skill` 和本地目录）：

```bash
SKILL_DIR="${SKILL_DIR:-/skills/weekly-skill}"
if [ ! -d "$SKILL_DIR/scripts" ]; then
  SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/.." && pwd)"
fi
```

1. **契约检查**
   ```bash
   python3 "$SKILL_DIR/scripts/inspect_case.py" \
     --case /input/case.json --task /input/task.md --input /input \
     --out /app/work/case_brief.json
   ```
   读取 `/app/work/case_brief.json`，确认：`case_id`、`output_contract` 字段清单、实际表文件、字典字段、规则/工单。若 `case_brief.json` 显示 `status=partial`，先按异常处理补读或记录，再继续。
2. **原始快照**
   ```bash
   python3 "$SKILL_DIR/scripts/clean_case.py" snapshot \
     --case /input/case.json --input /input --out /app/output
   ```
   生成 `raw_snapshot.json`（文件路径、大小、sha256），不改原文件。
3. **正式清洗**
   ```bash
   python3 "$SKILL_DIR/scripts/clean_case.py" run \
     --case /input/case.json --task /input/task.md --input /input \
     --out /app/output --work /app/work
   ```
   生成清洗表、`quality_report.json`、`change_log.json`、`rules_applied.json`、`result.json`。
4. **逐项核对 `result.json`**
   - 打开 `/app/output/result.json`，对照 `case_brief.json` 的 `output_contract_fields`，确认字段齐全。
   - 若 `result.json` 有 `null` 的合同字段，查明是“案例本来无此项”还是“解析失败”；前者在 `uncertainty` 写明，后者修脚本重跑。
5. **零漂移自检**
   ```bash
   python3 "$SKILL_DIR/scripts/verify_outputs.py" \
     --case /input/case.json --output /app/output
   ```
   必须 `ok: true`。若失败，按 `checks` 中的 `fixes` 修表或修报告，重复第 3-4 步。
6. **交付前最后检查**
   - `/app/output/result.json` 存在、是合法 JSON、含 `case_id`。
   - `quality_report.json` 的行数/缺失数/异常数与清洗表一致。
   - `change_log.json` 能逐条回溯到原文件行号。
   - 空表/全缺失列/无法解释项都在 `uncertainty` 或 `anomaly_notes` 中写明。

## 5. `result.json` 的推荐结构

`output_contract` 可能定义不同字段；以实际 `case.json` 为准。推荐同时保留以下通用结构，方便评审：

```json
{
  "case_id": "从 case.json 读取",
  "status": "ok | partial | blocked",
  "output_contract": {},
  "contract_values": {},
  "analysis_result": {
    "tables": {"<table_name>": {"columns": [], "rows": [], "row_count": 0}},
    "summary": {}
  },
  "quality_evidence": {
    "quality_report": {},
    "change_log": [],
    "rules_applied": [],
    "raw_snapshot": {}
  },
  "anomaly_notes": [],
  "uncertainty": [],
  "provenance": {"skill": "scientific-data-cleaning", "input_sha256": {}}
}
```

并且把 `output_contract` 的每个字段同时放到顶层（缺失显式 `null`）——评审和下游可能只读顶层字段。

## 6. 最小调用示例（仅为示例，不是正式案例答案）

见 `examples/example_case.json` 与 `examples/example_result.json`。示意输入包含：

- 一列 `SampleID`（含大小写/空格不一致的近似重复）；
- 一列 `Conc_mg_L`（含 `-999`、`<LOD`、`1.2e3`、`mg/L` 与 `μg/mL` 混写）；
- 一列 `pH`（含 `14.8` 超物理上限）；
- 一列 `Date`（含 `2024/03/04` 与 `2024-03-05`）。

运行：

```bash
SKILL_DIR="${SKILL_DIR:-/skills/weekly-skill}"
python3 "$SKILL_DIR/scripts/clean_case.py" run \
  --case examples/example_case.json --input examples \
  --out examples/example_output --work /app/work
```

示意输出只用于说明接口；正式案例必须从 `/input/case.json` 真实运行。

## 7. 异常处理

| 情况 | 动作 | 输出 |
| --- | --- | --- |
| `/input/case.json` 不存在或坏 JSON | 标 `blocked`，不猜结构 | `result.json` 写 `status=blocked`、`error` |
| 表为空（0 行） | 保留表头，统计 0 行 | `quality_report` 记录 `empty_table` |
| 全列缺失 | 不填补，整列 `null` | `missing_rate=1.0`、`not_measured` 计数 |
| 编码乱码 | 尝试多编码；仍失败则原样保留并标 `encoding_unresolved` | `uncertainty` 条目 |
| 单位不明 | 不换算、不猜；保留原值 | `uncertainty` 条目 |
| 主键冲突/重复键有冲突值 | 按保留策略保留，冲突记录 | `duplicate_conflicts` |
| 文件损坏/权限不足 | 跳过该文件，其他文件继续 | `status=partial` |

## 8. 适用边界

- 适用：表格型科研数据（CSV/TSV/JSON/文本）、数据字典与规则清晰的清洗任务。
- 不适用：统计建模/假设检验、出版级图表美化、数据库运维/权限治理、实验方案设计、论文写作与投稿。
- 不承诺：能修复缺失的原始信息、能补齐未提供的单位、能替代领域专家确认异常值。

## 9. 版本与资源

- Skill 版本：1.1.0
- 脚本依赖：Python 3.10+ 标准库；如环境有 `openpyxl` 可读取 `.xlsx`，没有则明确报告。
- 规则与模板：`references/cleaning_rules.md`、`references/data_dictionary_template.md`、`references/output_contract.md`。

### 1.1.0 变更

- `result.json` 的 `uncertainty` 不再是空数组：现在由本次运行的真实结果派生——重复组（含"主键是推断的"提示）、重复组内冲突值、保留未删的异常值、缺失按原因计数、实际执行过的单位换算（可逆）、解析失败单元格，以及字典未给单位而未猜测的数值列。每条都指向具体的表/列/计数，可从 `quality_report.json`/`change_log.json` 复算。
- 原先 `uncertainty` 只在解析错误/歧义日期/无表时才写，普通案例恒为 `[]`（与 §3.3/§7 的"冲突/单位不明写入 uncertainty"要求不符）。
