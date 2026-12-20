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

## Model input

`benchmark/text.py` writes the model-facing text for every exporter (`export`, `pilot`, `fec`, `fec_tables`, `html_export`).

- **Instruction.** Every unit gets the same lead sentence, `Transcribe the table shown in the images.`, then its part note if it has one, then its family's output-format sentences. The instruction never names the table, title or period, and no text is copied into it from a unit's `source` fields or `unit_note`.
- **Part notes.** A unit whose images, row labels and column labels equal another unit's gets a short note that uses the words printed on the page, such as `Transcribe only the columns under the heading 2022.` Only the Census A-1, A-6 and B-1 year column groups have one.
- **Label overrides.** A few row and column labels in the unit files carry a remark from the corpus build. `LABEL_OVERRIDES` maps each such exact label to the label the model sees: the remark is removed, or the printed wording is used where the page names the column differently (Table 8 prints `Beginning of This Month` where the units say `Close of Prior Month (This Month open)`). `UNIT_LABEL_OVERRIDES` does the same for one label of one unit, keyed by table id, where the same printed wording is not a remark in every unit (May Table 8 says `Close of Prior Month`). Overrides apply to `rows` and `columns` of `input.json` only. Indices, order and count never change, no override creates a duplicate label, and `references/` stays a byte-for-byte copy of the unit file. The scorer compares by row and column index and never reads labels. A baseline that uses the labels to place its output, such as the Granite-Docling adapter below, is affected by an override.
- **Distinguishability check.** No two units may receive identical input: the same image bytes in the same order, the same row labels, the same column labels and the same instruction. `benchmark.export` runs the check over each bundle it writes, records any such group under `indistinguishable_units` in `manifest.json` and exits with status 1. To check several bundles together, such as FEC and HTML bundles written one unit per call, name them all:

```console
uv run --locked --group benchmark python -m benchmark.text BUNDLE [BUNDLE ...]
```

## Layout rules

A layout rule decides which rows of a unit are located on the printed pages and which parts of those pages are cropped into the images. Each rule is the module docstring of one plug-in in `benchmark/layouts/`; the exporter copies it into the manifest of every bundle it writes. To see which layout handles which unit, add `--list` to a selection, for example `python -m benchmark.export DEST --layout table5 --list`.

| Layout | Covers | Units |
| --- | --- | --- |
| `table1` | Treasury Table 1, Summary of Receipts, Outlays, and the Deficit/Surplus | 4 |
| `table2` | Treasury Table 2, Summary of Budget and Off-Budget Results and Financing | 4 |
| `table3` | Treasury Table 3, Summary of Receipts and Outlays | 12 |
| `table4` | Treasury Table 4, Receipts of the U.S. Government | 7 |
| `table5` | Treasury Table 5, Outlays of the U.S. Government | 197 |
| `table6` | Treasury Table 6, Means of Financing and Schedules A-E | 57 |
| `table7` | Treasury Table 7, Receipts and Outlays by Month | 32 |
| `table8` | Treasury Table 8, Trust Fund Impact on Budget Results and Investment Holdings | 8 |
| `table9` | Treasury Table 9, Summary of Receipts by Source, and Outlays by Function | 4 |
| `census_p60` | Census Income in the United States: 2023, Tables A-1 to A-7 and B-1 to B-5 | 91 |
| `omb` | OMB Budget Appendix account schedules, FY2027 Legislative Branch | 55 (52 export) |

The Treasury counts are the May to August 2026 development units, 325 in all.

`table1`: One full-width band runs from the midpoint above the "Table 1." title line to the midpoint after the lowest requested row. It holds the title, the units line, the header and every requested month, and stops before the footnotes and Table 2, which share the page. Rows are located by value inside the table's printed extent, from its title to the next "Table N." title or the page end. A row with no candidate line or several candidates there is unresolved. A row without numbers is matched by its printed label between its located neighbours.

