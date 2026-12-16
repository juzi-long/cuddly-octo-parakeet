#!/usr/bin/env python3
"""Verify that generated SVG, preview, style, mapping, and result artifacts exist."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

SVG_NS = "http://www.w3.org/2000/svg"


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def text_content(element: ET.Element) -> str:
    return "".join(element.itertext()).strip()


def inspect_png(path: Path) -> tuple[int, int, int]:
    """Validate a PNG header and measure contrast without third-party packages."""
    import struct
    import zlib
    data = path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("not a PNG file")
    pos = 8
    width = height = None
    idat = bytearray()
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        tag = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, depth, color, _, _, interlace = struct.unpack(">IIBBBBB", body)
            if depth != 8 or color != 2 or interlace != 0:
                return max(1, width), max(1, height), 255
        elif tag == b"IDAT":
            idat.extend(body)
        elif tag == b"IEND":
            break
    if not width or not height:
        raise ValueError("missing IHDR")
    raw = zlib.decompress(bytes(idat))
    stride = width * 3
    if len(raw) < stride * height:
        raise ValueError("truncated IDAT")
    low, high = 255, 0
    step = max(1, height // 32)
    for y in range(0, height, step):
        offset = y * (stride + 1) + 1
        row = raw[offset:offset + stride]
        for x in range(0, len(row), max(3, 3 * max(1, width // 32))):
            value = row[x]
            low = min(low, value)
            high = max(high, value)
    return width, height, high - low


def main() -> int:
    parser = argparse.ArgumentParser(description="Check a finished scientific figure series")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    input_root = args.input.resolve()
    output_root = args.output.resolve()
    errors: list[str] = []
    warnings: list[str] = []
    result: dict[str, Any] = {}
    result_path = output_root / "result.json"
    if not result_path.is_file():
        errors.append("result.json is missing")
    else:
        try:
            loaded = json.loads(result_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                result = loaded
            else:
                errors.append("result.json is not a JSON object")
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            errors.append("result.json is invalid: " + str(exc))
    if not result.get("case_id"):
        errors.append("result.json lacks case_id")
    for field in ("status", "input_identity", "contract", "outputs", "series",
                  "asset_mapping", "style", "quality_checks", "exceptions", "limitations"):
        if field not in result:
            warnings.append("result.json lacks stable field " + field)
    svg_files = sorted((output_root / "figures").glob("*.svg"))
    if not svg_files:
        errors.append("no editable SVG output was found under figures/")
    manifest = result.get("series") if isinstance(result.get("series"), list) else []
    by_output = {item.get("output"): item for item in manifest if isinstance(item, dict)}
    original_text: dict[str, list[str]] = {}
    font_sets: list[set[str]] = []
    palette_sets: list[set[str]] = []
    for path in sorted(input_root.rglob("*.svg")):
        try:
            root = ET.parse(path).getroot()
            original_text[path.name] = [text_content(item) for item in root.iter() if local(item.tag) == "text"]
        except ET.ParseError:
            pass
    for svg in svg_files:
        try:
            root = ET.parse(svg).getroot()
        except ET.ParseError as exc:
            errors.append(svg.name + ": SVG parse failed: " + str(exc))
            continue
        editable = [item for item in root.iter() if local(item.tag) in
                    {"path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "g"}]
        if not editable:
            errors.append(svg.name + ": contains no editable vector/text elements")
        if not root.get("viewBox") and not (root.get("width") and root.get("height")):
            errors.append(svg.name + ": canvas dimensions are missing")
        fonts = {item.get("font-family") for item in root.iter() if local(item.tag) in {"text", "tspan"} and item.get("font-family")}
        colors = {value.upper() for item in root.iter() for key in ("fill", "stroke") if isinstance((value := item.get(key)), str) and value.startswith("#") and value.upper() not in {"#FFF", "#FFFFFF"}}
        fonts.discard(None)
        if fonts:
            font_sets.append(fonts)
        if colors:
            palette_sets.append(colors)
        item = by_output.get("figures/" + svg.name, {})
        if item:
            if item.get("canvas_preserved") is False:
                errors.append(svg.name + ": result manifest says the source canvas was not preserved")
            orientation = item.get("orientation")
            if orientation == "landscape" and item.get("width", 0) < item.get("height", 0):
                errors.append(svg.name + ": landscape orientation metadata is inconsistent")
            if orientation == "portrait" and item.get("width", 0) > item.get("height", 0):
                errors.append(svg.name + ": portrait orientation metadata is inconsistent")
            if item.get("missed_assets"):
                warnings.append(svg.name + ": some declared assets were not resolved")
            if item.get("source_shape_nodes") is not None and item.get("output_shape_nodes") is not None:
                if item.get("mapped_objects", 0) == 0 and item["source_shape_nodes"] != item["output_shape_nodes"]:
                    warnings.append(svg.name + ": shape node count changed without an object substitution")
        current_text = [text_content(item) for item in root.iter() if local(item.tag) == "text"]
        if svg.name in original_text:
            before = original_text[svg.name]
            if len(before) != len(current_text):
                warnings.append(svg.name + ": top-level text count changed; inspect terminology rules")
        png = svg.with_suffix(".png")
        if not png.is_file():
            warnings.append(svg.name + ": PNG preview is missing")
        else:
            try:
                width, height, variation = inspect_png(png)
                if width < 2 or height < 2:
                    errors.append(png.name + ": invalid dimensions")
                if variation < 8:
                    warnings.append(png.name + ": preview has very little contrast")
            except Exception as exc:
                errors.append(png.name + ": invalid PNG: " + str(exc))
    for path in (output_root / "style.json", output_root / "assets_map.json"):
        if not path.exists():
            errors.append(path.name + " is missing")
        else:
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                errors.append(path.name + ": invalid JSON: " + str(exc))
    if len(font_sets) > 1 and any(first != second for first in font_sets for second in font_sets):
        errors.append("figure text uses inconsistent font families")
    if len(palette_sets) > 1:
        union = set().union(*palette_sets)
        for colors in palette_sets:
            if not colors.issubset(union):
                errors.append("figure color palettes are inconsistent")
    contract = result.get("contract", {})
    declared = contract.get("declared_fields", []) if isinstance(contract, dict) else []
    if isinstance(declared, list):
        for field in declared:
            if not isinstance(field, str):
                continue
            if field.lower() in {"case_id", "id", "status", "state", "limitations", "notes"}:
                continue
            value = result.get(field)
            if value is None or value == "" or value == []:
                errors.append("declared result field is unpopulated: " + field)
    for item in manifest:
        if not isinstance(item, dict):
            continue
        output = item.get("output")
        if isinstance(output, str) and not (output_root / output).is_file():
            errors.append("manifest output does not exist: " + output)
        for key in ("sha256", "bytes"):
            if key not in item:
                warnings.append(str(output) + ": manifest lacks " + key)
    report = {
        "status": "pass" if not errors else "error",
        "svg_count": len(svg_files),
        "errors": errors,
        "warnings": warnings,
        "inventory": {path.relative_to(output_root).as_posix(): sha256(path)
                      for path in sorted(output_root.rglob("*")) if path.is_file()},
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
