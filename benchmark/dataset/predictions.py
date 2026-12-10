"""Stage 3: the baseline's prediction records, one per expected unit (80 validation, 256 test).

Everything comes from the saved runs under ``benchmark/results/granite-docling-258m``:
each run's ``freeze.json`` (fingerprints and the expected ids), the raw model
output of every image (``raw/<image>.txt`` and ``.json``), the adapter's placed
entries (``predictions/<table_id>.json``) and the run's own ``results.json``.
The scores are worked out again here with ``benchmark.scorer.score_unit`` and the
build stops if they differ from the published ``scores.json``.

Standard library only, except ``schema()`` and ``write()``, which need pyarrow.
"""

from __future__ import annotations

import json
from pathlib import Path

from benchmark import rescore
from benchmark.scorer import _number, score_unit

from . import common, parquet_io


SYSTEM = "granite-docling-258m"
ADAPTER_REVISION = 6
SYSTEM_NAME = f"{SYSTEM}+adapter-rev{ADAPTER_REVISION}"
RUN_SPLITS = ("validation", "test")
OUTPUT_DIR = Path("predictions") / SYSTEM
NO_PARSABLE_TABLE = ("The model's output gave no table the adapter could read, so the prediction is "
                     "empty and every reference cell of the unit counts as missing.")

STATUS_PLACED = "placed"
STATUS_NO_TABLE = "no_parsable_table"
STATUS_NOT_EXPORTED = "not_exported"

# Score fields copied from the scorer, in record order.
SCORE_FIELDS = (
    "reference_cells", "relations", "matches", "wrong", "missing", "extra", "positions", "invalid_values",
    "relations_passed", "relations_violated", "relations_unevaluable",
    "wrong_in_violated_relation", "wrong_standalone", "wrong_unflagged",
)
IMAGE_FIELDS = (
    "image", "page", "image_sha256", "raw_output", "raw_sha256", "finish", "prompt_tokens",
    "max_new_tokens", "generated_tokens", "elapsed_seconds", "gpu_peak_allocated_bytes",
    "gpu_peak_reserved_bytes",
)


def schema():
    """Arrow schema of one prediction record (needs pyarrow)."""
    import pyarrow as pa

    image = pa.struct([
        ("image", pa.string()), ("page", pa.int32()), ("image_sha256", pa.string()),
        ("raw_output", pa.string()), ("raw_sha256", pa.string()), ("finish", pa.string()),
        ("prompt_tokens", pa.int64()), ("max_new_tokens", pa.int64()), ("generated_tokens", pa.int64()),
        ("elapsed_seconds", pa.float64()), ("gpu_peak_allocated_bytes", pa.int64()),
        ("gpu_peak_reserved_bytes", pa.int64()),
    ])
    entry = pa.struct([
        ("row", pa.int32()), ("col", pa.int32()), ("value", pa.string()), ("normalized_value", pa.string()),
    ])
    fields = [
        ("table_id", pa.string()), ("family", pa.string()), ("split", pa.string()), ("partition", pa.string()),
        ("system", pa.string()), ("model", pa.string()), ("model_revision", pa.string()),
        ("model_instruction", pa.string()), ("adapter_revision", pa.int32()), ("adapter_sha256", pa.string()),
        ("scorer_sha256", pa.string()), ("exporter_commit", pa.string()), ("corpus_commit", pa.string()),
        ("freeze_written", pa.string()), ("dataset_revision", pa.string()),
        ("status", pa.string()), ("failure", pa.string()),
        ("images", pa.list_(image)),
        ("prediction", pa.list_(entry)),
        *((name, pa.int32()) for name in SCORE_FIELDS),
        ("structural_failure", pa.string()),
        ("violated_relation_indices", pa.list_(pa.int32())),
        ("exact", pa.bool_()),
        ("layout", pa.string()), ("cut_off", pa.bool_()), ("matched_rows", pa.int32()),
        ("requested_rows", pa.int32()), ("placement_rules_json", pa.string()), ("ambiguous_rows_json", pa.string()),
    ]
    return pa.schema(fields)


def normalized_value(value: str) -> str | None:
    """The number the scorer reads in a predicted value, as text; None when the scorer counts it invalid."""
    number = _number(value)
    return None if number is None else str(number)


def _read_json(path: Path):
    return json.loads(path.read_bytes())


