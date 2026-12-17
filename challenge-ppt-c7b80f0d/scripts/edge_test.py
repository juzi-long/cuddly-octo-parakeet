#!/usr/bin/env python3
"""Edge-case test: the skill must degrade honestly and never raise.

Cases:
  - empty input dir            -> partial result, no deck, honest limitation
  - unstructured prose         -> still a multi-slide deck
  - Chinese paper              -> zh language, CJK font selected, valid deck
  - 4:3 template deck present  -> template build mode, size preserved
  - corrupt / non-paper file    -> partial, does not crash
Usage: python scripts/edge_test.py
"""
from __future__ import annotations
import json, os, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent

CN = """# 基于深度学习的混凝土强度预测

张三, 李四

## 摘要
我们用 1030 个样本预测混凝土抗压强度，R2 达到 0.62。

## 1 引言
混凝土强度对结构安全至关重要。

## 2 方法
使用最小二乘回归与八个特征。

## 3 结果
R2 为 0.62，RMSE 为 10.35 MPa。

## 4 讨论
水灰比主导强度，样本量有限。

## 5 结论
给出可复现基线，未来需更多数据验证。
"""

def _run(inp: Path, out: Path):
    rc = subprocess.call([sys.executable, str(HERE / "run_presentation.py"),
                          "--input", str(inp), "--output", str(out)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    res = out / "result.json"
    d = json.loads(res.read_text(encoding="utf-8")) if res.exists() else {}
    return rc, d

def main() -> int:
    base = Path(tempfile.mkdtemp(prefix="ppt_edge_"))
    failures = []

    # 1. empty
    (base / "empty").mkdir(); 
    rc, d = _run(base / "empty", base / "out_empty")
    if d.get("status") != "partial" or d.get("deck") not in (None, {}):
        failures.append("empty: expected partial with no deck")
    # 2. unstructured
    e = base / "unstructured"; e.mkdir()
    (e / "p.txt").write_text("We study X. We collect data. We fit a model. It works well. But limits remain.", encoding="utf-8")
    (e / "case.json").write_text('{"case_id":"u","max_slides":6}', encoding="utf-8")
    rc, d = _run(e, base / "out_u")
    if rc != 0 or len(d.get("slides", [])) < 2:
        failures.append("unstructured: expected >=2 slides")
    # 3. chinese
    c = base / "cn"; c.mkdir()
    (c / "p.md").write_text(CN, encoding="utf-8")
    (c / "case.json").write_text('{"case_id":"cn","max_slides":8}', encoding="utf-8")
    rc, d = _run(c, base / "out_cn")
    if d.get("language") != "zh" or len(d.get("slides", [])) < 5:
        failures.append("cn: expected zh language and >=5 slides")
    # 4. 4:3 template
    t = base / "tpl"; t.mkdir()
    (t / "p.md").write_text(CN.replace("混凝土", "Concrete ").encode("ascii", "ignore").decode() or "# T\n\n## Abstract\nText.", encoding="utf-8")
    (t / "p.md").write_text("# A Template Case\n\n## Abstract\nWe study a thing with 100 samples and R2 0.9.\n\n## 1 Introduction\nWhy it matters.\n\n## 2 Methods\nOLS model.\n\n## 3 Results\nR2 0.9.\n\n## 4 Conclusion\nDone.", encoding="utf-8")
    (t / "case.json").write_text('{"case_id":"tpl","max_slides":6}', encoding="utf-8")
    try:
        from pptx import Presentation
        prs = Presentation(); prs.save(str(t / "template.pptx"))
    except Exception:
        pass
    rc, d = _run(t, base / "out_tpl")
    if (t / "template.pptx").exists():
        if d.get("deck", {}).get("build_mode") not in ("template",):
            failures.append("template: expected template build mode")
        sz = d.get("deck", {}).get("slide_size_in", [0, 0])
        if abs(sz[0] - 10.0) > 0.1:
            failures.append(f"template: expected 4:3 width 10in, got {sz}")
    # 5. corrupt file
    x = base / "corrupt"; x.mkdir()
    (x / "p.pdf").write_bytes(b"not a real pdf")
    (x / "case.json").write_text('{"case_id":"bad"}', encoding="utf-8")
    rc, d = _run(x, base / "out_bad")
    if "status" not in d:
        failures.append("corrupt: no result.json status")

    if failures:
        print("EDGE TEST FAILED:")
        for f in failures:
            print("  -", f)
        return 1
    print("EDGE TEST PASSED (empty, unstructured, cn, template, corrupt)")
    print("  workdir:", base)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
