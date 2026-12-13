"""The Dataset Card (README.md of the Hugging Face repository) from computed numbers.

Plain data in, Markdown text out. Nothing here reads a file, so the card can be
tested on small hand-made inputs. Every count in the card comes from the
arguments; the only numbers written into the text below are definitions (such
as 150 dpi, read from the records too) and names.

    units = units_summary(unit_records)
    text = render(units, results, checks_report, provenance, files)

``results`` holds ``summary`` (predictions.summary over all prediction records),
``summary_with_images`` (the same over records whose unit was exported),
``statuses`` (prediction status -> count) and ``baseline`` (manifest.baseline_facts()).
"""

from __future__ import annotations

import json
from decimal import ROUND_HALF_UP, Decimal

from benchmark.scorer import score_unit

from .checks import EPA_PART, EPA_WHOLE, MIN_NOTE_CHARS

REPO = "kenrinzero/crossfoot"
GITHUB = "https://github.com/kenrinzero/crossfoot"
WINDOWS_CI_COMMIT = "e36395362c67f3d174c1cf2f2fceafc51c704a58"
LINUX_CI_COMMIT = "c30d7fc054e48ef028808391e0ee9bdfb63c0157"
MODEL_INPUT = ("input_images", "input_instruction", "input_rows", "input_columns")
EXAMPLE_ID = "treasury-mts/2026-06-table6-schedule-b"

PARTITION_LABELS = {
    "treasury-2026-05": "Treasury May", "treasury-2026-06": "Treasury June",
    "treasury-2026-07": "Treasury July", "treasury-2026-08": "Treasury August",
    "treasury-2026-09": "Treasury September (validation)", "treasury-2026-10": "Treasury October",
    "census-p60": "Census P60", "omb": "OMB", "sec-10k": "SEC 10-K", "bls-cpi": "BLS CPI", "fec": "FEC",
}
PARTITION_SOURCES = {
    "treasury-2026-05": "Monthly Treasury Statement, May 2026",
    "treasury-2026-06": "Monthly Treasury Statement, June 2026",
    "treasury-2026-07": "Monthly Treasury Statement, July 2026",
    "treasury-2026-08": "Monthly Treasury Statement, August 2026",
    "treasury-2026-09": "Monthly Treasury Statement, September 2026 (final statement of fiscal year 2026)",
    "treasury-2026-10": "Monthly Treasury Statement, October 2026 (first month of fiscal year 2027)",
    "census-p60": "Census P60-282, Income in the United States: 2023, appendix tables",
    "omb": "OMB Budget Appendix, fiscal year 2027, Legislative Branch",
    "sec-10k": "Form 10-K statements of Apple (fiscal 2023) and Microsoft (fiscal 2025)",
    "bls-cpi": "BLS CPI relative importance of components, December 2024",
    "fec": "FEC official 2024 presidential general election results",
}
SPLIT_USE = {
    "development": "development and any training",
    "validation": "validation, the one check before the baseline was frozen",
    "test": "test: a later month of the same statement and five publications never used in development",
}

# One line per unit-record column, in three groups.
COLUMN_GROUPS = (
    ("Model input (the only columns a model may see)", (
        ("input_images", "the page images in reading order, as PNG, under neutral file names "
                         "(an empty list for the units without images)"),
        ("input_instruction", "the instruction text given with the images (null for units without images)"),
        ("input_rows", "the requested rows in order, each with its index and label (null for units without images)"),
        ("input_columns", "the requested columns in order, each with its index and label (null for units without images)"),
    )),
    ("Provenance", (
        ("table_id", "stable id of the unit, `<family>/<name>`"),
        ("family", "publication family, such as `treasury-mts` or `census-p60`"),
        ("split", "`development`, `validation` or `test`"),
        ("partition", "Treasury statement month or family; one row of the results table"),
        ("statement_month", "`YYYY-MM` of a Treasury statement, else empty"),
        ("period", "the period the unit file names for its table"),
        ("source_path", "the source document's path in the GitHub repository"),
        ("source_url", "where the source document was downloaded from"),
        ("source_sha256", "SHA-256 of the source document"),
        ("source_bytes", "size of the source document"),
        ("source_rights", "reuse terms of the source document"),
        ("source_page", "the one page the unit file cites (PDF units), else empty"),
        ("source_table", "the table name in the unit file"),
        ("source_title", "the table title in the unit file, if any"),
        ("corpus_commit", "the corpus commit the unit comes from"),
        ("export_status", "`exported`, `export_failed` or `no_exporter`"),
        ("export_failure", "the exporter's message when there are no images"),
        ("exporter", "the program that made the images"),
        ("layout", "the layout rule that cut the regions (PDF units)"),
        ("export_input_sha256", "SHA-256 of the exporter's input file for the unit"),
        ("regions", "one entry per image, in the order of `input_images`: the exporter's file name, SHA-256, "
                    "size, page, mode, dpi and the exporter's full region record"),
        ("render_json", "the rendering settings and region rule of the unit's images, as JSON text"),
    )),
    ("Answers (never model input)", (
        ("reference_cells", "every reference number: id, row, column, decimal string, role, unit and reason"),
        ("reference_relations", "the sums and percent closures: operands, target, recorded and applied tolerance"),
        ("reference_unit_note", "the unit file's note"),
        ("reference_unit_json", "the unit file itself, byte for byte as UTF-8 text"),
        ("reference_unit_sha256", "SHA-256 of the unit file"),
        ("n_rows", "number of rows"),
        ("n_columns", "number of columns"),
        ("n_cells", "number of reference cells"),
        ("n_relations", "number of relations"),
        ("n_standalone_cells", "number of cells that take part in no relation"),
        ("sourcecheck_exceptions_json", "the unit's entries in the source check's list of exceptions, as JSON text"),
    )),
)


# --------------------------------------------------------------------------
# plain numbers
# --------------------------------------------------------------------------