def _fingerprints(freeze: dict) -> dict:
    hashes = freeze["hashes"]
    return {
        "model": freeze["model"],
        "model_revision": freeze["model_revision"],
        "model_instruction": freeze["instruction"],
        "adapter_revision": ADAPTER_REVISION,
        "adapter_sha256": hashes["benchmark/granite_adapter.py"],
        "scorer_sha256": hashes["benchmark/scorer.py"],
        "exporter_commit": freeze["commit"],
        "corpus_commit": common.CORPUS_COMMIT,
        "freeze_written": freeze["written"],
    }


def _image_order(raw: dict) -> tuple:
    """Reading order of a unit's images: by page number, then by image name (pages are null for HTML units)."""
    return (raw["page"] is None, raw["page"] or 0, raw["image"])


def _raw_records(run: Path) -> dict[str, list[dict]]:
    """Every image record of a run, grouped by unit and in reading order, with its raw output text."""
    by_unit: dict[str, list[dict]] = {}
    for path in sorted((run / "raw").glob("*.json")):
        raw = _read_json(path)
        data = path.with_suffix(".txt").read_bytes()
        try:
            text = data.decode("utf-8", errors="strict")
        except UnicodeDecodeError as error:
            raise ValueError(f"Raw output is not valid UTF-8: {path.with_suffix('.txt')}: {error}") from None
        if text.encode("utf-8") != data or common.sha256(data) != raw["raw_sha256"]:
            raise ValueError(f"Raw output does not give back its recorded bytes: {path.with_suffix('.txt')}")
        if raw["image"] != path.with_suffix(".png").name:
            raise ValueError(f"Raw record names another image: {path}")
        image = {key: raw[key] for key in IMAGE_FIELDS if key != "raw_output"}
        image["raw_output"] = text
        by_unit.setdefault(raw["table_id"], []).append({key: image[key] for key in IMAGE_FIELDS})
    for images in by_unit.values():
        images.sort(key=_image_order)
    return by_unit


def _placement(unit: dict, split: str) -> dict:
    """The run's own record of one unit: top level for test, adapter part under ``rev6`` for validation."""
    adapter = unit[f"rev{ADAPTER_REVISION}"] if split == "validation" else unit
    rules, ambiguous = adapter.get("rules"), adapter.get("ambiguous_rows")
    return {
        "layout": unit.get("layout"),
        "cut_off": unit.get("cut_off"),
        "matched_rows": adapter.get("matched_rows"),
        "requested_rows": adapter.get("requested_rows"),
        "placement_rules_json": None if rules is None else common.json_text(rules),
        "ambiguous_rows_json": None if ambiguous is None else common.json_text(ambiguous),
    }


def _run_records(split: str, dataset_revision: str | None, published: dict) -> list[dict]:
    run = common.RESULTS / split
    freeze = _read_json(run / "freeze.json")
    if freeze.get("adapter_revision", ADAPTER_REVISION) != ADAPTER_REVISION:
        raise ValueError(f"The {split} freeze names another adapter revision")
    fingerprints = _fingerprints(freeze)
    results = {unit["table_id"]: unit for unit in _read_json(run / "results.json")["units"]}
    export_failures_path = run / "export-failures.json"
    export_failures = _read_json(export_failures_path) if export_failures_path.exists() else {}
    scores = {unit["table_id"]: unit for unit in published[split]["units"]}
    raws = _raw_records(run)

    expected = rescore.expected_ids(run)
    ids = [table_id for _, table_id in expected]
    if set(raws) - set(ids):
        raise ValueError(f"Raw records of units the {split} freeze does not name: {sorted(set(raws) - set(ids))}")
    records = []
    for run_split, table_id in expected:
        unit = json.loads(common.unit_path(table_id).read_bytes())
        path = run / "predictions" / f"{table_id}.json"
        exists = path.exists()
        prediction = _read_json(path) if exists else None
        recorded = results[table_id]

        if not exists:
            status = STATUS_NOT_EXPORTED
            failure = recorded.get("failure")
            if not failure or recorded.get("exported") is not False:
                raise ValueError(f"{table_id} has no prediction file and no recorded export failure")
            if table_id in export_failures and export_failures[table_id] != failure:
                raise ValueError(f"{table_id}: results.json and export-failures.json disagree")
        elif prediction is None:
            status, failure = STATUS_NO_TABLE, NO_PARSABLE_TABLE
        elif isinstance(prediction, list):
            status, failure = STATUS_PLACED, None
        else:
            raise ValueError(f"{table_id}: prediction file holds neither a list nor null")
        if exists and recorded.get("failure"):
            raise ValueError(f"{table_id}: has a prediction file but the run recorded a failure")

        images = raws.get(table_id, [])
        if len(images) != (recorded.get("images") or 0):
            raise ValueError(f"{table_id}: {len(images)} raw records, the run recorded {recorded.get('images')}")

        score = score_unit(unit, prediction)
        check = {
            "table_id": table_id, "split": run_split, "prediction_file": exists,
            "structural_failure": score["structural_failure"],
            "reference_cells": score["matches"] + score["wrong"] + score["missing"],
            "relations": len(unit["relations"]),
            **{key: score[key] for key in rescore.COUNTS},
        }
        if scores.get(table_id) != check:
            raise ValueError(f"{table_id}: recomputed scores differ from scores.json")
        if status == STATUS_PLACED and score["structural_failure"] is not None:
            raise ValueError(f"{table_id}: placed prediction has a structural failure: {score['structural_failure']}")

        entries = None
        if status == STATUS_PLACED:
            entries = [{"row": entry["row"], "col": entry["col"], "value": entry["value"],
                        "normalized_value": normalized_value(entry["value"])} for entry in prediction]

        records.append({
            "table_id": table_id,
            "family": common.family_of(table_id),
            "split": split,
            "partition": common.partition_of(table_id),
            "system": SYSTEM_NAME,
            **fingerprints,
            "dataset_revision": dataset_revision,
            "status": status,
            "failure": failure,
            "images": images,
            "prediction": entries,
            **{key: check[key] for key in SCORE_FIELDS},
            "structural_failure": score["structural_failure"],
            "violated_relation_indices": list(score["violated_relation_indices"]),
            "exact": score["matches"] == score["positions"],
            **_placement(recorded, split),
        })
    return records