`table2`: One full-width band runs from the midpoint above the "Table 2." title line to the midpoint after the lowest requested row. It holds the title, the units line, the multi-line header, the "Total On-Budget and Off-Budget Results:" and "Means of Financing:" headings and every requested row, and excludes Table 1 above it. Rows are located as in `table1`. The declared order may differ from the printed order; the band spans all requested lines.

`table3`: Rows are located by their numbers on the pages titled "Table 3.". A row with several candidate lines keeps the one whose printed text starts with the label's tail, or with its trailing qualifier such as "(On-Budget)" when the full label is printed nowhere; otherwise the unit stops. The image keeps the table title and column headers, each requested row and every heading above a row by indentation. Kept lines that sit next to each other form one band, and separate runs become stacked bands bounded by midpoints between printed lines.

`table4`: The `table3` rule, with rows located by their numbers only on the pages titled "Table 4.". The Table 3 summary lines on the preceding page, which print the same net receipts, are never candidates.

`table5`: Each page that holds requested rows gives one image, in page order, built from full-width bands cut at midpoints between printed lines. The first band is the page top through the column headers. The body is read as an outline by printed indentation. The rows band runs from the first to the last requested line on the page and is split where four or more unrequested lines separate two requested rows. Every heading that encloses a requested row is kept, so a distant heading becomes its own band. When the rows continue on the next page, value-less headings left at the foot are kept. The composite capstones (grand sum, grand-total capstone) keep only the header and their requested lines. Rows are placed by value, then by printed label; a label-only row is placed by its label between its neighbours.

`table6`: Every page prints one or two tables, each opening with a "Table 6." title, the units line and the column headings. On each page the image keeps the header from the title above the unit's first row, the printed ancestors of that first row found by indentation, and every line from the first through the last requested row. Runs of kept lines that touch form one band, and separated runs are stacked as header, section heading and rows bands. When the rows continue on the next page, the last band runs to the page bottom and keeps a trailing parent heading. Rows are placed by value. A row with several candidate lines keeps the candidate whose printed label starts with the declared label's last part, ignoring a trailing parenthesis such as "(re-anchored)" when the full text matches nowhere.

For new Table 6 exports, a row missing at the normal line spacing gets a second reading only if its unit, cell and value match a `shifted_line` entry in the [source-check exceptions](../tools/sourcecheck-exceptions.json). The exporter uses the recorded spacing for that row, checks the column positions and includes the shifted digits in the row box. This covers October Schedule E, where the PDF text layer splits `-201` at r21c3. The published dataset build (`benchmark.dataset`) retains the original locator and the recorded failure for that unit.

`table7`: Each requested row is matched on the cited page by printed label suffix, numeric values and column order, and a label may wrap to the next printed line. A receipts unit keeps the full page width from the top through the midpoint after the last requested line. An outlays unit keeps three full-width bands: the title and calendar header, the Outlays heading, and the requested rows with their nested headings. When the rows run on to the next page, the first image also keeps a parent heading left at the foot of its page, and the second keeps that page from the top through the last requested row. When the cited page is itself a continuation page, the header and the "Outlays: - Continued" heading form one band. A label ending in a qualifier such as "(On-Budget)" matches a line that prints only the qualifier when the full label matches nowhere. Parent headings that the page does not print are not required.

`table8`: Both units of Table 8 (activity and investments) use one rule. One full-width band runs from the page top to the midpoint after the lowest requested row. It holds the title, the units line, the multi-line header, the "Trust Receipts, Outlays, and Investments Held:" heading and every requested row with any wrapped label line above it, and stops before the notes. Rows are located as in `table1`. A fund with no securities prints dots in the investment columns but numbers in the activity columns; such a label-only row is matched by its printed label, followed only by numbers or dots, between its located neighbours.

`table9`: One full-width band runs from the page top to the midpoint after the lowest requested row. It holds the title, the units line, the Classification header, the "Receipts", "Social Insurance and Retirement Receipts:" and "Net Outlays" headings and every requested row through the outlays Total, and stops before the note. Rows are located as in `table1`; the two "Total" rows are told apart by their values.

