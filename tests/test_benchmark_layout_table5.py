import hashlib
import json
from pathlib import Path

import pytest

from benchmark import core, export
from benchmark.layouts import table5
from tools import sourcecheck


ROOT = Path(__file__).resolve().parents[1]
SOURCES = sourcecheck.Sources()


def context(table_id):
    ctx = core.UnitContext.load(table_id, SOURCES)
    ctx.located = table5.locate(ctx)
    core.check_located(ctx, ctx.located)
    return ctx


def plans(ctx):
    return {page: table5.plan(ctx, page) for page in ctx.located}


def texts(ctx, page, runs):
    lines = ctx.lines(page)
    return [lines[a].text for a, _ in runs]


def test_table5_claims_only_table5_ids():
    assert table5.handles("treasury-mts/2026-06-outlays-epa")
    assert table5.handles("treasury-mts/2026-05-outlays-independent-a-m")
    assert table5.handles("treasury-mts/2026-05-outlays-grand-sum")
    for other in ("treasury-mts/2026-07-table7-outlays-state-gsa", "treasury-mts/2026-05-table3-outlays-departments",
                  "treasury-mts/2026-05-receipts", "treasury-mts/2026-06-table6-schedule-e-guaranteed"):
        assert not table5.handles(other)
    layouts = export.discover_layouts()
    names = sorted(p.name.removesuffix(".cells.json") for p in (ROOT / "tables/treasury-mts").glob("*.cells.json"))
    development = [f"treasury-mts/{n}" for n in names
                   if export.TABLE_ID.match(f"treasury-mts/{n}").group(1) in export.SPLITS["development"]]
    mine = [t for t in development if table5.handles(t)]
    assert len(mine) == 197 and all("-outlays-" in t and "-table" not in t for t in mine)
    for table_id in mine:
        claims = [layout.name for layout in layouts.values() if layout.handles(table_id)]
        assert claims == ["table5"], (table_id, claims)
    assert export.layout_for("treasury-mts/2026-06-outlays-epa", layouts).name == "table5"


def test_epa_keeps_the_pilot_header_and_section_bands():
    ctx = context("treasury-mts/2026-06-outlays-epa")
    lines = ctx.lines(19)
    mode, reason, boxes = table5.bands(ctx, 19, 612, 792)
    assert (mode, reason) == ("header_and_section", None)
    assert boxes == [[0, 0, 612, core.divider(lines, 7)], [0, core.divider(lines, 19), 612, core.divider(lines, 30)]]
    assert boxes == core.pilot_bands(ctx, 19, 612, 792).boxes


def test_slices_of_a_department_keep_their_headings():
    # Bureau rows deep inside Defense: the department heading is its own band above the rows.
    ctx = context("treasury-mts/2026-06-outlays-defense-rdte")
    ((page, (mode, runs)),) = plans(ctx).items()
    assert mode == "header_headings_and_section" and len(runs) == 3
    assert texts(ctx, page, runs)[1].startswith("Department of Defense--Military Programs")
    # Two pages: the continuation page opens with "- Continued" directly under the header.
    ctx = context("treasury-mts/2026-06-outlays-agriculture-departmental")
    found = plans(ctx)
    assert sorted(found) == [10, 11]
    assert found[11] == ("section", [[0, 18]])
    assert ctx.lines(11)[7].text == "Department of Agriculture: - Continued"


def test_rows_separated_by_other_units_rows_are_split_with_their_headings():
    ctx = context("treasury-mts/2026-06-outlays-hhs-departmental")
    found = plans(ctx)
    mode, runs = found[13]
    assert mode == "header_and_sections"
    assert runs == [[0, 6], [24, 32], [50, 51], [66, 69]]
    lines = ctx.lines(13)
    assert lines[32].text == "Centers for Medicare and Medicaid Services:"
    assert lines[50].text.startswith("Total--Centers for Medicare and Medicaid Services")
    assert lines[51].text == "Administration for Children and Families:"
    assert found[14][0] == "section"


@pytest.mark.parametrize("month", export.SPLITS["development"])
def test_other_rows_keep_their_relative_order(month):
    repeated, reordered = [], []
    for path in sorted((ROOT / "tables/treasury-mts").glob(f"{month}-outlays-*.cells.json")):
        rows = json.loads(path.read_bytes())["rows"]
        other = [r["index"] for r in rows if r["label"] == "Other"]
        if len(other) < 2:
            continue
        table_id = f"treasury-mts/{path.name.removesuffix('.cells.json')}"
        ctx = context(table_id)
        positions = [(page, lines[0].pos, index)
                     for page, found in ctx.located.items() for index, lines in found.items()]
        printed = [index for _, _, index in sorted(positions)]
        assert [index for index in printed if index in other] == other, table_id
        if table_id == "treasury-mts/2026-08-outlays-transportation-departmental":
            # Printed sequence used by test_transportation_other_rows_need_context.
            assert set(ctx.located) == {16, 17} and set(ctx.located[16]) == {4}
            assert printed == [4, 1, 2, 5, 6, 7, 8, 3, 9, 10, 11, 12, 13, 14]
        repeated.append(table_id)
        if printed != [r["index"] for r in rows]:
            reordered.append(table_id)
    assert len(repeated) == 5
    assert reordered == [f"treasury-mts/{month}-outlays-transportation-departmental"]


