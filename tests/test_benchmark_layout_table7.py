import hashlib
import json
from pathlib import Path

import pytest

from benchmark import core, export
from benchmark.layouts import table7
from tools import sourcecheck


ROOT = Path(__file__).resolve().parents[1]

# Bytes written by the standalone Table 7 renderer of 2026-12-04 (state-gsa, receipts-detail)
# and by this plug-in (intl-sba, whose cited page opens with "Outlays: - Continued").
EXPECTED = {
    "treasury-mts/2026-06-table7-outlays-state-gsa": {
        34: ("header_section_heading_and_rows", "8c2e45233bcf0a998d8bf014ff34d0d3ff9fa0a15c94940f6deff2dc9d8e5fee"),
        35: ("continued_section", "cfcad67a4e55bb7c0a23548ee5bce07354b5b49204cc9bbc98ff64bd1d197632"),
    },
    "treasury-mts/2026-05-table7-receipts-detail": {
        34: ("section", "de7919dc343305b4835afd45101b33d74d9e0ee65747dfbe3d985cf84e6ff6c4"),
    },
    "treasury-mts/2026-05-table7-outlays-intl-sba": {
        35: ("header_section_heading_and_rows", "4d4206652de7812a17bc5ade3f665b99bec42c08e5b4ff77563f8cabd5023090"),
    },
}
STATE_GSA_INPUT_SHA256 = "4cfd6b6dd2fc6c2cbb7c1ac378e69692bbc96c6a9ce469993a7eab730f4e2d80"


def test_table7_claims_only_table7_ids():
    assert table7.handles("treasury-mts/2026-07-table7-receipts-totals")
    assert not table7.handles("treasury-mts/2026-07-table6-schedule-a")
    assert not table7.handles("treasury-mts/2026-07-outlays-epa")
    layouts = export.discover_layouts()
    assert export.layout_for("treasury-mts/2026-05-table7-outlays-uor-totals", layouts).name == "table7"


def test_table7_exports_match_recorded_bytes_and_cover_every_row(tmp_path):
    manifest = export.export_bundle(tmp_path / "out", list(EXPECTED), log=lambda _: None)
    assert not manifest["failed_units"]
    for unit in manifest["units"]:
        expected = EXPECTED[unit["table_id"]]
        assert {r["page"]: (r["mode"], r["sha256"]) for r in unit["regions"]} == expected
        reference = json.loads((ROOT / "tables" / f"{unit['table_id']}.cells.json").read_bytes())
        assert [row for r in unit["regions"] for row in r["row_indices"]] == [row["index"] for row in reference["rows"]]
        for region in unit["regions"]:
            assert hashlib.sha256((tmp_path / "out/inputs" / unit["table_id"] / region["image"]).read_bytes()
                                  ).hexdigest() == region["sha256"]
            for boxes in region["row_boxes_pt"].values():
                for _, top, _, bottom in boxes:
                    assert any(start <= top and end >= bottom for _, start, _, end in region["source_boxes"])
    state_gsa = tmp_path / "out/inputs/treasury-mts/2026-06-table7-outlays-state-gsa/input.json"
    assert hashlib.sha256(state_gsa.read_bytes()).hexdigest() == STATE_GSA_INPUT_SHA256


def test_qualifier_rows_and_unprinted_groupings_locate():
    sources = sourcecheck.Sources()
    ctx = core.UnitContext.load("treasury-mts/2026-05-table7-receipts-totals", sources)
    located = table7.locate(ctx)
    assert [line.text.split()[0] for lines in located[34].values() for line in lines] == [
        "Total--Receipts", "(On-Budget)", "(Off-Budget)", "Total--Receipts", "(On-Budget)", "(Off-Budget)"]
    ctx = core.UnitContext.load("treasury-mts/2026-05-table7-outlays-uor-totals", sources)
    located = table7.locate(ctx)
    (sale,) = located[35][4]
    assert sale.text.startswith("Sale of Major Assets")


def test_table7_refuses_a_row_without_numbers():
    ctx = core.UnitContext.load("treasury-mts/2026-05-table7-outlays-edu-labor")
    del ctx.unit.rows[3]
    with pytest.raises(core.UnresolvedRows, match="r3"):
        table7.locate(ctx)
