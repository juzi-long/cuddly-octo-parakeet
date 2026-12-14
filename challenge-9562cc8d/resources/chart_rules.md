# Chart selection rules

Decision matrix for choosing a chart type. Rows = data structure; columns = analysis purpose.
The pipeline's `suggest` subcommand applies these rules mechanically; apply the same rules
when you select figures manually. Always state the chosen purpose in the caption.

## Decision matrix

| Data structure | Distribution | Comparison | Relationship | Trend | Composition |
|---|---|---|---|---|---|
| 1 continuous | histogram; box for skew | — | — | — | — |
| continuous vs categorical | — | box (n>=8/group); strip with jitter (n<8); violin when shape matters | — | — | — |
| continuous vs continuous | 2D histogram (many points) | — | scatter (+ OLS line only with r and n stated) | — | — |
| ordered x (time, dose, age) vs continuous | — | — | — | line with markers, x sorted | — |
| 1 categorical | — | — | — | — | bar of counts; pie only when <=6 slices and parts of one whole |

## Hard rules (never)

1. Never draw a pie chart for comparing unordered categories — angles are perceived
   inaccurately; use a horizontal bar chart. Pie is only for part-of-whole with <= 6 slices.
2. Never draw raw continuous values as bars. Bars are reserved for counts and for
   aggregated means — and mean bars must carry error bars with a stated definition.
3. Never draw a continuous time series as parallel bars. Use a line with markers and a
   sorted time axis.
4. Never truncate a bar baseline: the axis must include 0.
5. Never use a log axis when any plotted value is zero or negative; log scales are for
   strictly positive data spanning multiple orders of magnitude, and the caption must say so.
6. Never use dual y-axes. Use faceting (small multiples), an inset, or plot the ratio.
7. Never draw error bars without defining them (SD = spread of the sample; SEM = precision
   of the mean; 95% CI = interval for the mean). State which, in the caption.
8. Never use more than 8 distinct hues; beyond that, facet or lump the smallest categories
   into "other" (and say so).
9. Never use jet/rainbow colormaps. Categories: Okabe-Ito. Sequential: viridis.
   Diverging (correlations): RdBu_r fixed to [-1, 1].
10. Never omit units. If the source gives no unit, the axis label omits it and the caption
    states "units: not specified in the source".
11. Never plot fewer than 2 data points per group without a caution; with n < 3, no error
    bars, and the limitation is recorded.

## Group comparison defaults

- Whiskers: 1.5 x IQR; points beyond plotted individually.
- Errors: default standard deviation (describes sample spread). Use SEM or 95% CI only when
  the purpose is the precision of the mean, and say so.
- Pairwise tests: Welch's t (unequal variances); Mann-Whitney U when normality is implausible
  (Shapiro-Wilk p < 0.05 or |skewness| > 1). Report the test name, the statistic and p in
  the figure annotation and the caption. With > 3 pairs, apply Bonferroni correction and
  state it.
- Sample size: always report n per group in the caption (and under each box when feasible).

## Encoding choices

- Magnitudes: position > length > area/angle. Prefer points, bars, and boxes over bubbles
  and pies; never use area or angle to encode a key comparison.
- Categorical identity: hue (<= 8 levels, Okabe-Ito) or shape (<= 5 levels); combine only
  when categories exceed the palette capacity.
- Faceting: shared axes, fixed order, panel letters a, b, c in reading order.
- Transforms: prefer plotting the raw scale; use log10 only for strictly positive,
  multi-order-of-magnitude data, and label the axis "(log10)".
