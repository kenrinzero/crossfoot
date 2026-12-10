"""Acceptance checks for a local build of the Crossfoot Hugging Face dataset.

Each check is one function that returns a plain dict:

    {"name": ..., "passed": True/False, <the counts it found>, "problems": [plain sentences]}

Checks 1, 2 and 9 read only the corpus (tables/ and sources/SOURCES.md), so they
can be run alone. The others read export bundle folders: each holds
manifest.json, inputs/<table_id>/input.json with its PNG files, and for FEC and
HTML bundles a source-audit.json. Check 8 also reads the saved baseline run.

    run_all(bundle_dirs)  runs every check and returns {"passed": ..., "checks": [...]}
    require(report)       stops with the failed checks' problems

Standard library only (the scorer and the text module are standard library too),
so these checks run in the plain test environment.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

from benchmark import scorer, text
from benchmark.dataset import common


# --------------------------------------------------------------------------
# pinned numbers
# --------------------------------------------------------------------------

# Check 2, the three synthetic controls of the plan (corpus-wide, 661 units).
EXPECTED_POSITIONS = 63_212
EXPECTED_RELATIONS = 12_438
EXPECTED_SUMS = 11_849
EXPECTED_PERCENT_CLOSURES = 589
EXPECTED_ZERO_MATCHES = 20
EXPECTED_CHANGES = 126_424
EXPECTED_CHANGES_BREAKING = 83_462
EXPECTED_CHANGES_SILENT = 42_962
EXPECTED_SILENT_STANDALONE = 23_510
EXPECTED_SILENT_WITHIN_TOLERANCE = 19_452
CROSS_CHECK_SAMPLE = 2_400  # changes re-scored with benchmark.scorer.score_unit

# Check 3. Model-facing text may state a figure of four or more digits that is
# also a reference value of the same unit only where listed here. Each entry was
# found and reviewed; a new one stops the build until the user decides it.
ALLOWED_LEAKS = {
    # The printed common-stock line names the two share counts the unit stores as cells
    # (also pinned in benchmark/html_export.py KNOWN_FOUR_DIGIT_LABEL_OVERLAPS).
    "sec-10k/aapl-fy2023-balance-sheet": frozenset({"15550061", "15943425"}),
    # Row 10 is the year label "2015"; cell r9c1 holds 2,015 thousand households.
    "census-p60/2023-income-a2-two-or-more-races-2023-2013": frozenset({"2015"}),
}

# Check 4. Shorter note texts are too generic to count as a quotation.
MIN_NOTE_CHARS = 12

# Check 7. Line boxes may stand out of their source box by this much (points).
BOX_TOLERANCE_PT = 0.5

# Check 8. Images the frozen baseline ran on.
EXPECTED_RAW_RECORDS = {"validation": 100, "test": 317}

# Check 9. The repeat shares of the 2026-11-27 count, reproduced by this reading:
# every cell (not distinct figures) whose stored value has four or more digits;
# repeated when a unit with the same slug, in an earlier statement, holds a cell
# with the same row label and a numerically equal value (sign kept), any column.
EXPECTED_REPEATS = {
    "september_in_may_to_august": (1275, 4542),   # 28%
    "october_in_may_to_august": (138, 2415),      # 6%
    "october_in_may_to_september": (456, 2415),   # 19%
}
EXPECTED_REPEAT_PERCENT = {
    "september_in_may_to_august": 28, "october_in_may_to_august": 6, "october_in_may_to_september": 19,
}
PLAN_VALUE_ALONE_PERCENT = Decimal("55.7")
EPA_PART = "treasury-mts/2026-05-outlays-epa"
EPA_WHOLE = "treasury-mts/2026-05-outlays-independent-epa-opm"
EXPECTED_UNITS_WITH_REPEATED_ROW_LABELS = 21


# --------------------------------------------------------------------------
# shared helpers
# --------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _corpus() -> dict:
    """Every unit file of the corpus as {table_id: parsed JSON}. Read-only; do not change."""
    return {tid: json.loads(common.unit_path(tid).read_bytes()) for tid in common.corpus_ids()}


def _result(name: str, problems: list[str], **counts) -> dict:
    return {"name": name, "passed": not problems, **counts, "problems": problems}


def _digits(value: str) -> int:
    return len(re.sub(r"[^0-9]", "", value))


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _bundle_kind(manifest: dict, bundle: Path) -> str:
    """benchmark.export, benchmark.fec or benchmark.html_export, read from the manifest."""
    family = manifest.get("family")
    if family == "fec":
        return "benchmark.fec"
    if family in ("sec-10k", "bls-cpi"):
        return "benchmark.html_export"
    if "layouts" in manifest:
        return "benchmark.export"
    raise ValueError(f"{bundle}: cannot tell which exporter wrote this bundle")


def _bundles(bundle_dirs):
    """[(bundle path, exporter, manifest)] for each folder, in the order given."""
    out = []
    for bundle in bundle_dirs:
        bundle = Path(bundle)
        manifest = json.loads((bundle / "manifest.json").read_bytes())
        out.append((bundle, _bundle_kind(manifest, bundle), manifest))
    return out


def _exported_units(bundle_dirs):
    """[(bundle, exporter, manifest unit entry, input.json document)] for every exported unit."""
    out = []
    for bundle, kind, manifest in _bundles(bundle_dirs):
        for entry in manifest["units"]:
            document = json.loads((bundle / entry["input"]).read_bytes())
            out.append((bundle, kind, entry, document))
    return out


def _model_text_parts(document: dict) -> list[tuple[str, str]]:
    """(where, text) of everything a model reads besides the images."""
    parts = [("instruction", document["instruction"])]
    parts += [(f"row {row['index']} label", row["label"]) for row in document["rows"]]
    parts += [(f"column {col['index']} label", col["label"]) for col in document["columns"]]
    return parts


# --------------------------------------------------------------------------
# 1. manifest and document split
# --------------------------------------------------------------------------


def check_manifest() -> dict:
    """661 unique ids, the split and partition sizes, one split per source document,
    and every source file equal to its row in sources/SOURCES.md."""
    problems = []
    units = _corpus()
    ids = list(units)
    if len(ids) != common.EXPECTED_UNITS:
        problems.append(f"the corpus has {len(ids)} units, expected {common.EXPECTED_UNITS}")
    for tid, unit in units.items():
        if unit.get("table_id") != tid:
            problems.append(f"{tid}: the file says its table id is {unit.get('table_id')!r}")
    declared = Counter(unit.get("table_id") for unit in units.values())
    problems += [f"table id {tid} is used by {n} files" for tid, n in sorted(declared.items()) if n > 1]

    splits, partitions = Counter(), Counter()
    for tid in ids:
        try:
            splits[common.split_of(tid)] += 1
            partitions[common.partition_of(tid)] += 1
        except ValueError as error:
            problems.append(str(error))
    if dict(splits) != common.EXPECTED_SPLIT_UNITS:
        problems.append(f"split sizes are {dict(splits)}, expected {common.EXPECTED_SPLIT_UNITS}")
    if dict(partitions) != common.EXPECTED_PARTITION_UNITS:
        problems.append(f"partition sizes are {dict(partitions)}, expected {common.EXPECTED_PARTITION_UNITS}")

    try:
        ledger = common.ledger()
    except (ValueError, OSError) as error:
        ledger = {}
        problems.append(f"the source ledger does not match the source files: {error}")

    splits_by_path, splits_by_sha = defaultdict(set), defaultdict(set)
    for tid, unit in units.items():
        path = unit["source"]["path"]
        row = ledger.get(path)
        if row is None:
            if ledger:
                problems.append(f"{tid}: source {path} has no row in sources/SOURCES.md")
            continue
        try:
            split = common.split_of(tid)
        except ValueError:
            continue  # already reported above
        splits_by_path[path].add(split)
        splits_by_sha[row["sha256"]].add(split)
    for path, found in sorted(splits_by_path.items()):
        if len(found) > 1:
            problems.append(f"source document {path} feeds units in several splits: {sorted(found)}")
    for digest, found in sorted(splits_by_sha.items()):
        if len(found) > 1:
            problems.append(f"source files with SHA-256 {digest} feed units in several splits: {sorted(found)}")

    return _result(
        "1 manifest and document split", problems,
        units=len(ids), splits=dict(splits), partitions=dict(partitions),
        source_documents=len(splits_by_path), ledger_rows=len(ledger),
    )


# --------------------------------------------------------------------------
# 2. synthetic controls
# --------------------------------------------------------------------------


def _step(value: str) -> Decimal:
    """One unit in the last stored decimal place: 12.5 -> 0.1, 310 -> 1, -3.40 -> 0.01."""
    exponent = Decimal(value).as_tuple().exponent
    return Decimal(1).scaleb(exponent)


def changes_of(unit: dict):
    """Every one-cell change of a unit: (cell, new value string), up then down, in cell order."""
    for cell in unit["cells"]:
        step = _step(cell["value"])
        for sign in (1, -1):
            yield cell, str(Decimal(cell["value"]) + sign * step)


class _UnitEvaluator:
    """The scorer's two relation formulas for one unit, with exact fractions.

    Holds, per relation, the reference gap (sum of sources minus target, or minus
    the stated total) and its tolerance, so that a one-cell change is judged by
    re-evaluating only the relations that contain the changed cell.
    """

    def __init__(self, unit: dict):
        values = {cell["id"]: Fraction(Decimal(cell["value"])) for cell in unit["cells"]}
        self.relations = []
        self.by_cell = defaultdict(list)
        for index, relation in enumerate(unit["relations"]):
            weights = Counter(relation["sources"])
            if relation["type"] == "sum":
                weights[relation["target"]] -= 1
                gap = sum(values[c] for c in relation["sources"]) - values[relation["target"]]
                tol = Fraction(relation.get("tol", "0"))
            elif relation["type"] == "percent-closure":
                gap = sum(values[c] for c in relation["sources"]) - Fraction(relation.get("total", "100"))
                tol = Fraction(relation.get("tol", "0.05"))
            else:
                raise ValueError(f"unknown relation type {relation['type']!r}")
            self.relations.append((gap, tol))
            # weight = times the cell counts as a source, minus one if it is the target
            for cell_id, weight in sorted(weights.items()):
                self.by_cell[cell_id].append((index, weight))

    def breaks(self, cell_id: str, delta: Fraction) -> bool:
        """True when the change makes at least one relation of the unit fail."""
        for index, weight in self.by_cell.get(cell_id, ()):
            gap, tol = self.relations[index]
            if abs(gap + weight * delta) > tol:
                return True
        return False


def _relation_types(unit: dict) -> list[str]:
    return [relation["type"] for relation in unit["relations"]]


def check_synthetic_controls(cross_check_sample: int = CROSS_CHECK_SAMPLE) -> dict:
    """The plan's three controls over all 661 reference grids (a, b through
    benchmark.scorer.score_unit; c through an exact direct evaluator that is
    cross-checked against score_unit on a sample of changes from every family)."""
    started = time.perf_counter()
    problems = []
    units = _corpus()

    # (a) the reference copied exactly, (b) every occupied position filled with 0
    a = Counter()
    b = Counter()
    for tid, unit in units.items():
        copy = [{"row": c["row"], "col": c["col"], "value": c["value"]} for c in unit["cells"]]
        score = scorer.score_unit(unit, copy)
        for key in ("matches", "positions", "relations_passed", "relations_violated", "relations_unevaluable",
                    "wrong", "missing", "extra"):
            a[key] += score[key]
        a["relations"] += len(unit["relations"])
        zeros = [{"row": c["row"], "col": c["col"], "value": "0"} for c in unit["cells"]]
        score = scorer.score_unit(unit, zeros)
        b["matches"] += score["matches"]
        b["positions"] += score["positions"]
        b["relations_unevaluable"] += score["relations_unevaluable"]
        types = _relation_types(unit)
        violated = set(score["violated_relation_indices"])
        for index, kind in enumerate(types):
            b[f"{kind} {'violated' if index in violated else 'passed'}"] += 1
    control_a = {k: a[k] for k in ("positions", "matches", "wrong", "missing", "extra", "relations",
                                   "relations_passed", "relations_violated", "relations_unevaluable")}
    control_b = {
        "positions": b["positions"], "matches": b["matches"],
        "sums_passed": b["sum passed"], "sums_violated": b["sum violated"],
        "percent_closures_passed": b["percent-closure passed"],
        "percent_closures_violated": b["percent-closure violated"],
        "relations_unevaluable": b["relations_unevaluable"],
    }
    want_a = {"positions": EXPECTED_POSITIONS, "matches": EXPECTED_POSITIONS, "wrong": 0, "missing": 0,
              "extra": 0, "relations": EXPECTED_RELATIONS, "relations_passed": EXPECTED_RELATIONS,
              "relations_violated": 0, "relations_unevaluable": 0}
    want_b = {"positions": EXPECTED_POSITIONS, "matches": EXPECTED_ZERO_MATCHES,
              "sums_passed": EXPECTED_SUMS, "sums_violated": 0, "percent_closures_passed": 0,
              "percent_closures_violated": EXPECTED_PERCENT_CLOSURES, "relations_unevaluable": 0}
    problems += [f"control (a) {k}: found {control_a[k]}, expected {v}" for k, v in want_a.items() if control_a[k] != v]
    problems += [f"control (b) {k}: found {control_b[k]}, expected {v}" for k, v in want_b.items() if control_b[k] != v]

    # (c) one unit in the last stored decimal place, up and down, one change at a time
    c = Counter()
    changes = []  # (table_id, cell id, new value, breaks) for the cross-check sample
    per_family = Counter()
    for tid, unit in units.items():
        evaluator = _UnitEvaluator(unit)
        standalone = {cell["id"] for cell in unit["cells"] if cell["role"] == "standalone"}
        for cell, new_value in changes_of(unit):
            delta = Fraction(Decimal(new_value)) - Fraction(Decimal(cell["value"]))
            broken = evaluator.breaks(cell["id"], delta)
            c["changes"] += 1
            if broken:
                c["breaking"] += 1
                if cell["id"] in standalone:
                    c["breaking_on_standalone"] += 1
            elif cell["id"] in standalone:
                c["silent_standalone"] += 1
            else:
                c["silent_within_tolerance"] += 1
                if cell["id"] not in evaluator.by_cell:
                    c["silent_in_no_relation"] += 1
            changes.append((tid, cell["id"], new_value, broken))
            per_family[common.family_of(tid)] += 1
    control_c = {
        "changes": c["changes"], "breaking": c["breaking"],
        "silent": c["silent_standalone"] + c["silent_within_tolerance"],
        "silent_standalone": c["silent_standalone"], "silent_within_tolerance": c["silent_within_tolerance"],
        "breaking_on_standalone": c["breaking_on_standalone"],
        "silent_non_standalone_in_no_relation": c["silent_in_no_relation"],
    }
    want_c = {"changes": EXPECTED_CHANGES, "breaking": EXPECTED_CHANGES_BREAKING,
              "silent": EXPECTED_CHANGES_SILENT, "silent_standalone": EXPECTED_SILENT_STANDALONE,
              "silent_within_tolerance": EXPECTED_SILENT_WITHIN_TOLERANCE, "breaking_on_standalone": 0}
    problems += [f"control (c) {k}: found {control_c[k]}, expected {v}" for k, v in want_c.items() if control_c[k] != v]

    # cross-check (c) against the scorer on an evenly spaced sample from every family
    by_family = defaultdict(list)
    for change in changes:
        by_family[common.family_of(change[0])].append(change)
    quota = -(-cross_check_sample // max(1, len(by_family)))
    sample = []
    for family in sorted(by_family):
        items = by_family[family]
        stride = max(1, len(items) // quota)
        sample += items[::stride][:quota]
    disagreements = []
    for tid, cell_id, new_value, broken in sample:
        unit = units[tid]
        prediction = [{"row": cell["row"], "col": cell["col"],
                       "value": new_value if cell["id"] == cell_id else cell["value"]} for cell in unit["cells"]]
        score = scorer.score_unit(unit, prediction)
        if (score["relations_violated"] > 0) != broken:
            disagreements.append(f"{tid} {cell_id} -> {new_value}")
    if disagreements:
        problems.append(f"the direct evaluator and score_unit disagree on {len(disagreements)} of "
                        f"{len(sample)} sampled changes, for example {disagreements[:5]}")
    sample_families = Counter(common.family_of(change[0]) for change in sample)
    sample_breaking = sum(1 for change in sample if change[3])

    return _result(
        "2 synthetic controls", problems,
        control_a=control_a, control_b=control_b,
        control_b_relation_pass_percent=round(100 * (control_b["sums_passed"] + control_b["percent_closures_passed"])
                                              / max(1, a["relations"]), 1),
        control_c=control_c,
        control_c_breaking_percent=round(100 * c["breaking"] / max(1, c["changes"]), 1),
        cross_check={"sampled": len(sample), "breaking_in_sample": sample_breaking,
                     "by_family": dict(sorted(sample_families.items())), "disagreements": len(disagreements)},
        seconds=round(time.perf_counter() - started, 1),
    )


# --------------------------------------------------------------------------
# 3. leak list
# --------------------------------------------------------------------------


def leaked_figures(unit: dict, document: dict) -> list[str]:
    """The 4-or-more-digit figures of the model-facing text that equal a reference value
    of the same unit (the method of benchmark.html_export.check_answer_leakage)."""
    cell_values = {c["value"] for c in unit["cells"] if _digits(c["value"]) >= 4}
    model_text = " ".join(part for _, part in _model_text_parts(document))
    return sorted(set(re.findall(r"\d{4,}", model_text.replace(",", ""))) & cell_values)


def check_leak_list(bundle_dirs, allowed=None) -> dict:
    """Model-facing text states no reference figure of its own unit, except the pinned list."""
    allowed = ALLOWED_LEAKS if allowed is None else allowed
    units = _corpus()
    problems, found, checked = [], [], set()
    for _, _, entry, document in _exported_units(bundle_dirs):
        tid = entry["table_id"]
        checked.add(tid)
        figures = leaked_figures(units[tid], document)
        for figure in figures:
            where = [w for w, part in _model_text_parts(document) if figure in part.replace(",", "")]
            label = next((part for w, part in _model_text_parts(document) if figure in part.replace(",", "")), "")
            item = {"table_id": tid, "figure": figure, "where": where, "text": label,
                    "allowed": figure in allowed.get(tid, frozenset())}
            found.append(item)
            if not item["allowed"]:
                problems.append(f"{tid}: {', '.join(where)} ({label!r}) states {figure}, "
                                "a reference value of the unit; not on the allowed list")
        for figure in sorted(allowed.get(tid, frozenset()) - set(figures)):
            problems.append(f"{tid}: the allowed list names {figure}, but the model input no longer states it")
    return _result("3 leak list", problems, units_checked=len(checked), figures_found=len(found),
                   figures_allowed=sum(1 for f in found if f["allowed"]), found=found)


# --------------------------------------------------------------------------
# 4. answer-side notes stay out of the model input
# --------------------------------------------------------------------------


def _notes(unit: dict) -> list[tuple[str, str]]:
    notes = []
    if unit.get("unit_note"):
        notes.append(("unit_note", unit["unit_note"]))
    notes += [(f"cell {c['id']} why", c["why"]) for c in unit["cells"] if c.get("why")]
    for index, relation in enumerate(unit["relations"]):
        notes += [(f"relation {index} {key}", relation[key]) for key in ("why", "note") if relation.get(key)]
    return notes


def check_notes_not_quoted(bundle_dirs, min_chars: int = MIN_NOTE_CHARS) -> dict:
    """No unit_note, cell why, relation why or relation note (of at least min_chars
    characters) appears verbatim in its unit's instruction or labels."""
    units = _corpus()
    problems, checked, notes_checked, short_skipped = [], 0, 0, 0
    for _, _, entry, document in _exported_units(bundle_dirs):
        tid = entry["table_id"]
        checked += 1
        parts = _model_text_parts(document)
        for field, note in _notes(units[tid]):
            if len(note.strip()) < min_chars:
                short_skipped += 1
                continue
            notes_checked += 1
            for where, part in parts:
                if note.strip() in part:
                    problems.append(f"{tid}: the {where} quotes the answer-side {field}: {note.strip()!r}")
    return _result("4 notes not in model input", problems, units_checked=checked, notes_checked=notes_checked,
                   short_notes_skipped=short_skipped)


