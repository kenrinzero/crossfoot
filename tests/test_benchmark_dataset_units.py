"""Unit records of the Hugging Face dataset (benchmark.dataset.units and .bundles)."""

import json
import re
from collections import Counter

import pytest

from benchmark.dataset import bundles, common, units


OCTOBER_PDF = "sources/treasury-mts/mts-202610.pdf"
EDGAR_PAGE = re.compile(r"^https://(www\.)?sec\.gov/Archives/edgar/data/\d+/\d+/R\d+\.htm$")


def fake_png(width, height, tail=b""):
    """A PNG signature and header with the given size (enough for units.png_size)."""
    header = width.to_bytes(4, "big") + height.to_bytes(4, "big") + bytes([8, 2, 0, 0, 0])
    return b"\x89PNG\r\n\x1a\n" + len(header).to_bytes(4, "big") + b"IHDR" + header + b"\0\0\0\0" + tail


def no_input_index(table_ids):
    return {"units": {table_id: {"table_id": table_id, "status": "no_exporter", "message": "no input here",
                                 "exporter": None, "layout": None, "bundle": None, "bundle_path": None,
                                 "bundle_manifest": None, "unit": None} for table_id in table_ids}}


@pytest.fixture(scope="module")
def all_records():
    """All 661 records built without images (every unit marked as having no input)."""
    return units.build_records(no_input_index(common.corpus_ids()))


def test_ledger_urls():
    ledger = common.ledger()
    assert all(row["url"].startswith("https://") for row in ledger.values())
    assert ledger[OCTOBER_PDF]["url"].startswith("https://fiscaldata.treasury.gov/")
    lines = (common.ROOT / "sources" / "SOURCES.md").read_text(encoding="utf-8").splitlines()
    same = [line.split("|")[1].strip(" `") for line in lines if line.startswith("| `sources/") and "same accession" in line]
    assert len(same) >= 8
    for path in same:
        assert EDGAR_PAGE.match(ledger[path]["url"]), path
    from benchmark import html_export

    html_ids = [table_id for table_id in common.corpus_ids() if common.family_of(table_id) in ("sec-10k", "bls-cpi")]
    assert len(html_ids) == 19
    for table_id in html_ids:
        path = json.loads(common.unit_path(table_id).read_bytes())["source"]["path"]
        assert ledger[path]["url"] == html_export.source_from_ledger(path)["url"]


def test_split_and_partition_counts():
    ids = common.corpus_ids()
    assert len(ids) == common.EXPECTED_UNITS
    assert Counter(map(common.split_of, ids)) == common.EXPECTED_SPLIT_UNITS
    assert Counter(map(common.partition_of, ids)) == common.EXPECTED_PARTITION_UNITS
    assert len(bundles.plan()) == 9 + 19
    assert set(common.FEC_WITHOUT_EXPORTER) <= set(ids)


