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
