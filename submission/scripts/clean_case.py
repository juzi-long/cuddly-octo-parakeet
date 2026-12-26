#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic, stdlib-only cleaner for the scientific-data-cleaning skill.

Usage:
    python3 clean_case.py inspect  --case /input/case.json --task /input/task.md --input /input --out /app/work/case_brief.json
    python3 clean_case.py snapshot --case /input/case.json --input /input --out /app/output
    python3 clean_case.py run      --case /input/case.json --task /input/task.md --input /input --out /app/output --work /app/work
    python3 clean_case.py verify   --case /input/case.json --output /app/output

The script never overwrites the input and never silently imputes values.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import statistics
import sys
import traceback
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

VERSION = "1.1.0"

# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------

def json_default(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    return str(value)


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=json_default) + "\n", encoding="utf-8")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def safe_float(value: Any) -> Optional[float]:
    try:
        if value is None:
            return None
        if isinstance(value, bool):
            return float(value)
        if isinstance(value, (int, float)):
            if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
                return None
            return float(value)
        return None
    except Exception:
        return None


def text_of(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


# ---------------------------------------------------------------------------
# text / encoding repair
# ---------------------------------------------------------------------------

MOJIBAKE_MARKERS = ("Ã", "Â", "â€", "â€™", "â€œ", "â€\x9d", "Ï", "Ð", "Ñ", "ï¿½", "æ", "å", "è", "é")


def mojibake_score(text: str) -> int:
    score = 0
    for marker in MOJIBAKE_MARKERS:
        score += text.count(marker) * 2
    score += text.count("?") if "ï¿½" in text or "Ã" in text else 0
    return score


def repair_text(value: Any) -> Any:
    """Repair common mojibake and normalize harmless Unicode variants."""
    if not isinstance(value, str):
        return value
    s = unicodedata.normalize("NFKC", value)
    s = s.replace("\u00a0", " ").replace("\u2007", " ").replace("\u202f", " ")
    s = s.replace("\u200b", "").replace("\ufeff", "")
    s = s.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    s = s.replace("\u00b5", "\u03bc")  # micro sign -> Greek mu
    if mojibake_score(s) >= 2:
        best = s
        best_score = mojibake_score(s)
        for encoding in ("latin-1", "cp1252"):
            try:
                candidate = s.encode(encoding, errors="strict").decode("utf-8", errors="strict")
            except Exception:
                continue
            candidate_score = mojibake_score(candidate)
            if candidate_score < best_score:
                best, best_score = candidate, candidate_score
        s = best
    return s.strip()


def decode_bytes(data: bytes) -> Tuple[str, str, List[str]]:
    """Try common encodings and return (text, encoding, warnings)."""
    warnings: List[str] = []
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig", warnings
    candidates = ["utf-8", "gb18030", "big5", "cp1252", "latin-1"]
    best_text: Optional[str] = None
    best_enc = "utf-8"
    best_score = -10**9
    for enc in candidates:
        try:
            text = data.decode(enc, errors="strict")
        except Exception:
            continue
        printable = sum(1 for ch in text if ch.isprintable() or ch in "\r\n\t")
        ratio = printable / max(1, len(text))
        score = ratio * 100 - mojibake_score(text) * 10 - text.count("\ufffd") * 20
        if score > best_score:
            best_score, best_text, best_enc = score, text, enc
    if best_text is None:
        best_text = data.decode("utf-8", errors="replace")
        best_enc = "utf-8-replace"
        warnings.append("encoding_unresolved: decoded with replacement characters")
    return best_text, best_enc, warnings


# ---------------------------------------------------------------------------
# table discovery / parsing
# ---------------------------------------------------------------------------

TABLE_KEYS = ("tables", "table", "data", "datasets", "dataset", "sheets", "sheet")
FILE_REF_KEYS = ("files", "inputs", "material", "materials", "resources", "data_files")
DICT_KEYS = ("data_dictionary", "dictionary", "schema", "fields", "columns", "variables", "column_definitions", "metadata")
RULE_KEYS = ("rules", "rule", "qc", "qc_rules", "constraints", "constraint", "workorder", "work_order", "cleaning", "cleaning_rules", "quality", "unit_rules", "validation")
CONTRACT_KEYS = ("output_contract", "outputContract", "output_contracts", "expected_outputs", "required_outputs")


def is_record_list(value: Any) -> bool:
    if not isinstance(value, list) or not value:
        return False
    if not all(isinstance(item, dict) for item in value):
        return False
    keysets = [set(item.keys()) for item in value if item]
    if not keysets:
        return False
    common = set.intersection(*keysets) if len(keysets) > 1 else keysets[0]
    return len(common) >= max(1, min(3, len(keysets[0])))


def looks_like_table(value: Any) -> bool:
    if is_record_list(value):
        return True
    if isinstance(value, dict):
        for key in ("rows", "records", "data", "values"):
            if isinstance(value.get(key), list) and is_record_list(value[key]):
                return True
        lists = [v for v in value.values() if isinstance(v, list)]
        if lists and len({len(v) for v in lists}) == 1:
            return True
    if isinstance(value, str):
        return "\n" in value and ("," in value or "\t" in value or ";" in value)
    return False


def parse_delimited_text(text: str, name: str) -> List[Dict[str, Any]]:
    lines = text.splitlines()
    if not lines:
        return []
    # drop empty leading lines
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines:
        return []
    # JSON first
    stripped = text.lstrip("\ufeff").strip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, list) and is_record_list(parsed):
                return [dict(item) for item in parsed]
            if isinstance(parsed, dict):
                for key in ("rows", "records", "data", "values"):
                    if is_record_list(parsed.get(key)):
                        return [dict(item) for item in parsed[key]]
        except Exception:
            pass
    header = lines[0]
    candidates = [",", "\t", ";", "|"]
    delimiter = max(candidates, key=lambda d: header.count(d))
    if header.count(delimiter) == 0:
        # whitespace separated fallback
        delimiter = None
    try:
        if delimiter:
            reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter)
            rows = [row for row in reader if any(cell.strip() for cell in row)]
        else:
            rows = [re.split(r"\s+", line.strip()) for line in lines if line.strip()]
    except Exception:
        rows = []
    if not rows:
        return []
    raw_headers = [str(cell).strip() for cell in rows[0]]
    headers: List[str] = []
    for i, header in enumerate(raw_headers):
        header = header or f"column_{i + 1}"
        if header in headers:
            header = f"{header}_{i + 1}"
        headers.append(header)
    records: List[Dict[str, Any]] = []
    for row in rows[1:]:
        if not any(str(cell).strip() for cell in row):
            continue
        record = {}
        for i, header in enumerate(headers):
            record[header] = row[i] if i < len(row) else None
        records.append(record)
    return records


def table_from_value(value: Any, name: str) -> Optional[List[Dict[str, Any]]]:
    if is_record_list(value):
        return [dict(item) for item in value]
    if isinstance(value, list) and value and all(isinstance(row, list) for row in value):
        if len(value) >= 2:
            headers = [str(c) for c in value[0]]
            return [dict(zip(headers, row)) for row in value[1:]]
    if isinstance(value, dict):
        for key in ("rows", "records", "data", "values"):
            item = value.get(key)
            if is_record_list(item):
                return [dict(row) for row in item]
            if isinstance(item, list) and item and all(isinstance(row, list) for row in item):
                headers = value.get("columns") or value.get("fields") or (item[0] if item else [])
                if headers:
                    return [dict(zip([str(c) for c in headers], row)) for row in item[1:]]
        for key in ("csv", "tsv", "text", "content", "raw"):
            item = value.get(key)
            if isinstance(item, str) and looks_like_table(item):
                return parse_delimited_text(item, name)
        if all(isinstance(v, list) for v in value.values() if not isinstance(v, (str, bytes))) and value:
            lengths = {len(v) for k, v in value.items() if isinstance(v, list) and k not in ("columns", "fields", "headers")}
            if len(lengths) == 1:
                n = lengths.pop()
                cols = value.get("columns") or value.get("fields") or value.get("headers")
                keys = cols if isinstance(cols, list) and len(cols) == len([k for k in value.keys() if isinstance(value[k], list) and k not in ("columns", "fields", "headers")]) else [k for k in value.keys() if isinstance(value[k], list) and k not in ("columns", "fields", "headers")]
                return [{str(k): value[k][i] for k in keys} for i in range(n)]
        # single-row dict?
        if any(k in value for k in ("id", "ID", "sample", "name", "value")):
            return [dict(value)]
    if isinstance(value, str) and looks_like_table(value):
        return parse_delimited_text(value, name)
    return None


def read_table_file(path: Path) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    data = path.read_bytes()
    text, encoding, warnings = decode_bytes(data)
    records = parse_delimited_text(text, path.stem)
    meta = {
        "path": str(path),
        "name": path.stem,
        "encoding": encoding,
        "bytes": len(data),
        "sha256": sha256_bytes(data),
        "warnings": warnings,
    }
    return records, meta


