# Figure spec schema

`figure_specs.json` has the shape `{"figures": [spec, ...]}`. One spec per figure.

```json
{
  "figure_id": "fig1",
  "chart": "box",
  "data": "iris::iris",
  "x": {"column": "species", "label": "Species", "unit": null},
  "y": {"column": "petal_length", "label": "Petal length", "unit": "cm"},
  "groups": null,
  "errors": "sd",
  "scale": {"x": "linear", "y": "linear"},
  "xlim": null,
  "ylim": null,
  "transform": null,
  "palette": "okabe-ito",
  "facet": null,
  "annotations": [
    {"type": "sig", "pair": ["Iris-setosa", "Iris-versicolor"], "p": 0.0001, "method": "Welch's t-test"}
  ],
  "trend": null,
  "bins": null,
  "caption_summary": "Petal length differs across Iris species",
  "size": "single",
  "stats_note": null
}
```

## Field reference

| Field | Required | Values / meaning |
|---|---|---|
| `figure_id` | yes | unique id; outputs are named `figure_<id>.*` |
| `chart` | yes | `scatter`, `line`, `bar`, `hbar`, `box`, `violin`, `strip`, `hist`, `pie`, `heatmap` |
| `data` | yes | source name from `audit_report.md` (file stem, `stem[sheet]`, or `stem::table`) |
| `x` | yes | `{"column", "label", "unit"}` — unit is `null` when the source gives none |
| `y` | for scatter/line/box/violin/strip | same object; optional for `bar`/`hbar` (means when given, counts when omitted), unused by `hist`/`pie`/`heatmap` |
| `groups` | no | `{"column", "label", "unit"}`; colors encode group (<= 8 levels) |
| `errors` | no | `sd` (default), `sem`, `ci95`; definition printed in the caption |
| `scale` | no | `{"x": "linear"/"log", "y": ...}`; log requires strictly positive data |
| `xlim`/`ylim` | no | `[lo, hi]`; bar charts must include 0 in the value axis |
| `transform` | no | `"log10"` transforms y before plotting; label gains "(log10)" |
| `palette` | no | `"okabe-ito"` (only built-in palette) |
| `facet` | no | `{"column", "columns": int}`; small multiples, panel letters a, b, c |
| `annotations` | no | `{"type": "sig", "pair": [a, b], "p", "method"}` draws the bracket and p text |
| `trend` | no | `"ols"` (scatter only); prints equation + r + n |
| `bins` | no | histogram bin count or numpy bins keyword (default `auto`) |
| `caption_summary` | no | one-sentence finding for the caption |
| `size` | no | `"single"` (89 mm, default) / `"double"` (183 mm) / `"report"` (160 mm) / `{"width_mm": w, "height_mm": h}` |
| `stats_note` | no | e.g. `"whiskers = 1.5 x IQR; boxes = quartiles"` |

## Rules enforced at render time

- `bar`/`hbar` without a zero baseline in the value axis fails (hard error).
- `pie` with more than 6 slices fails.
- `log` scale or `log10` transform with non-positive values fails.
- More than 8 group levels produces a warning; levels beyond the palette are dropped from
  coloring and the warning is recorded.
- Missing values in plotted columns are excluded for that figure only and counted in the
  caption and elements map.
