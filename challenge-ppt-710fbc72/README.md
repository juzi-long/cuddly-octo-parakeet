# 学术 PPT 模板与格式适配（ppt-710fbc72）

这是 Agentic Science Playground 题目 `ppt-710fbc72` 的可复跑 Skill。

可从论文生成学术演示，也可将原始 PPT 内容适配到指定模板；输出保留可编辑文本、逐页证据和讲稿备注。

- 入口说明：`SKILL.md`
- 运行入口：`scripts/run.py`（兼容入口，实际实现为 `scripts/run_presentation.py`）
- 说明材料：`SUBMISSION.md`、`USAGE.md`
- 脚本与检查：`scripts/`
- 结构资源：`config/`、`schema/`
- 最小示例：`examples/input/`

```bash
python scripts/run.py --input /input --output /app/output
```

提交包只包含 UTF-8 文本脚本和说明，不包含正式案例答案或二进制演示文件。
