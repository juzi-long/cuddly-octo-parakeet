"""paper_extract.py -- parse research paper into a structured, page-citable model.

Supports:
  - PDF via PyMuPDF (fallback: plain text extraction)
  - Markdown / plain text via regex
  - Inline numeric claims, figure/table locators

Usage:
    python paper_extract.py <path>          -> prints JSON PaperModel
    from paper_extract import extract, PaperModel
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Optional


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class Section:
    title: str
    level: int
    text: str
    page: Optional[int]
    start_index: int


@dataclass
class FigureItem:
    kind: str          # "figure" | "table" | "equation"
    label: str         # "Figure 1", "Table 2"
    caption: str
    page: Optional[int]
    image_path: Optional[str] = None

    def locator(self) -> dict:
        d = {"kind": self.kind, "label": self.label, "page": self.page}
        if self.caption:
            d["caption"] = self.caption[:200]
        return d


@dataclass
class Sentence:
    text: str
    section: str
    page: Optional[int]
    char_start: int
    char_end: int

    def locator(self) -> dict:
        return {"section": self.section, "page": self.page, "quote": self.text[:160]}


@dataclass
class PaperModel:
    source_path: str
    source_sha256: str
    source_kind: str        # "pdf" | "markdown" | "text" | "unknown"
    title: str = ""
    authors: list = field(default_factory=list)
    abstract: str = ""
    language: str = "en"
    page_count: int = 0
    sections: list = field(default_factory=list)
    figures: list = field(default_factory=list)
    sentences: list = field(default_factory=list)
    full_text: str = ""
    numbers: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "source_kind": self.source_kind,
            "title": self.title,
            "authors": self.authors,
            "abstract": self.abstract,
            "language": self.language,
            "page_count": self.page_count,
            "section_count": len(self.sections),
            "figure_count": len(self.figures),
            "sentence_count": len(self.sentences),
            "sections": [asdict(s) for s in self.sections],
            "figures": [f.locator() for f in self.figures],
            "sentences": [s.locator() for s in self.sentences[:200]],
            "numbers": self.numbers[:50],
            "warnings": self.warnings,
        }


# ---------------------------------------------------------------------------
# SHA256
# ---------------------------------------------------------------------------

def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


# ---------------------------------------------------------------------------
# Figure / table locator extraction
# ---------------------------------------------------------------------------

FIG_RE = re.compile(
    r"(?:Figure|Fig\.?|图|圖)\s*([0-9]+[A-Za-z]?)",
    re.I,
)
TAB_RE = re.compile(
    r"(?:Table|表)\s*([0-9]+[A-Za-z]?)",
    re.I,
)
EQ_RE = re.compile(
    r"(?:Equation|Eq\.?|方程)\s*([0-9]+)",
    re.I,
)
NUM_RE = re.compile(
    r"(?<!\w)(-?\d+(?:\.\d+)?)\s*(%|x|×|times|ms|fps|seconds?|hours?|days?|GB|MB|KB|M|K)?(?!\w)",
)


def _extract_figures(text: str, page: Optional[int] = None) -> list[FigureItem]:
    items = []
    seen = set()
    # captions: "Figure N: ..." or "Figure N. ..."
    cap_re = re.compile(
        r"((?:Figure|Fig\.?|图)\s*([0-9]+[A-Za-z]?))[.:]\s*([^\n]{5,200})",
        re.I,
    )
    for m in cap_re.finditer(text):
        label = "Figure " + m.group(2)
        if label not in seen:
            seen.add(label)
            items.append(FigureItem("figure", label, m.group(3).strip(), page))
    # bare references not yet seen
    for m in FIG_RE.finditer(text):
        label = "Figure " + m.group(1)
        if label not in seen:
            seen.add(label)
            items.append(FigureItem("figure", label, "", page))

    cap_re2 = re.compile(
        r"((?:Table|表)\s*([0-9]+[A-Za-z]?))[.:]\s*([^\n]{5,200})",
        re.I,
    )
    for m in cap_re2.finditer(text):
        label = "Table " + m.group(2)
        if label not in seen:
            seen.add(label)
            items.append(FigureItem("table", label, m.group(3).strip(), page))
    for m in TAB_RE.finditer(text):
        label = "Table " + m.group(1)
        if label not in seen:
            seen.add(label)
            items.append(FigureItem("table", label, "", page))
    return items


def _extract_numbers(text: str, section: str) -> list[dict]:
    results = []
    for m in NUM_RE.finditer(text):
        val = m.group(1)
        unit = (m.group(2) or "").strip()
        ctx = text[max(0, m.start() - 40):m.end() + 40].replace("\n", " ")
        results.append({"value": val, "unit": unit, "section": section, "context": ctx})
    return results


# ---------------------------------------------------------------------------
# Sentence splitting
# ---------------------------------------------------------------------------

def _split_sentences(text: str) -> list[str]:
    """Split text into sentences; handles both English and Chinese."""
    # Chinese sentence boundary
    text = re.sub(r"([。！？；])", r"\1\n", text)
    # English sentence boundary (keep abbreviation-safe)
    text = re.sub(r"(?<=[a-zA-Z0-9\"\'\)])\.\s+(?=[A-Z\"\'(])", ".\n", text)
    sents = []
    for s in text.split("\n"):
        s = s.strip()
        if len(s) > 15:
            sents.append(s)
    return sents


def _detect_language(text: str) -> str:
    cjk = sum(1 for c in text[:2000] if "\u4e00" <= c <= "\u9fff")
    return "zh" if cjk > 30 else "en"


# ---------------------------------------------------------------------------
# Markdown / text parser
# ---------------------------------------------------------------------------

HEADING_RE = re.compile(r"^(#{1,4})\s+(.+)$", re.M)
NUMBERED_HEADING_RE = re.compile(
    r"^(\d+(?:\.\d+)*)\s+([A-Z\u4e00-\u9fff][^\n]{2,80})$", re.M
)
ABSTRACT_RE = re.compile(
    r"(?:Abstract|摘要)[:\s\n]+(.+?)(?=\n#{1,4}\s|\n\d+\s+[A-Z]|\Z)",
    re.S | re.I,
)
AUTHOR_RE = re.compile(
    r"(?:Authors?|作者)[:\s]+([^\n]{5,200})",
    re.I,
)


def _parse_markdown(text: str, source_path: str) -> PaperModel:
    sha = _sha256_text(text)
    lang = _detect_language(text)
    model = PaperModel(
        source_path=source_path,
        source_sha256=sha,
        source_kind="markdown",
        language=lang,
        full_text=text,
    )

    # title: first h1 or first line
    lines = text.splitlines()
    for line in lines[:10]:
        s = line.strip()
        if s.startswith("# "):
            model.title = s[2:].strip()
            break
    if not model.title and lines:
        model.title = lines[0].strip()[:120]

    # authors
    am = AUTHOR_RE.search(text[:1000])
    if am:
        model.authors = [a.strip() for a in re.split(r"[,;，；]", am.group(1)) if a.strip()]

    # abstract
    abm = ABSTRACT_RE.search(text)
    if abm:
        model.abstract = abm.group(1).strip()[:800]

    # sections from markdown headings
    headings = list(HEADING_RE.finditer(text))
    if not headings:
        headings = list(NUMBERED_HEADING_RE.finditer(text))

    for idx, m in enumerate(headings):
        level = len(m.group(1)) if m.group(1).startswith("#") else m.group(1).count(".") + 1
        title = m.group(2).strip() if m.group(1).startswith("#") else f"{m.group(1)} {m.group(2).strip()}"
        start = m.end()
        end = headings[idx + 1].start() if idx + 1 < len(headings) else len(text)
        body = text[start:end].strip()
        model.sections.append(Section(title=title, level=level, text=body, page=None, start_index=start))

    # figures from full text
    model.figures = _extract_figures(text)

    # sentences per section
    char_offset = 0
    for sec in model.sections:
        for sent in _split_sentences(sec.text):
            cs = text.find(sent, char_offset)
            ce = cs + len(sent) if cs >= 0 else char_offset
            model.sentences.append(Sentence(
                text=sent[:300], section=sec.title,
                page=None, char_start=max(cs, 0), char_end=ce,
            ))
        # numbers
        model.numbers.extend(_extract_numbers(sec.text, sec.title))

    model.page_count = 1
    return model


# ---------------------------------------------------------------------------
# PDF parser
# ---------------------------------------------------------------------------

def _parse_pdf(path: Path) -> PaperModel:
    sha = _sha256(path)
    model = PaperModel(
        source_path=str(path),
        source_sha256=sha,
        source_kind="pdf",
    )
    try:
        import pymupdf  # type: ignore
        doc = pymupdf.open(str(path))
        model.page_count = len(doc)
        pages_text = []
        for page_num, page in enumerate(doc, 1):
            t = page.get_text()
            pages_text.append((page_num, t))
        full = "\n".join(t for _, t in pages_text)
        model.full_text = full
        model.language = _detect_language(full)

        # title: largest font text on page 1
        try:
            blocks = doc[0].get_text("dict")["blocks"]
            font_spans = []
            for b in blocks:
                for line in b.get("lines", []):
                    for span in line.get("spans", []):
                        font_spans.append((span["size"], span["text"].strip()))
            font_spans.sort(key=lambda x: -x[0])
            model.title = " ".join(s for _, s in font_spans[:3] if s)[:120]
        except Exception:
            model.title = full.splitlines()[0][:120] if full.splitlines() else ""

        # abstract
        abm = ABSTRACT_RE.search(full)
        if abm:
            model.abstract = abm.group(1).strip()[:800]

        # sections: heading detection by font size
        sections_raw = []
        try:
            for pnum, page in enumerate(doc, 1):
                blks = page.get_text("dict")["blocks"]
                for b in blks:
                    for line in b.get("lines", []):
                        for span in line.get("spans", []):
                            txt = span["text"].strip()
                            sz = span["size"]
                            if sz >= 11 and re.match(r"^(\d+\.?\d*\s+)?[A-Z\u4e00-\u9fff][^\n]{2,80}$", txt):
                                sections_raw.append((pnum, sz, txt))
        except Exception:
            pass

        # fallback: numbered headings from text
        if len(sections_raw) < 2:
            for m in NUMBERED_HEADING_RE.finditer(full):
                sections_raw.append((None, 12, f"{m.group(1)} {m.group(2).strip()}"))

        # deduplicate and build sections
        seen_titles = set()
        sorted_secs = sorted(set((p, t) for p, _, t in sections_raw), key=lambda x: x[1])
        for pnum, title in sorted_secs:
            if title in seen_titles:
                continue
            seen_titles.add(title)
            model.sections.append(Section(title=title, level=1, text="", page=pnum, start_index=0))

        # fill section text from page ranges
        sec_pages = {s.title: s.page for s in model.sections if s.page}
        sec_list = model.sections
        for i, sec in enumerate(sec_list):
            start_p = sec.page or 1
            end_p = sec_list[i + 1].page if i + 1 < len(sec_list) and sec_list[i + 1].page else model.page_count + 1
            body_parts = []
            for pnum, t in pages_text:
                if start_p <= pnum < end_p:
                    body_parts.append(t)
            sec.text = " ".join(body_parts)[:3000]

        # figures per page
        for pnum, t in pages_text:
            model.figures.extend(_extract_figures(t, pnum))

        # sentences
        for sec in model.sections:
            for sent in _split_sentences(sec.text):
                model.sentences.append(Sentence(
                    text=sent[:300], section=sec.title,
                    page=sec.page, char_start=0, char_end=0,
                ))
            model.numbers.extend(_extract_numbers(sec.text, sec.title))

    except ImportError:
        model.warnings.append("PyMuPDF not available; falling back to text extraction")
        try:
            import pypdf  # type: ignore
            reader = pypdf.PdfReader(str(path))
            model.page_count = len(reader.pages)
            full = "\n".join(p.extract_text() or "" for p in reader.pages)
            model.full_text = full
            model.language = _detect_language(full)
            inner = _parse_markdown(full, str(path))
            model.title = inner.title
            model.abstract = inner.abstract
            model.sections = inner.sections
            model.figures = inner.figures
            model.sentences = inner.sentences
            model.numbers = inner.numbers
            model.source_kind = "pdf-fallback"
        except Exception as e:
            model.warnings.append(f"pypdf also failed: {e}")
    except Exception as e:
        model.warnings.append(f"PDF parse error: {e}")

    return model


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def extract(source: str | Path) -> PaperModel:
    """Extract a PaperModel from a file path or raw text string."""
    if isinstance(source, str) and not Path(source).exists():
        # treat as raw text
        return _parse_markdown(source, "<inline>")
    p = Path(source)
    if p.suffix.lower() == ".pdf":
        return _parse_pdf(p)
    text = p.read_text(encoding="utf-8", errors="replace")
    return _parse_markdown(text, str(p))


def _canonical_section(title: str) -> str:
    """Map a section title to a canonical role name."""
    low = title.lower()
    if re.search(r"\bintro", low) or "背景" in low or "引言" in low:
        return "question"
    if re.search(r"\bmethod|approach|design|架构|方法", low):
        return "method"
    if re.search(r"\bresult|experiment|eval|实验|结果", low):
        return "results"
    if re.search(r"\bdiscuss|分析|讨论", low):
        return "discussion"
    if re.search(r"\blimit|constraint|局限", low):
        return "limitations"
    if re.search(r"\bconclus|future|summary|结论|总结", low):
        return "conclusion"
    if re.search(r"\brelated|prior|背景|相关", low):
        return "related"
    if re.search(r"\babstract|摘要", low):
        return "abstract"
    return "other"


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: paper_extract.py <path>")
        sys.exit(1)
    model = extract(sys.argv[1])
    print(json.dumps(model.to_dict(), ensure_ascii=False, indent=2))
