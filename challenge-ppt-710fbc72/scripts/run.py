"""run.py -- single entrypoint for the academic-ppt-template-adaptation Skill.

Usage:
    python /skills/weekly-skill/scripts/run.py --input /input --output /app/output
    python run.py --input ./examples/input --output ./examples/output

Produces under --output:
  deck.pptx, result.json, evidence_map.json, speaker_notes.json, REPORT.md,
  previews/slide-NN.png, render_report.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import paper_extract as pe
import outline_plan as op
import build_deck as bd
import pptx_tools as T
import evidence_map as em
import export_pdf as ep

SKILL_VERSION = "2.0.0"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Input discovery
# ---------------------------------------------------------------------------

SOURCE_EXTS = {".pdf", ".md", ".markdown", ".txt", ".text"}
DECK_EXTS = {".pptx", ".potx"}
SKIP_NAMES = {"case.json", "task.md", "output_contract.json", "resources.yaml"}


def discover_inputs(input_dir: Path) -> dict[str, Any]:
    case = {}
    case_path = input_dir / "case.json"
    if case_path.exists():
        try:
            case = json.loads(case_path.read_text(encoding="utf-8"))
        except Exception:
            case = {}

    task_text = ""
    for name in ("task.md", "TASK.md", "task.txt"):
        tp = input_dir / name
        if tp.exists():
            task_text = tp.read_text(encoding="utf-8", errors="replace")
            break

    contract = {}
    for name in ("output_contract.json", "output_contract"):
        op_path = input_dir / name
        if op_path.exists():
            try:
                contract = json.loads(op_path.read_text(encoding="utf-8"))
            except Exception:
                pass
            break
    # also from case.json
    if not contract and isinstance(case.get("output_contract"), dict):
        contract = case["output_contract"]

    # find source paper
    source_path = None
    for key in ("source_pdf", "pdf", "paper_pdf", "paper"):
        v = case.get(key)
        if isinstance(v, str):
            p = Path(v) if Path(v).is_absolute() else input_dir / v
            if p.exists() and p.suffix.lower() == ".pdf":
                source_path = p
                break

    # inline text
    source_text = ""
    for key in ("source_text", "paper_text", "text", "material"):
        if isinstance(case.get(key), str) and case[key].strip():
            source_text = case[key]
            break

    # scan dir for PDF / markdown
    if source_path is None and not source_text:
        for p in sorted(input_dir.rglob("*")):
            if p.is_file() and p.name.lower() not in SKIP_NAMES and p.suffix.lower() in SOURCE_EXTS:
                if p.suffix.lower() == ".pdf":
                    source_path = p
                    break
                else:
                    source_text = p.read_text(encoding="utf-8", errors="replace")
                    break

    # fallback to task.md as source
    if not source_path and not source_text and task_text:
        source_text = task_text

    # find template
    template_path = None
    for key in ("template", "template_pptx", "template_path"):
        v = case.get(key)
        if isinstance(v, str):
            p = Path(v) if Path(v).is_absolute() else input_dir / v
            if p.exists() and p.suffix.lower() in DECK_EXTS:
                template_path = p
                break
    if template_path is None:
        for p in sorted(input_dir.glob("*.pptx")) + sorted(input_dir.glob("*.potx")):
            if p.name.lower() not in SKIP_NAMES:
                template_path = p
                break

    return {
        "case": case,
        "case_id": case.get("case_id") or case.get("id") or input_dir.name,
        "task_text": task_text,
        "contract": contract,
        "source_path": source_path,
        "source_text": source_text,
        "template_path": template_path,
        "slide_count": int(case.get("slide_count") or 7),
        "audience": case.get("audience") or "academic",
        "language": case.get("language") or None,
    }


# ---------------------------------------------------------------------------
# DeckPlan → build_deck format conversion
# ---------------------------------------------------------------------------

def deck_plan_to_build_format(deck: op.DeckPlan) -> dict:
    slides = []
    for sp in deck.slides:
        layout_kind = {
            "cover": "cover",
            "question": "content",
            "method": "content",
            "results": "content",
            "discussion": "content",
            "limitations": "content",
            "conclusion": "content",
        }.get(sp.role, "content")

        notes_text = ""
        if sp.notes:
            cue = sp.notes.get("cue", "")
            ke = ", ".join(sp.notes.get("key_evidence", []))
            aq = sp.notes.get("anticipated_question", "")
            notes_text = f"{cue}\nKey evidence: {ke}\n{aq}" if ke else f"{cue}\n{aq}"

        # For cover slides, put subtitle (authors) as the first bullet so it
        # gets written into the Subtitle placeholder by build_deck._fill_slide
        cover_bullets = []
        if sp.role == "cover" and sp.subtitle:
            cover_bullets = [sp.subtitle]

        slides.append({
            "title": sp.title,
            "kind": layout_kind,
            "claim": sp.subtitle if sp.role == "cover" else (sp.bullets[0] if sp.bullets else ""),
            "bullets": cover_bullets[1:] if sp.role == "cover" else (sp.bullets[1:] if len(sp.bullets) > 1 else []),
            "evidence": [e.get("label") or e.get("id") or str(e) for e in sp.evidence],
            "notes": notes_text,
            "figure_refs": sp.figure_refs,
        })
    return {"slides": slides}


# ---------------------------------------------------------------------------
# REPORT.md builder
# ---------------------------------------------------------------------------

def build_report(deck: op.DeckPlan, model: pe.PaperModel, output: Path,
                 template_path: Path | None, checks: dict) -> str:
    lines = [
        f"# Presentation Report",
        f"",
        f"**Paper title**: {model.title or '(unknown)'}",
        f"**Authors**: {', '.join(model.authors[:5]) or '(unknown)'}",
        f"**Slide count**: {len(deck.slides)}",
        f"**Template**: {template_path.name if template_path else 'none (clean 16:9)'}",
        f"**Check status**: {'OK' if checks.get('ok') else 'ISSUES FOUND'}",
        f"**Generated**: {utc_now()}",
        f"",
        f"## Per-slide summary",
        f"",
    ]
    for sp in deck.slides:
        ev_str = ", ".join(e.get("label") or e.get("id") or "" for e in sp.evidence[:3])
        lines.append(f"- **{sp.role}** | {sp.title[:60]} | evidence: {ev_str or '—'}")
    lines += [
        f"",
        f"## Source coverage",
        f"",
        f"- Sections parsed: {model.section_count if hasattr(model,'section_count') else len(model.sections)}",
        f"- Figures found: {len(model.figures)}",
        f"- Sentences extracted: {len(model.sentences)}",
    ]
    if model.warnings:
        lines += ["", "## Warnings", ""]
        for w in model.warnings:
            lines.append(f"- {w}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def run(input_dir: Path, output: Path, case_id_override: str | None = None) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    (output / "previews").mkdir(exist_ok=True)

    uncertainties = []
    status = "success"
    changelog = []

    # 1. Discover inputs
    inp = discover_inputs(input_dir)
    case_id = case_id_override or inp["case_id"]
    contract = inp["contract"]
    changelog.append({"step": "discover_inputs", "case_id": case_id,
                       "template": str(inp["template_path"]) if inp["template_path"] else None,
                       "source_kind": "pdf" if inp["source_path"] else ("text" if inp["source_text"] else "none")})

    # 2. Extract paper
    if inp["source_path"]:
        model = pe.extract(inp["source_path"])
    elif inp["source_text"]:
        model = pe.extract(inp["source_text"])
    else:
        model = pe.PaperModel(source_path="<none>", source_sha256="", source_kind="unknown")
        uncertainties.append({"kind": "missing_source", "detail": "no source paper found in input"})
        status = "partial"
    changelog.append({"step": "paper_extract", "title": model.title,
                       "sections": len(model.sections), "figures": len(model.figures),
                       "sentences": len(model.sentences)})

    # 3. Plan deck
    deck = op.plan_deck(
        model,
        slide_count=inp["slide_count"],
        audience=inp["audience"],
        language=inp["language"],
    )
    changelog.append({"step": "outline_plan", "slide_count": len(deck.slides)})

    # 4. Build deck
    out_pptx = output / "deck.pptx"
    plan_dict = deck_plan_to_build_format(deck)
    plan_path = output / "_plan.json"
    plan_path.write_text(json.dumps(plan_dict, ensure_ascii=False), encoding="utf-8")

    if inp["template_path"] is None:
        uncertainties.append({"kind": "missing_template",
                               "detail": "no .pptx template found; using clean 16:9 layout via make_template fallback"})
        # generate a minimal clean template
        import make_template
        tpl_path = output / "_auto_template.pptx"
        make_template.build(str(tpl_path))
        template_path = tpl_path
    else:
        template_path = inp["template_path"]

    ledger = bd.build_deck(template_path, plan_dict, out_pptx, input_dir)
    changelog.append({"step": "build_deck", "slides": len(ledger), "pptx": str(out_pptx)})

    # 5. Check
    cfg = {
        "line_spacing": 1.2,
        "overflow_threshold": 1.0,
        "font_floor_pt": float(inp["case"].get("font_floor_pt", 12.0)),
        "font_floor_title_pt": 20.0,
    }
    cfg_path = output / "_check_cfg.json"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    check_rc = T.cmd_check(str(out_pptx), str(cfg_path))
    checks = {"ok": check_rc == 0}

    # 6. Render previews
    render_rc = T.cmd_render(str(out_pptx), str(output / "previews"))
    checks["render_rc"] = render_rc

    # 7. Export PDF
    ep.render_pdf(str(out_pptx), str(output))

    # 8. Evidence map
    slide_texts = [
        json.dumps({"title": s.get("title", ""), "claim": s.get("claim", ""),
                    "bullets": s.get("bullets", []),
                    "evidence": s.get("evidence", [])}, ensure_ascii=False)
        for s in plan_dict.get("slides", [])
    ]
    source_text_full = model.full_text or inp["source_text"] or inp["task_text"] or ""
    ev_data = em.build_evidence_map(source_text_full, plan_dict.get("slides", []), slide_texts)
    ev_path = output / "evidence_map.json"
    ev_path.write_text(json.dumps(ev_data, ensure_ascii=False, indent=1), encoding="utf-8")

    # 9. Speaker notes
    speaker_notes = {}
    for i, (sp, led) in enumerate(zip(deck.slides, ledger), 1):
        speaker_notes[str(i)] = {
            "slide": i,
            "title": sp.title,
            "notes": sp.notes,
        }
    sn_path = output / "speaker_notes.json"
    sn_path.write_text(json.dumps(speaker_notes, ensure_ascii=False, indent=1), encoding="utf-8")

    # 10. REPORT.md
    report_md = build_report(deck, model, output, inp["template_path"], checks)
    (output / "REPORT.md").write_text(report_md, encoding="utf-8")

    # 11. Assemble result.json
    if not checks["ok"] and check_rc != 0:
        status = "partial"

    main_result = {
        "title": model.title or deck.title,
        "deck_path": "deck.pptx",
        "slide_count": len(ledger),
        "template_used": str(inp["template_path"].name) if inp["template_path"] else "auto-generated",
    }

    provenance = {
        "skill_version": SKILL_VERSION,
        "generated_at": utc_now(),
        "source_sha256": model.source_sha256,
        "source_kind": model.source_kind,
        "template_sha256": sha256_file(template_path) if template_path.exists() else None,
        "template_name": template_path.name if template_path else None,
        "python_pptx": _pkg_version("pptx"),
        "pymupdf": _pkg_version("pymupdf"),
    }

    # fill output_contract fields
    contract_values = {
        "case_id": case_id,
        "status": status,
        "main_result": main_result,
        "slides": ledger,
        "evidence_map": ev_data,
        "speaker_notes": speaker_notes,
        "checks": checks,
    }
    result = dict(contract_values)
    for k in (contract or {}):
        if k not in result:
            result[k] = None
    result.update({
        "uncertainty": uncertainties,
        "provenance": provenance,
        "changelog": changelog,
        "contract": {
            "declared_fields": list(contract.keys()) if contract else [],
            "populated": {k: v is not None for k, v in result.items() if k in (contract or {})},
        },
        "artifacts": {
            "deck": "deck.pptx",
            "pdf": "deck.pdf" if (output / "deck.pdf").exists() else None,
            "previews": sorted(p.name for p in (output / "previews").glob("*.png")),
            "evidence_map": "evidence_map.json",
            "speaker_notes": "speaker_notes.json",
            "report": "REPORT.md",
        },
    })

    result_path = output / "result.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    changelog.append({"step": "done", "status": status, "output": str(output)})

    return result


def _pkg_version(name: str) -> str:
    try:
        import importlib.metadata
        return importlib.metadata.version(name)
    except Exception:
        return "unknown"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Academic PPT Template Adaptation Skill")
    ap.add_argument("--input", default="/input", help="Input directory (case.json, task.md, paper, template)")
    ap.add_argument("--output", default="/app/output", help="Output directory")
    ap.add_argument("--case-id", default=None)
    args = ap.parse_args(argv[1:])

    input_dir = Path(args.input)
    output = Path(args.output)

    try:
        result = run(input_dir, output, args.case_id)
        print(json.dumps({
            "case_id": result.get("case_id"),
            "status": result.get("status"),
            "slide_count": result.get("main_result", {}).get("slide_count"),
            "checks_ok": result.get("checks", {}).get("ok"),
            "output": str(output),
        }, ensure_ascii=False))
        return 0
    except Exception as e:
        err = {"status": "error", "error": str(e), "traceback": traceback.format_exc()}
        (output / "result.json").write_text(json.dumps(err, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(err, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
