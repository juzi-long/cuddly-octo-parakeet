# `result.json` 与 `output_contract` 约定

## 1. 最高优先级

`/input/case.json` 里的 `output_contract` 是唯一权威。它可能是：

- 字段名列表：`["cleaned_table", "quality_report", "change_log"]`
- 字段说明对象：`{"cleaned_table": "rows after cleaning", "quality_report": "..."}`
- JSON Schema 风格：`{"type":"object","properties":{...},"required":[...]}`

无论哪种形式，最终 `/app/output/result.json` 必须包含 **每一个字段名**。缺什么就写 `null` 并写原因，不能改名、不能省略。

## 2. 通用输出文件

| 文件 | 必需 | 内容 |
| --- | --- | --- |
| `/app/output/result.json` | 是 | 合同字段 + 分析结果 + 质量证据 + 异常说明 |
| `/app/output/quality_report.json` | 是 | 字段级质量报告，数字与清洗表一致 |
| `/app/output/change_log.json` | 是 | 逐条清洗动作：表/行/列/原值/新值/规则/原因 |
| `/app/output/rules_applied.json` | 是 | 规则清单与来源 |
| `/app/output/cleaned_tables/<name>.csv` | 是 | 清洗后的表（UTF-8 BOM，首列 `__row_id`） |
| `/app/output/cleaned_tables/<name>.json` | 否 | 同上，JSON 版 |
| `/app/output/raw_snapshot.json` | 是 | 输入文件路径、大小、sha256，不覆盖原文件 |

## 3. `result.json` 推荐骨架

```json
{
  "case_id": "case_xxx",
  "status": "ok",
  "output_contract": {},
  "contract_values": {},
  "analysis_result": {
    "tables": {
      "table_1": {"columns": [], "rows": [], "row_count": 0}
    },
    "summary": {}
  },
  "quality_evidence": {
    "quality_report": {},
    "change_log": [],
    "rules_applied": [],
    "raw_snapshot": []
  },
  "anomaly_notes": [],
  "uncertainty": [],
  "provenance": {}
}
```

## 4. 合同字段的常见映射

| 字段名（示例） | 建议内容 |
| --- | --- |
| `cleaned_table` / `cleaned_data` / `tables` | 清洗后的行（单表用列表，多表用字典） |
| `quality_report` / `report` | 完整质量报告 |
| `missing_values` / `missing_report` | 每列缺失计数、缺失率、原因分布 |
| `anomalies` / `outliers` | 异常记录列表（含保留动作） |
| `duplicates` / `duplicate_groups` | 重复组、保留行、丢弃行、理由 |
| `conversions` / `unit_conversions` | 单位/格式转换记录 |
| `change_log` / `changes` | 全量变更记录 |
| `rules_applied` / `rules` | 规则表与来源 |
| `summary` | 面向评审的简短结论（必须与报告数字一致） |
| `uncertainty` | 无法判断、单位不明、日期歧义等 |

## 5. 诚实状态

- `ok`：所有表可读、必需字段齐全、自检通过。
- `partial`：部分表或字段无法处理，但已有结果可用；必须在 `uncertainty` 说明缺什么。
- `blocked`：`case.json` 不可读或没有可处理的数据；不编造结果。
