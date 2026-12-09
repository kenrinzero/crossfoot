import hashlib
import json
import re
from pathlib import Path

import pytest

from benchmark import core, export
from benchmark.layouts import omb
from tools import sourcecheck


ROOT = Path(__file__).resolve().parents[1]
PREFIX = "omb/budget-appendix-fy2027-leg-"
OMB_IDS = sorted(f"omb/{path.name.removesuffix('.cells.json')}" for path in (ROOT / "tables/omb").glob("*.cells.json"))
MIDDLE = 306.0  # the page centre of the 612-point-wide Appendix pages

# Bytes written by this plug-in on 2026-12-09 (scratchpad/export-2026-12-09/omb/final).
EXPECTED = {
    PREFIX + "capitol-police-salaries": {5: ("column", 1, "bd8136245105c479dc2717398b6bcfd7fd611a63776873a6a73c62e96b10aaba")},
    PREFIX + "capitol-police-mutual-aid": {6: ("column_pieces", 2, "7a2f717e868308152b54d8e340bafe44b125e2e44f2630586b645e2a55d2e582")},
    PREFIX + "senate-preservation-fund": {34: ("column_pieces", 2, "c0d901d266a441f66032f925ab5e0bfdd18621a303a7653a13a33e4e3c848b98"), 35: ("column", 1, "c8055745864258d3508b67dd44695010e36ec0fb607766a1a70e8bfe1d941a7e")},
    PREFIX + "loc-gift-trust": {23: ("column_pieces", 2, "9f1d2f4f780d93969d2178d3f591bd003808dfb7d9c4b54182932887d222437f"), 24: ("column_pieces", 2, "6c33ee768fc2959e1c021dd7707dfb85c3d13193141e3cb52379752bf02cc0fa")},
}
MUTUAL_INPUT_SHA256 = "68c2328811d1a50e88669751b8325552b6752a4e9c7fb681ca955f31c9c6f7c5"


@pytest.fixture(scope="module")
def sources():
    return sourcecheck.Sources()


def load(name, sources):
    ctx = core.UnitContext.load(PREFIX + name, sources)
    ctx.located = omb.locate(ctx)
    return ctx


def test_omb_claims_exactly_the_omb_ids():
    assert len(OMB_IDS) == 55
    assert all(omb.handles(table_id) for table_id in OMB_IDS)
    assert not omb.handles("treasury-mts/2026-07-table7-receipts-detail")
    assert not omb.handles("census-p60/2023-income-b1-2023")
    layouts = export.discover_layouts()
    assert all(export.layout_for(table_id, layouts).name == "omb" for table_id in OMB_IDS)
    treasury = sorted(path.name for path in (ROOT / "tables/treasury-mts").glob("*.cells.json"))
    assert not any(omb.handles(f"treasury-mts/{name.removesuffix('.cells.json')}") for name in treasury)


def test_exports_match_recorded_bytes_columns_and_rows(tmp_path):
    manifest = export.export_bundle(tmp_path / "out", list(EXPECTED), split="omb", log=lambda _: None)
    assert not manifest["failed_units"]
    for unit in manifest["units"]:
        assert unit["layout"] == "omb"
        assert {r["page"]: (r["mode"], len(r["source_boxes"]), r["sha256"]) for r in unit["regions"]
                } == EXPECTED[unit["table_id"]]
        reference = json.loads((ROOT / "tables" / f"{unit['table_id']}.cells.json").read_bytes())
        assert [row for r in unit["regions"] for row in r["row_indices"]] == [row["index"] for row in reference["rows"]]
        for region in unit["regions"]:
            for x0, _, x1, _ in region["source_boxes"]:
                # each box is one half page: left of the centre or right of it
                assert x1 <= MIDDLE or x0 >= MIDDLE
            for boxes in region["row_boxes_pt"].values():
                for left, top, right, bottom in boxes:
                    assert any(x0 <= left and right <= x1 and y0 <= top and bottom <= y1
                               for x0, y0, x1, y1 in region["source_boxes"])
    mutual = tmp_path / "out/inputs" / (PREFIX + "capitol-police-mutual-aid") / "input.json"
    assert hashlib.sha256(mutual.read_bytes()).hexdigest() == MUTUAL_INPUT_SHA256


