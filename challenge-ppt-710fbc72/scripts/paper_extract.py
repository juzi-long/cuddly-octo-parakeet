#!/usr/bin/env python3
"""Parse source research material into a structured, page-citable model.

Supports PDF (via PyMuPDF/pypdf), Markdown/plain text, and simple tabular
sources (CSV/TSV/JSON). The goal is not to "understand" the paper semantically
but to expose a faithful, locatable structure the rest of the pipeline can cite:
sections with page anchors, sentences, figures/tables with captions and page
numbers, and inline numeric claims. Everything downstream references these
locators so every slide line can be traced back to a source location.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


# --------------------------------------------------------------------------- #
# Locator + document model
# --------------------------------------------------------------------------- #

@dataclass
class Sentence:
    text: str
    section: str
    page: int | None
    char_start: int
    char_end: int

    def locator(self) -> dict[str, Any]:
        return {"section": self.section, "page": self.page, "quote": self.text}


@dataclass
class Section:
    title: str
    level: int
    text: str
    page: int | None
    start_index: int


@dataclass
class FigureItem:
    kind: str            # "figure" | "table" | "equation"
    label: str           # e.g. "Figure 1", "Table 2", "Eq. 3"
    caption: str
    page: int | None
    image_path: str | None = None

    def locator(self) -> dict[str, Any]:
        d = {"kind": self.kind, "label": self.label, "page": self.page}
        if self.caption:
            d["caption"] = self.caption
        return d


@dataclass
class PaperModel:
    source_path: str
    source_sha256: str
    source_kind: str                 # "pdf" | "markdown" | "text" | "table" | "unknown"
    title: str = ""
    authors: list[str] = field(default_factory=list)
    abstract: str = ""
    language: str = "en"
    page_count: int = 0
    sections: list[Section] = field(default_factory=list)
    figures: list[FigureItem] = field(default_factory=list)
    sentences: list[Sentence] = field(default_factory=list)
    full_text: str = ""
    numbers: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    images_dir: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "source_kind": self.source_kind,
            "title": self.title,
            "authors": self.authors,
            "abstract": self.abstract,
            "language": self.language,
            "page_count": self.page_count,
            "sections": [asdict(s) for s in self.sections],
            "figures": [f.locator() for f in self.figures],
            "sentence_count": len(self.sentences),
            "numbers": self.numbers,
            "warnings": self.warnings,
        }


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

CANONICAL_SECTION_ALIASES = {
    "abstract": ["abstract", "summary", "摘要", "概要"],
    "introduction": ["introduction", "background", "1 introduction", "1. introduction",
                     "引言", "前言", "背景", "绪论"],
    "related": ["related work", "background and related", "prior work", "相关工作", "研究现状"],
    "methods": ["method", "methods", "methodology", "materials and methods",
                "approach", "experimental setup", "materials & methods",
                "方法", "研究方法", "材料与方法", "实验方法", "方法学"],
    "results": ["results", "result", "findings", "experiments", "evaluation",
                "results and discussion", "结果", "实验结果", "结果与分析", "结果与讨论"],
    "discussion": ["discussion", "limitations", "analysis", "讨论", "分析", "局限性"],
    "conclusion": ["conclusion", "conclusions", "concluding remarks", "summary and conclusion",
                   "discussion and conclusion", "结论", "结论与展望", "总结", "总结与展望", "结语"],
    "references": ["references", "bibliography", "works cited", "参考文献"],
    "acknowledgments": ["acknowledgments", "acknowledgements", "funding", "致谢", "基金"],
}

SECTION_NUMBER_RE = re.compile(r"^\s*(?:(\d+(?:\.\d+)*)[\.\s\)]|([IVXLC]+)[\.\s\)])\s*(.+)$")
FIGURE_RE = re.compile(r"\b(Fig(?:ure)?\.?\s*\d+[a-zA-Z]?|Table\s*\d+[a-zA-Z]?|Eq(?:uation)?\.?\s*\(?\d+\)?)", re.IGNORECASE)
NUMBER_RE = re.compile(
    r"(?<![\w.])([-+]?\d[\d,]*(?:\.\d+)?(?:\s*[eE][-+]?\d+)?)\s*(%|‰|MPa|GPa|kPa|Pa|mm|cm|km|m\b|nm|µm|um|kg|g\b|mg|µg|ml|mL|L\b|s\b|ms|min|h\b|hr|°C|K\b|Hz|kHz|MHz|GHz|dB|mol|mM|µM|uM|nM|pM|rpm|x|×)?",
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _detect_language(text: str) -> str:
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if cjk == 0 and latin == 0:
        return "en"
    if cjk >= max(20, latin * 0.05):
        return "zh"
    return "en"


def _canonical_section(title: str) -> str:
    t = title.strip().lower().rstrip(":：. ")
    t = re.sub(r"^[\d.]+\s*", "", t)
    for canon, aliases in CANONICAL_SECTION_ALIASES.items():
        for a in aliases:
            if t == a or t.startswith(a + " ") or t.startswith(a + ":"):
                return canon
    return ""


def _looks_like_section_title(title: str) -> bool:
    t = title.strip()
    if not t:
        return False
    # Must contain at least 2 consecutive letters (Latin or CJK).
    if not re.search(r"[A-Za-z一-鿿]{2,}", t):
        return False
    # Reject pure numbers / axis-tick fragments / mostly punctuation.
    letters = len(re.findall(r"[A-Za-z一-鿿]", t))
    if letters < 2:
        return False
    if letters / max(len(t), 1) < 0.4:
        return False
    # Reject if title is a bare number-with-unit fragment like "0.5 MPa".
    if re.fullmatch(r"[\d.,\s]+(?:%|MPa|mm|cm|kg|s|K|°C)?", t):
        return False
    return True


def _split_authors(line: str) -> list[str]:
    line = re.sub(r"^\s*(?:by|authors?[:\s])", "", line, flags=re.IGNORECASE).strip()
    parts = re.split(r"\s*(?:,|;| and | & |、|，)\s*", line)
    out = []
    for p in parts:
        p = p.strip().rstrip(".")
        # Drop obvious affiliation fragments.
        if not p or len(p) > 60:
            continue
        if re.search(r"(?i)univers|institut|department|school|college|@|\d{2,}", p):
            continue
        out.append(p)
    return out[:12]


def _split_sentences(text: str, min_len: int = 12) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text)
    # Keep decimals/abbrev from over-splitting by requiring sentence end patterns.
    parts = re.split(r"(?<=[.!?。！？])\s+(?=[A-Z0-9\u4e00-\u9fff(\[])", text)
    out = []
    for p in parts:
        p = p.strip()
        if len(p) >= min_len:
            out.append(p)
    return out


# --------------------------------------------------------------------------- #
# PDF parsing
# --------------------------------------------------------------------------- #

def _page_text_column_aware(page) -> str:
    """Return page text in correct reading order, collapsing a 2-column layout.

    Single-column pages are returned as-is. For two-column pages we detect a
    horizontal gutter from the x-extents of text blocks and emit the left column
    top-to-bottom, then the right column, with full-width blocks (titles,
    abstracts, captions) kept in vertical order. This prevents left/right column
    sentences from interleaving, which otherwise breaks section parsing on
    scientific papers."""
    try:
        blocks = page.get_text("blocks")
    except Exception:  # noqa: BLE001
        return page.get_text("text")
    # blocks: (x0,y0,x1,y1,text,block_no,block_type); keep text blocks only
    tb = [b for b in blocks if len(b) >= 5 and (b[6] if len(b) > 6 else 0) == 0 and str(b[4]).strip()]
    if len(tb) < 4:
        return page.get_text("text")
    pw = page.rect.width
    # Try to find a vertical gutter: a narrow x-band that few blocks cross.
    best = None
    for frac in (0.45, 0.5, 0.55):
        gx = pw * frac
        crossing = sum(1 for b in tb if b[0] < gx - 5 and b[2] > gx + 5)
        left = sum(1 for b in tb if b[2] <= gx + 5)
        right = sum(1 for b in tb if b[0] >= gx - 5)
        two_col = crossing <= max(1, len(tb) * 0.15) and left >= 2 and right >= 2
        if two_col:
            best = gx
            break
    if best is None:
        return page.get_text("text")
    gx = best
    def is_left(b):
        return b[2] <= gx + 5
    def is_right(b):
        return b[0] >= gx - 5
    spanning = [b for b in tb if not is_left(b) and not is_right(b)]
    left = sorted([b for b in tb if is_left(b)], key=lambda b: (b[1], b[0]))
    right = sorted([b for b in tb if is_right(b)], key=lambda b: (b[1], b[0]))
    # Emit: any spanning blocks sorted by y, but interleave by region so a
    # full-width title above columns stays first and captions stay in place.
    # Simple robust approach: spanning blocks above the columns (title area),
    # then left column, then right column, then spanning blocks below.
    top_y = min([b[1] for b in (left + right)], default=0)
    bot_y = max([b[3] for b in (left + right)], default=page.rect.height)
    top_span = sorted([b for b in spanning if b[3] <= top_y + 5], key=lambda b: (b[1], b[0]))
    mid_span = [b for b in spanning if b[3] > top_y + 5 and b[1] < bot_y - 5]
    bot_span = sorted([b for b in spanning if b[1] >= bot_y - 5], key=lambda b: (b[1], b[0]))
    out_blocks = top_span + left + right + mid_span + bot_span
    return "\n".join(str(b[4]).rstrip() for b in out_blocks)


def _extract_pdf(path: Path, images_dir: Path | None) -> PaperModel:
    warnings: list[str] = []
    pages: list[str] = []
    page_offsets: list[int] = []   # char offset where each page starts in full_text
    figure_images: list[tuple[int, str]] = []  # (page_index, img_path)

    try:
        import fitz  # PyMuPDF
        doc = fitz.open(str(path))
        for pno, page in enumerate(doc):
            page_offsets.append(sum(len(p) + 2 for p in pages))
            pages.append(_page_text_column_aware(page))
            if images_dir is not None:
                try:
                    for img in page.get_images(full=True):
                        xref = img[0]
                        pix = doc.extract_image(xref)
                        ext = pix.get("ext", "png")
                        ipath = images_dir / f"p{pno + 1}_x{xref}.{ext}"
                        ipath.write_bytes(pix["image"])
                        figure_images.append((pno + 1, str(ipath)))
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"image extraction failed on page {pno + 1}: {exc}")
        page_count = doc.page_count
        doc.close()
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"PyMuPDF unavailable or failed ({exc}); trying pypdf")
        try:
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            if getattr(reader, "is_encrypted", False):
                try:
                    reader.decrypt("")
                except Exception as dexc:  # noqa: BLE001
                    warnings.append(f"PDF is encrypted and could not be decrypted: {dexc}")
            for pno, page in enumerate(reader.pages):
                page_offsets.append(sum(len(p) + 2 for p in pages))
                pages.append(page.extract_text() or "")
            page_count = len(reader.pages)
        except Exception as exc2:  # noqa: BLE001
            warnings.append(f"pypdf also failed: {exc2}")
            page_count = 0

    full_text = "\n\n".join(pages)
    model = _build_model_from_text(
        path=path,
        full_text=full_text,
        page_offsets=page_offsets,
        page_count=page_count,
        source_kind="pdf",
        warnings=warnings,
    )
    # Attach extracted raster images to figure items using per-page caption text.
    # A page that shows a "Figure N"/"Table N" caption is bound to the largest
    # raster image extracted from that same page; unmatched images are kept as
    # anonymous figure items so no evidence is silently dropped.
    if figure_images and images_dir is not None:
        model.images_dir = str(images_dir)
        page_text = {i + 1: txt for i, txt in enumerate(pages)}
        by_page: dict[int, list[tuple[int, str]]] = {}
        for pg, ipath in figure_images:
            try:
                size = Path(ipath).stat().st_size
            except Exception:  # noqa: BLE001
                size = 0
            by_page.setdefault(pg, []).append((size, ipath))
        label_items = {}
        for fig in model.figures:
            if fig.kind in ("figure", "table"):
                label_items.setdefault(fig.label.lower(), fig)
        bound_labels = set()
        for pg, items in by_page.items():
            txt = page_text.get(pg, "")
            found = []
            for mm in FIGURE_RE.finditer(txt):
                raw = _re.sub(r"\s+", " ", mm.group(0)).strip()
                norm = _re.sub(r"(?i)^fig(?:ure)?\.?\s*", "Figure ", raw)
                norm = _re.sub(r"(?i)^eq(?:uation)?\.?\s*\(", "Eq. (", norm)
                if norm.lower().startswith(("figure", "table")) and norm.lower() not in bound_labels:
                    found.append(norm)
            cands = sorted(items, reverse=True)
            for k, label in enumerate(found):
                if k < len(cands):
                    size, ipath = cands[k]
                    if label.lower() in label_items:
                        label_items[label.lower()].image_path = ipath
                        label_items[label.lower()].page = pg
                    else:
                        fi = FigureItem(kind="figure",
                            label=label, caption="", page=pg, image_path=ipath)
                        model.figures.append(fi)
                        label_items[label.lower()] = fi
                    bound_labels.add(label.lower())
            # leftover images on this page -> anonymous items
            for size, ipath in cands[len(found):]:
                model.figures.append(FigureItem(kind="figure",
                    label=f"[embedded image p.{pg}]", caption="", page=pg, image_path=ipath))

    # Vector figures (drawings, not raster): render the drawing region of each
    # figure page to PNG so the figure still becomes a real, inspectable image.
    if images_dir is not None:
        _render_vector_figures(path, model, images_dir)
    return model


def _page_figure_score(page) -> tuple[float, object]:
    """Score how much figure-like content (drawings or rasters) a page holds."""
    import fitz
    area = page.rect.width * page.rect.height
    draw_area = 0.0
    for d in page.get_drawings():
        r = d.get("rect")
        if r is None:
            continue
        a = r.width * r.height
        if a < 400 or a > area * 0.92:
            continue
        draw_area += a
    n_rasters = len(page.get_images(full=True))
    return draw_area + n_rasters * 150000.0, None


def _render_vector_figures(path: Path, model: PaperModel, images_dir: Path) -> None:
    try:
        import fitz
    except Exception:  # noqa: BLE001
        return
    try:
        doc = fitz.open(str(path))
    except Exception:  # noqa: BLE001
        return
    pages_text = [doc[i].get_text("text") for i in range(doc.page_count)]
    for fig in model.figures:
        if fig.kind not in ("figure", "table") or fig.image_path:
            continue
        label_re = re.escape(re.sub(r"\s+", " ", fig.label).strip())
        # Find pages whose text mentions this figure label.
        cand_pages = []
        for i, txt in enumerate(pages_text):
            if re.search(label_re, txt, re.IGNORECASE):
                score, _ = _page_figure_score(doc[i])
                if score > 0:
                    cand_pages.append((score, i))
        if not cand_pages:
            # Fall back to the figure's recorded page if it has drawings.
            if fig.page and 1 <= fig.page <= doc.page_count:
                score, _ = _page_figure_score(doc[fig.page - 1])
                if score > 0:
                    cand_pages = [(score, fig.page - 1)]
        if not cand_pages:
            continue
        cand_pages.sort(reverse=True)
        _, pno = cand_pages[0]
        page = doc[pno]
        try:
            drawings = page.get_drawings()
            rects = []
            area = page.rect.width * page.rect.height
            for d in drawings:
                r = d.get("rect")
                if r is None:
                    continue
                if r.width * r.height < 400 or r.width * r.height > area * 0.92:
                    continue
                rects.append(r)
            pix = None
            if rects:
                clip = rects[0]
                for r in rects[1:]:
                    clip = clip | r
                clip = fitz.Rect(clip.x0 - 6, clip.y0 - 6, clip.x1 + 6, clip.y1 + 6)
                if clip.width >= 40 and clip.height >= 40:
                    pix = page.get_pixmap(clip=clip, matrix=fitz.Matrix(2.2, 2.2))
            elif page.get_images(full=True):
                pix = page.get_pixmap(matrix=fitz.Matrix(2.0, 2.0))
            if pix is not None:
                ipath = images_dir / f"vecfig_p{pno + 1}_{re.sub(r'[^0-9A-Za-z]','',fig.label)}.png"
                pix.save(str(ipath))
                fig.image_path = str(ipath)
                fig.page = pno + 1
        except Exception:  # noqa: BLE001
            continue
    doc.close()


# --------------------------------------------------------------------------- #
# Text / Markdown parsing
# --------------------------------------------------------------------------- #

HEADING_MD_RE = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
HEADING_PLAIN_RE = re.compile(r"^([A-Z][A-Za-z0-9 ,&/\-]{2,60})$")


def _extract_text(path: Path) -> PaperModel:
    raw = path.read_text(encoding="utf-8", errors="replace")
    return _build_model_from_text(
        path=path,
        full_text=raw,
        page_offsets=[0],
        page_count=1,
        source_kind="markdown" if path.suffix.lower() in {".md", ".markdown"} else "text",
        warnings=[],
    )


# --------------------------------------------------------------------------- #
# Table parsing (for data-style sources such as a results table)
# --------------------------------------------------------------------------- #

def _extract_table(path: Path) -> PaperModel:
    warnings: list[str] = []
    full_text = ""
    try:
        if path.suffix.lower() in {".csv", ".tsv"}:
            import csv
            delim = "\t" if path.suffix.lower() == ".tsv" else ","
            with path.open("r", encoding="utf-8", errors="replace", newline="") as f:
                rows = list(csv.reader(f, delimiter=delim))
            full_text = _rows_to_text(rows)
        elif path.suffix.lower() == ".json":
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            full_text = json.dumps(data, ensure_ascii=False, indent=2)
        else:
            full_text = path.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"table parse failed: {exc}")
    return _build_model_from_text(
        path=path, full_text=full_text, page_offsets=[0],
        page_count=1, source_kind="table", warnings=warnings)


def _rows_to_text(rows: list[list[str]], max_rows: int = 60) -> str:
    if not rows:
        return ""
    lines = []
    for r in rows[:max_rows]:
        lines.append(" | ".join(str(c).strip() for c in r))
    if len(rows) > max_rows:
        lines.append(f"... ({len(rows) - max_rows} more rows)")
    return "# Data table\n\n" + "\n".join(lines)


# --------------------------------------------------------------------------- #
# Core: build model from flat text with page offsets
# --------------------------------------------------------------------------- #

def _page_for_offset(offset: int, page_offsets: list[int]) -> int | None:
    if not page_offsets:
        return None
    pg = 1
    for i, start in enumerate(page_offsets):
        if offset >= start:
            pg = i + 1
        else:
            break
    return pg


def _build_model_from_text(
    path: Path,
    full_text: str,
    page_offsets: list[int],
    page_count: int,
    source_kind: str,
    warnings: list[str],
) -> PaperModel:
    model = PaperModel(
        source_path=str(path),
        source_sha256=sha256_file(path),
        source_kind=source_kind,
        full_text=full_text,
        page_count=page_count,
        warnings=warnings,
    )
    model.language = _detect_language(full_text)

    lines = full_text.splitlines()
    # Track char offset per line for page mapping.
    line_offsets: list[int] = []
    cursor = 0
    for ln in lines:
        line_offsets.append(cursor)
        cursor += len(ln) + 1

    # Identify headings: markdown #, numbered sections, or canonical section names.
    headings: list[tuple[int, int, str]] = []  # (line_index, level, title)
    # Track the leading H1 (document title) separately so it is not parsed as a
    # content section; the line(s) after it are treated as author/affiliation.
    title_line_idx = None
    title_text = ""
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s:
            continue
        m = HEADING_MD_RE.match(s)
        if m:
            if len(m.group(1)) == 1 and title_line_idx is None and not headings:
                title_line_idx = i
                title_text = m.group(2).strip()
                continue
            headings.append((i, len(m.group(1)), m.group(2).strip()))
            continue
        m2 = SECTION_NUMBER_RE.match(s)
        if m2 and len(s) < 90:
            title = m2.group(3).strip()
            # A real section title must contain a word of >=3 letters and not be
            # a chart axis tick / unit fragment like "0" or "5".
            if title and len(title.split()) <= 12 and _looks_like_section_title(title):
                lvl = 2 if (m2.group(1) and "." in m2.group(1)) else 1
                headings.append((i, lvl, title))
                continue
        # Canonical section names on their own line
        if _canonical_section(s) and len(s) < 60:
            headings.append((i, 1, s))

    headings.sort()
    if title_text:
        model.title = title_text
        # Authors: non-empty, non-heading lines between the title and first heading.
        stop = headings[0][0] if headings else len(lines)
        auth_lines = []
        for ln in lines[title_line_idx + 1:stop]:
            s2 = ln.strip()
            if s2 and not HEADING_MD_RE.match(s2):
                auth_lines.append(s2)
        if auth_lines:
            model.authors = _split_authors(auth_lines[0])
        # Keep abstract from the first content section if it is 'Abstract'.
    # Build sections spanning between headings.
    if not headings:
        # Single implicit section
        body = full_text.strip()
        sec = Section(title="Full text", level=1, text=body,
                      page=_page_for_offset(0, page_offsets), start_index=0)
        model.sections = [sec]
        _populate_sentences(model, body, "Full text", 0, page_offsets)
    else:
        # Title/abstract may precede first heading (only when no H1 was found).
        first_idx = headings[0][0]
        if first_idx > 0 and title_line_idx is None:
            pre = "\n".join(lines[:first_idx]).strip()
            if pre:
                model.abstract = pre[:2000]
                for ln in lines[:first_idx]:
                    if ln.strip():
                        model.title = ln.strip()[:300]
                        break
        for hi, (li, lvl, title) in enumerate(headings):
            end = headings[hi + 1][0] if hi + 1 < len(headings) else len(lines)
            body = "\n".join(lines[li + 1:end]).strip()
            start_off = line_offsets[li] if li < len(line_offsets) else 0
            page = _page_for_offset(start_off, page_offsets)
            sec = Section(title=title, level=lvl, text=body, page=page, start_index=start_off)
            model.sections.append(sec)
            _populate_sentences(model, body, title, start_off, page_offsets)

    # If title still empty, try to grab a leading title-like line.
    if not model.title:
        for ln in lines[:6]:
            s = ln.strip()
            if s and len(s) < 200 and not HEADING_MD_RE.match(s):
                model.title = s
                break

    # Abstract fallback: canonical abstract section.
    if not model.abstract:
        for s in model.sections:
            if _canonical_section(s.title) == "abstract":
                model.abstract = s.text[:2000]
                break

    _extract_figures(model)
    _extract_numbers(model)
    return model


def _populate_sentences(model: PaperModel, body: str, section: str,
                        base_offset: int, page_offsets: list[int]) -> None:
    if not body:
        return
    # Split into sentences while tracking offsets approximately.
    pos = 0
    for sent in _split_sentences(body):
        found = body.find(sent, pos)
        if found < 0:
            found = pos
        start = base_offset + found
        end = start + len(sent)
        page = _page_for_offset(start, page_offsets)
        model.sentences.append(Sentence(sent, section, page, start, end))
        pos = found + len(sent)


def _extract_figures(model: PaperModel) -> None:
    seen = set()
    for sec in model.sections:
        for m in FIGURE_RE.finditer(sec.text):
            label = re.sub(r"\s+", " ", m.group(0)).strip()
            # Normalize "Fig. 1" -> "Figure 1"
            norm = re.sub(r"(?i)^fig(?:ure)?\.?\s*", "Figure ", label)
            norm = re.sub(r"(?i)^eq(?:uation)?\.?\s*\(", "Eq. (", norm)
            key = norm.lower()
            if key in seen:
                continue
            seen.add(key)
            # Grab surrounding caption line.
            idx = m.start()
            line_start = sec.text.rfind("\n", 0, idx) + 1
            line_end = sec.text.find("\n", idx)
            if line_end < 0:
                line_end = len(sec.text)
            context = sec.text[line_start:line_end].strip()
            kind = "table" if norm.lower().startswith("table") else (
                "equation" if norm.lower().startswith("eq") else "figure")
            model.figures.append(FigureItem(
                kind=kind, label=norm, caption=context[:400], page=sec.page))


def _extract_numbers(model: PaperModel) -> None:
    seen = set()
    for sent in model.sentences:
        for m in NUMBER_RE.finditer(sent.text):
            raw = m.group(0).strip()
            unit = (m.group(2) or "").strip()
            value = m.group(1).strip()
            key = (value, unit, sent.text[:40])
            if key in seen:
                continue
            seen.add(key)
            model.numbers.append({
                "value": value, "unit": unit, "raw": raw,
                "section": sent.section, "page": sent.page,
                "sentence": sent.text[:200],
            })
    # Keep it bounded.
    model.numbers = model.numbers[:500]


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #

SUPPORTED_EXT = {".pdf", ".md", ".markdown", ".txt", ".text", ".csv", ".tsv", ".json"}


def extract(path: str | Path, images_dir: str | Path | None = None) -> PaperModel:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"source not found: {p}")
    imgs = None
    if images_dir is not None:
        imgs = Path(images_dir)
        imgs.mkdir(parents=True, exist_ok=True)
    suffix = p.suffix.lower()
    if suffix == ".pdf":
        return _extract_pdf(p, imgs)
    if suffix in {".md", ".markdown", ".txt", ".text"}:
        return _extract_text(p)
    if suffix in {".csv", ".tsv", ".json"}:
        return _extract_table(p)
    # Unknown: try text, warn.
    model = _extract_text(p)
    model.source_kind = "unknown"
    model.warnings.append(f"unknown source extension {suffix}; parsed as text")
    return model


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Extract a structured paper model.")
    ap.add_argument("source")
    ap.add_argument("--images-dir", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    m = extract(args.source, args.images_dir)
    d = m.to_dict()
    if args.out:
        Path(args.out).write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"sections": len(m.sections), "sentences": len(m.sentences),
                          "figures": len(m.figures), "out": args.out}))
    else:
        print(json.dumps(d, ensure_ascii=False, indent=2)[:4000])
