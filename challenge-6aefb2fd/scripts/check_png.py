#!/usr/bin/env python3
"""Reject blank or near-blank PNG figures without requiring Pillow."""

from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path


def read_png(path: Path) -> tuple[int, int, bytes]:
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    offset = 8
    width = height = None
    compressed = bytearray()
    while offset < len(data):
        length = struct.unpack(">I", data[offset:offset + 4])[0]
        kind = data[offset + 4:offset + 8]
        payload = data[offset + 8:offset + 8 + length]
        offset += 12 + length
        if kind == b"IHDR":
            width, height, bit_depth, color_type, *_ = struct.unpack(">IIBBBBB", payload)
            if bit_depth != 8 or color_type not in (2, 6):
                raise ValueError(f"unsupported PNG bit depth/color type: {bit_depth}/{color_type}")
        elif kind == b"IDAT":
            compressed.extend(payload)
        elif kind == b"IEND":
            break
    if width is None or height is None:
        raise ValueError("missing IHDR")
    return width, height, zlib.decompress(bytes(compressed))


def channel_count(color_type: int) -> int:
    return 3 if color_type == 2 else 4


def check(path: Path) -> dict[str, object]:
    data = path.read_bytes()
    offset = 8
    width = height = color_type = None
    compressed = bytearray()
    while offset < len(data):
        length = struct.unpack(">I", data[offset:offset + 4])[0]
        kind = data[offset + 4:offset + 8]
        payload = data[offset + 8:offset + 8 + length]
        offset += 12 + length
        if kind == b"IHDR":
            width, height, bit_depth, color_type, *_ = struct.unpack(">IIBBBBB", payload)
        elif kind == b"IDAT":
            compressed.extend(payload)
        elif kind == b"IEND":
            break
    channels = channel_count(color_type)
    stride = width * channels
    raw = zlib.decompress(bytes(compressed))
    previous = bytearray(stride)
    colors = set()
    for row in range(height):
        start = row * (stride + 1)
        filter_type = raw[start]
        scan = bytearray(raw[start + 1:start + 1 + stride])
        for i in range(stride):
            left = scan[i - channels] if i >= channels else 0
            up = previous[i]
            upper_left = previous[i - channels] if i >= channels else 0
            if filter_type == 1:
                scan[i] = (scan[i] + left) & 255
            elif filter_type == 2:
                scan[i] = (scan[i] + up) & 255
            elif filter_type == 3:
                scan[i] = (scan[i] + ((left + up) // 2)) & 255
            elif filter_type == 4:
                p = left + up - upper_left
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - upper_left)
                prediction = left if pa <= pb and pa <= pc else up if pb <= pc else upper_left
                scan[i] = (scan[i] + prediction) & 255
            elif filter_type != 0:
                raise ValueError(f"unsupported filter {filter_type}")
        for i in range(0, stride, channels):
            colors.add(bytes(scan[i:i + channels]))
        previous = scan
    return {"path": str(path), "width": width, "height": height, "distinct_rgb_colors_sampled": len(colors), "nonblank": len(colors) > 2}


def main() -> int:
    failed = False
    for name in sys.argv[1:]:
        try:
            report = check(Path(name))
        except Exception as exc:
            report = {"path": name, "nonblank": False, "error": str(exc)}
        print(report)
        failed |= not report.get("nonblank")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
