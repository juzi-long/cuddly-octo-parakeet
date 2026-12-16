#!/usr/bin/env python3
"""Render a self-contained bilingual fixture and a visible revision."""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in (
        Path("C:/Windows/Fonts/segoeui.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ):
        if path.exists():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def draw(revised: bool) -> Image.Image:
    image = Image.new("RGB", (560, 220), "#FFFFFF")
    painter = ImageDraw.Draw(image)
    painter.rounded_rectangle((30, 36, 205, 112), radius=14, fill="#EAF1FF", outline="#34558B", width=3)
    painter.rounded_rectangle((335, 36, 515, 112), radius=14, fill="#EAF1FF", outline="#34558B", width=3)
    painter.line((205, 74, 335, 74), fill="#34558B", width=4)
    painter.polygon([(335, 74), (322, 66), (322, 82)], fill="#34558B")
    if revised:
        painter.text((70, 62), "对照组", fill="#172033", font=font(15), anchor="mm")
        painter.text((70, 85), "Control group", fill="#172033", font=font(10), anchor="mm")
        painter.text((390, 62), "处理组", fill="#172033", font=font(15), anchor="mm")
        painter.text((390, 85), "Treatment group", fill="#172033", font=font(9), anchor="mm")
    else:
        painter.text((74, 68), "Ctrl", fill="#172033", font=font(18), anchor="lm")
        painter.text((376, 68), "Treat", fill="#172033", font=font(18), anchor="lm")
    return image


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--revised", action="store_true")
    args = parser.parse_args()
    output = args.out.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    draw(args.revised).save(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