def num(value: int) -> str:
    return f"{value:,}"


def pct(part: int, whole: int) -> str:
    """Share with one decimal, rounded half up; N/A for an empty denominator."""
    if not whole:
        return "N/A"
    share = (Decimal(100) * part / whole).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return f"{share}%"


def mib(size: int) -> str:
    return f"{(Decimal(size) / 1048576).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)} MiB"


def short_reason(table_id: str, message: str) -> str:
    """The exporter's message without the error class and unit id it repeats."""
    marker = f"{table_id}: "
    return message.split(marker, 1)[1] if marker in message else message


# --------------------------------------------------------------------------
# summary of the unit records
# --------------------------------------------------------------------------


def units_summary(records) -> dict:
    """The card's counts and one development example (images are only counted)."""
    example = None
    splits, partitions, without, families = {}, {}, [], {}
    documents, exceptions = set(), {}
    totals = {"cells": 0, "standalone": 0, "relations": 0, "sums": 0, "percent_closures": 0,
              "units_without_relations": 0, "images": 0}
    replaced = {"units": 0, "labels": 0}
    html_units, browsers, dpis, fec_images, exporters = 0, set(), set(), {}, {}
    pdf_packages: dict[str, set[str]] = {"pypdfium2": set(), "pillow": set()}
    for record in records:
        table_id, split, partition = record["table_id"], record["split"], record["partition"]
        has_images = record["export_status"] == "exported"
        images = len(record["input_images"] or [])
        s = splits.setdefault(split, {"units": 0, "with_images": 0})
        p = partitions.setdefault(partition, {"split": split, "units": 0, "with_images": 0, "documents": set()})
        f = families.setdefault(record["family"], {"units": 0, "cells": 0})
        for row in (s, p):
            row["units"] += 1
            row["with_images"] += has_images
        p["documents"].add(record["source_path"])
        documents.add(record["source_path"])
        f["units"] += 1
        f["cells"] += record["n_cells"]
        totals["cells"] += record["n_cells"]
        totals["standalone"] += record["n_standalone_cells"]
        totals["relations"] += record["n_relations"]
        totals["units_without_relations"] += record["n_relations"] == 0
        totals["images"] += images
        for relation in record["reference_relations"]:
            totals["sums" if relation["type"] == "sum" else "percent_closures"] += 1
        if not has_images:
            without.append({"table_id": table_id, "partition": partition, "status": record["export_status"],
                            "reason": short_reason(table_id, record["export_failure"]), "cells": record["n_cells"]})
        else:
            # Labels the model input words differently from the unit file (the exporter's overrides).
            unit = json.loads(record["reference_unit_json"])
            if table_id == EXAMPLE_ID and split == "development":
                example = unit
            differing = sum(
                {item["index"]: item["label"] for item in unit[side]}.get(given["index"]) != given["label"]
                for side, column in (("rows", "input_rows"), ("columns", "input_columns"))
                for given in record[column])
            replaced["units"] += bool(differing)
            replaced["labels"] += differing
        if record["sourcecheck_exceptions_json"]:
            for entry in json.loads(record["sourcecheck_exceptions_json"]):
                exceptions.setdefault(entry["kind"], []).append(
                    dict(entry, unit_cells=record["n_cells"], has_images=has_images))
        if record["render_json"]:
            exporters[record["exporter"]] = exporters.get(record["exporter"], 0) + 1
            render = json.loads(record["render_json"])
            if record["exporter"] == "benchmark.html_export":
                html_units += 1
                browsers.add(render["renderer"]["build"])
            elif record["exporter"] == "benchmark.fec":
                fec_images[table_id] = images
            if record["exporter"] in ("benchmark.export", "benchmark.fec"):
                packages = render.get("packages") or {}
                for name in pdf_packages:
                    if packages.get(name):
                        pdf_packages[name].add(packages[name])
            if render.get("dpi") is not None:
                dpis.add(render["dpi"])
    for row in partitions.values():
        row["documents"] = len(row["documents"])
    return {
        "units": len(records), "with_images": sum(s["with_images"] for s in splits.values()),
        "splits": splits, "partitions": partitions, "families": families,
        "documents": len(documents), "without_images": without, "totals": totals,
        "exceptions": exceptions, "exporters": exporters, "replaced_labels": replaced,
        "html_units": html_units, "browsers": sorted(browsers), "dpi": sorted(dpis), "fec_images": fec_images,
        "pdf_packages": {name: sorted(versions) for name, versions in pdf_packages.items()},
        "example": example,
    }


# --------------------------------------------------------------------------
# rendering
# --------------------------------------------------------------------------


def _check(report: dict, number: str) -> dict:
    for check in report["checks"]:
        if check["name"].split(" ", 1)[0] == number:
            return check
    raise KeyError(f"The checks report has no check {number}")


def _table(header, rows, right_from=1, right_to=None) -> list[str]:
    right_to = len(header) if right_to is None else right_to
    align = ["---:" if right_from <= i < right_to else "---" for i in range(len(header))]
    return ["| " + " | ".join(header) + " |", "| " + " | ".join(align) + " |",
            *("| " + " | ".join(str(cell) for cell in row) + " |" for row in rows)]


def _row_label(name: str) -> str:
    return "**Test total**" if name == "test" else PARTITION_LABELS.get(name, name)


def _result_rows(summary: dict) -> list[str]:
    return [name for name in summary if name not in ("validation", "test")] + (["test"] if "test" in summary else [])