# --------------------------------------------------------------------------
# 5. indistinguishable inputs
# --------------------------------------------------------------------------


def check_distinguishable(bundle_dirs) -> dict:
    """No two units, across all bundles, receive identical input (text.indistinguishable)."""
    inputs = sum(1 for bundle in bundle_dirs for _ in (Path(bundle) / "inputs").rglob("input.json"))
    groups = text.indistinguishable([Path(b) for b in bundle_dirs])
    problems = [f"these units receive identical input: {', '.join(group)}" for group in groups]
    return _result("5 distinguishable inputs", problems, inputs_read=inputs, identical_groups=groups)


# --------------------------------------------------------------------------
# 6. images across splits
# --------------------------------------------------------------------------


def check_images_across_splits(bundle_dirs) -> dict:
    """No image SHA-256 (from the manifests) occurs in two splits; repeats inside one
    split are reported as information."""
    where = defaultdict(set)
    images = 0
    for _, _, entry, _ in _exported_units(bundle_dirs):
        for region in entry["regions"]:
            images += 1
            where[region["sha256"]].add(entry["table_id"])
    problems, same_split = [], []
    for digest, ids in sorted(where.items()):
        splits = {common.split_of(tid) for tid in ids}
        if len(splits) > 1:
            problems.append(f"image {digest[:12]} is shown in several splits {sorted(splits)}: {sorted(ids)}")
        elif len(ids) > 1:
            same_split.append({"sha256": digest, "split": splits.pop(), "table_ids": sorted(ids)})
    return _result("6 images across splits", problems, images=images, distinct_images=len(where),
                   shared_inside_one_split=same_split)