def build_records(dataset_revision: str | None = None) -> list[dict]:
    """The 336 prediction records: validation first, then test, each in the order of its freeze."""
    published = _read_json(common.RESULTS / "scores.json")["runs"]
    records = []
    for split in RUN_SPLITS:
        records.extend(_run_records(split, dataset_revision, published))
    return records


def write(records: list[dict], repo_dir: Path) -> dict:
    """Write one Parquet file per split under ``repo_dir/predictions/granite-docling-258m/``.

    Returns, for each file's path inside the repository, its name, record count, size and SHA-256.
    """
    out = {}
    table_schema = schema()
    for split in RUN_SPLITS:
        relative = OUTPUT_DIR / f"{split}-00000-of-00001.parquet"
        rows = [record for record in records if record["split"] == split]
        out[relative.as_posix()] = parquet_io.write(rows, table_schema, Path(repo_dir) / relative)
    return out


SUMMARY_KEYS = (
    "units", "exported_units", "prediction_files", "reference_cells", "matches", "wrong", "missing", "extra",
    "positions", "invalid_values", "exact_units", "not_exact_units", "not_exact_units_with_violation",
    "relations_passed", "relations_violated", "relations_unevaluable", "units_without_relations",
    "wrong_in_violated_relation", "wrong_standalone", "wrong_unflagged",
    "images", "images_at_token_limit", "no_parsable_table_units", "rows_matched", "rows_requested",
)


def summary(records: list[dict]) -> dict[str, dict]:
    """Counts for the results tables: per partition (in corpus order), then the validation and test totals."""
    rows: dict[str, dict] = {}
    for record in records:
        exact = record["exact"]
        for name in (record["partition"], record["split"]):
            row = rows.setdefault(name, dict.fromkeys(SUMMARY_KEYS, 0))
            row["units"] += 1
            row["exported_units"] += record["status"] != STATUS_NOT_EXPORTED
            row["prediction_files"] += record["status"] != STATUS_NOT_EXPORTED
            for key in ("reference_cells", "matches", "wrong", "missing", "extra", "positions", "invalid_values",
                        "relations_passed", "relations_violated", "relations_unevaluable",
                        "wrong_in_violated_relation", "wrong_standalone", "wrong_unflagged"):
                row[key] += record[key]
            row["exact_units"] += exact
            row["not_exact_units"] += not exact
            row["not_exact_units_with_violation"] += not exact and record["relations_violated"] > 0
            row["units_without_relations"] += record["relations"] == 0
            row["images"] += len(record["images"])
            row["images_at_token_limit"] += sum(image["finish"] == "token_limit" for image in record["images"])
            row["no_parsable_table_units"] += record["status"] == STATUS_NO_TABLE
            row["rows_matched"] += record["matched_rows"] or 0
            row["rows_requested"] += record["requested_rows"] or 0
    order = [name for name in common.PARTITIONS if name in rows] + [name for name in RUN_SPLITS if name in rows]
    return {name: rows[name] for name in order}