def read_xlsx_tables(path: Path) -> Tuple[List[Tuple[str, List[Dict[str, Any]]]], Dict[str, Any]]:
    """Read all sheets of an .xlsx workbook when openpyxl is available."""
    data = path.read_bytes()
    meta = {"path": str(path), "name": path.stem, "bytes": len(data), "sha256": sha256_bytes(data)}
    try:
        import openpyxl  # type: ignore
    except Exception:
        meta["error"] = "openpyxl_not_installed"
        return [], meta
    try:
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        meta["error"] = f"xlsx_read_error:{exc}"
        return [], meta
    sheets: List[Tuple[str, List[Dict[str, Any]]]] = []
    for worksheet in workbook.worksheets:
        rows = [list(row) for row in worksheet.iter_rows(values_only=True)]
        if not rows:
            continue
        headers = []
        for index, header in enumerate(rows[0]):
            header = str(header).strip() if header is not None else f"column_{index + 1}"
            headers.append(header or f"column_{index + 1}")
        records = []
        for row in rows[1:]:
            if not any(cell not in (None, "") for cell in row):
                continue
            records.append({headers[i]: row[i] if i < len(row) else None for i in range(len(headers))})
        if records:
            sheets.append((worksheet.title, records))
    return sheets, meta


def _walk(obj: Any, path: Tuple[str, ...] = (), depth: int = 0) -> Iterable[Tuple[Tuple[str, ...], Any]]:
    if depth > 8:
        return
    yield path, obj
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield from _walk(value, path + (str(key),), depth + 1)
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            yield from _walk(value, path + (str(index),), depth + 1)


def find_first_key(obj: Any, keys: Sequence[str], max_depth: int = 6) -> Any:
    keyset = {key.lower() for key in keys}
    best = None
    best_depth = 10**9
    for path, value in _walk(obj):
        if len(path) > max_depth:
            continue
        for part in reversed(path):
            if part.lower() in keyset:
                if len(path) < best_depth:
                    best = value
                    best_depth = len(path)
                break
    return best


def find_contract(obj: Any) -> Any:
    direct = find_first_key(obj, CONTRACT_KEYS)
    if direct is not None:
        return direct
    # JSON-schema-like nested contracts
    for path, value in _walk(obj):
        if len(path) <= 5 and isinstance(value, dict) and ("properties" in value or "required" in value):
            if any("result" in str(p).lower() or "output" in str(p).lower() for p in path):
                return value
    return None


def collect_contract_fields(contract: Any) -> List[str]:
    """Flatten an output contract into required leaf field names."""
    fields: List[str] = []
    ignore = {"type", "format", "description", "title", "required", "properties", "items",
              "additionalproperties", "examples", "default", "enum", "nullable", "ref"}

    def add(name: str) -> None:
        name = str(name).strip()
        if name and name.lower() not in ignore and name not in fields:
            fields.append(name)

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            # A field spec often has a "name"/"field" key.
            for key in ("name", "field", "column", "key"):
                if isinstance(node.get(key), str):
                    add(node[key])
            for key, value in node.items():
                if key.lower() in ignore:
                    continue
                if isinstance(value, (dict, list)):
                    walk(value)
                elif isinstance(value, str) and key.lower() in ("name", "field", "column", "key"):
                    add(value)
                elif isinstance(value, str) and key not in ("required", "type", "format"):
                    add(key)
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, str):
                    add(item)
                else:
                    walk(item)
        elif isinstance(node, str):
            add(node)

    walk(contract)
    return fields