# --------------------------------------------------------------------------
# 7. rows inside regions
# --------------------------------------------------------------------------


def _inside(box, outer, tol: float = BOX_TOLERANCE_PT) -> bool:
    return (box[0] >= outer[0] - tol and box[1] >= outer[1] - tol
            and box[2] <= outer[2] + tol and box[3] <= outer[3] + tol)


def _inside_vertically(box, outer, tol: float = BOX_TOLERANCE_PT) -> bool:
    return box[1] >= outer[1] - tol and box[3] <= outer[3] + tol


def _overlaps_horizontally(box, outer) -> bool:
    return box[0] < outer[2] and box[2] > outer[0]


def check_rows_in_regions(bundle_dirs, tol: float = BOX_TOLERANCE_PT) -> dict:
    """Every printed row line lies inside its unit's regions.

    benchmark.export bundles: each line box of row_boxes_pt lies inside one of its
    region's source_boxes (strictly, give or take tol points). FEC bundles: each row
    box of source-audit.json lies on its page. HTML bundles: each requested row is
    rendered (row_indices) or listed as unresolved (unresolved_row_indices).
    """
    units = _corpus()
    problems = []
    pdf = Counter()
    outside_by_class = defaultdict(list)
    rows_without_box = []
    fec = Counter()
    html = Counter()
    unresolved = []
    for bundle, kind, entry, document in _exported_units(bundle_dirs):
        tid = entry["table_id"]
        requested = [row["index"] for row in document["rows"]]
        if kind == "benchmark.export":
            pdf["units"] += 1
            boxed_rows = set()
            for region in entry["regions"]:
                outers = region["source_boxes"]
                for row, boxes in region.get("row_boxes_pt", {}).items():
                    boxed_rows.add(int(row))
                    for box in boxes:
                        pdf["line_boxes"] += 1
                        if any(_inside(box, outer, tol) for outer in outers):
                            pdf["inside"] += 1
                            continue
                        # classify the miss: vertically inside a box but wider than it?
                        vertical = [o for o in outers if _inside_vertically(box, o, tol) and _overlaps_horizontally(box, o)]
                        if vertical:
                            o = vertical[0]
                            over = max(o[0] - box[0], box[2] - o[2])
                            cls = f"{entry.get('layout')}/{region['mode']}: line wider than its source box"
                            outside_by_class[cls].append((tid, int(row), round(over, 1), box, o))
                        else:
                            cls = f"{entry.get('layout')}/{region['mode']}: line outside every source box vertically"
                            outside_by_class[cls].append((tid, int(row), None, box, outers))
            missing = [r for r in requested if r not in boxed_rows]
            pdf["requested_rows"] += len(requested)
            pdf["rows_without_line_box"] += len(missing)
            if missing:
                rows_without_box.append({"table_id": tid, "rows": missing})
                problems.append(f"{tid}: requested rows {missing} have no printed line in the unit's regions")
        elif kind == "benchmark.fec":
            fec["units"] += 1
            audit = json.loads((bundle / "source-audit.json").read_bytes())
            pages = {region["page"]: region["page_size_pt"] for region in entry["regions"]}
            for block in audit["blocks"]:
                size = pages.get(block["page"])
                if size is None:
                    problems.append(f"{tid}: source-audit block on page {block['page']} has no region")
                    continue
                for row in block["rows"]:
                    fec["row_boxes"] += 1
                    if _inside(row["box_pt"], [0, 0, size[0], size[1]], tol):
                        fec["on_page"] += 1
                    else:
                        problems.append(f"{tid}: row {row['row']} box {row['box_pt']} is off page {block['page']}")
            covered = {row["row"] for block in audit["blocks"] for row in block["rows"]}
            for r in requested:
                if r not in covered:
                    problems.append(f"{tid}: requested row {r} has no box in source-audit.json")
        else:
            html["units"] += 1
            rendered = {r for region in entry["regions"] for r in region.get("row_indices", [])}
            listed = {r for region in entry["regions"] for r in region.get("unresolved_row_indices", [])}
            html["requested_rows"] += len(requested)
            html["rendered"] += sum(1 for r in requested if r in rendered)
            html["unresolved"] += sum(1 for r in requested if r not in rendered and r in listed)
            for r in requested:
                if r not in rendered and r not in listed:
                    problems.append(f"{tid}: requested row {r} is neither rendered nor listed as unresolved")
                elif r not in rendered:
                    cells = [c["id"] for c in units[tid]["cells"] if c["row"] == r]
                    unresolved.append({"table_id": tid, "row": r, "reference_cells": len(cells)})
                    if cells:
                        problems.append(f"{tid}: unresolved row {r} holds reference cells {cells}")
    pdf["outside"] = pdf["line_boxes"] - pdf["inside"]
    classes = []
    for cls, misses in sorted(outside_by_class.items()):
        overs = [m[2] for m in misses if m[2] is not None]
        classes.append({"class": cls, "line_boxes": len(misses), "units": len({m[0] for m in misses}),
                        "max_points_beyond_box": max(overs) if overs else None,
                        "examples": [{"table_id": m[0], "row": m[1], "line_box": m[3], "source_box": m[4]}
                                     for m in misses[:3]]})
        problems.append(f"{len(misses)} line boxes in {len({m[0] for m in misses})} units ({cls}) are not "
                        f"strictly inside a source box; first: {misses[0][0]} row {misses[0][1]}")
    weaker = sum(len(m) for cls, m in outside_by_class.items() if "wider" in cls)
    return _result(
        "7 rows inside regions", problems,
        pdf_bundles=dict(pdf), pdf_outside_classes=classes,
        pdf_vertically_inside_but_wider=weaker,
        pdf_rows_without_line_box=rows_without_box,
        fec_bundles=dict(fec), html_bundles=dict(html), html_unresolved_rows=unresolved,
    )


