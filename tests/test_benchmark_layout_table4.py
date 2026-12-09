import hashlib
import json
from pathlib import Path

import pytest

from benchmark import core, export
from benchmark.layouts import table3, table4, table7


ROOT = Path(__file__).resolve().parents[1]
DEVELOPMENT = ("2026-05", "2026-06", "2026-07", "2026-08")
DEV_IDS = sorted(
    f"treasury-mts/{path.name.removesuffix('.cells.json')}"
    for path in (ROOT / "tables/treasury-mts").glob("*.cells.json")
    if path.name[:7] in DEVELOPMENT
)

# Bytes written by this plug-in on 2026-12-09 (scratchpad/export-2026-12-09/table3-4/final).
EXPECTED = {
    "treasury-mts/2026-05-receipts-employment-retirement": {
        9: ("header_and_section", 2, "cbd64b410691ce865d39485edc4fc893ade076481bccccaf772b475fe213284d"),
    },
    "treasury-mts/2026-05-receipts-si-remainder": {
        9: ("header_and_sections", 3, "5894c2f642515c5faca29e95551df1940749be0c3c3c8b717d23b5a8e5df420b"),
    },
    "treasury-mts/2026-06-receipts-major": {
        9: ("header_and_sections", 5, "7b657df6eefdc2b2976d58b2f79e88fbfc85968eeacf319528ca772979215f15"),
    },
}
SI_REMAINDER_INPUT_SHA256 = "084c64d05969b0ca505b0837839e417bbb8d63fec4ee8f33380a314b5e3d7afa"


def test_table4_claims_exactly_the_receipts_ids():
    claimed = [table_id for table_id in DEV_IDS if table4.handles(table_id)]
    assert claimed == [t for t in DEV_IDS if t.split("/")[1][8:].startswith("receipts")]
    assert len(claimed) == 7
    for table_id in claimed:
        source = json.loads((ROOT / "tables" / f"{table_id}.cells.json").read_bytes())["source"]
        assert source["table"].startswith("Table 4.")
    assert not any(table3.handles(t) or table7.handles(t) for t in claimed)
    assert not table4.handles("treasury-mts/2026-05-table3-receipts")
    assert not table4.handles("treasury-mts/2026-07-table7-receipts-detail")
    assert not table4.handles("treasury-mts/2026-07-outlays-epa")
    assert export.layout_for("treasury-mts/2026-05-receipts", export.discover_layouts()).name == "table4"


def test_table4_exports_match_recorded_bytes_and_cover_every_row(tmp_path):
    manifest = export.export_bundle(tmp_path / "out", list(EXPECTED), log=lambda _: None)
    assert not manifest["failed_units"]
    for unit in manifest["units"]:
        assert unit["layout"] == "table4"
        assert {r["page"]: (r["mode"], len(r["source_boxes"]), r["sha256"]) for r in unit["regions"]
                } == EXPECTED[unit["table_id"]]
        reference = json.loads((ROOT / "tables" / f"{unit['table_id']}.cells.json").read_bytes())
        assert [row for r in unit["regions"] for row in r["row_indices"]] == [row["index"] for row in reference["rows"]]
        for region in unit["regions"]:
            for boxes in region["row_boxes_pt"].values():
                for _, top, _, bottom in boxes:
                    assert any(start <= top and end >= bottom for _, start, _, end in region["source_boxes"])
    si = tmp_path / "out/inputs/treasury-mts/2026-05-receipts-si-remainder/input.json"
    assert hashlib.sha256(si.read_bytes()).hexdigest() == SI_REMAINDER_INPUT_SHA256


@pytest.mark.parametrize("month", ["2026-06", "2026-07", "2026-08"])
def test_only_pages_titled_table4_supply_candidates(month):
    # Table 3 on page 8 prints the same net Individual and Corporation Income Taxes.
    ctx = core.UnitContext.load(f"treasury-mts/{month}-receipts-major")
    with pytest.raises(core.UnresolvedRows):
        core.locate_rows(ctx)
    located = table4.locate(ctx)
    assert list(located) == [9]
    assert located[9][1][0].text.startswith("Total -- Individual Income Taxes ")
    assert located[9][2][0].text.startswith("Corporation Income Taxes ")
    assert all(len(lines) == 1 for lines in located[9].values())


def test_a_cited_page_with_another_title_stops_the_unit():
    ctx = core.UnitContext.load("treasury-mts/2026-05-receipts")
    ctx.unit.page = 8
    with pytest.raises(core.UnresolvedRows, match="not titled 'Table 4.'"):
        table4.locate(ctx)


def test_headings_above_a_lone_total_form_their_own_band():
    ctx = core.UnitContext.load("treasury-mts/2026-05-receipts-si-remainder")
    ctx.located = table4.locate(ctx)
    lines = ctx.lines(9)
    _, _, boxes = table4.bands(ctx, 9, 612, 792)
    texts = [[line.text for line in lines if top <= line.box[1] and line.box[3] <= bottom] for _, top, _, bottom in boxes]
    assert texts[1] == ["Social Insurance and Retirement Receipts:", "Employment and General Retirement:"]
    assert texts[2][0].startswith("Total -- Employment and General Retirement ")
    assert texts[2][-1].startswith("Total -- Social Insurance and Retirement Receipts ")