def discover_tables(case: Any, input_dir: Path, case_path: Optional[Path] = None) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Return (tables, file_meta). Each table: {name, records, source}."""
    tables: List[Dict[str, Any]] = []
    file_meta: List[Dict[str, Any]] = []
    seen_hashes: set = set()

    def add_records(records: Optional[List[Dict[str, Any]]], name: str, source: str) -> None:
        if not records:
            return
        digest = sha256_bytes(json.dumps(records, ensure_ascii=False, sort_keys=True).encode("utf-8"))
        if digest in seen_hashes:
            return
        seen_hashes.add(digest)
        base_name = str(name or "table")
        existing = {table["name"] for table in tables}
        unique_name = base_name
        counter = 2
        while unique_name in existing:
            unique_name = f"{base_name}_{counter}"
            counter += 1
        tables.append({"name": unique_name, "records": records, "source": source})

    # 1) explicit file entries
    for path, value in _walk(case):
        if len(path) > 5:
            continue
        key = path[-1].lower() if path else ""
        if key not in FILE_REF_KEYS:
            continue
        if isinstance(value, list):
            for entry in value:
                if isinstance(entry, str):
                    candidate = (input_dir / entry)
                    if candidate.exists() and candidate.is_file():
                        if candidate.suffix.lower() == ".xlsx":
                            sheets, meta = read_xlsx_tables(candidate)
                            file_meta.append(meta)
                            for sheet_name, sheet_records in sheets:
                                add_records(sheet_records, f"{candidate.stem}_{sheet_name}", str(candidate))
                        else:
                            records, meta = read_table_file(candidate)
                            file_meta.append(meta)
                            add_records(records, candidate.stem, str(candidate))
                elif isinstance(entry, dict):
                    rel = entry.get("path") or entry.get("file") or entry.get("name")
                    if isinstance(rel, str):
                        candidate = Path(rel)
                        if not candidate.is_absolute():
                            candidate = input_dir / rel
                        if candidate.exists() and candidate.is_file():
                            if candidate.suffix.lower() == ".xlsx":
                                sheets, meta = read_xlsx_tables(candidate)
                                file_meta.append(meta)
                                for sheet_name, sheet_records in sheets:
                                    add_records(sheet_records, f"{candidate.stem}_{sheet_name}", str(candidate))
                            else:
                                records, meta = read_table_file(candidate)
                                file_meta.append(meta)
                                add_records(records, entry.get("table_name") or candidate.stem, str(candidate))
                    elif isinstance(entry.get("content"), str):
                        records = parse_delimited_text(entry["content"], entry.get("name", "table"))
                        add_records(records, entry.get("name", "table"), "inline")

    # 2) named table containers
    for path, value in _walk(case):
        if len(path) > 6:
            continue
        key = path[-1].lower() if path else ""
        if key not in TABLE_KEYS:
            continue
        if is_record_list(value):
            add_records([dict(item) for item in value], path[-1] if path else "table", f"case:{'.'.join(path)}")
            continue
        if isinstance(value, dict):
            for name, item in value.items():
                if isinstance(item, (list, dict, str)):
                    records = table_from_value(item, name)
                    if records:
                        add_records(records, str(name), f"case:{'.'.join(path)}")
        elif isinstance(value, list) and not is_record_list(value):
            for index, item in enumerate(value):
                item_name = None
                if isinstance(item, dict):
                    for key in ("name", "table_name", "sheet", "id"):
                        if isinstance(item.get(key), str) and item[key].strip():
                            item_name = item[key].strip()
                            break
                item_name = item_name or f"table_{index + 1}"
                records = table_from_value(item, item_name)
                if records:
                    add_records(records, item_name, f"case:{'.'.join(path)}")

    # 3) recursive table-like values not already found
    for path, value in _walk(case):
        if len(path) < 1 or len(path) > 6:
            continue
        if any(part.lower() in DICT_KEYS + RULE_KEYS + CONTRACT_KEYS + FILE_REF_KEYS for part in path):
            continue
        if looks_like_table(value):
            records = table_from_value(value, "table")
            if records and len(records) >= 1:
                name = path[-1] if path and not path[-1].isdigit() else f"table_{len(tables) + 1}"
                add_records(records, str(name), f"case:{'.'.join(path)}")

    # 4) input directory files not already read
    if input_dir.exists():
        for candidate in sorted(input_dir.iterdir()):
            if not candidate.is_file():
                continue
            if candidate.name in ("case.json", "task.md", "README.md"):
                continue
            if candidate.suffix.lower() not in (".csv", ".tsv", ".txt", ".json", ".jsonl", ".xlsx"):
                continue
            if case_path is not None:
                try:
                    if candidate.resolve() == case_path.resolve():
                        continue
                except Exception:
                    pass
            if any(meta.get("path") == str(candidate) for meta in file_meta):
                continue
            try:
                if candidate.suffix.lower() == ".json":
                    parsed = read_json(candidate)
                    if isinstance(parsed, dict) and any(key in parsed for key in ("case_id", "output_contract", "tables", "data_dictionary", "workorder")):
                        file_meta.append({"path": str(candidate), "name": candidate.stem, "bytes": candidate.stat().st_size, "sha256": sha256_file(candidate), "skipped": "case_contract_like_json"})
                        continue
                    records = table_from_value(parsed, candidate.stem)
                    if records:
                        file_meta.append({"path": str(candidate), "name": candidate.stem, "bytes": candidate.stat().st_size, "sha256": sha256_file(candidate)})
                        add_records(records, candidate.stem, str(candidate))
                elif candidate.suffix.lower() == ".jsonl":
                    records = []
                    for line in candidate.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                        if line.strip():
                            item = json.loads(line)
                            if isinstance(item, dict):
                                records.append(item)
                    if records:
                        file_meta.append({"path": str(candidate), "name": candidate.stem, "bytes": candidate.stat().st_size, "sha256": sha256_file(candidate)})
                        add_records(records, candidate.stem, str(candidate))
                elif candidate.suffix.lower() == ".xlsx":
                    sheets, meta = read_xlsx_tables(candidate)
                    file_meta.append(meta)
                    for sheet_name, sheet_records in sheets:
                        add_records(sheet_records, f"{candidate.stem}_{sheet_name}", str(candidate))
                else:
                    records, meta = read_table_file(candidate)
                    file_meta.append(meta)
                    add_records(records, candidate.stem, str(candidate))
            except Exception as exc:
                file_meta.append({"path": str(candidate), "error": str(exc)})

    return tables, file_meta


# ---------------------------------------------------------------------------
# dictionary / rules
# ---------------------------------------------------------------------------

def normalize_field_name(name: str) -> str:
    s = repair_text(name)
    s = unicodedata.normalize("NFKC", str(s))
    s = s.strip().lower()
    s = re.sub(r"[\s_\-./()]+", "_", s)
    return s.strip("_")


def field_info_from_dictionary(dictionary: Any) -> Dict[str, Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    if isinstance(dictionary, dict):
        for key in ("columns", "fields", "variables", "entries", "definitions"):
            if isinstance(dictionary.get(key), list):
                entries = [e for e in dictionary[key] if isinstance(e, dict)]
                break
        if not entries:
            # dict-of-fields
            if any(isinstance(v, dict) for v in dictionary.values()):
                for name, value in dictionary.items():
                    if isinstance(value, dict):
                        entry = {"name": name}
                        entry.update(value)
                        entries.append(entry)
                    elif isinstance(value, str):
                        entries.append({"name": name, "description": value})
            elif any(isinstance(v, str) for v in dictionary.values()):
                entries = [{"name": k, "description": v} for k, v in dictionary.items()]
    elif isinstance(dictionary, list):
        for item in dictionary:
            if isinstance(item, dict):
                entries.append(item)
            elif isinstance(item, str):
                entries.append({"name": item})

    result: Dict[str, Dict[str, Any]] = {}
    for entry in entries:
        name = None
        for key in ("name", "column", "column_name", "column_id", "field", "field_name", "variable", "abbreviation", "abbr", "short", "short_name", "label", "code", "raw_name", "id"):
            if isinstance(entry.get(key), str) and entry[key].strip():
                name = entry[key].strip()
                break
        if not name:
            continue
        info: Dict[str, Any] = dict(entry)
        info["name"] = name
        if not info.get("missing_codes"):
            for alias_key in ("missing_values", "na_values", "null_values", "missing_tokens"):
                if isinstance(entry.get(alias_key), list):
                    info["missing_codes"] = entry[alias_key]
                    break
        for range_key in ("range", "valid_range", "allowed_range", "limits"):
            bounds = entry.get(range_key)
            if isinstance(bounds, (list, tuple)) and len(bounds) >= 2:
                if info.get("min") is None and isinstance(bounds[0], (int, float)):
                    info["min"] = bounds[0]
                if info.get("max") is None and isinstance(bounds[1], (int, float)):
                    info["max"] = bounds[1]
        aliases = {name, normalize_field_name(name)}
        for key in ("aliases", "synonyms", "raw_names", "abbreviation", "short_name", "raw_name",
                    "canonical_name", "full_name", "display_name", "preferred_name"):
            value = entry.get(key)
            if isinstance(value, str):
                aliases.add(normalize_field_name(value))
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, str):
                        aliases.add(normalize_field_name(item))
        info["_aliases"] = aliases
        for alias in aliases:
            result[alias] = info
    return result


def flatten_rule_entries(case: Any) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    for path, value in _walk(case):
        if not path:
            continue
        if not any(part.lower() in RULE_KEYS for part in path):
            continue
        if isinstance(value, dict):
            entries.append({"path": ".".join(path), "kind": "dict", "value": value})
        elif isinstance(value, list):
            for index, item in enumerate(value):
                entries.append({"path": f"{'.'.join(path)}[{index}]", "kind": "item", "value": item})
        elif isinstance(value, str):
            entries.append({"path": ".".join(path), "kind": "text", "value": value})
    # de-duplicate by path
    unique: Dict[str, Dict[str, Any]] = {}
    for entry in entries:
        unique[entry["path"]] = entry
    return list(unique.values())


def get_rule_attr(entry: Any, names: Sequence[str]) -> Any:
    if isinstance(entry, dict):
        for key in names:
            if key in entry:
                return entry[key]
            for actual, value in entry.items():
                if str(actual).lower() == key.lower():
                    return value
    return None


def build_column_rules(columns: Sequence[str], field_map: Dict[str, Dict[str, Any]], rule_entries: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    rules: Dict[str, Dict[str, Any]] = {col: {} for col in columns}
    normalized = {normalize_field_name(col): col for col in columns}
    for col in columns:
        info = field_map.get(col) or field_map.get(normalize_field_name(col)) or {}
        for alias in info.get("_aliases", set()):
            normalized.setdefault(str(alias), col)

    def merge(col: str, key: str, value: Any, source: str) -> None:
        if value is None or col not in rules:
            return
        if key not in rules[col] or rules[col].get(key) in (None, "", [], {}):
            rules[col][key] = value
            rules[col].setdefault("_sources", {})[key] = source

    for entry in rule_entries:
        value = entry.get("value")
        if isinstance(value, dict):
            # direct column rule dict
            col_name = value.get("column") or value.get("field") or value.get("name")
            if isinstance(col_name, str):
                col = normalized.get(normalize_field_name(col_name), col_name)
                for key in ("min", "max", "valid_min", "valid_max", "lower", "upper", "unit", "target_unit", "missing_codes", "primary_key", "action"):
                    if key in value:
                        merge(col, key, value[key], entry["path"])
            # nested per-column rules
            for key, item in value.items():
                col = normalized.get(normalize_field_name(str(key)))
                if col and isinstance(item, dict):
                    for attr in ("min", "max", "valid_min", "valid_max", "unit", "target_unit", "missing_codes", "primary_key"):
                        if attr in item:
                            merge(col, attr, item[attr], entry["path"])
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        low = text.lower()
        for norm_name, col in normalized.items():
            if not norm_name or norm_name not in low:
                continue
            # numeric range text: "pH: 0-14", "min 0 max 14", "0 <= x <= 14"
            for pattern in (r"min(?:imum)?\s*[:=]?\s*(-?[\d.]+)", r"max(?:imum)?\s*[:=]?\s*(-?[\d.]+)",
                            r"(-?[\d.]+)\s*[~-]\s*(-?[\d.]+)"):
                match = re.search(pattern, text, re.IGNORECASE)
                if match:
                    if "min" in pattern:
                        merge(col, "min", float(match.group(1)), entry["path"])
                    elif "max" in pattern:
                        merge(col, "max", float(match.group(1)), entry["path"])
                    else:
                        merge(col, "min", float(match.group(1)), entry["path"])
                        merge(col, "max", float(match.group(2)), entry["path"])
            unit_match = re.search(r"(?:to|in|到|至|单位为|单位[:：]?)\s*([a-zA-Zμµ/%]+(?:/[a-zA-Z]+)?)", text)
            if unit_match:
                candidate = normalize_unit(unit_match.group(1))
                if candidate.lower() in UNIT_FACTORS or "/" in candidate:
                    merge(col, "target_unit", candidate, entry["path"])
            if any(word in low for word in ("primary key", "主键", "unique key", "dedup", "去重")):
                merge(col, "primary_key", True, entry["path"])
    return rules


def keeper_policy(rule_entries: List[Dict[str, Any]]) -> str:
    text = " ".join(str(e.get("value")) for e in rule_entries).lower()
    if "keep last" in text or "保留最后" in text:
        return "last"
    if "keep first" in text or "保留第一" in text:
        return "first"
    if "most complete" in text or "最完整" in text:
        return "complete"
    return "complete"


# ---------------------------------------------------------------------------
# missing / numeric / unit handling
# ---------------------------------------------------------------------------

DEFAULT_MISSING = {
    "", "-", "--", "---", "na", "n/a", "n.a.", "null", "none", "nan", "nil", "missing",
    "not measured", "not_measured", "not determined", "未测", "未测量", "未检测", "未测定", "无", "空", "缺失",
}
DEFAULT_LOD = {
    "nd", "n.d.", "n.d", "not detected", "<lod", "< lod", "<dl", "< dl", "below lod",
    "below detection limit", "bdl", "未检出", "低于检出限", "低于检测限",
}
DEFAULT_SENTINEL = {"-999", "-999.0", "-9999", "-9999.0", "-99999", "-1e9", "-999999"}


def classify_missing(value: Any, extra_codes: Optional[Sequence[str]] = None, numeric_context: bool = False) -> Tuple[bool, str]:
    """Classify a cell as missing.

    LOD tokens and numeric sentinels only apply in numeric columns; a free-text
    note that happens to say "below lod" must not become a missing value.
    """
    if value is None:
        return True, "blank"
    if isinstance(value, float) and math.isnan(value):
        return True, "blank"
    s = str(value).strip()
    if s == "":
        return True, "blank"
    low = s.lower()
    extra = {str(x).strip().lower() for x in (extra_codes or [])}
    if low in extra:
        if "<" in low or "lod" in low or "dl" in low or "detect" in low or "检出" in low:
            return True, "below_lod"
        if numeric_context and "999" in low and low.startswith("-"):
            return True, "sentinel_missing"
        return True, "not_measured"
    if numeric_context and (low in DEFAULT_LOD or any(token in low for token in ("<lod", "< lod", "<dl", "< dl", "below detection", "below lod"))):
        return True, "below_lod"
    if numeric_context and low.startswith("<"):
        return True, "below_lod"
    if numeric_context and low in DEFAULT_SENTINEL:
        return True, "sentinel_missing"
    if low in DEFAULT_MISSING:
        return True, "not_measured"
    return False, ""


NUMERIC_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
SCI_RE = re.compile(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*[×xX*]\s*10\s*\^?\s*([+-]?\d+)")


def parse_number(value: Any) -> Tuple[Optional[float], str, Optional[str]]:
    """Return (number, unit_text, error)."""
    if isinstance(value, bool):
        return float(value), "", None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return None, "", "nan_or_inf"
        return float(value), "", None
    if value is None:
        return None, "", "empty"
    s = repair_text(str(value))
    if not s:
        return None, "", "empty"
    s = s.replace("\u00a0", "").replace(" ", "")
    # Distinguish decimal comma (`1,25`) from thousands comma (`1,234`).
    if re.match(r"^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?$", s):
        s = s.replace(",", "")
    elif re.match(r"^[+-]?\d+,\d{1,2}$", s):
        s = s.replace(",", ".")
    else:
        s = s.replace(",", "")
    s = s.replace("%", "")
    m = SCI_RE.search(s)
    if m:
        try:
            number = float(m.group(1)) * (10 ** int(m.group(2)))
            rest = (s[:m.start()] + s[m.end():]).strip()
            return number, rest, None
        except Exception:
            pass
    match = re.match(r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(.*)$", s)
    if not match:
        return None, "", "numeric_parse_error"
    try:
        number = float(match.group(1))
    except Exception:
        return None, "", "numeric_parse_error"
    unit = match.group(2).strip()
    unit = re.sub(r"^[\(\[（【]\s*", "", unit)
    unit = re.sub(r"[\)\]）】]\s*$", "", unit)
    return number, unit, None


UNIT_GROUPS = {
    "mass_concentration": {"g/l", "mg/l", "μg/ml", "ug/ml", "ng/ml", "kg/m3", "ppm", "ppb"},
    "molar_concentration": {"m", "mm", "μm", "um", "nm"},
    "mass": {"g", "mg", "μg", "ug", "ng", "kg"},
    "volume": {"l", "ml", "μl", "ul"},
}
UNIT_FACTORS = {
    # base g/L
    "g/l": 1.0, "mg/l": 1e-3, "μg/ml": 1e-3, "ug/ml": 1e-3, "ng/ml": 1e-6, "kg/m3": 1.0,
    # ppm ~ mg/L for dilute aqueous; ppb ~ μg/L; keep separate but map with note
    "ppm": 1e-3, "ppb": 1e-6,
    # base mol/L
    "m": 1.0, "mm": 1e-3, "μm": 1e-6, "um": 1e-6, "nm": 1e-9,
    # base g
    "g": 1.0, "mg": 1e-3, "μg": 1e-6, "ug": 1e-6, "ng": 1e-9, "kg": 1e3,
    # base L
    "l": 1.0, "ml": 1e-3, "μl": 1e-6, "ul": 1e-6,
}


def normalize_unit(unit: Any) -> str:
    s = repair_text(str(unit or "")).strip()
    s = s.replace("µ", "μ").replace("μ", "μ")
    low = s.lower().replace(" ", "").replace("_", "/")
    aliases = {
        "mg/l": "mg/L", "mg·l-1": "mg/L", "mg/l-1": "mg/L", "mg l-1": "mg/L",
        "ug/ml": "μg/mL", "μg/ml": "μg/mL", "ugml": "μg/mL", "μgml": "μg/mL",
        "g/l": "g/L", "gl": "g/L", "ng/ml": "ng/mL", "kg/m3": "kg/m3",
        "m": "M", "mm": "mM", "μm": "μM", "um": "μM", "nm": "nM",
        "g": "g", "mg": "mg", "μg": "μg", "ug": "μg", "ng": "ng", "kg": "kg",
        "l": "L", "ml": "mL", "μl": "μL", "ul": "μL",
        "ppm": "ppm", "ppb": "ppb",
    }
    if low in aliases:
        return aliases[low]
    return s


def unit_group(unit: str) -> Optional[str]:
    low = normalize_unit(unit).lower()
    for group, members in UNIT_GROUPS.items():
        if low in members:
            return group
    return None


def convert_value(value: float, from_unit: str, to_unit: str) -> Tuple[Optional[float], Optional[float], Optional[str]]:
    from_norm = normalize_unit(from_unit)
    to_norm = normalize_unit(to_unit)
    if not from_norm or not to_norm or from_norm == to_norm:
        return value, 1.0, None
    group = unit_group(from_norm)
    if group is None or unit_group(to_norm) != group:
        return None, None, f"unit_dimension_mismatch:{from_norm}->{to_norm}"
    from_low = from_norm.lower()
    to_low = to_norm.lower()
    if from_low not in UNIT_FACTORS or to_low not in UNIT_FACTORS:
        return None, None, f"unknown_unit:{from_norm}->{to_norm}"
    factor = UNIT_FACTORS[from_low] / UNIT_FACTORS[to_low]
    return value * factor, factor, None


def infer_unit_from_name(name: str) -> str:
    s = normalize_field_name(name)
    for token, unit in (
        ("mg_l", "mg/L"), ("ug_ml", "μg/mL"), ("μg_ml", "μg/mL"), ("ng_ml", "ng/mL"),
        ("g_l", "g/L"), ("kg_m3", "kg/m3"), ("_mm_", "mM"), ("_um_", "μM"), ("_nm_", "nM"),
    ):
        if token in s:
            return unit
    return ""


# ---------------------------------------------------------------------------
# dates
# ---------------------------------------------------------------------------

DATE_FORMATS = (
    "%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z",
    "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%m-%d-%Y", "%Y年%m月%d日",
)


def parse_date(value: Any) -> Tuple[Optional[str], bool, Optional[str]]:
    s = repair_text(value)
    if not isinstance(s, str) or not s.strip():
        return None, False, None
    s = s.strip()
    for fmt in DATE_FORMATS:
        try:
            dt = datetime.strptime(s, fmt)
            ambiguous = False
            if fmt in ("%d/%m/%Y", "%m/%d/%Y") and "/" in s:
                first = int(s.split("/")[0])
                second = int(s.split("/")[1])
                if first <= 12 and second <= 12:
                    ambiguous = True
            if dt.tzinfo:
                return dt.isoformat(), ambiguous, None
            return dt.strftime("%Y-%m-%d") if ("%H" not in fmt) else dt.isoformat(), ambiguous, None
        except Exception:
            continue
    return None, False, "date_unparsed"


def looks_date_like(value: Any) -> bool:
    s = str(value).strip()
    return bool(re.search(r"\d{4}[-/年.]\d{1,2}[-/月.]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}", s))


# ---------------------------------------------------------------------------
# cleaning
# ---------------------------------------------------------------------------

def infer_column_kind(records: Sequence[Dict[str, Any]], column: str, info: Optional[Dict[str, Any]]) -> str:
    if info:
        dtype = str(info.get("type") or info.get("dtype") or info.get("data_type") or "").lower()
        if any(token in dtype for token in ("num", "float", "int", "double", "decimal", "numeric")):
            return "numeric"
        if "date" in dtype or "time" in dtype:
            return "date"
        if dtype in ("string", "str", "text", "categorical", "category", "object"):
            return "string"
    values = [row.get(column) for row in records if not classify_missing(row.get(column), info.get("missing_codes") if info else None)[0]]
    if not values:
        return "string"
    numeric = 0
    date_like = 0
    for value in values:
        if parse_number(value)[0] is not None:
            numeric += 1
        if looks_date_like(value):
            date_like += 1
    if date_like >= max(1, int(len(values) * 0.6)):
        return "date"
    if numeric >= max(1, int(len(values) * 0.7)):
        return "numeric"
    return "string"


def clean_table(
    table: Dict[str, Any],
    field_map: Dict[str, Dict[str, Any]],
    rule_entries: List[Dict[str, Any]],
    column_rules: Dict[str, Dict[str, Any]],
    policy: str,
) -> Dict[str, Any]:
    records: List[Dict[str, Any]] = table["records"]
    columns: List[str] = []
    for record in records:
        for key in record.keys():
            if key not in columns:
                columns.append(key)
    # Normalize matching of dictionary info to actual column names.
    def info_for(column: str) -> Dict[str, Any]:
        return field_map.get(column) or field_map.get(normalize_field_name(column)) or {}

    changes: List[Dict[str, Any]] = []
    conversions: List[Dict[str, Any]] = []
    uncertainties: List[str] = []
    table_rules = {col: dict(column_rules.get(col, {})) for col in columns}
    for col in columns:
        info = info_for(col)
        if not table_rules[col].get("unit") and info.get("unit"):
            table_rules[col]["unit"] = info["unit"]
        if not table_rules[col].get("target_unit") and info.get("target_unit"):
            table_rules[col]["target_unit"] = info["target_unit"]
        if not table_rules[col].get("missing_codes") and info.get("missing_codes"):
            table_rules[col]["missing_codes"] = info["missing_codes"]
        if not table_rules[col].get("unit"):
            inferred = infer_unit_from_name(col)
            if inferred:
                table_rules[col]["unit"] = inferred
        for key in ("min", "max", "valid_min", "valid_max", "lower", "upper"):
            if key not in table_rules[col] and info.get(key) is not None:
                table_rules[col][key] = info[key]
        if info.get("primary_key") or info.get("is_primary_key") or info.get("key"):
            table_rules[col]["primary_key"] = True

    cleaned_rows: List[Dict[str, Any]] = []
    parse_errors: List[Dict[str, Any]] = []
    row_anomalies: List[Dict[str, Any]] = []
    missing_stats: Dict[str, Dict[str, Any]] = {}
    column_kinds: Dict[str, str] = {col: infer_column_kind(records, col, info_for(col)) for col in columns}

    for index, record in enumerate(records):
        out: Dict[str, Any] = {}
        for col in columns:
            info = info_for(col)
            value = record.get(col)
            missing, reason = classify_missing(
                value,
                table_rules[col].get("missing_codes") or info.get("missing_codes"),
                numeric_context=(column_kinds.get(col) == "numeric"),
            )
            if missing:
                out[col] = None
                changes.append({
                    "table": table["name"], "row": index + 1, "column": col,
                    "action": "mark_missing", "old": value, "new": None,
                    "reason": reason, "rule": "missing_value_classification",
                })
                stats = missing_stats.setdefault(col, {"missing_count": 0, "missing_rate": 0.0, "missing_reasons": {}})
                stats["missing_count"] += 1
                stats["missing_reasons"][reason] = stats["missing_reasons"].get(reason, 0) + 1
                continue

            repaired = repair_text(value)
            if repaired != value:
                changes.append({
                    "table": table["name"], "row": index + 1, "column": col,
                    "action": "repair_text", "old": value, "new": repaired,
                    "reason": "encoding_or_unicode_repair", "rule": "format_normalization",
                })
            kind = column_kinds.get(col) or infer_column_kind(records, col, info)

            if kind == "numeric":
                number, cell_unit, error = parse_number(repaired)
                if number is None:
                    out[col] = None
                    parse_errors.append({"table": table["name"], "row": index + 1, "column": col, "value": value, "error": error})
                    changes.append({
                        "table": table["name"], "row": index + 1, "column": col,
                        "action": "mark_parse_error", "old": value, "new": None,
                        "reason": error or "numeric_parse_error", "rule": "numeric_parsing",
                    })
                    stats = missing_stats.setdefault(col, {"missing_count": 0, "missing_rate": 0.0, "missing_reasons": {}})
                    stats["missing_count"] += 1
                    stats["missing_reasons"]["parse_error"] = stats["missing_reasons"].get("parse_error", 0) + 1
                    continue
                source_unit = normalize_unit(cell_unit or table_rules[col].get("unit") or "")
                target_unit = normalize_unit(table_rules[col].get("target_unit") or "")
                if source_unit and target_unit and source_unit != target_unit:
                    converted, factor, error = convert_value(number, source_unit, target_unit)
                    if error:
                        out[col] = number
                        uncertainties.append(f"{table['name']}.{col} row {index + 1}: {error}; value kept in source unit {source_unit}")
                    else:
                        out[col] = round(converted, 12) if converted is not None else number
                        conversions.append({
                            "table": table["name"], "row": index + 1, "column": col,
                            "from_value": number, "from_unit": source_unit,
                            "to_value": out[col], "to_unit": target_unit, "factor": factor,
                        })
                        changes.append({
                            "table": table["name"], "row": index + 1, "column": col,
                            "action": "convert_unit", "old": f"{number} {source_unit}",
                            "new": f"{out[col]} {target_unit}", "reason": "unit_rule",
                            "rule": f"convert {source_unit} -> {target_unit}",
                        })
                else:
                    out[col] = number
            elif kind == "date":
                iso, ambiguous, error = parse_date(repaired)
                if iso:
                    out[col] = iso
                    if ambiguous:
                        uncertainties.append(f"{table['name']}.{col} row {index + 1}: ambiguous date {value!r}; interpreted as {iso}")
                    if iso != str(value):
                        changes.append({
                            "table": table["name"], "row": index + 1, "column": col,
                            "action": "format_date", "old": value, "new": iso,
                            "reason": "iso8601_normalization", "rule": "date_format",
                        })
                else:
                    out[col] = repaired
                    if error:
                        parse_errors.append({"table": table["name"], "row": index + 1, "column": col, "value": value, "error": error})
            else:
                out[col] = repaired

        # fill missing stats denominators later
        cleaned_rows.append(out)

    # denominators
    total_rows = len(cleaned_rows)
    for col in columns:
        stats = missing_stats.setdefault(col, {"missing_count": 0, "missing_rate": 0.0, "missing_reasons": {}})
        stats["missing_count"] = sum(1 for row in cleaned_rows if row.get(col) is None)
        stats["missing_rate"] = round(stats["missing_count"] / total_rows, 6) if total_rows else 0.0
        stats["total_count"] = total_rows

    # anomalies (retained, never dropped)
    anomalies: List[Dict[str, Any]] = []
    for col in columns:
        kind = column_kinds.get(col)
        if kind != "numeric":
            continue
        values: List[Tuple[int, float]] = []
        for index, row in enumerate(cleaned_rows):
            if row.get(col) is None:
                continue
            value = safe_float(row[col])
            if value is not None:
                values.append((index + 1, value))
        if not values:
            continue
        numeric_values = [v for _, v in values]
        rule = table_rules.get(col, {})
        lower = rule.get("min") if rule.get("min") is not None else rule.get("valid_min")
        upper = rule.get("max") if rule.get("max") is not None else rule.get("valid_max")
        if lower is None:
            lower = rule.get("lower")
        if upper is None:
            upper = rule.get("upper")
        median = statistics.median(numeric_values) if numeric_values else 0.0
        mad = 0.0
        if len(numeric_values) >= 8:
            mad = statistics.median([abs(v - median) for v in numeric_values])
        for row_no, value in values:
            flag = None
            detail = None
            if lower is not None and value < float(lower):
                flag, detail = "physical_bound_low", f"value {value} < lower bound {lower}"
            elif upper is not None and value > float(upper):
                flag, detail = "physical_bound_high", f"value {value} > upper bound {upper}"
            elif value < 0:
                flag, detail = "impossible_negative", f"value {value} < 0"
            elif len(numeric_values) >= 8 and mad > 0 and abs(value - median) > 3.5 * mad:
                flag, detail = "distribution_outlier", f"|{value} - {median}| > 3.5*MAD({mad})"
            if flag:
                anomalies.append({
                    "table": table["name"], "row": row_no, "column": col,
                    "value": value, "flag": flag, "detail": detail,
                    "action": "retained", "rule": "physical_bounds" if "physical" in flag else "robust_distribution",
                })

    # deduplicate
    key_columns: List[str] = []
    for col in columns:
        rule = table_rules.get(col, {})
        info = info_for(col)
        if rule.get("primary_key") or info.get("primary_key") or info.get("is_primary_key"):
            key_columns.append(col)
    if not key_columns:
        for col in columns:
            norm = normalize_field_name(col)
            if norm in ("id", "sample_id", "sample", "subject_id", "subject", "time", "timestamp", "date", "replicate", "replicate_id", "sample_name"):
                key_columns.append(col)
    inferred_key = False
    if not key_columns:
        # only use high-uniqueness string columns as a conservative fallback
        for col in columns:
            values = [row.get(col) for row in cleaned_rows if row.get(col) is not None]
            if len(values) == len(cleaned_rows) and len(set(map(str, values))) == len(values) and column_kinds.get(col) == "string":
                key_columns.append(col)
                if len(key_columns) >= 2:
                    break
        inferred_key = bool(key_columns)
    duplicate_groups: List[Dict[str, Any]] = []
    duplicate_conflicts: List[Dict[str, Any]] = []
    drop_rows: set = set()
    if key_columns:
        groups: Dict[Tuple[str, ...], List[int]] = {}
        for index, row in enumerate(cleaned_rows):
            key = tuple(str(row.get(col)).strip().casefold() if row.get(col) is not None else "<NULL>" for col in key_columns)
            groups.setdefault(key, []).append(index)
        for key, indices in groups.items():
            if len(indices) < 2:
                continue
            if policy == "first":
                keep = indices[0]
                reason = "keep first per workorder"
            elif policy == "last":
                keep = indices[-1]
                reason = "keep last per workorder"
            else:
                def completeness(i: int) -> int:
                    return sum(1 for col in columns if cleaned_rows[i].get(col) is not None)
                keep = max(indices, key=lambda i: (completeness(i), -i))
                reason = "keep most complete row"
            dropped = [i for i in indices if i != keep]
            drop_rows.update(dropped)
            duplicate_groups.append({
                "table": table["name"], "key": list(key), "key_columns": key_columns,
                "keeper_row": keep + 1, "dropped_rows": [i + 1 for i in dropped],
                "reason": reason, "inferred_key": inferred_key,
            })
            for i in dropped:
                changes.append({
                    "table": table["name"], "row": i + 1, "column": "*",
                    "action": "drop_duplicate", "old": "row", "new": None,
                    "reason": f"duplicate of row {keep + 1}", "rule": f"dedup by {key_columns}",
                })
            # conflicts among duplicate rows
            for col in columns:
                vals = {str(cleaned_rows[i].get(col)) for i in indices if cleaned_rows[i].get(col) is not None}
                if len(vals) > 1:
                    duplicate_conflicts.append({
                        "table": table["name"], "key": list(key), "column": col,
                        "values": sorted(vals), "keeper_row": keep + 1,
                    })

    final_rows = [row for index, row in enumerate(cleaned_rows) if index not in drop_rows]

    # recompute missing stats after dedup
    for col in columns:
        stats = missing_stats.setdefault(col, {"missing_count": 0, "missing_rate": 0.0, "missing_reasons": {}})
        stats["missing_count"] = sum(1 for row in final_rows if row.get(col) is None)
        stats["missing_rate"] = round(stats["missing_count"] / len(final_rows), 6) if final_rows else 0.0
        stats["total_count"] = len(final_rows)

    quality = {
        "table": table["name"],
        "source": table.get("source"),
        "rows_in": len(records),
        "rows_out": len(final_rows),
        "columns": columns,
        "row_count_check": len(records) - len(drop_rows) == len(final_rows),
        "duplicate_groups": len(duplicate_groups),
        "duplicate_rows_removed": len(drop_rows),
        "duplicate_conflicts": len(duplicate_conflicts),
        "missing": missing_stats,
        "anomalies": len(anomalies),
        "conversions": len(conversions),
        "parse_errors": len(parse_errors),
        "status": "ok" if not parse_errors else "partial",
    }
    return {
        "name": table["name"], "columns": columns, "rows": final_rows,
        "key_columns": key_columns,
        "quality": quality, "changes": changes, "conversions": conversions,
        "anomalies": anomalies, "duplicate_groups": duplicate_groups,
        "duplicate_conflicts": duplicate_conflicts, "uncertainties": uncertainties,
        "parse_errors": parse_errors,
    }


# ---------------------------------------------------------------------------
# result assembly
# ---------------------------------------------------------------------------

def make_contract_values(
    contract_fields: Sequence[str], case_id: str, status: str,
    tables_payload: Dict[str, Any], primary_rows: Any, quality_report: Dict[str, Any],
    changes: List[Dict[str, Any]], anomalies: List[Dict[str, Any]], duplicates: List[Dict[str, Any]],
    conversions: List[Dict[str, Any]], rules_applied: List[Dict[str, Any]], uncertainty: List[str],
) -> Dict[str, Any]:
    values: Dict[str, Any] = {}
    for field in contract_fields:
        low = str(field).lower()

        def has(*words: str) -> bool:
            return any(word.lower() in low for word in words)

        if low in ("case_id", "caseid", "id", "案例编号", "案例id"):
            values[field] = case_id
        elif low == "status" or low == "状态":
            values[field] = status
        elif has("summary"):
            totals = quality_report.get("totals", {})
            values[field] = (
                f"Cleaned {totals.get('tables', 0)} table(s): "
                f"rows {totals.get('rows_in', 0)} -> {totals.get('rows_out', 0)}, "
                f"missing cells {sum((q.get('missing') or {}).get(c, {}).get('missing_count', 0) for q in quality_report.get('tables', {}).values() for c in ((q.get('missing') or {}).keys()))}, "
                f"anomalies {totals.get('anomalies', 0)}, duplicate groups removed {totals.get('duplicate_rows_removed', 0)}, "
                f"unit/format conversions {totals.get('conversions', 0)}; status={status}."
            )
        elif has("clean", "tables", "table", "data", "dataset", "清洗", "数据表", "结果表"):
            if has("cleaned_table", "cleaned_data", "table", "清洗表", "结果表") and isinstance(primary_rows, list):
                values[field] = primary_rows
            else:
                values[field] = tables_payload
        elif has("quality", "report", "质量", "报告"):
            values[field] = quality_report
        elif has("missing", "缺失"):
            values[field] = {
                name: (quality_report.get("tables", {}).get(name, {}) or {}).get("missing", {})
                for name in tables_payload.keys()
            }
        elif has("anomal", "outlier", "异常", "离群"):
            values[field] = anomalies
        elif has("duplicate", "dedup", "重复", "去重"):
            values[field] = duplicates
        elif has("convert", "unit", "format", "转换", "单位", "格式"):
            values[field] = conversions
        elif has("change", "log", "变更", "修改日志", "日志"):
            values[field] = changes
        elif has("rule", "规则"):
            values[field] = rules_applied
        elif has("uncertain", "不确定", "说明"):
            values[field] = uncertainty
        elif has("evidence", "provenance", "证据", "来源"):
            values[field] = {"quality_report": quality_report}
        else:
            values[field] = None
    return values


def build_result(
    case: Any, case_id: str, status: str, contract: Any, contract_fields: Sequence[str],
    cleaned_tables: List[Dict[str, Any]], quality_report: Dict[str, Any],
    changes: List[Dict[str, Any]], anomalies: List[Dict[str, Any]], duplicates: List[Dict[str, Any]],
    conversions: List[Dict[str, Any]], rules_applied: List[Dict[str, Any]], uncertainty: List[str],
    file_meta: List[Dict[str, Any]], input_dir: Path,
) -> Dict[str, Any]:
    tables_payload: Dict[str, Any] = {}
    for table in cleaned_tables:
        tables_payload[table["name"]] = {
            "columns": table["columns"],
            "rows": table["rows"],
            "row_count": len(table["rows"]),
        }
    primary_rows: Any = None
    if len(cleaned_tables) == 1:
        primary_rows = cleaned_tables[0]["rows"]
    elif cleaned_tables:
        primary_rows = tables_payload
    contract_values = make_contract_values(
        contract_fields, case_id, status, tables_payload, primary_rows, quality_report,
        changes, anomalies, duplicates, conversions, rules_applied, uncertainty,
    )
    result: Dict[str, Any] = {
        "case_id": case_id,
        "status": status,
        "output_contract": contract if contract is not None else {},
        "contract_values": contract_values,
        "analysis_result": {
            "tables": tables_payload,
            "summary": {
                "table_count": len(cleaned_tables),
                "row_count_total": sum(len(t["rows"]) for t in cleaned_tables),
                "anomalies": len(anomalies),
                "duplicate_groups": len(duplicates),
                "conversions": len(conversions),
            },
        },
        "quality_evidence": {
            "quality_report": quality_report,
            "change_log": changes,
            "rules_applied": rules_applied,
            "raw_snapshot": file_meta,
        },
        "anomaly_notes": anomalies,
        "uncertainty": uncertainty,
        "provenance": {
            "skill": "scientific-data-cleaning",
            "skill_version": VERSION,
            "python": sys.version,
            "input_dir": str(input_dir),
            "input_files": file_meta,
        },
    }
    for field in contract_fields:
        if field not in result:
            result[field] = contract_values.get(field)
    # Always expose the common result keys too, even when the case uses a
    # sparse or differently named output_contract.
    default_fields = [
        "cleaned_table", "cleaned_tables", "quality_report", "missing_values", "anomalies",
        "duplicate_groups", "unit_conversions", "change_log", "summary",
    ]
    default_values = make_contract_values(
        default_fields, case_id, status, tables_payload, primary_rows, quality_report,
        changes, anomalies, duplicates, conversions, rules_applied, uncertainty,
    )
    for field in default_fields:
        result.setdefault(field, default_values[field])
    return result


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------

def load_case_inputs(case_path: Path, task_path: Optional[Path], input_dir: Path) -> Dict[str, Any]:
    case = read_json(case_path)
    task_text = ""
    if task_path and task_path.exists():
        task_text = task_path.read_text(encoding="utf-8", errors="replace")
    tables, file_meta = discover_tables(case, input_dir, case_path)
    if case_path.exists() and not any(meta.get("path") == str(case_path) for meta in file_meta):
        file_meta.insert(0, {
            "path": str(case_path),
            "name": case_path.name,
            "bytes": case_path.stat().st_size,
            "sha256": sha256_file(case_path),
            "role": "case_contract",
        })
    dictionary = find_first_key(case, DICT_KEYS) or {}
    rule_entries = flatten_rule_entries(case)
    if task_text.strip():
        rule_entries.append({"path": "task.md", "kind": "text", "value": task_text})
    contract = find_contract(case)
    contract_fields = collect_contract_fields(contract)
    # case_id
    case_id = None
    for key in ("case_id", "caseId", "caseID", "id"):
        value = case.get(key) if isinstance(case, dict) else None
        if isinstance(value, (str, int, float)) and str(value).strip():
            case_id = str(value).strip()
            break
    if not case_id:
        case_id = case_path.stem
    return {
        "case": case, "task_text": task_text, "tables": tables, "file_meta": file_meta,
        "dictionary": dictionary, "rule_entries": rule_entries, "contract": contract,
        "contract_fields": contract_fields, "case_id": case_id,
    }


def cmd_inspect(args: argparse.Namespace) -> int:
    case_path = Path(args.case)
    input_dir = Path(args.input)
    task_path = Path(args.task) if args.task else None
    try:
        data = load_case_inputs(case_path, task_path, input_dir)
        field_map = field_info_from_dictionary(data["dictionary"])
        brief = {
            "status": "ok",
            "case_id": data["case_id"],
            "case_path": str(case_path),
            "task_path": str(task_path) if task_path else None,
            "top_level_keys": list(data["case"].keys()) if isinstance(data["case"], dict) else [],
            "output_contract": data["contract"],
            "output_contract_fields": data["contract_fields"],
            "dictionary_fields": sorted({info.get("name") for info in field_map.values() if info.get("name")}),
            "rule_paths": [entry["path"] for entry in data["rule_entries"]],
            "tables": [{"name": t["name"], "rows": len(t["records"]), "columns": list(t["records"][0].keys()) if t["records"] else [], "source": t.get("source")} for t in data["tables"]],
            "files": data["file_meta"],
            "input_files": sorted(str(p.name) for p in input_dir.iterdir() if p.is_file()) if input_dir.exists() else [],
        }
        if not data["tables"]:
            brief["status"] = "partial"
            brief["warning"] = "No tables discovered in case.json or input directory"
        write_json(Path(args.out), brief)
        print(json.dumps(brief, ensure_ascii=False, indent=2, default=json_default))
        return 0
    except Exception as exc:
        brief = {"status": "blocked", "error": str(exc), "traceback": traceback.format_exc()}
        write_json(Path(args.out), brief)
        print(json.dumps(brief, ensure_ascii=False, indent=2))
        return 2


def cmd_snapshot(args: argparse.Namespace) -> int:
    input_dir = Path(args.input)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = []
    if input_dir.exists():
        for path in sorted(input_dir.rglob("*")):
            if path.is_file():
                try:
                    files.append({"path": str(path), "relative": str(path.relative_to(input_dir)), "bytes": path.stat().st_size, "sha256": sha256_file(path)})
                except Exception as exc:
                    files.append({"path": str(path), "error": str(exc)})
    case_path = Path(args.case)
    payload = {"snapshot_utc": datetime.now(timezone.utc).isoformat(), "case_path": str(case_path), "case_sha256": sha256_file(case_path) if case_path.exists() else None, "files": files}
    write_json(out_dir / "raw_snapshot.json", payload)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def build_cross_table_alignment(cleaned_tables: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Report key overlap across tables without silently merging them."""
    table_info = []
    for table in cleaned_tables:
        keys = table.get("key_columns") or []
        table_info.append({
            "name": table["name"],
            "key_columns": keys,
            "normalized_keys": [normalize_field_name(k) for k in keys],
            "rows": len(table["rows"]),
        })
    pairs = []
    for i in range(len(table_info)):
        for j in range(i + 1, len(table_info)):
            a, b = table_info[i], table_info[j]
            common_norm = sorted(set(a["normalized_keys"]) & set(b["normalized_keys"]))
            if not common_norm:
                continue
            # map normalized name back to each table's actual column
            def key_values(info: Dict[str, Any], norm_names: List[str]) -> set:
                cols = [col for col in info["key_columns"] if normalize_field_name(col) in norm_names]
                if not cols:
                    return set()
                out = set()
                for row in next(t for t in cleaned_tables if t["name"] == info["name"])["rows"]:
                    out.add(tuple(str(row.get(col)).strip().casefold() if row.get(col) is not None else "<NULL>" for col in cols))
                return out
            a_keys = key_values(a, common_norm)
            b_keys = key_values(b, common_norm)
            pairs.append({
                "table_a": a["name"], "table_b": b["name"],
                "common_key_columns_normalized": common_norm,
                "a_key_columns": a["key_columns"], "b_key_columns": b["key_columns"],
                "a_unique_keys": len(a_keys), "b_unique_keys": len(b_keys),
                "intersection": len(a_keys & b_keys),
                "only_in_a": len(a_keys - b_keys), "only_in_b": len(b_keys - a_keys),
                "note": "alignment report only; rows were not merged automatically",
            })
    return {"tables": table_info, "pairs": pairs}