# --------------------------------------------------------------------------
# 8. baseline inputs
# --------------------------------------------------------------------------


def check_baseline_inputs(bundle_dirs, results_dir: Path = common.RESULTS,
                          expected=None) -> dict:
    """Every image the frozen baseline ran on is, byte for byte, the image in the bundles,
    and every image of an exported validation or test unit has a raw record."""
    expected = EXPECTED_RAW_RECORDS if expected is None else expected
    problems = []
    bundle_images = {}
    for bundle, _, entry, document in _exported_units(bundle_dirs):
        tid = entry["table_id"]
        if common.split_of(tid) == "development":
            continue
        folder = bundle / Path(entry["input"]).parent
        for region in entry["regions"]:
            digest = _sha256_file(folder / region["image"])
            if digest != region["sha256"]:
                problems.append(f"{tid}: image {region['image']} differs from the manifest's SHA-256")
            bundle_images[(tid, region["image"])] = digest
    counts = {}
    seen = set()
    for split in sorted(expected):
        records = sorted((Path(results_dir) / split / "raw").glob("*.json"))
        counts[split] = len(records)
        if len(records) != expected[split]:
            problems.append(f"{split}: {len(records)} raw records, expected {expected[split]}")
        for path in records:
            record = json.loads(path.read_bytes())
            key = (record["table_id"], record["image"])
            seen.add(key)
            if key not in bundle_images:
                problems.append(f"{split} raw record {path.name}: no bundle holds {key[1]} of {key[0]}")
            elif bundle_images[key] != record["image_sha256"]:
                problems.append(f"{split} raw record {path.name}: the baseline ran on a different image "
                                f"({record['image_sha256'][:12]}) than the bundle holds ({bundle_images[key][:12]})")
    for tid, image in sorted(set(bundle_images) - seen):
        problems.append(f"{tid}: image {image} has no raw record of the baseline run")
    return _result("8 baseline inputs", problems, raw_records=counts,
                   bundle_images_validation_and_test=len(bundle_images),
                   matched=len(set(bundle_images) & seen))


