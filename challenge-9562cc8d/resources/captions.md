# Caption requirements and template

A figure caption must let a reader understand the figure without the paper body. Every
caption written by the pipeline contains all elements below; check them when reviewing.

## Required elements

1. **Figure number and one-sentence finding** (what is plotted: y by x, for which groups).
2. **Sample sizes**: total n and per-group n.
3. **Error definition**: which quantity the error bars show (SD / SEM / 95% CI), how the CI
   was computed (t-distribution, level 0.95), and what whiskers mean for box plots
   (1.5 x IQR; points beyond plotted individually).
4. **Statistical tests**: test name, statistic, p-value, and any multiplicity correction,
   for every annotated comparison.
5. **Encoding description**: what position, color, and shape encode; palette name and its
   color-vision-deficiency / grayscale property.
6. **Axes and units**: both axis labels with units; a note when the source states no unit;
   a note for log scales or transforms.
7. **Source and provenance**: data file or table, rows used, rows excluded for missingness
   (with the reason), snapshot reference.
8. **Reproducibility**: the exact pipeline version, spec id, and per-element value file
   that allow independent re-computation.

## Template (filled automatically by `render`)

```text
Figure N. <one-sentence finding>.

<chart-type description: what boxes/bars/points/whiskers represent>.

Sample sizes: n = <total> (<group1>=<n1>, ...).

Statistical comparison <a> vs <b>: <test name>, t/U = ..., p = ....

Scale: <linear / y axis logarithmic>.

Axes: x = <label> (<unit or "unitless">), y = <label> (<unit>).

Encoding: position encodes magnitude; color encodes <group column> (Okabe-Ito palette,
distinguishable under color-vision deficiency and grayscale printing).

Source: `<file>` (rows used: n; rows dropped for missing values in plotted columns: k).

Reproducibility: rendered by scientific-figure-pipeline 1.1.0 from figure_specs.json entry
<figure_id>; per-element values in figure_<id>.elements.json; original data snapshot under
/app/work/snapshot/.
```

## Rules for Chinese / special characters

- Caption text files are UTF-8 plain text: Chinese and special characters are safe there.
- In figures themselves, non-ASCII labels require a CJK font. The pipeline detects one at
  render time; when none exists it substitutes ASCII aliases, records the substitution in
  the caption and elements map, and adds a QC warning. Never ship a figure with tofu boxes.
