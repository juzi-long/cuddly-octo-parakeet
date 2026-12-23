# scientific-figure-pipeline

A declarative, verifiable pipeline from raw research data to submission-ready scientific
figures. Built for the Agentic Science Playground challenge "科研数据可视化"
(challenge-9562cc8d).

The Agent reads the case, chooses what to plot, and writes one JSON spec file; the pipeline
computes, renders, annotates, exports and verifies everything else:

```
audit -> stats -> suggest -> spec -> render -> qc -> [compare] -> result
```

One command (after the agent writes `figure_specs.json`):

```bash
python3 scripts/pipeline.py all --case /input/case.json --input-dir /input \
  --work /app/work --specs /app/work/figure_specs.json --out /app/output \
  --status complete --task-summary "..." --compare
```

- `SKILL.md` — the skill: workflow, chart-selection rules, budgets, exception handling.
- `scripts/pipeline.py` — the pipeline (numpy + pandas + matplotlib; scipy optional).
- `resources/` — chart rules, caption requirements, export specs, QC checklist, reference
  data dictionary (UCI Concrete / Iris / Wine metadata only, never results), spec schema.
- `examples/minimal_example.md` — minimal end-to-end example (outputs marked as examples).
- `SUBMISSION.md` — submission statement (好任务 / 好作品 / 好效果).

Requirements: Python 3.10+, numpy, pandas, matplotlib (scipy optional). License: MIT.
Version 1.1.0.