def _yaml(units: dict, results: dict, corpus_commit: str) -> list[str]:
    lines = ["---", "pretty_name: Crossfoot", "license: other", "license_name: crossfoot-mixed",
             f"license_link: {GITHUB}/blob/{corpus_commit}/LICENSE",
             "language:", "- en", "task_categories:", "- image-to-text",
             "tags:", "- tables", "- ocr", "- finance", "- benchmark", "- government-documents",
             "size_categories:", "- n<1K", "configs:", "- config_name: default", "  data_files:"]
    for split in units["splits"]:
        lines += [f"  - split: {split}", f"    path: data/{split}-*.parquet"]
    lines += ["- config_name: predictions", "  data_files:"]
    for split in results["summary"]:
        if split in ("validation", "test"):
            lines += [f"  - split: {split}", f"    path: predictions/*/{split}-*.parquet"]
    return lines + ["---"]


def _worked_example(unit: dict, commit: str) -> list[str]:
    """Print a fixed prediction in the snippet. Only the evaluator reads the reference at run time."""
    if unit is None:
        raise ValueError(f"Missing exported development example: {EXAMPLE_ID}")
    prediction = [{k: cell[k] for k in ("row", "col", "value")} for cell in unit["cells"] if cell["col"] == 5]
    score = score_unit(unit, prediction)
    url = f"https://raw.githubusercontent.com/{REPO}/{commit}/benchmark/scorer.py"
    return [
        "### Score one table", "",
        "Try one column from the June 2026 Treasury statement. In Table 6, Schedule B, column 5 shows the "
        "balances at the start of the month. To try your own model, give it only `inputs` and replace "
        "`prediction` with its output.", "",
        f"Download [`benchmark/scorer.py`]({url}) and save the code below as `score_example.py` in the same "
        "folder as `scorer.py`. With `datasets` and `Pillow` installed, run `python score_example.py`.", "",
        "```python",
        "import json",
        "from datasets import load_dataset",
        "from scorer import score_unit",
        "",
        f'dev = load_dataset("{REPO}", split="development")',
        f'i = list(dev["table_id"]).index("{EXAMPLE_ID}")',
        'inputs = dev.select_columns([k for k in dev.column_names if k.startswith("input_")])[i]',
        'print(inputs["input_instruction"])',
        'print(inputs["input_rows"])',
        'print(inputs["input_columns"])',
        '# The table image is inputs["input_images"][0].',
        "",
        "prediction = [",
        *(f"    {json.dumps(entry)}," for entry in prediction),
        "]",
        'reference = json.loads(dev[i]["reference_unit_json"])',
        "score = score_unit(reference, prediction)",
        'for key in ("matches", "positions", "missing", "relations_violated"):',
        '    print(key, score[key])',
        "```", "",
        f"Expect {num(score['matches'])} matches across {num(score['positions'])} positions. The scorer evaluates "
        f"the whole table, so {num(score['missing'])} numbers are missing. The column adds up "
        "(`19 + 20,706 = 20,725`). Change `20725` to `20726` and `relations_violated` rises from 0 to 1.", "",
    ]


