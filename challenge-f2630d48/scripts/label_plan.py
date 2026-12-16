#!/usr/bin/env python3
"""Build a deterministic label-repair ledger from supplied case inputs."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any, Iterable


SCHEMA = "scientific-label-repair-plan/v1"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
TEXT_SUFFIXES = {".json", ".jsonl", ".csv", ".md", ".txt", ".yaml", ".yml"}
CONTRACT_KEYS = {
    "output_contract", "contract", "required_outputs", "expected_outputs",
    "required_fields", "outputs",
}
LANGUAGE_KEYS = {
    "language", "target_language", "output_language", "locale",
    "bilingual", "language_mode", "target_locale",
}
REPLACEMENT_KEYS = {
    "replacements", "replacement", "terms", "term_table", "labels",
    "mappings", "rename", "edits", "corrections", "text_pairs",
}
LOCATION_KEYS = {
    "location", "bbox", "box", "position", "coordinates", "center",
    "object_id", "target_object", "anchor",
}
FONT_KEYS = {"font_rules", "font", "fonts", "typography", "font_policy"}


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None


def read_jsonl(path: Path) -> list[Any]:
    result: list[Any] = []
    try:
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if line.strip():
                result.append(json.loads(line))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return []
    return result


def iter_values(value: Any, key: str | None = None) -> Iterable[tuple[str | None, Any]]:
    yield key, value
    if isinstance(value, dict):
        for child_key, child in value.items():
            yield from iter_values(child, str(child_key))
    elif isinstance(value, list):
        for child in value:
            yield from iter_values(child, key)


def find_key(value: Any, keys: set[str]) -> Any:
    wanted = {normalize_key(item) for item in keys}
    for key, child in iter_values(value):
        if key and normalize_key(key) in wanted and child is not None:
            return child
    return None


def normalize_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")


def normalize_text(value: str) -> str:
    """Normalize only for matching and duplicate detection; never render this."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value))).strip()


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def safe_relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def json_documents(input_root: Path) -> list[tuple[Path, Any]]:
    documents: list[tuple[Path, Any]] = []
    for path in sorted(input_root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in {".json", ".jsonl"}:
            continue
        if "output" in {part.lower() for part in path.parts}:
            continue
        payload = read_json(path) if path.suffix.lower() == ".json" else read_jsonl(path)
        if payload is not None and payload != []:
            documents.append((path, payload))
    return documents


def discover_case(input_root: Path) -> tuple[dict[str, Any], Path | None]:
    preferred = input_root / "case.json"
    if preferred.is_file():
        payload = read_json(preferred)
        if isinstance(payload, dict):
            return payload, preferred
    for path in sorted(input_root.rglob("case*.json")):
        payload = read_json(path)
        if isinstance(payload, dict):
            return payload, path
    return {}, None


def discover_contract(case: dict[str, Any], input_root: Path) -> Any:
    value = case.get("output_contract")
    if value is not None:
        return resolve_reference(value, input_root)
    value = find_key(case, CONTRACT_KEYS)
    if value is not None:
        return resolve_reference(value, input_root)
    for path, payload in json_documents(input_root):
        if path.name.lower().startswith("case"):
            continue
        value = find_key(payload, CONTRACT_KEYS)
        if value is not None:
            return resolve_reference(value, input_root)
    return None


def resolve_reference(value: Any, input_root: Path) -> Any:
    if isinstance(value, str):
        for candidate in (input_root / value, input_root / Path(value).name):
            if candidate.is_file() and candidate.suffix.lower() in {".json", ".jsonl"}:
                return read_json(candidate) if candidate.suffix.lower() == ".json" else read_jsonl(candidate)
    return value


def contract_fields(contract: Any) -> list[str]:
    fields: list[str] = []

    def add(name: Any) -> None:
        if not isinstance(name, str):
            return
        item = name.strip()
        if item and item not in {"required", "properties", "type", "items", "value"} and item not in fields:
            fields.append(item)

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key in ("required", "required_fields"):
                if isinstance(value.get(key), list):
                    for child in value[key]:
                        add(child)
            properties = value.get("properties")
            if isinstance(properties, dict):
                for key in properties:
                    add(key)
            for key, child in value.items():
                if key in {"required", "required_fields", "properties"}:
                    continue
                if isinstance(child, dict) and ("required" in child or "type" in child or "value" in child):
                    add(key)
                elif isinstance(child, (dict, list)):
                    walk(child)
        elif isinstance(value, list):
            for child in value:
                if isinstance(child, str):
                    add(child)
                elif isinstance(child, dict):
                    for name in ("name", "field", "key", "path", "file", "output"):
                        add(child.get(name))
                    walk(child)

    walk(contract)
    return fields


def explicit_image_strings(case: dict[str, Any]) -> list[str]:
    names: list[str] = []
    keys = {"image", "image_path", "original", "original_image", "input_image",
            "source_image", "figure", "figure_path", "artwork"}
    for key, value in iter_values(case):
        if not key or normalize_key(key) not in keys:
            continue
        if isinstance(value, str) and Path(value).suffix.lower() in IMAGE_SUFFIXES:
            names.append(value)
        elif isinstance(value, dict):
            for child in value.values():
                if isinstance(child, str) and Path(child).suffix.lower() in IMAGE_SUFFIXES:
                    names.append(child)
    return list(dict.fromkeys(names))


def discover_image(case: dict[str, Any], input_root: Path) -> Path | None:
    for value in explicit_image_strings(case):
        candidate = (input_root / value).resolve()
        if candidate.is_file():
            return candidate
        matches = [path for path in input_root.rglob(Path(value).name) if path.is_file()]
        if len(matches) == 1:
            return matches[0]
    for name in ("original.png", "input.png", "source.png", "figure.png"):
        candidate = input_root / name
        if candidate.is_file():
            return candidate
    images = [
        path for path in sorted(input_root.rglob("*"))
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
        and "output" not in {part.lower() for part in path.parts}
    ]
    return images[0] if len(images) == 1 else None


def read_task(input_root: Path, case: dict[str, Any]) -> tuple[str, Path | None]:
    task_file = case.get("task_file")
    candidates: list[Path] = []
    if isinstance(task_file, str):
        candidates.extend([input_root / task_file, input_root / Path(task_file).name])
    candidates.extend([input_root / "task.md", input_root / "TASK.md"])
    for path in candidates:
        if path.is_file():
            try:
                return path.read_text(encoding="utf-8-sig"), path
            except (OSError, UnicodeError):
                continue
    return "", None


def infer_language(case: dict[str, Any], task_text: str) -> str:
    value = find_key(case, LANGUAGE_KEYS)
    if isinstance(value, dict):
        if value.get("bilingual") is True:
            return "bilingual"
        value = value.get("target") or value.get("mode") or value.get("name")
    if isinstance(value, str):
        lower = normalize_text(value).casefold()
        if any(word in lower for word in ("bilingual", "双语", "中英")):
            return "bilingual"
        if any(word in lower for word in ("chinese", "中文", "zh")):
            return "zh"
        if any(word in lower for word in ("english", "英文", "en")):
            return "en"
    lower = task_text.casefold()
    if any(word in lower for word in ("双语", "bilingual", "中英对照")):
        return "bilingual"
    if any(word in lower for word in ("中文版", "中文标签", "改为中文", "用中文")):
        return "zh"
    if any(word in lower for word in ("英文版", "英文标签", "保持英文", "保留英文", "english version")):
        return "en"
    return "unknown"


def load_font_rules(case: dict[str, Any], input_root: Path) -> tuple[dict[str, Any], Path | None]:
    value = find_key(case, FONT_KEYS)
    path = input_root / "font_rules.json"
    if path.is_file():
        loaded = read_json(path)
        if isinstance(loaded, dict):
            return loaded, path
    if isinstance(value, dict):
        return value, None
    return {}, None


def load_text_candidates(input_root: Path) -> list[tuple[Path, str]]:
    candidates: list[tuple[Path, str]] = []
    for path in sorted(input_root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if path.name.lower() in {"case.json", "font_rules.json"} or "output" in {part.lower() for part in path.parts}:
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            continue
        candidates.append((path, text))
    return candidates


def parse_pairs(value: Any, source: str) -> list[dict[str, Any]]:
    """Flatten replacement shapes without inventing wording."""
    items: list[dict[str, Any]] = []

    def add(source_text: Any, target_text: Any, extra: dict[str, Any] | None = None) -> None:
        if not isinstance(source_text, str) or not source_text.strip():
            return
        if isinstance(target_text, dict):
            target = target_text.get("target") or target_text.get("to") or target_text.get("new") or target_text.get("text")
            if target is None:
                target = {k: v for k, v in target_text.items() if isinstance(v, str)}
        else:
            target = target_text
        if not isinstance(target, str) and not isinstance(target, dict):
            return
        record = {
            "source": source_text.strip(),
            "target": target,
            "source_ref": source,
        }
        if extra:
            record.update({key: deep_value(val) for key, val in extra.items() if val is not None})
        items.append(record)

    def walk(item: Any) -> None:
        if isinstance(item, list):
            for child in item:
                walk(child)
        elif isinstance(item, dict):
            source_text = item.get("from") or item.get("source") or item.get("old") or item.get("original") or item.get("incorrect")
            target_text = item.get("to") or item.get("target") or item.get("new") or item.get("correct") or item.get("replacement")
            if source_text is not None and target_text is not None:
                extra = {key: item[key] for key in LOCATION_KEYS | LANGUAGE_KEYS | {"note", "confidence", "required"} if key in item}
                add(source_text, target_text, extra)
                return
            for key, child in item.items():
                if normalize_key(key) in REPLACEMENT_KEYS:
                    walk(child)
                elif isinstance(child, str) and "\n" not in child and not key.lower().endswith("id"):
                    pass
        elif isinstance(item, str):
            pass

    walk(value)
    return items


def deep_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): deep_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [deep_value(v) for v in value]
    return value


def parse_task_table(task_text: str, source: str) -> list[dict[str, Any]]:
    """Read explicit Markdown table rows and quoted old/new instructions."""
    rows: list[dict[str, Any]] = []
    headers: list[str] | None = None
    for line in task_text.splitlines():
        if not line.strip().startswith("|") or not line.strip().endswith("|"):
            continue
        cells = [cell.strip().strip("`") for cell in line.strip().strip("|").split("|")]
        if not cells or any(set(cell) <= {"-", ":", " "} for cell in cells):
            continue
        if all(cell.casefold() in {"source", "from", "old", "原文", "错误写法", "original"} for cell in cells[:1]):
            headers = cells
            continue
        if headers:
            by_name = {normalize_key(name): value for name, value in zip(headers, cells)}
            source_text = next((by_name[key] for key in ("from", "source", "old", "original", "错误写法") if key in by_name), None)
            target_text = next((by_name[key] for key in ("to", "target", "new", "correct", "正确写法") if key in by_name), None)
            if source_text and target_text:
                rows.append({"source": source_text, "target": target_text, "source_ref": source})
                continue
        if len(cells) >= 2:
            source_text, target_text = cells[0], cells[1]
            if target_text and not source_text.casefold().startswith(("英文", "中文", "language", "说明")):
                rows.append({"source": source_text, "target": target_text, "source_ref": source})
    # Explicit two-sided quoted edits. This remains conservative: both labels must
    # be present in the user-provided instructions, never translated by the Skill.
    quote = r'[“"\'`]([^“”"\'`\n]{1,160})[”"\'`]'
    patterns = [
        rf'(?:change|replace|correct)\s+(?:the\s+)?{quote}\s+(?:with|to|into)\s+{quote}',
        rf'(?:将|把)\s*{quote}\s*(?:改成|改为|替换为|更正为|修正为)\s*{quote}',
        rf'{quote}\s*(?:→|->|=>)\s*{quote}',
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, task_text, flags=re.I):
            source_text, target_text = match.group(1).strip(), match.group(2).strip()
            if source_text != target_text:
                rows.append({"source": source_text, "target": target_text, "source_ref": source})
    dedup: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        key = (normalize_text(row["source"]), normalize_text(str(row["target"])))
        if key not in seen:
            seen.add(key)
            dedup.append(row)
    return dedup


def discover_replacements(case: dict[str, Any], input_root: Path, task_text: str, task_path: Path | None) -> tuple[list[dict[str, Any]], list[str], str | None]:
    found: list[dict[str, Any]] = []
    sources: list[str] = []
    explicit = find_key(case, REPLACEMENT_KEYS)
    if explicit is not None:
        parsed = parse_pairs(explicit, "case.json")
        if parsed:
            found.extend(parsed)
            sources.append("case.json")
    for path, text in load_text_candidates(input_root):
        parsed: list[dict[str, Any]] = []
        if path.suffix.lower() in {".json", ".jsonl"}:
            payload = read_json(path) if path.suffix.lower() == ".json" else read_jsonl(path)
            if payload is not None:
                parsed = parse_pairs(payload, safe_relative(path, input_root))
        elif path.suffix.lower() == ".csv":
            try:
                rows = list(csv.DictReader(text.splitlines()))
                for row in rows:
                    source_text = row.get("from") or row.get("source") or row.get("old") or row.get("original")
                    target_text = row.get("to") or row.get("target") or row.get("new") or row.get("correct")
                    if source_text and target_text:
                        parsed.append({"source": source_text.strip(), "target": target_text.strip(), "source_ref": safe_relative(path, input_root)})
            except csv.Error:
                parsed = []
        if parsed:
            found.extend(parsed)
            sources.append(safe_relative(path, input_root))
    if not found and task_text:
        parsed = parse_task_table(task_text, safe_relative(task_path, input_root) if task_path else "task.md")
        if parsed:
            found.extend(parsed)
            sources.append(safe_relative(task_path, input_root) if task_path else "task.md")
    dedup: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in found:
        key = (normalize_text(item["source"]), normalize_text(str(item["target"])))
        if key not in seen:
            seen.add(key)
            dedup.append(item)
    return dedup, sources, None


def image_dimensions(path: Path | None) -> tuple[int, int] | None:
    if path is None:
        return None
    try:
        from PIL import Image  # type: ignore[import-not-found]
        with Image.open(path) as image:
            return image.size
    except (ImportError, OSError):
        pass
    try:
        data = path.read_bytes()[:32]
        if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
            import struct
            width, height = struct.unpack(">II", data[16:24])
            return int(width), int(height)
    except OSError:
        pass
    return None


def estimate_text_width(text: str, size: float) -> float:
    # Conservative enough for normal scientific sans-serif labels; CJK is wider.
    units = 0.0
    for char in text:
        units += 1.0 if unicodedata.east_asian_width(char) in {"W", "F"} else 0.56
    return round(units * size, 1)


def field_value(contract: Any, field: str) -> str | None:
    if isinstance(contract, dict):
        direct = contract.get(field)
        if isinstance(direct, str):
            return direct
        if isinstance(direct, dict):
            for key in ("value", "path", "file"):
                if isinstance(direct.get(key), str):
                    return direct[key]
        for key, child in contract.items():
            if isinstance(child, dict):
                found = field_value(child, field)
                if found:
                    return found
    if isinstance(contract, (str, list)):
        return field if field in contract_fields(contract) else None
    return None


def figure_output(contract: Any) -> str:
    for name in ("figure", "figure_path", "output_figure", "image", "revised_image"):
        value = field_value(contract, name)
        if value:
            return value
    return "figure.png"


def labels_output(contract: Any) -> str:
    for name in ("labels_check", "labels_check_path", "label_check", "labels"):
        value = field_value(contract, name)
        if value:
            return value
    return "labels_check.json"


def make_prompt(case_id: str, language: str, image_name: str, items: list[dict[str, Any]], rules: dict[str, Any]) -> str:
    lines = [
        "Use case: text-localization",
        "Asset type: scientific figure label correction",
        f"Case: {case_id}",
        f"Input image: {image_name} (edit target; use the original, not a style reference)",
        f"Output language: {language}",
        "Primary request: Replace only the specified label text in the input image. Keep every non-target graphic and the original canvas unchanged.",
        "Edit ledger (old -> new; do not merge or omit rows):",
    ]
    for item in items:
        target = item["target"]
        if isinstance(target, dict):
            target = " / ".join(str(value) for value in target.values() if isinstance(value, str))
        lines.append(f"- {item['id']}: {item['source']} -> {target}")
    lines.extend([
        f"Typography rules: {json.dumps(rules, ensure_ascii=False, sort_keys=True)}",
        "Constraints: preserve axes, arrows, connectors, node counts, colors, geometry, scientific marks and background; do not crop, rotate, mirror, rescale or add a language version not requested.",
        "Text must be exact, including case, punctuation, numbers, units, Greek letters, subscripts and superscripts. Use only adjacent empty space and the supplied minimum font size; never delete scientific qualifiers.",
        "Avoid: invented translations, extra labels, decorative text, a third language, watermarks, and changes to plotted data.",
    ])
    return "\n".join(lines) + "\n"


def build_plan(case_id: str, language: str, image: Path | None, input_root: Path,
               replacements: list[dict[str, Any]], sources: list[str], rules: dict[str, Any],
               rules_path: Path | None, contract: Any, contract_path: Path | None) -> dict[str, Any]:
    size = image_dimensions(image)
    minimum = rules.get("minimum_size") or rules.get("min_size") or rules.get("min_font_size") or 8
    try:
        minimum_float = float(minimum)
    except (TypeError, ValueError):
        minimum_float = 8.0
    items: list[dict[str, Any]] = []
    for index, replacement in enumerate(replacements, 1):
        target = replacement["target"]
        target_text = " / ".join(str(value) for value in target.values() if isinstance(value, str)) if isinstance(target, dict) else str(target)
        source_text = str(replacement["source"])
        location = next((replacement[key] for key in LOCATION_KEYS if key in replacement), None)
        base_size = rules.get("base_size") or rules.get("font_size") or 14
        try:
            base_size_float = float(base_size)
        except (TypeError, ValueError):
            base_size_float = 14.0
        lines = [part.strip() for part in re.split(r"\s*/\s*|\n", target_text) if part.strip()] if language == "bilingual" else [target_text]
        width = max(estimate_text_width(line, base_size_float) for line in lines)
        items.append({
            "id": f"L{index:02d}", "source": source_text, "target": target,
            "target_text": target_text, "language": language,
            "location": location, "source_ref": replacement.get("source_ref"),
            "normalized_equal": normalize_text(source_text) == normalize_text(target_text),
            "layout": {
                "lines": lines, "estimated_width_px_at_base": width,
                "min_font_size": minimum_float, "line_height_factor": rules.get("line_height", 1.2),
                "strategy": "preserve; then adjacent whitespace; then minimum-size wrap",
            },
            "status": "planned" if image else "unresolved",
            "observed_text": None,
        })
    prompt_items = [{"id": item["id"], "source": item["source"], "target": item["target"]} for item in items]
    prompt = make_prompt(case_id, language, safe_relative(image, input_root) if image else "MISSING", prompt_items, rules)
    return {
        "schema_version": SCHEMA,
        "case_id": case_id,
        "language": language,
        "image": {
            "path": safe_relative(image, input_root) if image else None,
            "exists": image is not None and image.is_file(),
            "bytes": image.stat().st_size if image and image.is_file() else None,
            "sha256": digest(image) if image and image.is_file() else None,
            "width": size[0] if size else None,
            "height": size[1] if size else None,
        },
        "font_rules": {"values": rules, "source": safe_relative(rules_path, input_root) if rules_path else None},
        "replacement_sources": sources,
        "contract": {"value": contract, "declared_fields": contract_fields(contract),
                     "source": safe_relative(contract_path, input_root) if contract_path else None},
        "outputs": {"figure": figure_output(contract), "labels_check": labels_output(contract), "result": "result.json"},
        "items": items,
        "image_prompt": prompt,
        "created_at_epoch": time.time(),
        "limitations": [
            "The image editor must inspect the actual image; this planner does not OCR it.",
            "Estimated widths are a layout aid, not measured glyph bounds.",
        ] + ([] if image else ["No original image was found; no figure edit can be completed."]) + ([] if items else ["No explicit source-to-target text table was found; wording must remain unresolved."]),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Plan scientific-label replacements")
    parser.add_argument("--input", type=Path, default=Path("/input"))
    parser.add_argument("--output", type=Path, default=Path("/app/work/plan"))
    parser.add_argument("--case-id", default=os.environ.get("CASE_ID"))
    args = parser.parse_args()
    input_root = args.input.resolve()
    output_root = args.output.resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    case, case_path = discover_case(input_root)
    case_id = str(args.case_id or case.get("case_id") or find_key(case, {"case_id", "id"}) or "case")
    task_text, task_path = read_task(input_root, case)
    language = infer_language(case, task_text)
    image = discover_image(case, input_root)
    rules, rules_path = load_font_rules(case, input_root)
    replacements, sources, warning = discover_replacements(case, input_root, task_text, task_path)
    contract = discover_contract(case, input_root)
    plan = build_plan(case_id, language, image, input_root, replacements, sources, rules,
                      rules_path, contract, case_path)
    if warning:
        plan["limitations"].append(warning)
    (output_root / "label_plan.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (output_root / "image_prompt.txt").write_text(str(plan["image_prompt"]), encoding="utf-8")
    print(json.dumps({"status": "planned" if image and replacements else "partial",
                      "case_id": case_id, "language": language,
                      "replacements": len(replacements), "image": plan["image"]["path"],
                      "plan": str(output_root / "label_plan.json")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