def test_rows_with_equal_values_are_told_apart_by_printed_label():
    # Both totals print the same figures; only the printed labels separate them.
    for month in ("05", "06", "07", "08"):
        ctx = context(f"treasury-mts/2026-{month}-outlays-treasury-departmental")
        rows = {row: found for page in ctx.located.values() for row, found in page.items()}
        for label in ("Total--Interest on Treasury Debt Securities (Gross)", "Total--Interest on the Public Debt"):
            (row,) = [r["index"] for r in ctx.rows if r["label"] == label]
            (line,) = rows[row]
            assert line.text.startswith(label + " "), (month, line.text)


def test_label_only_rows_are_found_by_label_and_blank_markers():
    expected = {
        "2026-05-outlays-agriculture-programs": {12: "Agricultural Disaster Relief Fund"},
        "2026-05-outlays-independent-a-m": {10: "Spectrum Auction Program Account"},
        "2026-05-outlays-independent-n-z": {10: "Spectrum Auction Program Account", 31: "Other"},
        "2026-05-outlays-treasury-bureaus": {8: "Transportation Services"},
        "2026-05-outlays-treasury-departmental": {20: "Transportation Services"},
        "2026-05-outlays-uor-departmental": {12: "United States Government Life Insurance Fund"},
    }
    for name, rows in expected.items():
        ctx = context(f"treasury-mts/{name}")
        found = {row: lines for page in ctx.located.values() for row, lines in page.items()}
        for row, label in rows.items():
            (line,) = found[row]
            assert line.text.startswith(label + " ") and not line.values, (name, row, line.text)


def test_declared_label_forms_and_wrapped_labels():
    # "Parent--Child" names the enclosing heading; a bare section name matches its Total-- line.
    ctx = context("treasury-mts/2026-06-outlays-opm")
    (r8,) = [found for page in ctx.located.values() for row, found in page.items() if row == 8]
    assert r8[0].text.startswith("Postal Service Contributions ")
    ctx = context("treasury-mts/2026-06-outlays-uor-departmental")
    (r26,) = [found for page in ctx.located.values() for row, found in page.items() if row == 26]
    assert r26[0].text.startswith("Total--Employer Share, Employee Retirement ")
    # A wrapped label keeps both printed lines.
    ctx = context("treasury-mts/2026-06-outlays-energy")
    (r11,) = [found for page in ctx.located.values() for row, found in page.items() if row == 11]
    assert [line.text.split(" ")[0] for line in r11] == ["Uranium", "Fund"]


def test_a_row_without_its_printed_label_is_refused():
    ctx = core.UnitContext.load("treasury-mts/2026-06-outlays-epa", SOURCES)
    ctx.doc["rows"][0] = {"index": 1, "label": "Science"}
    with pytest.raises(core.UnresolvedRows, match="r1 'Science'"):
        table5.locate(ctx)


def test_a_parent_heading_left_at_the_page_foot_is_kept():
    ctx = context("treasury-mts/2026-06-outlays-defense-departmental")
    assert sorted(ctx.located) == [11, 12]
    mode, runs = plans(ctx)[11]
    lines = ctx.lines(11)
    index = {line.key: i for i, line in enumerate(lines)}
    last_row = max(index[found[-1].key] for found in ctx.located[11].values())
    assert runs[-1] == [61, last_row + 1]
    assert lines[last_row + 1].text == "Defense Agencies:"


def test_capstones_are_composites_of_header_and_requested_lines():
    ctx = context("treasury-mts/2026-05-outlays-grand-sum")
    found = plans(ctx)
    assert sorted(found) == list(range(10, 23))
    assert {mode for mode, _ in found.values()} == {"composite"}
    assert sum(len(rows) for rows in ctx.located.values()) == 31
    for page, (_, runs) in found.items():
        index = {line.key: i for i, line in enumerate(ctx.lines(page))}
        kept = {i for a, b in runs[1:] for i in range(a, b + 1)}
        assert runs[0] == [0, 6]
        assert kept == {index[line.key] for lines in ctx.located[page].values() for line in lines}
    ctx = context("treasury-mts/2026-06-outlays-grand-total-capstone")
    assert plans(ctx) == {23: ("composite", [[0, 6], [11, 13]])}


def test_table5_export_is_byte_reproducible(tmp_path):
    units = ["treasury-mts/2026-07-outlays-hhs-departmental"]
    first = export.export_bundle(tmp_path / "a", units, log=lambda _: None)
    second = export.export_bundle(tmp_path / "b", units, log=lambda _: None)
    assert not first["failed_units"]
    (unit,) = first["units"]
    assert unit["layout"] == "table5" and [r["page"] for r in unit["regions"]] == [13, 14]
    for region in unit["regions"]:
        for boxes in region["row_boxes_pt"].values():
            for _, top, _, bottom in boxes:
                assert any(start <= top and end >= bottom for _, start, _, end in region["source_boxes"])
    files = sorted(p.relative_to(tmp_path / "a") for p in (tmp_path / "a/inputs").rglob("*") if p.is_file())
    assert len(files) == 3
    for name in files:
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes(), name
    assert [r["sha256"] for r in first["units"][0]["regions"]] == [r["sha256"] for r in second["units"][0]["regions"]]
