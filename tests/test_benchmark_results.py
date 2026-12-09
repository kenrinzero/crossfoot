"""The saved baseline runs: a clean checkout reproduces the published counts."""

import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from benchmark import rescore


ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "benchmark" / "results" / "granite-docling-258m"
RUNS = {name: RESULTS / name for name in ("validation", "test")}
TEST_SPLITS = {"october": 80, "census-p60": 91, "omb": 55, "sec-10k": 12, "bls-cpi": 7, "fec": 11}


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def scored():
    return {name: rescore.score_run(run) for name, run in RUNS.items()}


def corpus_ids(family, prefix=""):
    return {f"{family}/{path.name.removesuffix('.cells.json')}"
            for path in (ROOT / "tables" / family).glob(f"{prefix}*.cells.json")}


def test_the_freezes_name_every_unit_of_their_splits():
    validation = rescore.expected_ids(RUNS["validation"])
    assert {table_id for _, table_id in validation} == corpus_ids("treasury-mts", "2026-09-")
    assert len(validation) == 80

    test = rescore.expected_ids(RUNS["test"])
    assert Counter(split for split, _ in test) == TEST_SPLITS
    by_split = {split: {t for s, t in test if s == split} for split in TEST_SPLITS}
    assert by_split["october"] == corpus_ids("treasury-mts", "2026-10-")
    for family in ("census-p60", "omb", "sec-10k", "bls-cpi", "fec"):
        assert by_split[family] == corpus_ids(family)


def test_rescoring_reproduces_the_published_scores(scored):
    published = json.loads((RESULTS / "scores.json").read_bytes())["runs"]
    assert set(published) == set(RUNS)
    for name, records in scored.items():
        assert published[name]["units"] == records
        assert published[name]["summary"] == rescore.summarize(records)


def test_published_counts(scored):
    def counts(row):
        return tuple(row[key] for key in ("units", "prediction_files", "positions", "matches", "wrong", "missing", "extra"))

    validation = rescore.summarize(scored["validation"])
    assert counts(validation["total"]) == (80, 80, 8363, 6673, 376, 1023, 291)
    test = rescore.summarize(scored["test"])
    assert list(test) == [*TEST_SPLITS, "total"]
    assert counts(test["october"]) == (80, 79, 6957, 5271, 177, 935, 574)
    assert counts(test["census-p60"]) == (91, 91, 10932, 2381, 109, 7964, 478)
    assert counts(test["omb"]) == (55, 52, 4081, 1179, 20, 2785, 97)
    assert counts(test["sec-10k"]) == (12, 12, 597, 393, 31, 172, 1)
    assert counts(test["bls-cpi"]) == (7, 7, 658, 640, 10, 8, 0)
    assert counts(test["fec"]) == (11, 4, 1136, 0, 0, 1136, 0)
    assert counts(test["total"]) == (256, 245, 24361, 9864, 347, 13000, 1150)


def test_rescoring_agrees_with_the_scores_each_run_recorded(scored):
    for name, records in scored.items():
        recorded = {unit["table_id"]: unit.get("rev6", unit)
                    for unit in json.loads((RUNS[name] / "results.json").read_bytes())["units"]}
        assert set(recorded) == {record["table_id"] for record in records}
        for record in records:
            then = recorded[record["table_id"]]
            assert (then["correct"], then["wrong"], then["missing"], then["extra"], then["invalid"]) == (
                record["matches"], record["wrong"], record["missing"], record["extra"], record["invalid_values"]
            ), record["table_id"]


def test_a_unit_without_a_prediction_keeps_its_cells_in_the_count(scored):
    absent = [record for record in scored["test"] if not record["prediction_file"]]
    assert len(absent) == 11
    for record in absent:
        assert record["structural_failure"] == "absent prediction"
        assert record["matches"] == record["extra"] == 0
        assert record["missing"] == record["positions"] == record["reference_cells"] > 0


def test_every_prediction_file_belongs_to_an_expected_id():
    for name, run in RUNS.items():
        expected = {table_id for _, table_id in rescore.expected_ids(run)}
        files = {path.relative_to(run / "predictions").with_suffix("").as_posix()
                 for path in (run / "predictions").rglob("*.json")}
        assert files <= expected
        assert len(files) == {"validation": 80, "test": 245}[name]


def test_raw_outputs_are_the_bytes_the_model_wrote():
    for name, images in (("validation", 100), ("test", 317)):
        records = sorted((RUNS[name] / "raw").glob("*.json"))
        assert len(records) == images
        for path in records:
            record = json.loads(path.read_bytes())
            assert sha256(path.with_suffix(".txt")) == record["raw_sha256"], path.name
            assert record["finish"] in ("eos", "token_limit")


def test_the_inference_script_is_the_one_both_freezes_name():
    digest = sha256(RESULTS / "run_inference.py")
    for run in RUNS.values():
        assert json.loads((run / "freeze.json").read_bytes())["inference_script_sha256"] == digest


def test_summarize_pools_counts_and_names_the_total_last():
    records = [
        {"table_id": "a", "split": "one", "prediction_file": True, "structural_failure": None,
         "reference_cells": 3, "relations": 1, **dict.fromkeys(rescore.COUNTS, 0),
         "matches": 3, "positions": 3},
        {"table_id": "b", "split": "two", "prediction_file": False, "structural_failure": "absent prediction",
         "reference_cells": 2, "relations": 0, **dict.fromkeys(rescore.COUNTS, 0),
         "missing": 2, "positions": 2},
        {"table_id": "c", "split": "one", "prediction_file": True, "structural_failure": None,
         "reference_cells": 2, "relations": 1, **dict.fromkeys(rescore.COUNTS, 0),
         "matches": 1, "wrong": 1, "extra": 1, "positions": 3, "relations_violated": 1},
    ]
    summary = rescore.summarize(records)
    assert list(summary) == ["one", "two", "total"]
    assert (summary["one"]["units"], summary["one"]["exact_units"], summary["one"]["incorrect_units"]) == (2, 1, 1)
    assert summary["one"]["incorrect_units_with_violation"] == 1
    assert (summary["two"]["absent_predictions"], summary["two"]["units_without_relations"]) == (1, 1)
    total = summary["total"]
    assert (total["units"], total["prediction_files"], total["matches"], total["positions"]) == (3, 2, 4, 8)
    assert rescore.share(total["matches"], total["positions"]) == "50.0%"
    assert rescore.share(0, 0) == "N/A"
