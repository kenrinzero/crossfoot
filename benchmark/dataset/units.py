"""Stage 2 of the dataset build: one record per corpus unit (661 records).

A record holds four kinds of columns:

- identity and provenance (where the table was printed, under which reuse terms),
- model input, the only columns a model may see (they start with ``input_``):
  the page images, the instruction, and the row and column labels,
- input provenance (how the images were made, or why a unit has none),
- answers (they start with ``reference_``): the transcribed cells, the
  arithmetic relations between them, and the unit file itself.

    records = build_records(bundles.load_index(dest))
    write(records, dest / "repo")
"""

from __future__ import annotations

import json
from pathlib import Path

from . import common, parquet_io


IMAGE_COLUMNS = ("input_images",)
DEFAULT_TOL = {"sum": "0", "percent-closure": "0.05"}
EXPORTERS = ("benchmark.export", "benchmark.fec", "benchmark.html_export")

# Keys a unit file may hold. A key outside these lists stops the build, so that
# nothing in a unit file can be dropped silently.
_UNIT_KEYS = {"table_id", "source", "columns", "rows", "cells", "relations", "unit_note"}
_SOURCE_KEYS = {"path", "table", "title", "period", "page"}
_CELL_KEYS = {"id", "row", "col", "value", "role", "unit", "why"}
_RELATION_KEYS = {"type", "sources", "target", "total", "tol", "why", "note"}
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def schema():
    """The Arrow schema of a unit record (columns in record order)."""
    import pyarrow as pa

    string, int32 = pa.string(), pa.int32()
    label = pa.struct([("index", int32), ("label", string)])
    region = pa.struct([
        ("image", string), ("sha256", string), ("width_px", int32), ("height_px", int32),
        ("page", int32), ("mode", string), ("fallback_reason", string), ("dpi", int32),
        ("details_json", string),
    ])
    cell = pa.struct([
        ("id", string), ("row", int32), ("col", int32), ("value", string), ("role", string),
        ("unit", string), ("why", string),
    ])
    relation = pa.struct([
        ("type", string), ("sources", pa.list_(string)), ("target", string), ("total", string),
        ("tol", string), ("effective_tol", string), ("why", string), ("note", string),
    ])
    return pa.schema([
        # Identity and provenance.
        ("table_id", string), ("family", string), ("split", string), ("partition", string),
        ("statement_month", string), ("period", string), ("source_path", string), ("source_url", string),
        ("source_sha256", string), ("source_bytes", pa.int64()), ("source_rights", string),
        ("source_page", int32), ("source_table", string), ("source_title", string),
        ("corpus_commit", string),
        # Model input.
        ("input_images", pa.list_(parquet_io.image_type())), ("input_instruction", string),
        ("input_rows", pa.list_(label)), ("input_columns", pa.list_(label)),
        # Input provenance.
        ("export_status", string), ("export_failure", string), ("exporter", string), ("layout", string),
        ("export_input_sha256", string), ("regions", pa.list_(region)), ("render_json", string),
        # Answers.
        ("reference_cells", pa.list_(cell)), ("reference_relations", pa.list_(relation)),
        ("reference_unit_note", string), ("reference_unit_json", string), ("reference_unit_sha256", string),
        ("n_rows", int32), ("n_columns", int32), ("n_cells", int32), ("n_relations", int32),
        ("n_standalone_cells", int32), ("sourcecheck_exceptions_json", string),
    ])


# The record's columns in order (the same as schema(), readable without pyarrow).
COLUMNS = (
    "table_id", "family", "split", "partition", "statement_month", "period", "source_path", "source_url",
    "source_sha256", "source_bytes", "source_rights", "source_page", "source_table", "source_title",
    "corpus_commit",
    "input_images", "input_instruction", "input_rows", "input_columns",
    "export_status", "export_failure", "exporter", "layout", "export_input_sha256", "regions", "render_json",
    "reference_cells", "reference_relations", "reference_unit_note", "reference_unit_json",
    "reference_unit_sha256", "n_rows", "n_columns", "n_cells", "n_relations", "n_standalone_cells",
    "sourcecheck_exceptions_json",
)


def _check_keys(what: str, value: dict, allowed: set) -> None:
    unknown = set(value) - allowed
    if unknown:
        raise ValueError(f"{what} has keys the dataset does not describe: {sorted(unknown)}")


def read_unit(table_id: str) -> tuple[bytes, str, dict]:
    """The unit file's bytes, its exact text (strict UTF-8) and its parsed content."""
    data = common.unit_path(table_id).read_bytes()
    text = data.decode("utf-8", errors="strict")
    if text.encode("utf-8") != data:
        raise ValueError(f"{table_id}: the unit text does not encode back to the file's bytes")
    unit = json.loads(text)
    if unit.get("table_id") != table_id:
        raise ValueError(f"{table_id}: the unit file names {unit.get('table_id')!r}")
    _check_keys(table_id, unit, _UNIT_KEYS)
    _check_keys(f"{table_id} source", unit["source"], _SOURCE_KEYS)
    return data, text, unit