`census_p60`: Rows are located by their numbers on the run of pages around the cited page whose first printed line is the unit's "Table <n>." title, so a row printed in two tables is read only in its own table. A row with several candidates there keeps the one whose printed text starts with its label; otherwise the unit stops. A row whose zero cells the page prints as "Z" and that has no other candidate is placed by its label and its other values between its located neighbours. Each page keeps the full table width and up to three parts: the title block and column headers; the nearest run of text lines above the first requested row, such as a section heading or a wrapped label; and the run from those text lines through the last requested row. Parts that touch form one band. Cuts fall midway between printed lines and respect the page's words, so footnotes and small print stay out. Sideways pages are cut into vertical strips by the same rule, and each strip is turned 90 degrees clockwise.

`omb`: Rows are located inside the unit's own schedule blocks. A block opens at a schedule header line with the unit's account identification code and runs in reading order (left column, right column, page by page) to the next schedule header of any account. A unit whose source table is not a code takes the one account code, among the headers on its cited page and the next, whose blocks hold every requested row; the General Fund Receipt Accounts table uses its code-less year header. A row matches a block line that starts with the row's line code, or with its printed label when it has no line code, and prints exactly the row's values in the three year columns. Rows are assigned in declared order to increasing printed lines. A repeated line code is settled by that order, then by the printed label, and the unit stops unless exactly one assignment remains. For each page column that holds requested rows, only that half page is cropped. Each schedule piece runs from the account title (when printed directly above), the schedule title and the identification-code header, or from the column's first body line when the schedule resumes there without a header, down to the last requested row of the piece. Pieces that touch form one box, and the pieces of one page are stacked in reading order.

### Known limits

