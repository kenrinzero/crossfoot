import dataclasses
import hashlib
import json
from pathlib import Path

import pytest

from benchmark import core, export
from benchmark.layouts import census_p60
from tools import sourcecheck


ROOT = Path(__file__).resolve().parents[1]
CENSUS_IDS = sorted(f"census-p60/{path.name.removesuffix('.cells.json')}"
                    for path in (ROOT / "tables/census-p60").glob("*.cells.json"))
OTHER_IDS = sorted(f"{path.parent.name}/{path.name.removesuffix('.cells.json')}"
                   for family in ("omb", "treasury-mts")
                   for path in (ROOT / "tables" / family).glob("*.cells.json"))
WIDTH, HEIGHT = 612.0, 792.0  # every page of sources/census/p60-282.pdf

# page: (mode, band count, clockwise rotation, PNG sha256), written by this plug-in on 2026-12-09
# (scratchpad/export-2026-12-09/census-p60/final).
EXPECTED = {
    # Table A-2 ALL RACES on a sideways page: title, headers, heading and rows in one strip.
    "census-p60/2023-income-a1": {
        22: ("section", 1, 90, "f9c9d151c28a5d34a52ed7d12ab68374f4a3515538a36ad100409a1243737206"),
    },
    # Sideways, mid-section start: header, the "WHITE ALONE" heading, rows; then a continuation page.
    "census-p60/2023-income-a2-white-alone-2012-2002": {
        23: ("header_heading_and_rows", 3, 90, "35871ab9f745a25a013bd9b77b2c54ff591ba0d4eb0c89e3432c62f998bb8e31"),
        24: ("section", 1, 90, "7e42ca2a2009d1b0660cc71a7399da840384a2a695fd2922117f6a2f98aa97e8"),
    },
    # Upright, runs over a page break.
    "census-p60/2023-income-a4a-1985-1976": {
        38: ("header_and_section", 2, 0, "2d1c7bd110b4af18e40bd493397afc36ebb2b757ccfd165eda51635228097f6a"),
        39: ("section", 1, 0, "a25d3af8365c5b2e4554f3788a5220ec2dc58392fd88f0024d1041e9c420714f"),
    },
    # The "Z" (rounds to zero) row; the wrapped label "Total, aged 25 and" opens the continuation page.
    "census-p60/2023-income-a6-ft-pct-workers": {
        45: ("header_and_section", 2, 0, "48f6bc5d907b3a2c9cf9c93879659eb7a75832ee07f0be67cfb8d234751665a4"),
        46: ("section", 1, 0, "c608e9308817735f1fcf0e079a429019aebf7424a60a7acb402384ed9d0ffeb0"),
    },
    # Its values are printed in Table B-2 as well; footnotes below the table are left out.
    "census-p60/2023-income-b1-2023": {
        51: ("section", 1, 0, "849bf701889e6988d0f1ed553ccd19efa335a62a3754c17375b546c6f4c90b53"),
    },
    "census-p60/2023-income-b2-post-tax": {
        52: ("section", 1, 0, "8c94546da3192759e1798be6a04c611803f0f769c1084e1d7a155facf9bc3efe"),
    },
}
WHITE_ALONE_INPUT_SHA256 = "d04bc7a623aed8a4fb19d60cd9df2ab09b9b0f0047dfc49b6e2cd4ac94a3aa7a"


def context(table_id, sources=None):
    ctx = core.UnitContext.load(table_id, sources)
    ctx.located = census_p60.locate(ctx)
    return ctx


def shown(boxes, line, rotated):
    """The printed line lies inside one kept box, across the reading direction."""
    if rotated:
        return any(left <= line.box[0] and line.box[2] <= right for left, _, right, _ in boxes)
    return any(top <= line.box[1] and line.box[3] <= bottom for _, top, _, bottom in boxes)


def test_census_p60_claims_exactly_the_census_ids():
    assert len(CENSUS_IDS) == 91
    assert all(census_p60.handles(table_id) for table_id in CENSUS_IDS)
    assert not any(census_p60.handles(table_id) for table_id in OTHER_IDS)
    assert not census_p60.handles("census-p60")
    assert not census_p60.handles("treasury-mts/2026-07-table7-receipts-detail")
    layouts = export.discover_layouts()
    assert {export.layout_for(table_id, layouts).name for table_id in CENSUS_IDS} == {"census_p60"}


