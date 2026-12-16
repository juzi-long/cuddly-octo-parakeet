#!/usr/bin/env python3
"""Executable regression checks for the bundled figure-series workflow."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "figure_series.py"
VERIFY = ROOT / "scripts" / "verify_series.py"


class SeriesTests(unittest.TestCase):
    def run_case(self, case: dict, files: dict[str, str]) -> tuple[subprocess.CompletedProcess, Path]:
        temporary = tempfile.TemporaryDirectory(prefix="figure-series-test-")
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        input_dir = base / "input"
        input_dir.mkdir()
        (input_dir / "case.json").write_text(json.dumps(case), encoding="utf-8")
        for relative, text in files.items():
            path = input_dir / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        output = base / "output"
        completed = subprocess.run(
            [sys.executable, str(SCRIPT), "--input", str(input_dir), "--output", str(output)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        return completed, output

    def test_fixture_preserves_canvas_and_contract(self) -> None:
        completed, output = self.run_case(
            {
                "case_id": "canvas-test",
                "figure_files": ["series/a.svg", "series/b.svg"],
                "output_contract": {"required": ["case_id", "status", "figures", "style_config", "asset_map"]},
            },
            {
                "series/a.svg": '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="200" viewBox="0 0 400 200"><rect x="0" y="0" width="400" height="200" fill="#FFFFFF"/><text x="20" y="30">A</text><rect x="40" y="60" width="80" height="40" fill="#DDDDDD"/><circle cx="240" cy="100" r="30" fill="#EEEEEE"/></svg>',
                "series/b.svg": '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="200" viewBox="0 0 400 200"><rect x="0" y="0" width="400" height="200" fill="#FFFFFF"/><text x="20" y="30">B</text><rect x="50" y="70" width="80" height="40" fill="#DDDDDD"/><ellipse cx="240" cy="100" rx="30" ry="20" fill="#EEEEEE"/></svg>',
            },
        )
        self.assertEqual(completed.returncode, 0, completed.stderr + completed.stdout)
        result = json.loads((output / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["case_id"], "canvas-test")
        self.assertEqual(len(result["series"]), 2)
        for item in result["series"]:
            self.assertTrue(item["canvas_preserved"])
            self.assertEqual((item["width"], item["height"]), (400, 200))
        parsed = ET.parse(output / "figures" / "a.svg").getroot()
        self.assertEqual(parsed.get("width"), "400")
        self.assertEqual(parsed.get("height"), "200")

    def test_missing_asset_is_explicit(self) -> None:
        completed, output = self.run_case(
            {
                "case_id": "missing-asset",
                "figure_files": ["series/a.svg"],
                "assets": {"sample": "assets/does-not-exist.svg"},
            },
            {"series/a.svg": '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><rect id="sample" x="10" y="10" width="30" height="30"/><text x="10" y="80">Sample</text></svg>'},
        )
        self.assertEqual(completed.returncode, 0, completed.stderr + completed.stdout)
        result = json.loads((output / "result.json").read_text(encoding="utf-8"))
        self.assertTrue(result["asset_mapping"]["unmapped_objects"])
        self.assertTrue(result["limitations"])

    def test_authored_variant_reuses_style(self) -> None:
        completed, output = self.run_case(
            {
                "case_id": "variant-test",
                "figure_files": ["series/a.svg"],
                "style": {"palette": ["#1D4ED8", "#0F766E"], "font_family": "DejaVu Sans"},
                "add_figure": [{"source": "series/a.svg", "name": "c.svg", "labels": {"note": "New output"}}],
            },
            {"series/a.svg": '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="140"><text id="note" x="10" y="30">Original</text><rect x="20" y="50" width="100" height="50" fill="#DDDDDD"/></svg>'},
        )
        self.assertEqual(completed.returncode, 0, completed.stderr + completed.stdout)
        self.assertTrue((output / "figures" / "c.svg").exists())
        self.assertTrue((output / "figures" / "c.png").exists())
        self.assertIn("New output", (output / "figures" / "c.svg").read_text(encoding="utf-8"))
        result = json.loads((output / "result.json").read_text(encoding="utf-8"))
        self.assertTrue(any(item.get("added_by") == "variant-request" for item in result["outputs"]))

    def test_verifier_rejects_missing_result(self) -> None:
        with tempfile.TemporaryDirectory(prefix="figure-series-verify-") as temp:
            output = Path(temp) / "output"
            output.mkdir()
            completed = subprocess.run(
                [sys.executable, str(VERIFY), "--input", str(ROOT / "examples" / "basic"), "--output", str(output)],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("result.json is missing", completed.stdout)

    def test_runtime_layout_matches_verifier(self) -> None:
        """Skill installed at /skills/weekly-skill, inputs at /input, output at /app/output."""
        with tempfile.TemporaryDirectory(prefix="figure-runtime-") as temp:
            base = Path(temp)
            skill = base / "skills" / "weekly-skill"
            skill.mkdir(parents=True)
            for item in ROOT.iterdir():
                if item.name in {"__pycache__", "examples"}:
                    continue
                target = skill / item.name
                if item.is_dir():
                    shutil.copytree(item, target, ignore=shutil.ignore_patterns("__pycache__"))
                else:
                    shutil.copy2(item, target)
            input_dir = base / "input"
            input_dir.mkdir()
            shutil.copy2(ROOT / "examples" / "basic" / "case.json", input_dir / "case.json")
            shutil.copytree(ROOT / "examples" / "basic" / "inputs", input_dir / "inputs")
            output = base / "app" / "output"
            completed = subprocess.run(
                [sys.executable, str(skill / "scripts" / "figure_series.py"),
                 "--input", str(input_dir), "--output", str(output)],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            result = json.loads((output / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(result["quality_checks"]["svg_count"], 2)
            self.assertEqual(result["quality_checks"]["png_count"], 2)
            for name in ("style.json", "assets_map.json", "report.md"):
                self.assertTrue((output / name).exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
