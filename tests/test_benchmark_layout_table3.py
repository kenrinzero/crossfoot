import hashlib
import json
from pathlib import Path

import pytest

from benchmark import core, export
from benchmark.layouts import table3, table4, table7
from tools import sourcecheck


ROOT = Path(__file__).resolve().parents[1]
DEVELOPMENT = ("2026-05", "2026-06", "2026-07", "2026-08")
DEV_IDS = sorted(
    f"treasury-mts/{path.name.removesuffix('.cells.json')}"
    for path in (ROOT / "tables/treasury-mts").glob("*.cells.json")
    if path.name[:7] in DEVELOPMENT
)

# Bytes written by this plug-in on 2026-12-09 (scratchpad/export-2026-12-09/table3-4/final).
EXPECTED = {
    "treasury-mts/2026-05-table3-receipts": {
        8: ("section", 1, "cabe3b01e872989cb0d4cf1b09751912225b47a100111e9719590b04ce6c1cc6"),
    },
    "treasury-mts/2026-05-table3-outlays-departments": {
        8: ("header_and_section", 2, "f7f3037b037db2e6819b5a6c8662375f5ff3ae2aeea34713ff028850ac9e4595"),
    },
    "treasury-mts/2026-05-table3-outlays-remainder": {
        8: ("header_and_sections", 3, "93ca1b78845c6173ba1e052d7c3e3906baf1748e72236ef6b2c344472bd11934"),
    },
}
REMAINDER_INPUT_SHA256 = "c5f0be9bb1bde025a21057868b337f420d939f26498b8aed7fd5774cfd02884c"


def test_table3_claims_exactly_the_table3_ids():
    claimed = [table_id for table_id in DEV_IDS if table3.handles(table_id)]
    assert claimed == [table_id for table_id in DEV_IDS if "-table3-" in table_id]
    assert len(claimed) == 12
    assert not any(table4.handles(t) or table7.handles(t) for t in claimed)
    assert not table3.handles("treasury-mts/2026-06-receipts-major")
    assert not table3.handles("treasury-mts/2026-07-table7-receipts-detail")
    assert export.layout_for("treasury-mts/2026-06-table3-receipts", export.discover_layouts()).name == "table3"


def test_table3_exports_match_recorded_bytes_and_cover_every_row(tmp_path):
    manifest = export.export_bundle(tmp_path / "out", list(EXPECTED), log=lambda _: None)
    assert not manifest["failed_units"]
    for unit in manifest["units"]:
        assert unit["layout"] == "table3"
        assert {r["page"]: (r["mode"], len(r["source_boxes"]), r["sha256"]) for r in unit["regions"]
                } == EXPECTED[unit["table_id"]]
        reference = json.loads((ROOT / "tables" / f"{unit['table_id']}.cells.json").read_bytes())
        assert [row for r in unit["regions"] for row in r["row_indices"]] == [row["index"] for row in reference["rows"]]
        for region in unit["regions"]:
            assert hashlib.sha256((tmp_path / "out/inputs" / unit["table_id"] / region["image"]).read_bytes()
                                  ).hexdigest() == region["sha256"]
            for boxes in region["row_boxes_pt"].values():
                for _, top, _, bottom in boxes:
                    assert any(start <= top and end >= bottom for _, start, _, end in region["source_boxes"])
    remainder = tmp_path / "out/inputs/treasury-mts/2026-05-table3-outlays-remainder/input.json"
    assert hashlib.sha256(remainder.read_bytes()).hexdigest() == REMAINDER_INPUT_SHA256


def test_bands_keep_header_row_runs_and_their_indented_headings():
    ctx = core.UnitContext.load("treasury-mts/2026-05-table3-outlays-remainder")
    ctx.located = table3.locate(ctx)
    lines = ctx.lines(8)
    _, _, boxes = table3.bands(ctx, 8, 612, 792)

    def shown(text):
        (line,) = [line for line in lines if line.text.startswith(text)]
        return any(top <= line.box[1] and line.box[3] <= bottom for _, top, _, bottom in boxes)

    # The header and both section headings above the rows; "Undistributed Offsetting Receipts:"
    # above its Interest and Other rows; nothing from the other Table 3 units.
    for text in ("Classification", "Budget Receipts", "Budget Outlays", "Total Receipts",
                 "Undistributed Offsetting Receipts:", "Surplus (+) or Deficit (-)"):
        assert shown(text), text
    for text in ("Individual Income Taxes", "Customs Duties", "Legislative Branch", "Small Business Administration"):
        assert not shown(text), text
    assert table3.ancestors(lines, 58, table3.body_start(lines)) == [57, 24]


def test_several_candidate_lines_resolve_by_printed_label_or_stop():
    lines = sourcecheck.Sources().pages(core.UnitContext.load("treasury-mts/2026-05-table3-receipts").unit.source)[7]
    employment, off_budget = lines[13], lines[23]
    assert employment.text.startswith("Employment and General Retirement (Off-Budget)")
    assert off_budget.text.startswith("(Off-Budget)")
    # The full label is printed nowhere; its qualifier is printed under Total Receipts.
    assert table3.resolve("Budget Receipts / Total Receipts (Off-Budget)", [employment, off_budget]) == [off_budget]
    label = "Budget Receipts / Social Insurance and Retirement Receipts: Employment and General Retirement (Off-Budget)"
    assert table3.resolve(label, [employment, off_budget]) == [employment]
    with pytest.raises(core.UnresolvedRows):
        table3.resolve("Budget Receipts / Customs Duties", [employment, off_budget])
