import json

import pytest

from benchmark.fec import PREFIX, ROOT, audit_positions, read_block


def test_fec_block_keeps_label_only_rows_under_split_headers():
    pdfplumber = pytest.importorskip("pdfplumber")
    unit = json.loads((ROOT / "tables" / f"{PREFIX}a.cells.json").read_bytes())
    with pdfplumber.open(ROOT / unit["source"]["path"]) as doc:
        block, positions = read_block(doc.pages[1], unit)
    assert block["column_labels"][2] == "DE LA CRUZ"
    assert block["rows"][0]["label"] == "AL" and block["rows"][0]["label_only_in_block"]
    assert positions[1, 3] == ""
    assert positions[3, 3] == "689"


def test_fec_source_audit_reports_wrong_columns_and_unresolved_tokens():
    unit = {"cells": [{"row": 1, "col": 2, "value": "77"}]}
    report = audit_positions(unit, {(1, 1): "77", (1, 2): "", (1, 3): "?", (1, 4): ""})
    assert report["matched_numbers"] == 0
    assert report["matched_blanks"] == 1
    assert [m["col"] for m in report["mismatches"]] == [1, 2, 3]
