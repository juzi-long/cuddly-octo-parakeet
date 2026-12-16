#!/usr/bin/env python3
"""Validate label-edit artifacts and write truthful result.json/report.md."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Iterable


SCHEMA = "scientific-label-repair-result/v1"
CHECK_SCHEMA = "scientific-label-check/v1"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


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


def discover_case(input_root: Path) -> dict[str, Any]:
    for name in ("case.json", "CASE.json"):
        path = input_root / name
        payload = read_json(path)
        if isinstance(payload, dict):
            return payload
    for path in sorted(input_root.rglob("case*.json")):
        payload = read_json(path)
        if isinstance(payload, dict):
            return payload
    return {}


def discover_contract(case: dict[str, Any], input_root: Path) -> Any:
    value = case.get("output_contract")
    if value is not None:
        return value
    value = find_key(case, {"output_contract", "contract", "required_outputs", "expected_outputs"})
    if value is not None:
        if isinstance(value, str) and (input_root / value).is_file():
            return read_json(input_root / value)
        return value
    return None


def contract_fields(contract: Any) -> list[str]:
    fields: list[str] = []

    def add(name: Any) -> None:
        if isinstance(name, str) and name.strip() and name.strip() not in {"required", "properties", "type", "items", "value"} and name.strip() not in fields:
            fields.append(name.strip())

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


def contract_path(contract: Any, aliases: list[str]) -> str | None:
    for alias in aliases:
        if isinstance(contract, dict):
            value = contract.get(alias)
            if isinstance(value, str):
                return value
            if isinstance(value, dict):
                for key in ("value", "path", "file"):
                    if isinstance(value.get(key), str):
                        return value[key]
    return None


def image_path(input_root: Path, case: dict[str, Any], plan: dict[str, Any]) -> Path | None:
    candidates: list[Path] = []
    plan_image = plan.get("image", {}).get("path") if isinstance(plan.get("image"), dict) else None
    if isinstance(plan_image, str):
        candidates.extend([input_root / plan_image, input_root / Path(plan_image).name])
    for name in ("original.png", "input.png", "source.png"):
        candidates.append(input_root / name)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    images = [path for path in sorted(input_root.rglob("*")) if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES]
    return images[0] if len(images) == 1 else None


def load_image(path: Path):
    try:
        from PIL import Image, ImageChops, ImageDraw  # type: ignore[import-not-found]
        image = Image.open(path)
        return image, ImageChops, ImageDraw
    except ImportError:
        return None, None, None


def normalize(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip()


def image_check(original: Path | None, output: Path | None, plan: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {
        "policy": "dimensions and frame/pixel comparison; text correctness requires visual inspection",
        "dimensions_match": None,
        "changed_fraction": None,
        "outside_edit_fraction": None,
        "non_target_unchanged": None,
    }
    if original is None or output is None or not original.is_file() or not output.is_file():
        result["error"] = "original or output image is missing"
        return result
    image, chops, draw = load_image(original)
    if image is None:
        result["error"] = "Pillow is unavailable; dimensions cannot be independently checked"
        return result
    try:
        from PIL import Image
        with Image.open(original) as source, Image.open(output) as revised:
            src = source.convert("RGB")
            out = revised.convert("RGB")
            result["original_dimensions"] = list(src.size)
            result["output_dimensions"] = list(out.size)
            result["dimensions_match"] = src.size == out.size
            if src.size != out.size:
                result["error"] = "output canvas dimensions differ from the original"
                return result
            difference = chops.difference(src, out)
            bbox = difference.getbbox()
            mask = difference.convert("L").point(lambda value: 255 if value > 3 else 0)
            total = src.width * src.height
            changed = sum(1 for value in mask.getdata() if value)
            result["changed_pixels"] = changed
            result["changed_fraction"] = round(changed / max(1, total), 6)
            if bbox:
                result["difference_bbox"] = list(bbox)
            regions: list[dict[str, Any]] = []
            for item in plan.get("items", []):
                location = item.get("location")
                if isinstance(location, dict):
                    box = location.get("bbox") or location.get("box")
                    if isinstance(box, list) and len(box) >= 4:
                        try:
                            x0, y0, x1, y1 = [int(round(float(v))) for v in box[:4]]
                            regions.append({"id": item.get("id"), "bbox": [x0, y0, x1, y1]})
                        except (TypeError, ValueError):
                            pass
            if regions:
                edit_mask = Image.new("L", src.size, 0)
                painter = draw.Draw(edit_mask)
                for region in regions:
                    painter.rectangle(region["bbox"], fill=255)
                outside_mask = edit_mask.point(lambda value: 255 - value)
                outside = Image.composite(difference, Image.new("RGB", src.size, (0, 0, 0)), outside_mask)
                outside_pixels = sum(1 for value in outside.convert("L").getdata() if value > 3)
                result["outside_edit_pixels"] = outside_pixels
                result["outside_edit_fraction"] = round(outside_pixels / max(1, total), 6)
                result["non_target_unchanged"] = outside_pixels == 0
                result["edit_regions"] = regions
            else:
                result["outside_edit_fraction"] = None
                result["non_target_unchanged"] = None
                result["warning"] = "no usable edit bbox was supplied; whole-frame comparison only"
            if result["changed_fraction"] == 0:
                result["error"] = "output image is pixel-identical to the input"
    except (OSError, ValueError) as exc:
        result["error"] = str(exc)
    return result


def make_labels_check(case_id: str, plan: dict[str, Any]) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for item in plan.get("items", []):
        target = item.get("target")
        expected = item.get("target_text")
        observed = item.get("observed_text")
        if item.get("status") == "verified" and observed:
            status = "verified"
            confidence = item.get("confidence", 0.99)
        else:
            status = "unresolved"
            confidence = 0.0
        items.append({
            "id": item.get("id"),
            "source": item.get("source"),
            "expected": target,
            "expected_text": expected,
            "observed_text": observed,
            "language": item.get("language"),
            "location": item.get("location"),
            "status": status,
            "confidence": confidence,
            "evidence": item.get("evidence") or "visual inspection of output image",
        })
    return {
        "schema_version": CHECK_SCHEMA,
        "case_id": case_id,
        "language": plan.get("language"),
        "item_count": len(items),
        "items": items,
        "summary": {
            "verified": sum(1 for item in items if item["status"] == "verified"),
            "unresolved": sum(1 for item in items if item["status"] == "unresolved"),
        },
    }


def build_result(case_id: str, language: str, contract: Any, plan: dict[str, Any],
                 labels_check: dict[str, Any], output_root: Path, input_identity: list[dict[str, Any]],
                 image_result: dict[str, Any], exceptions: list[dict[str, Any]],
                 limitations: list[str]) -> dict[str, Any]:
    declared = contract_fields(contract)
    figure_name = contract_path(contract, ["figure", "figure_path", "output_figure"]) or plan.get("outputs", {}).get("figure") or "figure.png"
    check_name = contract_path(contract, ["labels_check", "labels_check_path", "label_check"]) or plan.get("outputs", {}).get("labels_check") or "labels_check.json"
    figure_target = output_root / figure_name
    check_target = output_root / check_name
    outputs = []
    for path in (figure_target, check_target):
        if path.is_file():
            outputs.append({"path": rel(path, output_root), "bytes": path.stat().st_size, "sha256": digest(path)})
    unresolved = [item for item in labels_check["items"] if item["status"] != "verified"]
    complete = bool(plan.get("items")) and not unresolved and not exceptions and image_result.get("dimensions_match") is True and not image_result.get("error")
    result: dict[str, Any] = {
        "schema_version": SCHEMA,
        "case_id": case_id,
        "status": "complete" if complete else "partial",
        "language": language,
        "input_identity": input_identity,
        "contract": {"received": contract, "declared_fields": declared, "unresolved_fields": []},
        "labels": labels_check,
        "outputs": outputs,
        "quality_checks": {
            "planned_replacements": len(plan.get("items", [])),
            "verified_replacements": sum(1 for item in labels_check["items"] if item["status"] == "verified"),
            "unresolved_replacements": len(unresolved),
            "image": image_result,
        },
        "exceptions": exceptions,
        "limitations": limitations,
        "workflow": ["discover", "ledger", "local-image-edit", "visual-check", "verify", "contract"],
        "runtime": {"python": sys.version, "generated_at": time.time()},
        "report": "report.md",
    }
    for field in declared:
        lower = normalize_key(field)
        if lower in {"case_id", "id"}:
            result[field] = case_id
        elif lower in {"status", "state"}:
            result[field] = result["status"]
        elif lower in {"figure", "figure_path", "image", "revised_image", "output_figure"}:
            result[field] = figure_name
        elif lower in {"labels_check", "labels_check_path", "label_check"}:
            result[field] = check_name
        elif lower in {"language", "language_mode", "target_language"}:
            result[field] = language
        elif lower in {"limitations", "notes"}:
            result[field] = limitations
        elif lower in {"exceptions", "errors"}:
            result[field] = exceptions
        elif field not in result:
            result[field] = None
            result["contract"]["unresolved_fields"].append(field)
    return result


def write_report(output_root: Path, result: dict[str, Any], labels_check: dict[str, Any]) -> None:
    lines = ["# Label Repair Result", "", f"Case: {result['case_id']}", f"Status: {result['status']}", "", "## Outputs", ""]
    lines.extend(f"- {item['path']}" for item in result["outputs"])
    lines.extend(["", "## Label Checks", ""])
    for item in labels_check["items"]:
        lines.append(f"- {item['id']}: {item['status']} | expected: {item['expected_text']} | observed: {item['observed_text']}")
    lines.extend(["", "## Image Checks", ""])
    for key, value in result["quality_checks"]["image"].items():
        lines.append(f"- {key}: {value}")
    lines.extend(["", "## Exceptions", ""])
    lines.extend(f"- {item}" for item in result["exceptions"]) if result["exceptions"] else lines.append("- None recorded.")
    lines.extend(["", "## Limitations", ""])
    lines.extend(f"- {item}" for item in result["limitations"]) if result["limitations"] else lines.append("- None recorded.")
    (output_root / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def save_partial(output_root: Path, case_id: str, message: str) -> None:
    output_root.mkdir(parents=True, exist_ok=True)
    result = {
        "schema_version": SCHEMA, "case_id": case_id, "status": "partial",
        "language": "unknown", "input_identity": [], "contract": {}, "labels": {"items": [], "summary": {}},
        "outputs": [], "quality_checks": {"image": {"error": message}},
        "exceptions": [{"stage": "verifier", "message": message}], "limitations": ["The verification could not complete."],
        "workflow": ["discover", "error"], "report": "report.md",
    }
    (output_root / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (output_root / "report.md").write_text(f"# Label Repair Result\n\nStatus: partial\n\n- {message}\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify label-repair outputs")
    parser.add_argument("--input", type=Path, default=Path("/input"))
    parser.add_argument("--output", type=Path, default=Path("/app/output"))
    parser.add_argument("--plan", type=Path, default=Path("/app/work/plan/label_plan.json"))
    parser.add_argument("--case-id", default=os.environ.get("CASE_ID"))
    args = parser.parse_args()
    input_root = args.input.resolve()
    output_root = args.output.resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    case = discover_case(input_root)
    contract = discover_contract(case, input_root)
    plan = read_json(args.plan) if args.plan.is_file() else None
    if not isinstance(plan, dict):
        plan = {"case_id": str(args.case_id or case.get("case_id") or "case"), "language": "unknown", "items": [], "outputs": {}}
        plan["limitations"] = ["Label plan was missing; no text ledger could be verified."]
    case_id = str(args.case_id or plan.get("case_id") or case.get("case_id") or "case")
    language = str(plan.get("language") or "unknown")
    figure_name = contract_path(contract, ["figure", "figure_path", "output_figure"]) or plan.get("outputs", {}).get("figure") or "figure.png"
    labels_name = contract_path(contract, ["labels_check", "labels_check_path", "label_check"]) or plan.get("outputs", {}).get("labels_check") or "labels_check.json"
    image = image_path(input_root, case, plan)
    image_out = output_root / figure_name
    check_out = output_root / labels_name
    labels = make_labels_check(case_id, plan)
    (check_out.parent if check_out.parent.exists() else output_root).mkdir(parents=True, exist_ok=True)
    check_out.write_text(json.dumps(labels, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    source_files = [image] if image else []
    for name in ("case.json", "task.md", "font_rules.json", "terms.json", "capability_scope.json"):
        path = input_root / name
        if path.is_file():
            source_files.append(path)
    input_identity = [{"path": rel(path, input_root), "bytes": path.stat().st_size, "sha256": digest(path)} for path in source_files]
    image_result = image_check(image, image_out, plan)
    exceptions: list[dict[str, Any]] = []
    limitations = list(plan.get("limitations") or [])
    if not image:
        exceptions.append({"stage": "input", "message": "Original image is missing"})
    if not image_out.is_file():
        exceptions.append({"stage": "output", "message": f"{figure_name} is missing"})
    if not plan.get("items"):
        limitations.append("No explicit label replacements were found; labels_check is empty.")
    unresolved = [item for item in labels["items"] if item["status"] != "verified"]
    if unresolved:
        limitations.append(f"{len(unresolved)} label(s) remain unresolved or lack visual verification.")
    if image_result.get("error"):
        exceptions.append({"stage": "image", "message": image_result["error"]})
    if case.get("output_contract") and contract is None:
        exceptions.append({"stage": "contract", "message": "output_contract was declared but could not be read"})
    result = build_result(case_id, language, contract, plan, labels, output_root,
                          input_identity, image_result, exceptions, limitations)
    (output_root / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    write_report(output_root, result, labels)
    print(json.dumps({"status": result["status"], "case_id": case_id,
                      "labels": len(labels["items"]), "unresolved": len(unresolved),
                      "image_error": image_result.get("error")}, indent=2))
    return 0 if result["status"] == "complete" else 1


def safe_main() -> int:
    output_root = Path("/app/output")
    case_id = os.environ.get("CASE_ID") or "case"
    for index, token in enumerate(sys.argv):
        if token == "--output" and index + 1 < len(sys.argv):
            output_root = Path(sys.argv[index + 1])
        if token == "--case-id" and index + 1 < len(sys.argv):
            case_id = sys.argv[index + 1]
    try:
        return main()
    except BaseException as exc:  # noqa: BLE001 - always leave a truthful artifact
        save_partial(output_root.resolve(), case_id, f"{type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(safe_main())