def test_exports_match_recorded_bytes_geometry_and_cover_every_row(tmp_path):
    manifest = export.export_bundle(tmp_path / "out", list(EXPECTED), split="census-p60", log=lambda _: None)
    assert not manifest["failed_units"]
    for unit in manifest["units"]:
        assert unit["layout"] == "census_p60"
        assert {r["page"]: (r["mode"], len(r["source_boxes"]), r.get("crop_rotation_degrees_clockwise", 0),
                            r["sha256"]) for r in unit["regions"]} == EXPECTED[unit["table_id"]]
        reference = json.loads((ROOT / "tables" / f"{unit['table_id']}.cells.json").read_bytes())
        assert sorted(row for r in unit["regions"] for row in r["row_indices"]) == sorted(
            row["index"] for row in reference["rows"])
        for region in unit["regions"]:
            image = tmp_path / "out/inputs" / unit["table_id"] / region["image"]
            assert hashlib.sha256(image.read_bytes()).hexdigest() == region["sha256"]
            for boxes in region["row_boxes_pt"].values():
                for left, top, right, bottom in boxes:
                    assert any(x0 <= left and right <= x1 and y0 <= top and bottom <= y1
                               for x0, y0, x1, y1 in region["source_boxes"])
    white = tmp_path / "out/inputs/census-p60/2023-income-a2-white-alone-2012-2002/input.json"
    assert hashlib.sha256(white.read_bytes()).hexdigest() == WHITE_ALONE_INPUT_SHA256


def test_export_is_byte_reproducible(tmp_path):
    table_id = "census-p60/2023-income-a2-white-alone-2012-2002"
    for name in ("one", "two"):
        export.export_bundle(tmp_path / name, [table_id], split="census-p60", log=lambda _: None)
    one, two = (sorted((tmp_path / name / "inputs" / table_id).iterdir()) for name in ("one", "two"))
    assert [path.name for path in one] == [path.name for path in two] == [
        "2023-income-a2-white-alone-2012-2002-p23.png", "2023-income-a2-white-alone-2012-2002-p24.png", "input.json"]
    assert [path.read_bytes() for path in one] == [path.read_bytes() for path in two]


def test_rows_printed_in_two_tables_are_read_in_their_own_table():
    sources = sourcecheck.Sources()
    for table_id, page in (("census-p60/2023-income-b1-2023", 51), ("census-p60/2023-income-b2-post-tax", 52)):
        ctx = core.UnitContext.load(table_id, sources)
        with pytest.raises(core.UnresolvedRows):
            core.locate_rows(ctx)  # every row matches both p51 (Table B-1) and p52 (Table B-2)
        assert census_p60.table_pages(ctx) == [page]
        assert list(census_p60.locate(ctx)) == [page]
    ctx = core.UnitContext.load("census-p60/2023-income-a2-white-alone-2012-2002", sources)
    assert census_p60.table_title(ctx) == "Table A-2."
    assert census_p60.table_pages(ctx) == list(range(22, 36))


def test_several_candidates_resolve_by_printed_label_or_stop():
    lines = sourcecheck.Sources().pages(ROOT / "sources/census/p60-282.pdf")
    (b1_all,) = [line for line in lines[50] if line.text.startswith("All households")]
    (b2_all,) = [line for line in lines[51] if line.text.startswith("All households")]
    (b1_family,) = [line for line in lines[50] if line.text.startswith("Family households")]
    assert census_p60.resolve("Family households", [b1_all, b1_family]) == [b1_family]
    with pytest.raises(core.UnresolvedRows):
        census_p60.resolve("All households", [b1_all, b2_all])


