import hashlib
from pathlib import Path

import pytest

from benchmark import core, export
from benchmark.layouts import table2
from tools import sourcecheck


ROOT = Path(__file__).resolve().parents[1]
ALL_IDS = sorted(f"treasury-mts/{p.name.removesuffix('.cells.json')}"
                 for p in (ROOT / "tables/treasury-mts").glob("*.cells.json"))
UNIT = "treasury-mts/2026-06-table2"
# Bytes written by this plug-in on 2026-12-09 (scratchpad/export-2026-12-09/table1-2-8-9/final).
EXPECTED_PNG_SHA256 = "f5c8ef561b3b0504a1917cc3a4e938ce9a6cc9895f120f212e0217c7ca51344b"
EXPECTED_INPUT_SHA256 = "07093df32407b203018765d217424c78dd46226a29950672120f9eba76bd30ed"


@pytest.fixture(scope="module")
def sources():
    return sourcecheck.Sources()


def test_table2_claims_exactly_table2_ids():
    claimed = [table_id for table_id in ALL_IDS if table2.handles(table_id)]
    assert claimed and all(table_id.endswith("-table2") for table_id in claimed)
    assert len(claimed) == sum(table_id.endswith("-table2") for table_id in ALL_IDS)
    for other in ("treasury-mts/2026-05-table1", "treasury-mts/2026-05-table2-extra",
                  "treasury-mts/2026-05-table3-outlays-departments", "treasury-mts/2026-05-table6-liabilities",
                  "treasury-mts/2026-05-table7-receipts-detail"):
        assert not table2.handles(other)
    assert export.layout_for(UNIT, export.discover_layouts()).name == "table2"


def test_table2_band_starts_between_table1_and_its_own_title(sources):
    for month in ("2026-05", "2026-06"):
        ctx = core.UnitContext.load(f"treasury-mts/{month}-table2", sources)
        ctx.located = table2.locate(ctx)
        core.check_located(ctx, ctx.located)
        assert sorted(ctx.located) == [5]
        lines = ctx.lines(5)
        mode, reason, boxes = table2.bands(ctx, 5, 612.0, 792.0)
        assert (mode, reason, len(boxes)) == ("title_header_and_rows", None, 1)
        (_, top, _, bottom), = boxes
        title = next(i for i, line in enumerate(lines) if line.text.startswith("Table 2."))
        assert lines[title - 1].box[3] < top < lines[title].box[1]
        # Nothing of Table 1 (its year-to-date rows sit far above) is in the band.
        assert all(line.box[1] < top for line in lines[:title])
        rows = [lines[0] for lines in ctx.located[5].values()]
        assert all(top < line.box[1] and line.box[3] < bottom for line in rows)
        assert any(line.text == "Means of Financing:" and line.box[3] < bottom for line in lines)
        assert bottom < next(line.box[1] for line in lines[title:] if line.text.startswith("Note:"))


def test_declared_order_may_differ_from_printed_order(sources):
    # June declares Total On-Budget and Off-Budget Financing (r13) after the means of financing.
    ctx = core.UnitContext.load(UNIT, sources)
    located = table2.locate(ctx)[5]
    lines = ctx.lines(5)
    index = {line.key: i for i, line in enumerate(lines)}
    assert index[located[13][0].key] < index[located[10][0].key]
    assert lines[index[located[13][0].key]].text.startswith("Total On-Budget and Off-Budget Financing")


def test_table2_export_is_byte_reproducible(tmp_path):
    hashes = []
    for name in ("a", "b"):
        manifest = export.export_bundle(tmp_path / name, [UNIT], log=lambda _: None)
        assert not manifest["failed_units"]
        folder = tmp_path / name / "inputs" / UNIT
        hashes.append((hashlib.sha256((folder / "2026-06-table2-p5.png").read_bytes()).hexdigest(),
                       hashlib.sha256((folder / "input.json").read_bytes()).hexdigest()))
    assert hashes[0] == hashes[1] == (EXPECTED_PNG_SHA256, EXPECTED_INPUT_SHA256)
