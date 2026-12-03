import json
from pathlib import Path

import pytest

from benchmark.scorer import score_unit


ROOT = Path(__file__).resolve().parents[1]


def prediction_for(unit):
    return [{key: cell[key] for key in ("row", "col", "value")} for cell in unit["cells"]]


@pytest.fixture
def unit():
    return {
        "rows": [{"index": 2, "label": "Balance"}, {"index": 4, "label": "Balance"}],
        "columns": [{"index": col, "label": str(col)} for col in (3, 5, 7)],
        "cells": [
            {"id": "r2c3", "row": 2, "col": 3, "value": "-1234.50", "role": "leaf"},
            {"id": "r4c3", "row": 4, "col": 3, "value": "1235", "role": "leaf"},
            {"id": "r4c5", "row": 4, "col": 5, "value": "0.5", "role": "total"},
            {"id": "r2c7", "row": 2, "col": 7, "value": "8", "role": "standalone"},
        ],
        "relations": [{"type": "sum", "sources": ["r2c3", "r4c3"], "target": "r4c5"}],
    }


def test_june_schedule_e_round_trip_and_tolerance_boundary():
    path = ROOT / "tables/treasury-mts/2026-06-table6-schedule-e-guaranteed.cells.json"
    june = json.loads(path.read_bytes())
    prediction = prediction_for(june)
    exact = score_unit(june, prediction)
    assert exact["matches"] == exact["positions"] == 187
    assert exact["relations_passed"] == len(june["relations"])
    relation_index, relation = next(
        (i, r) for i, r in enumerate(june["relations"]) if r.get("target") == "r39c3"
    )
    entries = {f"r{e['row']}c{e['col']}": e for e in prediction}
    target = entries[relation["target"]]
    assert target["value"] == "310"
    target["value"] = "3,034"
    edited = score_unit(june, prediction)
    assert (edited["matches"], edited["positions"], edited["wrong_unflagged"]) == (186, 187, 1)
    assert edited["relations_passed"] == len(june["relations"])

    target["value"] = "310"
    contributor = entries[relation["sources"][0]]
    printed = int(contributor["value"])
    contributor["value"] = str(printed + 1)
    assert relation_index in score_unit(june, prediction)["violated_relation_indices"]
    contributor["value"] = str(printed - 1)
    assert relation_index not in score_unit(june, prediction)["violated_relation_indices"]


def test_position_union_normalization_and_missing_operand(unit):
    prediction = prediction_for(unit)
    prediction[0]["value"] = " (1,234.500) "
    prediction[1]["value"] = "+01235.00"
    prediction[2]["value"] = "(**)"
    prediction[3]["value"] = "9"
    prediction.extend([{"row": 4, "col": 7, "value": "6"}, {"row": 0, "col": 9, "value": "7"}])
    score = score_unit(unit, prediction)
    assert [score[k] for k in ("matches", "wrong", "missing", "extra", "positions")] == [2, 1, 1, 2, 6]
    assert score["structural_failure"] is None
    assert score["invalid_values"] == score["wrong_standalone"] == 1
    assert score["relations_unevaluable"] == 1
    assert score["relations_violated"] == score["relations_passed"] == 0


@pytest.mark.parametrize("value", ["nan", "Inf", "1e2", "١", "1_000", "1,23", "(-1)", ""])
def test_invalid_strings_are_empty_and_counted(unit, value):
    prediction = prediction_for(unit)
    prediction[0]["value"] = value
    score = score_unit(unit, prediction)
    assert score["structural_failure"] is None
    assert score["missing"] == score["invalid_values"] == score["relations_unevaluable"] == 1
    assert score["matches"] == 3


@pytest.mark.parametrize("bad", [
    None, {}, ["bad entry"], [{"row": True, "col": 3, "value": "1"}],
    [{"row": 2, "col": 3, "value": 1.0}],
    [{"row": 2, "col": 3, "value": "bad"}, {"row": 2, "col": 3, "value": "-1234.50"}],
])
def test_structural_failures_keep_whole_reference_denominator(unit, bad):
    score = score_unit(unit, bad)
    assert score["structural_failure"]
    assert score["matches"] == score["extra"] == score["wrong"] == 0
    assert score["positions"] == score["missing"] == len(unit["cells"])
    assert score["relations_unevaluable"] == 1


def test_closure_defaults_and_override(unit):
    prediction = prediction_for(unit)
    unit["relations"] = [
        {"type": "percent-closure", "sources": ["r2c3", "r4c3"]},
        {"type": "percent-closure", "sources": ["r2c3", "r4c3"], "total": "99.94", "tol": "0.02"},
    ]
    prediction[0]["value"] = "90"
    prediction[1]["value"] = "9.95"
    assert score_unit(unit, prediction)["relations_passed"] == 2
    prediction[1]["value"] = "9.94"
    score = score_unit(unit, prediction)
    assert score["violated_relation_indices"] == [0]
    assert score["wrong_in_violated_relation"] == 2
    prediction.pop(0)
    assert score_unit(unit, prediction)["relations_unevaluable"] == 2


def test_sum_stays_exact_beyond_default_decimal_precision(unit):
    prediction = prediction_for(unit)
    prediction[0]["value"] = prediction[2]["value"] = "1" + "0" * 40
    prediction[1]["value"] = "1"
    assert score_unit(unit, prediction)["violated_relation_indices"] == [0]


def test_empty_list_and_relation_free_unit(unit):
    unit["relations"] = []
    score = score_unit(unit, [])
    assert score["structural_failure"] is None
    assert score["matches"] == 0
    assert score["missing"] == score["positions"] == 4
    assert score["relations_passed"] == score["relations_violated"] == score["relations_unevaluable"] == 0
