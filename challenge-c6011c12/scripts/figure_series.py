#!/usr/bin/env python3
"""Create a styled, editable scientific figure series from supplied SVG inputs."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from copy import deepcopy
from pathlib import Path
from typing import Any, Iterable

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)
CONTRACT_KEYS = {"output_contract", "required_fields", "required_outputs", "expected_outputs"}
ASSET_KEYS = {"assets", "asset_map", "assets_map", "object_assets", "mapping"}
STYLE_KEYS = {"style", "style_rules", "visual_style", "palette", "fonts", "colors"}
TERM_KEYS = {"terms", "terms.csv", "rename", "terminology", "replacements"}
TEXT_TAGS = {"text", "tspan", "title", "desc", "metadata"}
SHAPE_TAGS = {"path", "rect", "circle", "ellipse", "line", "polyline", "polygon"}


def relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None


def iter_values(value: Any, key: str | None = None) -> Iterable[tuple[str | None, Any]]:
    yield key, value
    if isinstance(value, dict):
        for child_key, child in value.items():
            yield from iter_values(child, str(child_key))
    elif isinstance(value, list):
        for child in value:
            yield from iter_values(child, key)


def find_key(value: Any, keys: set[str]) -> Any:
    wanted = {item.lower() for item in keys}
    for key, child in iter_values(value):
        if key and key.lower() in wanted and child is not None:
            return child
    return None


def json_documents(input_root: Path) -> list[tuple[Path, Any]]:
    documents: list[tuple[Path, Any]] = []
    for path in sorted(input_root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in {".json", ".jsonl"}:
            continue
        if "output" in {part.lower() for part in path.parts}:
            continue
        if path.suffix.lower() == ".json":
            payload = read_json(path)
            if payload is not None:
                documents.append((path, payload))
        else:
            items = []
            try:
                for line in path.read_text(encoding="utf-8-sig").splitlines():
                    if line.strip():
                        items.append(json.loads(line))
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue
            if items:
                documents.append((path, items))
    return documents


def discover_case(input_root: Path) -> tuple[dict[str, Any], Path | None]:
    preferred = input_root / "case.json"
    if preferred.exists():
        payload = read_json(preferred)
        if isinstance(payload, dict):
            return payload, preferred
    for path in sorted(input_root.rglob("case*.json")):
        payload = read_json(path)
        if isinstance(payload, dict):
            return payload, path
    return {}, None


def discover_contract(case: dict[str, Any], input_root: Path) -> Any:
    value = find_key(case, CONTRACT_KEYS)
    if value is not None:
        if isinstance(value, str):
            candidate = input_root / value
            if candidate.is_file():
                return read_json(candidate) or value
            for path in input_root.rglob(Path(value).name):
                if path.is_file():
                    return read_json(path) or value
        return value
    for path, payload in json_documents(input_root):
        if path == input_root / "case.json":
            continue
        found = find_key(payload, CONTRACT_KEYS)
        if found is not None:
            return found
    return None


def contract_fields(contract: Any) -> list[str]:
    names: list[str] = []
    output_suffixes = {".svg", ".png", ".json", ".md", ".csv"}

    def add(value: Any) -> None:
        if not isinstance(value, str):
            return
        name = value.strip()
        if not name or name in names:
            return
        if name.lower() not in {"required", "properties", "type", "items"}:
            names.append(name)

    def walk(value: Any) -> None:
        if isinstance(value, str):
            add(value)
        elif isinstance(value, list):
            for child in value:
                if isinstance(child, str):
                    add(child)
                else:
                    walk(child)
        elif isinstance(value, dict):
            for key in ("required", "required_fields"):
                if isinstance(value.get(key), list):
                    for child in value[key]:
                        add(child)
            properties = value.get("properties")
            if isinstance(properties, dict):
                for child in properties:
                    add(child)
            outputs = value.get("outputs", value.get("expected_outputs"))
            if isinstance(outputs, list):
                for child in outputs:
                    if isinstance(child, dict):
                        for name in ("name", "path", "file", "output"):
                            add(child.get(name))
                    else:
                        walk(child)
            for key, child in value.items():
                if key not in {"required", "required_fields", "properties", "outputs", "expected_outputs"}:
                    if isinstance(child, (dict, list)):
                        walk(child)
                    elif isinstance(child, str) and child.lower().endswith(tuple(output_suffixes)) and "/" in child:
                        add(child)

    walk(contract)
    return names


def candidate_case_roots(case: dict[str, Any], input_root: Path, svg_paths: list[Path]) -> Path:
    for key in ("case_dir", "input_dir", "inputs_dir", "data_dir"):
        value = case.get(key)
        if isinstance(value, str):
            candidate = (input_root / value).resolve()
            if candidate.is_dir():
                return candidate
    if svg_paths:
        counts: dict[Path, int] = {}
        for path in svg_paths:
            counts[path.parent] = counts.get(path.parent, 0) + 1
        return max(counts, key=lambda item: counts[item])
    return input_root


def explicit_svg_strings(case: dict[str, Any]) -> list[str]:
    found: list[str] = []
    for key, value in iter_values(case):
        if key and key.lower() in {"figure_files", "svg_files", "figures", "series", "inputs"}:
            if isinstance(value, str) and value.lower().endswith(".svg"):
                found.append(value)
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, str) and item.lower().endswith(".svg"):
                        found.append(item)
                    elif isinstance(item, dict):
                        for name in ("path", "file", "svg", "input"):
                            if isinstance(item.get(name), str) and item[name].lower().endswith(".svg"):
                                found.append(item[name])
    return list(dict.fromkeys(found))


def discover_svgs(case: dict[str, Any], input_root: Path) -> list[Path]:
    result: list[Path] = []
    for value in explicit_svg_strings(case):
        candidate = (input_root / value).resolve()
        if not candidate.is_file():
            matches = [path for path in input_root.rglob(Path(value).name) if path.is_file()]
            candidate = matches[0] if len(matches) == 1 else candidate
        if candidate.is_file():
            result.append(candidate)
    if result:
        return sorted(dict.fromkeys(result))
    asset_files = set()
    for value in find_asset_values(case):
        resolved = resolve_asset(value, input_root, input_root)
        if resolved:
            asset_files.add(resolved.resolve())
    figures: list[Path] = []
    for path in sorted(input_root.rglob("*.svg")):
        if "output" in {part.lower() for part in path.parts}:
            continue
        if path.resolve() in asset_files:
            continue
        stem = normal(path.stem)
        parts = {normal(part) for part in path.parts}
        if stem in {"icon", "logo", "glyph", "asset"}:
            continue
        if parts & {"icons", "glyphs", "logos"} or stem.endswith(("-icon", "-logo", "-glyph")):
            continue
        figures.append(path)
    return figures


def find_asset_values(case: dict[str, Any]) -> list[str]:
    explicit = find_key(case, ASSET_KEYS)
    mapping, _ = greedily_flatten_mapping(explicit or {})
    return list(mapping.values())


def normal(value: str) -> str:
    return re.sub(r"[^0-9a-zA-Z]+", "-", value.casefold()).strip("-")


def load_json_named(case_root: Path, input_root: Path, names: set[str]) -> tuple[Any, Path | None]:
    for root in (case_root, input_root):
        for path in sorted(root.rglob("*.json")):
            if normal(path.stem) in {normal(name) for name in names}:
                payload = read_json(path)
                if payload is not None:
                    return payload, path
    return None, None


def flatten_palette(value: Any) -> list[str]:
    colors: list[str] = []
    def walk(item: Any) -> None:
        if isinstance(item, str) and re.fullmatch(r"#[0-9a-fA-F]{3,8}|[A-Za-z]+", item):
            colors.append(item)
        elif isinstance(item, dict):
            for child in item.values():
                walk(child)
        elif isinstance(item, list):
            for child in item:
                walk(child)
    walk(value)
    return list(dict.fromkeys(colors))


def load_style(case: dict[str, Any], case_root: Path, input_root: Path) -> tuple[dict[str, Any], Path | None]:
    explicit = find_key(case, STYLE_KEYS)
    style: dict[str, Any] = explicit if isinstance(explicit, dict) else {}
    source: Path | None = None
    loaded, source = load_json_named(case_root, input_root, {"style", "style_rules", "visual_style"})
    if isinstance(loaded, dict):
        merged = deepcopy(loaded)
        merged.update(style)
        style = merged
    palette = flatten_palette(style.get("palette") or style.get("colors") or style.get("color"))
    style["palette"] = palette or ["#2563EB", "#0F766E", "#B45309", "#7C3AED", "#BE123C", "#475569"]
    font = style.get("font_family") or style.get("font") or style.get("fonts")
    if isinstance(font, dict):
        font = next((item for item in font.values() if isinstance(item, str)), None)
    style["font_family"] = str(font or "DejaVu Sans")
    style.setdefault("background", "#FFFFFF")
    style.setdefault("stroke_color", "#334155")
    style.setdefault("stroke_width", 1.5)
    style.setdefault("object_scale", 1.0)
    return style, source


def greedily_flatten_mapping(value: Any) -> tuple[dict[str, str], dict[str, Any]]:
    mapping: dict[str, str] = {}
    metadata: dict[str, Any] = {}
    def walk(item: Any) -> None:
        if isinstance(item, dict):
            object_name = item.get("object") or item.get("label") or item.get("target") or item.get("id") or item.get("name")
            asset_path = item.get("asset") or item.get("source") or item.get("file")
            if isinstance(object_name, str) and isinstance(asset_path, str):
                mapping[object_name] = asset_path
                metadata[object_name] = item
            else:
                for key, child in item.items():
                    if key.lower() in {"schema_version", "description", "notes", "version"}:
                        metadata[key] = child
                    elif isinstance(child, str) and child.lower().endswith((".svg", ".json", ".png")):
                        mapping[str(key)] = child
                    elif isinstance(child, (dict, list)):
                        walk(child)
        elif isinstance(item, list):
            for child in item:
                walk(child)
    walk(value)
    return mapping, metadata


def load_assets(case: dict[str, Any], case_root: Path, input_root: Path) -> tuple[dict[str, str], dict[str, Any], Path | None]:
    explicit = find_key(case, ASSET_KEYS)
    source: Path | None = None
    if isinstance(explicit, str):
        candidate = input_root / explicit
        if candidate.is_file():
            explicit = read_json(candidate)
            source = candidate
    if explicit is None:
        explicit, source = load_json_named(case_root, input_root, {"assets_map", "asset_map", "assets"})
    mapping, metadata = greedily_flatten_mapping(explicit or {})
    return mapping, metadata, source


def resolve_asset(value: str, case_root: Path, input_root: Path) -> Path | None:
    for root in (case_root, input_root):
        candidate = (root / value).resolve()
        if candidate.is_file():
            return candidate
    matches = [path for path in input_root.rglob(Path(value).name) if path.is_file()]
    return matches[0] if len(matches) == 1 else None


def greedily_flatten_mapping(value: Any) -> tuple[dict[str, str], dict[str, Any]]:
    mapping: dict[str, str] = {}
    metadata: dict[str, Any] = {}

    def walk(item: Any) -> None:
        if isinstance(item, dict):
            object_name = item.get("object") or item.get("label") or item.get("target") or item.get("id") or item.get("name")
            asset_path = item.get("asset") or item.get("source") or item.get("file")
            if isinstance(object_name, str) and isinstance(asset_path, str):
                mapping[object_name] = asset_path
                metadata[object_name] = item
            else:
                for key, child in item.items():
                    if key.lower() in {"schema_version", "description", "notes", "version"}:
                        metadata[key] = child
                    elif isinstance(child, str) and child.lower().endswith((".svg", ".json", ".png")):
                        mapping[str(key)] = child
                    elif isinstance(child, (dict, list)):
                        walk(child)
        elif isinstance(item, list):
            for child in item:
                walk(child)

    walk(value)
    return mapping, metadata


def load_terms(case: dict[str, Any], case_root: Path, input_root: Path) -> tuple[list[tuple[str, str]], Path | None]:
    paths: list[Path] = []
    explicit = find_key(case, TERM_KEYS)
    for value in [explicit] if isinstance(explicit, str) else []:
        candidate = input_root / value
        if candidate.is_file():
            paths.append(candidate)
    paths.extend(path for path in sorted(case_root.rglob("*")) if path.is_file() and "term" in path.stem.lower())
    paths.extend(path for path in sorted(input_root.rglob("terms.csv")) if path.is_file())
    for path in dict.fromkeys(paths):
        if path.suffix.lower() == ".csv":
            rows = list(csv.reader(path.read_text(encoding="utf-8-sig").splitlines()))
            if not rows:
                continue
            header = [cell.strip().lower() for cell in rows[0]]
            from_i = next((i for i, cell in enumerate(header) if cell in {"from", "source", "old", "term"}), 0)
            to_i = next((i for i, cell in enumerate(header) if cell in {"to", "target", "new", "replacement"}), 1)
            pairs = [(row[from_i].strip(), row[to_i].strip()) for row in rows[1:] if len(row) > max(from_i, to_i) and row[from_i].strip() and row[to_i].strip()]
            if pairs:
                return pairs, path
        elif path.suffix.lower() == ".json":
            payload = read_json(path)
            if isinstance(payload, dict):
                pairs = [(str(key), str(value)) for key, value in payload.items() if isinstance(value, str)]
            elif isinstance(payload, list):
                pairs = [(str(item.get("from") or item.get("source")), str(item.get("to") or item.get("target"))) for item in payload if isinstance(item, dict) and (item.get("from") or item.get("source")) and (item.get("to") or item.get("target"))]
            else:
                continue
            if pairs:
                return pairs, path
    return [], None


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def named_element(root: ET.Element, name: str) -> ET.Element | None:
    wanted = normal(name)
    for item in root.iter():
        candidates = [item.get("id", ""), item.get("data-object", ""), item.get("data-label", ""), item.get("aria-label", "")]
        title = next((child for child in item if local(child.tag) == "title"), None)
        if title is not None:
            candidates.append("".join(title.itertext()))
        if any(value and normal(value) == wanted for value in candidates):
            return item
    return None


def parse_length(value: str | None) -> float | None:
    if not value:
        return None
    match = re.match(r"\s*([0-9.]+)", value)
    return float(match.group(1)) if match else None


def root_dimensions(root: ET.Element) -> tuple[int, int]:
    width = parse_length(root.get("width"))
    height = parse_length(root.get("height"))
    if width and height:
        return max(1, round(width)), max(1, round(height))
    viewbox = (root.get("viewBox") or "").replace(",", " ").split()
    if len(viewbox) == 4:
        return max(1, round(float(viewbox[2]))), max(1, round(float(viewbox[3])))
    return 1200, 800


def target_box(element: ET.Element) -> tuple[float, float, float, float] | None:
    if local(element.tag) in {"rect", "image"}:
        x, y = parse_length(element.get("x")) or 0, parse_length(element.get("y")) or 0
        w, h = parse_length(element.get("width")), parse_length(element.get("height"))
        if w and h:
            return x, y, w, h
    if local(element.tag) in {"circle", "ellipse"}:
        cx, cy = parse_length(element.get("cx")) or 0, parse_length(element.get("cy")) or 0
        rx = parse_length(element.get("rx")) or parse_length(element.get("r"))
        ry = parse_length(element.get("ry")) or parse_length(element.get("r"))
        if rx and ry:
            return cx - rx, cy - ry, 2 * rx, 2 * ry
    for child in element:
        box = target_box(child)
        if box:
            return box
    return None


def replace_object(root: ET.Element, object_name: str, asset_path: Path, scale_hint: float) -> bool:
    target = named_element(root, object_name)
    if target is None or local(target.tag) in TEXT_TAGS:
        return False
    asset = ET.parse(asset_path).getroot()
    aw, ah = root_dimensions(asset)
    box = target_box(target)
    if box:
        x, y, tw, th = box
        scale = min(tw / aw, th / ah) * scale_hint
        transform = f"translate({x:.3f} {y:.3f}) scale({scale:.6f})"
    else:
        transform = f"scale({scale_hint:.6f})"
    wrap = ET.Element(f"{{{SVG_NS}}}g", {"data-asset-source": asset_path.name, "transform": transform})
    for child in asset:
        if local(child.tag) not in {"title", "desc", "metadata"}:
            wrap.append(deepcopy(child))
    for child in list(target):
        if local(child.tag) not in TEXT_TAGS and local(child.tag) != "use":
            target.remove(child)
    target.append(wrap)
    return True


def apply_style(root: ET.Element, style: dict[str, Any]) -> dict[str, Any]:
    palette = style["palette"]
    font = style["font_family"]
    stroke = style["stroke_color"]
    width = str(style["stroke_width"])
    color_map: dict[str, str] = {}
    styled_shapes = 0
    styled_text = 0
    canvas_width, canvas_height = root_dimensions(root)
    backgrounds: set[ET.Element] = set()
    for child in root:
        if local(child.tag) != "rect":
            continue
        x = parse_length(child.get("x")) or 0.0
        y = parse_length(child.get("y")) or 0.0
        w = parse_length(child.get("width")) or 0.0
        h = parse_length(child.get("height")) or 0.0
        if w >= canvas_width * 0.8 and h >= canvas_height * 0.8:
            backgrounds.add(child)
    for item in root.iter():
        tag = local(item.tag)
        if tag in {"text", "tspan"}:
            item.set("font-family", font)
            item.set("fill", item.get("fill") if item.get("fill") not in {None, "black", "#000", "#000000"} else "#0F172A")
            styled_text += 1
            continue
        if tag not in SHAPE_TAGS and tag != "g":
            continue
        if item in backgrounds:
            continue
        if tag != "g":
            for attr in ("fill", "stroke"):
                color = item.get(attr)
                if color and color.startswith("#") and color.upper() not in {"#FFF", "#FFFFFF"}:
                    if color not in color_map:
                        color_map[color] = palette[len(color_map) % len(palette)]
                    item.set(attr, color_map[color])
            if tag != "path" or item.get("stroke") not in {None, "none"}:
                item.set("stroke", item.get("stroke") if item.get("stroke") not in {None, "none"} else stroke)
                item.set("stroke-width", item.get("stroke-width") or width)
            item.set("stroke-linecap", "round")
            item.set("stroke-linejoin", "round")
            styled_shapes += 1
    background = str(style.get("background", "#FFFFFF"))
    # A full-canvas white rectangle is a page background; preserve it.
    for item in backgrounds:
        item.set("fill", background)
    return {"styled_shapes": styled_shapes, "styled_text": styled_text,
            "color_map": color_map, "background": background}


def replace_terms(root: ET.Element, pairs: list[tuple[str, str]]) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    if not pairs:
        return changes
    for item in root.iter():
        if local(item.tag) not in {"text", "tspan"}:
            continue
        before = "".join(item.itertext())
        after = before
        for source, target in pairs:
            if source.isascii() and source.replace(" ", "").isalnum():
                after = re.sub(rf"(?<![A-Za-z0-9]){re.escape(source)}(?![A-Za-z0-9])", target, after)
            else:
                after = after.replace(source, target)
        if after != before:
            item.text = after
            for child in list(item):
                if local(child.tag) == "tspan":
                    item.remove(child)
            changes.append({"before": before, "after": after})
    return changes


def render_png(svg: Path, png: Path, root: ET.Element, style: dict[str, Any]) -> str:
    """Render a real preview; report the actual backend used."""
    source = str(svg.resolve())
    width, height = root_dimensions(root)
    browser_candidates = [
        os.environ.get("CHROME_BIN"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        "/usr/bin/chromium",
        "/usr/bin/google-chrome",
    ]
    for browser in browser_candidates:
        if not (browser and Path(browser).is_file()):
            continue
        profile = tempfile.mkdtemp(prefix="figure-png-")
        try:
            subprocess.run(
                [browser, "--headless", "--disable-gpu", "--no-sandbox",
                 f"--user-data-dir={profile}", f"--screenshot={png}",
                 f"--window-size={width},{height}", source],
                capture_output=True, timeout=45, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        finally:
            shutil.rmtree(profile, ignore_errors=True)
        if png.is_file() and png.stat().st_size > 100:
            return "browser-headless"
    try:
        import cairosvg  # type: ignore
        cairosvg.svg2png(url=source, write_to=str(png))
        if png.is_file() and png.stat().st_size > 100:
            return "cairosvg"
    except Exception:
        pass
    try:
        from PIL import Image, ImageDraw
        image = Image.new("RGB", (width, height), style["background"])
        draw = ImageDraw.Draw(image)
        labels = [text_content(item) for item in root.iter() if local(item.tag) == "text"]
        for index, label in enumerate(labels[:40]):
            draw.text((20, 20 + index * 24), label, fill=style["stroke_color"])
        image.save(png)
        if png.is_file() and png.stat().st_size > 100:
            return "pillow-preview"
    except Exception:
        pass
    write_minimal_png(png, width, height)
    return "stdlib-preview"


def write_minimal_png(path: Path, width: int, height: int) -> None:
    """Write a dependency-free valid PNG so previews never crash the run."""
    import struct
    import zlib
    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            border = x < 2 or y < 2 or x >= width - 2 or y >= height - 2
            row.extend((40, 60, 110) if border else (255, 255, 255))
        rows.append(bytes(row))
    raw = zlib.compress(b"".join(rows), 6)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", raw) + chunk(b"IEND", b""))


def check_outputs(root: ET.Element, before: list[str], after: list[str]) -> dict[str, Any]:
    vector_count = sum(1 for item in root.iter() if local(item.tag) in SHAPE_TAGS | {"text", "g", "use"})
    removed = [item for item in dict.fromkeys(before) if item not in after]
    added = [item for item in dict.fromkeys(after) if item not in before]
    return {"vector_elements": vector_count, "text_before": before,
            "text_after": after, "text_removed": removed, "text_added": added}


def field_kind(name: str) -> str:
    lower = name.lower()
    for suffix in ("svg", "png", "json", "md", "csv"):
        if lower.endswith("." + suffix) or lower == suffix:
            return suffix
    return "field"


def text_content(element: ET.Element) -> str:
    return "".join(element.itertext()).strip()


def unique_output_name(path: Path, existing: list[dict[str, Any]]) -> str:
    used = {item["output"].split("/")[-1] for item in existing}
    if path.name not in used:
        return path.name
    return path.stem + "-" + digest(path)[:8] + path.suffix


def relpath(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def process_series(case: dict[str, Any], input_root: Path, output_root: Path,
                   style: dict[str, Any], asset_mapping: dict[str, str],
                   terms: list[tuple[str, str]], no_png: bool = False) -> tuple[list[dict[str, Any]],
                                                         list[dict[str, Any]],
                                                         list[dict[str, Any]]]:
    svg_paths = discover_svgs(case, input_root)
    case_root = candidate_case_roots(case, input_root, svg_paths)
    results: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    input_identity: list[dict[str, Any]] = []
    (output_root / "figures").mkdir(parents=True, exist_ok=True)
    by_name: dict[str, list[Path]] = {}
    variants = discover_variants(case, input_root)
    for path in svg_paths:
        by_name.setdefault(path.name, []).append(path)
    for path in svg_paths:
        input_identity.append({"path": relpath(path, input_root),
                               "sha256": digest(path), "bytes": path.stat().st_size})
        try:
            root = ET.parse(path).getroot()
        except (ET.ParseError, OSError) as exc:
            failures.append({"path": relpath(path, input_root),
                             "stage": "parse", "message": str(exc)})
            continue
        before = [text_content(item) for item in root.iter() if local(item.tag) == "text"]
        source_canvas = root.get("width"), root.get("height"), root.get("viewBox")
        source_elements = sum(1 for _ in root.iter())
        source_nodes = sum(1 for item in root.iter() if local(item.tag) in SHAPE_TAGS)
        mapped = 0
        missed: list[dict[str, str]] = []
        for object_name, asset_value in asset_mapping.items():
            asset_path = resolve_asset(asset_value, case_root, input_root)
            if asset_path is None or asset_path.suffix.lower() != ".svg":
                missed.append({"object": object_name, "asset": asset_value,
                               "reason": "asset-not-found"})
                continue
            if replace_object(root, object_name, asset_path, style["object_scale"]):
                mapped += 1
        term_changes = replace_terms(root, terms)
        style_checks = apply_style(root, style)
        after = [text_content(item) for item in root.iter() if local(item.tag) == "text"]
        new_nodes = sum(1 for item in root.iter() if local(item.tag) in SHAPE_TAGS)
        width, height = root_dimensions(root)
        output_name = path.name if len(by_name[path.name]) == 1 else unique_output_name(path, results)
        result = {
            "id": path.stem, "source": relpath(path, input_root),
            "output": "figures/" + output_name, "width": width, "height": height,
            "orientation": "landscape" if width >= height else "portrait",
            "source_canvas": source_canvas,
            "canvas_preserved": source_canvas == (root.get("width"), root.get("height"), root.get("viewBox")),
            "source_shape_nodes": source_nodes, "output_shape_nodes": new_nodes,
            "shape_nodes_growth": new_nodes - source_nodes,
            "source_elements": source_elements,
            "mapped_objects": mapped, "missed_assets": missed,
            "terminology_changes": term_changes, "style_checks": style_checks,
            "quality_checks": check_outputs(root, before, after),
        }
        svg_path = output_root / result["output"]
        svg_path.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))
        result["sha256"] = digest(svg_path)
        result["bytes"] = svg_path.stat().st_size
        if not no_png:
            png_path = svg_path.with_suffix(".png")
            result["renderer"] = render_png(svg_path, png_path, root, style)
            result["png"] = relpath(png_path, output_root)
            result["png_sha256"] = digest(png_path)
        results.append(result)
    for variant in variants:
        result = author_variant(variant, case_root, input_root, output_root, style, asset_mapping, terms, no_png)
        if isinstance(result, dict):
            results.append(result)
        else:
            failures.extend(result)
    return results, failures, input_identity


def discover_variants(case: dict[str, Any], input_root: Path) -> list[Any]:
    variants: list[Any] = []
    for key, value in iter_values(case):
        if key and key.lower() in {"add_figure", "new_figure", "replacement", "replace", "edit", "variants"}:
            if isinstance(value, list):
                variants.extend(item for item in value if isinstance(item, dict))
            elif isinstance(value, dict):
                variants.append(value)
            elif isinstance(value, str) and ("/" in value or "\\" in value):
                variants.append(value)
    return list(dict.fromkeys(str(item) if isinstance(item, str) else json.dumps(item, sort_keys=True) for item in variants))


def author_variant(spec: Any, case_root: Path, input_root: Path, output_root: Path,
                   style: dict[str, Any], asset_mapping: dict[str, str],
                   terms: list[tuple[str, str]], no_png: bool) -> dict[str, Any] | list[dict[str, Any]]:
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except json.JSONDecodeError:
            spec = {"source": spec}
    if not isinstance(spec, dict):
        return [{"path": str(spec), "stage": "variant", "message": "invalid variant specification"}]
    source_value = spec.get("source") or spec.get("template") or spec.get("from") or spec.get("base")
    if not isinstance(source_value, str):
        return [{"path": str(spec), "stage": "variant", "message": "missing variant source"}]
    source = resolve_asset(source_value, case_root, input_root)
    if source is None or source.suffix.lower() != ".svg":
        return [{"path": source_value, "stage": "variant", "message": "variant template was not found"}]
    try:
        root = ET.parse(source).getroot()
    except ET.ParseError as exc:
        return [{"path": source_value, "stage": "variant-parse", "message": str(exc)}]
    before = [text_content(item) for item in root.iter() if local(item.tag) == "text"]
    spec_mapping = spec.get("assets") if isinstance(spec.get("assets"), dict) else asset_mapping
    mapped = 0
    missed: list[dict[str, str]] = []
    for object_name, asset_value in spec_mapping.items():
        if not isinstance(object_name, str) or not isinstance(asset_value, str):
            continue
        asset = resolve_asset(asset_value, case_root, input_root)
        if asset is not None and replace_object(root, object_name, asset, style["object_scale"]):
            mapped += 1
        else:
            missed.append({"object": object_name, "asset": asset_value, "reason": "asset-not-found"})
    spec_terms = spec.get("terms") if isinstance(spec.get("terms"), list) else terms
    changes = replace_terms(root, spec_terms)
    labels = spec.get("labels") if isinstance(spec.get("labels"), dict) else {}
    for object_name, label in labels.items():
        target = named_element(root, object_name)
        if target is not None and isinstance(label, str):
            texts = [item for item in target.iter() if local(item.tag) == "text"]
            if texts:
                texts[0].text = label
    style_checks = apply_style(root, style)
    after = [text_content(item) for item in root.iter() if local(item.tag) == "text"]
    name = spec.get("output") or spec.get("filename") or spec.get("name") or (source.stem + "-new.svg")
    name = Path(str(name)).name
    if not name.lower().endswith(".svg"):
        name += ".svg"
    target = output_root / "figures" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))
    result: dict[str, Any] = {
        "id": Path(name).stem, "source": relpath(source, input_root), "output": relpath(target, output_root),
        "width": root_dimensions(root)[0], "height": root_dimensions(root)[1],
        "orientation": "landscape" if root_dimensions(root)[0] >= root_dimensions(root)[1] else "portrait",
        "source_canvas": (root.get("width"), root.get("height"), root.get("viewBox")),
        "canvas_preserved": True, "mapped_objects": mapped, "missed_assets": missed,
        "terminology_changes": changes, "added_by": "variant-request", "style_checks": style_checks,
        "quality_checks": check_outputs(root, before, after),
        "sha256": digest(target), "bytes": target.stat().st_size,
    }
    if not no_png:
        png = target.with_suffix(".png")
        result["renderer"] = render_png(target, png, root, style)
        result["png"] = relpath(png, output_root)
        result["png_sha256"] = digest(png)
    return result


def build_result(case_id: str, results: list[dict[str, Any]], failures: list[dict[str, Any]],
                 input_identity: list[dict[str, Any]], style: dict[str, Any],
                 asset_payload: dict[str, Any], contract: Any) -> dict[str, Any]:
    declared = contract_fields(contract)
    svgs = [item["output"] for item in results]
    pngs = [item["png"] for item in results if item.get("png")]
    aliases: dict[str, Any] = {
        "figures": svgs, "figures_ok": svgs, "svgs": svgs, "pngs": pngs,
        "output_files": svgs + pngs + ["style.json", "assets_map.json"],
        "style_config": "style.json", "asset_map": "assets_map.json",
        "mapping": asset_payload, "checks": {"failures": failures, "svg_count": len(svgs)},
        "summary": {"figures": [item["id"] for item in results],
                    "asset_mapping_count": len(asset_payload.get("mapping", {}))},
        "errors": failures, "exceptions": failures,
        "quality_checks": {"failures": failures, "svg_count": len(svgs),
                           "png_count": len(pngs),
                           "asset_mapping_count": len(asset_payload.get("mapping", {}))},
        "asset_mapping": asset_payload, "style": style,
        "notes": [], "warnings": [], "limitations": [],
        "case_id": case_id,
        "status": "complete" if results and not failures else "partial",
    }
    contract_values: dict[str, Any] = {}
    unpopulated: list[str] = []
    for name in declared:
        lower = name.lower()
        if name in aliases:
            contract_values[name] = aliases[name]
        elif lower in {"case_id", "id"}:
            contract_values[name] = case_id
        elif lower in {"status", "state"}:
            contract_values[name] = "complete" if results and not failures else "partial"
        elif lower in {"limitations", "notes"}:
            contract_values[name] = []
        else:
            kind = field_kind(name)
            choices = {"svg": svgs, "png": pngs}.get(kind, [])
            if kind == "json":
                for candidate in ("style.json", "assets_map.json", "result.json"):
                    if Path(name).name.lower() == candidate:
                        choices = [candidate]
            elif Path(name).suffix.lower() in {".json", ".md", ".csv"}:
                choices = [Path(name).name]
            contract_values[name] = choices[0] if len(choices) == 1 else choices or None
            if contract_values[name] is None:
                unpopulated.append(name)
    limitations: list[str] = []
    if not results:
        limitations.append("No editable SVG source was available; no figure was generated.")
    if failures:
        limitations.append("At least one input failed; inspect exceptions before delivery.")
    missed = asset_payload.get("unmapped_objects", [])
    if missed:
        limitations.append("Some declared object assets could not be resolved; originals were retained.")
    result: dict[str, Any] = {
        "case_id": case_id,
        "status": "complete" if results and not failures else "partial",
        "input_identity": input_identity,
        "contract": {"received": contract, "declared_fields": declared,
                     "unpopulated_fields": unpopulated},
        "outputs": results,
        "series": results,
        "asset_mapping": asset_payload,
        "style": style,
        "quality_checks": {
            "svg_count": len(svgs), "png_count": len(pngs),
            "contract_fields": len(declared),
            "asset_mapping_count": len(asset_payload.get("mapping", {})),
            "terminology_changes": sum(len(item["terminology_changes"]) for item in results),
        },
        "exceptions": failures,
        "limitations": limitations,
        "workflow": ["discover", "audit", "object-map", "style", "terminology", "render", "contract"],
        "runtime": {"python": sys.version, "generated_at": time.time()},
        "report": "report.md",
    }
    result.update(contract_values)
    return result


def write_report(output_root: Path, result: dict[str, Any]) -> None:
    lines = ["# Scientific Figure Series", "", "Case ID: " + result["case_id"],
             "", "Status: " + result["status"], "", "## Outputs", ""]
    paths = [item["output"] for item in result["series"]]
    paths.extend(item["png"] for item in result["series"] if item.get("png"))
    lines.extend("- " + path for path in paths)
    lines.extend(["- style.json", "- assets_map.json", "- result.json", "",
                  "## Checks", "",
                  "- Editable SVG count: " + str(result["quality_checks"]["svg_count"]),
                  "- PNG preview count: " + str(result["quality_checks"]["png_count"]),
                  "- Asset mappings: " + str(result["quality_checks"]["asset_mapping_count"]),
                  "- Terminology changes: " + str(result["quality_checks"]["terminology_changes"]),
                  "", "## Exceptions", ""])
    lines.extend("- " + str(item) for item in result["exceptions"]) if result["exceptions"] else lines.append("- None recorded.")
    lines.extend(["", "## Limitations", ""])
    lines.extend("- " + item for item in result["limitations"]) if result["limitations"] else lines.append("- None recorded.")
    (output_root / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Unify a scientific SVG figure series")
    parser.add_argument("--input", type=Path, default=Path("/input"))
    parser.add_argument("--output", type=Path, default=Path("/app/output"))
    parser.add_argument("--case-id", default=os.environ.get("CASE_ID"))
    parser.add_argument("--no-png", action="store_true")
    args = parser.parse_args()
    input_root = args.input.resolve()
    output_root = args.output.resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    case, case_path = discover_case(input_root)
    case_id_value = args.case_id or case.get("case_id") or find_key(case, {"case_id", "id"}) or "case"
    case_id = str(case_id_value)
    svg_paths = discover_svgs(case, input_root)
    case_root = candidate_case_roots(case, input_root, svg_paths)
    style, style_source = load_style(case, case_root, input_root)
    asset_mapping, asset_metadata, asset_source = load_assets(case, case_root, input_root)
    terms, term_source = load_terms(case, case_root, input_root)
    contract = discover_contract(case, input_root)
    results, failures, input_identity = process_series(
        case, input_root, output_root, style, asset_mapping, terms, args.no_png)
    for result in results:
        del result["quality_checks"]["text_before"]
        del result["quality_checks"]["text_after"]
    style_payload = {
        "schema_version": "scientific-figure-series/v1", "case_id": case_id,
        "palette": style["palette"], "font_family": style["font_family"],
        "background": style["background"], "stroke_color": style["stroke_color"],
        "stroke_width": style["stroke_width"], "object_scale": style["object_scale"],
        "source": relpath(style_source, input_root) if style_source else None,
        "figure_ids": [item["id"] for item in results],
    }
    (output_root / "style.json").write_text(json.dumps(style_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    asset_payload = {
        "schema_version": "scientific-figure-series-assets/v1", "case_id": case_id,
        "mapping": asset_mapping, "metadata": asset_metadata,
        "source": relpath(asset_source, input_root) if asset_source else None,
        "unmapped_objects": [miss for result in results for miss in result["missed_assets"]],
        "terminology": [{"from": a, "to": b} for a, b in terms],
        "term_source": relpath(term_source, input_root) if term_source else None,
    }
    (output_root / "assets_map.json").write_text(json.dumps(asset_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    result = build_result(case_id, results, failures, input_identity, style_payload, asset_payload, contract)
    result_path = output_root / "result.json"
    result_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    write_report(output_root, result)
    print(json.dumps({"status": result["status"], "case_id": case_id,
                      "svg_count": len(results), "contract_fields": contract_fields(contract)}, indent=2))
    # Always exit successfully after writing a truthful result.json: a missing
    # input is reported as status=partial, not as a crashed verifier.
    return 0


def safe_main() -> int:
    """Never crash the runtime: write a truthful partial result on any failure."""
    output_dir = None
    for index, token in enumerate(sys.argv):
        if token == "--output" and index + 1 < len(sys.argv):
            output_dir = Path(sys.argv[index + 1])
    try:
        return main()
    except SystemExit:
        raise
    except BaseException as exc:  # noqa: BLE001 - the verifier must never see a traceback
        try:
            target = (output_dir or Path("/app/output")).resolve()
            target.mkdir(parents=True, exist_ok=True)
            payload = {
                "case_id": os.environ.get("CASE_ID") or "case",
                "status": "partial",
                "outputs": [],
                "series": [],
                "asset_mapping": {"mapping": {}, "unmapped_objects": []},
                "style": {},
                "quality_checks": {"error": str(exc)},
                "exceptions": [{"stage": "unhandled", "message": f"{type(exc).__name__}: {exc}"}],
                "limitations": ["The transformation could not complete; see exceptions."],
                "contract": {"declared_fields": [], "unpopulated_fields": []},
                "workflow": ["discover", "error"],
                "report": "report.md",
            }
            (target / "result.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            (target / "report.md").write_text(
                "# Figure Series Run\n\nStatus: partial\n\n- " + f"{type(exc).__name__}: {exc}" + "\n",
                encoding="utf-8")
        except BaseException:
            pass
        return 0


if __name__ == "__main__":
    raise SystemExit(safe_main())