# --------------------------------------------------------------------------
# 9. repeats between months
# --------------------------------------------------------------------------


def _treasury_figures(month: str):
    """(table_id, slug, row label, value) of every Treasury cell of one statement month."""
    for tid, unit in _corpus().items():
        if common.statement_month(tid) != month:
            continue
        labels = {row["index"]: row["label"] for row in unit["rows"]}
        slug = tid.split("/", 1)[1][len(month) + 1:]
        for cell in unit["cells"]:
            yield tid, slug, labels[cell["row"]], cell["value"]


def repeat_counts(month: str, earlier_months, reading: str = "cells") -> tuple[int, int]:
    """(repeated, all) figures of four or more digits of one month.

    reading "cells": every cell counts, value compared numerically with its sign.
    reading "distinct": distinct (slug, row label, value) triples.
    reading "cells-abs" / "distinct-abs": as above, sign ignored.
    """
    absolute = reading.endswith("-abs")
    norm = (lambda v: abs(Decimal(v))) if absolute else Decimal
    earlier = {(slug, label, norm(value)) for m in earlier_months
               for _, slug, label, value in _treasury_figures(m)}
    keys = [(slug, label, norm(value)) for _, slug, label, value in _treasury_figures(month) if _digits(value) >= 4]
    if reading.startswith("distinct"):
        keys = sorted(set(keys))
    return sum(1 for key in keys if key in earlier), len(keys)