def test_export_is_byte_reproducible(tmp_path):
    unit = PREFIX + "cecc-salaries-expenses"
    digests = []
    for name in ("a", "b"):
        export.export_bundle(tmp_path / name, [unit], split="omb", log=lambda _: None)
        folder = tmp_path / name / "inputs" / unit
        digests.append({path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(folder.iterdir())})
    assert digests[0] == digests[1]
    assert sorted(digests[0]) == ["budget-appendix-fy2027-leg-cecc-salaries-expenses-p33.png",
                                  "budget-appendix-fy2027-leg-cecc-salaries-expenses-p34.png", "input.json"]


def _block_of(lines, line, code):
    """The identification code of the schedule header governing a printed line."""
    index = next(i for i, other in enumerate(lines) if other.key == line.key)
    governing = [c for i, c in omb.headers(lines) if i < index]
    return governing[-1]


def test_neighbouring_accounts_with_the_same_line_codes_stay_apart(sources):
    # Page 6 left column prints Security Enhancements (1000, 1930 and 1941 all "1 1 1")
    # between General Expenses and Mutual Aid, which repeat those line codes.
    lines = omb.stream(core.UnitContext.load(PREFIX + "capitol-police-security-enhancements", sources))
    page6 = [line for line in lines if line.page == 6]
    assert len([line for line in page6 if line.text.startswith("1941 ")]) == 2
    assert len([line for line in lines if line.text.startswith("1941 ") and line.values == {"1941": 1, "1": 3}]) > 1
    for name, code in (("capitol-police-security-enhancements", "002-0461-0-1-801"),
                       ("capitol-police-mutual-aid", "002-0478-0-1-801"),
                       ("cecc-salaries-expenses", "272-2930-0-1-801"),
                       ("house-democracy-partnership", "548-2851-0-1-801")):
        ctx = load(name, sources)
        for rows in ctx.located.values():
            for found in rows.values():
                assert all(_block_of(lines, line, code) == code for line in found), name
    enhancements = load("capitol-police-security-enhancements", sources)
    mutual = load("capitol-police-mutual-aid", sources)
    row_1941 = {r["label"].split()[0]: r["index"] for r in enhancements.rows}["1941"]
    (line_a,) = enhancements.located[6][row_1941]
    mutual_1941 = {r["label"].split()[0]: r["index"] for r in mutual.rows}["1941"]
    (line_b,) = mutual.located[6][mutual_1941]
    assert line_a.key != line_b.key and line_a.box[1] < 340 < line_b.box[1]
    # the two accounts share page 34 and the line codes 1100, 1930, 3010, 3020, 4000 ...
    cecc, hdp = load("cecc-salaries-expenses", sources), load("house-democracy-partnership", sources)
    cecc_keys = {line.key for rows in cecc.located.values() for found in rows.values() for line in found}
    hdp_keys = {line.key for rows in hdp.located.values() for found in rows.values() for line in found}
    assert not cecc_keys & hdp_keys


def test_bands_keep_account_title_schedule_header_and_both_column_pieces(sources):
    ctx = load("capitol-police-mutual-aid", sources)
    mode, _, boxes = omb.bands(ctx, 6, 612.0, 792.0)
    assert mode == "column_pieces" and len(boxes) == 2
    left, right = boxes
    lines = ctx.lines(6)

    def inside(text, box, below=0.0):
        """Some printed line starting with text (below a top) lies in the box."""
        found = [line for line in lines if line.text.startswith(text) and line.box[1] > below]
        assert found, text
        return any(box[0] <= line.box[0] and line.box[2] <= box[2] and box[1] <= line.box[1]
                   and line.box[3] <= box[3] for line in found)

    for text in ("UNITED STATES CAPITOL POLICE MUTUAL AID", "Identification code 002-0478",
                 "0001 Direct program activity"):
        assert inside(text, left), text
    assert inside("Program and Financing", left, below=380) and inside("4180 Budget authority", left, below=600)
    assert inside("4190 Outlays, net (total)", right)
    assert not inside("Identification code 002-0461", left)  # Security Enhancements above
    assert not any(inside(text, right) for text in ("ADMINISTRATIVE PROVISIONS", "THE BUDGET FOR FISCAL YEAR 2027"))
    # An account title separated from its schedule by appropriation language is not kept.
    salaries = load("capitol-police-salaries", sources)
    _, _, (box,) = omb.bands(salaries, 5, 612.0, 792.0)
    (title,) = [line for line in salaries.lines(5) if line.text == "Program and Financing (in millions of dollars)"
                and line.column == 0]
    assert box[1] < title.box[1] and box[1] > 180


