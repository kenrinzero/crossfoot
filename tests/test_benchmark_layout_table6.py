import hashlib
from pathlib import Path

import pytest

from benchmark import core, export
from benchmark.layouts import table6
from tools import sourcecheck


ROOT = Path(__file__).resolve().parents[1]
DEVELOPMENT = ("2026-05", "2026-06", "2026-07", "2026-08")
WIDTH, HEIGHT = 612.0, 792.0

# The June pilot unit: bytes of benchmark.pilot's bundle at a3b8c83 (see test_benchmark_export.py).
PILOT = "treasury-mts/2026-06-table6-schedule-e-guaranteed"
PILOT_SHA256 = {
    "2026-06-table6-schedule-e-guaranteed-p31.png": "53eacceeef870819025b78f38bde4df4d8e5af528315c195d1350fd4c7865bb9",
    "2026-06-table6-schedule-e-guaranteed-p32.png": "975398589769c6c898376aa241850ece723a051c8d566f1f0a6d3ffa0e7e2daa",
    "input.json": "b19ff9f33381d8fd1620fa24682308dcec3cfe0586efa01bb3c3903776e723f9",
}


def development_ids():
    names = sorted(path.name.removesuffix(".cells.json") for path in (ROOT / "tables/treasury-mts").glob("*.cells.json"))
    return [f"treasury-mts/{name}" for name in names if name[:7] in DEVELOPMENT]


@pytest.fixture(scope="module")
def sources():
    return sourcecheck.Sources()


def located(table_id, sources):
    ctx = core.UnitContext.load(table_id, sources)
    ctx.located = table6.locate(ctx)
    core.check_located(ctx, ctx.located)
    return ctx


def test_table6_claims_exactly_the_table6_ids():
    ids = development_ids()
    claimed = [table_id for table_id in ids if table6.handles(table_id)]
    assert claimed == [table_id for table_id in ids if "-table6-" in table_id]
    assert len(claimed) == 57
    assert "treasury-mts/2026-05-table6-schedule-c-treas-vets" in claimed
    assert not table6.handles("treasury-mts/2026-07-table7-receipts-totals")
    assert not table6.handles("treasury-mts/2026-06-outlays-epa")
    layouts = export.discover_layouts()
    # layout_for raises when two plug-ins claim one id.
    assert {export.layout_for(table_id, layouts).name for table_id in claimed} == {"table6"}
    others = [table_id for table_id in ids if table_id not in claimed]
    assert not any(table6.handles(table_id) for table_id in others)


def test_the_pilot_unit_reproduces_the_pilot_bytes(tmp_path):
    manifest = export.export_bundle(tmp_path / "out", [PILOT], log=lambda _: None)
    unit, = manifest["units"]
    assert unit["layout"] == "table6"
    assert [(r["page"], r["mode"]) for r in unit["regions"]] == [(31, "section"), (32, "section")]
    for name, digest in PILOT_SHA256.items():
        assert hashlib.sha256((tmp_path / "out/inputs" / PILOT / name).read_bytes()).hexdigest() == digest, name


def test_exports_are_byte_reproducible(tmp_path):
    table_id = "treasury-mts/2026-05-table6-schedule-e-direct-part2"
    for run in ("a", "b"):
        manifest = export.export_bundle(tmp_path / run, [table_id], log=lambda _: None)
        assert not manifest["failed_units"]
    files = sorted(p.name for p in (tmp_path / "a/inputs" / table_id).iterdir())
    assert files == ["2026-05-table6-schedule-e-direct-part2-p32.png",
                     "2026-05-table6-schedule-e-direct-part2-p33.png", "input.json"]
    for name in files:
        assert (tmp_path / "a/inputs" / table_id / name).read_bytes() == (
            tmp_path / "b/inputs" / table_id / name).read_bytes()


def test_band_geometry_on_real_units(sources):
    # Main Table 6: header plus "Liability Accounts:" form one band, the requested rows another.
    ctx = located("treasury-mts/2026-06-table6-assets-financing", sources)
    mode, _, boxes = table6.bands(ctx, 24, WIDTH, HEIGHT)
    assert (mode, len(boxes), boxes[0][1]) == ("header_and_section", 2, 0)
    # Header, the "Direct Loan Financing Activity:" heading and the rows at the foot of p32,
    # running to the page bottom because the rows continue on p33.
    ctx = located("treasury-mts/2026-05-table6-schedule-e-direct-part2", sources)
    assert sorted(ctx.located) == [32, 33]
    mode, _, boxes = table6.bands(ctx, 32, WIDTH, HEIGHT)
    assert (mode, len(boxes), boxes[-1][3]) == ("header_and_section", 3, HEIGHT)
    heading = [line for line in ctx.lines(32) if boxes[1][1] <= line.box[1] and line.box[3] <= boxes[1][3]]
    assert [line.text for line in heading] == ["Direct Loan Financing Activity:"]
    mode, _, boxes = table6.bands(ctx, 33, WIDTH, HEIGHT)
    assert (mode, len(boxes), boxes[0][1]) == ("section", 1, 0)
    # The second table on p25: Schedule B starts below Schedule A.
    ctx = located("treasury-mts/2026-07-table6-schedule-b", sources)
    mode, _, boxes = table6.bands(ctx, 25, WIDTH, HEIGHT)
    title = next(line for line in ctx.lines(25) if line.text.startswith("Table 6. Schedule B"))
    assert mode == "section" and len(boxes) == 1 and 0 < boxes[0][1] < title.box[1]


def test_every_development_unit_gets_bands_without_whole_page(sources):
    modes = []
    for table_id in development_ids():
        if not table6.handles(table_id):
            continue
        ctx = located(table_id, sources)
        for page in sorted(ctx.located):
            bands = table6.bands(ctx, page, WIDTH, HEIGHT)
            core.check_bands(table_id, page, bands, WIDTH, HEIGHT)
            modes.append(bands.mode)
    assert len(modes) == 74 and "whole_page" not in modes


def test_several_candidates_resolve_by_printed_label(sources):
    # r14 matches a Schedule C line on p27 and a Schedule D line on p30; the default locator refuses it.
    with pytest.raises(core.UnresolvedRows):
        core.locate_rows(core.UnitContext.load("treasury-mts/2026-06-table6-schedule-c-labor-vets", sources))
    ctx = located("treasury-mts/2026-06-table6-schedule-c-labor-vets", sources)
    assert sorted(ctx.located) == [27]
    assert ctx.located[27][14][0].text.startswith("Vocational Rehabilitation Loan Fund ")
    # "Total Federal Funds (re-anchored)" prints the same numbers as "Total Treasury Securities".
    ctx = located("treasury-mts/2026-06-table6-schedule-d-trust-funds", sources)
    assert sorted(ctx.located) == [29, 30]
    line, = ctx.located[29][41]
    assert line.text.startswith("Total Federal Funds ")


def test_an_unmatched_label_leaves_the_row_unresolved(sources):
    ctx = core.UnitContext.load("treasury-mts/2026-06-table6-schedule-d-trust-funds", sources)
    ctx.unit.labels[41] = "Federal Funds: Something Else"
    with pytest.raises(core.UnresolvedRows, match="r41"):
        table6.locate(ctx)
