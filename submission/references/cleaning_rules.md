# 清洗规则参考（v1.0）

这个文件把 `SKILL.md` 里的规则展开成可执行的判断表。所有规则都遵守同一原则：**保留原值、记录动作、不静默修改**。

## 1. 缺失值分类

| 类别 | 典型写法 | 清洗值 | 是否参与统计 |
| --- | --- | --- | --- |
| `blank` | 空串、纯空格、null、None | `null` | 否 |
| `not_measured` | `NA`、`N/A`、`n.a.`、`未测`、`未测量`、`missing` | `null` | 否 |
| `below_lod` | `ND`、`n.d.`、`not detected`、`<LOD`、`<DL`、`BDL`、`未检出`、`低于检出限` | `null` | 否 |
| `sentinel_missing` | `-999`、`-9999`、`-1e9` 等仪器哨兵值 | `null` | 否 |
| `parse_error` | 数值列中出现 `1-2`、`约 5`、`abc` 等无法解析的文本 | `null` | 否，且必须写入 `parse_errors` |
| 真值 0 | `0`、`0.0`、`0e0` | `0` | 是 |

**禁止**：用列均值/中位数/众数/回归/近邻填补；把 `ND` 当成 0；把 `-999` 当真实值。

## 2. 异常判据

优先级从高到低：

1. 字典/工单明确给出的物理范围（`min`/`max`、`valid_min`/`valid_max`、`lower`/`upper`）。
2. 物理不可能值：浓度 `< 0`、计数 `< 0`、pH `< 0` 或 `> 14`（若字典另有规定，以字典为准）。
3. 稳健分布诊断：`|x - median| > 3.5 * MAD`，样本数至少 8；MAD 为 0 时用 IQR 1.5 倍。

默认动作 `retained`（保留原值并标记）。只有工单明确要求“剔除/删除/盖帽/替换”时才改变值，并在 `change_log` 记录旧值、新值和依据。

## 3. 重复记录

1. 主键来源：字典中的 `primary_key`/`is_primary_key`/`key`；工单中的“按 X 去重”；字段名匹配 `sample_id`、`sample`、`subject_id`、`timestamp`、`time`、`date`、`replicate_id`。
2. 键规范化：NFKC、去首尾空格、压缩连续空格、大小写折叠、统一 `-`/`_`、统一 `μg`/`µg`。
3. 保留策略：`keep first` / `keep last` / `keep most complete`；未写明用“非空字段最多 → 时间最新 → 原始顺序第一条”。
4. 冲突：同组同一列出现不同值，写入 `duplicate_conflicts`，不要用平均值合并。

## 4. 单位换算表

| 量纲 | 单位 | 换算到基准 |
| --- | --- | --- |
| 质量浓度 | `g/L` | ×1 |
| 质量浓度 | `mg/L` | ×1e-3 |
| 质量浓度 | `μg/mL` | ×1e-3（与 `mg/L` 等价） |
| 质量浓度 | `ng/mL` | ×1e-6 |
| 质量浓度 | `kg/m3` | ×1 |
| 摩尔浓度 | `M` | ×1 |
| 摩尔浓度 | `mM` | ×1e-3 |
| 摩尔浓度 | `μM` | ×1e-6 |
| 摩尔浓度 | `nM` | ×1e-9 |
| 质量 | `g` / `mg` / `μg` / `ng` / `kg` | ×1 / 1e-3 / 1e-6 / 1e-9 / 1e3 |
| 体积 | `L` / `mL` / `μL` | ×1 / 1e-3 / 1e-6 |

- 只做同量纲换算；跨量纲（如 `mg/L` → `mol/L`）没有分子量时禁止换算，必须标 `uncertainty`。
- 换算系数写入 `rules_applied.json` 和 `change_log.json`，保留原值。

## 5. 格式转换

- **编码**：按 BOM、UTF-8 严格解码成功率、可打印字符率、mojibake 评分选择编码；记录原始编码与最终编码。
- **分隔符**：逗号、制表符、分号、竖线按表头出现次数选择；记录分隔符。
- **数值**：去掉千分位逗号、全角空格、Unicode 负号；支持 `1.2e-3`、`1.2×10^3`、`1.2 x 10^3`；保留有效位。
- **日期**：优先 `YYYY-MM-DD`/`YYYY/MM/DD`/`YYYY年MM月DD日`；`MM/DD` 与 `DD/MM` 同时合法时标 `date_ambiguous`，不要静默选择。
- **文本**：NFKC、去零宽字符、修复常见 mojibake；修复失败的原文保留并标 `encoding_unresolved`。

## 6. 质量报告的最小字段

```json
{
  "tables": {
    "<table>": {
      "rows_in": 0,
      "rows_out": 0,
      "columns": [],
      "row_count_check": true,
      "duplicate_groups": 0,
      "duplicate_rows_removed": 0,
      "duplicate_conflicts": 0,
      "missing": {"<col>": {"missing_count": 0, "missing_rate": 0.0, "missing_reasons": {}, "total_count": 0}},
      "anomalies": 0,
      "conversions": 0,
      "parse_errors": 0,
      "report_equals_table": true,
      "status": "ok"
    }
  },
  "totals": {},
  "consistency_check": {"passed": true, "method": "counts recomputed from cleaned rows"}
}
```
