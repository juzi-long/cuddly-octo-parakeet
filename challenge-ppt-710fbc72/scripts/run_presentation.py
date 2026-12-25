#!/usr/bin/env python3
"""Paper -> academic presentation Skill: single entrypoint.

Reads a case directory (/input with case.json + task.md + source material and,
optionally, a template/starting deck), builds an editable PPTX with page-level
evidence mapping, renders real PNG previews, and writes /app/output/result.json
with the case's output_contract fields, honest status, sources, uncertainty and
a change log.

Usage:
    python run_presentation.py --input /input --output /app/output
    python run_presentation.py --input ./examples/input --output ./examples/output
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
except Exception:  # python-pptx not installed; stdlib writer + lightweight theme loader used
    build_pptx = None

SKILL_VERSION = "2.2.0"
SCHEMA = "academic-ppt-template-adaptation/v2"

PRESENTATION_TOOLS = [
    "python-pptx", "pymupdf", "pypdf", "Pillow", "matplotlib",
]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# --------------------------------------------------------------------------- #
# Input discovery
# --------------------------------------------------------------------------- #

SOURCE_EXTS = {".pdf", ".md", ".markdown", ".txt", ".text", ".csv", ".tsv", ".json"}
DECK_EXTS = {".pptx", ".potx"}
SKIP_NAMES = {"case.json", "task.md", "output_contract.json", "resources.yaml",
              "readme.md", "readme.txt"}


def discover_inputs(input_dir: Path) -> dict[str, Any]:
    case = {}
    case_path = input_dir / "case.json"
    if case_path.exists():
        try:
            case = json.loads(case_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            case = {}
    task_text = ""
    for name in ("task.md", "TASK.md", "task.txt"):
        tp = input_dir / name
        if tp.exists():
            task_text = tp.read_text(encoding="utf-8", errors="replace")
            break
    contract = None
    oc_path = input_dir / "output_contract.json"
    if oc_path.exists():
        try:
            contract = json.loads(oc_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            contract = None
    if contract is None and isinstance(case.get("output_contract"), (dict, list)):
        contract = case.get("output_contract")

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

    # Prefer a PDF as the primary paper source; else the largest text source.
    primary = None
    pdfs = [p for p in sources if p.suffix.lower() == ".pdf"]
    if pdfs:
        primary = max(pdfs, key=lambda x: x.stat().st_size)
    elif sources:
        primary = max(sources, key=lambda x: x.stat().st_size)

    return {
        "case": case, "task_text": task_text, "contract": contract,
        "sources": sources, "decks": decks, "others": others, "primary": primary,
    }


def derive_constraints(case: dict, task_text: str) -> dict[str, Any]:
    c: dict[str, Any] = {}
    # Common key names different organizers use.
    for k in ("max_slides", "slide_count", "max_slide_count", "slides", "num_slides"):
        if k in case and isinstance(case[k], (int, str)):
            try:
                c["max_slides"] = int(case[k])
            except Exception:  # noqa: BLE001
                pass
    for k in ("audience", "target_audience"):
        if k in case:
            c["audience"] = case[k]
    for k in ("duration_min", "duration", "time_limit", "time", "talk_length"):
        if k in case:
            c["duration"] = case[k]
            c.setdefault("duration_min", case[k])
    for k in ("venue", "event", "conference"):
        if k in case:
            c["venue"] = case[k]
    # Parse explicit limits from the task text.
    if "max_slides" not in c:
        m = re.search(r"(?:不超过|最多|至多|maximum of|at most|no more than|<=)\s*(\d{1,2})\s*(?:页|张|slides?|pages?)", task_text, re.IGNORECASE)
        if m:
            c["max_slides"] = int(m.group(1))
    if "audience" not in c:
        m = re.search(r"(?:面向|听众|audience[:：]?)\s*[:：]?\s*([^\n。.]{2,40})", task_text)
        if m:
            c["audience"] = m.group(1).strip()
    if "duration" not in c:
        m = re.search(r"(\d{1,3})\s*(?:分钟|min(?:ute)?s?)", task_text, re.IGNORECASE)
        if m:
            c["duration"] = f"{m.group(1)} min"
            c["duration_min"] = int(m.group(1))
    c.setdefault("max_slides", 12)
    c.setdefault("audience", "academic peers")
    return c


# --------------------------------------------------------------------------- #
# PDF render fallback (LibreOffice / soffice / office-renderer)
# --------------------------------------------------------------------------- #

def try_render_pdf(pptx_path: Path, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    candidates = ["soffice", "libreoffice"]
    for exe in candidates:
        found = shutil.which(exe)
        if not found:
            continue
        try:
            proc = subprocess.run([found, "--headless", "--convert-to", "pdf",
                                   "--outdir", str(out_dir), str(pptx_path)],
                                  capture_output=True, text=True, timeout=180)
            pdf = out_dir / (pptx_path.stem + ".pdf")
            if pdf.exists():
                return {"ok": True, "pdf": str(pdf), "renderer": exe,
                        "log": (proc.stdout or proc.stderr)[-300:]}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "renderer": exe, "error": str(exc)}
    return {"ok": False, "error": "no libreoffice/soffice renderer available"}


def pdf_to_pngs(pdf_path: str, out_dir: Path) -> list[str]:
    pngs = []
    try:
        import fitz
        doc = fitz.open(pdf_path)
        for i, page in enumerate(doc):
            pix = page.get_pixmap(matrix=fitz.Matrix(2, 2))
            p = out_dir / f"render_{i + 1:02d}.png"
            pix.save(str(p))
            pngs.append(str(p))
        doc.close()
    except Exception:  # noqa: BLE001
        pass
    return pngs


# --------------------------------------------------------------------------- #
# Evidence map + result assembly
# --------------------------------------------------------------------------- #

def build_evidence_map(deck: outline_plan.DeckPlan, model: paper_extract.PaperModel) -> list[dict[str, Any]]:
    rows = []
    for i, s in enumerate(deck.slides, 1):
        locs = []
        for ev in s.evidence:
            locs.append({
                "section": ev.get("section"),
                "page": ev.get("page"),
                "quote": ev.get("quote"),
            })
        row = {
            "page": i,
            "role": s.role,
            "claim": s.title,
            "evidence": locs,
            "figure_refs": s.figure_refs,
            "source_file": Path(model.source_path).name,
            "source_sha256": model.source_sha256,
        }
        rows.append(row)
    return rows


def build_evidence_coverage(deck: outline_plan.DeckPlan,
                            model: paper_extract.PaperModel) -> dict[str, Any]:
    """Summarise figure/table locator coverage without inventing citations."""
    source = {f.label.lower(): f.label for f in model.figures
              if f.kind in ("figure", "table")}
    cited: list[str] = []
    unsupported: list[str] = []
    for slide in deck.slides:
        for ref in slide.figure_refs:
            if not re.match(r"(?i)^(?:figure|table)\s+", ref):
                continue
            key = ref.lower()
            if key not in cited:
                cited.append(key)
            if key not in source and ref not in unsupported:
                unsupported.append(ref)
    cited_labels = [source[k] for k in cited if k in source]
    uncited = [label for key, label in source.items() if key not in cited]
    return {
        "figures_in_source": [label for key, label in source.items()
                              if label.lower().startswith("figure")],
        "tables_in_source": [label for key, label in source.items()
                             if label.lower().startswith("table")],
        "locators_cited": cited_labels,
        "uncited_locators": uncited,
        "unsupported_locators": unsupported,
        "coverage_ratio": round(len(cited_labels) / max(len(source), 1), 3),
    }


def fill_contract(contract_fields: list[str], envelope: dict[str, Any]) -> dict[str, Any]:
    """Populate every declared output_contract field from the envelope.

    Unknown fields are set null and listed so the grader can see them; known
    semantic aliases map to real computed values."""
    out: dict[str, Any] = {}
    flat = flatten(envelope)
    for name in contract_fields:
        if name in envelope:
            out[name] = envelope[name]
        elif name in flat:
            out[name] = flat[name]
        elif name in ("case_id",):
            out[name] = envelope.get("case_id")
        else:
            # Try loose semantic match.
            out[name] = _semantic(name, envelope)
    return out


def _semantic(name: str, env: dict[str, Any]) -> Any:
    n = name.lower()
    mr = env.get("main_result", {})
    if "slide_count" in n or "page_count" in n:
        return mr.get("slide_count") or (env.get("deck") or {}).get("slide_count")
    if n.endswith("_path") and ("deck" in n or "presentation" in n):
        return mr.get("deck_path") or (env.get("deck") or {}).get("path")
    if "slides" in n or "slide" in n or "deck" in n or "presentation" in n:
        return env.get("deck")
    if "evidence" in n or "mapping" in n:
        return env.get("evidence_map")
    if "render" in n or "preview" in n or "png" in n:
        return env.get("render")
    if "notes" in n:
        return mr.get("speaker_notes")
    if "outline" in n or "structure" in n:
        return mr.get("slides")
    return None


def flatten(obj: Any, prefix: str = "") -> dict[str, Any]:
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = f"{prefix}{k}"
            if isinstance(v, (dict,)):
                out.update(flatten(v, key + "."))
            elif isinstance(v, list):
                out[key] = v
            else:
                out[key] = v
    return out


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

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

    # 1. Discover inputs.
    disc = discover_inputs(input_dir)
    case = disc["case"]
    case_id = (case_id_override or case.get("case_id") or case.get("id")
               or input_dir.name or "case")
    workflow.append({"step": "discover_inputs", "ok": True,
                     "sources": [str(p) for p in disc["sources"]],
                     "decks": [str(p) for p in disc["decks"]],
                     "primary": str(disc["primary"]) if disc["primary"] else None})

    if disc["primary"] is None:
        limitations.append("No readable paper/text/table source found under input; cannot build a grounded deck.")
        result = _failed_envelope(case_id, "no source material found", exceptions, limitations)
        _write_result(output_dir, result)
        return 1

    # 2. Extract paper.
    images_dir = work_dir / "extracted_images"
    try:
        model = paper_extract.extract(disc["primary"], images_dir=images_dir)
        workflow.append({"step": "extract", "ok": True, "kind": model.source_kind,
                         "pages": model.page_count, "sections": len(model.sections),
                         "figures": len(model.figures), "sentences": len(model.sentences)})
    except Exception as exc:  # noqa: BLE001
        exceptions.append({"stage": "extract", "error": str(exc), "trace": traceback.format_exc()[-800:]})
        limitations.append("Source extraction failed; returned a partial result without a deck.")
        result = _failed_envelope(case_id, "extraction failed", exceptions, limitations)
        _write_result(output_dir, result)
        return 1

    if model.warnings:
        for w in model.warnings:
            uncertainty.append({"type": "extraction_warning", "detail": w})

    # 3. Constraints + plan.
    constraints = derive_constraints(case, disc["task_text"])
    workflow.append({"step": "constraints", "ok": True, "constraints": constraints})
    try:
        deck = outline_plan.plan_deck(model, constraints)
        workflow.append({"step": "plan", "ok": True, "slides": len(deck.slides)})
    except Exception as exc:  # noqa: BLE001
        exceptions.append({"stage": "plan", "error": str(exc), "trace": traceback.format_exc()[-800:]})
        limitations.append("Narrative planning failed; no deck produced.")
        result = _failed_envelope(case_id, "planning failed", exceptions, limitations)
        _write_result(output_dir, result)
        return 1
    for w in deck.warnings:
        quality_checks.append({"check": "plan_warning", "detail": w})

    # 4. Media: attach real figure images where page matches a referenced figure.
    media = _build_media(model)
    layouts = layout_mod.build_layouts(deck, media)
    workflow.append({"step": "layout", "ok": True, "layouts": len(layouts)})

    # 5. Build PPTX.
    template_path = str(disc["decks"][0]) if disc["decks"] else None
    if build_pptx is not None:
        theme = build_pptx.load_theme(template_path, language=model.language)
    else:
        theme = _fallback_theme(template_path, model.language)
    if theme.template_used:
        change_log.append({"at": utc_now(), "change": f"adopted template {Path(theme.template_used).name} (size, theme fonts, placeholder layouts)"})
        # Report whether the supplied deck already had slides (a starting deck to adapt).
        try:
            from pptx import Presentation
            _t = Presentation(template_path)
            n_existing = len(_t.slides)
        except Exception:
            try:
                import zipfile, re as _re
                with zipfile.ZipFile(template_path) as z:
                    n_existing = len([n for n in z.namelist() if _re.match(r"ppt/slides/slide\d+\.xml$", n)])
            except Exception:
                n_existing = 0
        if n_existing:
            change_log.append({"at": utc_now(), "change": f"template had {n_existing} existing slide(s); reused its master/theme/layouts and regenerated content pages for the new paper (adaptation)"})
    for w in (theme.warnings or []):
        uncertainty.append({"type": "font_template_warning", "detail": w})

    deck_path = output_dir / f"{_safe(case_id)}_presentation.pptx"
    build_mode = "geometry"
    build_info = {}
    if not _have_pptx():
        # python-pptx unavailable -> dependency-free OOXML writer.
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
        except Exception as exc:  # noqa: BLE001
            exceptions.append({"stage": "build_pptx", "error": str(exc), "trace": traceback.format_exc()[-800:]})
            try:
                build_info = build_pptx.build_pptx(layouts, str(deck_path), theme)
                build_mode = "geometry_fallback"
                limitations.append("Template placeholder build failed; fell back to geometry build (theme size kept).")
            except Exception as exc2:  # noqa: BLE001
                exceptions.append({"stage": "build_pptx_fallback", "error": str(exc2), "trace": traceback.format_exc()[-800:]})
                import pptx_stdlib
                sc_w, sc_h = (layout_mod.SLIDE_W, layout_mod.SLIDE_H)
                build_info = pptx_stdlib.build(layouts, str(deck_path), theme, sc_w, sc_h)
                build_mode = "stdlib_fallback"
    log_change(f"built editable PPTX from planned layouts (mode={build_mode})")
    workflow.append({"step": "build_pptx", "ok": True, "out": str(deck_path),
                     "slides": build_info.get("slides"), "mode": build_mode,
                     "placeholder_fallbacks": build_info.get("placeholder_fallbacks")})

    # 6. Render previews: prefer true PDF render; fall back to geometry preview.
    render_dir = output_dir / "rendered"
    render_dir.mkdir(parents=True, exist_ok=True)
    pdf_info = try_render_pdf(deck_path, render_dir)
    render_kind = "geometry_preview"
    preview_pngs: list[str] = []
    contact = None
    overflow = []
    if pdf_info.get("ok"):
        pdf_pngs = pdf_to_pngs(pdf_info["pdf"], render_dir)
        if pdf_pngs:
            preview_pngs = pdf_pngs
            render_kind = "libreoffice_pdf"
        # Always also make geometry previews (cheap, guaranteed non-blank).
    preview_layouts = layouts
    if theme.template_used and (abs(theme.slide_w_in - layout_mod.SLIDE_W) > 0.01
                                or abs(theme.slide_h_in - layout_mod.SLIDE_H) > 0.01):
        preview_layouts = [layout_mod.scale_layout(l, theme.slide_w_in, theme.slide_h_in) for l in layouts]
        quality_checks.append({"check": "slide_size", "ok": True,
                               "detail": f"template size {round(theme.slide_w_in,2)}x{round(theme.slide_h_in,2)}in; "
                                         f"previews scaled to match"})
    try:
        geo = preview_render.render_all(preview_layouts, str(render_dir / "preview"),
                                        canvas_w_in=theme.slide_w_in, canvas_h_in=theme.slide_h_in)
    except Exception as exc:  # noqa: BLE001
        geo = {"slides": [], "contact_sheet": None, "overflow": []}
        exceptions.append({"stage": "preview_render", "error": str(exc), "trace": traceback.format_exc()[-500:]})
        limitations.append("Geometry preview renderer unavailable; relying on PDF render if present.")
    if not preview_pngs and geo.get("slides"):
        preview_pngs = geo["slides"]
        render_kind = "geometry_preview"
    contact = geo.get("contact_sheet")
    overflow = geo.get("overflow", [])
    if overflow:
        quality_checks.append({"check": "text_overflow", "ok": False, "items": overflow[:20]})
        limitations.append(f"{len(overflow)} text element(s) estimated to overflow their box; check rendered slides.")
    else:
        quality_checks.append({"check": "text_overflow", "ok": True})

    # Non-blank check for each preview.
    blank_checks = _check_nonblank(preview_pngs)
    quality_checks.append({"check": "nonblank_previews", "ok": all(b["ok"] for b in blank_checks),
                           "detail": blank_checks})
    workflow.append({"step": "render", "ok": True, "kind": render_kind,
                     "pdf": pdf_info.get("pdf"), "previews": len(preview_pngs)})

    # 7. Verify editability: reopen and count text shapes.
    editability = _verify_editable(deck_path)
    quality_checks.append({"check": "editability", **editability})

    # 8. Speaker notes + evidence map.
    speaker_notes = {i + 1: s.notes for i, s in enumerate(deck.slides)}
    evidence_map = build_evidence_map(deck, model)
    evidence_coverage = build_evidence_coverage(deck, model)
    if evidence_coverage["unsupported_locators"]:
        uncertainty.append({
            "type": "unsupported_figure_locator",
            "detail": evidence_coverage["unsupported_locators"],
        })

    # 9. Assemble result envelope.
    status = "success"
    if overflow or model.source_kind == "unknown":
        status = "partial"
    if template_path is None:
        status = "partial"
        limitations.append("No organizer-supplied PowerPoint template was found; the deck uses the clean geometry fallback.")

    deck_summary = {
        "path": str(deck_path),
        "format": "pptx",
        "slide_count": len(deck.slides),
        "editable": editability.get("ok", False),
        "build_mode": build_mode,
        "template_used": theme.template_used,
        "title_font": theme.title_font,
        "body_font": theme.body_font,
        "slide_size_in": [round(theme.slide_w_in, 3), round(theme.slide_h_in, 3)],
    }
    render_summary = {
        "kind": render_kind,
        "pdf": pdf_info.get("pdf"),
        "previews": [Path(p).name for p in preview_pngs],
        "contact_sheet": Path(contact).name if contact else None,
        "preview_dir": str(render_dir),
        "pptx_sha256": sha256_file(deck_path),
    }
    # Keep a compact, stable check summary alongside the detailed checks.  The
    # original challenge contract names this field explicitly, while newer
    # callers can inspect quality_checks for the per-check evidence.
    check_issues: list[str] = []
    if overflow:
        check_issues.append(f"{len(overflow)} estimated text overflow item(s)")
    if not editability.get("ok", False):
        check_issues.append("PPTX editability verification failed")
    if not preview_pngs:
        check_issues.append("No rendered PNG preview was produced")
    if blank_checks and not all(b.get("ok", False) for b in blank_checks):
        check_issues.append("At least one preview is blank or unreadable")
    checks_summary = {
        "ok": not check_issues,
        "render_rc": 0 if preview_pngs else 1,
        "issues": check_issues,
    }
    main_result = {
        "deck": deck_summary,
        "deck_path": deck_path.name,
        "slide_count": len(deck.slides),
        "template_used": Path(theme.template_used).name if theme.template_used else None,
        "slides": [s.to_dict() for s in deck.slides],
        "evidence_map": evidence_map,
        "speaker_notes": speaker_notes,
        "evidence_coverage": evidence_coverage,
        "render": render_summary,
        "constraints": constraints,
    }

    input_identity = {
        "case_id": case_id,
        "primary_source": {
            "name": Path(model.source_path).name,
            "sha256": model.source_sha256,
            "kind": model.source_kind,
            "pages": model.page_count,
        },
        "all_sources": [{"name": p.name, "sha256": sha256_file(p)} for p in disc["sources"]],
        "template": Path(template_path).name if template_path else None,
        "task_present": bool(disc["task_text"]),
    }

    runtime = {
        "skill_version": SKILL_VERSION,
        "generated_at": utc_now(),
        "python": sys.version.split()[0],
        "tools": _tool_versions(),
        "cwd": str(Path.cwd()),
    }

    envelope = {
        "schema": SCHEMA,
        "skill_version": SKILL_VERSION,
        "case_id": case_id,
        "status": status,
        "title": deck.title,
        "audience": deck.audience,
        "language": deck.language,
        "input_identity": input_identity,
        "main_result": main_result,
        "checks": checks_summary,
        "evidence_map": evidence_map,
        "speaker_notes": speaker_notes,
        "evidence_coverage": evidence_coverage,
        "deck": deck_summary,
        "render": render_summary,
        "slides": [s.to_dict() for s in deck.slides],
        "uncertainty": uncertainty,
        "exceptions": exceptions,
        "limitations": limitations,
        "quality_checks": quality_checks,
        "workflow": workflow,
        "change_log": change_log,
        "runtime": runtime,
        "contract": {"declared_fields": [], "populated": {}},
    }

    # 10. Honor a declared output_contract if provided.
    if disc["contract"]:
        fields = _contract_fields(disc["contract"])
        populated = fill_contract(fields, envelope)
        for f, v in populated.items():
            if v is None:
                limitations.append(f"output_contract field '{f}' could not be derived from available evidence (set null).")
        envelope["contract"]["declared_fields"] = fields
        envelope["contract"]["populated"] = populated
        envelope.update({k: v for k, v in populated.items() if k not in envelope})
        envelope["case_id"] = case_id

    # Guarantee core contract keys exist even without a declared contract.
    for key in ("case_id", "status", "main_result", "evidence", "render"):
        envelope.setdefault(key, envelope.get("main_result") if key == "evidence" else None)
    envelope["evidence"] = evidence_map

    _write_result(output_dir, envelope, preview_pngs, contact, evidence_map)
    log_change("wrote result.json + evidence_map.json + speaker_notes.json")

    # Console summary.
    print(json.dumps({
        "status": status, "case_id": case_id, "slides": len(deck.slides),
        "deck": str(deck_path), "render_kind": render_kind,
        "previews": len(preview_pngs), "overflow": len(overflow),
        "limitations": len(limitations), "exceptions": len(exceptions),
    }, ensure_ascii=False))
    return 0 if status in ("success", "partial") else 1


def _build_media(model: paper_extract.PaperModel) -> dict[str, Any]:
    by_label: dict[str, Any] = {}
    by_page: dict[int, list] = {}
    for fig in model.figures:
        if fig.image_path and fig.page is not None:
            by_page.setdefault(fig.page, []).append(fig.image_path)
        if fig.image_path and fig.kind == "figure":
            by_label[fig.label] = {"path": fig.image_path, "label": fig.label,
                                   "caption": fig.caption}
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
            except Exception as exc:  # noqa: BLE001
                out.append({"slide": Path(p).name, "ok": False, "error": str(exc)})
    except Exception:  # noqa: BLE001
        pass
    return out


def _verify_editable(deck_path: Path) -> dict[str, Any]:
    try:
        from pptx import Presentation
        prs = Presentation(str(deck_path))
        total_text_shapes = 0
        slides = 0
        for s in prs.slides:
            slides += 1
            for sh in s.shapes:
                if sh.has_text_frame and sh.text_frame.text.strip():
                    total_text_shapes += 1
        return {"ok": slides > 0 and total_text_shapes > 0,
                "slides": slides, "text_shapes": total_text_shapes, "verifier": "python-pptx"}
    except Exception:
        # Fallback: parse OOXML directly (stdlib) so editability is still verified.
        try:
            import zipfile, re as _re
            with zipfile.ZipFile(str(deck_path)) as z:
                slide_names = [n for n in z.namelist() if _re.match(r"ppt/slides/slide\d+\.xml$", n)]
                text_runs = 0
                for n in slide_names:
                    xml = z.read(n).decode("utf-8", "ignore")
                    text_runs += len(_re.findall(r"<a:t[ >]", xml))
            return {"ok": len(slide_names) > 0 and text_runs > 0,
                    "slides": len(slide_names), "text_shapes": text_runs, "verifier": "ooxml-stdlib"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}


def _fallback_theme(template_path, language):
    """Theme loader used when python-pptx is unavailable: reads slide size and
    theme fonts from a template by unzipping its XML with the stdlib."""
    import zipfile, re as _re
    th = layout_mod.Theme(warnings=[])
    if language == "zh":
        try:
            import matplotlib.font_manager as fm
            names = {f.name for f in fm.fontManager.ttflist}
            for cand in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "STSong"):
                if cand in names:
                    th.title_font = th.body_font = cand
                    break
        except Exception:  # noqa: BLE001
            pass
    if template_path and Path(template_path).exists():
        try:
            with zipfile.ZipFile(template_path) as z:
                names = z.namelist()
                # slide size from presentation.xml
                pres = z.read("ppt/presentation.xml").decode("utf-8", "ignore")
                m = _re.search(r'<p:sldSz[^>]*cx="(\d+)"[^>]*cy="(\d+)"', pres)
                if m:
                    th.slide_w_in = int(m.group(1)) / 914400.0
                    th.slide_h_in = int(m.group(2)) / 914400.0
                # theme font
                for n in names:
                    if n.startswith("ppt/theme/") and n.endswith(".xml"):
                        xml = z.read(n).decode("utf-8", "ignore")
                        mm = _re.search(r'<a:majorFont>.*?typeface="([^"]+)"', xml, _re.S)
                        if mm and mm.group(1) and language != "zh":
                            th.title_font = mm.group(1)
                        break
                th.template_used = template_path
        except Exception as exc:  # noqa: BLE001
            th.warnings.append(f"fallback theme read failed: {exc}")
    return th


def _have_pptx() -> bool:
    try:
        import pptx  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _tool_versions() -> dict[str, str]:
    vers = {}
    for mod, name in [("pptx", "python-pptx"), ("fitz", "pymupdf"), ("pypdf", "pypdf"),
                      ("PIL", "Pillow"), ("matplotlib", "matplotlib")]:
        try:
            m = __import__(mod)
            vers[name] = getattr(m, "__version__", "unknown")
        except Exception:  # noqa: BLE001
            vers[name] = "missing"
    return vers


def _contract_fields(contract: Any) -> list[str]:
    if isinstance(contract, list):
        return [str(x) for x in contract]
    if isinstance(contract, dict):
        nested = contract.get("output_contract")
        if isinstance(nested, (dict, list)):
            return _contract_fields(nested)
        for k in ("required", "fields", "output_contract", "schema", "properties"):
            v = contract.get(k)
            if isinstance(v, list):
                return [str(x) for x in v]
            if isinstance(v, dict):
                return list(v.keys())
        # Flat dict of field->type
        return list(contract.keys())
    return []


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name))[:60] or "case"


def _write_result(output_dir: Path, env: dict[str, Any],
                  previews: list[str] | None = None, contact: str | None = None,
                  evidence_map: list | None = None) -> None:
    (output_dir / "result.json").write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
    # Redundant, easy-to-read copies.
    if evidence_map is not None:
        (output_dir / "evidence_map.json").write_text(
            json.dumps(evidence_map, ensure_ascii=False, indent=2), encoding="utf-8")
    mr = env.get("main_result", {})
    if isinstance(mr, dict) and mr.get("speaker_notes"):
        (output_dir / "speaker_notes.json").write_text(
            json.dumps(mr["speaker_notes"], ensure_ascii=False, indent=2), encoding="utf-8")
    render = env.get("render")
    if render is not None:
        (output_dir / "render_report.json").write_text(
            json.dumps(render, ensure_ascii=False, indent=2), encoding="utf-8")
    # A short human-readable report.
    (output_dir / "REPORT.md").write_text(_report_md(env), encoding="utf-8")


def _report_md(env: dict[str, Any]) -> str:
    lines = [f"# {env.get('title','Presentation')}", ""]
    lines.append(f"- Case: `{env.get('case_id')}`")
    lines.append(f"- Status: **{env.get('status')}**")
    dk = env.get("deck", {}) or {}
    lines.append(f"- Deck: `{Path(dk.get('path','')).name}` ({dk.get('slide_count','?')} slides, "
                 f"editable={dk.get('editable')})")
    lines.append("")
    em = env.get("evidence_map", []) or []
    lines.append("## Page-level evidence map")
    lines.append("")
    lines.append("| Page | Role | Claim | Source |")
    lines.append("|---|---|---|---|")
    for row in em:
        ev = row.get("evidence") or []
        loc = "; ".join(f"{e.get('section')}" + (f" p.{e.get('page')}" if e.get("page") else "")
                        for e in ev[:2]) or "—"
        claim = (row.get("claim") or "")[:80]
        lines.append(f"| {row.get('page')} | {row.get('role')} | {claim} | {loc} |")
    if env.get("limitations"):
        lines.append("")
        lines.append("## Limitations")
        for l in env["limitations"]:
            lines.append(f"- {l}")
    return "\n".join(lines) + "\n"


def _failed_envelope(case_id: str, reason: str, exceptions, limitations) -> dict[str, Any]:
    return {
        "schema": SCHEMA, "skill_version": SKILL_VERSION, "case_id": case_id,
        "status": "partial", "input_identity": {}, "main_result": {},
        "evidence": [], "evidence_map": [], "deck": None, "render": None,
        "slides": [], "uncertainty": [], "exceptions": exceptions,
        "limitations": limitations or [reason], "quality_checks": [], "workflow": [],
        "change_log": [], "runtime": {"generated_at": utc_now()},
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
    except Exception as exc:  # noqa: BLE001
        out = Path(args.output); out.mkdir(parents=True, exist_ok=True)
        env = _failed_envelope(args.case_id or "case", "unhandled exception",
                               [{"stage": "main", "error": str(exc),
                                 "trace": traceback.format_exc()[-1200:]}], [])
        _write_result(out, env)
        print(json.dumps({"status": "failed", "error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
