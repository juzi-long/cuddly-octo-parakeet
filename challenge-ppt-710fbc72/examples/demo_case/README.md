# Minimal demo case (illustrative)

Small end-to-end example with a synthetic 4-slide template and a fake
mini-paper. Run:

```bash
python ../../scripts/make_template.py template.pptx
python ../../scripts/build_deck.py --input . --output ./out --case-id demo-001
```

Expected: `out/deck.pptx` (4 slides, template layouts inherited),
`out/result.json` with `status: ok`, `out/previews/slide-0*.png`.

This is a usage demonstration only; official case results are produced by the
platform from its own fixed cases.
