"""Extract editable text and embedded figures from an existing presentation."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

import paper_extract


ROLE_HEADINGS = (
    ("limitations", ("limitation", "caveat", "局限", "不足")),
    ("related work", ("related work", "prior work", "literature", "相关工作", "研究现状")),
    ("introduction", ("motivation", "background", "introduction", "question", "引言", "背景", "研究问题")),
    ("methods", ("method", "approach", "experimental setup", "方法", "实验设计")),
    ("results", ("result", "finding", "experiment", "evaluation", "结果", "发现", "实验")),
    ("discussion", ("discussion", "implication", "讨论", "意义")),
    ("conclusion", ("conclusion", "summary", "结论", "总结")),
)


def _slide_role(title: str, slide_index: int) -> str:
    normalized = title.casefold()
    for heading, terms in ROLE_HEADINGS:
        if any(term in normalized for term in terms):
            return heading
    return "introduction" if slide_index == 2 else "discussion"


def _shape_text(shape) -> list[str]:
    if not getattr(shape, "has_text_frame", False):
        return []
    result = []
    for paragraph in shape.text_frame.paragraphs:
        text = re.sub(r"\s+", " ", paragraph.text).strip()
        if text:
            result.append(text)
    return result


def _title_shape(slide) -> tuple[Any | None, str]:
    for shape in slide.shapes:
        if not getattr(shape, "is_placeholder", False):
            continue
        try:
            if "TITLE" in str(shape.placeholder_format.type) and "SUBTITLE" not in str(shape.placeholder_format.type):
                text = " ".join(_shape_text(shape))
                if text:
                    return shape, text
        except Exception:  # noqa: BLE001
            continue
    candidates = []
    for shape in slide.shapes:
        lines = _shape_text(shape)
        if lines:
            candidates.append((shape.top, shape.left, shape, " ".join(lines)))
    if not candidates:
        return None, ""
    _, _, shape, text = min(candidates, key=lambda item: (item[0], item[1]))
    return shape, text


def _caption_for_picture(slide, picture) -> str:
    captions = []
    for shape in slide.shapes:
        if shape.shape_id == picture.shape_id:
            continue
        text = " ".join(_shape_text(shape))
        if not text:
            continue
        distance = abs((shape.top + shape.height / 2) - (picture.top + picture.height / 2))
        figure_label = bool(re.search(r"(?i)\b(fig(?:ure)?\.?|table)\s*\d+|图\s*\d+", text))
        captions.append((0 if figure_label else 1, distance, text))
    if captions:
        return min(captions)[2][:400]
    try:
        c_nv_pr = picture._element.xpath(".//p:cNvPr")[0]
        return (c_nv_pr.get("descr") or c_nv_pr.get("title") or "").strip()[:400]
    except Exception:  # noqa: BLE001
        return ""


def extract(path: str | Path, images_dir: str | Path | None = None):
    from pptx import Presentation

    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"presentation source not found: {source}")
    presentation = Presentation(str(source))
    image_dir = Path(images_dir) if images_dir else source.parent / f"{source.stem}_extracted"
    image_dir.mkdir(parents=True, exist_ok=True)

    sections = []
    sentences = []
    figures = []
    full_text = []
    notes_by_page: dict[int, str] = {}
    first_title = ""
    char_offset = 0
    image_number = 0
    warnings = []

    for slide_number, slide in enumerate(presentation.slides, 1):
        title_shape, title = _title_shape(slide)
        if slide_number == 1:
            first_title = title
        body = []
        for shape in slide.shapes:
            if title_shape is not None and shape.shape_id == title_shape.shape_id:
                continue
            body.extend(_shape_text(shape))

        role = _slide_role(title, slide_number)
        heading = f"{role.title()} — Slide {slide_number}"
        slide_text = " ".join(([title] if title else []) + body)
        sections.append(paper_extract.Section(
            title=heading, level=1, text=slide_text, page=slide_number,
            start_index=char_offset))
        if slide_number > 1:
            for item in ([title] if title else []) + body:
                for sentence_text in paper_extract._split_sentences(item, min_len=4):
                    start = char_offset
                    char_offset += len(sentence_text)
                    sentences.append(paper_extract.Sentence(
                        text=sentence_text, section=heading, page=slide_number,
                        char_start=start, char_end=char_offset))
                    full_text.append(sentence_text)
                    char_offset += 1

        for shape in slide.shapes:
            if not (shape.shape_type == 13 or hasattr(shape, "image")):
                continue
            try:
                image = shape.image
                image_number += 1
                image_path = image_dir / f"slide_{slide_number:02d}_figure_{image_number:02d}.{image.ext}"
                image_path.write_bytes(image.blob)
                figures.append(paper_extract.FigureItem(
                    kind="figure", label=f"Figure {image_number}",
                    caption=_caption_for_picture(slide, shape), page=slide_number,
                    image_path=str(image_path)))
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"slide {slide_number}: embedded image could not be extracted ({exc})")

        if getattr(slide, "has_notes_slide", False):
            try:
                notes = slide.notes_slide.notes_text_frame.text.strip()
                if notes:
                    notes_by_page[slide_number] = notes
            except Exception:  # noqa: BLE001
                pass

    if not sentences:
        warnings.append("starting presentation contains no editable slide text beyond its title")
    if not figures:
        warnings.append("starting presentation contains no extractable embedded figures")

    source_hash = paper_extract.sha256_file(source)
    joined = "\n".join(full_text)
    model = paper_extract.PaperModel(
        source_path=str(source), source_sha256=source_hash,
        source_kind="presentation", title=first_title or source.stem,
        language=paper_extract._detect_language(joined),
        page_count=len(presentation.slides), sections=sections, figures=figures,
        sentences=sentences, full_text=joined, warnings=warnings,
        images_dir=str(image_dir))
    return model, notes_by_page