def value_alone_counts(month: str, earlier_months, reading: str = "cells") -> tuple[int, int]:
    """(equal to any earlier value, all) figures of four or more digits of one month."""
    absolute = reading.endswith("-abs")
    norm = (lambda v: abs(Decimal(v))) if absolute else Decimal
    earlier = {norm(value) for m in earlier_months for *_, value in _treasury_figures(m)}
    values = [norm(value) for *_, value in _treasury_figures(month) if _digits(value) >= 4]
    if reading.startswith("distinct"):
        values = sorted(set(values))
    return sum(1 for v in values if v in earlier), len(values)


def _percent(pair) -> int:
    return int((Decimal(100 * pair[0]) / pair[1]).quantize(Decimal(1), rounding="ROUND_HALF_UP")) if pair[1] else 0


def epa_containment(part_id: str = EPA_PART, whole_id: str = EPA_WHOLE, prefix: str = "Environmental Protection Agency: ") -> dict:
    """How much of one unit stands in another: row labels (the larger unit names the
    agency before the line, "Environmental Protection Agency: Other") and cells
    (same row label, same column index, equal value)."""
    units = _corpus()
    part, whole = units[part_id], units[whole_id]
    whole_rows = {r["label"]: r["index"] for r in whole["rows"]}

    def match(label):
        return whole_rows.get(label, whole_rows.get(prefix + label))

    row_map = {r["index"]: match(r["label"]) for r in part["rows"]}
    whole_cells = {(c["row"], c["col"]): Decimal(c["value"]) for c in whole["cells"]}
    found = sum(1 for c in part["cells"]
                if row_map[c["row"]] is not None and whole_cells.get((row_map[c["row"]], c["col"])) == Decimal(c["value"]))
    return {
        "cells_of_part": len(part["cells"]), "cells_found": found,
        "row_labels_of_part": len(part["rows"]), "row_labels_found": sum(1 for v in row_map.values() if v is not None),
        "row_labels_identical": sum(1 for r in part["rows"] if r["label"] in whole_rows),
        "columns_of_part": len(part["columns"]), "columns_of_whole": len(whole["columns"]),
    }


