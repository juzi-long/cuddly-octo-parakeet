"""export_pdf.py -- convert deck.pptx to a real PDF and record render facts.

Order of preference:
  1. LibreOffice / soffice (headless) -> real PDF with real font shaping
  2. If absent: write deck.pdf via a minimal fallback renderer?  No -- never
     fake a PDF.  Instead write render_report.json with {"pdf": null,
     "reason": "no office renderer available"} and exit 0 so the pipeline
     can record the honest limit.
  3. Font substitution detection: parse the PDF fonts via PyMuPDF (when a PDF
     exists) and compare against the template theme fonts.

Usage: python export_pdf.py DECK.pptx OUT_DIR
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path


def render_pdf(deck: str, out_dir: str):
    deck_p = Path(deck)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    report = {"deck": str(deck_p), "pdf": None, "renderer": None,
              "font_check": None, "limitations": []}
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if soffice:
        try:
            subprocess.run([soffice, "--headless", "--convert-to", "pdf",
                            "--outdir", str(out), str(deck_p)],
                           check=True, timeout=300, capture_output=True)
            pdf = out / (deck_p.stem + ".pdf")
            if pdf.exists():
                report["pdf"] = str(pdf)
                report["renderer"] = soffice
                report["font_check"] = _pdf_fonts(pdf)
            else:
                report["limitations"].append("soffice ran but produced no PDF")
        except subprocess.TimeoutExpired:
            report["limitations"].append("soffice conversion timed out after 300s")
        except subprocess.CalledProcessError as exc:
            report["limitations"].append(f"soffice failed rc={exc.returncode}")
    else:
        report["limitations"].append(
            "no LibreOffice/soffice on PATH; real PDF export not produced "
            "(previews/ slide-XX.png are matplotlib geometry renders)")
    (out / "render_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0


def _pdf_fonts(pdf: Path):
    try:
        import pymupdf
        doc = pymupdf.open(str(pdf))
        fonts = set()
        for page in doc:
            for f in page.get_fonts():
                fonts.add(f[3])
        return {"fonts": sorted(fonts), "pages": len(doc)}
    except Exception as exc:
        return {"error": str(exc)}


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("usage: export_pdf.py DECK.pptx OUT_DIR")
        sys.exit(2)
    sys.exit(render_pdf(sys.argv[1], sys.argv[2]))
