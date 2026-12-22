"""outline_plan.py -- build a slide-by-slide deck plan from a PaperModel.

Evidence-anchored: every bullet comes from a real sentence in the parsed paper;
every evidence entry is a verifiable locator (Figure N, Table N, section title, page).
Bullets are deduplicated across all slides globally so the same sentence never
appears on two different pages.

Usage:
    from outline_plan import plan_deck, DeckPlan
    deck = plan_deck(model, slide_count=8, audience="conference", language="en")
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from paper_extract import PaperModel, Sentence, _canonical_section


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class SlidePlan:
    role: str           # cover|question|method|results|discussion|limitations|conclusion
    title: str          # single-line claim
    subtitle: str = ""
    bullets: list = field(default_factory=list)
    evidence: list = field(default_factory=list)   # list of locator dicts
    notes: dict = field(default_factory=dict)      # {cue, key_evidence, anticipated_question}
    figure_refs: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "role": self.role,
            "title": self.title,
            "subtitle": self.subtitle,
            "bullets": self.bullets,
            "evidence": self.evidence,
            "notes": self.notes,
            "figure_refs": self.figure_refs,
        }


@dataclass
class DeckPlan:
    title: str
    subtitle: str
    audience: str
    language: str
    slides: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "subtitle": self.subtitle,
            "audience": self.audience,
            "language": self.language,
            "slide_count": len(self.slides),
            "slides": [s.to_dict() for s in self.slides],
            "warnings": self.warnings,
        }


# ---------------------------------------------------------------------------
# Sentence selection  (global dedup across all slides)
# ---------------------------------------------------------------------------

def _score_sentence(s: Sentence) -> float:
    t = s.text
    sc = 0.0
    if re.search(r"\d", t):
        sc += 2
    if re.search(r"(?:Figure|Table|Fig\.?|图|表)\s*\d", t, re.I):
        sc += 3
    if re.search(r"(?:propose|present|show|achieve|demonstrate|result|found|我们|提出|发现|结果)", t, re.I):
        sc += 1.5
    if len(t) < 30 or len(t) > 300:
        sc -= 1
    return sc


def _sents_for_role(model: PaperModel, role: str, used_sentences: set,
                    max_bullets: int = 4) -> tuple[list[str], list[dict]]:
    """Return (bullets, evidence_locators); never reuses a sentence already in used_sentences."""
    canon_map = {
        "question": ["question", "abstract", "related"],
        "method":   ["method"],
        "results":  ["results"],
        "discussion": ["discussion", "limitations"],
        "limitations": ["limitations", "discussion"],
        "conclusion":  ["conclusion"],
    }
    target_canons = canon_map.get(role, [role])

    matched: list[Sentence] = []
    for sec in model.sections:
        if _canonical_section(sec.title) in target_canons:
            for s in model.sentences:
                if s.section == sec.title:
                    matched.append(s)

    if not matched:
        matched = [s for s in model.sentences if s.text not in used_sentences][:30]

    matched.sort(key=_score_sentence, reverse=True)

    bullets = []
    seen_words: set[str] = set()
    for s in matched:
        if s.text in used_sentences:
            continue
        words = set(re.findall(r"\w+", s.text.lower()))
        overlap = len(words & seen_words) / max(len(words), 1)
        if overlap < 0.55:
            txt = s.text[:120]
            if txt and txt not in bullets:
                bullets.append(txt)
                seen_words |= words
                used_sentences.add(s.text)
        if len(bullets) >= max_bullets:
            break

    evidence: list[dict] = []
    seen_locs: set[str] = set()
    for s in matched[:max_bullets * 2]:
        for fig in model.figures:
            if fig.label.lower() in s.text.lower() and fig.label not in seen_locs:
                evidence.append(fig.locator())
                seen_locs.add(fig.label)
        loc_key = f"section:{s.section}"
        if s.section and loc_key not in seen_locs:
            evidence.append({"type": "section", "id": s.section, "page": s.page})
            seen_locs.add(loc_key)
        if len(evidence) >= 4:
            break

    return bullets, evidence


def _figure_refs_for_role(model: PaperModel, role: str) -> list[str]:
    canon_map = {
        "question": ["question", "abstract"],
        "method":   ["method"],
        "results":  ["results"],
        "discussion": ["discussion"],
        "conclusion": ["conclusion"],
    }
    target = canon_map.get(role, [])
    refs = []
    for fig in model.figures:
        for sec in model.sections:
            if _canonical_section(sec.title) in target:
                if fig.label.lower() in sec.text.lower() and fig.label not in refs:
                    refs.append(fig.label)
    return refs[:2]


# ---------------------------------------------------------------------------
# Claim-style slide title  (derived from section content, not raw header)
# ---------------------------------------------------------------------------

def _claim_title(role: str, sec_title: str, bullets: list[str], language: str) -> str:
    """Build a one-line claim title.  Prefer a sentence with a numeric claim or
    verb phrase from the section; fall back to a decorated section header."""
    # Try to pull a short claim sentence from bullets
    for b in bullets:
        # A sentence that starts with a subject verb pattern and has a number
        if re.search(r"\d", b) and len(b) <= 90:
            # strip trailing period then trim
            return b.rstrip(".").strip()[:80]
    # Fallback: role-keyed display titles
    if language == "zh":
        defaults = {
            "cover":       "",
            "question":    "研究问题与动机",
            "method":      "提出方法",
            "results":     "实验结果",
            "discussion":  "讨论与分析",
            "limitations": "局限性与展望",
            "conclusion":  "结论",
        }
    else:
        defaults = {
            "cover":       "",
            "question":    "Research Problem and Motivation",
            "method":      "Proposed Method",
            "results":     "Experimental Results",
            "discussion":  "Discussion and Analysis",
            "limitations": "Limitations and Future Work",
            "conclusion":  "Conclusion",
        }
    return defaults.get(role, sec_title[:80])


# ---------------------------------------------------------------------------
# Speaker notes
# ---------------------------------------------------------------------------

def _make_notes(role: str, title: str, bullets: list[str],
                evidence: list[dict], language: str) -> dict:
    if language == "zh":
        cues = {
            "cover":       "介绍研究背景，说明本报告的结构和贡献",
            "question":    "阐明问题的重要性，指出现有方法的不足之处",
            "method":      "详细介绍核心方法，突出与已有工作的本质区别",
            "results":     "逐项解读实验数据，引导听众关注关键图表和数字",
            "discussion":  "解释结果的意义，诚实说明边界条件和局限",
            "limitations": "诚实列举方法局限，引出未来工作方向",
            "conclusion":  "总结核心贡献，强调实际价值和后续工作",
        }
        q_tmpl = {
            "question":   "听众可能会问：为什么现有方法无法解决这个问题？",
            "method":     "听众可能会问：与基线方法相比的核心优势是什么？",
            "results":    "听众可能会问：结果是否在其他数据集上可复现？",
            "discussion": "听众可能会问：局限性是否影响实际应用？",
            "limitations":"听众可能会问：你们下一步计划如何克服这些局限？",
            "conclusion": "听众可能会问：下一步工作计划是什么？",
        }
    else:
        cues = {
            "cover":       "Introduce the research context; outline the talk structure for the audience.",
            "question":    "Emphasize why this problem matters and where prior approaches fall short.",
            "method":      "Walk through key design choices; highlight novelty vs. prior work.",
            "results":     "Guide the audience through each metric; point to key figures and tables.",
            "discussion":  "Interpret results honestly; proactively acknowledge limitations.",
            "limitations": "Name constraints openly; connect to concrete future directions.",
            "conclusion":  "Summarize contributions concisely; leave the take-home message.",
        }
        q_tmpl = {
            "question":    "Anticipated: Why hasn't this been solved before?",
            "method":      "Anticipated: How does this compare to the baseline in practice?",
            "results":     "Anticipated: Do these results generalize beyond this dataset?",
            "discussion":  "Anticipated: How do the limitations affect real-world deployment?",
            "limitations": "Anticipated: How will you address these limitations in future work?",
            "conclusion":  "Anticipated: What is the next step in this research?",
        }

    cue = cues.get(role, f"Present: {title[:60]}")
    key_ev = []
    for e in evidence[:3]:
        lbl = e.get("label") or e.get("id") or str(e)
        key_ev.append(str(lbl))
    if not key_ev:
        for b in bullets[:2]:
            nums = re.findall(r"\d+(?:\.\d+)?%?", b)
            key_ev.extend(nums[:2])
    anticipated = q_tmpl.get(role, "Anticipated: What are the broader implications?")

    return {
        "cue": cue,
        "key_evidence": key_ev[:4],
        "anticipated_question": anticipated,
    }


# ---------------------------------------------------------------------------
# Core planner
# ---------------------------------------------------------------------------

ROLE_ORDER = ["cover", "question", "method", "results", "results2",
              "discussion", "limitations", "conclusion"]


def plan_deck(
    model: PaperModel,
    slide_count: int = 8,
    audience: str = "academic",
    language: str | None = None,
) -> DeckPlan:
    lang = language or model.language or "en"

    sec_canons = {_canonical_section(s.title) for s in model.sections}

    base_roles = ["cover"]
    for role in ["question", "method", "results", "discussion", "limitations", "conclusion"]:
        if role in sec_canons or role in ("question", "results", "conclusion"):
            base_roles.append(role)

    seen = set(); roles = []
    for r in base_roles:
        if r not in seen:
            seen.add(r); roles.append(r)

    # split results if many figures
    results_figs = [f for f in model.figures
                    if any(_canonical_section(s.title) == "results"
                           for s in model.sections if f.label.lower() in s.text.lower())]
    if len(results_figs) >= 3 and "results" in roles:
        idx = roles.index("results")
        roles.insert(idx + 1, "results2")

    max_content = slide_count - 1
    content_roles = [r for r in roles if r != "cover"]
    if len(content_roles) > max_content:
        priority = ["results", "method", "question", "conclusion",
                    "discussion", "limitations", "results2"]
        content_roles = sorted(content_roles,
            key=lambda r: priority.index(r) if r in priority else 99)[:max_content]
        content_roles.sort(key=lambda r: ROLE_ORDER.index(r) if r in ROLE_ORDER else 99)
    roles = ["cover"] + content_roles

    while len(roles) < slide_count:
        roles.append("conclusion")

    # global used-sentences set to prevent cross-slide repetition
    used_sentences: set[str] = set()
    slides = []

    for role in roles[:slide_count]:
        actual_role = "results" if role == "results2" else role

        if role == "cover":
            sp = SlidePlan(
                role="cover",
                title=model.title or "Research Presentation",
                subtitle=", ".join(model.authors[:3]) if model.authors else "",
                bullets=[],
                evidence=[],
                notes=_make_notes("cover", model.title, [], [], lang),
                figure_refs=[],
            )
        else:
            best_sec = None
            for sec in model.sections:
                if _canonical_section(sec.title) == actual_role:
                    best_sec = sec
                    break

            bullets, evidence = _sents_for_role(
                model, actual_role, used_sentences, max_bullets=4)

            # results2: grab second batch (used_sentences already blocks first batch)
            # (already handled via used_sentences dedup)

            fig_refs = _figure_refs_for_role(model, actual_role)

            # claim title: prefer a numeric sentence from bullets, else role default
            claim_title = _claim_title(actual_role, best_sec.title if best_sec else "", bullets, lang)
            if role == "results2":
                claim_title = "More Results" if lang != "zh" else "更多结果"

            notes = _make_notes(actual_role, claim_title, bullets, evidence, lang)

            sp = SlidePlan(
                role=actual_role,
                title=claim_title,
                subtitle="",
                bullets=bullets,
                evidence=evidence,
                notes=notes,
                figure_refs=fig_refs,
            )
        slides.append(sp)

    return DeckPlan(
        title=model.title or "Presentation",
        subtitle=", ".join(model.authors[:2]) if model.authors else "",
        audience=audience,
        language=lang,
        slides=slides,
        warnings=model.warnings,
    )
