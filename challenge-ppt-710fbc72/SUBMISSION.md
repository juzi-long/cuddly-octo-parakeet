# SUBMISSION — 学术 PPT 模板与格式适配（ppt-710fbc72）

## 好任务

科研人员把论文做成学术汇报时，最常见的失败不是"没有 PPT"，而是 PPT 不可进入真实流程：论文段落被整段粘进默认模板，母版与版式根本没有继承；文本溢出就压字号；图表被拉伸变形；图号与正文引用错位；导出 PDF 后字体被替换、图片丢失。本题要求一个可被 Agent 调用的 Skill，在固定案例上稳定产出**真正继承模板、证据可追溯、可编辑可复核**的学术演示文稿，并且过程可被他人复跑。这值得做，因为它把"看起来像 PPT"变成"可进入科研流程的 PPT"，且每一步都可机器验证。

## 好作品

**academic-ppt-template-adaptation** 是一个脚本优先的 Skill：

- `SKILL.md` — 用途、输入输出契约、异常处理表、自查清单。
- `scripts/build_deck.py` — 案例级主流程：读 `/input/case.json` + `task.md`，定位组织方模板（缺失则如实 `status: partial`，绝不伪造），从模板复制母版/版式/主题后仅删除样例页，逐页从真实版式 `add_slide`，把计划内容写进**正确的占位符**（标题进 title/CENTER_TITLE；正文绝不覆盖标题——在 XML 元素级比较；DATE/FOOTER/SLIDE_NUMBER 占位符不作正文用），图表等比放入 picture/content 占位符，输出 `result.json`（含 `case_id` 与全部 `output_contract` 字段）、`evidence_map.json`、逐页 ledger、预览 PNG。
- `scripts/pptx_tools.py` — 模板解析（母版/版式/占位符/主题字体色）、建册、逐页 inspect、溢出/字号下限/越界检查（CJK 全角宽度模型，估算行数）、matplotlib 几何渲染（自动注册 CJK 字体）、结构 diff。所有写操作经临时文件原子替换。
- `scripts/evidence_map.py` — 确定性正则提取 Figure/Table/Section/引用/页码定位符，逐页核对是否存在于源文本；页上出现而源中不存在的数字列入 `unverified_numbers`；给出未引用图表的覆盖报告。
- `scripts/export_pdf.py` — 有 LibreOffice 时产出真实 PDF 并用 PyMuPDF 记录 PDF 内实际字体；没有时在 `render_report.json` 里如实写 `pdf: null` 与原因，绝不伪造 PDF。
- `scripts/make_template.py` — 生成自测模板。
- `references/plan_schema.md` — 滑页计划 JSON 的字段与规则。
- `examples/demo_case/` — 最小调用示例（明确标注为示例）。

**调用方式**：`python scripts/build_deck.py --input /input --output /app/output --case-id $CASE_ID`，可选 `--plan plan.json`。推荐流程：Agent 先读真实论文文本，按 plan_schema 写每页 claim/bullets/evidence/notes，再运行脚本，最后按 `result.json` 的 checks/evidence 修正计划重跑。字号低于下限（正文 12pt/标题 20pt）时拆页或删减，而不是压字号。

**适用条件**：Python 3.10+，`python-pptx`、`PyMuPDF`、`matplotlib`、`Pillow`（可选 LibreOffice 用于真实 PDF）。

## 好效果

与基础 Agent 相比，本 Skill 的差异点全部是**可机器核验**的：

1. **模板真实继承**：deck 由模板文件复制而来，slide→layout→master 链真实存在，`pptx_tools.py info/inspect` 可逐页核验；基础 Agent 常见的"默认模板+粘贴"在本流程中不可能发生（没有模板时直接 `partial`）。
2. **占位符纪律**：标题/正文各归其位（XML 元素级判断），修复了 python-pptx 迭代器对象同一性陷阱（`p is not title_ph` 失效导致的标题被覆盖 bug，已用 `p._element is not title_ph._element` 修复并有端到端验证）。
3. **溢出可解释**：CJK 感知宽度模型的 `fill_ratio` 与字号下限硬检查，ERROR 级问题使 `status: partial`，不允许压字号过关。
4. **证据可追溯**：每页 locator 带源文引文与 `in_source` 标记；未证实数字显式列出；自测中甚至把封面年份 `2026` 正确标为 `unverified`。
5. **诚实渲染**：有 LibreOffice 出真 PDF 并记录字体；没有时记录原因，预览为真实坐标几何渲染。

公平对照由平台以相同输入对基础 Agent 与加载本 Skill 的 Agent 运行；本提交不伪造对照分数。质量增益的机制在上述 1–5：模板继承、占位符纪律、溢出与字号检查、证据核对、诚实渲染，每一项都对应基础 Agent 的一个典型失败模式。

## 限制

- matplotlib 预览是几何近似，不是 PowerPoint 逐像素渲染；权威导出以 LibreOffice PDF 为准（环境没有时如实记录）。
- 证据核对是词法级（定位符与数字是否在源中出现），语义忠实性由写计划的 Agent 对真实论文负责。
- 图表适配为等比缩放置中，不做裁切。
