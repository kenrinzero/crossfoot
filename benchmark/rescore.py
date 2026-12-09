"""Rescore saved predictions against the corpus. CPU only: no model and no adapter.

    uv run --locked python -m benchmark.rescore RUN [RUN ...] [--json FILE]

A run folder holds ``freeze.json``, written before the run. Its ``units`` name every
expected table id, as a list or as a mapping from split name to ids. The folder also
holds ``predictions/<table_id>.json`` for each unit the adapter was run on.

Every expected id is scored. An id with no prediction file was never exported, and a
file that holds ``null`` is a unit whose raw output gave no parsable table. Both are
absent predictions: the unit stays in the results and each of its reference cells
counts as missing.

Counts are pooled over units. ``accuracy`` is the primary metric: exact matches
divided by positions, where a position holds a reference number or a predicted one.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .scorer import score_unit

ROOT = Path(__file__).resolve().parents[1]
COUNTS = (
    "matches", "wrong", "missing", "extra", "positions", "invalid_values",
    "relations_passed", "relations_violated", "relations_unevaluable",
    "wrong_in_violated_relation", "wrong_standalone", "wrong_unflagged",
)
UNIT_COUNTS = (
    "units", "prediction_files", "absent_predictions", "exact_units", "incorrect_units",
    "incorrect_units_with_violation", "units_without_relations", "reference_cells",
)


def expected_ids(run: Path) -> list[tuple[str, str]]:
    """(split, table id) for every id the run's freeze names, in its order."""
    units = json.loads((run / "freeze.json").read_bytes())["units"]
    if isinstance(units, dict):
        return [(split, table_id) for split, ids in units.items() for table_id in ids]
    return [(run.name, table_id) for table_id in units]


def score_run(run: Path, tables: Path = ROOT / "tables") -> list[dict]:
    """One record per expected id, scored against the corpus unit file."""
    records = []
    for split, table_id in expected_ids(run):
        unit = json.loads((tables / f"{table_id}.cells.json").read_bytes())
        path = run / "predictions" / f"{table_id}.json"
        prediction = json.loads(path.read_bytes()) if path.exists() else None
        score = score_unit(unit, prediction)
        records.append({
            "table_id": table_id,
            "split": split,
            "prediction_file": path.exists(),
            "structural_failure": score["structural_failure"],
            "reference_cells": score["matches"] + score["wrong"] + score["missing"],
            "relations": len(unit["relations"]),
            **{key: score[key] for key in COUNTS},
        })
    return records


def summarize(records: list[dict]) -> dict[str, dict]:
    """Pooled counts per split, in first-seen order, and over all records as ``total``."""
    summary: dict[str, dict] = {}
    for record in records:
        exact = record["matches"] == record["positions"]
        for name in (record["split"], "total"):
            row = summary.setdefault(name, dict.fromkeys(UNIT_COUNTS + COUNTS, 0))
            row["units"] += 1
            row["prediction_files"] += record["prediction_file"]
            row["absent_predictions"] += record["structural_failure"] == "absent prediction"
            row["exact_units"] += exact
            row["incorrect_units"] += not exact
            row["incorrect_units_with_violation"] += not exact and record["relations_violated"] > 0
            row["units_without_relations"] += record["relations"] == 0
            row["reference_cells"] += record["reference_cells"]
            for key in COUNTS:
                row[key] += record[key]
    summary["total"] = summary.pop("total")
    return summary


def share(numerator: int, denominator: int) -> str:
    return f"{100 * numerator / denominator:.1f}%" if denominator else "N/A"


def table(summary: dict[str, dict]) -> str:
    head = ("split", "units", "files", "positions", "matches", "wrong", "missing", "extra", "invalid", "accuracy")
    rows = [head] + [
        (name, *(str(row[key]) for key in (
            "units", "prediction_files", "positions", "matches", "wrong", "missing", "extra", "invalid_values")),
         share(row["matches"], row["positions"]))
        for name, row in summary.items()
    ]
    widths = [max(len(row[i]) for row in rows) for i in range(len(head))]
    return "\n".join(
        "  ".join(cell.ljust(width) if i == 0 else cell.rjust(width)
                  for i, (cell, width) in enumerate(zip(row, widths)))
        for row in rows
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("runs", nargs="+", type=Path, metavar="RUN", help="run folder with freeze.json and predictions/")
    parser.add_argument("--json", type=Path, metavar="FILE", help="also write the per-split and per-unit scores here")
    args = parser.parse_args(argv)
    names = [run.name for run in args.runs]
    if len(set(names)) != len(names):
        parser.error("run folders must have distinct names")
    document = {"runs": {}}
    for run in args.runs:
        records = score_run(run)
        summary = summarize(records)
        document["runs"][run.name] = {"summary": summary, "units": records}
        print(f"{run.name}\n{table(summary)}\n")
    if args.json:
        args.json.write_bytes((json.dumps(document, indent=1) + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
