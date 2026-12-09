import hashlib
from pathlib import Path

import pytest

from benchmark import core, export
from benchmark.layouts import table9
from tools import sourcecheck


ROOT = Path(__file__).resolve().parents[1]
ALL_IDS = sorted(f"treasury-mts/{p.name.removesuffix('.cells.json')}"
                 for p in (ROOT / "tables/treasury-mts").glob("*.cells.json"))
UNIT = "treasury-mts/2026-07-table9"
# Bytes written by this plug-in on 2026-12-09 (scratchpad/export-2026-12-09/table1-2-8-9/final).
EXPECTED_PNG_SHA256 = "be58813b5960f28872d77c2fe565a6b6ee17e3315dbde678229814e016c4ba76"
EXPECTED_INPUT_SHA256 = "73aca19b85122aea5144ac9c07a41559b9c72411f601cc9873eef0cf6d791654"


@pytest.fixture(scope="module")
def sources():
    return sourcecheck.Sources()


def test_table9_claims_exactly_table9_ids():
    claimed = [table_id for table_id in ALL_IDS if table9.handles(table_id)]
    assert claimed and all(table_id.endswith("-table9") for table_id in claimed)
    assert len(claimed) == sum(table_id.endswith("-table9") for table_id in ALL_IDS)
    for other in ("treasury-mts/2026-05-table9-extra", "treasury-mts/2026-05-table8-activity",
                  "treasury-mts/2026-05-table3-outlays-departments", "treasury-mts/2026-05-table6-liabilities",
                  "treasury-mts/2026-05-table7-receipts-detail"):
        assert not table9.handles(other)
    assert export.layout_for(UNIT, export.discover_layouts()).name == "table9"


def test_table9_band_and_both_totals(sources):
    ctx = core.UnitContext.load("treasury-mts/2026-05-table9", sources)
    ctx.located = table9.locate(ctx)
    core.check_located(ctx, ctx.located)
    assert sorted(ctx.located) == [37]
    lines = ctx.lines(37)
    located = ctx.located[37]
    totals = [found[0] for row, found in located.items() if found[0].text.startswith("Total ")]
    assert len(totals) == 2 and totals[0].key != totals[1].key
    mode, reason, boxes = table9.bands(ctx, 37, 612.0, 792.0)
    assert (mode, reason, len(boxes)) == ("title_header_and_rows", None, 1)
    (_, top, _, bottom), = boxes
    note = next(line for line in lines if line.text.startswith("Note:"))
    assert top == 0 and max(t.box[3] for t in totals) < bottom < note.box[1]
    for heading in ("Receipts", "Social Insurance and Retirement Receipts:", "Net Outlays"):
        assert any(line.text == heading and line.box[3] < bottom for line in lines)


def test_table9_export_is_byte_reproducible(tmp_path):
    hashes = []
    for name in ("a", "b"):
        manifest = export.export_bundle(tmp_path / name, [UNIT], log=lambda _: None)
        assert not manifest["failed_units"]
        folder = tmp_path / name / "inputs" / UNIT
        hashes.append((hashlib.sha256((folder / "2026-07-table9-p37.png").read_bytes()).hexdigest(),
                       hashlib.sha256((folder / "input.json").read_bytes()).hexdigest()))
    assert hashes[0] == hashes[1] == (EXPECTED_PNG_SHA256, EXPECTED_INPUT_SHA256)