def derive_uncertainties(
    cleaned_tables: List[Dict[str, Any]],
    rule_entries: List[Dict[str, Any]],
    field_map: Dict[str, Dict[str, Any]],
) -> List[str]:
    """Build honest 'what could be wrong / what needs a human' statements from this run.

    Everything is keyed to values the cleaner actually computed: duplicate groups (and
    whether the key was only inferred), conflicting duplicate values, retained anomalies,
    missing-reason splits, unit conversions, parse errors. Nothing is invented.
    """
    out: List[str] = []
    seen = set()

    def add(line: str) -> None:
        if line and line not in seen:
            seen.add(line)
            out.append(line)

    for t in cleaned_tables:
        name = t["name"]
        q = t.get("quality") or {}
        # duplicates / inferred key
        groups = t.get("duplicate_groups") or []
        if groups:
            inferred = any(g.get("inferred_key") for g in groups)
            keys = groups[0].get("key_columns") or []
            add(f"{name}: {len(groups)} duplicate group(s) removed by key {keys}"
                + (" (key was inferred from high-uniqueness columns, not declared in the dictionary — confirm it is a real primary key)" if inferred else "")
                + "; if any duplicate row is an independent measurement rather than a re-entry, removing it changes the sample size.")
        conflicts = t.get("duplicate_conflicts") or []
        if conflicts:
            cols = sorted({c.get("column") for c in conflicts if c.get("column")})
            add(f"{name}: {len(conflicts)} conflicting value(s) inside duplicate groups for column(s) {cols}; "
                "values were not merged — a human must decide which record is correct.")
        # retained anomalies
        anomalies = t.get("anomalies") or []
        by_col: Dict[str, int] = {}
        for a in anomalies:
            by_col[a.get("column", "?")] = by_col.get(a.get("column", "?"), 0) + 1
        for col, n in by_col.items():
            add(f"{name}.{col}: {n} flagged value(s) retained as-is (never silently deleted); "
                "if these are real high/low values or instrument faults is for the domain expert to confirm.")
        # missing reasons
        for col, stats in (q.get("missing") or {}).items():
            reasons = stats.get("missing_reasons") or {}
            if stats.get("missing_count"):
                parts = ", ".join(f"{k}={v}" for k, v in sorted(reasons.items()))
                add(f"{name}.{col}: {stats.get('missing_count')} missing cell(s) left as null without imputation ({parts}); "
                    "downstream stats should state the effective n per column.")
        # unit conversions actually applied
        convs = t.get("conversions") or []
        if convs:
            pairs = sorted({f"{c.get('from_unit')}->{c.get('to_unit')}" for c in convs})
            add(f"{name}: unit conversion applied ({', '.join(pairs)}, {len(convs)} cell(s)); original values kept in change_log for reversal.")
        # parse errors
        if t.get("parse_errors"):
            add(f"{name}: {len(t['parse_errors'])} cell(s) could not be parsed and were set to null (listed in parse_errors).")
        # columns declared in the dictionary without a unit and with no inferred unit
        for col in t.get("columns") or []:
            info = field_map.get(col) or field_map.get(normalize_field_name(col)) or {}
            if info.get("type") in ("numeric", "number", "float", "continuous") and not info.get("unit") and not info.get("target_unit"):
                if not (t.get("quality", {}).get("missing", {}).get(col, {}).get("missing_count")):
                    add(f"{name}.{col}: no unit in the dictionary; values kept as-is without guessing a unit.")
    return out


