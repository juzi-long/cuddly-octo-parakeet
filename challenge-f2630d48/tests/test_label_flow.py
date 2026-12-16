#!/usr/bin/env python3
"""Self-contained regression tests for the label-repair Skill."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_fixture import draw

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "scripts" / "label_plan.py"
VERIFY = ROOT / "scripts" / "verify_labels.py"


def draw_fixture(base: Path, revised: bool = False) -> tuple[Path, Path]:
    input_dir = base / "input"
    input_dir.mkdir(parents=True)
    image = draw(False)
    source = input_dir / "original.png"
    image.save(source)
    output = base / "output"
    output.mkdir()
    target = output / "figure.png"
    draw(revised).save(target)
    shutil.copy2(ROOT / "examples" / "basic" / "case.json", input_dir / "case.json")
    shutil.copy2(ROOT / "examples" / "basic" / "input" / "task.md", input_dir / "task.md")
    shutil.copy2(ROOT / "examples" / "basic" / "input" / "terms.json", input_dir / "terms.json")
    shutil.copy2(ROOT / "examples" / "basic" / "input" / "font_rules.json", input_dir / "font_rules.json")
    return input_dir, output


def run_plan(input_dir: Path, work: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(PLAN), "--input", str(input_dir), "--output", str(work)],
        text=True, capture_output=True, encoding="utf-8", errors="replace",
    )


def run_verify(input_dir: Path, output: Path, plan: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(VERIFY), "--input", str(input_dir), "--output", str(output), "--plan", str(plan)],
        text=True, capture_output=True, encoding="utf-8", errors="replace",
    )


class LabelFlowTests(unittest.TestCase):
    def test_plan_and_verify_bilingual_fixture(self) -> None:
        with tempfile.TemporaryDirectory(prefix="label-flow-") as temporary:
            base = Path(temporary)
            input_dir, output = draw_fixture(base, revised=True)
            work = base / "work"
            planned = run_plan(input_dir, work)
            self.assertEqual(planned.returncode, 0, planned.stderr + planned.stdout)
            plan_path = work / "label_plan.json"
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            self.assertEqual(plan["language"], "bilingual")
            self.assertEqual(len(plan["items"]), 2)
            self.assertEqual(plan["items"][0]["layout"]["lines"], ["对照组", "Control group"])
            # Mark the visual check as completed to exercise a full valid result.
            for item in plan["items"]:
                item["status"] = "verified"
                item["observed_text"] = " / ".join(item["target"].values())
            plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            completed = run_verify(input_dir, output, plan_path)
            self.assertEqual(completed.returncode, 0, completed.stderr + completed.stdout)
            result = json.loads((output / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "complete")
            self.assertEqual(result["contract"]["declared_fields"], ["figure", "labels_check"])
            self.assertEqual(result["figure"], "figure.png")
            self.assertEqual(result["labels_check"], "labels_check.json")
            self.assertEqual(result["quality_checks"]["image"]["outside_edit_fraction"], 0.0)
            self.assertTrue(result["quality_checks"]["image"]["non_target_unchanged"])
            checks = json.loads((output / "labels_check.json").read_text(encoding="utf-8"))
            self.assertEqual(checks["summary"]["verified"], 2)
            self.assertFalse(checks["summary"]["unresolved"])

    def test_missing_image_is_truthful_partial(self) -> None:
        with tempfile.TemporaryDirectory(prefix="label-missing-") as temporary:
            base = Path(temporary)
            input_dir = base / "input"
            input_dir.mkdir()
            (input_dir / "case.json").write_text(json.dumps({"case_id": "missing", "output_contract": {"figure": {"required": True}}}), encoding="utf-8")
            work = base / "work"
            planned = run_plan(input_dir, work)
            self.assertEqual(planned.returncode, 0)
            output = base / "output"
            plan_path = work / "label_plan.json"
            completed = run_verify(input_dir, output, plan_path)
            self.assertEqual(completed.returncode, 1)
            result = json.loads((output / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "partial")
            self.assertTrue(result["exceptions"])

    def test_unconfirmed_fit_does_not_delete_qualifier(self) -> None:
        with tempfile.TemporaryDirectory(prefix="label-qualifier-") as temporary:
            base = Path(temporary)
            input_dir, _ = draw_fixture(base, revised=True)
            terms = json.loads((input_dir / "terms.json").read_text(encoding="utf-8"))
            terms["replacements"][0]["target"]["en"] = "Control group under standardized culture conditions"
            (input_dir / "terms.json").write_text(json.dumps(terms, ensure_ascii=False), encoding="utf-8")
            work = base / "work"
            planned = run_plan(input_dir, work)
            self.assertEqual(planned.returncode, 0)
            plan = json.loads((work / "label_plan.json").read_text(encoding="utf-8"))
            self.assertIn("standardized culture conditions", plan["items"][0]["target"]["en"])
            self.assertEqual(plan["items"][0]["target"]["en"], terms["replacements"][0]["target"]["en"])
            prompt = (work / "image_prompt.txt").read_text(encoding="utf-8")
            self.assertIn("standardized culture conditions", prompt)

    def test_verifier_detects_change_outside_edit_regions(self) -> None:
        with tempfile.TemporaryDirectory(prefix="label-outside-") as temporary:
            base = Path(temporary)
            input_dir, output = draw_fixture(base, revised=True)
            image = Image.open(output / "figure.png")
            ImageDraw.Draw(image).line((0, 200, 560, 200), fill="#FF0000", width=2)
            image.save(output / "figure.png")
            work = base / "work"
            planned = run_plan(input_dir, work)
            self.assertEqual(planned.returncode, 0)
            plan_path = work / "label_plan.json"
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            for item in plan["items"]:
                item["status"] = "verified"
                item["observed_text"] = " / ".join(item["target"].values())
            plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            completed = run_verify(input_dir, output, plan_path)
            self.assertEqual(completed.returncode, 0)
            result = json.loads((output / "result.json").read_text(encoding="utf-8"))
            self.assertGreater(result["quality_checks"]["image"]["outside_edit_fraction"], 0)
            self.assertFalse(result["quality_checks"]["image"]["non_target_unchanged"])

    def test_project_semantic_contract(self) -> None:
        cases = list((ROOT / "examples" / "basic").rglob("case.json")) + list((ROOT / "examples" / "basic").rglob("terms.json"))
        for path in cases:
            json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue((ROOT / "references" / "input-contract.md").is_file())
        self.assertTrue((ROOT / "references" / "typography-rules.md").is_file())

    def test_parse_explicit_task_text_without_translation(self) -> None:
        sys.path.insert(0, str(ROOT / "scripts"))
        import label_plan
        text = "将 “MAPs” 改为 “MMPs”，并 replace \"100 um\" with \"100 µm\"."
        pairs = label_plan.parse_task_table(text, "task.md")
        normalized = {(row["source"], row["target"]) for row in pairs}
        self.assertIn(("MAPs", "MMPs"), normalized)
        self.assertIn(("100 um", "100 µm"), normalized)
        self.assertEqual(label_plan.infer_language({}, "保持英文，修正单位符号"), "en")
        self.assertEqual(label_plan.infer_language({}, "输出中英双语标签"), "bilingual")


if __name__ == "__main__":
    unittest.main(verbosity=2)
