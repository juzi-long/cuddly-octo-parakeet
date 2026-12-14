# Publication-grade export specifications

Applied automatically by the renderer; the `qc` subcommand verifies each item.

## Formats

- PNG: 300 dpi (verified from the PNG pHYs chunk; >= 299 dpi passes).
- PDF: vector, all fonts embedded (`pdf.fonttype=42`; QC checks for FontFile2 and the
  absence of Type3). Delivered alongside the PNG so the figure can go directly into a
  manuscript (vector) or a report (raster).

## Size and layout

- Width presets: `single` = 89 mm (default; one journal column), `double` = 183 mm,
  `report` = 160 mm. Height defaults to 0.72 x width; override per spec with
  `"size": {"width_mm": ..., "height_mm": ...}`.
- Text at final size: base 9 pt, ticks/legend 8 pt, minimum 7 pt anywhere.
- Line widths >= 0.5 pt; tick marks outward; grid off by default (turn on only when it
  aids reading, with light gray and z-order below data).

## Fonts

- DejaVu Sans as the base Latin font; a CJK font is registered automatically when present
  (Noto Sans CJK / WenQuanYi / Source Han / SimHei / Microsoft YaHei / PingFang).
- If no CJK font exists, non-ASCII figure labels are replaced by ASCII aliases and the
  substitution is recorded; captions remain UTF-8 text files.

## Color

- Categorical: Okabe-Ito 8-color palette (designed to be distinguishable under
  deuteranopia/protanopia and in grayscale printing).
- Sequential: viridis. Diverging (correlation heatmaps): RdBu_r, fixed range [-1, 1].
- No jet/rainbow.

## Determinism

- Rendering is deterministic: the same data + spec produce a byte-identical PNG (fixed
  jitter seed, sorted category order, no timestamps in PNG metadata). `qc` re-renders each
  figure in a scratch directory and compares SHA-256 digests, proving that a rerun on
  another machine yields the same figure.
