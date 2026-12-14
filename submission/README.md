# scientific-data-cleaning

科研表格数据的可复核清洗 Skill。面向 `/input/case.json` + `/input/task.md` 的 Harbor 案例，输出 `/app/output/result.json` 以及可逐条追踪的清洗证据。

## 快速开始

```bash
SKILL_DIR="${SKILL_DIR:-/skills/weekly-skill}"

# 1) 读取案例契约
python3 "$SKILL_DIR/scripts/inspect_case.py" \
  --case /input/case.json --task /input/task.md --input /input \
  --out /app/work/case_brief.json

# 2) 原始快照
python3 "$SKILL_DIR/scripts/clean_case.py" snapshot \
  --case /input/case.json --input /input --out /app/output

# 3) 清洗
python3 "$SKILL_DIR/scripts/clean_case.py" run \
  --case /input/case.json --task /input/task.md --input /input \
  --out /app/output --work /app/work

# 4) 自检（必须 ok: true）
python3 "$SKILL_DIR/scripts/verify_outputs.py" \
  --case /input/case.json --output /app/output
```

## 输出

- `/app/output/result.json`：合同字段 + 分析结果 + 质量证据 + 异常/不确定性
- `/app/output/cleaned_tables/*.csv` / `*.json`
- `/app/output/quality_report.json`
- `/app/output/change_log.json`
- `/app/output/rules_applied.json`
- `/app/output/raw_snapshot.json`
- `/app/output/cross_table_alignment.json`（多表主键对齐报告；不静默合并）

## 设计原则

1. **先读字典和工单**，再处理数据。
2. **不插补**：缺失、未检测、低于检出限、录入缺失、真值 0 分开处理。
3. **异常只标记**：除非工单明确要求，否则保留原值。
4. **单位换算可逆**：记录原值、原单位、换算系数、目标单位。
5. **报告零漂移**：质量报告与清洗表由同一份结果生成，`verify_outputs.py` 复算。
6. **异常透明**：空表、全缺失、乱码、单位不明、主键冲突、文件损坏都写进 `uncertainty`。

## 文件说明

| 文件 | 用途 |
| --- | --- |
| `SKILL.md` | Skill 主体（给 Agent 的完整指令） |
| `scripts/inspect_case.py` | 读取 case 契约、表、字典、规则 |
| `scripts/clean_case.py` | 确定性清洗、报告、结果生成 |
| `scripts/verify_outputs.py` | 合同字段与质量报告零漂移自检 |
| `references/cleaning_rules.md` | 缺失/异常/重复/单位/格式的判断表 |
| `references/data_dictionary_template.md` | 数据字典模板 |
| `references/output_contract.md` | `result.json` 合同约定 |
| `examples/example_case.json` | 示意输入（非正式案例） |
| `examples/example_result.json` | 示意输出（非正式案例） |

## 依赖与限制

- Python 3.10+ 标准库；`openpyxl` 可选，只有需要直接读 `.xlsx` 时才用。
- 只处理表格型数据；不负责统计建模、假设检验、出版级图表、数据库运维或论文写作。
- 不承诺修复原始信息缺失，也不承诺替领域专家判断异常值的科学含义。
