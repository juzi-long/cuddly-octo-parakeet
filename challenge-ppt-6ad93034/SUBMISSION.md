# Paper to Academic Presentation Skill

## 好任务

把一篇连续叙述的科研材料变成一份能讲、能核验、可编辑、并按组织方冻结的模板与页数
约束成稿的学术 PPT，是科研汇报里高频但极易走样的工作。真实难点不在“生成页面”，而
在于：主线与论文贡献一致、每页内容都能回溯到论文的图/表/章节/原句、关键数字单位不
被搬运改写、在给定母版里排得下讲得通、导出 PDF 后版式不塌。平台用“真实可编辑模板 +
起始 deck + 固定听众/时长/页数 + 完整来源与不确定性规则”的固定案例来测这件事，所以
它必须用可执行 Skill 去约束流程，并用实际产物（可编辑 PPTX、PDF 导出、页级证据、合规
检查）而不是文字自述来检验。

## 好作品

入口是 `SKILL.md`，执行端点是 `scripts/run_presentation.py`，一条命令跑完全链路：

- `discover_inputs`：读 `case.json`、`task.md`、`material.json`、
  `artifacts/slide-workorder.json`、`output_contract.json`，解析主论文、目标模板与
  起始 deck。
- `paper_extract.py`：把 PDF/Markdown/文本/表格解析成分节、带页码句子、图表题注与
  编号、数值主张；PDF 用 PyMuPDF、回退 pypdf；**位图题注绑定 + 矢量图渲染成 PNG**，
  让图表真实进入页面而不是被略过。
- `outline_plan.py`：页级主线（封面→大纲→问题→方法→结果→讨论→局限→结论），一页
  一个主张；**尊重工作单里的精确页数**——超了就按优先级裁剪，不够就用有据可依的页面
  （关键图表页、量化概览、背景、更细结果、方法细节）补足，绝不用空洞填充。
- 来源保留：工作单 `must_preserve` 的数字与图表引用若被规划遗漏，会从原文句子里
  重新绑定到结果页并复核。
- `layout.py`：一份几何规格（英寸 + 像素）同时驱动成品与预览。
- `build_pptx.py` / `pptx_stdlib.py`：生成可编辑 PPTX。有模板时**填充真实
  标题/正文/图片占位符并继承母版尺寸与主题字体**（4:3 母版出 4:3 成稿）；无模板时
  用干净 16:9。无 `python-pptx` 时纯标准库 OOXML 写入器仍产出可编辑 deck 与备注。
- `preview_render.py` + PDF 导出：始终产出非空逐页 PNG 预览与联系表；有 LibreOffice
  走真渲染 PDF，没有就用 Pillow 把逐页预览合成为**真实多页 PDF**（诚实标注为
  版面忠实、非字体级渲染）。文本溢出计入质量检查并强制 `partial`。
- `compliance_checks`：结构化给出 `slide_count / deck_editable /
  template_inherited / export_pdf / evidence_map / speaker_notes / text_overflow /
  nonblank_previews / source_preservation` 的通过情况。

产物：**`presentation.pptx`（题目要求的规范文件名，另存一份 case 命名副本）**；
`rendered/export.pdf` + 逐页预览；`result.json`（`case_id` + 全部 `output_contract`
字段 `editable_source/export_artifact/content_map/compliance_checks/exceptions` +
状态/来源/不确定性/变更记录）；`evidence_map.json`、`content_map`、`speaker_notes.json`、
`plan.json`（含每页时长预算）、`change_log.json`、`REPORT.md`。讲稿备注分 **Notes**
（为何重要、强调点、预判提问）与 **Sources**（章节/页码 + 支撑原句），不重复页面文字。

适用：输入是可识别的论文/材料，且有听众/页数/模板约束，产出为可编辑演示 + PDF。不
适用：需要自行判定科学结论真伪、需要原论文未提供的测量、或要求把示意图当实验数据——
这些会标为 `partial` 并写明限制，而不是补造数据。

## 好效果

本作品把“可复核”做成可执行检查，而不是提示词口号：

- `workorder_test.py`：构造真实 4:3 母版 + 起始 deck + `slide-workorder.json`
  （精确页数、must_preserve），断言：页数精确命中（既测“补足到 8 页”也测“裁剪到
  4 页”）、`presentation.pptx` 存在且可编辑、PDF 页数与 deck 一致、7 个契约字段
  全部非空、模板尺寸被继承、must_preserve 数字/引用全部保留、`compliance_checks` 全 ok。
- `smoke_test.py`：跑完整链路并断言 `case_id`、`status`、可编辑性、页数、证据映射、
  讲稿、预览、无未处理异常。
- `edge_test.py`：空输入（诚实退化为 partial）、无分节散文、中文论文、4:3 模板、
  损坏 PDF 均不崩溃且状态诚实。
- `contract_test.py`：`output_contract` 字段名未知时按语义回填，未知键置 null 并列出。
- `validate_submission.py`：按 Harbor 文本资源限制（≤50 文件、单文件≤500KB、
  总计≤2MB、无软链）与凭证扫描校验提交包。

本仓库还修复了一个只在“PDF 含内嵌位图”分支才会触发的提取期崩溃（`paper_extract.py`
里错误的 `_re` 前缀），使科研论文 PDF 走图表绑定路径时可靠提取，而不是静默失败。这些
都是本机自测，**不是平台评分，也不是官方白板对照**；本仓库不含正式案例答案、账号凭证
或虚构分数。

## 复跑

```bash
python scripts/run_presentation.py --input ./examples/input --output ./examples/output
python scripts/workorder_test.py && python scripts/smoke_test.py && python scripts/edge_test.py && python scripts/contract_test.py
python scripts/validate_submission.py .
```

## v2.1.0 变更（本轮，针对"完整性与严谨性"）

1. **审计轨迹落实到本次运行**：`change_log` 记录规划（页数/句数/图表数/数值主张数与精确页数约束）、
   每一条 planner 警告、must_preserve 逐项复核（`5/5 present`）、模板与占位符回退、渲染与 PDF 校验、
   证据覆盖率；`uncertainty` 在有真实不确定性时给出条目（占位符回退数、幻灯片尺寸非 16:9、
   must_preserve 缺失项、空白预览页、几何预览替代渲染），不再只有一条 fallback。
2. **证据覆盖补齐**：封面/目录页也给出可定位来源（标题、作者与章节标题），`evidence_map` 不再有
   空证据页（示例从 8/10 提升到 10/10），`compliance_checks.evidence_map` 照旧通过。
3. **版式与溯源上页**：内容页带小标签（MOTIVATION / PRIOR WORK / METHOD / RESULTS / …）与可见
   `Source: 章节 p.页码` 页脚；方法页可挂工作流图；论文有「相关工作/背景」章节时新增 Prior work 页。
4. **版本号**：`skill_version` 升为 `2.1.0`，结果信封 schema 不变。

## 复跑（v2.1.0）

```bash
python scripts/run_presentation.py --input ./examples/input --output ./examples/output
python scripts/smoke_test.py && python scripts/workorder_test.py && python scripts/edge_test.py && python scripts/contract_test.py
python scripts/validate_submission.py .
```
