"""evidence_map.py -- page-level evidence locators from source paper text.

Input: source text (task.md / paper text / pdf-extracted text) plus the slide
plan JSON.  Output: per-slide evidence records {locator, quote, confidence} and
a coverage report: which figures/tables/sections are cited, which are unbacked.

Locator grammar (deterministic, regex-based, never invents a locator):
  Figure N  / Fig. N / 图 N        -> {"type":"figure","id":"Figure N"}
  Table N   / 表 N                  -> {"type":"table","id":"Table N"}
  Section 2.1 / 2.1 节 / §2.1        -> {"type":"section","id":"2.1"}
  "Author et al., 2024"             -> {"type":"citation","id":"..."}
  page p.N / 第 N 页                 -> {"type":"page","id":"N"}

Claims whose numbers do not appear in the source are flagged as unverified.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

FIG_RE = re.compile(r"(?:Figure|Fig\.?|图|圖)\s*([0-9]+[A-Za-z]?)", re.I)
TAB_RE = re.compile(r"(?:Table|表)\s*([0-9]+[A-Za-z]?)", re.I)
SEC_RE = re.compile(r"(?:§\s*|Section\s+|第\s*|^|\s)([0-9]+(?:\.[0-9]+){0,2})\s*(?:节|节\.|Section)?")
CITE_RE = re.compile(r"([A-Z][A-Za-z\-]+(?:\s+et\s+al\.?)?)[,\s]+\(?((?:19|20)\d{2})\)?")
PAGE_RE = re.compile(r"(?:page|p\.|第)\s*([0-9]+)\s*(?:页)?", re.I)
NUM_RE = re.compile(r"-?\d+(?:\.\d+)?%?")


def extract_locators(text: str):
    """Extract every explicit locator from a source text blob."""
    out = {"figures": set(), "tables": set(), "sections": set(),
           "citations": set(), "pages": set()}
    for m in FIG_RE.finditer(text):
        out["figures"].add("Figure " + m.group(1))
    for m in TAB_RE.finditer(text):
        out["tables"].add("Table " + m.group(1))
    for line in text.splitlines():
        s = line.strip()
        if re.match(r"^\d+(\.\d+){1,2}\s+\S", s):
            out["sections"].add(s.split()[0])
    for m in SEC_RE.finditer(text):
        g = m.group(1)
        if "." in g:
            out["sections"].add(g)
    for m in CITE_RE.finditer(text):
        out["citations"].add(f"{m.group(1)} ({m.group(2)})")
    for m in PAGE_RE.finditer(text):
        out["pages"].add(m.group(1))
    return {k: sorted(v) for k, v in out.items()}


def locators_in_slide_text(text: str):
    """Locators explicitly written in one slide's text."""
    return {
        "figures": sorted("Figure " + m.group(1) for m in FIG_RE.finditer(text)),
        "tables": sorted("Table " + m.group(1) for m in TAB_RE.finditer(text)),
        "sections": sorted(m.group(1) for m in SEC_RE.finditer(text) if "." in m.group(1)),
        "pages": sorted(m.group(1) for m in PAGE_RE.finditer(text)),
    }


def numbers_in(text: str):
    return {m.group(0).rstrip("%") for m in NUM_RE.finditer(text)}


def check_numbers(slide_text: str, source_text: str):
    """Numbers on a slide not found anywhere in the source text."""
    src_nums = numbers_in(source_text)
    missing = []
    for n in sorted(numbers_in(slide_text)):
        if n not in src_nums:
            missing.append(n)
    return missing


def build_evidence_map(source_text: str, slide_plan: list, slide_texts: list):
    """Return per-slide evidence records + coverage.

    slide_plan: list of {"title":..., "evidence":[...], "claim":...}
    slide_texts: list of the actual text placed on each slide (parallel).
    """
    src_loc = extract_locators(source_text)
    src_nums = numbers_in(source_text)
    records = []
    for i, (plan, text) in enumerate(zip(slide_plan, slide_texts)):
        sl = locators_in_slide_text(text)
        # declared evidence on the plan, if any, must be supported by the slide
        locs = []
        for fig in sl["figures"]:
            locs.append({"type": "figure", "id": fig,
                         "in_source": fig in src_loc["figures"],
                         "quote": _quote_for(source_text, fig)})
        for tab in sl["tables"]:
            locs.append({"type": "table", "id": tab,
                         "in_source": tab in src_loc["tables"],
                         "quote": _quote_for(source_text, tab)})
        for sec in sl["sections"]:
            locs.append({"type": "section", "id": sec,
                         "in_source": sec in src_loc["sections"],
                         "quote": _quote_for(source_text, sec)})
        missing_nums = [n for n in numbers_in(text) if n not in src_nums]
        records.append({
            "slide": i + 1,
            "title": plan.get("title", ""),
            "claim": plan.get("claim", ""),
            "locators": locs,
            "unverified_numbers": missing_nums,
            "n_supported": sum(1 for x in locs if x["in_source"]),
            "n_unsupported": sum(1 for x in locs if not x["in_source"]),
        })
    all_figs = sorted(src_loc["figures"])
    used_figs = sorted({x["id"] for r in records for x in r["locators"]
                        if x["type"] == "figure"})
    return {
        "records": records,
        "source_locators": src_loc,
        "coverage": {
            "figures_in_source": all_figs,
            "figures_cited": used_figs,
            "figures_uncited": [f for f in all_figs if f not in used_figs],
            "unsupported_locators": [x["id"] for r in records
                                     for x in r["locators"] if not x["in_source"]],
        },
    }


def _quote_for(source_text: str, locator: str, width: int = 160):
    """Return a short verbatim quote around the first occurrence of a locator."""
    m = re.search(re.escape(locator).replace(r"\ ", r"\s*"), source_text, re.I)
    if not m:
        return ""
    start = max(0, m.start() - 40)
    return source_text[start:m.end() + width].replace("\n", " ").strip()


def cmd_build(source_path: str, plan_path: str, out_path: str):
    src = Path(source_path).read_text(encoding="utf-8", errors="replace")
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    plan_list = plan.get("slides", plan) if isinstance(plan, dict) else plan
    texts = [json.dumps(p, ensure_ascii=False) for p in plan_list]
    ev = build_evidence_map(src, plan_list, texts)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(ev, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"written": str(out),
                      "slides": len(ev["records"]),
                      "unsupported": ev["coverage"]["unsupported_locators"],
                      "figures_uncited": ev["coverage"]["figures_uncited"]},
                     ensure_ascii=False))
    return 0


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    if argv[1] == "locators":
        text = Path(argv[2]).read_text(encoding="utf-8", errors="replace")
        print(json.dumps(extract_locators(text), ensure_ascii=False, indent=1))
        return 0
    if argv[1] == "build":
        return cmd_build(argv[2], argv[3], argv[4])
    print("usage: evidence_map.py locators SOURCE | build SOURCE PLAN OUT")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