def reference_cells(unit: dict) -> list[dict]:
    """The unit's cells as typed records (missing optional fields become None)."""
    cells = []
    for cell in unit["cells"]:
        _check_keys(f"{unit['table_id']} cell {cell.get('id')}", cell, _CELL_KEYS)
        cells.append({"id": cell["id"], "row": cell["row"], "col": cell["col"], "value": cell["value"],
                      "role": cell["role"], "unit": cell.get("unit"), "why": cell.get("why")})
    return cells


def reference_relations(unit: dict) -> list[dict]:
    """The unit's relations as typed records, with the tolerance the scorer applies."""
    relations = []
    for relation in unit["relations"]:
        _check_keys(f"{unit['table_id']} relation", relation, _RELATION_KEYS)
        tol = relation.get("tol")
        if tol is not None and not isinstance(tol, str):
            raise ValueError(f"{unit['table_id']}: a relation tolerance is not text: {tol!r}")
        relations.append({
            "type": relation["type"], "sources": list(relation["sources"]), "target": relation.get("target"),
            "total": relation.get("total"), "tol": tol,
            "effective_tol": tol if tol is not None else DEFAULT_TOL[relation["type"]],
            "why": relation.get("why"), "note": relation.get("note"),
        })
    return relations


def sourcecheck_exceptions() -> dict[str, list[dict]]:
    """tools/sourcecheck-exceptions.json by unit: each entry with its kind, in file order."""
    data = json.loads((common.ROOT / "tools" / "sourcecheck-exceptions.json").read_bytes())
    by_unit: dict[str, list[dict]] = {}
    for kind, entries in data.items():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            by_unit.setdefault(entry["unit"], []).append({"kind": kind, **entry})
    return by_unit


def png_size(data: bytes) -> tuple[int, int]:
    """Width and height from a PNG file's header (no image decoding)."""
    if data[:8] != _PNG_SIGNATURE or data[12:16] != b"IHDR":
        raise ValueError("Not a PNG file")
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def render_settings(entry: dict) -> dict:
    """The bundle-level settings that decide how the images of a unit were made."""
    manifest, exporter = entry["bundle_manifest"], entry["exporter"]
    if exporter == "benchmark.export":
        return {"dpi": manifest["dpi"], "packages": manifest["packages"], "layout": entry["layout"],
                "layout_rule": manifest["layouts"][entry["layout"]]}
    if exporter == "benchmark.fec":
        return {"dpi": manifest["dpi"], "packages": manifest["packages"], "region_rule": manifest["region_rule"],
                "exporter_sha256": manifest["exporter_sha256"]}
    if exporter == "benchmark.html_export":
        return {"region_rule": manifest["region_rule"], "renderer": manifest["renderer"],
                "exporter_sha256": manifest["exporter_sha256"]}
    raise ValueError(f"Unknown exporter {exporter!r}")


def _labels(items, what) -> list[dict]:
    out = []
    for item in items:
        if set(item) != {"index", "label"}:
            raise ValueError(f"{what}: a label entry has keys {sorted(item)}")
        out.append({"index": item["index"], "label": item["label"]})
    return out


def _region(table_id: str, region: dict, data: bytes) -> dict:
    digest = common.sha256(data)
    if digest != region["sha256"]:
        raise ValueError(f"{table_id}: image {region['image']} has SHA-256 {digest}, "
                         f"the bundle manifest says {region['sha256']}")
    width, height = png_size(data)
    if [width, height] != list(region["image_size_px"]):
        raise ValueError(f"{table_id}: image {region['image']} is {width}x{height} px, "
                         f"the bundle manifest says {region['image_size_px']}")
    return {"image": region["image"], "sha256": digest, "width_px": width, "height_px": height,
            "page": region.get("page"), "mode": region["mode"], "fallback_reason": region.get("fallback_reason"),
            "dpi": region.get("dpi"), "details_json": common.json_text(region)}


