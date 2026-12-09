"""Model-facing text shared by every exporter: the instruction, label overrides and
the distinguishability check.

The instruction is one fixed lead sentence, an optional part note and the
family's output-format sentences. It names no table, title or period, so no
wording from the corpus build reaches the model. A part note is written only
for a unit whose images, row labels and column labels equal another unit's.
Label overrides replace a few row and column labels that carry a builder's
remark; they apply to the model input only, never to the reference.

    python -m benchmark.text BUNDLE [BUNDLE ...]

checks that no two units across the named bundles receive identical input.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path


LEAD = "Transcribe the table shown in the images."

# Output-format sentences of each family, unchanged from the exporters.
DEFAULT_TAIL = (
    "Return each number with its published row and column index. "
    "Remove thousands separators and write parenthesized amounts as negatives. "
    "Leave dots, dashes and (**) empty."
)
FEC_TAIL = (
    "Join the five printed blocks by state and column heading. "
    "Return vote counts at the requested row and column indices. Leave empty cells blank."
)
SEC_TAIL = (
    "Return each number at its requested row and column index. "
    "Remove dollar signs and thousands separators, write parenthesized amounts as negatives, "
    "and leave blank or dash cells empty."
)
BLS_TAIL = (
    "Return each relative importance figure at its requested row and column index. "
    "Leave empty cells blank."
)

# Only for units whose images, row labels and column labels equal another unit's.
# Each note uses the words printed on the page to say which part is requested.
PART_NOTES = {
    "census-p60/2023-income-a1-2022": "Transcribe only the columns under the heading 2022.",
    "census-p60/2023-income-a1-2023": "Transcribe only the columns under the heading 2023.",
    "census-p60/2023-income-a6-ft-2022": "Transcribe only the columns under the heading 2022.",
    "census-p60/2023-income-a6-ft-2023": "Transcribe only the columns under the heading 2023.",
    "census-p60/2023-income-a6-people-2022": "Transcribe only the columns under the heading 2022.",
    "census-p60/2023-income-a6-people-2023": "Transcribe only the columns under the heading 2023.",
    "census-p60/2023-income-b1-2022": "Transcribe only the columns under the heading 2022.",
    "census-p60/2023-income-b1-2023": "Transcribe only the columns under the heading 2023.",
}

# Exact row or column label -> the label the model sees. Each entry removes a
# builder's remark or, where the page prints the name differently, uses the
# printed wording in the unit's own convention.
LABEL_OVERRIDES = {
    "Close of This Month — end (Account Balance)": "Close of This Month (Account Balance)",
    "Close of Prior Month (This Month open)": "Beginning of This Month",
    "Total Federal Funds (re-anchored)": "Total Federal Funds",
    "Total Liability Accounts (re-anchored)": "Total Liability Accounts",
    "Liability Accounts: Total Liability Accounts (RE-ANCHORED from table6-liabilities)":
        "Liability Accounts: Total Liability Accounts",
    "Percentage: (share of national total popular vote)": "Percentage:",
    "Total Electoral Votes Needed to Win (italic reference line below the table)":
        "Total Electoral Votes Needed to Win",
}


# table_id -> {exact label -> label the model sees}, for a label that names a printed
# heading differently in one unit only. Applied after LABEL_OVERRIDES.
UNIT_LABEL_OVERRIDES = {
    # Table 8 prints "Beginning of" over "This Year" and "This Month", as in June to October.
    "treasury-mts/2026-05-table8-investments": {"Close of Prior Month": "Beginning of This Month"},
}


def instruction(table_id: str, tail: str = DEFAULT_TAIL) -> str:
    """The fixed lead, the unit's part note when it has one, then the family's tail."""
    note = PART_NOTES.get(table_id)
    return " ".join([LEAD, note, tail] if note else [LEAD, tail])


def label_for(label: str, table_id: str | None = None) -> str:
    """The label the model sees for one row or column label of a unit."""
    label = LABEL_OVERRIDES.get(label, label)
    return UNIT_LABEL_OVERRIDES.get(table_id, {}).get(label, label)


def relabel(items: list[dict], table_id: str | None = None) -> list[dict]:
    """Rows or columns with overridden labels; index, order, count and other keys unchanged."""
    out = []
    for item in items:
        label = label_for(item["label"], table_id)
        out.append(item if label == item["label"] else dict(item, label=label))
    return out


def model_input(table_id: str, images: list[str], rows: list[dict], columns: list[dict],
                tail: str = DEFAULT_TAIL) -> dict:
    """The input.json document: never a reference value."""
    return {
        "table_id": table_id, "images": images, "instruction": instruction(table_id, tail),
        "rows": relabel(rows, table_id), "columns": relabel(columns, table_id),
    }


# --------------------------------------------------------------------------
# distinguishability
# --------------------------------------------------------------------------


def input_key(input_path: Path) -> tuple[str, tuple]:
    """(table_id, key) of one input.json: image hashes in order, row labels,
    column labels and the instruction."""
    document = json.loads(Path(input_path).read_bytes())
    images = tuple(hashlib.sha256((input_path.parent / name).read_bytes()).hexdigest()
                   for name in document["images"])
    rows = tuple(row["label"] for row in document["rows"])
    columns = tuple(column["label"] for column in document["columns"])
    return document["table_id"], (images, rows, columns, document["instruction"])


def indistinguishable(bundles) -> list[list[str]]:
    """Groups of two or more units, across all bundles, whose model input is identical.

    Each bundle is a folder holding inputs/<table_id>/input.json. Returns the
    groups as sorted lists of table ids, sorted; an empty list means every unit
    can be told apart.
    """
    groups = defaultdict(set)
    for bundle in bundles:
        for path in sorted((Path(bundle) / "inputs").rglob("input.json")):
            table_id, key = input_key(path)
            groups[key].add(table_id)
    return sorted(sorted(ids) for ids in groups.values() if len(ids) > 1)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("bundles", nargs="+", type=Path, help="bundle folders holding inputs/")
    args = parser.parse_args(argv)
    missing = [str(path) for path in args.bundles if not (path / "inputs").is_dir()]
    if missing:
        parser.error(f"no inputs/ folder in {missing}")
    units = sum(1 for bundle in args.bundles for _ in (bundle / "inputs").rglob("input.json"))
    groups = indistinguishable(args.bundles)
    for group in groups:
        print("INDISTINGUISHABLE: " + ", ".join(group))
    print(f"{units} inputs read, {len(groups)} indistinguishable group(s)")
    return 1 if groups else 0


if __name__ == "__main__":
    sys.exit(main())