def test_records_from_a_small_index(tmp_path):
    ids = common.corpus_ids()
    exported = next(table_id for table_id in ids if table_id.startswith("treasury-mts/2026-05-"))
    failed, missing = "omb/budget-appendix-fy2027-leg-aoc-capitol-visitor-center", common.FEC_WITHOUT_EXPORTER[0]
    unit_bytes = common.unit_path(exported).read_bytes()
    unit = json.loads(unit_bytes)
    bundle = tmp_path / "bundles" / "treasury-development"
    input_dir = bundle / "inputs" / exported
    input_dir.mkdir(parents=True)
    pngs = {"a-p1.png": fake_png(10, 20, b"one"), "a-p2.png": fake_png(30, 40, b"two")}
    for name, data in pngs.items():
        (input_dir / name).write_bytes(data)
    rows = [{"index": row["index"], "label": row["label"]} for row in unit["rows"]]
    columns = [{"index": col["index"], "label": col["label"]} for col in unit["columns"]]
    document = {"table_id": exported, "images": list(pngs), "instruction": "Read the table.",
                "rows": rows, "columns": columns}
    input_bytes = json.dumps(document).encode("utf-8")
    (input_dir / "input.json").write_bytes(input_bytes)
    regions = [{"page": number, "image": name, "mode": "header_and_sections", "fallback_reason": None, "dpi": 150,
                "image_size_px": list(units.png_size(data)), "sha256": common.sha256(data), "extra": [number]}
               for number, (name, data) in enumerate(pngs.items(), 1)]
    ledger = common.ledger()
    manifest = {
        "corpus_commit": common.CORPUS_COMMIT, "dpi": 150, "packages": {"pillow": "x"},
        "layouts": {"table5": "a layout rule"},
        "units": [{"table_id": exported, "layout": "table5",
                   "source": {"path": unit["source"]["path"], "url": "https://[U.S.",
                              "sha256": ledger[unit["source"]["path"]]["sha256"]},
                   "input": f"inputs/{exported}/input.json", "input_sha256": common.sha256(input_bytes),
                   "reference_sha256": common.sha256(unit_bytes), "regions": regions}],
        "failed_units": [{"table_id": failed, "layout": "omb", "error": "UnresolvedRows: no line"}],
    }
    (bundle / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    _, entries = bundles.read_bundle(bundle, bundles.EXPORT)
    index = {"units": {entry["table_id"]: entry for entry in entries}}
    index["units"][missing] = no_input_index([missing])["units"][missing]
    records = {r["table_id"]: r for r in units.build_records(index, [failed, exported, missing])}
    assert list(records) == [exported, failed, missing]  # development before test, then partition order

    record = records[exported]
    assert tuple(record) == units.COLUMNS
    assert record["export_status"] == "exported" and record["export_failure"] is None
    assert record["source_url"] == ledger[unit["source"]["path"]]["url"] != "https://[U.S."
    assert [image["path"] for image in record["input_images"]] == ["image-1.png", "image-2.png"]
    assert [region["image"] for region in record["regions"]] == list(pngs)
    assert [image["bytes"] for image in record["input_images"]] == list(pngs.values())
    assert record["input_rows"] == rows and record["input_columns"] == columns
    assert record["export_input_sha256"] == common.sha256(input_bytes)
    assert [(r["width_px"], r["height_px"], r["page"], r["dpi"]) for r in record["regions"]] == [
        (10, 20, 1, 150), (30, 40, 2, 150)]
    assert json.loads(record["regions"][1]["details_json"]) == regions[1]
    assert json.loads(record["render_json"]) == {"dpi": 150, "packages": {"pillow": "x"}, "layout": "table5",
                                                 "layout_rule": "a layout rule"}
    assert record["split"] == "development" and record["statement_month"] == "2026-05"

    for table_id, status, message in ((failed, "export_failed", "UnresolvedRows: no line"),
                                      (missing, "no_exporter", "no input here")):
        record = records[table_id]
        assert (record["export_status"], record["export_failure"]) == (status, message)
        assert record["input_images"] == [] and record["regions"] == []
        assert record["input_instruction"] is record["input_rows"] is record["render_json"] is None
        assert record["split"] == "test" and record["statement_month"] is None

    # A changed image or an image list that differs from input.json stops the build.
    (input_dir / "a-p2.png").write_bytes(fake_png(30, 40, b"changed"))
    with pytest.raises(ValueError, match="SHA-256"):
        units.build_records(index, [exported])


def test_parquet_round_trip_and_identical_bytes(tmp_path, all_records):
    pytest.importorskip("pyarrow")
    from benchmark.dataset import parquet_io

    first = units.write(all_records, tmp_path / "a")
    second = units.write(all_records, tmp_path / "b")
    assert first == second
    assert {split: info["records"] for split, info in first.items()} == common.EXPECTED_SPLIT_UNITS
    back = []
    for split in common.SPLITS:
        back += parquet_io.read(tmp_path / "a" / "data" / f"{split}-00000-of-00001.parquet")
    assert [r["table_id"] for r in back] == [r["table_id"] for r in all_records]
    for record, read in zip(all_records, back):
        unit_bytes = common.unit_path(record["table_id"]).read_bytes()
        assert read["reference_unit_json"].encode("utf-8") == unit_bytes
        unit = json.loads(read["reference_unit_json"])
        cells = [{key: value for key, value in cell.items() if value is not None} for cell in read["reference_cells"]]
        assert cells == unit["cells"]
        relations = [{key: value for key, value in relation.items() if value is not None and key != "effective_tol"}
                     for relation in read["reference_relations"]]
        assert relations == unit["relations"]
        assert read == record


def test_every_unit_text_and_typed_reference(all_records):
    assert len(all_records) == 661
    assert Counter(r["split"] for r in all_records) == common.EXPECTED_SPLIT_UNITS
    with_exceptions = 0
    for record in all_records:
        data = common.unit_path(record["table_id"]).read_bytes()
        assert record["reference_unit_json"].encode("utf-8") == data
        assert record["reference_unit_sha256"] == common.sha256(data)
        unit = json.loads(data)
        assert record["n_cells"] == len(unit["cells"]) and record["n_relations"] == len(unit["relations"])
        for relation in record["reference_relations"]:
            assert relation["effective_tol"] == (relation["tol"] or {"sum": "0", "percent-closure": "0.05"}[relation["type"]])
        with_exceptions += record["sourcecheck_exceptions_json"] is not None
    assert with_exceptions == 7
    assert sum(r["n_cells"] for r in all_records) == 63212
    assert sum(r["n_relations"] for r in all_records) == 12438


def test_two_real_units_exported_and_built(tmp_path):
    pytest.importorskip("pdfplumber")
    pytest.importorskip("pypdfium2")
    pytest.importorskip("PIL")
    pytest.importorskip("pyarrow")
    from benchmark import export
    from benchmark.regions import PILOT_UNITS

    path = tmp_path / "bundles" / "treasury-development"
    export.export_bundle(path, list(PILOT_UNITS), keep_going=True, log=lambda _: None)
    _, entries = bundles.read_bundle(path, bundles.EXPORT)
    assert [entry["status"] for entry in entries] == ["exported"] * len(PILOT_UNITS)
    index = {"units": {entry["table_id"]: entry for entry in entries}}
    records = units.build_records(index, list(PILOT_UNITS))
    for record in records:
        assert record["input_images"] and len(record["input_images"]) == len(record["regions"])
        for image, region in zip(record["input_images"], record["regions"]):
            assert common.sha256(image["bytes"]) == region["sha256"]
    first = units.write(records, tmp_path / "repo-a")
    assert first == units.write(records, tmp_path / "repo-b")
    assert first["development"]["records"] == len(PILOT_UNITS)
