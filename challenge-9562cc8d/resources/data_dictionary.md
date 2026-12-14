# Reference data dictionary (fallback)

`data_dictionary.json` describes the three classic UCI datasets used by this benchmark:
Concrete Compressive Strength (1030 rows), Iris (150 rows, Bezdek variant), Wine (178 rows).

**How to use it**

1. Always read the case-provided data dictionary first (in `case.json` or `task.md`).
2. Use this file only as fallback or cross-check for column semantics and units.
3. If the case dictionary and this file conflict, the case wins; record the conflict in
   `anomalies`.
4. Units are listed only where the original source states them. Where `unit` is null, the
   axis label omits units and the caption says "units: not specified in the source" —
   never invent a unit.

This file supplies metadata only. It contains no analysis results and must not be used to
pre-fill answers.
