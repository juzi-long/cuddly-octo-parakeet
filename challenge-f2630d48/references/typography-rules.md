# Typography Rules

These are conservative defaults. Explicit case font rules override them.

## Fitting a label without losing text

Apply in this order:

1. Keep the original font family, weight and color when they fit.
2. Use adjacent empty space, but do not cross arrows, data marks, object edges or
   another label.
3. Reduce the font size only down to the case minimum, otherwise 80% of the
   original label size.
4. Wrap at a semantic boundary: between a phrase and a unit, before a parenthetical,
   or between the Chinese and English lines in bilingual mode.
5. Keep a number with its unit. Keep a symbol with its variable name.
6. If bilingual text does not fit as two lines, use the case-required stacking or
   place the Chinese line above the English line. Do not concatenate them.

Never delete a qualifier, abbreviate without authorization, or move a target label
far from its object just to fit.

## Scientific text

Preserve capitalization, digits, punctuation, units, percent signs, ratios, Greek
letters, superscripts and subscripts. Distinguish hyphen-minus from a mathematical
minus where the case requires it. Preserve spaces inside multiword terms and unit
expressions; normalize only for comparison, not in the rendered output.

## Bilingual layout

Prefer a compact, consistent hierarchy: Chinese on the first line and English on
the second when both are explicitly supplied. Use the grammatical order requested
by the case if different. If the table gives a single combined pair, render that
pair literally.

## Visual checks

Inspect at full resolution and at display scale. Check line breaks, glyph clipping,
overlap with arrows or marks, label-to-object proximity, right-edge overflow, and
font weight consistency. A clean image is not sufficient evidence that text is
accurate; compare the exact expected strings.
