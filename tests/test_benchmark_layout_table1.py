import hashlib
from pathlib import Path

import pytest

from benchmark import core, export
from benchmark.layouts import table1
from tools import sourcecheck


ROOT = Path(__file__).resolve().parents[1]
ALL_IDS = sorted(f"treasury-mts/{p.name.removesuffix('.cells.json')}"
                 for p in (ROOT / "tables/treasury-mts").glob("*.cells.json"))
UNIT = "treasury-mts/2026-05-table1"
# Bytes written by this plug-in on 2026-12-09 (scratchpad/export-2026-12-09/table1-2-8-9/final).
EXPECTED_PNG_SHA256 = "db6087f0c3c231aaf6d9e5cc2830fb71d17f7fe318ddf606eee9f0f189e82a02"
EXPECTED_INPUT_SHA256 = "407b9736fe1b4317a6ad13f9bf86c2af1685fe2c22200f805b43dc5b13606193"


@pytest.fixture(scope="module")
def sources():
    return sourcecheck.Sources()


def placed(ctx, module):
    ctx.located = module.locate(ctx)
    core.check_located(ctx, ctx.located)
    return ctx


def test_table1_claims_exactly_table1_ids():
    claimed = [table_id for table_id in ALL_IDS if table1.handles(table_id)]
    assert claimed and all(table_id.endswith("-table1") for table_id in claimed)
    assert len(claimed) == sum(table_id.endswith("-table1") for table_id in ALL_IDS)
    for other in ("treasury-mts/2026-05-table1-extra", "treasury-mts/2026-05-table10",
                  "treasury-mts/2026-05-table3-outlays-departments", "treasury-mts/2026-05-table6-liabilities",
                  "treasury-mts/2026-05-table7-receipts-detail", "treasury-mts/2026-05-table2"):
        assert not table1.handles(other)
    assert export.layout_for(UNIT, export.discover_layouts()).name == "table1"


def test_table1_band_runs_from_page_top_to_below_its_last_row(sources):
    for month in ("2026-05", "2026-08"):
        ctx = placed(core.UnitContext.load(f"treasury-mts/{month}-table1", sources), table1)
        assert sorted(ctx.located) == [5]
        lines = ctx.lines(5)
        mode, reason, boxes = table1.bands(ctx, 5, 612.0, 792.0)
        assert (mode, reason, len(boxes)) == ("title_header_and_rows", None, 1)
        (_, top, _, bottom), = boxes
        title2, = [line for line in lines if line.text.startswith("Table 2.")]
        last = max(lines[-1].box[3] for lines in ctx.located[5].values())
        assert top == 0 and last < bottom < title2.box[1]
        # The image keeps the units line and the column header.
        assert any(line.text == "[$ millions]" and line.box[3] < bottom for line in lines)
        assert any(line.text.startswith("Period Receipts Outlays") for line in lines)


def test_rows_of_another_table_on_the_page_are_unresolved(sources):
    # Table 2's rows print on page 5 too, but outside Table 1's extent.
    ctx = core.UnitContext.load("treasury-mts/2026-05-table2", sources)
    with pytest.raises(core.UnresolvedRows, match="inside Table 1"):
        table1.locate_in_table(ctx, 1)


def test_table_extent_ends_at_the_next_title(sources):
    ctx = core.UnitContext.load(UNIT, sources)
    lines = ctx.lines(5)
    start, end = table1.table_extent(lines, 1)
    assert start == 0 and lines[end].text.startswith("Table 2.")
    assert table1.table_extent(lines, 2) == (end, len(lines))
    with pytest.raises(core.UnresolvedRows):
        table1.table_extent(lines, 9)


def test_label_match_allows_only_trailing_values():
    line = sourcecheck.Line(page=1, pos=0, text="Black Lung Disability 41 12 29 ...... (**)", values=None, tokens=[])
    assert table1.label_matches(line, "Trust / Black Lung Disability")
    assert not table1.label_matches(line, "Trust / Black Lung")
    wrapped = sourcecheck.Line(page=1, pos=0, text="Military Advances Fund 3", values=None, tokens=[])
    assert not table1.label_matches(wrapped, "X / Military Advances")


def test_table1_export_is_byte_reproducible(tmp_path):
    hashes = []
    for name in ("a", "b"):
        manifest = export.export_bundle(tmp_path / name, [UNIT], log=lambda _: None)
        assert not manifest["failed_units"]
        folder = tmp_path / name / "inputs" / UNIT
        hashes.append((hashlib.sha256((folder / "2026-05-table1-p5.png").read_bytes()).hexdigest(),
                       hashlib.sha256((folder / "input.json").read_bytes()).hexdigest()))
    assert hashes[0] == hashes[1] == (EXPECTED_PNG_SHA256, EXPECTED_INPUT_SHA256)
