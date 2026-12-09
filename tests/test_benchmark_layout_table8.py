import hashlib
from pathlib import Path

import pytest

from benchmark import core, export
from benchmark.layouts import table8
from tools import sourcecheck


ROOT = Path(__file__).resolve().parents[1]
ALL_IDS = sorted(f"treasury-mts/{p.name.removesuffix('.cells.json')}"
                 for p in (ROOT / "tables/treasury-mts").glob("*.cells.json"))
UNIT = "treasury-mts/2026-05-table8-investments"
# Bytes written by this plug-in on 2026-12-09 (scratchpad/export-2026-12-09/table1-2-8-9/final).
EXPECTED_PNG_SHA256 = "f291a23868a5ce6558ed169f38a95d9328fe0878c70f4ea5605be08f8172e444"
EXPECTED_INPUT_SHA256 = "337f76b425e6c0d10a8e383a9378b21960cf9fe1809f0b390fe5efd43e653a09"


@pytest.fixture(scope="module")
def sources():
    return sourcecheck.Sources()


def test_table8_claims_exactly_table8_ids():
    claimed = [table_id for table_id in ALL_IDS if table8.handles(table_id)]
    expected = [table_id for table_id in ALL_IDS
                if table_id.endswith("-table8-activity") or table_id.endswith("-table8-investments")]
    assert claimed == expected and expected
    for other in ("treasury-mts/2026-05-table8-other", "treasury-mts/2026-05-table8",
                  "treasury-mts/2026-05-table3-outlays-departments", "treasury-mts/2026-05-table6-liabilities",
                  "treasury-mts/2026-05-table7-receipts-detail", "treasury-mts/2026-05-table9"):
        assert not table8.handles(other)
    layouts = export.discover_layouts()
    assert export.layout_for("treasury-mts/2026-05-table8-activity", layouts).name == "table8"


def test_label_only_rows_match_their_printed_label_followed_by_activity_numbers(sources):
    ctx = core.UnitContext.load(UNIT, sources)
    assert not ctx.unit.rows.get(2) and not ctx.unit.rows.get(11)
    # The default locator wants a line printing the label alone, so it cannot place them.
    with pytest.raises(core.UnresolvedRows, match="r2 .*r11"):
        core.locate_rows(ctx)
    located = table8.locate(ctx)[36]
    (black_lung,), (military,) = located[2], located[11]
    assert black_lung.text.startswith("Black Lung Disability ")
    assert military.text.startswith("Military Advances ")
    lines = ctx.lines(36)
    index = {line.key: i for i, line in enumerate(lines)}
    assert index[located[1][0].key] < index[black_lung.key] < index[located[3][0].key]
    assert index[located[10][0].key] < index[military.key] < index[located[12][0].key]


def test_table8_bands_stop_after_the_last_requested_row(sources):
    bottoms = {}
    for kind in ("activity", "investments"):
        ctx = core.UnitContext.load(f"treasury-mts/2026-05-table8-{kind}", sources)
        ctx.located = table8.locate(ctx)
        core.check_located(ctx, ctx.located)
        assert sorted(ctx.located) == [36]
        mode, reason, boxes = table8.bands(ctx, 36, 612.0, 792.0)
        assert (mode, reason, len(boxes)) == ("title_header_and_rows", None, 1)
        (_, top, _, bottom), = boxes
        lines = ctx.lines(36)
        assert top == 0 and lines[0].text.startswith("Table 8.")
        last = max(found[-1].box[3] for found in ctx.located[36].values())
        after = min(line.box[1] for line in lines if line.box[1] > last)
        assert last < bottom < after
        bottoms[kind] = bottom
    # Investments end with the trust-fund total; activity runs on to the net budget line.
    assert bottoms["investments"] < bottoms["activity"]


def test_table8_export_is_byte_reproducible(tmp_path):
    hashes = []
    for name in ("a", "b"):
        manifest = export.export_bundle(tmp_path / name, [UNIT], log=lambda _: None)
        assert not manifest["failed_units"]
        folder = tmp_path / name / "inputs" / UNIT
        hashes.append((hashlib.sha256((folder / "2026-05-table8-investments-p36.png").read_bytes()).hexdigest(),
                       hashlib.sha256((folder / "input.json").read_bytes()).hexdigest()))
    assert hashes[0] == hashes[1] == (EXPECTED_PNG_SHA256, EXPECTED_INPUT_SHA256)