def check_repeats() -> dict:
    """Repeat shares between Treasury statements (rule of the 2026-11-27 review),
    the EPA containment and the units with repeated row labels.

    The three shares matched by unit and row are checked against the reading that
    reproduces them; the share by value alone (plan: 55.7%) is reported for
    information only, because no reading tried reproduces it.
    """
    problems = []
    dev = common.DEVELOPMENT_MONTHS
    cases = {
        "september_in_may_to_august": ("2026-09", dev),
        "october_in_may_to_august": ("2026-10", dev),
        "october_in_may_to_september": ("2026-10", dev + ("2026-09",)),
    }
    readings = {}
    for reading in ("cells", "distinct", "cells-abs", "distinct-abs"):
        readings[reading] = {}
        for name, (month, earlier) in cases.items():
            pair = repeat_counts(month, earlier, reading)
            readings[reading][name] = {"repeated": pair[0], "of": pair[1], "percent": _percent(pair)}
    for name, pair in EXPECTED_REPEATS.items():
        got = readings["cells"][name]
        if (got["repeated"], got["of"]) != pair:
            problems.append(f"{name}: {got['repeated']} of {got['of']}, expected {pair[0]} of {pair[1]}")
        if got["percent"] != EXPECTED_REPEAT_PERCENT[name]:
            problems.append(f"{name}: {got['percent']}%, the plan says {EXPECTED_REPEAT_PERCENT[name]}%")
    reproducing = [r for r, found in readings.items()
                   if all(found[n]["percent"] == EXPECTED_REPEAT_PERCENT[n] for n in cases)]

    value_alone = {}
    for reading in ("cells", "distinct", "cells-abs", "distinct-abs"):
        pair = value_alone_counts("2026-10", dev, reading)
        value_alone[reading] = {"equal": pair[0], "of": pair[1],
                                "percent": float((Decimal(100 * pair[0]) / pair[1]).quantize(Decimal("0.1")))}
    informational = [
        f"by value alone the plan says {PLAN_VALUE_ALONE_PERCENT}% of October's figures equal some May to August "
        f"value; no reading tried gives that (cells, sign kept: {value_alone['cells']['equal']} of "
        f"{value_alone['cells']['of']} = {value_alone['cells']['percent']}%; the highest is "
        f"{max(v['percent'] for v in value_alone.values())}%). Reported, not checked."
    ]

    epa = epa_containment()
    if epa["cells_found"] != epa["cells_of_part"] or epa["row_labels_found"] != epa["row_labels_of_part"]:
        problems.append(f"{EPA_PART} is not wholly inside {EPA_WHOLE}: {epa}")
    units = _corpus()
    repeated_label_units = sorted(
        tid for tid, unit in units.items() if len({r["label"] for r in unit["rows"]}) < len(unit["rows"])
    )
    if len(repeated_label_units) != EXPECTED_UNITS_WITH_REPEATED_ROW_LABELS:
        problems.append(f"row labels repeat inside {len(repeated_label_units)} units, "
                        f"the plan says {EXPECTED_UNITS_WITH_REPEATED_ROW_LABELS}")
    return _result(
        "9 repeats between months", problems,
        reading="cells: every cell with 4+ digits; same slug, same row label, equal value with sign, any column",
        readings=readings, readings_reproducing_plan=reproducing,
        value_alone=value_alone, informational=informational,
        epa_containment=epa, units_with_repeated_row_labels=len(repeated_label_units),
        repeated_row_label_units=repeated_label_units,
    )


