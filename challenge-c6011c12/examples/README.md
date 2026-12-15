# Basic example

This fixture exercises two SVG files, one explicit asset mapping, one style file,
one vocabulary substitution, and a small output contract. It is illustrative and
is not an official test case or a claimed benchmark.

```powershell
python scripts/figure_series.py --input examples/basic --output examples/output
python scripts/verify_series.py --input examples/basic --output examples/output
```
