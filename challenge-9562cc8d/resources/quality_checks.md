# Quality checks

Two layers: automated checks (run by `pipeline.py qc`) and manual checks (run when image
viewing is available). Fix hard failures by editing the specs and re-rendering.

## Automated (always run)

| # | Check | Failure class |
|---|---|---|
| 1 | PNG exists and dpi >= 299 (parsed from PNG pHYs chunk) | hard |
| 2 | PDF exists; fonts embedded (FontFile2 present, no Type3) | hard |
| 3 | Caption file exists and contains: sample size ("n ="), both axis labels, source, reproducibility note, error-bar definition when errors are drawn | hard |
| 4 | Bar/hbar: value axis includes zero baseline | hard |
| 5 | Pie: <= 6 slices | hard |
| 6 | Log scale/transform: all plotted values strictly positive | hard |
| 7 | Plotted group means recomputed from the source data match the rendered values (tolerance 1e-6 relative) | hard |
| 8 | Missing values in plotted columns are counted and recorded (never silently dropped) | hard |
| 9 | Deterministic re-render: SHA-256 of a fresh render equals the delivered PNG | hard |
| 10 | Groups <= 8 distinct colors; palette is Okabe-Ito | warning |
| 11 | Non-ASCII labels without CJK font are aliased and recorded | warning |
| 12 | Missing rows, outlier counts, unfilled contract fields surfaced | warning |

## Manual (when you can view the figure)

1. Every visual element traces to a source column or a computed statistic — nothing is
   decorative. Check against `figure_<id>.elements.json`.
2. Axis ticks are readable at final size; no overlapping labels; legend does not cover data.
3. Color distinctions survive: simulate grayscale mentally (Okabe-Ito keeps luminance
   order) — no two groups rely on hue alone where lightness differs insufficiently.
4. Panel letters (a, b, c) are present and in reading order for faceted figures.
5. The caption can be read without the body text and states every convention used.
6. The figure answers the case question; no unrelated panels.
