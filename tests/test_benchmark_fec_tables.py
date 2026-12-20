"""The seven single-page FEC test inputs, including the two halves of page 4."""

from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from benchmark import fec, fec_tables, text
from benchmark.dataset import checks, common

PREFIX = "fec/2024-presidential-general-"
ELECTORAL = PREFIX + "electoral"
BLOCK = PREFIX + "popular-block-"
# Page, figures, printed blanks, rows with no figure in the requested columns.
EXPECTED = {
    ELECTORAL: (1, 108, 49, 0),
    BLOCK + "1": (2, 75, 190, 15),
    BLOCK + "2": (3, 107, 211, 0),
    BLOCK + "3a": (4, 63, 96, 2),
    BLOCK + "3b": (4, 78, 81, 7),
    BLOCK + "4": (5, 79, 186, 0),
    BLOCK + "5": (6, 125, 140, 0),
}


def read(path):
    return json.loads(path.read_bytes())


@pytest.fixture(scope="module")
def bundles(tmp_path_factory):
    pytest.importorskip("pdfplumber")
    pytest.importorskip("pypdfium2")
    pytest.importorskip("PIL")
    dest = tmp_path_factory.mktemp("fec") / "all"
    assert fec_tables.main([str(dest), "--all"]) == 0
    return {read(path / "source-audit.json")["table_id"]: path for path in dest.iterdir()}


def test_only_the_seven_unexported_units_of_the_frozen_edition(bundles):
    assert set(bundles) == set(EXPECTED) == set(common.FEC_WITHOUT_EXPORTER)
    assert text.indistinguishable(bundles.values()) == []
    result = checks.check_rows_in_regions(bundles.values())
    assert result["passed"], result["problems"]
    assert result["fec_bundles"] == {"units": 7, "row_boxes": 371, "on_page": 371}


@pytest.mark.parametrize("table_id", EXPECTED)
def test_complete_grid_and_one_whole_page_per_unit(bundles, table_id):
    page, numbers, blanks, empty = EXPECTED[table_id]
    path = bundles[table_id]
    manifest = read(path / "manifest.json")
    assert manifest["split"] == "test" and manifest["family"] == "fec"
    entry, = manifest["units"]
    assert entry["table_id"] == table_id
    ref = path / entry["reference"]
    assert ref.read_bytes() == (fec.ROOT / "tables" / f"{table_id}.cells.json").read_bytes()
    assert fec.digest(ref) == entry["reference_sha256"]
    unit = read(ref)
    region, = entry["regions"]
    assert region["page"] == page and region["source_boxes"] == [[0, 0, 612, 1008]]
    assert region["mode"] == "whole_page"
    assert region["column_indices"] == [c["index"] for c in unit["columns"]]
    input_path = path / entry["input"]
    assert fec.digest(input_path) == entry["input_sha256"]
    assert fec.digest(input_path.parent / region["image"]) == region["sha256"]
    document = read(input_path)
    assert document == fec_tables.input_document(unit, [region["image"]])
    assert set(document) == {"table_id", "instruction", "images", "rows", "columns"}
    assert document["images"] == [region["image"]]
    assert document["rows"] == text.relabel(unit["rows"], table_id)
    assert document["columns"] == unit["columns"]
    assert "five printed blocks" not in document["instruction"]
    assert "270" not in document["instruction"]
    assert checks.leaked_figures(unit, document) == []

    audit = read(path / "source-audit.json")
    assert audit["matched_numbers"] == numbers == len(unit["cells"])
    assert audit["matched_blanks"] == blanks
    assert audit["positions_checked"] == numbers + blanks
    assert audit["mismatches"] == []
    block, = audit["blocks"]
    assert block["page"] == page
    assert block["column_labels"] == [c["label"] for c in document["columns"]]
    assert [(r["row"], r["label"]) for r in block["rows"]] == [
        (r["index"], r["label"]) for r in document["rows"]]
    assert sum(r["label_only_in_block"] for r in block["rows"]) == empty
    if table_id == ELECTORAL:
        assert "first column" in document["instruction"]
        assert block["rows"][-1]["free_standing_column"] == 1
        assert block["rows"][-1]["box_pt"][1] > block["rows"][-2]["box_pt"][3]
    else:
        assert "percent" in document["instruction"]
        assert document["rows"][-1]["label"] == "Percentage:"