def _input_columns(table_id: str, entry: dict) -> dict:
    """The model-input and input-provenance columns of one unit."""
    status = entry["status"]
    base = {"export_status": status, "export_failure": entry["message"], "exporter": entry["exporter"],
            "layout": entry["layout"]}
    if status != "exported":
        if status not in ("export_failed", "no_exporter") or not entry["message"]:
            raise ValueError(f"{table_id}: status {status!r} without a message")
        return dict(base, input_images=[], input_instruction=None, input_rows=None, input_columns=None,
                    export_input_sha256=None, regions=[], render_json=None)
    if entry["exporter"] not in EXPORTERS:
        raise ValueError(f"{table_id}: unknown exporter {entry['exporter']!r}")
    bundle, unit = Path(entry["bundle_path"]), entry["unit"]
    if unit["table_id"] != table_id:
        raise ValueError(f"{table_id}: the index entry describes {unit['table_id']}")
    if entry["bundle_manifest"]["corpus_commit"] != common.CORPUS_COMMIT:
        raise ValueError(f"{table_id}: bundle made from corpus {entry['bundle_manifest']['corpus_commit']}")
    input_path = bundle / unit["input"]
    input_bytes = input_path.read_bytes()
    input_sha = common.sha256(input_bytes)
    if input_sha != unit["input_sha256"]:
        raise ValueError(f"{table_id}: input.json differs from the bundle manifest")
    document = json.loads(input_bytes)
    if document.get("table_id") != table_id:
        raise ValueError(f"{table_id}: input.json names {document.get('table_id')!r}")
    names = [region["image"] for region in unit["regions"]]
    if document["images"] != names or len(set(names)) != len(names) or not names:
        raise ValueError(f"{table_id}: input.json images {document['images']} differ from the regions {names}")
    images, regions = [], []
    for region in unit["regions"]:
        data = (input_path.parent / region["image"]).read_bytes()
        regions.append(_region(table_id, region, data))
        # A neutral name: the exporter's file name holds the unit's name and page, which
        # the model input must not carry. It stays in the regions column (provenance).
        images.append({"bytes": data, "path": f"image-{len(images) + 1}.png"})
    return dict(base, input_images=images, input_instruction=document["instruction"],
                input_rows=_labels(document["rows"], f"{table_id} input rows"),
                input_columns=_labels(document["columns"], f"{table_id} input columns"),
                export_input_sha256=input_sha, regions=regions,
                render_json=common.json_text(render_settings(entry)))


def unit_record(table_id: str, entry: dict, ledger: dict, exceptions: dict) -> dict:
    """The record of one unit from its index entry (see bundles.load_index)."""
    data, text, unit = read_unit(table_id)
    source = unit["source"]
    row = ledger.get(source["path"])
    if row is None:
        raise ValueError(f"{table_id}: source {source['path']} is not in the ledger")
    if entry["status"] == "exported":
        if entry["unit"]["source"]["sha256"] != row["sha256"]:
            raise ValueError(f"{table_id}: the bundle's source SHA-256 differs from the ledger")
        if entry["unit"]["reference_sha256"] != common.sha256(data):
            raise ValueError(f"{table_id}: the bundle's reference copy differs from the unit file")
    cells = reference_cells(unit)
    unit_exceptions = exceptions.get(table_id)
    record = {
        "table_id": table_id, "family": common.family_of(table_id), "split": common.split_of(table_id),
        "partition": common.partition_of(table_id), "statement_month": common.statement_month(table_id),
        "period": source["period"], "source_path": source["path"], "source_url": row["url"],
        "source_sha256": row["sha256"], "source_bytes": row["bytes"], "source_rights": common.rights(source["path"]),
        "source_page": source.get("page"), "source_table": source["table"], "source_title": source.get("title"),
        "corpus_commit": common.CORPUS_COMMIT,
        **_input_columns(table_id, entry),
        "reference_cells": cells, "reference_relations": reference_relations(unit),
        "reference_unit_note": unit.get("unit_note"), "reference_unit_json": text,
        "reference_unit_sha256": common.sha256(data),
        "n_rows": len(unit["rows"]), "n_columns": len(unit["columns"]), "n_cells": len(cells),
        "n_relations": len(unit["relations"]),
        "n_standalone_cells": sum(cell["role"] == "standalone" for cell in cells),
        "sourcecheck_exceptions_json": common.json_text(unit_exceptions) if unit_exceptions else None,
    }
    if set(record) != set(COLUMNS) or len(record) != len(COLUMNS):
        raise AssertionError(f"{table_id}: record columns differ from the dataset's columns")
    return {name: record[name] for name in COLUMNS}


def build_records(index: dict, table_ids=None) -> list[dict]:
    """The unit records in dataset order (split, partition, table id).

    By default every corpus unit, and the index must cover each of them; tests
    may pass a few table_ids. Images are read one unit at a time.
    """
    corpus = common.corpus_ids()
    if table_ids is None:
        table_ids = corpus
        if len(corpus) != common.EXPECTED_UNITS:
            raise ValueError(f"The corpus has {len(corpus)} units, expected {common.EXPECTED_UNITS}")
    missing = [table_id for table_id in table_ids if table_id not in index["units"]]
    if missing:
        raise ValueError(f"The index has no entry for {missing}")
    ledger, exceptions = common.ledger(), sourcecheck_exceptions()
    return [unit_record(table_id, index["units"][table_id], ledger, exceptions)
            for table_id in sorted(table_ids, key=common.sort_key)]


def write(records: list[dict], repo_dir: Path) -> dict:
    """Write repo_dir/data/<split>-00000-of-00001.parquet for each split.

    Returns {split: {file, records, bytes, sha256}}. The records must already be
    in dataset order.
    """
    keys = [common.sort_key(record["table_id"]) for record in records]
    if keys != sorted(keys) or len(set(keys)) != len(keys):
        raise ValueError("Records are not in dataset order or repeat a unit")
    out = {}
    for split in common.SPLITS:
        rows = [record for record in records if record["split"] == split]
        path = Path(repo_dir) / "data" / f"{split}-00000-of-00001.parquet"
        out[split] = parquet_io.write(rows, schema(), path, IMAGE_COLUMNS)
    return out
