# 数据字典模板

案例的 `case.json` 可能用不同键名；优先读取实际字段。推荐的数据字典结构：

```json
{
  "dictionary": [
    {
      "name": "SampleID",
      "aliases": ["sample_id", "Sample ID", "样品编号"],
      "type": "string",
      "description": "样品唯一标识",
      "primary_key": true,
      "missing_codes": ["", "NA", "-999"]
    },
    {
      "name": "Conc_mg_L",
      "aliases": ["Concentration", "浓度"],
      "type": "numeric",
      "unit": "mg/L",
      "target_unit": "mg/L",
      "min": 0,
      "max": 1000,
      "missing_codes": ["", "ND", "<LOD", "-999"]
    },
    {
      "name": "pH",
      "type": "numeric",
      "unit": "pH",
      "min": 0,
      "max": 14
    }
  ]
}
```

字段映射规则：

| 字典字段 | 用途 |
| --- | --- |
| `name` / `column` / `field` | 输出列名或匹配列名的键 |
| `aliases` / `synonyms` / `abbreviation` | 识别原始表头 |
| `type` | `numeric` / `date` / `string` |
| `unit` | 原始单位 |
| `target_unit` | 清洗后目标单位 |
| `min` / `max` / `valid_min` / `valid_max` | 物理上下限 |
| `missing_codes` / `null_codes` | 本列专用的缺失写法 |
| `primary_key` / `is_primary_key` / `key` | 去重主键 |

如果案例只给出字段说明文本，没有结构化字典：把每个字段的描述原样读入，并在 `uncertainty` 中写明“字典为非结构化文本，字段语义按原文解释”。