def test_page_four_selects_the_correct_half_and_local_columns(bundles):
    a, b = [bundles[BLOCK + part] for part in ("3a", "3b")]
    regions = [read(path / "manifest.json")["units"][0]["regions"][0] for path in (a, b)]
    assert regions[0]["sha256"] == regions[1]["sha256"]
    assert [r["column_indices"] for r in regions] == [[1, 2, 3], [1, 2, 3]]
    assert [r["source_column_indices"] for r in regions] == [[1, 2, 3], [4, 5, 6]]
    rows = [{row["label"] for row in read(path / "source-audit.json")["blocks"][0]["rows"]
             if row["label_only_in_block"]} for path in (a, b)]
    assert rows[0] == {"DC", "TN"} and "WY" in rows[1] and "TN" not in rows[1]


def test_single_unit_repeats_batch_and_refuses_overwrite(bundles, tmp_path):
    def files(root):
        return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    dest = tmp_path / "one"
    assert fec_tables.main([str(dest), "--unit", BLOCK + "3b"]) == 0
    assert files(dest) == files(bundles[BLOCK + "3b"])
    with pytest.raises(FileExistsError):
        fec_tables.export(dest, BLOCK + "3a")
    assert files(dest) == files(bundles[BLOCK + "3b"])


@pytest.mark.parametrize("unit", [fec.PREFIX + "a", BLOCK + "3", "treasury-mts/probe", "../electoral"])
def test_other_ids_are_rejected_before_io(tmp_path, unit):
    with pytest.raises(ValueError, match="FEC"):
        fec_tables.export(tmp_path / "out", unit)
    assert not (tmp_path / "out").exists()


def test_source_errors_do_not_leave_a_partial_batch(monkeypatch, tmp_path, bundles):
    original = fec_tables.read_page

    def corrupt(page, unit):
        if unit["table_id"] == BLOCK + "1":
            unit = deepcopy(unit)
            next(c for c in unit["cells"] if c["row"] == 53 and c["col"] == 2)["value"] = "0.01"
        return original(page, unit)

    monkeypatch.setattr(fec_tables, "read_page", corrupt)
    with pytest.raises(ValueError, match="53"):
        fec_tables.export_all(tmp_path / "out")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("printed", ["", "0", "0.00", "0.0%", "0.01%", "0.00%%"])
def test_printed_zero_percentage_is_neither_a_blank_nor_a_count(printed):
    unit = {"table_id": BLOCK + "1", "cells": [{"row": 53, "col": 2, "value": "0.00"}]}
    with pytest.raises(ValueError, match="53"):
        fec_tables._audit(unit, {(53, 2): printed}, 53)


def test_reference_value_outside_the_printed_slots_is_rejected():
    unit = {"table_id": ELECTORAL, "cells": [{"row": 53, "col": 2, "value": "270"}]}
    with pytest.raises(ValueError, match="unplaced"):
        fec_tables._audit(unit, {(53, 1): "270"}, None)


@pytest.mark.parametrize("defect", ["heading", "duplicate", "row", "missing", "ambiguous"])
def test_ambiguous_or_incomplete_state_tables_fail(defect):
    unit = read(fec.ROOT / "tables" / f"{BLOCK}3b.cells.json")
    header = ["STATE", "KISHORE", "OLIVER", "PRESTON", "SKOUSEN", "SONSKI", "STEIN"]
    body = [[r["label"]] + [""] * 6 for r in text.relabel(unit["rows"])]
    if defect == "heading":
        header[4], header[5] = header[5], header[4]
    if defect == "duplicate":
        header[1] = header[4]
    if defect == "row":
        body[1][0] = body[0][0]
    if defect == "missing":
        body[1][5] = None
    table = SimpleNamespace(extract=lambda: [header, *body])
    page = SimpleNamespace(page_number=4, find_tables=lambda: [table, table] if defect == "ambiguous" else [table])
    with pytest.raises(ValueError, match="heading|columns|labels|grid|STATE table"):
        fec_tables.read_page(page, unit)


@pytest.mark.parametrize("tops", [[], [10], [21, 30]])
def test_threshold_must_appear_once_below_the_grid(tops):
    row = {"index": 53, "label": "Total Electoral Votes Needed to Win"}
    lines = [{"text": row["label"] + " = 270", "top": y} for y in tops]
    page = SimpleNamespace(extract_text_lines=lambda **kw: lines)
    with pytest.raises(ValueError, match="threshold"):
        fec_tables._threshold(page, 20, row)
