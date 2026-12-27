# Academic Presentation Template Adaptation Skill

## 好任务

把一篇连续叙述的论文变成一份能讲、能核验、可编辑的学术 PPT，是科研汇报里高频但
容易走样的工作。真实难点不在“生成页面”，而在保证主线与论文贡献一致、每页内容都能
回溯到论文的图/表/章节/原句、数字单位不被搬运改写、并在给定模板里排得下讲得通。
平台用固定论文 + 模板 + 听众/时长/页数约束来测这件事，所以它适合用可执行 Skill 去
约束流程，也适合用实际产物（可编辑 PPTX、页级证据、渲染预览）而不是文字自述来检验。

## 好作品

入口是 `SKILL.md`，执行端点是 `scripts/run.py`（内部调用 `run_presentation.py`），一条命令即可跑完：

- `paper_extract.py`：把 PDF/Markdown/文本/表格解析成分节、带页码的句子、图表
  题注与编号、数值主张。PDF 用 PyMuPDF、回退 pypdf；**矢量图会被渲染成 PNG**，
  保证图表真实出现在页面而不是被略过。
- `outline_plan.py`：把论文重排成页级主线：封面 → 大纲 → 问题 → 方法 → 结果 →
  讨论 → 局限 → 结论，一页一个主张，按页数预算裁剪，要点取自真实句子并跨页去重。
- `layout.py`：一份几何规格（英寸 + 像素）同时驱动成品与预览，预览因此与真实版面
  同源，而不是另画的示意图。
- `build_pptx.py` / `pptx_stdlib.py`：生成可编辑 PPTX。有模板时**填充模板真实的
  标题/正文/图片占位符**并沿用其尺寸与主题字体；无模板时用干净的 16:9 版面。若评测
  环境没有 `python-pptx`，纯标准库 OOXML 写入器仍产出可编辑的 PPTX 与备注。
- `preview_render.py`：有 LibreOffice 时导出 PDF，并**始终**生成保证非空的逐页
  PNG 预览与联系表；对估计溢出的文本记为质量检查并强制 `partial`。

产物：可编辑 `<case>_presentation.pptx`；`rendered/` 预览与 PDF；`result.json`
（`case_id` + 全部 `output_contract` 字段 + 状态/来源/不确定性/变更记录）；
`evidence_map.json`（每页 claim 对应 `{section,page,quote}`）；`speaker_notes.json`；
`REPORT.md`。讲稿备注分 **Notes**（为何重要、强调点、预判提问）与 **Sources**
（章节/页码 + 支撑原句），不重复页面文字。

适用：输入是可识别的论文/材料并有听众/页数约束，产出为可编辑演示。不适用：需要
自行判定科学结论真伪、需要原论文未提供的测量，或要求把示意图当实验数据——这些
情况结果会标为 `partial` 并写明限制，而不是补造数据。

## 好效果

本作品把“可复核”做成可执行检查，而不是提示词口号：

- `smoke_test.py`：跑完整链路并断言 `case_id`、`status`、可编辑性、页数、
  证据映射非空、讲稿存在、预览已生成、无未处理异常。
- `edge_test.py`：空输入（诚实退化为 partial）、无分节散文、中文论文、4:3 模板、
  损坏 PDF 均不崩溃且状态诚实。
- `contract_test.py`：即使 `output_contract` 字段名未知，也会被记录并按语义回填，
  未知键置 null 并列出而非报错。
- `validate_submission.py`：按 Harbor 文本资源限制（≤50 文件、单文件≤500KB、
  总计≤2MB、无软链）与凭证扫描校验提交包。

本地已用合成的论文（Markdown 与带矢量图的 PDF）、中文样例、4:3 模板与多组边界
案例实跑通过（Iris/Concrete 式样例仅用作本机结构演练）。这些是本机自测，**不是
平台评分，也不是官方白板对照**；本仓库不含正式案例答案、账号凭证或虚构分数。

## 复跑

```bash
python scripts/run.py --input ./examples/input --output ./examples/output
python scripts/smoke_test.py && python scripts/edge_test.py && python scripts/contract_test.py
python scripts/validate_submission.py .
```


## 本轮升级（相对首版，针对"完整性与严谨性"）

1. **叙事骨架补齐**：新增「Prior work / 相关工作」页，主线更接近论文自身的论证结构；方法页可挂工作流图。
2. **结果多页**：一篇论文有多个发现时，Results 拆到最多两页，避免单页信息过载、证据被压缩。
3. **讲稿具体化**：每页备注给出与该页证据对应的讲解要点、需强调的关键数字/单位，以及一个"预判提问"，不再重复页面要点或写套话。
4. **证据上页**：内容页带板块小标签（MOTIVATION/METHOD/RESULTS/…）与可见的 `Source:` 页脚（论文小节 + 页码），把溯源直接放上幻灯片，而不只在附件里。
5. **模板保真**：有模板时填充其真实占位符、沿用尺寸与主题字体，并保留母版装饰（背景色条/装饰形状）——已用注入式母版装饰做了回环校验。

## 可核验的本机对照（同输入、非平台分）

`scripts/benchmark_compare.py` 在同一篇样例论文上比较"朴素段落切块基线"与"本 Skill"的结构性指标（可复跑）：

| 指标 | 朴素基线 | 本 Skill |
|---|---|---|
| 内容页带来源定位 | 0 | 7/7（证据覆盖 1.00）|
| 每页讲稿 | 0 | 9/9 |
| 渲染预览 | 0 | 9 |
| 可编辑 PPTX | 否 | 是 |

这是本机结构性自测，**不是平台评分，也不冒充官方白板**。

## v2.3.0 本轮升级（原始演示稿适配）

- 同时识别目标模板和待改的原始演示稿，可在 `case.json` 中显式指定路径；未指定时按文件名和 PPTX 母版/版式/内容特征推断角色。
- 从原始演示稿提取可编辑文本、嵌入图片和讲稿备注，并将能匹配的论文原句与页码补入逐页证据。
- 从目标模板读取主题配色，图片按原始宽高比放入版面；增加模板母版/版式继承检查。
- 按任务说明或 `slide_count` 解析精确页数；若证据不足以满足页数，结果标为 `partial` 并记录原因。
- 可用 LibreOffice/soffice 时核对真实 PDF 页数与渲染；不可用时明确输出几何预览及 `partial` 状态。
- 新增 `scripts/adaptation_test.py`，端到端覆盖“论文 + 原始 PPTX + 目标模板”场景。

最终版本已通过 `compileall`、`smoke_test.py`、`edge_test.py`、`contract_test.py`、`adaptation_test.py` 和 `validate_submission.py`。本机当前没有 LibreOffice/soffice，因此实际 Office 渲染仍需在具备该工具的环境验证。