def render(units: dict, results: dict, checks: dict, provenance: dict, files: dict) -> str:
    """The whole card as Markdown text with a YAML header."""
    summary, with_images = results["summary"], results["summary_with_images"]
    statuses, baseline = results["statuses"], results["baseline"]
    totals, exceptions = units["totals"], units["exceptions"]
    corpus = provenance["corpus_commit"]
    tool = provenance["tool_checkout_commit"]
    corpus_url, tool_url = f"{GITHUB}/blob/{corpus}", f"{GITHUB}/blob/{tool}"
    c1, c2, c3, c4, c5, c6, c7, c8, c9 = (_check(checks, str(n)) for n in range(1, 10))
    test = summary["test"]
    n_with, n_all = units["with_images"], units["units"]
    without = units["without_images"]
    arithmetic = totals["cells"] - totals["standalone"]
    families = units["families"]
    dates = sorted(set(baseline["frozen_dates"].values()))
    date_text = " and ".join(dates)
    out = _yaml(units, results, corpus)

    out += ["", "# Crossfoot", "",
            "Crossfoot is a benchmark for copying the numbers of printed tables. Each record is one unit: "
            "a table, or a part of one, from a US government publication or an SEC filing. A model sees images "
            "of the printed table and the labels of the rows and columns wanted. It must return the number "
            "printed at each row and column. The reference numbers were transcribed from the pages by AI agents, "
            "checked by audits of other agents and by a comparison with the source documents, and are tied "
            "together by the table's own sums wherever the table has them.",
            "",
            f"This revision holds {num(n_all)} units from {num(units['documents'])} source documents in "
            f"{len(families)} families, and the predictions of one baseline model. "
            f"Of the {num(n_all)} units, {num(n_with)} have page images; the other {num(len(without))} are "
            f"listed under [Units without images](#units-without-images). The units come from the Crossfoot "
            f"repository on GitHub, corpus commit `{corpus}` (release {provenance['corpus_release']}).",
            ""]

    out += ["## The task", "",
            "- **In:** the unit's page images in reading order, a short instruction, and the ordered row labels "
            "and column labels, each with its index. The labels are part of the input because a unit is often a "
            "slice of a larger printed table, so the page alone does not say which rows are wanted.",
            "- **Out:** for each requested row and column, a decimal string or nothing. A prediction is a list of "
            "entries, each a row index, a column index and a value.",
            "- **Scoring:** the scorer compares by row and column index, never by text. Values are compared as exact "
            "decimals after thousands separators are removed and parenthesized amounts are read as negatives, so "
            "`12.50` equals `12.5`. A position is a place in the grid that holds a reference number or a predicted "
            "number. Accuracy is the number of exact matches divided by the number of positions. A wrong number, "
            "a missing number and an extra number each count against it. A malformed prediction scores zero for "
            "its unit, and the unit stays in the count.",
            "- **Review:** the table's relations (sums and percent closures, with the tolerances recorded in the "
            "corpus) are applied to the predicted numbers. This shows how often a wrong number would have broken "
            "the table's own arithmetic. A relation with a missing operand cannot be evaluated.",
            "",
            "The images are the input. Reading the character layer of a source PDF is a different task and outside "
            "this benchmark.",
            "",
            f"The scorer is `benchmark/scorer.py` in the GitHub repository, standard-library Python "
            f"([code]({tool_url}/benchmark/scorer.py)).",
            ""]

    out += ["## How to load", "",
            "```python",
            "from datasets import load_dataset",
            "",
            f'units = load_dataset("{REPO}", split="test")',
            f'predictions = load_dataset("{REPO}", "predictions", split="test")',
            "",
            "MODEL_INPUT = [" + ", ".join(f'"{name}"' for name in MODEL_INPUT) + "]",
            'with_input = units.filter(lambda status: status == "exported", input_columns="export_status")',
            "model_view = with_input.select_columns(MODEL_INPUT)",
            "```",
            "",
            "Give a model only the columns whose names start with `input_`: " +
            ", ".join(f"`{name}`" for name in MODEL_INPUT) + ". Every other column is provenance or answer, and "
            "none of them may be shown to a model: the `reference_` columns hold the answers, the `n_` columns say "
            "how many cells are filled, and the provenance columns name the table and hold the positions of the "
            "requested rows on the page.",
            "",
            f"The {num(len(without))} units without images have no instruction and no labels either, so the filter "
            "above leaves them out of what a model is given. They still count in the score "
            "(see [Units without images](#units-without-images)).",
            ""]

    out += _worked_example(units["example"], baseline["exporter_commit"])
    out += ["## Columns", ""]
    for title, columns in COLUMN_GROUPS:
        out += [f"### {title}", ""]
        out += [f"- `{name}`: {text}." for name, text in columns]
        out.append("")
    placed = statuses.get("placed", 0)
    no_table = statuses.get("no_parsable_table", 0)
    not_exported = statuses.get("not_exported", 0)
    out += ["### The `predictions` subset", "",
            f"There is one record for each of the {num(summary['validation']['units'])} validation units and "
            f"{num(test['units'])} test units. The `status` field describes the outcome.", "",
            f"- `placed` ({num(placed)} units) means the adapter returned a list. The list can be empty.",
            f"- `no_parsable_table` ({num(no_table)} units) means the adapter could not read a table in the output.",
            f"- `not_exported` ({num(not_exported)} units) means there was no image to run the model on.", "",
            "Each record holds the model's raw output for every image "
            "with its SHA-256, the SHA-256 of the image it was run on, token counts and finish reason; the placed "
            "entries (`prediction`), with the value as written and as the scorer reads it; the score counts; and "
            "the fingerprints of the model, adapter, scorer and exporter. `dataset_revision` names the revision of "
            "this dataset that holds the inputs. It is empty in a local build and is set when the predictions are "
            "published.",
            ""]

    out += ["## Splits and partitions", "",
            "Splits are assigned by source document: every unit cut from one document is in the same split. "
            f"The build checked that each of the {num(c1['source_documents'])} cited source documents is in "
            "exactly one split.", ""]
    rows = []
    for name, p in units["partitions"].items():
        rows.append([PARTITION_LABELS.get(name, name).replace(" (validation)", "") + f" (`{name}`)", p["split"], PARTITION_SOURCES.get(name, ""),
                     num(p["units"]), num(p["with_images"]), num(p["documents"])])
    out += _table(["Partition", "Split", "Source", "Units", "With images", "Source documents"], rows, right_from=3)
    out.append("")
    rows = [[f"`{name}`", SPLIT_USE.get(name, ""), num(s["units"]), num(s["with_images"])]
            for name, s in units["splits"].items()]
    rows.append(["**All**", "", num(n_all), num(n_with)])
    out += _table(["Split", "Use", "Units", "With images"], rows, right_from=2)
    out += ["",
            "The October statement measures transfer to a later month of layouts seen in development. The five other "
            "families measure transfer to publications that were never used in development.",
            "",
            "**The answers are public.** Every split, the test split included, carries its reference numbers in the "
            "`reference_` columns, and the same unit files and source documents are public on GitHub and on the "
            "publishers' sites. The test split is held out by rule, not by secrecy. A system that was trained or "
            "tuned on the test records, or that is shown any column outside `input_`, is not measured "
            "by this benchmark. A report of a score should say which splits the system was developed on. Treasury "
            "statements also repeat their layouts and some of their figures from month to month "
            "(see [What repeats between months](#what-repeats-between-months)).",
            ""]

    others = [name for name in summary if name in PARTITION_LABELS and not name.startswith("treasury-")]
    rows_matched = sum(summary[name]["rows_matched"] for name in others)
    rows_requested = sum(summary[name]["rows_requested"] for name in others)
    other_accuracy = pct(sum(summary[name]["matches"] for name in others),
                         sum(summary[name]["positions"] for name in others))
    october = summary["treasury-2026-10"]
    out += ["## Baseline results", "",
            f"The baseline is `{baseline['model']}` at revision `{baseline['model_revision']}`, with the instruction "
            f"`{baseline['instruction']}`, followed by the alignment adapter `benchmark/granite_adapter.py` at "
            f"revision {baseline['adapter_revision']}. The model sees one image at a time and no labels. The "
            "adapter places its output on the published row and column indices. The adapter is part of the "
            "baseline, and a number it misplaces or leaves out counts as a baseline error.",
            "",
            f"On {date_text}, the baseline ran once on the validation split. The code and settings were then "
            "frozen for a single test run. No unit was retried with different settings. "
            "Every expected unit counts. A unit without images or a parsable table has all its reference cells "
            "counted as missing.",
            "",
            f"**The {pct(test['matches'], test['positions'])} test score measures Granite-Docling and its adapter "
            f"together.** Accuracy was {pct(october['matches'], october['positions'])} on October Treasury tables "
            f"and {other_accuracy} across the other five families combined. The adapter, developed only on Treasury "
            f"statements from May through August, matched {num(rows_matched)} of {num(rows_requested)} requested "
            "rows in those five families.",
            ""]
    rows = []
    for name in _result_rows(summary):
        r = summary[name]
        rows.append([_row_label(name), num(r["units"]), num(r["exported_units"]), num(r["reference_cells"]),
                     num(r["matches"]), num(r["wrong"]), num(r["missing"]), num(r["extra"]), num(r["positions"]),
                     pct(r["matches"], r["positions"])])
    out += _table(["Partition", "Units", "Units with images", "Reference cells", "Matches", "Wrong", "Missing",
                   "Extra", "Positions", "Accuracy"], rows)
    invalid = {split: summary[split]["invalid_values"] for split in ("validation", "test") if split in summary}
    if any(invalid.values()):
        out += ["", "Some predicted entries held text that is not a number: " +
                " and ".join(f"{num(count)} in the {split} run" for split, count in invalid.items()) +
                ". The scorer leaves such a position empty, so it counts as missing where the reference has a "
                "number."]
    partial =[name for name in _result_rows(summary) if summary[name]["exported_units"] < summary[name]["units"]]
    if partial:
        out += ["", "The same counts over the units with images only, for the partitions that have units "
                "without images:", ""]
        rows = []
        for name in partial:
            r = with_images[name]
            rows.append([_row_label(name), num(r["units"]), num(r["reference_cells"]), num(r["matches"]),
                         num(r["wrong"]), num(r["missing"]), num(r["extra"]), num(r["positions"]),
                         pct(r["matches"], r["positions"])])
        out += _table(["Partition", "Units with images", "Reference cells", "Matches", "Wrong", "Missing", "Extra",
                       "Positions", "Accuracy"], rows)
    out += ["", "### Arithmetic review", "",
            "A unit is exact when every position matches. The percentage in the fifth column is the share of the "
            "units that are not exact in which the predicted numbers violate at least one relation.", ""]
    rows = []
    for name in _result_rows(summary):
        r = summary[name]
        rows.append([_row_label(name), num(r["units"]), num(r["exact_units"]), num(r["not_exact_units"]),
                     f"{num(r['not_exact_units_with_violation'])} "
                     f"({pct(r['not_exact_units_with_violation'], r['not_exact_units'])})",
                     num(r["relations_passed"]), num(r["relations_violated"]), num(r["relations_unevaluable"]),
                     num(r["units_without_relations"])])
    out += _table(["Partition", "Units", "Exact", "Not exact", "Not exact with a violated relation",
                   "Relations passed", "Violated", "Not evaluable", "Units without relations"], rows)
    out += ["", "Of the reference positions that received a wrong number:", ""]
    rows = []
    for name in _result_rows(summary):
        r = summary[name]
        rows.append([_row_label(name), num(r["wrong"]),
                     f"{num(r['wrong_in_violated_relation'])} ({pct(r['wrong_in_violated_relation'], r['wrong'])})",
                     num(r["wrong_standalone"]), num(r["wrong_unflagged"])])
    out += _table(["Partition", "Wrong cells", "In a violated relation", "Standalone", "Neither"], rows)
    control = c2["control_c"]
    out += ["",
            "\"Standalone\" cells take part in no relation, so arithmetic cannot flag them. \"Neither\" means the "
            "cell's relations still pass or cannot be evaluated. For comparison, a synthetic control that changes "
            f"one reference value at a time by one unit of its last digit breaks at least one relation in "
            f"{num(control['breaking'])} of {num(control['changes'])} changes ({pct(control['breaking'], control['changes'])}).",
            "",
            "The raw outputs, the placed predictions and the score of every unit are in the `predictions` subset. "
            f"The saved runs, with the rules fixed before each run, the hardware, run times and package versions, "
            f"and the commands to recount the scores on CPU, are in [`benchmark/results/granite-docling-258m/`]({GITHUB}/tree/{tool}/benchmark/results/granite-docling-258m) "
            "in the GitHub repository.",
            ""]

    out += ["## Units without images", "",
            f"In this revision {num(len(without))} test units have no page images, so the baseline never saw them. "
            "They keep their records, with all reference data and the exporter's message in `export_failure`, but "
            "`input_images` is `[]` and the instruction and both label fields are null. They stay in the "
            "test split and in the score. No system that reads images can be given them in this revision, so their "
            "reference cells count as missing in every score.",
            ""]
    rows = [[f"`{w['table_id']}`", w["status"], num(w["cells"]), w["reason"]] for w in without]
    out += _table(["Unit", "Status", "Reference cells", "Reason"], rows, right_from=2, right_to=3)
    out += [""]
    shifted = exceptions.get("shifted_line", [])
    failed_omb = [w for w in without if w["partition"] == "omb"]
    no_exporter = [w for w in without if w["status"] == "no_exporter"]
    notes = []
    for entry in shifted:
        if not entry["has_images"]:
            notes.append(f"`{entry['unit']}` fails because of the character-layer quirk described under "
                         f"[What was verified](#what-was-verified): the exporter's row locator does not apply the "
                         f"exception for cell {entry['cell']}.")
    if failed_omb:
        notes.append(f"The {len(failed_omb)} OMB units declare rows that their account's printed schedule does not "
                     "contain, so the exporter refuses rather than guess. Giving them images needs a corpus decision.")
    if no_exporter:
        notes.append(f"The {len(no_exporter)} FEC units without an exporter are the electoral-vote table and the "
                     "single popular-vote blocks; only the four popular-vote summaries have an exporter.")
    out += [f"- {note}" for note in notes]
    out += ["- Giving these units images later means a new revision of this dataset and a new baseline run on them, "
            "which is a different record from the frozen one.", ""]

    fec = families.get("fec", {"cells": 0})
    combined = exceptions.get("combined_rows", [])
    combined_rows = sum(entry["rows"] for entry in combined)
    combined_cells = sum(entry["unit_cells"] for entry in combined)
    out += ["## What was verified", "",
            f"Every reference number is a decimal string transcribed from the printed page. Of the "
            f"{num(totals['cells'])} numeric cells, {num(arithmetic)} ({pct(arithmetic, totals['cells'])}) take part "
            f"in at least one of the {num(totals['relations'])} declared relations ({num(totals['sums'])} sums and "
            f"{num(totals['percent_closures'])} percent closures). The other {num(totals['standalone'])} "
            f"({pct(totals['standalone'], totals['cells'])}) are standalone: no relation touches them, and each says "
            f"why in its `why` field. In all, {num(totals['units_without_relations'])} units declare no relation. "
            "The corpus checker re-derives every relation with its recorded tolerance, and every unit passes it.",
            "",
            "Arithmetic cannot see a wrong standalone value or a value in the wrong column, so every unit was also "
            "compared with its source document by a separate tool: each row's values must stand on one printed line, "
            "and each cell must sit in the column the page prints it in. Agents that did not transcribe a unit "
            f"audited samples against the page ([audit record]({corpus_url}/AUDITS.md), "
            f"[method]({corpus_url}/README.md#what-is-verified-and-how)). The documented exceptions of that comparison, "
            "each checked in its own way:",
            ""]
    for entry in combined[:1]:
        out.append(f"- **FEC column positions.** {num(combined_rows)} rows in {len(combined)} FEC popular-vote "
                   "summaries gather the columns of five printed blocks, so no single printed line carries them. "
                   "Their values are checked for presence in the document; their column positions are unverified. "
                   f"These units hold {num(combined_cells)} of the FEC family's {num(fec['cells'])} reference cells.")
    for entry in exceptions.get("free_standing", []):
        out.append(f"- **FEC prose figure.** The electoral-vote threshold {entry['value']} is printed as a sentence "
                   f"under the table, not in a column. Unit `{entry['unit']}` keeps it as cell {entry['cell']}.")
    for entry in exceptions.get("printed_as", []):
        out.append(f"- **Census `{entry['printed']}`.** Census prints `{entry['printed']}` for a value that rounds to "
                   f"zero. Cell {entry['cell']} of `{entry['unit']}` stores `{entry['value']}` there, and the unit's "
                   "note says so. The model input does not mention it, so an extractor that leaves the position "
                   "empty or writes the letter does not match that cell.")
    for entry in shifted:
        tail = " This is also why that unit has no image." if not entry["has_images"] else ""
        out.append(f"- **October character line.** The October statement prints `{entry['value']}` on one line, but "
                   "the PDF's character layer sets its last two digits slightly lower, so the usual reading splits the "
                   f"number. Cell {entry['cell']} of `{entry['unit']}` is read again with a wider line pitch and must "
                   f"then pass like any other row.{tail}")
    replaced = units["replaced_labels"]
    overrides = ""
    if replaced["labels"]:
        overrides = (f"In {num(replaced['units'])} units the model input words {num(replaced['labels'])} labels "
                     "differently from the unit file: a fixed list of overrides removes a corpus remark or uses the "
                     "printed wording. Indices never change. ")
    out += ["- **Labels.** Row and column labels come from the unit files and sometimes use the corpus's wording "
            "rather than the printed header, for example a section name added in parentheses to tell repeated "
            f"printed labels apart. {overrides}Labels were never checked "
            "against the pages corpus-wide. See \"Model input\" and \"Known limits\" in "
            f"[`benchmark/README.md`]({tool_url}/benchmark/README.md) and \"Known gaps\" in the "
            f"[repository README]({corpus_url}/README.md#known-gaps).",
            "",
            "Checks run by this build (`manifest.json` holds the full report under `checks`):",
            ""]
    a, b = c2["control_a"], c2["control_b"]
    pdf, fecb, html = c7["pdf_bundles"], c7["fec_bundles"], c7["html_bundles"]
    unresolved_cells = sum(row["reference_cells"] for row in c7.get("html_unresolved_rows", []))
    out += [
        f"- **Synthetic controls.** The reference copied exactly matches {num(a['matches'])} of {num(a['positions'])} "
        f"positions and passes {num(a['relations_passed'])} of {num(a['relations'])} relations. Every occupied "
        f"position filled with `0` matches {num(b['matches'])} positions; all {num(b['sums_passed'])} sums pass and "
        f"all {num(b['percent_closures_violated'])} percent closures fail. Each value changed by one unit of its last "
        f"stored digit, up and down: {num(control['changes'])} changes, of which {num(control['breaking'])} break a "
        f"relation and {num(control['silent'])} stay silent ({num(control['silent_standalone'])} on standalone cells, "
        f"{num(control['silent_within_tolerance'])} within a tolerance).",
        f"- **Manifest.** {num(c1['units'])} unique ids; each cited source document equals its ledger row and is in "
        "one split.",
        f"- **Figures in labels.** Over {num(c3['units_checked'])} units with input, the instruction and labels hold "
        f"{len(c3['found'])} figures of four or more digits that are also reference values of the same unit, all on "
        "a reviewed list (see [The inputs](#the-inputs)).",
        f"- **Notes.** No note of the answer side (`unit_note`, cell `why`, relation `why` and `note`) is quoted in "
        f"the model input ({num(c4['notes_checked'])} notes of {MIN_NOTE_CHARS} or more characters checked"
        + (f"; {num(c4['short_notes_skipped'])} shorter ones were left out, because a word or two would match "
           "by chance" if c4.get("short_notes_skipped") else "") + ").",
        f"- **Distinct inputs.** No two of the {num(c5['inputs_read'])} units receive identical input.",
        f"- **Images across splits.** {num(c6['images'])} images, {num(c6['distinct_images'])} distinct; no image "
        "occurs in two splits.",
        f"- **Rows inside regions.** All {num(pdf['inside'])} of {num(pdf['line_boxes'])} printed line boxes of the "
        f"{num(pdf['units'])} PDF units lie inside their unit's regions; {num(fecb['on_page'])} of "
        f"{num(fecb['row_boxes'])} FEC row boxes lie on their page; {num(html['rendered'])} of "
        f"{num(html['requested_rows'])} requested HTML rows are rendered, and the {num(html['unresolved'])} others "
        f"hold {num(unresolved_cells)} reference cells.",
        f"- **Baseline inputs.** All {num(c8['matched'])} images the baseline ran on have the same SHA-256 as the "
        "images in this dataset.",
        ""]

    readings = c9["readings"]["cells"]
    sept = readings["september_in_may_to_august"]
    oct_dev = readings["october_in_may_to_august"]
    oct_sep = readings["october_in_may_to_september"]
    alone = c9["value_alone"]["cells"]
    epa = c9["epa_containment"]
    out += ["## What repeats between months", "",
            "A Treasury statement reprints figures of earlier statements, mostly as opening balances and prior-period "
            "columns. The rule used here: a figure of four or more digits counts as repeated when a unit with the "
            "same name (the table id without its month) in an earlier statement holds a cell with the same row label "
            "and the same value, sign included, in any column. Every cell counts, not distinct figures.",
            "",
            f"- September: {num(sept['repeated'])} of {num(sept['of'])} figures ({pct(sept['repeated'], sept['of'])}) "
            "repeat a May to August figure.",
            f"- October: {num(oct_dev['repeated'])} of {num(oct_dev['of'])} ({pct(oct_dev['repeated'], oct_dev['of'])}) "
            f"repeat a May to August figure, and {num(oct_sep['repeated'])} of {num(oct_sep['of'])} "
            f"({pct(oct_sep['repeated'], oct_sep['of'])}) when September is counted, because October opens with "
            "September's closing balances.",
            "",
            "Match by unit and row, never by value alone. By value alone, ignoring unit and row, "
            f"{num(alone['equal'])} of {num(alone['of'])} October figures of four or more digits "
            f"({pct(alone['equal'], alone['of'])}) equal some May to August value, mostly by coincidence.",
            "",
            f"Units of one document can overlap. The {epa['cells_of_part']} cells of the May unit "
            f"`{EPA_PART}` all stand in `{EPA_WHOLE}`, under the same rows. The larger unit puts the agency "
            f"name in front of {epa['row_labels_of_part'] - epa['row_labels_identical']} of those "
            f"{epa['row_labels_of_part']} row labels. Capstone units repeat the subtotal rows of their sibling units. Cell counts in "
            f"this card are per unit. Row labels repeat inside {num(c9['units_with_repeated_row_labels'])} units, so "
            "the row index, not the label, is the key.",
            ""]

    shared = c6.get("shared_inside_one_split", [])
    shared_by_family = {}
    for group in shared:
        family = group["table_ids"][0].split("/", 1)[0]
        key = (group["split"], family)
        shared_by_family[key] = shared_by_family.get(key, 0) + 1
    shared_text = "; ".join(f"{n} {_family_name(family)} images shared inside the {split} split"
                            for (split, family), n in sorted(shared_by_family.items()))
    dpi = " and ".join(str(value) for value in units["dpi"])
    render_env = _pdf_render_env(units, provenance)
    env_note = f" ({render_env}; `manifest.json` records every package version)" if render_env else ""
    fec_pages = sorted(set(units["fec_images"].values()))
    out += ["## The inputs", "",
            "- **Regions.** For a PDF unit, the exporter finds the printed line of every requested row and cuts the "
            "page into regions by one stated rule per layout: the table title and column headers, the section "
            "headings above the rows, and the rows. No region was drawn by hand. Each region's rule is recorded in "
            "`render_json`, and its coordinates in `regions`.",
            f"- **PDF rendering.** PDF pages are rendered at {dpi} dpi{env_note}. Re-running the exporter with the "
            "locked libraries reproduced identical PNG bytes on a second Windows machine (CI run at "
            f"[`{WINDOWS_CI_COMMIT[:7]}`]({GITHUB}/commit/{WINDOWS_CI_COMMIT})), while Linux (CI run at "
            f"[`{LINUX_CI_COMMIT[:7]}`]({GITHUB}/commit/{LINUX_CI_COMMIT})) reproduced the regions, model-facing text "
            "and rescored baseline results with different PNG bytes. Whether the Linux images differ in pixels or "
            "only in PNG encoding has not been examined.",
            f"- **HTML units.** The {num(units['html_units'])} SEC and BLS units come from HTML pages. They are "
            f"rendered offline in a pinned browser ({', '.join(units['browsers'])}) with a small neutral "
            "stylesheet, because the stylesheets the pages link to are not kept. These images do not look like "
            "the original pages.",
            f"- **FEC summaries.** The {len(units['fec_images'])} FEC popular-vote summaries take the printed pages "
            f"whole: {' or '.join(str(n) for n in fec_pages)} pages each, pages 2 to 6 of the results document.",
            f"- **Identical images.** Some units share an image: {shared_text}. Sibling units of one printed table "
            "share its page and differ in the requested rows or columns, and the instruction names the column group "
            "where the images and labels alone would be the same.",
            ]
    for figure_unit, figures, separated in _leaks(c3):
        what = "which is also a reference value" if len(figures) == 1 else "which are also reference values"
        how = " (written there with thousands separators)" if separated else ""
        out.append(f"- **A figure in a label.** In `{figure_unit}` the label text holds "
                   f"{' and '.join(f'`{f}`' for f in figures)}{how}, {what} of the same unit. The label is the "
                   "printed wording and is kept.")
    out += ["- **Instruction.** Every unit gets the same lead sentence, then the output conventions of its family "
            "(how to write thousands separators, negatives and blanks). It never names the table, the title or the "
            "period.",
            "- **Image names.** The images in `input_images` are named `image-1.png`, `image-2.png` and so on. The "
            "exporter's file names, which hold the unit's name and page, are kept in `regions`.", ""]

    changes = provenance.get("tool_working_tree_changes") or []
    out += ["## Provenance", "",
            f"- **Corpus.** Commit `{corpus}` of {GITHUB}; release {provenance['corpus_release']}, tagged on "
            f"`{provenance['corpus_release_commit']}`, holds the same corpus.",
            f"- **Baseline commit.** The baseline was frozen and run at commit `{baseline['exporter_commit']}`, which "
            "the prediction records name. The images in this dataset are byte for byte the images it ran on "
            "(check \"Baseline inputs\" above)."]
    if changes:
        out.append(f"- **Build.** This build ran from a checkout of commit `{tool}` with {len(changes)} uncommitted "
                   "changes to the tool files, the dataset build code among them. `manifest.json` lists each "
                   "changed file with its SHA-256.")
    else:
        out.append(f"- **Build.** This build ran from commit `{tool}` of the same repository, which holds the "
                   "export, scoring and dataset build code.")
    locks = baseline.get("uv_lock_sha256") or []
    if locks and locks != [provenance["uv_lock_sha256"]]:
        out.append("- **Packages.** The dataset build needs `pyarrow`, which the baseline runs did not have, so "
                   "this build's `uv.lock` is not the lock the runs recorded. Both SHA-256 are in `manifest.json`.")
    dataset_rev = provenance.get("dataset_revision")
    if dataset_rev:
        out.append(f"- **Dataset revision.** The prediction records in this build name Hub revision `{dataset_rev}` "
                   "in `dataset_revision`; every prediction record also names the SHA-256 of each image it was run on.")
    else:
        out.append("- **Dataset revision.** The Hub writes it at publication. Once published, the prediction records "
                   "carry it in `dataset_revision`; every prediction record also names the SHA-256 of each image it was "
                   "run on.")
    out += [f"- **Scorer.** `benchmark/scorer.py`, SHA-256 `{baseline['scorer_sha256']}`.",
            "- **Manifest.** `manifest.json` lists every unit with its split, partition, export status, source "
            "document and SHA-256, the SHA-256 of each image in order and of the unit file; each data file with "
            "its size and SHA-256; package versions; and the baseline's fingerprints.",
            ""]

    out += ["## Licensing", "",
            f"The [MIT license]({corpus_url}/LICENSE) covers Crossfoot's code and transcriptions. "
            "The page images and source documents retain their own terms.",
            "",
            "- The Treasury, Census, OMB, BLS and FEC families are US government publications. Crossfoot's source "
            "ledger records them as public domain.",
            f"- The {num(families.get('sec-10k', {'units': 0})['units'])} SEC units are pages of Apple's and "
            "Microsoft's 10-K filings, in EDGAR's rendering of the statements.",
            "",
            "Each record states its source's terms in `source_rights`, with `source_url` and `source_sha256`. The "
            f"source ledger is [`sources/SOURCES.md`]({corpus_url}/sources/SOURCES.md).",
            ""]

    out += ["## Known limits of this revision", "",
            f"- {num(len(without))} of {num(n_all)} units have no images (see above). Their cells count as missing.",
            f"- The column positions of {num(combined_cells)} FEC cells in {len(combined)} summaries are unverified.",
            "- The HTML renderings do not look like the original pages.",
            "- Re-exporting PDF pages with the locked libraries reproduces identical PNG bytes on Windows, not on "
            "Linux (see [The inputs](#the-inputs)).",
            "- Row and column labels were not checked against the printed wording corpus-wide.",
            "- The [baseline results](#baseline-results) measure a single run per split. They do not separate "
            "model errors from alignment errors.",
            "- The answers of every split are public, so a score says nothing about a system that has seen them."]
    if not dataset_rev:
        out.append("- The predictions' `dataset_revision` is empty until publication.")
    out.append("")

    out += ["## Files", ""]
    rows = [[f"`{path}`", num(info["records"]), mib(info["bytes"])] for path, info in files.items()]
    out += _table(["File", "Records", "Size"], rows)
    out += ["", "## Citation", "",
            "If you report results, also give the Hub revision you evaluated.", "",
            "```bibtex",
            "@misc{kenrinzero2026crossfoot,",
            "  author = {{kenrinzero}},",
            "  title = {{Crossfoot}},",
            "  year = {2026},",
            "  howpublished = {Hugging Face Datasets},",
            f"  note = {{Corpus {provenance['corpus_release']}}},",
            f"  url = {{https://huggingface.co/datasets/{REPO}}}",
            "}",
            "```", ""]
    return "\n".join(out)