# --------------------------------------------------------------------------
# all checks
# --------------------------------------------------------------------------


def run_all(bundle_dirs, log=print) -> dict:
    """Run every check over the corpus and the given bundle folders.

    Never raises: a check that stops with an error counts as failed and says why.
    """
    bundle_dirs = [Path(b) for b in bundle_dirs]
    jobs = [
        lambda: check_manifest(),
        lambda: check_synthetic_controls(),
        lambda: check_leak_list(bundle_dirs),
        lambda: check_notes_not_quoted(bundle_dirs),
        lambda: check_distinguishable(bundle_dirs),
        lambda: check_images_across_splits(bundle_dirs),
        lambda: check_rows_in_regions(bundle_dirs),
        lambda: check_baseline_inputs(bundle_dirs),
        lambda: check_repeats(),
    ]
    names = ["1 manifest and document split", "2 synthetic controls", "3 leak list", "4 notes not in model input",
             "5 distinguishable inputs", "6 images across splits", "7 rows inside regions", "8 baseline inputs",
             "9 repeats between months"]
    checks = []
    for name, job in zip(names, jobs):
        started = time.perf_counter()
        try:
            result = job()
        except Exception as error:  # noqa: BLE001 - the caller decides what a failure means
            result = _result(name, [f"the check stopped with an error: {type(error).__name__}: {error}"])
        result["seconds"] = round(time.perf_counter() - started, 1)
        checks.append(result)
        status = "passed" if result["passed"] else f"FAILED ({len(result['problems'])} problem(s))"
        log(f"check {result['name']}: {status} in {result['seconds']} s")
    return {"passed": all(c["passed"] for c in checks), "checks": checks}


def require(report: dict) -> None:
    """Stop with the problems of every failed check; return quietly when all passed."""
    failed = [check for check in report["checks"] if not check["passed"]]
    if not failed:
        return
    lines = [f"{len(failed)} acceptance check(s) failed:"]
    for check in failed:
        lines.append(f"- check {check['name']}:")
        lines += [f"    {problem}" for problem in check["problems"]]
    raise SystemExit("\n".join(lines))
