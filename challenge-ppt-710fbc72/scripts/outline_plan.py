"""outline_plan.py -- build a slide-by-slide deck plan from a PaperModel.

Evidence-anchored: every bullet comes from a real sentence in the parsed paper;
every evidence entry is a verifiable locator (Figure N, Table N, section title, page).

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
# Sentence selection
# ---------------------------------------------------------------------------

def _sents_for_role(model: PaperModel, role: str, max_bullets: int = 4) -> tuple[list[str], list[dict]]:
    """Return (bullets, evidence_locators) for a given role, drawn from real sentences."""
    canon_map = {
        "question": ["question", "abstract", "related"],
        "method": ["method"],
        "results": ["results"],
        "discussion": ["discussion", "limitations"],
        "limitations": ["limitations", "discussion"],
        "conclusion": ["conclusion"],
    }
    target_canons = canon_map.get(role, [role])

    # collect sentences from matching sections
    matched: list[Sentence] = []
    for sec in model.sections:
        if _canonical_section(sec.title) in target_canons:
            for s in model.sentences:
                if s.section == sec.title:
                    matched.append(s)

    # fallback: use all sentences if none matched
    if not matched:
        matched = model.sentences[:30]

    # score by informativeness: prefer sentences with numbers, figure refs, claims
    def score(s: Sentence) -> float:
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

    matched.sort(key=score, reverse=True)

    # deduplicate by content similarity
    bullets = []
    seen_words: set[str] = set()
    for s in matched:
        words = set(re.findall(r"\w+", s.text.lower()))
        overlap = len(words & seen_words) / max(len(words), 1)
        if overlap < 0.6:
            # truncate to 120 chars
            txt = s.text[:120]
            if txt and txt not in bullets:
                bullets.append(txt)
                seen_words |= words
        if len(bullets) >= max_bullets:
            break

    # build evidence locators
    evidence: list[dict] = []
    seen_locs: set[str] = set()
    for s in matched[:max_bullets * 2]:
        for fig in model.figures:
            if fig.label.lower() in s.text.lower() and fig.label not in seen_locs:
                evidence.append(fig.locator())
                seen_locs.add(fig.label)
        # section locator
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
        "method": ["method"],
        "results": ["results"],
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
# Speaker notes
# ---------------------------------------------------------------------------

def _make_notes(role: str, title: str, bullets: list[str],
                evidence: list[dict], language: str) -> dict:
    if language == "zh":
        cues = {
            "cover": "介绍本研究的核心问题和背景，让听众了解本报告的结构",
            "question": "重点说明为什么这个问题重要，以及现有方法的不足",
            "method": "清晰描述核心方法，强调与已有工作的差异",
            "results": "逐项说明主要实验结果，引导听众关注关键数字和图表",
            "discussion": "分析结果的意义，诚实说明局限性",
            "limitations": "诚实列举方法局限，引出未来工作方向",
            "conclusion": "总结核心贡献，强调实际意义和后续工作",
        }
        q_tmpl = {
            "question": "听众可能会问：为什么这个问题之前没被解决？",
            "method": "听众可能会问：与基线方法相比的核心优势是什么？",
            "results": "听众可能会问：结果是否在其他数据集上可复现？",
            "discussion": "听众可能会问：局限性是否影响实际应用？",
            "conclusion": "听众可能会问：下一步工作计划是什么？",
        }
    else:
        cues = {
            "cover": "Introduce the core problem and research context; outline the talk structure for the audience.",
            "question": "Emphasize why this problem matters and what prior approaches fail to address.",
            "method": "Walk through the key design choices; highlight what is novel vs. prior work.",
            "results": "Guide the audience through the main metrics; point to key figures and tables.",
            "discussion": "Interpret the results honestly; acknowledge limitations proactively.",
            "limitations": "Name the specific constraints openly; connect to future directions.",
            "conclusion": "Summarize contributions concisely; leave the audience with the take-home message.",
        }
        q_tmpl = {
            "question": "Anticipated: Why hasn't this been solved before?",
            "method": "Anticipated: How does this compare to the baseline in practice?",
            "results": "Anticipated: Do these results generalize beyond this dataset?",
            "discussion": "Anticipated: How do the limitations affect real-world deployment?",
            "conclusion": "Anticipated: What is the next step in this research line?",
        }

    cue = cues.get(role, f"Present: {title}")
    key_ev = []
    for e in evidence[:3]:
        lbl = e.get("label") or e.get("id") or str(e)
        key_ev.append(str(lbl))
    if not key_ev:
        # pull numbers from bullets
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

ROLE_ORDER = ["cover", "question", "method", "results", "discussion", "limitations", "conclusion"]

ROLE_TITLES_EN = {
    "cover": "",   # filled from paper title
    "question": "Research Problem and Motivation",
    "method": "Proposed Method",
    "results": "Experimental Results",
    "discussion": "Discussion",
    "limitations": "Limitations and Future Work",
    "conclusion": "Conclusion",
}
ROLE_TITLES_ZH = {
    "cover": "",
    "question": "研究问题与背景",
    "method": "方法",
    "results": "实验结果",
    "discussion": "讨论",
    "limitations": "局限与展望",
    "conclusion": "结论",
}


def plan_deck(
    model: PaperModel,
    slide_count: int = 8,
    audience: str = "academic",
    language: str | None = None,
) -> DeckPlan:
    lang = language or model.language or "en"
    role_titles = ROLE_TITLES_ZH if lang == "zh" else ROLE_TITLES_EN

    # determine which roles have content in the paper
    sec_canons = {_canonical_section(s.title) for s in model.sections}

    # always include cover + conclusion; include others based on content
    base_roles = ["cover"]
    for role in ["question", "method", "results", "discussion", "limitations", "conclusion"]:
        canon = role if role not in ("limitations",) else "limitations"
        if canon in sec_canons or role in ("question", "results", "conclusion"):
            base_roles.append(role)

    # deduplicate, keep order
    seen = set()
    roles = []
    for r in base_roles:
        if r not in seen:
            seen.add(r)
            roles.append(r)

    # check if results section is long (many figures) → split
    results_figs = [f for f in model.figures
                    if any(_canonical_section(s.title) == "results"
                           for s in model.sections if f.label.lower() in s.text.lower())]
    if len(results_figs) >= 3 and "results" in roles:
        idx = roles.index("results")
        roles.insert(idx + 1, "results2")

    # trim or pad to slide_count
    max_content = slide_count - 1  # leave room for cover
    content_roles = [r for r in roles if r != "cover"]
    if len(content_roles) > max_content:
        # keep highest-priority roles
        priority = ["results", "method", "question", "conclusion", "discussion", "limitations", "results2"]
        content_roles = sorted(content_roles, key=lambda r: priority.index(r) if r in priority else 99)[:max_content]
        content_roles.sort(key=lambda r: ROLE_ORDER.index(r) if r in ROLE_ORDER else 99)
    roles = ["cover"] + content_roles

    # pad with extra content pages if needed
    while len(roles) < slide_count:
        roles.append("conclusion")

    slides = []

    for i, role in enumerate(roles[:slide_count]):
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
            default_title = role_titles.get(role, role.capitalize())
            # override title with matching section title if available
            best_sec = None
            for sec in model.sections:
                if _canonical_section(sec.title) == actual_role:
                    best_sec = sec
                    break

            # For results2 show sub-results
            use_role = actual_role
            if role == "results2":
                default_title = (
                    "More Results" if lang == "en" else "更多结果"
                )

            sec_title = best_sec.title if best_sec else default_title

            bullets, evidence = _sents_for_role(model, use_role, max_bullets=4)
            # For results2 skip first 2 bullets (already used)
            if role == "results2":
                bullets = bullets[2:] or bullets

            fig_refs = _figure_refs_for_role(model, use_role)
            notes = _make_notes(use_role, sec_title, bullets, evidence, lang)

            sp = SlidePlan(
                role=actual_role,
                title=sec_title[:80],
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