def _pdf_render_env(units: dict, provenance: dict) -> str:
    """System and PDF rasterizer/encoder versions recorded by the build."""
    packages = units.get("pdf_packages") or {}
    fallback = provenance.get("packages") or {}
    parts = []
    if provenance.get("system"):
        parts.append(provenance["system"])
    for key, label in (("pypdfium2", "pypdfium2"), ("pillow", "Pillow")):
        versions = packages.get(key) or ([fallback[key]] if fallback.get(key) else [])
        if versions:
            parts.append(f"{label} {' and '.join(versions)}")
    return ", ".join(parts)


def _family_name(family: str) -> str:
    return {"census-p60": "Census", "fec": "FEC", "omb": "OMB", "sec-10k": "SEC", "bls-cpi": "BLS",
            "treasury-mts": "Treasury"}.get(family, family)


def _leaks(check3: dict) -> list[tuple[str, list[str], bool]]:
    """Per unit: the figures found in its labels, and whether a label writes one with separators."""
    by_unit: dict[str, list[str]] = {}
    separated: dict[str, bool] = {}
    for entry in check3["found"]:
        by_unit.setdefault(entry["table_id"], []).append(entry["figure"])
        text = entry.get("text")
        separated[entry["table_id"]] = separated.get(entry["table_id"], False) or bool(
            text and entry["figure"] not in text)
    return [(table_id, figures, separated[table_id]) for table_id, figures in sorted(by_unit.items())]
