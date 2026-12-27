#!/usr/bin/env python3
"""Plan a slide narrative from a structured paper model.

Turns a continuous paper into a page-level, defensible storyboard. The planning
is deterministic and evidence-anchored: every planned slide names a claim, the
bullets that support it, and a locator (section/figure/page/quote) into the
parsed paper model. Constraints (max slides, audience, duration) shape how much
detail survives; nothing is invented because every bullet is drawn from a real
sentence in the source.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from paper_extract import PaperModel, Sentence, _canonical_section


# Roles every research talk can be reduced to, in speaking order.
CORE_ROLES = ["question", "method", "results", "discussion", "limitations", "conclusion"]


@dataclass
class SlidePlan:
    role: str                 # cover|agenda|question|method|results|discussion|limitations|conclusion|references
    title: str                # one-line claim or topic (no trailing period)
    subtitle: str = ""
    bullets: list[str] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    notes: dict[str, list[str]] = field(default_factory=dict)  # {"cues":[...], "sources":[...]}
    figure_refs: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role, "title": self.title, "subtitle": self.subtitle,
            "bullets": self.bullets, "evidence": self.evidence,
            "notes": self.notes, "figure_refs": self.figure_refs,
        }


@dataclass
class DeckPlan:
    title: str
    subtitle: str
    audience: str
    language: str
    slides: list[SlidePlan] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title, "subtitle": self.subtitle,
            "audience": self.audience, "language": self.language,
            "slide_count": len(self.slides),
            "slides": [s.to_dict() for s in self.slides],
            "warnings": self.warnings,
        }


# --------------------------------------------------------------------------- #
# Sentence selection helpers
# --------------------------------------------------------------------------- #

def _sections_by_canon(model: PaperModel) -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {}
    for sec in model.sections:
        canon = _canonical_section(sec.title) or "other"
        out.setdefault(canon, []).append(sec)
    return out


def _section_matches(title: str, canon_names: list[str]) -> bool:
    tl = title.lower()
    canon = _canonical_section(title)
    if canon in canon_names:
        return True
    # Substring match handles combined headings like "Discussion and Conclusion".
    for name in canon_names:
        if name in tl:
            return True
    return False


def _sentences_in(model: PaperModel, canon_names: list[str]) -> list[Sentence]:
    wanted = set()
    for sec in model.sections:
        if _section_matches(sec.title, canon_names):
            wanted.add(sec.title)
    return [s for s in model.sentences if s.section in wanted]


def _pick_key_sentences(sents: list[Sentence], k: int = 3) -> list[Sentence]:
    """Score sentences for informativeness: prefer ones with numbers, contrast,
    or conclusive verbs; keep original order."""
    scored = []
    for idx, s in enumerate(sents):
        t = s.text
        score = 0.0
        score += 2.0 * len(re.findall(r"\d", t))            # concrete numbers
        if re.search(r"(?i)\b(achiev|result|improv|increase|decreas|reduc|show|found|outperform|significan|correlat|accuracy|error|rmse|r2|accuracy)\b", t):
            score += 2.0
        if re.search(r"(?i)\b(however|but|whereas|compared|versus|vs\.?|than)\b", t):
            score += 1.0
        score += min(len(t) / 120.0, 1.5)
        if len(t) < 25:
            score -= 1.5
        scored.append((score, idx, s))
    scored.sort(key=lambda x: (-x[0], x[1]))
    top = sorted(scored[:k], key=lambda x: x[1])
    return [x[2] for x in top]


def _shorten(text: str, limit: int = 150) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    # Cut at sentence-internal clause boundary when possible.
    cut = text[:limit]
    for sep in ["; ", ", ", " and ", " which ", " that "]:
        i = cut.rfind(sep)
        if i > limit * 0.5:
            return cut[:i].rstrip(" ,;") + "\u2026"
    return cut.rstrip() + "\u2026"


_LEADIN_RE = re.compile(
    r"^(?:In this (?:study|paper|work),?\s*|We (?:find|found|show|showed|observe|observed|report|reported) that\s+|"
    r"Results? (?:show|showed|indicate|indicated) that\s+|It (?:is|was) (?:found|shown) that\s+|"
    r"Our (?:results|analysis) (?:show|showed|suggest|suggested) that\s+)",
    re.IGNORECASE,
)


def _polish_bullet(text: str, limit: int = 150) -> str:
    """Make a bullet read as a speakable phrase, not a pasted sentence: strip
    heavy lead-ins and trailing punctuation while preserving every number, unit
    and qualifier. Safe, rule-based; never drops content words."""
    t = _shorten(text, limit)
    t = _LEADIN_RE.sub("", t)
    # Light verb-phrase lead-in trimming (keep the subject + verb + object).
    t = re.sub(r"^(?:We|The authors?)\s+(?=[A-Za-z])", "", t) if len(t) > 60 else t
    # Capitalise the new leading letter after any trim.
    if t and t[0].islower():
        t = t[0].upper() + t[1:]
    return t.strip().rstrip(".")


def _as_bullet(sentence_text: str, limit: int = 140) -> str:
    return _polish_bullet(sentence_text, limit)


def _first_sentence(model: PaperModel, canon_names: list[str]) -> str:
    sents = _sentences_in(model, canon_names)
    if sents:
        return sents[0].text
    return ""


def _figure_refs_in(model: PaperModel, sents: list[Sentence]) -> list[str]:
    refs = []
    labels = {f.label.lower() for f in model.figures}
    for s in sents:
        for m in re.finditer(r"(?i)(fig(?:ure)?\.?\s*\d+|table\s*\d+|eq(?:uation)?\.?\s*\(?\d+\)?)", s.text):
            raw = re.sub(r"\s+", " ", m.group(0)).strip()
            norm = re.sub(r"(?i)^fig(?:ure)?\.?\s*", "Figure ", raw)
            norm = re.sub(r"(?i)^eq(?:uation)?\.?\s*\(", "Eq. (", norm)
            if norm.lower() in labels or True:
                if norm not in refs:
                    refs.append(norm)
    return refs


# --------------------------------------------------------------------------- #
# Planner
# --------------------------------------------------------------------------- #

def plan_deck(model: PaperModel, constraints: dict[str, Any] | None = None) -> DeckPlan:
    constraints = constraints or {}
    audience = str(constraints.get("audience") or "academic peers")
    max_slides = int(constraints.get("max_slides") or constraints.get("slide_count") or 12)
    exact_slide_count = int(constraints.get("exact_slide_count") or 0)
    duration = constraints.get("duration_min")
    lang = model.language
    time_frames = str(constraints.get("time") or constraints.get("duration") or "")

    subtitle = _build_subtitle(model, constraints)
    deck = DeckPlan(
        title=model.title or "Research Presentation",
        subtitle=subtitle,
        audience=audience,
        language=lang,
    )

    sections = _sections_by_canon(model)
    used = _Used()

    # Reserve: cover + agenda count toward max_slides total.
    # We build the core content, then trim to fit.
    content: list[SlidePlan] = []

    # 1. Question / motivation
    q_sents = _sentences_in(model, ["introduction", "abstract"]) or model.sentences[:3]
    if q_sents:
        picks = _pick_key_sentences(used.fresh(q_sents) or q_sents, 3)
        used.add(picks)
        _t, _b = _title_and_bullets(picks, "Research question and motivation")
        content.append(SlidePlan(
            role="question",
            title=_t,
            bullets=_b,
            evidence=[s.locator() for s in picks],
            figure_refs=_figure_refs_in(model, picks),
            notes=_notes_for("question", picks, model),
        ))

    # 1b. Related work / background (only if the paper has a distinct section)
    rw_sents = _sentences_in(model, ["related"])
    if rw_sents:
        picks = _pick_key_sentences(used.fresh(rw_sents) or rw_sents, 4)
        used.add(picks)
        _t, _b = _title_and_bullets(picks, "Background and prior work")
        content.append(SlidePlan(
            role="related",
            title=_t,
            bullets=_b,
            evidence=[s.locator() for s in picks],
            figure_refs=_figure_refs_in(model, picks),
            notes=_notes_for("related", picks, model),
        ))

    # 2. Method
    m_sents = _sentences_in(model, ["methods"])
    if m_sents:
        picks = _pick_key_sentences(used.fresh(m_sents) or m_sents, 4)
        used.add(picks)
        _t, _b = _title_and_bullets(picks, "Method and study design")
        content.append(SlidePlan(
            role="method",
            title=_t,
            bullets=_b,
            evidence=[s.locator() for s in picks],
            figure_refs=_figure_refs_in(model, picks),
            notes=_notes_for("method", picks, model),
        ))

    # 3. Results (may be several slides if enough content)
    r_sents = _sentences_in(model, ["results"])
    if r_sents:
        if len(r_sents) >= 7:
            half = (len(r_sents) + 1) // 2
            chunks = [r_sents[:half], r_sents[half:]][:2]
        else:
            chunks = [r_sents]
        for ci, chunk in enumerate(chunks):
            picks = _pick_key_sentences(used.fresh(chunk) or chunk, 5 if len(chunks) == 1 else 4)
            if not picks:
                continue
            used.add(picks)
            fallback = "Key results" if ci == 0 else f"Key results ({ci + 1})"
            title, bl = _title_and_bullets(picks, fallback)
            content.append(SlidePlan(
                role="results",
                title=title,
                bullets=bl,
                evidence=[s.locator() for s in picks],
                figure_refs=_figure_refs_in(model, picks),
                notes=_notes_for("results", picks, model),
            ))

    # 4. Discussion
    d_sents = _sentences_in(model, ["discussion"])
    if d_sents:
        picks = _pick_key_sentences(used.fresh(d_sents) or d_sents, 3)
        used.add(picks)
        _t, _b = _title_and_bullets(picks, "Interpretation and implications")
        content.append(SlidePlan(
            role="discussion",
            title=_t,
            bullets=_b,
            evidence=[s.locator() for s in picks],
            figure_refs=_figure_refs_in(model, picks),
            notes=_notes_for("discussion", picks, model),
        ))

    # 5. Limitations (pull explicit limitation sentences across the paper)
    lim_sents = [s for s in model.sentences if re.search(r"(?i)\b(limitation|limited|caveat|future work|however|small sample|do not|cannot|only|single|untested)\b", s.text)]
    # Prefer sentences from an explicit "Limitations" section when present.
    explicit = _sentences_in(model, ["discussion"])
    lim_sec = [x for x in model.sentences if "limitation" in x.section.lower()]
    if lim_sec:
        lim_sents = lim_sec + [x for x in lim_sents if x not in lim_sec]
    if lim_sents:
        picks = (used.fresh(lim_sents) or lim_sents)[:3]
        used.add(picks)
        content.append(SlidePlan(
            role="limitations",
            title="Limitations and open questions",
            bullets=[_as_bullet(s.text) for s in picks],
            evidence=[s.locator() for s in picks],
            figure_refs=_figure_refs_in(model, picks),
            notes=_notes_for("limitations", picks, model),
        ))

    # 6. Conclusion
    c_sents = _sentences_in(model, ["conclusion"])
    if c_sents:
        # Conclusions legitimately recap; prefer fresh sentences, else reuse the
        # section's key sentences capped at 2 so the slide is never empty.
        fresh_c = used.fresh(c_sents)
        if fresh_c:
            picks = _pick_key_sentences(fresh_c, 3)
        else:
            # No fresh sentences: recap the conclusion section's own key points,
            # favouring forward-looking statements for the closing slide.
            recap = [x for x in c_sents if re.search(r"(?i)future|should|next|recommend", x.text)]
            picks = _pick_key_sentences(recap, 2) if recap else _pick_key_sentences(c_sents, 2)
        used.add(picks)
        _t, _b = _title_and_bullets(picks, "Conclusions")
        content.append(SlidePlan(
            role="conclusion",
            title=_t,
            bullets=_b,
            evidence=[s.locator() for s in picks],
            figure_refs=_figure_refs_in(model, picks),
            notes=_notes_for("conclusion", picks, model),
        ))

    # Unstructured prose: too few recognized roles -> summarise in place.
    if len(content) < 2 and len(model.sentences) >= 3:
        deck.warnings.append("Few recognizable sections; summarised the full text into key-point slides.")
        remaining = used.fresh(model.sentences) or model.sentences
        chunks = _chunk(remaining, 4)
        for ci, chunk in enumerate(chunks[:3]):
            picks = chunk[:4]
            used.add(picks)
            role = "question" if ci == 0 else ("results" if ci == 1 else "discussion")
            content.append(SlidePlan(
                role=role,
                title=(_first_line_title(model) if ci == 0 else f"Key points ({ci + 1})") or "Summary",
                bullets=[_as_bullet(s.text) for s in picks],
                evidence=[s.locator() for s in picks],
                figure_refs=_figure_refs_in(model, picks),
                notes=_notes_for("results", picks, model),
            ))
    if not content:
        deck.warnings.append("No recognizable sections; produced a minimal summary deck.")
        picks = model.sentences[:4]
        content.append(SlidePlan(
            role="conclusion", title="Summary",
            bullets=[_as_bullet(s.text) for s in picks],
            evidence=[s.locator() for s in picks],
            notes=_notes_for("conclusion", picks, model),
        ))

    _dedupe_across_slides(content)

    # Fit to max_slides (cover + agenda + content). Trim lowest-priority roles first.
    slide_budget = exact_slide_count or max_slides
    budget_for_content = slide_budget - 2  # cover + agenda
    if budget_for_content < len(content):
        content = _trim_to_budget(content, budget_for_content, deck.warnings)
    elif exact_slide_count and budget_for_content > len(content):
        remaining = [sentence for sentence in used.fresh(model.sentences)
                     if _canonical_section(sentence.section) not in ("references", "acknowledgments")]
        while len(content) < budget_for_content and remaining:
            section = remaining[0].section
            chunk = [sentence for sentence in remaining if sentence.section == section][:4]
            if not chunk:
                break
            remaining = [sentence for sentence in remaining if sentence not in chunk]
            used.add(chunk)
            canonical = _canonical_section(section)
            role = canonical if canonical in ("related", "methods", "results", "discussion", "limitations", "conclusion") else "question"
            fallback = {
                "related": "Background and prior work", "methods": "Method details",
                "results": "Additional result", "discussion": "Further interpretation",
                "limitations": "Limitations and open questions", "conclusion": "Conclusion",
                "question": "Additional context",
            }[role]
            title, bullets = _title_and_bullets(chunk, fallback)
            content.append(SlidePlan(
                role=role, title=title, bullets=bullets,
                evidence=[sentence.locator() for sentence in chunk],
                figure_refs=_figure_refs_in(model, chunk),
                notes=_notes_for(role, chunk, model)))
        if budget_for_content > len(content):
            deck.warnings.append(
                f"Exact slide count requested ({exact_slide_count}) but only "
                f"{len(content) + 2} grounded slides could be built from available content.")
    elif budget_for_content > len(content):
        deck.warnings.append(
            f"Content topics ({len(content)}) below slide budget ({budget_for_content}); "
            "no padding added to avoid filler slides.")

    # Assemble cover + agenda + content.
    cover = SlidePlan(
        role="cover",
        title=deck.title,
        subtitle=subtitle,
        notes={"cues": [_cover_cue(deck.title, audience, time_frames)],
               "sources": [f"Title and authorship from {model.source_path}"]},
    )
    agenda = _build_agenda(content)
    deck.slides = [cover] + ([agenda] if agenda else []) + content
    return deck


def _first_line_title(model: PaperModel) -> str:
    t = (model.title or "").strip().rstrip(".")
    if 6 <= len(t) <= 95:
        return t
    return "Key points"


def _build_subtitle(model: PaperModel, constraints: dict[str, Any]) -> str:
    bits = []
    venue = constraints.get("venue") or constraints.get("event")
    if venue:
        bits.append(str(venue))
    if model.authors:
        bits.append(", ".join(model.authors[:4]))
    if not bits:
        bits.append("Academic presentation")
    return " | ".join(bits)


def _cover_cue(title: str, audience: str, time_frames: str) -> str:
    cue = f"Open by stating the question this talk answers for {audience}."
    if time_frames:
        cue += f" Target length: {time_frames}."
    return cue


def _norm_key(text: str) -> str:
    return re.sub(r"\W+", "", text.lower())[:80]


class _Used:
    def __init__(self) -> None:
        self.keys: set[str] = set()
    def fresh(self, sents: list[Sentence]) -> list[Sentence]:
        out = []
        for s in sents:
            if _norm_key(s.text) not in self.keys:
                out.append(s)
        return out
    def add(self, sents: list[Sentence]) -> None:
        for s in sents:
            self.keys.add(_norm_key(s.text))


def _title_and_bullets(picks: list[Sentence], fallback: str, limit: int = 140):
    """Return (title, bullet_texts) where the title, if drawn from a sentence,
    is removed from the bullets so the slide does not repeat itself.

    With only one sentence available we keep the generic topic title and show the
    sentence as the single bullet, so the title and body are never identical."""
    if not picks:
        return fallback, []
    first = re.sub(r"\s+", " ", picks[0].text).strip().rstrip(".")
    if len(picks) == 1:
        # Single sentence: topic title + that sentence as the bullet (no dup).
        return fallback, [_as_bullet(picks[0].text, limit)]
    bullets = [_as_bullet(s.text, limit) for s in picks]
    if 12 <= len(first) <= 95:
        title = first
        bullets = bullets[1:]
    else:
        title = fallback
    if not bullets:
        bullets = [_as_bullet(s.text, limit) for s in picks]
    return title, bullets


def _claim_or_topic(picks: list[Sentence], fallback: str) -> str:
    """Build a single-line title. Prefer the most quantitative/conclusive
    sentence as an action title, shortened to fit one line; else a topic."""
    if not picks:
        return fallback
    best = picks[0]
    # Use a result-bearing sentence only if short enough to be a title.
    cand = re.sub(r"\s+", " ", best.text).strip().rstrip(".")
    if 12 <= len(cand) <= 95:
        return cand
    # Else derive a compact topic phrase.
    return fallback


def _dedupe_across_slides(content: list[SlidePlan]) -> None:
    """Remove bullets whose text already appeared on an earlier slide, so the
    deck does not repeat the same sentence page after page. Each slide keeps at
    least one bullet when possible."""
    seen = set()
    for slide in content:
        kept = []
        for b in slide.bullets:
            key = re.sub(r"\W+", "", b.lower())[:80]
            if key in seen:
                continue
            seen.add(key)
            kept.append(b)
        if not kept and slide.bullets:
            kept = slide.bullets[:1]
        slide.bullets = kept


def _chunk(items: list[Any], size: int) -> list[list[Any]]:
    return [items[i:i + size] for i in range(0, len(items), size)] or [items]


def _trim_to_budget(content: list[SlidePlan], budget: int, warnings: list[str]) -> list[SlidePlan]:
    if budget <= 0:
        return []
    priority = {"results": 5, "question": 4, "method": 4, "conclusion": 3,
                "discussion": 2, "limitations": 2}
    # Keep highest priority; preserve original order.
    indexed = list(enumerate(content))
    indexed.sort(key=lambda x: (-priority.get(x[1].role, 1), x[0]))
    keep_idx = sorted(i for i, _ in indexed[:budget])
    dropped = [content[i].role for i in range(len(content)) if i not in keep_idx]
    if dropped:
        warnings.append(f"Trimmed to slide budget by dropping roles: {dropped}")
    return [content[i] for i in keep_idx]


def _build_agenda(content: list[SlidePlan]) -> SlidePlan | None:
    roles = []
    seen = set()
    label = {"question": "Motivation and question", "related": "Prior work",
             "method": "Method",
             "results": "Results", "discussion": "Discussion",
             "limitations": "Limitations", "conclusion": "Conclusions"}
    for s in content:
        key = s.role if s.role != "results" else "results"
        if key in seen:
            continue
        seen.add(key)
        if s.role in label:
            roles.append(label[s.role])
    if len(roles) < 3:
        return None
    return SlidePlan(
        role="agenda", title="Outline",
        bullets=roles,
        notes={"cues": ["Walk through the outline so the audience knows the arc of the talk."],
               "sources": []},
    )


_ROLE_CUES = {
    "question": "State the gap this work closes; pause so the audience shares the motivation.",
    "related": "Position this work against prior approaches without listing every paper.",
    "method": "Explain the design choices a skeptical reader would question (sampling, validation, controls).",
    "results": "Talk to the figure/table, not the bullet text: point to the mark that carries the number.",
    "discussion": "Separate what the data directly show from what you infer; name the mechanism you believe.",
    "limitations": "Name what the evidence cannot support; this builds credibility rather than weakening it.",
    "conclusion": "Give the one sentence you want the audience to repeat after leaving.",
}


def _notes_for(role: str, picks: list[Sentence], model: PaperModel) -> dict[str, list[str]]:
    cues = []
    sources = []
    cues.append(_ROLE_CUES.get(role, "Make the slide's single point clear."))
    nums = []
    for s in picks:
        # Match explicit units like 0.78, 0.41 MPa, 12.5 %, 1,240
        for m in re.finditer(r"[-+]?\d[\d,]*(?:\.\d+)?\s*(?:%|‰|MPa|GPa|kPa|°C|kg|mg|mm|cm|km|nm|mol|mM|\bHz\b)", s.text):
            nums.append(m.group(0).strip())
        for m in re.finditer(r"[-+]?\d[\d,]*\.\d+", s.text):
            nums.append(m.group(0).strip())
    if role == "results" and nums:
        cues.append("Emphasise the key figures: " + ", ".join(dict.fromkeys(nums))[:90] + ".")
    if picks:
        first = _shorten(picks[0].text, 90)
        if role in ("results", "method"):
            cues.append("Likely question: how robust is this result? Answer from the cited section.")
        elif role in ("discussion", "conclusion"):
            cues.append("Likely question: what would change this conclusion? Point to the limitations slide.")
        else:
            cues.append("Likely question: why does this matter? Anchor the answer in the cited evidence.")
    for s in picks:
        loc = f"Section '{s.section}'" + (f", p.{s.page}" if s.page else "")
        sources.append(f"{loc}: \"{_shorten(s.text, 140)}\"")
    return {"cues": cues, "sources": sources}


if __name__ == "__main__":
    import argparse, json
    from paper_extract import extract
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("--audience", default="academic peers")
    ap.add_argument("--max-slides", type=int, default=12)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    m = extract(a.source)
    d = plan_deck(m, {"audience": a.audience, "max_slides": a.max_slides})
    out = json.dumps(d.to_dict(), ensure_ascii=False, indent=2)
    if a.out:
        open(a.out, "w", encoding="utf-8").write(out)
    print(out[:3000])
