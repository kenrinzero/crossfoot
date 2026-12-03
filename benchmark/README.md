# Crossfoot image benchmark pilot

The pilot exports two June 2026 Monthly Treasury Statement units. The EPA slice
shares page 19 with other agencies. Guaranteed Loan Financing Activity spans
pages 31 and 32. Both units belong to the development split.

From the repository root, choose a new directory for the output.

```console
uv run --locked --group benchmark python -m benchmark.pilot scratchpad/june-pilot
```

Each directory under `inputs/` contains the ordered PNG images, instruction,
row labels and column labels for one unit. An extractor receives only those inputs.
`references/` holds byte-for-byte copies of the original units. The manifest
records the source URL and SHA-256, page and region data, image hashes,
renderer packages, corpus revision and tool checkout. A nonempty
`tool_working_tree_changes` records a development run with local edits.

To score a prediction, load its reference JSON and call
`benchmark.scorer.score_unit(reference, prediction)`. A prediction is a
list of entries such as `{"row": 39, "col": 3, "value": "310"}`. Use the
indices printed in the input JSON and omit empty positions. A duplicate
coordinate or malformed entry fails the unit. It contributes zero matches and
all occupied reference positions to the denominator. The returned counts can be
pooled by summing `matches` and `positions` before division.

`controls.json` records synthetic predictions. Copying Schedule E exactly
matches all 187 occupied positions. Replacing the printed 310 with 3,034
matches 186. Its 24 contributing entries sum to 3,034 and the recorded
tolerance is 2,724, so both versions pass the relation.

```console
uv run --locked --group benchmark pytest
```

## FEC popular-vote composites

The FEC exporter writes five full-page images from the held-out 2024 presidential general election results. Pages 2 through 6 repeat the state rows under different candidate headings. Choose composite part `a`, `b`, `c` or `d`.

```console
uv run --locked --group benchmark python -m benchmark.fec scratchpad/fec-pilot --part a
```

`source-audit.json` records each requested row on each page, including rows with only a state label, and compares each ruled cell with its reference coordinate. Differences retain both the printed text and the reference value. An unidentified header or missing or ambiguous row stops the export. This audit checks the reference against the PDF. Model scoring is a separate step.

## HTML units (SEC 10-K and BLS CPI)

The HTML exporter renders vendored `sec-10k` (`table.report`) and `bls-cpi` (`table.regular`) units offline in a pinned headless Chromium build (`chromium_headless_shell-1255`, `Google Chrome for Testing 159.0.8154.6`). External stylesheet and script links in the vendored files are not loaded; a small neutral stylesheet is recorded verbatim in `manifest.json` alongside the browser version, binary hash, selector and snapshot settings.

```console
uv run --locked --group benchmark python -m benchmark.html_export scratchpad/html-pilot --unit sec-10k/msft-fy2025-balance-sheet
```

`source-audit.json` checks header coverage, row coverage, label differences, re-anchored rows, unresolved placements and every occupied or blank cell against the vendored HTML table. Across all 19 HTML units, 18 resolve every row with zero mismatches; `sec-10k/aapl-fy2023-shareholders-equity` resolves all 28 numeric rows and flags two label-only `[Roll Forward]` rows (`r12`, `r22`) as unresolved because the unit JSON orders the per-share dividend rows ahead of those headings while the vendored EDGAR HTML prints the headings first.

## Granite-Docling alignment adapter

The release 1 baseline is IBM Granite-Docling-258M with its table instruction, `Convert table to OTSL.` The model reads one image at a time and receives no row or column labels. `benchmark/granite_adapter.py` therefore places the model's output on the published indices. The adapter is part of the baseline, and a number it misplaces counts as a baseline error. It reads each unit's `input.json` and the raw text saved for each image as `raw/<image name>.txt`. It reads no source document, manifest or reference value.

```console
uv run --locked --group baseline python -m benchmark.granite_adapter --inputs BUNDLE/inputs --bundle RUN
```

`RUN/predictions/<table_id>.json` holds the entries for the scorer. `RUN/alignment/<table_id>.json` records the decoded tables and, for each matched row, the decoded label, its similarity, the decoded slots and the placement rule. The `baseline` dependency group pins `docling-core==2.109.0`, which parses the OTSL markup.

Rows are matched to the requested labels by text, in printed order and across a unit's images. A decoded row can borrow the one or two heading lines printed directly above it, so a wrapped label and a row under a nested heading can still match. A pair needs a similarity of at least 0.72. A short label such as `Other` matches only an identical decoded label, and repeated labels are told apart by order.

Each matched row's cells are then assigned to columns by the first rule that applies:

1. **Complete row.** A number claims a column, and so does a printed blank marker (dots, dashes or `(**)`). A cell the model left empty claims nothing, because the model keeps some blank columns and drops others. When a row has exactly one claim per requested column, the claims take the requested columns in order.
2. **Decoded month headers.** In a table whose requested columns are consecutive months and two fiscal summaries, a row that is not complete keeps its decoded slots. The first slots are the requested months and slots 13 and 14 are the summaries. This rule needs one decoded header row that carries the twelve-month strip and both summary headings.
3. **Decoded physical order.** Any other row keeps its decoded slots in the requested column order.

One cell that spans several slots and holds as many or fewer numbers is read as adjacent cells before these rules apply. A number that lands on no requested column is emitted at an index past the last column, and the scorer counts it as an extra.
