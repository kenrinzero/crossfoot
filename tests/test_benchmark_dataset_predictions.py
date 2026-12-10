"""Prediction records of the Hugging Face dataset: they reproduce the saved baseline runs."""

import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from benchmark import rescore
from benchmark.dataset import common, predictions


RESULTS = common.RESULTS
RUNS = {name: RESULTS / name for name in ("validation", "test")}
SUMMARY_COLUMNS = ("units", "exported_units", "reference_cells", "matches", "wrong", "missing", "extra", "positions")
ARITHMETIC_COLUMNS = ("units", "exact_units", "not_exact_units", "not_exact_units_with_violation",
                      "relations_passed", "relations_violated", "relations_unevaluable", "units_without_relations")
WRONG_COLUMNS = ("wrong", "wrong_in_violated_relation", "wrong_standalone", "wrong_unflagged")

# Typed from benchmark/results/granite-docling-258m/README.md.
README_RESULTS = {
    "validation": (80, 80, 8072, 6673, 376, 1023, 291, 8363),
    "treasury-2026-10": (80, 79, 6383, 5271, 177, 935, 574, 6957),
    "census-p60": (91, 91, 10454, 2381, 109, 7964, 478, 10932),
    "omb": (55, 52, 3984, 1179, 20, 2785, 97, 4081),
    "sec-10k": (12, 12, 596, 393, 31, 172, 1, 597),
    "bls-cpi": (7, 7, 658, 640, 10, 8, 0, 658),
    "fec": (11, 4, 1136, 0, 0, 1136, 0, 1136),
    "test": (256, 245, 23211, 9864, 347, 13000, 1150, 24361),
}
README_ARITHMETIC = {
    "validation": (80, 27, 53, 28, 1347, 84, 334, 1),
    "treasury-2026-10": (80, 26, 54, 18, 1056, 35, 277, 7),
    "census-p60": (91, 0, 91, 5, 186, 8, 936, 22),
    "omb": (55, 2, 53, 0, 182, 0, 558, 7),
    "sec-10k": (12, 0, 12, 1, 49, 1, 94, 2),
    "bls-cpi": (7, 6, 1, 1, 198, 2, 10, 0),
    "fec": (11, 0, 11, 0, 0, 0, 77, 0),
    "test": (256, 34, 222, 25, 1671, 46, 1952, 38),
}
README_WRONG = {
    "validation": (376, 183, 54, 139),
    "treasury-2026-10": (177, 70, 9, 98),
    "census-p60": (109, 24, 74, 11),
    "omb": (20, 0, 3, 17),
    "sec-10k": (31, 1, 0, 30),
    "bls-cpi": (10, 4, 0, 6),
    "fec": (0, 0, 0, 0),
    "test": (347, 99, 86, 162),
}
# Images, images stopped at the output limit, units with no parsable table (inference table).
README_INFERENCE = {
    "validation": (100, 2, 1),
    "treasury-2026-10": (94, 8, 1),
    "census-p60": (109, 52, 23),
    "omb": (75, 3, 0),
    "sec-10k": (12, 0, 0),
    "bls-cpi": (7, 0, 0),
    "fec": (20, 0, 0),
    "test": (317, 63, 24),
}
# Partition names of tests/test_benchmark_results.py::test_published_counts.
RESULTS_NAMES = {"october": "treasury-2026-10", "census-p60": "census-p60", "omb": "omb",
                 "sec-10k": "sec-10k", "bls-cpi": "bls-cpi", "fec": "fec"}


@pytest.fixture(scope="module")
def records():
    return predictions.build_records()


@pytest.fixture(scope="module")
def summary(records):
    return predictions.summary(records)


def test_one_record_per_expected_id_in_freeze_order(records):
    assert len(records) == 336
    assert Counter(record["split"] for record in records) == {"validation": 80, "test": 256}
    expected = [table_id for name in ("validation", "test") for _, table_id in rescore.expected_ids(RUNS[name])]
    assert [record["table_id"] for record in records] == expected
    for record in records:
        assert record["partition"] == common.partition_of(record["table_id"])
        assert record["split"] == common.split_of(record["table_id"])
        assert record["system"] == "granite-docling-258m+adapter-rev6"
        assert record["corpus_commit"] == common.CORPUS_COMMIT


def test_fingerprints_come_from_each_freeze(records):
    for record in records:
        freeze = json.loads((RUNS[record["split"]] / "freeze.json").read_bytes())
        assert record["adapter_sha256"] == freeze["hashes"]["benchmark/granite_adapter.py"]
        assert record["scorer_sha256"] == freeze["hashes"]["benchmark/scorer.py"]
        assert (record["exporter_commit"], record["freeze_written"]) == (freeze["commit"], freeze["written"])
        assert (record["model"], record["model_revision"]) == (freeze["model"], freeze["model_revision"])
        assert record["model_instruction"] == freeze["instruction"]
        assert record["adapter_revision"] == 6