- Three OMB units stop with `UnresolvedRows` and are not exported: `budget-appendix-fy2027-leg-aoc-capitol-police-buildings`, `budget-appendix-fy2027-leg-aoc-capitol-visitor-center` and `budget-appendix-fy2027-leg-aoc-judiciary-office-building`. Each declares a row that its own account's printed schedule does not contain, so the exporter refuses rather than guess. The units are unchanged pending a corpus decision.
- Of the 197 Table 5 development units (May–August), 20 repeat the label "Other". Six departmental units per month list rows out of printed order. Only Transportation has both features each month, and all 20 units [keep the "Other" rows in their printed order](../tests/test_benchmark_layout_table5.py). In a [synthetic test with exact August Transportation labels](../tests/test_benchmark_granite_adapter.py), the adapter can place either "Other" row when the other is missing. If the rows between them are also missing, the adapter flags the tie and leaves both positions empty.
- **Stacked bands.** The white gap separates crops. It does not always mean that lines were skipped. Of the 793 joins in the published edition, 768 span an interval on the same reading axis, six join adjacent portions of Treasury Table 7 and 19 move from one OMB column to the other. The gap is eight pixels in every case at 150 dpi. To audit a join, compare adjacent `source_boxes` in PDF points. Use the x axis for sideways Census strips. Rounding the crops outwards can repeat a pixel even when the point boundaries touch. Keep the manifest and skipped text out of model inputs.
- **Census symbols.** The shared instruction leaves the Census P60 conventions implicit. In requested cells, `Z` means zero after rounding, `N` and `X` have no numeric value, and a leading asterisk on an estimate marks significance. Keep the sign and decimal scale. The reference stores 0 for the `Z` in Table A-6. All four printed `X` marks fall outside the requested cells. See the [optional symbol handling](#opt-in-census-symbols).
- **Census years.** A year and its footnote number alone cannot reliably distinguish the 64 rows qualified as legacy, redesigned or updated processing. The same year occurs twice in each such pair. The qualifiers come from notes outside the crop. Removing the qualifiers and sorting by year can silently swap the rows.
- Some continuation pages print no heading that names the section (Census Table A-2 race groups and seven OMB continuation pieces). There the crop shows the table head and only the unit's own rows, so no requested row is ambiguous, but nothing in the model input names the section: neither the instruction nor, on such a page, the image. A check of the exported Census and OMB crops found no requested row label printed at the row-label position more often than the unit requests it.
- Footnote text is outside every crop, while footnote markers printed next to a year or a value stay in the image (Treasury Table 1, Census P60).
- Table 8 images show all nine printed columns, including those of the sibling unit.
- Row and column labels are taken from the unit files, apart from the label overrides. Some labels add a section name in parentheses that the page prints as a heading rather than in the label, such as `Total Treasury Securities (Trust Funds)` or `Other (Individual Income Taxes)`; these tell repeated printed labels apart and are kept.

## Adding a layout

`benchmark/export.py` exports any Treasury unit that a layout plug-in claims. Each page-layout family is one module in `benchmark/layouts/`; every module there is imported automatically, so there is no list to edit. A plug-in defines:

```python
def handles(table_id: str) -> bool        # required; decide from the id string alone
def bands(ctx, page, width, height)       # required; return benchmark.core.Bands(mode, reason, boxes)
def locate(ctx)                           # optional; default benchmark.core.locate_rows
# module docstring (or DESCRIPTION) = the region rule, recorded in the manifest
```

`ctx` is a `benchmark.core.UnitContext`: `table_id`, `doc` (unit JSON), `source`, `rows`, `unit` (a `sourcecheck.Unit`), `lines(page)` (printed lines with `text`, `values` and `box` in points from the top left) and, once rows are located, `located` (`{page: {row: [Line, ...]}}`) and `continues(page)`. `locate` returns that `located` mapping with every requested row exactly once; the exporter checks this. `bands` returns full-width boxes `[0, top, width, bottom]` in points, top to bottom, without overlap. Use `core.divider(lines, i)` for the midpoint above line `i`. The exporter renders one page at a time at 150 dpi and stacks the bands with a four-point white gap.

Reuse rather than copy: `core.locate_rows` (numbers, then label-only rows by their printed text between their located neighbours), `core.locate_value_rows`, `core.find_label_line`, `core.header_and_section_bands` (the pilot's Classification header plus colon-terminated section heading; pass your own section names, header marker or heading pattern), `core.default_section_names`, `core.whole_page` and `core.stack_bands`. `benchmark/layouts/table7.py` is a worked example that overrides `locate`.

Census P60 and OMB units are exported only under `--split census-p60` or `--split omb` (whole family; `--months` is Treasury-only), e.g. `python -m benchmark.export DEST --split omb --units omb/<name>`.
OMB lines are read as sourcecheck reads them: split at the page centre into `line.column` 0 and 1 (`line.wide` when a line crosses the centre). `line.box` is in page coordinates, but right-column token `x0`/`x1` are shifted to the left margin; for page positions use `line.box` or `ctx.words(page)` (cached pdfplumber words: `text, x0, top, x1, bottom, upright`). Never reopen the PDF.
Optional module attributes: `FREE_BOXES = True` lets `bands` return any non-overlapping rectangles (an OMB half-column), and `rotation(ctx, page) -> 0|90|180|270` turns each crop clockwise before stacking (sideways Census pages have `line.rotated`).

Rules:

- A requested row that cannot be placed raises `core.UnresolvedRows` and stops that unit. Never drop or guess a row.
- `whole_page` is a fallback only: `core.whole_page(width, height, reason)` with a reason, as in the pilot rule.
- No two plug-ins may claim the same id; discovery fails if they do. The June pilot units fall back to the built-in pilot rule only while no plug-in claims them. A plug-in that claims them must reproduce `tests/test_benchmark_export.py`'s pilot hashes.
- Exports are byte-reproducible: the same checkout and `uv.lock` give identical PNG and `input.json` bytes. Use no clocks, randomness or unordered iteration in band decisions. Export twice and compare before you report.
- Held-out months `2026-09` and `2026-10` are never exported, rendered or opened during layout work. The CLI refuses them unless `--split held-out` is named; do not name it.

Create only: `benchmark/layouts/<name>.py`, `tests/test_benchmark_layout_<name>.py` (see `tests/test_benchmark_layout_table7.py`) and a scratch folder `scratchpad/export-2026-12-09/<name>/`. Do not edit `benchmark/core.py`, `export.py`, `regions.py`, `pilot.py`, `layouts/__init__.py`, another layout, another test file or this README. If the core needs a change, report it instead.

```console
uv run --locked --group benchmark --group baseline python -m benchmark.export DEST --units treasury-mts/2026-07-table7-receipts-detail
uv run --locked --group benchmark --group baseline python -m benchmark.export DEST --layout table7 --months 2026-05 --keep-going
uv run --locked --group benchmark --group baseline python -m benchmark.export DEST --layout table7 --list
```

`DEST` must be new. Each unit gets `inputs/<table_id>/` (PNGs and `input.json`) and `references/<table_id>.cells.json`; `manifest.json` records the layout, source ledger row, regions (`mode`, `source_boxes`, `row_boxes_pt`, image hashes), `failed_units` and `indistinguishable_units` (see Model input). `--keep-going` records a failed unit and continues; the exit status is then 1, as it is when any units cannot be told apart. Inspect each image: the column headers, the section heading and every requested row must be visible and uncut.

## Single-page FEC tables

Use `benchmark.fec_tables` for the seven held-out tables on PDF pages 1–6. The first command writes all seven bundles into a new directory. The second writes a single bundle directly to its destination.

```console
uv run --locked --group benchmark python -m benchmark.fec_tables scratchpad/fec-tables --all
uv run --locked --group benchmark python -m benchmark.fec_tables scratchpad/fec-3b --unit fec/2024-presidential-general-popular-block-3b
```

Each ID starts with `fec/2024-presidential-general-` and ends with the folder name below. Each input contains one full page at 150 dpi. Its JSON lists only the requested row and column labels. Source column numbers start at 1 after the STATE stub.

| Folder | PDF page | Requested source columns | Figures | Printed blanks |
| --- | ---: | --- | ---: | ---: |
| `electoral` | 1 | 1–3 and the line below the table | 108 | 49 |
| `popular-block-1` | 2 | 1–5 | 75 | 190 |
| `popular-block-2` | 3 | 1–6 | 107 | 211 |
| `popular-block-3a` | 4 | 1–3 | 63 | 96 |
| `popular-block-3b` | 4 | 4–6 | 78 | 81 |
| `popular-block-4` | 5 | 1–5 | 79 | 186 |
| `popular-block-5` | 6 | 1–5 | 125 | 140 |

The exporter checks the printed headings and row order before comparing every requested figure and blank to the reference. It keeps rows with only a state label, distinguishes a printed zero percentage from a blank, and assigns the electoral threshold sentence to column 1 of the last row. That sentence has no candidate cells. Each `source-audit.json` records the printed column positions, row boxes and audit counts. A mismatch stops the export before it creates the destination.

**Page 4 and alignment.** Blocks 3a and 3b share the image. Each uses local columns 1–3 under different headings. An extractor must select the requested headings before assigning values. On 20 state rows, exactly three figures span both halves. Given those printed slots, the frozen adapter's [complete-row rule](#columns) would assign all three figures to either half. This is a placement check on the source layout. No model predictions were used. See the [opt-in adapter for column subsets](#opt-in-adapter-for-column-subsets) for separate runs.

The single-page command leaves the four composites, the published dataset build and the frozen scores unchanged. Any evaluation of these seven inputs needs its own baseline record.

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

`RUN/predictions/<table_id>.json` holds the entries for the scorer. `RUN/alignment/<table_id>.json` records the adapter revision (6), the decoded tables with the column run found from their headings, and, for each matched row, the decoded label, its similarity, the kind of label evidence, the matching pass, the decoded slots and the placement rule. Requested rows left empty because the evidence was ambiguous are listed with the competing rows. The `baseline` dependency group pins `docling-core==2.109.0`, which parses the OTSL markup.

Where two positions fit a figure equally well the adapter leaves the position empty and records why, because a wrong figure costs more than a missing one. It does not otherwise prove that a placement is right: the rules below can still place a figure wrongly, as the known limits at the end of this section describe.

### Opt-in adapter for column subsets

Use `benchmark.granite_subset` when one image shows a single flat table and the request covers a consecutive subset of its columns. For example, after exporting [the FEC tables](#single-page-fec-tables), blocks 3a and 3b can be aligned together. Supply a directory of independently obtained OTSL text files named after the image stems, with a `.txt` extension. Choose a new output directory.

```console
uv run --locked --group baseline python -m benchmark.granite_subset --inputs scratchpad/fec-tables/popular-block-3a/inputs scratchpad/fec-tables/popular-block-3b/inputs --raw-dir RAW --bundle NEW_RUN
```

The command reads only the model-facing JSON and raw text. It writes scorer entries under `predictions/` and placement evidence under `alignment/`. Each record of the alignment names revision `subset-1` and includes hashes for the input, raw text and both adapter modules. The published baseline continues to use revision 6.

The subset adapter selects columns by heading before placing any values. The one heading row must name all data columns distinctly. Each requested heading must match exactly after ignoring case and whitespace differences. For example, if the request selects columns 4–6 and a row has numbers only in slots 2, 5 and 6, only slots 5 and 6 survive. They take the second and third requested indices.

The adapter checks the original count of cell tags because the parser pads short rows. It skips rows with missing slots, merged cells or conflicting row labels. A new header ends the usable grid. An ambiguous table or header produces an empty list with a reason, while an unparseable response produces `null`. In a row named Percentage, a numeric value loses its trailing percent sign and keeps its printed scale.

This mode depends on the decoded positions. An output that moves a number while retaining the same number of slots can still put it in the wrong column. The [synthetic tests](../tests/test_benchmark_granite_subset.py) exercise every six-column presence pattern on both halves without model output.

### Opt-in Census symbols

For a separate experiment on Census P60 income tables, supply the exported input directory and a directory of original OTSL files named after the image stems, with a `.txt` extension. Choose a new run directory.

```console
uv run --locked --group baseline python -m benchmark.granite_census --inputs CENSUS/inputs --raw-dir RAW --bundle NEW_RUN
```

Revision `census-symbols-1` runs revision 6 first. It keeps the row matches and column positions, then checks each candidate against the original cell text. A single leading star on a valid amount is removed. A minus or en dash immediately following the star keeps its negative sign. A literal `Z` becomes `0`. A literal `N` or `X` leaves its own slot empty. Other tokens retain their original interpretation.

The [symbol checks](../tests/test_benchmark_granite_census.py) require a directly matched row in printed order, complete leading slots and a single closed table on that image. They skip ambiguous or qualified years, linked cells and detected column conflicts. No year labels are rewritten. The checks cannot establish whether a decoder put a figure in the right slot.

The command writes scorer entries under `predictions/` and evidence under `alignment/`. Each `symbol_changes` record contains the coordinate, raw token, original value and replacement (`null` for omission). The alignment records include both adapter hashes. This is a retrospective experiment on a previously examined test family. The published results still use revision 6 alone.

### Rows

Rows are matched to the requested labels by text across a unit's images. Labels and headings are compared by similarity, not by exact text: a pair needs a similarity of at least 0.72 (the mean of a word-overlap score and a character-sequence ratio), so a misread or reworded label can still match. A short label such as `Other` matches only an identical decoded label. A pair can rest on either of two kinds of evidence:

- **Label.** The requested label, or its part after the last colon, is compared with the decoded label alone and with the decoded label joined to the one or two lines printed directly above it, so a wrapped label can match. A decoded label that is wholly in parentheses, such as `(On-Budget)`, is also read together with the label of the nearest body row above it, but only when no label-only line comes between them, and that combined name counts only when it equals the requested label (or the last segment of a path label) exactly.
- **Heading path.** A requested label written as a path (`A / B` or `A: B`) matches a decoded row whose label is the last segment when every earlier segment is printed, in order, as a label-only line anywhere above the row in the same table. Any decoded line that has a label and no figures counts as such a heading line. This lets every row under a heading match, not only the first. Such a match scores slightly higher (0.05) than an equally similar match without headings.

Matching runs in passes. The first pass keeps the printed order: requested rows and decoded rows are paired in order, and repeated labels are told apart by that order. Each later pass repeats the same in-order matching among the requested and decoded rows still left over, until a pass adds nothing. This lets a block of rows that the unit lists in a different order from the page, such as a continued section listed first, still match. Out of printed order the neighbouring rows no longer support a match, so a later pass accepts only a requested label equal to a decoded label (alone or joined to the lines above it), equal to the combined name of a parenthesized row, or a heading-path match; a merely similar label is left empty.

After each pass a match is dropped as ambiguous when, in the stretch between its neighbouring matches, another unused decoded row fits the requested label as well, or another unmatched requested row fits the decoded row as well. The requested rows involved take no part in later passes.

### Columns

Each matched row's cells are then assigned to columns. A number claims a column, and so does a printed blank marker (dots, dashes or `(**)`). A cell the model left empty claims nothing, because the model keeps some blank columns and drops others. One cell that spans several slots and holds as many or fewer numbers is read as adjacent cells. The first rule that applies places the row:

1. **Complete row.** When a row has exactly one claim per requested column, the claims take the requested columns in order.
2. **Decoded month headers.** In a table whose requested columns are consecutive months and two fiscal summaries, a row that is not complete keeps its decoded slots. The first slots are the requested months and slots 13 and 14 are the summaries. This rule needs one decoded header row that carries the twelve-month strip and both summary headings.
3. **Decoded column headings.** The requested columns are looked for as one run of adjacent decoded slots. A run fits when each requested column's label contains every word of the lowest decoded heading over its slot; a heading word of three or more letters that begins a label word also counts. Header cells that span every data column, and cells whose text is leaked OTSL markup, are ignored. When the run at slot 1 does not fit, a later run is considered only if its headings share no word with the headings over the first slots, because a dropped or merged heading cell shifts the same words sideways. Here and in rule 4, a word and an abbreviation of it of three or more letters count as the same word, and common words such as `of` and `this` count like any other. Several fitting runs are told apart by the group headings printed above them: the run in which most requested labels contain the words of a group heading is taken when no other run ties with it; otherwise no run is taken. The figures in the run's slots take the requested columns in order, and figures in other slots, which belong to printed columns the unit did not request, are not emitted.
4. **Headings contradict physical order.** When no run is taken, the headings over the first slots share no word with any requested label, and some requested label does confirm a heading further right, a row that is not complete is left empty.
5. **Decoded physical order.** Any other row keeps its decoded slots in the requested column order. A number that lands on no requested column is emitted at an index past the last column, and the scorer counts it as an extra.

### Damaged output

A table whose cells extend past the row count Docling reports is read on a grid sized by its cells. A table that still fails to parse is recorded and skipped. An image whose processing fails for any reason is skipped and recorded in its alignment entry; the unit's other tables and images are still used.

### Known limits

- **A dropped row whose leaf label reappears in the next section.** When the model drops a row such as `A / Other` and the next section's first row is also `Other`, the heading-path rule accepts the later row, because its heading may be printed anywhere above it. The figures of the wrong section are placed.
- **A colon tail when the true row is missing.** A requested label `A: Other` is also compared through its part after the colon. If the true row is missing, an unrelated `Other` row can match it.
- **A single requested column whose heading cell is dropped.** With one requested column there is no run of headings to check, so when the model drops a heading cell and a neighbouring figure takes its slot, the wrong figure is placed.
- **The complete-row rule ignores headings.** A row with exactly one figure per requested column is placed in order even when the decoded headings show those figures belong to other columns.
- **A later column group that the group headings do not single out.** When the requested group's heading is dropped, merged, misread or paraphrased, when two runs confirm equally, or when a group heading is shifted, no run is taken. The figures of the first column group are then placed in physical order. This is the largest remaining class of wrong figures.
- **A later column group whose sub-headings repeat the first group's words.** A unit that requests only a later group, such as only the balance columns of a table that also prints transaction columns, has its run set aside when its sub-headings share a word with the first group's, and the row is placed in physical order.
- **Wrapped rows are not re-joined.** A row the model splits across two lines keeps only the line that matches; the figures on the other line are lost.
- **Heading path scope.** A heading counts for every row below it in the same table, not only for the rows up to the next heading at the same level. This is an accepted risk: on the development set, limiting the scope to the nearest heading lost 23 correct figures and removed no wrong one.

## Baseline results

The baseline was frozen on 2026-12-09 and run once on the validation split and once on the test splits. [results/granite-docling-258m](results/granite-docling-258m/README.md) holds the full results, the rules fixed before each run, the raw model output for every image and the predictions. Accuracy is exact matches divided by positions, where a position holds a reference number or a predicted one.

| Split | Units | Positions | Matches | Accuracy |
| --- | ---: | ---: | ---: | ---: |
| Treasury September (validation) | 80 | 8,363 | 6,673 | 79.8% |
| Treasury October | 80 | 6,957 | 5,271 | 75.8% |
| Census P60 | 91 | 10,932 | 2,381 | 21.8% |
| OMB | 55 | 4,081 | 1,179 | 28.9% |
| SEC 10-K | 12 | 597 | 393 | 65.8% |
| BLS CPI | 7 | 658 | 640 | 97.3% |
| FEC | 11 | 1,136 | 0 | 0.0% |
| **Test total** | 256 | 24,361 | 9,864 | 40.5% |

`benchmark/rescore.py` recounts these figures from the saved predictions and the corpus, on CPU. It scores every expected unit: a unit without a prediction keeps all its reference cells in the count, as missing.

```console
uv run --locked python -m benchmark.rescore benchmark/results/granite-docling-258m/validation benchmark/results/granite-docling-258m/test
```

## Hugging Face dataset build

One command builds the Hugging Face dataset in a local folder. It uploads nothing.

```console
uv run --locked --group benchmark --group baseline python -m benchmark.dataset scratchpad/hub-dataset
```

The command first checks that `reconcile.py`, `schema/`, `tables/` and `sources/` equal the pinned corpus commit and stops if they do not. It then writes the published edition's bundles to `scratchpad/hub-dataset/bundles/`, builds one record per unit (661) and one record per baseline prediction (336), runs the acceptance checks and writes:

- `repo/`, the folder that would be uploaded: `README.md` (the Dataset Card), `data/<split>-00000-of-00001.parquet` for `development`, `validation` and `test`, `predictions/granite-docling-258m/<split>-00000-of-00001.parquet` for `validation` and `test`, and `manifest.json` (commits, package versions, every unit with the SHA-256 of its source, images and unit file, and every file's SHA-256);
- `checks.json`, the full report of the checks. If a check fails, the command stops with the problems and writes no `repo/`.

The export needs the pinned browser for the 19 HTML units (see [HTML units](#html-units-sec-10-k-and-bls-cpi)). The published edition preserves four export failures and excludes the seven [single-page FEC tables](#single-page-fec-tables) from image generation. All eleven records retain their original missing-image status. The export takes about three minutes; everything after it takes about ten seconds. The output folder must not hold a `repo/` folder. The files of `repo/` are written into `.repo-incomplete/` first and renamed at the end, so a stopped run leaves no half-written `repo/`. Building twice from the same checkout gives the same bytes.

To rebuild only the later stages from the images already exported, remove `repo/` and name `--reuse-bundles`:

```console
uv run --locked --group benchmark --group baseline python -m benchmark.dataset scratchpad/hub-dataset --reuse-bundles
```

`--dataset-revision REV` writes the Hub revision that holds the inputs into every prediction record. Leave it out for a local build; it is set only at publication.

Build the files for publication from a clean checkout: commit the build code first and build again. The card then names one commit, and `manifest.json` lists no uncommitted change. A build from a checkout with uncommitted changes says so in the card's "Provenance" section.