def test_a_row_printed_with_z_is_placed_by_label_and_values():
    sources = sourcecheck.Sources()
    ctx = core.UnitContext.load("census-p60/2023-income-a6-ft-pct-workers", sources)
    assert ctx.unit.rows[1][0]["value"] == "0"
    with pytest.raises(core.UnresolvedRows, match="r1"):
        core.locate_value_rows(ctx.unit, ctx.pages)
    located = census_p60.locate(ctx)
    (total,) = located[45][1]
    assert ctx.lines(45).index(total) == 42
    assert total.text.startswith("Total") and "Z" in census_p60.printed_values(total)
    assert census_p60.shows_cells(total, [{"value": "0"}, {"value": "0.78"}])
    assert not census_p60.shows_cells(total, [{"value": "0"}, {"value": "0.79"}])
    # The People-with-earnings "Total" above it prints no Z and is not taken.
    people = ctx.lines(45)[13]
    assert people.text.startswith("Total") and not census_p60.shows_cells(people, ctx.unit.rows[1])
    # Wrong values: no line qualifies, so the unit stops.
    ctx.unit.rows[1] = [dict(cell, value="0") for cell in ctx.unit.rows[1]]
    with pytest.raises(core.UnresolvedRows, match="r1"):
        census_p60.locate(ctx)


def test_bands_keep_headings_and_wrapped_labels_and_drop_footnotes():
    sources = sourcecheck.Sources()
    ctx = context("census-p60/2023-income-a2-white-alone-2012-2002", sources)
    lines = ctx.lines(23)
    mode, _, boxes = census_p60.bands(ctx, 23, WIDTH, HEIGHT)
    assert mode == "header_heading_and_rows" and all(box[1] == 0 and box[3] == HEIGHT for box in boxes)
    assert [line.text for line in lines if line.text in ("ALL RACES", "WHITE ALONE")] == ["WHITE ALONE"]
    for i in (0, 1, 12, 36, 50, 52):  # title, title, last header line, race heading, 2012, 2010
        assert shown(boxes, lines[i], True), lines[i].text
    for i in (13, 35, 37, 49, 53):  # ALL RACES 1989 and 1967, WHITE ALONE 2023 and 2013, footnote pointer
        assert not shown(boxes, lines[i], True), lines[i].text

    ctx = context("census-p60/2023-income-a6-ft-pct-workers", sources)
    lines = ctx.lines(46)
    mode, _, boxes = census_p60.bands(ctx, 46, WIDTH, HEIGHT)
    assert mode == "section" and lines[13].text == "Total, aged 25 and"
    assert shown(boxes, lines[13], False) and not shown(boxes, lines[20], False)  # "* An asterisk ..."
    lines = ctx.lines(45)
    _, _, boxes = census_p60.bands(ctx, 45, WIDTH, HEIGHT)
    assert [i for i, line in enumerate(lines) if shown(boxes, line, False)] == list(range(12)) + list(range(39, 62))

    # Footnotes on p51 are set below body size and missing from the lines; the words keep them out.
    ctx = context("census-p60/2023-income-b1-2023", sources)
    _, _, ((_, top, _, bottom),) = census_p60.bands(ctx, 51, WIDTH, HEIGHT)
    footnote = min(word.top for word in ctx.words(51) if word.top > ctx.lines(51)[57].box[3])
    assert top == 0 and ctx.lines(51)[57].box[3] < bottom < footnote


def test_sideways_pages_turn_clockwise_and_must_read_bottom_to_top():
    sources = sourcecheck.Sources()
    ctx = context("census-p60/2023-income-a1", sources)
    assert census_p60.rotation(ctx, 22) == 90
    assert census_p60.rotation(context("census-p60/2023-income-a1-2022", sources), 21) == 0
    lines = ctx.lines(22)
    frame = census_p60.Frame(lines, WIDTH, HEIGHT)
    assert frame.rotated and census_p60.body_start(lines, frame) == 13  # "ALL RACES"
    # A line whose first glyph sits at the top of its box reads top to bottom: refused.
    flipped = [dataclasses.replace(line, box=(line.box[0], line.box[1] - 5, line.box[2], line.box[3] - 5))
               for line in lines]
    with pytest.raises(ValueError, match="top to bottom"):
        census_p60.Frame(flipped, WIDTH, HEIGHT)