def test_statuses(records):
    assert Counter(r["status"] for r in records if r["split"] == "validation") == {
        "placed": 79, "no_parsable_table": 1}
    assert Counter(r["status"] for r in records if r["split"] == "test") == {
        "placed": 221, "no_parsable_table": 24, "not_exported": 11}
    failures = json.loads((RUNS["test"] / "export-failures.json").read_bytes())
    for record in records:
        if record["status"] == "placed":
            assert record["failure"] is None and isinstance(record["prediction"], list)
        else:
            assert record["failure"] and record["prediction"] is None
        if record["status"] == "not_exported":
            assert record["images"] == [] and record["layout"] is None
            assert failures.get(record["table_id"], record["failure"]) == record["failure"]


def test_scores_equal_the_published_scores(records):
    published = json.loads((RESULTS / "scores.json").read_bytes())["runs"]
    by_id = {unit["table_id"]: unit for run in published.values() for unit in run["units"]}
    assert len(by_id) == 336
    for record in records:
        unit = by_id[record["table_id"]]
        for key in (*rescore.COUNTS, "structural_failure", "reference_cells", "relations"):
            assert record[key] == unit[key], (record["table_id"], key)
        assert record["exact"] == (record["matches"] == record["positions"])
        assert (record["status"] != "not_exported") == unit["prediction_file"]


def test_published_counts(summary):
    def counts(row):
        return tuple(row[key] for key in ("units", "prediction_files", "positions", "matches", "wrong", "missing", "extra"))

    assert counts(summary["validation"]) == (80, 80, 8363, 6673, 376, 1023, 291)
    assert counts(summary["treasury-2026-09"]) == counts(summary["validation"])
    expected = {
        "october": (80, 79, 6957, 5271, 177, 935, 574),
        "census-p60": (91, 91, 10932, 2381, 109, 7964, 478),
        "omb": (55, 52, 4081, 1179, 20, 2785, 97),
        "sec-10k": (12, 12, 597, 393, 31, 172, 1),
        "bls-cpi": (7, 7, 658, 640, 10, 8, 0),
        "fec": (11, 4, 1136, 0, 0, 1136, 0),
    }
    for name, row in expected.items():
        assert counts(summary[RESULTS_NAMES[name]]) == row, name
    assert counts(summary["test"]) == (256, 245, 24361, 9864, 347, 13000, 1150)


@pytest.mark.parametrize("table, columns", [
    (README_RESULTS, SUMMARY_COLUMNS), (README_ARITHMETIC, ARITHMETIC_COLUMNS),
    (README_WRONG, WRONG_COLUMNS),
    (README_INFERENCE, ("images", "images_at_token_limit", "no_parsable_table_units")),
])
def test_summary_reproduces_the_readme_tables(summary, table, columns):
    for name, row in table.items():
        assert tuple(summary[name][key] for key in columns) == row, name


def test_images_and_raw_outputs(records):
    assert sum(len(r["images"]) for r in records if r["split"] == "validation") == 100
    assert sum(len(r["images"]) for r in records if r["split"] == "test") == 317
    for record in records:
        pages = [image["page"] for image in record["images"] if image["page"] is not None]
        assert pages == sorted(pages)
        for image in record["images"]:
            data = (RUNS[record["split"]] / "raw" / image["image"]).with_suffix(".txt").read_bytes()
            assert image["raw_output"].encode("utf-8") == data
            assert hashlib.sha256(data).hexdigest() == image["raw_sha256"]
            assert image["finish"] in ("eos", "token_limit")


def test_normalized_value_is_the_scorers_reading(records):
    assert predictions.normalized_value("1,234") == "1234"
    assert predictions.normalized_value("(12)") == "-12"
    assert predictions.normalized_value("-0.50") == "-0.50"
    assert predictions.normalized_value("*1.0") is None
    assert predictions.normalized_value("Theil") is None
    invalid = sum(entry["normalized_value"] is None for r in records for entry in r["prediction"] or [])
    assert invalid == sum(r["invalid_values"] for r in records)


def test_dataset_revision_is_null_unless_given(records):
    assert {record["dataset_revision"] for record in records} == {None}
    given = predictions.build_records(dataset_revision="abc123")
    assert {record["dataset_revision"] for record in given} == {"abc123"}


def test_parquet_round_trip_and_identical_rebuild(records, tmp_path):
    pytest.importorskip("pyarrow")
    from benchmark.dataset import parquet_io

    first = predictions.write(records, tmp_path / "one")
    second = predictions.write(records, tmp_path / "two")
    assert list(first) == ["predictions/granite-docling-258m/validation-00000-of-00001.parquet",
                           "predictions/granite-docling-258m/test-00000-of-00001.parquet"]
    assert first == second
    assert [info["records"] for info in first.values()] == [80, 256]
    back = [row for path in first for row in parquet_io.read(tmp_path / "one" / Path(path))]
    assert back == records
