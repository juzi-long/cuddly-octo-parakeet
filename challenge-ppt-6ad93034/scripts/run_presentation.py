#!/usr/bin/env python3
"""Paper -> academic presentation Skill: single entrypoint (v2, concrete editable task).

Reads /input (case.json, task.md, optional material.json, artifacts/slide-workorder.json,
a target template and/or starting deck, plus the paper/source), builds an editable PPTX
with page-level evidence mapping, renders real PNG previews and a PDF export, and writes
/app/output/result.json with the case output_contract fields, honest status, sources,
uncertainty and a change log.

Usage:
    python run_presentation.py --input /input --output /app/output
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import paper_extract
import outline_plan
import layout as layout_mod
import preview_render
try:
    import build_pptx
except Exception:
    build_pptx = None

SKILL_VERSION = "2.1.0"
SCHEMA = "paper-to-academic-presentation/v2"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


SOURCE_EXTS = {".pdf", ".md", ".markdown", ".txt", ".text", ".csv", ".tsv", ".json"}
DECK_EXTS = {".pptx", ".potx"}
SKIP_NAMES = {"case.json", "task.md", "output_contract.json", "resources.yaml",
              "readme.md", "readme.txt", "material.json", "slide-workorder.json"}


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def discover_inputs(input_dir: Path) -> dict[str, Any]:
    case = _read_json(input_dir / "case.json") or {}
    if not isinstance(case, dict):
        case = {}
    task_text = ""
    for name in ("task.md", "TASK.md", "task.txt"):
        tp = input_dir / name
        if tp.exists():
            task_text = tp.read_text(encoding="utf-8", errors="replace")
            break
    contract = _read_json(input_dir / "output_contract.json")
    material = _read_json(input_dir / "material.json")

    workorder = None
    wo_candidates = []
    if isinstance(case, dict):
        for k in ("workorder", "work_order", "slide_workorder"):
            if case.get(k):
                wo_candidates.append(input_dir / str(case[k]))
    wo_candidates.append(input_dir / "artifacts" / "slide-workorder.json")
    wo_candidates.append(input_dir / "slide-workorder.json")
    for cand in wo_candidates:
        if cand.exists():
            workorder = _read_json(cand)
            if workorder is not None:
                break

    sources: list[Path] = []
    decks: list[Path] = []
    others: list[Path] = []
    for p in sorted(input_dir.rglob("*")):
        if not p.is_file():
            continue
        if p.name in SKIP_NAMES:
            continue
        suffix = p.suffix.lower()
        if suffix in DECK_EXTS:
            decks.append(p)
        elif suffix in SOURCE_EXTS:
            sources.append(p)
        else:
            others.append(p)

    template = None
    starting_deck = None
    explicit_tpl = None
    explicit_start = None
    for container in (case, workorder or {}):
        if isinstance(container, dict):
            for k in ("template", "target_template", "target-template", "master"):
                if container.get(k):
                    explicit_tpl = input_dir / str(container[k])
            for k in ("starting_deck", "start_deck", "starting-deck", "draft_deck"):
                if container.get(k):
                    explicit_start = input_dir / str(container[k])
    if explicit_tpl and explicit_tpl.exists():
        template = explicit_tpl
    if explicit_start and explicit_start.exists():
        starting_deck = explicit_start
    if template is None or starting_deck is None:
        for d in decks:
            low = d.name.lower()
            if starting_deck is None and any(t in low for t in ("starting", "start-deck", "draft", "starter")):
                starting_deck = d
            elif template is None and any(t in low for t in ("template", "target", "master")):
                template = d
        for d in decks:
            if d not in (template, starting_deck) and template is None:
                template = d
        if template is None and starting_deck is not None:
            template = starting_deck

    primary = None
    if isinstance(material, dict):
        for key in ("papers", "sources", "materials"):
            items = material.get(key)
            if isinstance(items, list):
                chosen = None
                for it in items:
                    if isinstance(it, dict):
                        role = str(it.get("role", "")).lower()
                        if it.get("path") and (role in ("primary", "main", "") or chosen is None):
                            cand = (input_dir / str(it["path"])).resolve()
                            if cand.exists():
                                chosen = cand
                                if role in ("primary", "main"):
                                    break
                if chosen is not None:
                    primary = chosen
                    break
        if primary is None and material.get("primary"):
            cand = (input_dir / str(material["primary"])).resolve()
            if cand.exists():
                primary = cand
        if primary is None and material.get("path"):
            cand = (input_dir / str(material["path"])).resolve()
            if cand.exists():
                primary = cand
    if primary is None:
        pdfs = [p for p in sources if p.suffix.lower() == ".pdf"]
        if pdfs:
            primary = max(pdfs, key=lambda x: x.stat().st_size)
        elif sources:
            primary = max(sources, key=lambda x: x.stat().st_size)

    return {
        "case": case, "task_text": task_text, "contract": contract,
        "workorder": workorder or {}, "material": material or {},
        "sources": sources, "decks": decks, "others": others,
        "primary": primary, "template": template, "starting_deck": starting_deck,
    }

def derive_constraints(case: dict, task_text: str, workorder: dict | None = None) -> dict[str, Any]:
    c: dict[str, Any] = {}
    workorder = workorder or {}

    def _first_int(*vals):
        for v in vals:
            if isinstance(v, bool):
                continue
            if isinstance(v, int):
                return v
            if isinstance(v, str):
                m = re.search(r"\d{1,3}", v)
                if m:
                    return int(m.group(0))
        return None

    total = _first_int(
        workorder.get("total_slides"), workorder.get("slide_count"), workorder.get("slides"),
        case.get("slide_count"), case.get("total_slides"), case.get("slides"))
    max_slides = _first_int(
        case.get("max_slides"), case.get("max_slide_count"), case.get("num_slides"),
        workorder.get("max_slides"))
    if total is not None:
        c["exact_slides"] = total
        c["max_slides"] = max(max_slides or 0, total)
        c["slide_count"] = total
    elif max_slides is not None:
        c["max_slides"] = max_slides

    if not c.get("max_slides"):
        m = re.search(r"(?:no more than|at most|maximum of|<=|exactly|exact)\s*(\d{1,2})\s*(?:slides?|pages?)",
                      task_text, re.IGNORECASE)
        if not m:
            m = re.search(r"(?:\u4e0d\u8d85\u8fc7|\u6700\u591a|\u81f3\u591a)\s*(\d{1,2})\s*(?:\u9875|\u5f20)", task_text)
        if m:
            c["max_slides"] = int(m.group(1))
            if re.search(r"(?i)exactly|exact|\u5171\s*\d|\u56fa\u5b9a", task_text):
                c["exact_slides"] = int(m.group(1))

    audience = (workorder.get("audience") or case.get("audience") or case.get("target_audience"))
    if not audience:
        m = re.search(r"(?:\u9762\u5411|\u542c\u4f17|audience)\s*[:：]?\s*([^\n\u3002.]{2,60})", task_text)
        if m:
            audience = m.group(1).strip()
    c["audience"] = audience or "academic peers"

    duration = (workorder.get("time_minutes") or workorder.get("duration_min")
                or case.get("duration_min") or case.get("duration"))
    if duration is None:
        m = re.search(r"(\d{1,3})\s*(?:min(?:ute)?s?|\u5206\u949f)", task_text, re.IGNORECASE)
        if m:
            duration = int(m.group(1))
    if duration is not None:
        try:
            c["duration"] = int(duration)
        except Exception:
            c["duration"] = duration
        c["duration_min"] = duration

    venue = (workorder.get("venue") or case.get("venue") or case.get("event"))
    if venue:
        c["venue"] = venue

    mode = (workorder.get("mode") or case.get("mode") or "")
    if mode:
        c["mode"] = str(mode)
    pres = (workorder.get("source_preservation") or case.get("source_preservation"))
    if pres:
        c["source_preservation"] = pres
    must = workorder.get("must_preserve") or case.get("must_preserve") or []
    if isinstance(must, str):
        must = [must]
    c["must_preserve"] = [str(x) for x in must]

    c.setdefault("max_slides", c.get("exact_slides") or 12)
    return c


def _renderer_candidates() -> list[str]:
    cands = []
    env = os.environ.get("PLAYGROUND_OFFICE_RENDERER") or os.environ.get("OFFICE_RENDERER") or os.environ.get("SOFFICE")
    if env:
        cands.append(env)
    for exe in ("soffice", "libreoffice", "lowriter", "unoconv"):
        found = shutil.which(exe)
        if found:
            cands.append(found)
    # Common install locations not always on PATH.
    for pth in (
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/usr/bin/soffice", "/usr/bin/libreoffice", "/opt/libreoffice/program/soffice",
    ):
        if Path(pth).exists():
            cands.append(pth)
    seen, out = set(), []
    for c in cands:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def try_render_pdf(pptx_path: Path, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    for exe in _renderer_candidates():
        base = Path(exe).name.lower()
        try:
            if "unoconv" in base:
                cmd = [exe, "-f", "pdf", "-o", str(out_dir), str(pptx_path)]
            else:
                cmd = [exe, "--headless", "--convert-to", "pdf",
                       "--outdir", str(out_dir), str(pptx_path)]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
            pdf = out_dir / (pptx_path.stem + ".pdf")
            if pdf.exists():
                return {"ok": True, "pdf": str(pdf), "renderer": exe,
                        "log": (proc.stdout or proc.stderr)[-300:]}
        except Exception as exc:
            continue
    return {"ok": False, "error": "no office/pdf renderer available"}


def pdf_to_pngs(pdf_path: str, out_dir: Path) -> list[str]:
    pngs = []
    try:
        import fitz
        doc = fitz.open(pdf_path)
        for i, page in enumerate(doc):
            pix = page.get_pixmap(matrix=fitz.Matrix(2, 2))
            p = out_dir / ("render_%02d.png" % (i + 1))
            pix.save(str(p))
            pngs.append(str(p))
        doc.close()
    except Exception:
        pass
    return pngs


def compose_pdf_from_images(png_paths: list[str], out_pdf: Path) -> dict[str, Any]:
    """Guarantee a real PDF export even without LibreOffice by composing the
    per-slide PNG previews into a multi-page PDF with Pillow."""
    try:
        from PIL import Image
        imgs = []
        for p in png_paths:
            if Path(p).exists():
                imgs.append(Image.open(p).convert("RGB"))
        if not imgs:
            return {"ok": False, "error": "no preview images to compose"}
        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        imgs[0].save(str(out_pdf), "PDF", resolution=150.0,
                     save_all=True, append_images=imgs[1:])
        return {"ok": True, "pdf": str(out_pdf), "renderer": "pillow_preview_compose",
                "pages": len(imgs),
                "note": "PDF composed from per-slide geometry previews (no LibreOffice available)."}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def verify_pdf(pdf_path: str) -> dict[str, Any]:
    try:
        import fitz
        doc = fitz.open(pdf_path)
        n = doc.page_count
        r = doc[0].rect if n else None
        size = [round(r.width, 1), round(r.height, 1)] if r else None
        doc.close()
        return {"ok": n > 0, "pages": n, "page_size": size, "verifier": "pymupdf"}
    except Exception:
        try:
            return {"ok": Path(pdf_path).stat().st_size > 0, "pages": None, "verifier": "size"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


def build_evidence_map(deck, model) -> list[dict[str, Any]]:
    rows = []
    for i, s in enumerate(deck.slides, 1):
        locs = []
        for ev in s.evidence:
            locs.append({"section": ev.get("section"), "page": ev.get("page"),
                         "quote": ev.get("quote")})
        rows.append({
            "page": i, "role": s.role, "claim": s.title, "evidence": locs,
            "figure_refs": s.figure_refs,
            "source_file": Path(model.source_path).name,
            "source_sha256": model.source_sha256,
        })
    return rows


def _deck_all_text(deck) -> str:
    parts = []
    for s in deck.slides:
        parts.append(s.title or "")
        parts.append(s.subtitle or "")
        parts.extend(s.bullets or [])
        parts.extend(s.figure_refs or [])
        for c in (s.notes or {}).get("sources", []):
            parts.append(c)
    return _norm(" ".join(parts))


def preservation_fragments(token: str) -> list[str]:
    frags: list[str] = []
    for d in re.findall(r"\d+\.\d+", token):
        frags.append(d.lower())
    for n in re.findall(r"\d{3,}", token):
        frags.append(n.lower())
    for m in re.finditer(r"(?i)\b(figure|fig\.?|table|eq(?:uation)?\.?)\s*\(?(\d+)\)?", token):
        kind = m.group(1).lower()
        if kind.startswith("fig"):
            kind = "figure"
        elif kind.startswith("tab"):
            kind = "table"
        else:
            kind = "equation"
        frags.append("%s %s" % (kind, m.group(2)))
    seen, out = set(), []
    for f in frags:
        if f not in seen:
            seen.add(f)
            out.append(f)
    return out


def ensure_preserved(model, deck, tokens: list[str]) -> dict[str, Any]:
    deck_text = _deck_all_text(deck)
    results_slides = [s for s in deck.slides if s.role == "results"]
    target_slide = results_slides[-1] if results_slides else next(
        (s for s in reversed(deck.slides) if s.role not in ("cover", "agenda")), None)
    report, added = [], 0
    for tok in tokens:
        frags = preservation_fragments(tok)
        missing = [f for f in frags if f not in deck_text]
        item = {"token": tok, "fragments": frags, "missing_before": missing, "repaired": False}
        if missing:
            sentence = None
            for s in model.sentences:
                st = _norm(s.text)
                if any(f in st for f in missing):
                    sentence = s
                    break
            if sentence is not None and target_slide is not None:
                bullet = re.sub(r"\s+", " ", sentence.text).strip().rstrip(".")
                if len(bullet) > 150:
                    bullet = bullet[:147].rstrip() + "..."
                if bullet not in (target_slide.bullets or []):
                    target_slide.bullets.append(bullet)
                    added += 1
                    item["repaired"] = True
                    deck_text = _deck_all_text(deck)
        item["present"] = all(f in _deck_all_text(deck) for f in frags) if frags else True
        report.append(item)
    return {"items": report, "bullets_added": added}


def flatten(obj: Any, prefix: str = "") -> dict[str, Any]:
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = f"{prefix}{k}"
            if isinstance(v, dict):
                out.update(flatten(v, key + "."))
            elif isinstance(v, list):
                out[key] = v
            else:
                out[key] = v
    return out


def _semantic(name: str, env: dict[str, Any]) -> Any:
    n = name.lower().replace("-", "_")
    mr = env.get("main_result", {}) or {}
    deck = env.get("deck")
    render = env.get("render")
    evidence = env.get("evidence_map")
    if name in ("case_id", "id"):
        return env.get("case_id")
    if n in ("editable_source", "editable_deck", "presentation", "pptx"):
        return deck
    if n in ("export_artifact", "export", "pdf", "pdf_export", "rendered_pdf"):
        return render
    if n in ("content_map", "evidence_map", "evidence", "claim_map", "page_map"):
        return evidence
    if n in ("compliance_checks", "compliance", "checks", "validation"):
        return env.get("compliance_checks")
    if n in ("exceptions", "errors", "warnings"):
        return env.get("exceptions")
    if n == "status":
        return env.get("status")
    if n in ("speaker_notes", "notes"):
        return mr.get("speaker_notes")
    if n in ("slides", "outline", "slide_outline", "structure"):
        return mr.get("slides") or env.get("slides")
    if "slides" in n or "deck" in n or "presentation" in n:
        return deck
    if "evidence" in n or "mapping" in n or "content_map" in n:
        return evidence
    if "render" in n or "preview" in n or "pdf" in n or "export" in n:
        return render
    if "notes" in n:
        return mr.get("speaker_notes")
    if "compliance" in n or "check" in n:
        return env.get("compliance_checks")
    return None


def fill_contract(contract_fields: list[str], envelope: dict[str, Any]) -> dict[str, Any]:
    out = {}
    flat = flatten(envelope)
    for name in contract_fields:
        if name in envelope:
            out[name] = envelope[name]
        elif name in flat:
            out[name] = flat[name]
        else:
            out[name] = _semantic(name, envelope)
    return out


def _contract_fields(contract: Any) -> list[str]:
    if isinstance(contract, list):
        return [str(x) for x in contract]
    if isinstance(contract, dict):
        for k in ("required", "fields", "output_contract", "schema", "properties"):
            v = contract.get(k)
            if isinstance(v, list):
                return [str(x) for x in v]
            if isinstance(v, dict):
                return list(v.keys())
        return list(contract.keys())
    return []

def run(input_dir: Path, output_dir: Path, case_id_override: str | None = None) -> int:
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir = Path("/app/work") if Path("/app/work").exists() else (output_dir.parent / "_work")
    work_dir.mkdir(parents=True, exist_ok=True)

    change_log: list[dict[str, Any]] = []
    exceptions: list[dict[str, Any]] = []
    limitations: list[str] = []
    uncertainty: list[dict[str, Any]] = []
    quality_checks: list[dict[str, Any]] = []
    workflow: list[dict[str, Any]] = []

    def log_change(msg: str) -> None:
        change_log.append({"at": utc_now(), "change": msg})

    disc = discover_inputs(input_dir)
    case = disc["case"]
    workorder = disc["workorder"]
    case_id = (case_id_override or case.get("case_id") or case.get("id")
               or input_dir.name or "case")
    workflow.append({"step": "discover_inputs", "ok": True,
                     "sources": [str(p) for p in disc["sources"]],
                     "decks": [str(p) for p in disc["decks"]],
                     "template": str(disc["template"]) if disc["template"] else None,
                     "starting_deck": str(disc["starting_deck"]) if disc["starting_deck"] else None,
                     "workorder_found": bool(workorder),
                     "material_found": bool(disc["material"]),
                     "primary": str(disc["primary"]) if disc["primary"] else None})

    if disc["primary"] is None:
        limitations.append("No readable paper/text/table source found under input; cannot build a grounded deck.")
        result = _failed_envelope(case_id, "no source material found", exceptions, limitations)
        _write_result(output_dir, result)
        return 1

    images_dir = work_dir / "extracted_images"
    try:
        model = paper_extract.extract(disc["primary"], images_dir=images_dir)
        workflow.append({"step": "extract", "ok": True, "kind": model.source_kind,
                         "pages": model.page_count, "sections": len(model.sections),
                         "figures": len(model.figures), "sentences": len(model.sentences)})
    except Exception as exc:
        exceptions.append({"stage": "extract", "error": str(exc), "trace": traceback.format_exc()[-800:]})
        limitations.append("Source extraction failed; returned a partial result without a deck.")
        result = _failed_envelope(case_id, "extraction failed", exceptions, limitations)
        _write_result(output_dir, result)
        return 1

    if model.warnings:
        for w in model.warnings:
            uncertainty.append({"type": "extraction_warning", "detail": w})

    constraints = derive_constraints(case, disc["task_text"], workorder)
    workflow.append({"step": "constraints", "ok": True, "constraints": constraints})
    try:
        deck = outline_plan.plan_deck(model, constraints)
        workflow.append({"step": "plan", "ok": True, "slides": len(deck.slides),
                         "exact_expected": constraints.get("exact_slides")})
    except Exception as exc:
        exceptions.append({"stage": "plan", "error": str(exc), "trace": traceback.format_exc()[-800:]})
        limitations.append("Narrative planning failed; no deck produced.")
        result = _failed_envelope(case_id, "planning failed", exceptions, limitations)
        _write_result(output_dir, result)
        return 1
    for w in deck.warnings:
        quality_checks.append({"check": "plan_warning", "detail": w})

    preserve_report = {"items": [], "bullets_added": 0}
    if constraints.get("must_preserve"):
        try:
            preserve_report = ensure_preserved(model, deck, constraints["must_preserve"])
            if preserve_report.get("bullets_added"):
                log_change("re-attached %d grounded bullet(s) to keep must-preserve numbers/references"
                           % preserve_report["bullets_added"])
        except Exception as exc:
            exceptions.append({"stage": "preserve", "error": str(exc)})

    # --- v2.1: make the audit trail (change_log / uncertainty) reflect this run ---
    log_change("planned %d slides from %d sentences, %d sections, %d figures, %d numeric claims; constraints exact_slides=%s max_slides=%s"
               % (len(deck.slides), len(model.sentences), len(model.sections),
                  len(model.figures), len(model.numbers), constraints.get("exact_slides"),
                  constraints.get("max_slides")))
    for w in deck.warnings:
        log_change("planner warning: %s" % w)
    items = preserve_report.get("items", [])
    if items:
        present = sum(1 for it in items if it.get("present", True))
        log_change("must_preserve tokens checked: %d/%d present (%s)"
                   % (present, len(items), ", ".join(it.get("token", "?") for it in items)))
        for it in items:
            if not it.get("present", True):
                uncertainty.append({"type": "must_preserve_missing",
                                    "detail": "must_preserve token '%s' was not found in the finished deck text" % it.get("token")})

    media = _build_media(model)
    layouts = layout_mod.build_layouts(deck, media)
    workflow.append({"step": "layout", "ok": True, "layouts": len(layouts)})

    template_path = str(disc["template"]) if disc["template"] else None
    if build_pptx is not None:
        theme = build_pptx.load_theme(template_path, language=model.language)
    else:
        theme = _fallback_theme(template_path, model.language)
    if theme.template_used:
        log_change("adopted template %s (size, theme fonts, placeholder layouts)" % Path(theme.template_used).name)
        try:
            from pptx import Presentation
            n_existing = len(Presentation(template_path).slides)
        except Exception:
            try:
                import zipfile
                with zipfile.ZipFile(template_path) as z:
                    n_existing = len([n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)])
            except Exception:
                n_existing = 0
        if n_existing:
            log_change("template had %d existing slide(s); reused its master/theme/layouts and regenerated content pages (adaptation)" % n_existing)
    if disc["starting_deck"] and str(disc["starting_deck"]) != template_path:
        log_change("adaptation starting deck supplied (%s); its master/theme informed layout choice while content pages were regenerated from the paper"
                   % Path(str(disc["starting_deck"])).name)
    for w in (theme.warnings or []):
        uncertainty.append({"type": "font_template_warning", "detail": w})

    deck_path = output_dir / ("%s_presentation.pptx" % _safe(case_id))
    build_mode = "geometry"
    build_info: dict[str, Any] = {}
    if not _have_pptx():
        import pptx_stdlib
        sc_w, sc_h = (theme.slide_w_in, theme.slide_h_in) if theme.template_used else (layout_mod.SLIDE_W, layout_mod.SLIDE_H)
        build_info = pptx_stdlib.build(layouts, str(deck_path), theme, sc_w, sc_h)
        build_mode = "stdlib"
    else:
        try:
            if template_path:
                build_info = build_pptx.build_pptx_template(layouts, str(deck_path), theme, template_path)
                build_mode = "template"
            else:
                build_info = build_pptx.build_pptx(layouts, str(deck_path), theme)
                build_mode = "geometry"
        except Exception as exc:
            exceptions.append({"stage": "build_pptx", "error": str(exc), "trace": traceback.format_exc()[-800:]})
            try:
                build_info = build_pptx.build_pptx(layouts, str(deck_path), theme)
                build_mode = "geometry_fallback"
                limitations.append("Template placeholder build failed; fell back to geometry build (theme size kept).")
            except Exception as exc2:
                exceptions.append({"stage": "build_pptx_fallback", "error": str(exc2), "trace": traceback.format_exc()[-800:]})
                import pptx_stdlib
                build_info = pptx_stdlib.build(layouts, str(deck_path), theme, layout_mod.SLIDE_W, layout_mod.SLIDE_H)
                build_mode = "stdlib_fallback"
    log_change("built editable PPTX from planned layouts (mode=%s)" % build_mode)
    if build_info.get("placeholder_fallbacks"):
        uncertainty.append({"type": "placeholder_fallback",
                            "detail": "%s layout element(s) had no matching template placeholder and were written as text boxes"
                                      % build_info.get("placeholder_fallbacks")})
    if abs(theme.slide_w_in - layout_mod.SLIDE_W) > 0.01 or abs(theme.slide_h_in - layout_mod.SLIDE_H) > 0.01:
        uncertainty.append({"type": "slide_size",
                            "detail": "deck size is %.2fx%.2f in (template), not the default 16:9 %.2fx%.2f; previews scaled to match"
                                      % (theme.slide_w_in, theme.slide_h_in, layout_mod.SLIDE_W, layout_mod.SLIDE_H)})
    workflow.append({"step": "build_pptx", "ok": True, "out": str(deck_path),
                     "slides": build_info.get("slides"), "mode": build_mode,
                     "placeholder_fallbacks": build_info.get("placeholder_fallbacks")})

    presentation_path = output_dir / "presentation.pptx"
    try:
        shutil.copyfile(deck_path, presentation_path)
        log_change("wrote canonical artifact presentation.pptx (copy of the deck)")
    except Exception as exc:
        exceptions.append({"stage": "canonical_copy", "error": str(exc)})

    render_dir = output_dir / "rendered"
    render_dir.mkdir(parents=True, exist_ok=True)
    preview_layouts = layouts
    if theme.template_used and (abs(theme.slide_w_in - layout_mod.SLIDE_W) > 0.01
                                or abs(theme.slide_h_in - layout_mod.SLIDE_H) > 0.01):
        preview_layouts = [layout_mod.scale_layout(l, theme.slide_w_in, theme.slide_h_in) for l in layouts]
        quality_checks.append({"check": "slide_size", "ok": True,
                               "detail": "template size %sx%sin; previews scaled to match"
                                         % (round(theme.slide_w_in, 2), round(theme.slide_h_in, 2))})
    geo = {"slides": [], "contact_sheet": None, "overflow": []}
    try:
        geo = preview_render.render_all(preview_layouts, str(render_dir / "preview"),
                                        canvas_w_in=theme.slide_w_in, canvas_h_in=theme.slide_h_in)
    except Exception as exc:
        exceptions.append({"stage": "preview_render", "error": str(exc), "trace": traceback.format_exc()[-500:]})
        limitations.append("Geometry preview renderer unavailable.")
    overflow = geo.get("overflow", [])
    if overflow:
        quality_checks.append({"check": "text_overflow", "ok": False, "items": overflow[:20]})
        limitations.append("%d text element(s) estimated to overflow their box; check rendered slides." % len(overflow))
    else:
        quality_checks.append({"check": "text_overflow", "ok": True})

    preview_pngs = geo.get("slides", [])
    contact = geo.get("contact_sheet")

    pdf_info = try_render_pdf(deck_path, render_dir)
    render_kind = "geometry_preview"
    if pdf_info.get("ok"):
        render_kind = "libreoffice_pdf"
        pdf_pngs = pdf_to_pngs(pdf_info["pdf"], render_dir)
        if pdf_pngs:
            preview_pngs = pdf_pngs
    else:
        composed = compose_pdf_from_images(geo.get("slides", []), render_dir / "export.pdf")
        if composed.get("ok"):
            pdf_info = composed
            render_kind = "composed_pdf_from_previews"
            uncertainty.append({"type": "render_fallback",
                                "detail": "No LibreOffice on PATH; PDF composed from per-slide geometry previews (layout-faithful, not a font-true office render)."})
        else:
            uncertainty.append({"type": "render_fallback", "detail": "PDF export unavailable: " + str(composed.get("error"))})
    pdf_verify = verify_pdf(pdf_info["pdf"]) if pdf_info.get("ok") else {"ok": False}
    quality_checks.append({"check": "export_pdf", "ok": bool(pdf_verify.get("ok")),
                           "detail": {"renderer": pdf_info.get("renderer"), "pages": pdf_verify.get("pages")}})
    blank_checks = _check_nonblank(preview_pngs)
    quality_checks.append({"check": "nonblank_previews", "ok": all(b["ok"] for b in blank_checks),
                           "detail": blank_checks})
    log_change("rendered %d slide preview(s) (%s); PDF export %s (%s page(s))"
               % (len(preview_pngs), render_kind,
                  "ok" if pdf_verify.get("ok") else "failed", pdf_verify.get("pages")))
    nonblank_ok = sum(1 for b in blank_checks if b.get("ok"))
    if blank_checks and nonblank_ok < len(blank_checks):
        uncertainty.append({"type": "blank_preview",
                            "detail": "%d of %d slide previews look blank; inspect rendered/preview/"
                                      % (len(blank_checks) - nonblank_ok, len(blank_checks))})
    workflow.append({"step": "render", "ok": True, "kind": render_kind,
                     "pdf": pdf_info.get("pdf"), "pdf_pages": pdf_verify.get("pages"),
                     "previews": len(preview_pngs)})

    editability = _verify_editable(deck_path)
    quality_checks.append({"check": "editability", **editability})

    speaker_notes = {i + 1: s.notes for i, s in enumerate(deck.slides)}
    evidence_map = build_evidence_map(deck, model)
    # v2.1: cover/agenda carry a source locator too (title/authorship & section list),
    # so the page-level evidence map has no un-sourced frame.
    try:
        first_sec = model.sections[0].title if model.sections else "Title"
        first_sent = model.sentences[0].text if model.sentences else (model.title or "")
        for row in evidence_map:
            if not row.get("evidence"):
                if row.get("role") == "cover":
                    row["evidence"] = [{"section": "Title", "page": 1,
                                        "quote": (model.title or first_sent)[:200],
                                        "note": "title and authorship"}]
                elif row.get("role") == "agenda":
                    titles = [s.title for s in model.sections][:6]
                    row["evidence"] = [{"section": "Section headings", "page": 1,
                                        "quote": " / ".join(titles)[:200]}] if titles else row.get("evidence", [])
        log_change("evidence map rows with locators: %d/%d"
                   % (sum(1 for r in evidence_map if r.get("evidence")), len(evidence_map)))
    except Exception as exc:
        exceptions.append({"stage": "evidence_map", "error": str(exc)})

    template_expected = bool(template_path)
    compliance_checks = _build_compliance(
        constraints, deck, build_mode, theme, editability, pdf_verify,
        evidence_map, speaker_notes, overflow, preserve_report, blank_checks,
        template_expected)
    compliance_ok = all(c.get("status") != "fail" for c in compliance_checks)

    status = "success"
    if overflow or model.source_kind == "unknown" or not pdf_verify.get("ok") or not compliance_ok:
        status = "partial"

    deck_summary = {
        "path": str(deck_path),
        "canonical_path": str(presentation_path),
        "format": "pptx",
        "slide_count": len(deck.slides),
        "editable": editability.get("ok", False),
        "build_mode": build_mode,
        "template_used": theme.template_used,
        "starting_deck": str(disc["starting_deck"]) if disc["starting_deck"] else None,
        "title_font": theme.title_font,
        "body_font": theme.body_font,
        "slide_size_in": [round(theme.slide_w_in, 3), round(theme.slide_h_in, 3)],
    }
    render_summary = {
        "kind": render_kind,
        "pdf": pdf_info.get("pdf"),
        "pdf_pages": pdf_verify.get("pages"),
        "pdf_verified": bool(pdf_verify.get("ok")),
        "previews": [Path(p).name for p in preview_pngs],
        "contact_sheet": Path(contact).name if contact else None,
        "preview_dir": str(render_dir),
        "pptx_sha256": sha256_file(deck_path),
    }
    main_result = {
        "deck": deck_summary,
        "slides": [s.to_dict() for s in deck.slides],
        "evidence_map": evidence_map,
        "speaker_notes": speaker_notes,
        "render": render_summary,
        "constraints": constraints,
        "compliance_checks": compliance_checks,
        "preservation": preserve_report,
    }
    input_identity = {
        "case_id": case_id,
        "primary_source": {"name": Path(model.source_path).name, "sha256": model.source_sha256,
                           "kind": model.source_kind, "pages": model.page_count},
        "all_sources": [{"name": p.name, "sha256": sha256_file(p)} for p in disc["sources"]],
        "template": Path(template_path).name if template_path else None,
        "starting_deck": Path(str(disc["starting_deck"])).name if disc["starting_deck"] else None,
        "workorder_present": bool(workorder),
        "material_present": bool(disc["material"]),
        "task_present": bool(disc["task_text"]),
    }
    runtime = {"skill_version": SKILL_VERSION, "generated_at": utc_now(),
               "python": sys.version.split()[0], "tools": _tool_versions(),
               "cwd": str(Path.cwd())}

    envelope = {
        "schema": SCHEMA, "skill_version": SKILL_VERSION, "case_id": case_id,
        "status": status, "title": deck.title, "audience": deck.audience,
        "language": deck.language, "input_identity": input_identity,
        "main_result": main_result,
        "evidence_map": evidence_map, "evidence": evidence_map, "content_map": evidence_map,
        "deck": deck_summary, "render": render_summary, "export_artifact": render_summary,
        "slides": [s.to_dict() for s in deck.slides],
        "compliance_checks": compliance_checks,
        "uncertainty": uncertainty, "exceptions": exceptions, "limitations": limitations,
        "quality_checks": quality_checks, "workflow": workflow, "change_log": change_log,
        "runtime": runtime, "contract": {"declared_fields": [], "populated": {}},
    }
    envelope["editable_source"] = deck_summary

    if disc["contract"]:
        fields = _contract_fields(disc["contract"])
        populated = fill_contract(fields, envelope)
        for f, v in populated.items():
            if v is None:
                limitations.append("output_contract field '%s' could not be derived from available evidence (set null)." % f)
        envelope["contract"]["declared_fields"] = fields
        envelope["contract"]["populated"] = populated
        envelope.update({k: v for k, v in populated.items() if k not in envelope})
        envelope["case_id"] = case_id

    for key in ("case_id", "status", "main_result", "evidence", "render"):
        envelope.setdefault(key, envelope.get("main_result") if key == "evidence" else None)

    _write_result(output_dir, envelope, preview_pngs, contact, evidence_map)
    log_change("wrote result.json + evidence_map.json + speaker_notes.json + REPORT.md")
    try:
        _write_aux_records(output_dir, case_id, deck, constraints, evidence_map, change_log)
    except Exception as exc:
        exceptions.append({"stage": "aux_records", "error": str(exc)})

    print(json.dumps({
        "status": status, "case_id": case_id, "slides": len(deck.slides),
        "deck": str(deck_path), "canonical": str(presentation_path),
        "render_kind": render_kind, "pdf_pages": pdf_verify.get("pages"),
        "previews": len(preview_pngs), "overflow": len(overflow),
        "limitations": len(limitations), "exceptions": len(exceptions),
        "compliance_ok": compliance_ok,
    }, ensure_ascii=False))
    return 0 if status in ("success", "partial") else 1


def _build_compliance(constraints, deck, build_mode, theme, editability,
                      pdf_verify, evidence_map, speaker_notes, overflow,
                      preserve_report, blank_checks, template_expected=False) -> list[dict[str, Any]]:
    checks = []

    def add(name, ok, detail):
        checks.append({"check": name, "status": "ok" if ok else "fail", "detail": detail})

    exact = constraints.get("exact_slides")
    if exact:
        add("slide_count", len(deck.slides) == int(exact),
            {"expected": int(exact), "actual": len(deck.slides)})
    else:
        mx = constraints.get("max_slides")
        add("slide_count", (not mx) or len(deck.slides) <= int(mx),
            {"max": mx, "actual": len(deck.slides)})

    add("deck_editable", bool(editability.get("ok")), editability)
    if template_expected:
        tpl_ok = bool(theme.template_used) and build_mode in ("template", "stdlib")
        tpl_detail = {"build_mode": build_mode, "template_used": theme.template_used,
                      "slide_size_in": [round(theme.slide_w_in, 2), round(theme.slide_h_in, 2)]}
    else:
        tpl_ok = True
        tpl_detail = {"build_mode": build_mode, "template_used": None,
                      "note": "no template/deck supplied; clean geometry build is acceptable"}
    add("template_inherited", tpl_ok, tpl_detail)
    add("export_pdf", bool(pdf_verify.get("ok")),
        {"pages": pdf_verify.get("pages"), "verifier": pdf_verify.get("verifier")})
    noncover = [r for r in evidence_map if r.get("role") not in ("cover", "agenda")]
    with_ev = [r for r in noncover if r.get("evidence")]
    add("evidence_map", len(with_ev) >= max(1, len(noncover) - 1) if noncover else True,
        {"content_slides": len(noncover), "with_locator": len(with_ev)})
    notes_present = sum(1 for v in speaker_notes.values() if v and (v.get("cues") or v.get("sources")))
    add("speaker_notes", notes_present >= len(deck.slides) - 1,
        {"slides_with_notes": notes_present, "slides": len(deck.slides)})
    add("text_overflow", not overflow, {"overflow_items": len(overflow)})
    add("nonblank_previews", all(b.get("ok") for b in blank_checks) if blank_checks else False,
        {"checked": len(blank_checks)})
    must = constraints.get("must_preserve")
    if must:
        items = preserve_report.get("items", [])
        missing = [it["token"] for it in items if not it.get("present", True)]
        add("source_preservation", not missing,
            {"required": must, "missing": missing,
             "repaired_bullets": preserve_report.get("bullets_added", 0)})
    return checks


def _build_media(model) -> dict[str, Any]:
    by_label, by_page = {}, {}
    for fig in model.figures:
        if fig.image_path and fig.page is not None:
            by_page.setdefault(fig.page, []).append(fig.image_path)
        if fig.image_path and fig.kind == "figure":
            by_label[fig.label] = {"path": fig.image_path, "label": fig.label, "caption": fig.caption}
    return {"by_label": by_label, "by_page": by_page}


def _check_nonblank(paths: list[str]) -> list[dict[str, Any]]:
    out = []
    try:
        from PIL import Image
        from collections import Counter
        for p in paths:
            try:
                im = Image.open(p).convert("RGB")
                w, h = im.size
                c = Counter(im.getdata())
                bg = c.most_common(1)[0][0]
                nonbg = sum(v for k, v in c.items() if k != bg)
                frac = nonbg / (w * h)
                out.append({"slide": Path(p).name, "ok": frac > 0.005, "ink_fraction": round(frac, 4)})
            except Exception as exc:
                out.append({"slide": Path(p).name, "ok": False, "error": str(exc)})
    except Exception:
        pass
    return out


def _verify_editable(deck_path: Path) -> dict[str, Any]:
    try:
        from pptx import Presentation
        prs = Presentation(str(deck_path))
        total_text_shapes, slides = 0, 0
        for s in prs.slides:
            slides += 1
            for sh in s.shapes:
                if sh.has_text_frame and sh.text_frame.text.strip():
                    total_text_shapes += 1
        return {"ok": slides > 0 and total_text_shapes > 0, "slides": slides,
                "text_shapes": total_text_shapes, "verifier": "python-pptx"}
    except Exception:
        try:
            import zipfile
            with zipfile.ZipFile(str(deck_path)) as z:
                slide_names = [n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)]
                text_runs = 0
                for n in slide_names:
                    xml = z.read(n).decode("utf-8", "ignore")
                    text_runs += len(re.findall(r"<a:t[ >]", xml))
            return {"ok": len(slide_names) > 0 and text_runs > 0,
                    "slides": len(slide_names), "text_shapes": text_runs, "verifier": "ooxml-stdlib"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


def _fallback_theme(template_path, language):
    import zipfile
    th = layout_mod.Theme(warnings=[])
    if language == "zh":
        try:
            import matplotlib.font_manager as fm
            names = {f.name for f in fm.fontManager.ttflist}
            for cand in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "STSong"):
                if cand in names:
                    th.title_font = th.body_font = cand
                    break
        except Exception:
            pass
    if template_path and Path(template_path).exists():
        try:
            with zipfile.ZipFile(template_path) as z:
                pres = z.read("ppt/presentation.xml").decode("utf-8", "ignore")
                m = re.search(r'<p:sldSz[^>]*cx="(\d+)"[^>]*cy="(\d+)"', pres)
                if m:
                    th.slide_w_in = int(m.group(1)) / 914400.0
                    th.slide_h_in = int(m.group(2)) / 914400.0
                for n in z.namelist():
                    if n.startswith("ppt/theme/") and n.endswith(".xml"):
                        xml = z.read(n).decode("utf-8", "ignore")
                        mm = re.search(r'<a:majorFont>.*?typeface="([^"]+)"', xml, re.S)
                        if mm and mm.group(1) and language != "zh":
                            th.title_font = mm.group(1)
                        break
                th.template_used = template_path
        except Exception as exc:
            th.warnings.append("fallback theme read failed: %s" % exc)
    return th


def _have_pptx() -> bool:
    try:
        import pptx
        return True
    except Exception:
        return False


def _tool_versions() -> dict[str, str]:
    vers = {}
    for mod, name in [("pptx", "python-pptx"), ("fitz", "pymupdf"), ("pypdf", "pypdf"),
                      ("PIL", "Pillow"), ("matplotlib", "matplotlib")]:
        try:
            m = __import__(mod)
            vers[name] = getattr(m, "__version__", "unknown")
        except Exception:
            vers[name] = "missing"
    return vers


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name))[:60] or "case"


def _write_aux_records(output_dir: Path, case_id, deck, constraints, evidence_map, change_log) -> None:
    """Write separate, easy-to-audit plan (with timing) and change-log records,
    so a reviewer can check the slide plan, per-slide time budget and the exact
    changes without parsing the full result.json."""
    exact = constraints.get("exact_slides") or constraints.get("max_slides") or len(deck.slides)
    duration = constraints.get("duration_min") or constraints.get("duration")
    total_sec = None
    if duration:
        try:
            total_sec = float(duration) * 60.0
        except Exception:
            total_sec = None
    per_sec = (total_sec / len(deck.slides)) if (total_sec and deck.slides) else None
    plan = {
        "case_id": case_id,
        "audience": deck.audience,
        "language": deck.language,
        "requested_slides": exact,
        "actual_slides": len(deck.slides),
        "duration_min": constraints.get("duration_min") or constraints.get("duration"),
        "seconds_per_slide": round(per_sec, 1) if per_sec else None,
        "slides": [],
    }
    for i, s in enumerate(deck.slides, 1):
        plan["slides"].append({
            "page": i, "role": s.role, "claim": s.title,
            "subtitle": s.subtitle, "bullet_count": len(s.bullets or []),
            "figure_refs": s.figure_refs,
            "planned_seconds": round(per_sec, 1) if per_sec else None,
            "has_notes": bool((s.notes or {}).get("cues") or (s.notes or {}).get("sources")),
        })
    (output_dir / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "change_log.json").write_text(json.dumps(change_log, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_result(output_dir: Path, env: dict[str, Any],
                  previews: list[str] | None = None, contact: str | None = None,
                  evidence_map: list | None = None) -> None:
    (output_dir / "result.json").write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
    if evidence_map is not None:
        (output_dir / "evidence_map.json").write_text(
            json.dumps(evidence_map, ensure_ascii=False, indent=2), encoding="utf-8")
    mr = env.get("main_result", {})
    if isinstance(mr, dict) and mr.get("speaker_notes"):
        (output_dir / "speaker_notes.json").write_text(
            json.dumps(mr["speaker_notes"], ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "REPORT.md").write_text(_report_md(env), encoding="utf-8")


def _report_md(env: dict[str, Any]) -> str:
    lines = ["# %s" % env.get("title", "Presentation"), ""]
    lines.append("- Case: `%s`" % env.get("case_id"))
    lines.append("- Status: **%s**" % env.get("status"))
    dk = env.get("deck", {}) or {}
    lines.append("- Deck: `%s` (%s slides, editable=%s, build=%s)"
                 % (Path(dk.get("path", "")).name, dk.get("slide_count", "?"), dk.get("editable"), dk.get("build_mode")))
    rn = env.get("render", {}) or {}
    lines.append("- PDF export: `%s` (pages=%s, verified=%s)"
                 % (Path(str(rn.get("pdf", ""))).name, rn.get("pdf_pages"), rn.get("pdf_verified")))
    lines.append("")
    em = env.get("evidence_map", []) or []
    lines.append("## Page-level evidence map")
    lines.append("")
    lines.append("| Page | Role | Claim | Source |")
    lines.append("|---|---|---|---|")
    for row in em:
        ev = row.get("evidence") or []
        loc = "; ".join("%s" % e.get("section") + (" p.%s" % e.get("page") if e.get("page") else "") for e in ev[:2]) or "-"
        claim = (row.get("claim") or "")[:80]
        lines.append("| %s | %s | %s | %s |" % (row.get("page"), row.get("role"), claim, loc))
    cc = env.get("compliance_checks", []) or []
    if cc:
        lines.append("")
        lines.append("## Compliance checks")
        lines.append("")
        lines.append("| Check | Status | Detail |")
        lines.append("|---|---|---|")
        for c in cc:
            d = c.get("detail")
            ds = json.dumps(d, ensure_ascii=False) if isinstance(d, (dict, list)) else str(d)
            lines.append("| %s | %s | %s |" % (c.get("check"), c.get("status"), ds[:120]))
    if env.get("limitations"):
        lines.append("")
        lines.append("## Limitations")
        for l in env["limitations"]:
            lines.append("- %s" % l)
    return "\n".join(lines) + "\n"


def _failed_envelope(case_id: str, reason: str, exceptions, limitations) -> dict[str, Any]:
    return {
        "schema": SCHEMA, "skill_version": SKILL_VERSION, "case_id": case_id,
        "status": "partial", "input_identity": {}, "main_result": {},
        "evidence": [], "evidence_map": [], "content_map": [], "deck": None,
        "render": None, "export_artifact": None, "editable_source": None,
        "slides": [], "uncertainty": [], "exceptions": exceptions,
        "limitations": limitations or [reason], "quality_checks": [],
        "compliance_checks": [], "workflow": [], "change_log": [],
        "runtime": {"generated_at": utc_now()},
        "contract": {"declared_fields": [], "populated": {}},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Paper -> academic presentation")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--case-id", default=None)
    args = ap.parse_args()
    try:
        return run(Path(args.input), Path(args.output), args.case_id)
    except Exception as exc:
        out = Path(args.output)
        out.mkdir(parents=True, exist_ok=True)
        env = _failed_envelope(args.case_id or "case", "unhandled exception",
                               [{"stage": "main", "error": str(exc), "trace": traceback.format_exc()[-1200:]}], [])
        _write_result(out, env)
        print(json.dumps({"status": "failed", "error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