def test_schedule_header_dropped_by_the_line_reader_is_restored_from_words(sources):
    ctx = core.UnitContext.load(PREFIX + "loc-gift-trust", sources)
    assert not any(omb.HEADER.match(line.text) for line in ctx.lines(24))
    restored = [line for line in omb.page_lines(ctx, 24) if omb.HEADER.match(line.text)]
    assert [(line.column, round(line.box[1])) for line in restored] == [(0, 691), (1, 143)]
    assert {line.text.split()[2] for line in restored} == {"003-9971-0-7-503"}
    ctx.located = omb.locate(ctx)
    mode, _, boxes = omb.bands(ctx, 24, 612.0, 792.0)
    # Object Classification from its header in the left column, then its rest and the Employment
    # Summary in the right one; the narrative above the header is not kept.
    assert len(boxes) == 2 and boxes[0][1] > 660 and boxes[1][0] >= MIDDLE


def test_account_code_is_inferred_when_the_unit_names_no_code(sources):
    for name, code in (("loc-salaries", "003-0101-0-1-503"), ("cbo", "008-0100-0-1-801")):
        ctx = core.UnitContext.load(PREFIX + name, sources)
        _, found, _, _, evidence = omb.analyse(ctx)
        assert (found, evidence) == (code, "block+inferred_code")


def test_general_fund_receipts_use_the_code_less_header_and_wrapped_labels(sources):
    ctx = core.UnitContext.load(PREFIX + "general-fund-receipts", sources)
    lines, code, blocks, placements, evidence = omb.analyse(ctx)
    assert code is None and len(blocks) == 1 and evidence == "block"
    first, total = (placements[row["index"]] for row in ctx.rows)
    assert [lines[i].text.split()[0] for i in first] == ["001-322000", "Budget"]
    assert lines[total[0]].text.startswith("General Fund Offsetting receipts from the public")
    gao = core.UnitContext.load(PREFIX + "gao-salaries-pf", sources)
    lines, _, _, placements, _ = omb.analyse(gao)
    goal4 = [lines[i] for i in placements[4]]
    assert len(goal4) == 3 and goal4[0].text.startswith("0004 GOAL 4") and goal4[-1].values["17"] == 2


def test_repeated_line_codes_inside_one_block_are_settled_by_declared_order(sources):
    ctx = core.UnitContext.load(PREFIX + "stennis-center", sources)
    lines, _, _, placements, evidence = omb.analyse(ctx)
    assert evidence == "order"
    payments, interest = (placements[row["index"]] for row in ctx.rows if row["label"].startswith("1140 "))
    assert lines[payments[0]].text.startswith("1140 Payments") and lines[interest[0]].text.startswith("1140 Interest")


def test_rows_declared_out_of_printed_order_locate_when_each_has_one_place(sources):
    ctx = core.UnitContext.load(PREFIX + "open-world-trust-fund", sources)
    _, _, _, placements, evidence = omb.analyse(ctx)
    assert evidence == "block" and len(placements) == len(ctx.rows)


@pytest.mark.parametrize("name, rows", [
    ("aoc-judiciary-office-building", "[2]"),  # 0900 (38 22 20) is not printed in 001-4518
    ("aoc-capitol-police-buildings", "[26, 27]"),  # 4070/4080 are not printed in 001-0171
    ("aoc-capitol-visitor-center", "[2]"),  # label-only 1000 is not printed in 001-0161
])
def test_a_row_its_block_does_not_print_stops_the_unit(sources, name, rows):
    ctx = core.UnitContext.load(PREFIX + name, sources)
    with pytest.raises(core.UnresolvedRows, match=rf"rows {rows.replace('[', '\\[').replace(']', '\\]')}"):
        omb.locate(ctx)