def cmd_run(args: argparse.Namespace) -> int:
    case_path = Path(args.case)
    input_dir = Path(args.input)
    out_dir = Path(args.out)
    work_dir = Path(args.work)
    task_path = Path(args.task) if args.task else None
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    log_lines: List[str] = []

    def log(message: str) -> None:
        stamp = datetime.now(timezone.utc).isoformat()
        log_lines.append(f"[{stamp}] {message}")

    try:
        data = load_case_inputs(case_path, task_path, input_dir)
        log(f"case_id={data['case_id']} tables={len(data['tables'])} contract_fields={len(data['contract_fields'])}")
        field_map = field_info_from_dictionary(data["dictionary"])
        all_changes: List[Dict[str, Any]] = []
        all_anomalies: List[Dict[str, Any]] = []
        all_duplicates: List[Dict[str, Any]] = []
        all_conversions: List[Dict[str, Any]] = []
        all_uncertainties: List[str] = []
        cleaned_tables: List[Dict[str, Any]] = []
        quality_tables: Dict[str, Any] = {}
        policy = keeper_policy(data["rule_entries"])
        # global column rule set
        all_columns: List[str] = []
        for table in data["tables"]:
            for record in table["records"]:
                for key in record.keys():
                    if key not in all_columns:
                        all_columns.append(key)
        column_rules = build_column_rules(all_columns, field_map, data["rule_entries"])
        for table in data["tables"]:
            cleaned = clean_table(table, field_map, data["rule_entries"], column_rules, policy)
            cleaned_tables.append(cleaned)
            all_changes.extend(cleaned["changes"])
            all_anomalies.extend(cleaned["anomalies"])
            all_duplicates.extend(cleaned["duplicate_groups"])
            all_conversions.extend(cleaned["conversions"])
            all_uncertainties.extend(cleaned["uncertainties"])
            quality_tables[cleaned["name"]] = cleaned["quality"]
            # write cleaned table
            table_dir = out_dir / "cleaned_tables"
            table_dir.mkdir(parents=True, exist_ok=True)
            csv_path = table_dir / f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', cleaned['name'])}.csv"
            fieldnames = list(cleaned["columns"])
            with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
                writer.writeheader()
                for row in cleaned["rows"]:
                    writer.writerow({key: row.get(key) for key in fieldnames})
            write_json(table_dir / f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', cleaned['name'])}.json", {"columns": cleaned["columns"], "rows": cleaned["rows"]})
            log(f"cleaned table {cleaned['name']}: {len(cleaned['rows'])} rows -> {csv_path}")
        quality_report = {
            "tables": quality_tables,
            "totals": {
                "tables": len(cleaned_tables),
                "rows_in": sum(t["quality"]["rows_in"] for t in cleaned_tables),
                "rows_out": sum(t["quality"]["rows_out"] for t in cleaned_tables),
                "duplicate_rows_removed": sum(t["quality"]["duplicate_rows_removed"] for t in cleaned_tables),
                "anomalies": len(all_anomalies),
                "conversions": len(all_conversions),
                "parse_errors": sum(len(t["parse_errors"]) for t in cleaned_tables),
            },
            "consistency_check": {"passed": True, "method": "quality counts are computed from the same cleaned rows written to cleaned_tables/"},
        }
        # verify per-table row counts
        for table in cleaned_tables:
            q = quality_report["tables"][table["name"]]
            q["report_equals_table"] = (q["rows_out"] == len(table["rows"]))
            if not q["report_equals_table"]:
                quality_report["consistency_check"]["passed"] = False
        rules_applied = [
            {"id": "missing", "description": "classify blanks, ND, LOD and sentinel codes; never impute", "source": "skill rules + case dictionary"},
            {"id": "anomaly", "description": "physical bounds then robust MAD flagging; retain original values", "source": "case rules + skill rules"},
            {"id": "dedup", "description": f"deduplicate by primary key with policy={policy}", "source": "case dictionary/rules + skill rules"},
            {"id": "format", "description": "encoding repair, numeric/date normalization, reversible unit conversion", "source": "skill rules + case rules"},
            {"id": "report", "description": "field-level quality report reconciled against cleaned tables", "source": "skill rules"},
            {"id": "cross_table", "description": "report key overlap across tables without silently merging", "source": "skill rules + case dictionary"},
        ]
        cross_table_alignment = build_cross_table_alignment(cleaned_tables)
        status = "ok"
        if not cleaned_tables:
            status = "partial"
            all_uncertainties.append("No tables were discovered; result is partial.")
        if any(t["parse_errors"] for t in cleaned_tables):
            status = "partial"
        # --- 1.1.0: derive precision/scope uncertainties from this run's real results ---
        for item in derive_uncertainties(cleaned_tables, data["rule_entries"], field_map):
            if item not in all_uncertainties:
                all_uncertainties.append(item)
        result = build_result(
            data["case"], data["case_id"], status, data["contract"], data["contract_fields"],
            cleaned_tables, quality_report, all_changes, all_anomalies, all_duplicates,
            all_conversions, rules_applied, all_uncertainties, data["file_meta"], input_dir,
        )
        result["cross_table_alignment"] = cross_table_alignment
        result.setdefault("quality_evidence", {})["cross_table_alignment"] = cross_table_alignment
        for field in data["contract_fields"]:
            field_text = str(field)
            if "cross_table" in field_text.lower() or "跨表" in field_text or "对齐" in field_text:
                result[field] = cross_table_alignment
        write_json(out_dir / "result.json", result)
        write_json(out_dir / "quality_report.json", quality_report)
        write_json(out_dir / "cross_table_alignment.json", cross_table_alignment)
        write_json(out_dir / "change_log.json", {"changes": all_changes[:5000], "truncated": len(all_changes) > 5000, "total": len(all_changes)})
        write_json(out_dir / "rules_applied.json", {"rules": rules_applied, "case_rule_entries": data["rule_entries"]})

        write_json(out_dir / "raw_snapshot.json", {"case_path": str(case_path), "files": data["file_meta"]})
        # If output_contract uses file names instead of field names, materialize them too.
        for field in data["contract_fields"]:
            name = str(field).strip().replace("\\", "/")
            if not name or name.startswith("/") or ".." in name.split("/"):
                continue
            low = name.lower()
            target = out_dir / name
            try:
                if low.endswith(".csv") and len(cleaned_tables) == 1:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("w", encoding="utf-8-sig", newline="") as handle:
                        writer = csv.DictWriter(handle, fieldnames=cleaned_tables[0]["columns"], extrasaction="ignore")
                        writer.writeheader()
                        for row in cleaned_tables[0]["rows"]:
                            writer.writerow({key: row.get(key) for key in cleaned_tables[0]["columns"]})
                elif low.endswith(".json"):
                    target.parent.mkdir(parents=True, exist_ok=True)
                    write_json(target, quality_report if "quality" in low or "report" in low else result)
                elif low.endswith(".md"):
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(result.get("summary", "") if isinstance(result.get("summary"), str) else json.dumps(result.get("analysis_result", {}), ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception as exc:
                all_uncertainties.append(f"could not materialize output_contract file {field}: {exc}")
        write_json(work_dir / "case_brief.json", {
            "case_id": data["case_id"], "output_contract_fields": data["contract_fields"],
            "tables": [{"name": t["name"], "rows": len(t["records"])} for t in data["tables"]],
        })
        (work_dir / "run.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")
        print(json.dumps({"status": status, "case_id": data["case_id"], "result": str(out_dir / "result.json"), "tables": [{"name": t["name"], "rows": len(t["rows"])} for t in cleaned_tables], "uncertainty_count": len(all_uncertainties)}, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        log(f"ERROR {exc}\n{traceback.format_exc()}")
        (work_dir / "run.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")
        # honest blocked result, but still echo the contract fields so the
        # downstream reader can see what was required and what failed.
        blocked_contract = {}
        blocked_fields: List[str] = []
        blocked_case_id = case_path.stem
        try:
            blocked_case = read_json(case_path)
            blocked_contract = find_contract(blocked_case) or {}
            blocked_fields = collect_contract_fields(blocked_contract)
            for key in ("case_id", "caseId", "caseID", "id"):
                value = blocked_case.get(key) if isinstance(blocked_case, dict) else None
                if isinstance(value, (str, int, float)) and str(value).strip():
                    blocked_case_id = str(value).strip()
                    break
        except Exception:
            pass
        result = {
            "case_id": blocked_case_id,
            "status": "blocked",
            "error": str(exc),
            "traceback": traceback.format_exc(),
            "output_contract": blocked_contract,
            "contract_values": {field: None for field in blocked_fields},
            "analysis_result": {"tables": {}, "summary": {}},
            "quality_evidence": {},
            "anomaly_notes": [],
            "uncertainty": ["blocked: " + str(exc)],
        }
        for field in blocked_fields:
            result[field] = None
        write_json(out_dir / "result.json", result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2


def cmd_verify(args: argparse.Namespace) -> int:
    case_path = Path(args.case)
    out_dir = Path(args.output)
    checks: List[Dict[str, Any]] = []
    errors: List[str] = []
    try:
        case = read_json(case_path)
        contract = find_contract(case)
        contract_fields = collect_contract_fields(contract)
        result = read_json(out_dir / "result.json")
        quality = read_json(out_dir / "quality_report.json")
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 2
    case_id = result.get("case_id")
    checks.append({"name": "case_id_present", "passed": bool(case_id), "value": case_id})
    if not case_id:
        errors.append("result.json missing case_id")
    for field in contract_fields:
        present = field in result
        checks.append({"name": f"contract_field:{field}", "passed": present, "value": result.get(field) is not None})
        if not present:
            errors.append(f"missing contract field: {field}")
    tables = result.get("analysis_result", {}).get("tables", {})
    for name, payload in tables.items():
        actual_rows = len(payload.get("rows") or [])
        q = quality.get("tables", {}).get(name, {})
        checks.append({"name": f"row_count:{name}", "passed": q.get("rows_out") == actual_rows, "expected": q.get("rows_out"), "actual": actual_rows})
        if q.get("rows_out") != actual_rows:
            errors.append(f"row count mismatch for {name}: report={q.get('rows_out')} actual={actual_rows}")
        # missing counts
        for col, stats in (q.get("missing") or {}).items():
            actual_missing = sum(1 for row in payload.get("rows", []) if row.get(col) is None)
            if stats.get("missing_count") != actual_missing:
                errors.append(f"missing count mismatch for {name}.{col}: report={stats.get('missing_count')} actual={actual_missing}")
                checks.append({"name": f"missing_count:{name}.{col}", "passed": False})
    checks.append({"name": "quality_consistency", "passed": bool(quality.get("consistency_check", {}).get("passed")), "value": quality.get("consistency_check")})
    if not quality.get("consistency_check", {}).get("passed"):
        errors.append("quality report consistency_check failed")
    summary = {"ok": not errors, "checks": checks, "errors": errors}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Scientific data cleaning skill helper")
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect")
    p_inspect.add_argument("--case", required=True)
    p_inspect.add_argument("--task", default=None)
    p_inspect.add_argument("--input", required=True)
    p_inspect.add_argument("--out", required=True)
    p_inspect.set_defaults(func=cmd_inspect)

    p_snap = sub.add_parser("snapshot")
    p_snap.add_argument("--case", required=True)
    p_snap.add_argument("--input", required=True)
    p_snap.add_argument("--out", required=True)
    p_snap.set_defaults(func=cmd_snapshot)

    p_run = sub.add_parser("run")
    p_run.add_argument("--case", required=True)
    p_run.add_argument("--task", default=None)
    p_run.add_argument("--input", required=True)
    p_run.add_argument("--out", required=True)
    p_run.add_argument("--work", required=True)
    p_run.set_defaults(func=cmd_run)

    p_verify = sub.add_parser("verify")
    p_verify.add_argument("--case", required=True)
    p_verify.add_argument("--output", required=True)
    p_verify.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
